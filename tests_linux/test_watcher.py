"""Hermetic unit tests for CourseWatcher (slide diffing, desktop audio chunking, Private Mode, synthesis, and routes)."""

from __future__ import annotations

import array
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

from PIL import Image

from doji_linux.agent.service import AgentRouteService, parse_watch_command
from doji_linux.config import SettingsStore
from doji_linux.private_mode import PrivateMode
from doji_linux.run_gate import RunGate
from doji_linux.watcher import CourseWatcher, _frame_diff, _image_fingerprint, _pcm_rms


def _make_image(path: Path, color: tuple[int, int, int]) -> Path:
    img = Image.new("RGB", (64, 36), color=color)
    img.save(path, format="JPEG")
    return path


def _tone_pcm(seconds: float, amplitude: int = 3000) -> bytes:
    n = int(16000 * seconds)
    samples = array.array("h", [amplitude if (i // 16) % 2 == 0 else -amplitude for i in range(n)])
    return samples.tobytes()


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
                    "title": "Rust Ownership Course - YouTube",
                }
            ]
        )
        self.screenshots = _FakeScreenshots(tmp, colors)
        self.gate = RunGate()
        self.privacy = PrivateMode(self)
        self.privacy.setting = lambda: private_app
        self.cursor = type("C", (), {"emit": lambda *a, **kw: None})()


class TestCourseWatcher(unittest.TestCase):
    def test_parse_watch_command(self) -> None:
        self.assertEqual(parse_watch_command("watch this course and take notes"), ("start", {}))
        self.assertEqual(parse_watch_command("take notes of the course i am watching"), ("start", {}))
        self.assertEqual(
            parse_watch_command("watch my screen and take notes save to ~/Notes/rust.md"),
            ("start", {"outputPath": "~/Notes/rust.md"}),
        )
        self.assertEqual(parse_watch_command("stop taking notes"), ("stop", {}))
        self.assertEqual(parse_watch_command("stop watching"), ("stop", {}))
        self.assertEqual(parse_watch_command("watch status"), ("status", {}))
        self.assertIsNone(parse_watch_command("open firefox"))
        self.assertIsNone(parse_watch_command("what is the weather"))

    def test_slide_diff_and_audio_synthesis(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            # 2 identical blue slides, then 1 bright yellow slide -> should keep exactly 2 slides.
            desktop = _FakeDesktop(tmp, [(20, 40, 200), (20, 40, 200), (240, 230, 30)])
            audio_data = _tone_pcm(2.5, amplitude=4000)
            events: list[tuple[str, dict[str, Any]]] = []
            synthesized_prompts: list[str] = []

            watcher = CourseWatcher(
                desktop=desktop,
                transcribe=lambda pcm: "Ownership ensures memory safety without garbage collection.",
                audio_stream_factory=lambda: io.BytesIO(audio_data),
                synthesize=lambda prompt, sess: (synthesized_prompts.append(prompt), "# Rust Notes\n\n## Summary\n- Ownership is key.")[1],
                emit=lambda kind, **kw: events.append((kind, kw)),
                notes_dir=tmp / "Notes",
                chunk_seconds=1.5,
                slide_interval=0.2,
            )

            started = watcher.start()
            self.assertTrue(started["ok"])
            self.assertTrue(started["active"])
            self.assertTrue(started["captureAudio"])

            # Wait briefly for at least 3 slide ticks and audio stream EOF.
            time.sleep(0.75)
            stopped = watcher.stop()

            self.assertTrue(stopped["ok"])
            self.assertFalse(stopped["active"])
            self.assertTrue(stopped["synthesized"])
            self.assertEqual(stopped["slideCount"], 2)
            self.assertGreaterEqual(stopped["transcriptCount"], 1)
            out_file = Path(stopped["outputPath"])
            self.assertTrue(out_file.is_file())
            self.assertIn("# Rust Notes", out_file.read_text(encoding="utf-8"))
            self.assertTrue(synthesized_prompts)
            self.assertIn("Ownership ensures memory safety", synthesized_prompts[0])
            self.assertTrue(any(k == "watch" and kw.get("active") is True for k, kw in events))
            self.assertTrue(any(k == "watch" and kw.get("active") is False for k, kw in events))

    def test_silence_is_skipped_and_fallback_markdown_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            desktop = _FakeDesktop(tmp, [(10, 10, 10)])
            called = {"n": 0}
            silent_pcm = bytes(16000 * 2 * 2)  # 2 seconds of pure silence

            watcher = CourseWatcher(
                desktop=desktop,
                transcribe=lambda pcm: (called.__setitem__("n", called["n"] + 1), "should not run")[1],
                audio_stream_factory=lambda: io.BytesIO(silent_pcm),
                synthesize=None,
                notes_dir=tmp / "Notes",
                chunk_seconds=1.0,
                slide_interval=0.2,
            )
            watcher.start(output_path=str(tmp / "Notes" / "custom.md"))
            time.sleep(0.35)
            res = watcher.stop()

            self.assertEqual(called["n"], 0)
            self.assertFalse(res["synthesized"])
            self.assertEqual(Path(res["outputPath"]), (tmp / "Notes" / "custom.md").resolve())
            content = Path(res["outputPath"]).read_text(encoding="utf-8")
            self.assertIn("## Captured Slides", content)
            self.assertEqual(res["slideCount"], 1)

    def test_private_mode_blocks_other_apps(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            desktop = _FakeDesktop(tmp, [(0, 0, 0)], private_app="firefox")
            watcher = CourseWatcher(desktop=desktop, notes_dir=tmp / "Notes")
            res = watcher.start()
            self.assertFalse(res["ok"])
            self.assertFalse(res["active"])
            self.assertIn("Private mode", res["summary"])

    def test_agent_service_routes_watch_prompts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            desktop = _FakeDesktop(tmp, [(50, 50, 50)])
            watcher = CourseWatcher(desktop=desktop, notes_dir=tmp / "Notes", slide_interval=0.5)
            store = SettingsStore(path=tmp / "settings.json")
            svc = AgentRouteService(desktop=desktop, settings_store=store, base_url_provider=lambda: "", watcher=watcher)

            self.assertEqual(svc.predict_tier({"prompt": "watch this course and take notes"}), "instant")
            r1 = svc.run({"prompt": "watch this course and take notes"})
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["tier"], "instant")
            self.assertTrue(watcher.active)

            r2 = svc.run({"prompt": "stop taking notes"})
            self.assertTrue(r2["ok"])
            self.assertFalse(watcher.active)
            self.assertTrue(Path(r2["watch"]["outputPath"]).is_file())

    def test_pcm_rms_and_fingerprint_helpers(self) -> None:
        self.assertEqual(_pcm_rms(b""), 0.0)
        self.assertGreater(_pcm_rms(_tone_pcm(0.1, 2000)), 1500.0)
        with tempfile.TemporaryDirectory() as tmpdir:
            p1 = _make_image(Path(tmpdir) / "a.jpg", (0, 0, 0))
            p2 = _make_image(Path(tmpdir) / "b.jpg", (255, 255, 255))
            fp1, fp2 = _image_fingerprint(p1), _image_fingerprint(p2)
            self.assertEqual(_frame_diff(fp1, fp1), 0.0)
            self.assertGreater(_frame_diff(fp1, fp2), 200.0)


if __name__ == "__main__":
    unittest.main()
