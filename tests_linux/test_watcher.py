"""Hermetic unit tests for CourseWatcher covering all 6 gaps:
1. Local slide OCR & code extraction into live/synthesized/fallback notes.
2. Pause-aware silence-aligned audio chunking (plus quietest-frame fallback on continuous speech).
3. PipeWire per-app audio node isolation & dynamic default-sink fallback.
4. Bottom-10% progress-bar masking, motion debounce, cooldown, and session slide cap.
5. Live mid-lecture recall injected into CodingAgentPlanner.build_context_prompt.
6. Low-power slides-only mode & macOS ScreenCaptureKit MacSystemAudio streaming via FakeMacApp.
"""

from __future__ import annotations

import array
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from PIL import Image, ImageDraw

from doji_linux.agent.coding_agent_planner import CodingAgentPlanner
from doji_linux.agent.service import AgentRouteService, parse_watch_command
from doji_linux.config import DojiSettings, SettingsStore
from doji_linux.mac.audio import MacSystemAudio
from doji_linux.private_mode import PrivateMode
from doji_linux.run_gate import RunGate
from doji_linux.watcher import (
    CourseWatcher,
    _clean_title,
    _frame_diff,
    _image_fingerprint,
    _pcm_rms,
    _split_audio_chunk,
    find_pulse_app_stream,
    ocr_image,
    system_audio_command,
)
from tests_linux.fake_mac_app import FakeMacApp


def _make_image(path: Path, color: tuple[int, int, int], *, bottom_strip: tuple[int, int, int] | None = None) -> Path:
    img = Image.new("RGB", (100, 100), color=color)
    if bottom_strip is not None:
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 92, 100, 100], fill=bottom_strip)
    img.save(path, format="JPEG")
    return path


def _tone_pcm(seconds: float, amplitude: int = 3000) -> bytes:
    n = int(16000 * seconds)
    samples = array.array("h", [amplitude if (i // 16) % 2 == 0 else -amplitude for i in range(n)])
    return samples.tobytes()


def _silence_pcm(seconds: float) -> bytes:
    return bytes(int(16000 * seconds) * 2)


class _FakeScreenshots:
    def __init__(self, tmp: Path, colors: list[tuple[int, int, int]]) -> None:
        self._tmp = tmp
        self._colors = list(colors)
        self._idx = 0

    def _next(self, state_token: str) -> dict[str, Any]:
        color = self._colors[min(self._idx, len(self._colors) - 1)]
        self._idx += 1
        out = self._tmp / f"tmp-{state_token}-{self._idx}.jpg"
        _make_image(out, color)
        return {"status": "captured", "image": {"imagePath": str(out)}}

    def capture_window(self, window: dict[str, Any], *, state_token: str, image_mode: str = "path", **kwargs: Any) -> dict[str, Any]:
        return self._next(state_token)

    def capture_screen(self, *, state_token: str, image_mode: str = "path", **kwargs: Any) -> dict[str, Any]:
        return self._next(state_token)


class _FakeHyprland:
    def __init__(self, windows: list[dict[str, Any]]) -> None:
        self._windows = windows

    def active_window(self) -> dict[str, Any]:
        return self._windows[0] if self._windows else {}

    def list_windows(self, app_query: str = "") -> dict[str, Any]:
        return {"windows": list(self._windows)}

    def resolve_window(self, ref: str) -> dict[str, Any]:
        for w in self._windows:
            if ref.lower() in (w.get("title", "").lower(), w.get("bundleID", "").lower(), w.get("windowID", "").lower()):
                return w
        return self._windows[0]

    @staticmethod
    def _matches_app_query(client: dict[str, Any], query: str) -> int:
        return 100 if str(client.get("class") or "").lower() == query.lower() else 0

    @staticmethod
    def _find_desktop_entry(query: str) -> Any:
        return None


class _FakeDesktop:
    def __init__(self, tmp: Path, colors: list[tuple[int, int, int]], *, private_app: str = "") -> None:
        self.hyprland = _FakeHyprland(
            [
                {
                    "windowID": "hypr:microsoft-edge:1:0x1",
                    "bundleID": "microsoft-edge",
                    "address": "0x1",
                    "pid": 13095,
                    "title": "Rust Ownership Course - YouTube",
                }
            ]
        )
        self.screenshots = _FakeScreenshots(tmp, colors)
        self.gate = RunGate()
        self.privacy = PrivateMode(self)
        self.privacy.setting = lambda: private_app
        self.cursor = type("C", (), {"emit": lambda *a, **kw: None})()


class TestCourseWatcherAllGaps(unittest.TestCase):
    # -- Command parsing (including slides-only / low-power mode) -----------------

    def test_parse_watch_command_variants(self) -> None:
        self.assertEqual(parse_watch_command("watch this course and take notes"), ("start", {}))
        self.assertEqual(parse_watch_command("watch the youtube video with me and take down notes"), ("start", {}))
        self.assertEqual(parse_watch_command("take down notes with me"), ("start", {}))
        self.assertEqual(parse_watch_command("take notes of the course i am watching"), ("start", {}))
        self.assertEqual(
            parse_watch_command("watch my screen and take notes save to ~/Notes/rust.md"),
            ("start", {"outputPath": "~/Notes/rust.md"}),
        )
        self.assertEqual(
            parse_watch_command("watch this course slides only"),
            ("start", {"slidesOnly": True}),
        )
        self.assertEqual(
            parse_watch_command("watch this course silently save to ~/Notes/quiet.md"),
            ("start", {"slidesOnly": True, "outputPath": "~/Notes/quiet.md"}),
        )
        self.assertEqual(parse_watch_command("stop taking notes"), ("stop", {}))
        self.assertEqual(parse_watch_command("stop watching"), ("stop", {}))
        self.assertEqual(parse_watch_command("watch status"), ("status", {}))
        self.assertIsNone(parse_watch_command("open firefox"))
        self.assertIsNone(parse_watch_command("what is the weather"))

    # -- Gap 1: Slide OCR & code extraction into synthesis and fallback -----------

    def test_gap1_slide_ocr_included_in_synthesis_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            # First frame blue, next two yellow (settled after 1 poll) -> 2 slides saved.
            desktop = _FakeDesktop(tmp, [(20, 40, 200), (240, 230, 30), (240, 230, 30)])
            audio_data = _tone_pcm(1.6, amplitude=4000) + _silence_pcm(0.5)
            synthesized_prompts: list[str] = []
            ocr_texts = iter(["fn main() { let s = String::from(\"hello\"); }", "let s2 = s; // moved"])

            watcher = CourseWatcher(
                desktop=desktop,
                transcribe=lambda pcm: "Ownership transfers on assignment.",
                ocr=lambda path: next(ocr_texts, ""),
                audio_stream_factory=lambda: io.BytesIO(audio_data),
                synthesize=lambda prompt, sess: (synthesized_prompts.append(prompt), "# Rust Notes\n\n- Covered ownership.")[1],
                notes_dir=tmp / "Notes",
                min_chunk_seconds=1.0,
                chunk_seconds=1.5,
                max_chunk_seconds=2.5,
                slide_interval=0.08,
                min_slide_gap_seconds=0.0,
            )

            started = watcher.start()
            self.assertTrue(started["ok"])
            time.sleep(0.45)
            stopped = watcher.stop()

            self.assertTrue(stopped["synthesized"])
            self.assertEqual(stopped["slideCount"], 2)
            self.assertEqual(stopped["slideOcrCount"], 2)
            self.assertTrue(synthesized_prompts)
            self.assertIn('fn main() { let s = String::from("hello"); }', synthesized_prompts[0])
            self.assertIn("let s2 = s; // moved", synthesized_prompts[0])
            self.assertIn("Ownership transfers on assignment.", synthesized_prompts[0])
            self.assertIn("do NOT include a raw or verbatim transcript section", synthesized_prompts[0])
            self.assertIn("## Key Takeaways", synthesized_prompts[0])
            self.assertIn("## Notable Slides", synthesized_prompts[0])

        # Fallback markdown also preserves OCR code blocks without dumping a ## Transcript section.
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            desktop = _FakeDesktop(tmp, [(10, 10, 10)])
            watcher = CourseWatcher(
                desktop=desktop,
                transcribe=None,
                ocr=lambda path: "SELECT * FROM users;",
                synthesize=None,
                notes_dir=tmp / "Notes",
                slide_interval=0.08,
            )
            watcher.start(output_path=str(tmp / "Notes" / "sql.md"))
            time.sleep(0.2)
            res = watcher.stop()
            md = Path(res["outputPath"]).read_text(encoding="utf-8")
            self.assertIn("## Key Takeaways", md)
            self.assertIn("## Notable Slides", md)
            self.assertNotIn("## Transcript", md)
            self.assertIn("SELECT * FROM users;", md)
            self.assertIn("```text", md)

        # Graceful degradation when tesseract is absent.
        with patch("doji_linux.watcher.shutil.which", return_value=None):
            self.assertEqual(ocr_image(Path("/nonexistent.jpg")), "")

    # -- Gap 2: Pause-aware silence-aligned audio chunking ------------------------

    def test_gap2_pause_aware_and_quietest_frame_audio_splitting(self) -> None:
        bps = 16000 * 2
        # Active speech past min_bytes (1.0s) with NO trailing silence yet -> returns None (keeps buffering).
        speaking = _tone_pcm(1.5, amplitude=3500)
        self.assertIsNone(
            _split_audio_chunk(
                speaking,
                min_bytes=int(1.0 * bps),
                max_bytes=int(3.0 * bps),
                silence_rms=120.0,
                pause_bytes=int(0.35 * bps),
                frame_bytes=int(0.2 * bps),
            )
        )

        # Natural 0.4s silence pause arrives -> cuts immediately right at the pause!
        with_pause = speaking + _silence_pcm(0.4)
        split = _split_audio_chunk(
            with_pause,
            min_bytes=int(1.0 * bps),
            max_bytes=int(3.0 * bps),
            silence_rms=120.0,
            pause_bytes=int(0.35 * bps),
            frame_bytes=int(0.2 * bps),
        )
        self.assertIsNotNone(split)
        assert split is not None
        self.assertEqual(len(split[0]), len(with_pause))
        self.assertEqual(split[1], b"")

        # Continuous nonstop speech hitting max_bytes (4.0s) with a brief dip around 2.8s -> cuts at the dip
        # and carries the trailing speech forward into remainder so no word is lost.
        continuous = _tone_pcm(2.6, 4000) + _tone_pcm(0.4, 300) + _tone_pcm(1.0, 4000)
        split2 = _split_audio_chunk(
            continuous,
            min_bytes=int(1.0 * bps),
            max_bytes=int(4.0 * bps),
            silence_rms=120.0,
            pause_bytes=int(0.35 * bps),
            frame_bytes=int(0.2 * bps),
        )
        self.assertIsNotNone(split2)
        assert split2 is not None
        ready, remainder = split2
        self.assertEqual(len(ready) + len(remainder), len(continuous))
        # Cut landed inside the quiet 2.6-3.0s dip, leaving ~1.0-1.4s in remainder.
        self.assertGreater(len(remainder), int(0.8 * bps))
        self.assertLess(len(remainder), int(1.5 * bps))

    # -- Gap 3: App-targeted PipeWire/Pulse monitor & Bluetooth-safe dynamic sink -

    def test_gap3_pipewire_app_isolation_and_bluetooth_safe_sink_monitor(self) -> None:
        sample_dump = json.dumps(
            [
                {
                    "index": 410,
                    "properties": {
                        "application.name": "Spotify",
                        "application.process.id": "9999",
                        "application.process.binary": "spotify",
                    },
                },
                {
                    "index": 974,
                    "properties": {
                        "application.name": "Microsoft Edge",
                        "application.process.id": "13095",
                        "application.process.binary": "msedge",
                        "application.icon_name": "microsoft-edge",
                    },
                },
            ]
        )

        # Matches by PID directly.
        self.assertEqual(find_pulse_app_stream({"pid": 13095, "bundleID": "other"}, dump_json=sample_dump), 974)
        # Matches by app class alias even when PID differs (multi-process browser).
        self.assertEqual(find_pulse_app_stream({"pid": 11111, "bundleID": "microsoft-edge"}, dump_json=sample_dump), 974)
        # Does not falsely match Spotify when watching Firefox.
        self.assertIsNone(find_pulse_app_stream({"pid": 22222, "bundleID": "firefox"}, dump_json=sample_dump))

        # system_audio_command prefers safe `parec --monitor-stream=<index>` when found (cannot trigger BT HFP).
        with patch("doji_linux.watcher.IS_MAC", False), \
             patch("doji_linux.watcher.shutil.which", side_effect=lambda name: f"/usr/bin/{name}" if name in ("parec", "pw-record", "stdbuf") else None), \
             patch("doji_linux.watcher.find_pulse_app_stream", return_value=974):
            cmd, scope = system_audio_command({"pid": 13095, "bundleID": "microsoft-edge"})
            self.assertEqual(scope, "app")
            assert cmd is not None
            self.assertEqual(cmd[0], "parec")
            self.assertIn("--monitor-stream=974", cmd)

        # Fallback uses BOTH `stream.capture.sink = true` AND `stream.monitor = true` so WirePlumber
        # never switches Bluetooth headsets from A2DP stereo into HFP call audio.
        with patch("doji_linux.watcher.IS_MAC", False), \
             patch("doji_linux.watcher.shutil.which", side_effect=lambda name: f"/usr/bin/{name}" if name in ("parec", "pw-record", "stdbuf") else None), \
             patch("doji_linux.watcher.find_pulse_app_stream", return_value=None):
            cmd, scope = system_audio_command({"pid": 22222, "bundleID": "firefox"})
            self.assertEqual(scope, "system")
            assert cmd is not None
            self.assertTrue(any("stream.capture.sink = true" in arg and "stream.monitor = true" in arg for arg in cmd))

    # -- Gap 4: Progress-bar masking, motion debounce, cooldown & frame cap -------

    def test_gap4_progress_bar_mask_motion_debounce_cooldown_and_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            # Bottom 8% strip changes from black to bright white -> masked out, diff must be 0.0.
            p1 = _make_image(tmp / "bar1.jpg", (40, 40, 40), bottom_strip=(0, 0, 0))
            p2 = _make_image(tmp / "bar2.jpg", (40, 40, 40), bottom_strip=(255, 255, 255))
            self.assertEqual(_frame_diff(_image_fingerprint(p1), _image_fingerprint(p2)), 0.0)

            # Motion debounce + cooldown + max_slides cap.
            fake_clock = {"t": 100.0}
            colors = [
                (10, 10, 10),    # tick 1 (t=100): initial slide -> saved (#1)
                (200, 10, 10),   # tick 2 (t=102): within cooldown (2s < 10s) -> skipped
                (200, 10, 10),   # tick 3 (t=111): past cooldown, settled (matches prev poll) -> saved (#2, hits cap=2!)
                (10, 220, 10),   # tick 4 (t=125): cap reached -> skipped
                (10, 220, 10),   # tick 5 (t=130): cap reached -> skipped
            ]
            desktop = _FakeDesktop(tmp, colors)
            watcher = CourseWatcher(
                desktop=desktop,
                transcribe=None,
                ocr=None,
                notes_dir=tmp / "Notes",
                min_slide_gap_seconds=10.0,
                max_slides=2,
                clock=lambda: fake_clock["t"],
            )
            # Exercise _capture_slide_once deterministically without sleep flakiness.
            watcher.start()
            # Stop background slide thread immediately and step deterministically on the same session.
            watcher._stop_event.set()
            for t in list(watcher._threads):
                t.join(timeout=2.0)
            sess = watcher._session
            assert sess is not None
            # Reset slides captured by any immediate tick so we drive every tick cleanly.
            sess.slides.clear()
            sess.last_fingerprint = None
            sess.last_poll_fingerprint = None
            sess.last_slide_monotonic = float("-inf")
            sess.slide_cap_reached = False
            desktop.screenshots._idx = 0

            for ts in (100.0, 102.0, 111.0, 125.0, 130.0):
                fake_clock["t"] = ts
                watcher._capture_slide_once(sess)

            self.assertEqual(len(sess.slides), 2)
            self.assertTrue(sess.slide_cap_reached)
            res = watcher.stop()
            self.assertTrue(res["slideCapReached"])

            # Verify mid-motion frame is debounced until the next settled frame.
            desktop2 = _FakeDesktop(
                tmp,
                [
                    (10, 10, 10),    # tick 1 (t=0): saved (#1)
                    (120, 120, 120), # tick 2 (t=15): motion vs prev poll -> debounced!
                    (240, 240, 240), # tick 3 (t=20): still moving vs prev poll -> debounced!
                    (240, 240, 240), # tick 4 (t=25): settled! -> saved (#2)
                ],
            )
            fake_clock["t"] = 0.0
            watcher2 = CourseWatcher(
                desktop=desktop2,
                transcribe=None,
                ocr=None,
                notes_dir=tmp / "Notes2",
                min_slide_gap_seconds=5.0,
                clock=lambda: fake_clock["t"],
            )
            watcher2.start()
            watcher2._stop_event.set()
            for t in list(watcher2._threads):
                t.join(timeout=2.0)
            sess2 = watcher2._session
            assert sess2 is not None
            sess2.slides.clear()
            sess2.last_fingerprint = None
            sess2.last_poll_fingerprint = None
            sess2.last_slide_monotonic = float("-inf")
            desktop2.screenshots._idx = 0

            counts = []
            for ts in (0.0, 15.0, 20.0, 25.0):
                fake_clock["t"] = ts
                watcher2._capture_slide_once(sess2)
                counts.append(len(sess2.slides))
            self.assertEqual(counts, [1, 1, 1, 2])
            watcher2.stop()

    # -- Gap 5: Live mid-lecture recall injected into agent context ---------------

    def test_gap5_live_context_injected_into_planner_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            desktop = _FakeDesktop(tmp, [(20, 40, 200)])
            watcher = CourseWatcher(
                desktop=desktop,
                transcribe=lambda pcm: "Lifetimes prevent dangling references at compile time.",
                ocr=lambda path: "fn longest<'a>(x: &'a str, y: &'a str) -> &'a str",
                audio_stream_factory=lambda: io.BytesIO(_tone_pcm(1.4, 4000) + _silence_pcm(0.4)),
                notes_dir=tmp / "Notes",
                min_chunk_seconds=1.0,
                chunk_seconds=1.2,
                max_chunk_seconds=2.0,
                slide_interval=0.08,
            )
            watcher.start()
            time.sleep(0.35)

            ctx = watcher.live_context()
            self.assertIn("Rust Ownership Course", ctx)
            self.assertIn("Lifetimes prevent dangling references", ctx)
            self.assertIn("fn longest<'a>", ctx)

            planner = CodingAgentPlanner(
                desktop=desktop,
                base_url_provider=lambda: "",
                watch_context_provider=watcher.live_context,
            )
            prompt, _ = planner.build_context_prompt(
                "What did he just say about lifetimes?",
                None,
                DojiSettings(),
                tier="answer",
            )
            self.assertIn("Active course watch session:", prompt)
            self.assertIn("Lifetimes prevent dangling references", prompt)
            self.assertIn("fn longest<'a>", prompt)

            watcher.stop()
            self.assertEqual(watcher.live_context(), "")

    # -- Gap 6: Low-power slides-only + macOS ScreenCaptureKit MacSystemAudio -----

    def test_gap6_slides_only_and_mac_system_audio_stream(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            desktop = _FakeDesktop(tmp, [(30, 30, 30)])
            audio_called = {"n": 0}
            watcher = CourseWatcher(
                desktop=desktop,
                transcribe=lambda pcm: (audio_called.__setitem__("n", audio_called["n"] + 1), "nope")[1],
                audio_stream_factory=lambda: io.BytesIO(_tone_pcm(1.5, 4000)),
                notes_dir=tmp / "Notes",
                slide_interval=0.1,
            )
            res = watcher.start(slides_only=True)
            self.assertTrue(res["ok"])
            self.assertFalse(res["captureAudio"])
            self.assertEqual(res["audioScope"], "none")
            time.sleep(0.2)
            watcher.stop()
            self.assertEqual(audio_called["n"], 0)

            # End-to-end macOS ScreenCaptureKit MacSystemAudio over FakeMacApp -> CourseWatcher.
            app = FakeMacApp()
            try:
                heard_chunks: list[int] = []
                mac_watcher = CourseWatcher(
                    desktop=desktop,
                    transcribe=lambda pcm: (heard_chunks.append(len(pcm)), "Mac ScreenCaptureKit audio works.")[1],
                    ocr=None,
                    audio_stream_factory=lambda win: MacSystemAudio(app.line, pid=int((win or {}).get("pid") or 0) or None),
                    notes_dir=tmp / "MacNotes",
                    min_chunk_seconds=1.0,
                    chunk_seconds=1.2,
                    max_chunk_seconds=2.0,
                    slide_interval=0.5,
                )
                started = mac_watcher.start()
                self.assertTrue(started["captureAudio"])
                self.assertEqual(started["audioScope"], "app")

                # Wait briefly for MacSystemAudio's background thread to send watchAudio(on=True).
                deadline = time.monotonic() + 2.0
                while not app.did("watchAudio") and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(app.did("watchAudio"))
                self.assertEqual(app.did("watchAudio")[0]["pid"], 13095)

                # Stream 1.3s of speech + 0.4s pause through FakeMacApp -> triggers pause-aligned transcription.
                pcm = _tone_pcm(1.3, 4000) + _silence_pcm(0.4)
                for offset in range(0, len(pcm), 4096):
                    app.hear_system(pcm[offset : offset + 4096])
                    time.sleep(0.005)

                deadline = time.monotonic() + 3.0
                while not heard_chunks and time.monotonic() < deadline:
                    time.sleep(0.05)

                stopped = mac_watcher.stop()
                self.assertGreaterEqual(stopped["transcriptCount"], 1)
                md = Path(stopped["outputPath"]).read_text(encoding="utf-8")
                self.assertIn("Mac ScreenCaptureKit audio works.", md)
                # Stop sent watchAudio(on=False).
                self.assertTrue(any(d.get("on") is False for d in app.did("watchAudio")))
            finally:
                app.close()

    # -- Private Mode & AgentRouteService integration -----------------------------

    def test_private_mode_and_agent_service_routing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            blocked_desktop = _FakeDesktop(tmp, [(0, 0, 0)], private_app="firefox")
            blocked_watcher = CourseWatcher(desktop=blocked_desktop, notes_dir=tmp / "Notes")
            res = blocked_watcher.start()
            self.assertFalse(res["ok"])
            self.assertIn("Private mode", res["summary"])

            desktop = _FakeDesktop(tmp, [(50, 50, 50)])
            watcher = CourseWatcher(desktop=desktop, ocr=None, notes_dir=tmp / "Notes", slide_interval=0.5)
            store = SettingsStore(path=tmp / "settings.json")
            svc = AgentRouteService(desktop=desktop, settings_store=store, base_url_provider=lambda: "", watcher=watcher)

            self.assertEqual(svc.predict_tier({"prompt": "watch this course slides only"}), "instant")
            r1 = svc.run({"prompt": "watch this course slides only"})
            self.assertTrue(r1["ok"])
            self.assertFalse(r1["watch"]["captureAudio"])
            self.assertTrue(watcher.active)

            r2 = svc.run({"prompt": "stop taking notes"})
            self.assertTrue(r2["ok"])
            self.assertFalse(watcher.active)
            self.assertTrue(Path(r2["watch"]["outputPath"]).is_file())

    def test_mcp_exposes_watch_tools_for_external_agents(self) -> None:
        from doji_linux import mcp_server

        names = {t["name"] for t in mcp_server.TOOLS}
        for tool in ("watch_start", "watch_status", "watch_stop"):
            self.assertIn(tool, names)
            self.assertIn(tool, mcp_server.TOOL_TO_PATH)

    def test_takeaways_only_clean_title_fence_unwrap_and_text_only_synthesis(self) -> None:
        # Strips noisy browser / tab-count / YouTube suffixes and zero-width spaces.
        self.assertEqual(
            _clean_title("We gotta talk about T3 Code - YouTube and 5 more pages - Personal 2 - Microsoft\u200b Edge"),
            "We gotta talk about T3 Code",
        )
        self.assertEqual(_clean_title("Rust Ownership Course - YouTube"), "Rust Ownership Course")
        self.assertEqual(_clean_title("   "), "Course Notes")

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            desktop = _FakeDesktop(tmp, [(20, 40, 200)])
            audio_data = _tone_pcm(1.5, amplitude=4000) + _silence_pcm(0.4)
            watcher = CourseWatcher(
                desktop=desktop,
                transcribe=lambda pcm: "First key takeaway sentence. Verbose filler sentence that should stay out.",
                ocr=None,
                audio_stream_factory=lambda: io.BytesIO(audio_data),
                synthesize=lambda prompt, sess: "```markdown\n# Rust Ownership Course\n\n## Key Takeaways\n\n- **[00:00]** Ownership transfers on assignment.\n```",
                notes_dir=tmp / "Notes",
                min_chunk_seconds=1.0,
                chunk_seconds=1.2,
                max_chunk_seconds=2.0,
                slide_interval=0.5,
            )
            started = watcher.start()
            out_file = Path(started["outputPath"])
            time.sleep(0.35)
            # Live notes file must NOT dump verbatim transcript lines while watching.
            live_md = out_file.read_text(encoding="utf-8")
            self.assertNotIn("Verbose filler sentence", live_md)
            self.assertNotIn("## Transcript", live_md)

            stopped = watcher.stop()
            final_md = Path(stopped["outputPath"]).read_text(encoding="utf-8")
            self.assertTrue(stopped["synthesized"])
            self.assertFalse(final_md.startswith("```"))
            self.assertIn("## Key Takeaways", final_md)
            self.assertNotIn("## Transcript", final_md)

        # Verify CodingAgentPlanner.run(tier_override="answer", text_only=True) skips desktop snapshot & fast engine.
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            desktop = _FakeDesktop(tmp, [(20, 40, 200)])
            desktop.cursor = type(
                "C",
                (),
                {
                    "begin_run": lambda self, cursor=None: {"id": "c1"},
                    "finish_run": lambda self, cid, ok=True, summary="", **kw: finished.append(summary),
                    "failure": lambda self, *a, **kw: None,
                    "thinking": lambda self, *a, **kw: None,
                },
            )()
            finished: list[str] = []
            observed = {"n": 0}
            desktop.observe_desktop = lambda **kw: (observed.__setitem__("n", observed["n"] + 1), {})[1]

            from doji_linux.usage_ledger import UsageLedger

            class _FakeFast:
                called = False

                def available(self) -> bool:
                    return True

                def run(self, *a: Any, **kw: Any) -> Any:
                    self.called = True
                    raise AssertionError("fast engine must not run when text_only=True")

            fast = _FakeFast()
            planner = CodingAgentPlanner(
                desktop=desktop,
                base_url_provider=lambda: "http://127.0.0.1:4747",
                fast_engine=fast,
                usage_ledger=UsageLedger(path=tmp / "usage.json"),
                watch_context_provider=lambda: "SHOULD_NOT_BE_INJECTED",
            )
            captured_prompts: list[str] = []

            def _fake_run_agent(agent_id, binary, agent_prompt, settings, selected_window, cid, steps, warnings, on_delta, profile):
                full_p, shot = planner.build_context_prompt(agent_prompt, selected_window, settings, include_http_hint=True, tier=profile.tier)
                captured_prompts.append(full_p)
                self.assertIsNone(shot)
                return "# Title\n\n## Key Takeaways\n\n- Clean bullet."

            with patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True), \
                 patch("doji_linux.agent.coding_agent_planner.shutil.which", return_value="/usr/bin/agy"), \
                 patch.object(planner, "_run_agent", side_effect=_fake_run_agent):
                settings = DojiSettings(codingAgent="agy", screenEngine="fast")
                res = planner.run(
                    "Summarize desktop screen and video into key takeaways",
                    settings,
                    tier_override="answer",
                    text_only=True,
                )

            self.assertTrue(res["ok"])
            self.assertEqual(res["tier"], "answer")
            self.assertFalse(fast.called)
            self.assertEqual(observed["n"], 0)
            self.assertEqual(finished, [""])  # never speaks raw Markdown aloud via cursor.finish_run
            self.assertTrue(captured_prompts)
            self.assertNotIn("SHOULD_NOT_BE_INJECTED", captured_prompts[0])
            self.assertNotIn("curl-auth", captured_prompts[0])


if __name__ == "__main__":
    unittest.main()
