"""Watch a video course or window, capture changed slides and desktop audio locally, and save Markdown notes.

Audio comes from the default PipeWire/PulseAudio output monitor (never the microphone) and is
transcribed locally via Doji's existing Whisper worker (stt.py). Screenshots are diffed locally
with Pillow so only genuinely new slides or code views are kept. Raw notes are appended to disk as
the session runs; when the user stops watching, Doji synthesizes clean Markdown notes with their
configured model (falling back cleanly to the structured transcript + slide links).
"""

from __future__ import annotations

import array
import contextlib
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .branding import CONTRACT_VERSION, IS_MAC

SAMPLE_RATE = 16000
_BYTES_PER_SECOND = SAMPLE_RATE * 2
DEFAULT_CHUNK_SECONDS = 20.0
MIN_FLUSH_SECONDS = 2.0
DEFAULT_SLIDE_INTERVAL = 5.0
DEFAULT_SLIDE_DIFF = 6.0
DEFAULT_SILENCE_RMS = 120.0
_THUMB_SIZE = (32, 18)


def _format_ts(seconds: float) -> str:
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def _slugify(text: str, fallback: str = "course-notes") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return (cleaned[:48].rstrip("-")) or fallback


def _pcm_rms(pcm: bytes) -> float:
    usable = len(pcm) // 2 * 2
    if usable <= 0:
        return 0.0
    samples = array.array("h", pcm[:usable])
    if sys.byteorder == "big":
        samples.byteswap()
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


def _image_fingerprint(path: Path) -> bytes | None:
    """Return a tiny 32x18 grayscale byte buffer for fast local slide-change detection."""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(path) as img:
            return img.convert("L").resize(_THUMB_SIZE).tobytes()
    except OSError:
        return None


def _frame_diff(prev: bytes | None, curr: bytes | None) -> float:
    if prev is None or curr is None or len(prev) != len(curr):
        return 255.0
    if not prev:
        return 0.0
    return sum(abs(a - b) for a, b in zip(prev, curr)) / len(prev)


def system_audio_command() -> list[str] | None:
    """Command that streams desktop output audio as 16 kHz mono s16le PCM to stdout (Linux PipeWire/Pulse)."""
    if IS_MAC:
        return None
    if shutil.which("parec") and shutil.which("pactl"):
        try:
            proc = subprocess.run(
                ["pactl", "get-default-sink"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            sink = proc.stdout.strip()
            if sink:
                return [
                    "parec",
                    "--raw",
                    f"--rate={SAMPLE_RATE}",
                    "--channels=1",
                    "--format=s16le",
                    f"--device={sink}.monitor",
                    "--client-name=Doji",
                ]
        except (OSError, subprocess.SubprocessError):
            pass
    if shutil.which("pw-record"):
        at_once = ["stdbuf", "-o0"] if shutil.which("stdbuf") else []
        return [
            *at_once,
            "pw-record",
            "--raw",
            "--rate",
            str(SAMPLE_RATE),
            "--channels",
            "1",
            "--format",
            "s16",
            "-P",
            '{ stream.capture.sink = true, application.name = "Doji", node.name = "doji-course-audio" }',
            "-",
        ]
    return None


@dataclass
class TranscriptSegment:
    at_seconds: float
    text: str


@dataclass
class SlideCapture:
    at_seconds: float
    path: Path
    diff_score: float


@dataclass
class WatchSession:
    session_id: str
    title: str
    window: dict[str, Any] | None
    output_path: Path
    slides_dir: Path
    started_monotonic: float
    started_wall: float
    capture_audio: bool
    transcripts: list[TranscriptSegment] = field(default_factory=list)
    slides: list[SlideCapture] = field(default_factory=list)
    last_fingerprint: bytes | None = None
    audio_note: str = ""


class CourseWatcher:
    """Watches a screen or window, captures changed slides + desktop audio locally, and writes Markdown notes."""

    def __init__(
        self,
        *,
        desktop: Any,
        transcribe: Callable[[bytes], str] | None = None,
        audio_command: Callable[[], list[str] | None] = system_audio_command,
        audio_stream_factory: Callable[[], Any] | None = None,
        synthesize: Callable[[str, WatchSession], str | None] | None = None,
        emit: Callable[..., Any] | None = None,
        notes_dir: Path | None = None,
        chunk_seconds: float = DEFAULT_CHUNK_SECONDS,
        slide_interval: float = DEFAULT_SLIDE_INTERVAL,
        slide_diff_threshold: float = DEFAULT_SLIDE_DIFF,
        silence_rms: float = DEFAULT_SILENCE_RMS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._desktop = desktop
        self._transcribe = transcribe
        self._audio_command = audio_command
        self._audio_stream_factory = audio_stream_factory
        self._synthesize = synthesize
        self._emit = emit or (lambda *a, **kw: None)
        self._notes_dir = notes_dir
        self._chunk_seconds = max(1.0, float(chunk_seconds))
        self._slide_interval = max(0.2, float(slide_interval))
        self._slide_diff_threshold = float(slide_diff_threshold)
        self._silence_rms = float(silence_rms)
        self._clock = clock

        self._lock = threading.Lock()
        self._session: WatchSession | None = None
        self._stop_event = threading.Event()
        self._audio_proc: subprocess.Popen[bytes] | None = None
        self._threads: list[threading.Thread] = []

    @property
    def active(self) -> bool:
        with self._lock:
            return self._session is not None

    def status(self) -> dict[str, Any]:
        with self._lock:
            sess = self._session
            if sess is None:
                return {"contractVersion": CONTRACT_VERSION, "ok": True, "active": False}
            elapsed = max(0.0, self._clock() - sess.started_monotonic)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": True,
                "active": True,
                "sessionId": sess.session_id,
                "title": sess.title,
                "outputPath": str(sess.output_path),
                "slidesDir": str(sess.slides_dir),
                "startedAt": sess.started_wall,
                "elapsedSeconds": round(elapsed, 1),
                "transcriptCount": len(sess.transcripts),
                "slideCount": len(sess.slides),
                "captureAudio": sess.capture_audio,
                "audioNote": sess.audio_note,
            }

    def _emit_status(self) -> None:
        snap = self.status()
        with contextlib.suppress(Exception):
            self._emit("watch", **{k: v for k, v in snap.items() if k != "contractVersion"})

    def _default_notes_dir(self) -> Path:
        return self._notes_dir or (Path.home() / "Notes")

    def _resolve_target(self, window_ref: str | None) -> tuple[dict[str, Any] | None, str]:
        ref = (window_ref or "").strip()
        if ref:
            win = self._desktop.hyprland.resolve_window(ref)
            return win, str(win.get("title") or win.get("bundleID") or ref)
        active = self._desktop.hyprland.active_window()
        if active:
            # Resolve through list_windows so we get the full window dict expected by screenshots.capture_window.
            addr = str(active.get("address") or "")
            for w in self._desktop.hyprland.list_windows().get("windows", []):
                if addr and w.get("address") == addr:
                    return w, str(w.get("title") or w.get("bundleID") or "Course Notes")
            title = str(active.get("title") or active.get("class") or "Course Notes")
            return None, title
        return None, "Course Notes"

    def _resolve_output_path(self, output_path: str | None, title: str) -> tuple[Path, Path]:
        if output_path and output_path.strip():
            out = Path(os.path.expanduser(output_path.strip())).resolve()
            if out.suffix.lower() != ".md":
                out = out.with_suffix(".md")
            out.parent.mkdir(parents=True, exist_ok=True)
            slides_dir = out.parent / f"{out.stem}-slides"
            return out, slides_dir
        base = self._default_notes_dir()
        base.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
        slug = _slugify(title)
        out = base / f"{stamp}-{slug}.md"
        slides_dir = base / f"{stamp}-{slug}-slides"
        return out, slides_dir

    def start(
        self,
        *,
        window: str | None = None,
        output_path: str | None = None,
        title: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._session is not None:
                snap = self.status()
                return {
                    **snap,
                    "summary": f"Already watching '{self._session.title}' (saving to {self._session.output_path}). Say 'stop taking notes' when you're ready.",
                }

        target_win, detected_title = self._resolve_target(window)
        # Respect Private Mode strictly.
        privacy = getattr(self._desktop, "privacy", None)
        if privacy is not None and privacy.only():
            bundle = str((target_win or {}).get("bundleID") or "")
            if not bundle or not privacy.names(bundle):
                return {
                    "contractVersion": CONTRACT_VERSION,
                    "ok": False,
                    "active": False,
                    "summary": f"Private mode only allows {privacy.name()}. Switch to that app or turn off Private mode first.",
                }

        final_title = (title or "").strip() or detected_title
        out_path, slides_dir = self._resolve_output_path(output_path, final_title)
        slides_dir.mkdir(parents=True, exist_ok=True)

        can_audio = bool(self._transcribe is not None and (self._audio_stream_factory is not None or self._audio_command() is not None))
        audio_note = ""
        if not can_audio:
            if IS_MAC:
                audio_note = "Capturing slides only (system-audio loopback is Linux PipeWire only for now)."
            elif self._transcribe is None:
                audio_note = "Capturing slides only (local Whisper speech isn't set up yet)."
            else:
                audio_note = "Capturing slides only (PipeWire audio monitor unavailable)."

        now_mono = self._clock()
        now_wall = time.time()
        session = WatchSession(
            session_id=f"watch-{int(now_wall)}",
            title=final_title,
            window=target_win,
            output_path=out_path,
            slides_dir=slides_dir,
            started_monotonic=now_mono,
            started_wall=now_wall,
            capture_audio=can_audio,
            audio_note=audio_note,
        )

        # Write the initial live header immediately so the file exists from second 0.
        header = (
            f"# {final_title}\n\n"
            f"- **Started:** {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
            f"- **Status:** Watching live (raw capture; clean notes will be synthesized when stopped)\n\n"
            f"## Live Capture\n\n"
        )
        out_path.write_text(header, encoding="utf-8")

        self._stop_event.clear()
        with self._lock:
            self._session = session
            self._threads = []

        slide_thread = threading.Thread(target=self._slide_loop, args=(session,), name="doji-watch-slides", daemon=True)
        threads = [slide_thread]
        if can_audio:
            audio_thread = threading.Thread(target=self._audio_loop, args=(session,), name="doji-watch-audio", daemon=True)
            threads.append(audio_thread)

        with self._lock:
            self._threads = threads
        for t in threads:
            t.start()

        self._emit_status()
        mode_desc = "slides + desktop audio" if can_audio else "slides only"
        extra = f" {audio_note}" if audio_note else ""
        return {
            **self.status(),
            "summary": f"Watching '{final_title}' ({mode_desc}) and saving notes to {out_path}.{extra} Say 'stop taking notes' when done.",
        }

    def _append_live(self, session: WatchSession, line: str) -> None:
        with self._lock:
            with contextlib.suppress(OSError):
                with session.output_path.open("a", encoding="utf-8") as fh:
                    fh.write(line)

    def _slide_loop(self, session: WatchSession) -> None:
        while not self._stop_event.is_set():
            try:
                self._capture_slide_once(session)
            except Exception:  # noqa: BLE001 - never crash background watcher
                pass
            if self._stop_event.wait(self._slide_interval):
                break

    def _capture_slide_once(self, session: WatchSession) -> None:
        token = f"watch-{len(session.slides) + 1}"
        if session.window is not None:
            shot = self._desktop.screenshots.capture_window(session.window, state_token=token, image_mode="path")
        else:
            shot = self._desktop.screenshots.capture_screen(state_token=token, image_mode="path")
        raw_path = str((shot.get("image") or {}).get("imagePath") or "")
        if not raw_path or not os.path.isfile(raw_path):
            return
        src = Path(raw_path)
        fp = _image_fingerprint(src)
        diff = _frame_diff(session.last_fingerprint, fp)
        if session.last_fingerprint is not None and diff < self._slide_diff_threshold:
            with contextlib.suppress(OSError):
                src.unlink()
            return
        idx = len(session.slides) + 1
        ext = src.suffix or ".jpg"
        dest = session.slides_dir / f"slide-{idx:03d}{ext}"
        try:
            shutil.copy2(src, dest)
        finally:
            with contextlib.suppress(OSError):
                src.unlink()
        elapsed = max(0.0, self._clock() - session.started_monotonic)
        with self._lock:
            session.last_fingerprint = fp
            session.slides.append(SlideCapture(at_seconds=elapsed, path=dest, diff_score=round(diff, 2)))
        rel = os.path.relpath(dest, session.output_path.parent)
        self._append_live(session, f"- **[{_format_ts(elapsed)}]** *Slide {idx} captured* (`{rel}`)\n")
        self._emit_status()

    def _audio_loop(self, session: WatchSession) -> None:
        stream: Any = None
        proc: subprocess.Popen[bytes] | None = None
        try:
            if self._audio_stream_factory is not None:
                stream = self._audio_stream_factory()
            else:
                cmd = self._audio_command()
                if not cmd:
                    return
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
                with self._lock:
                    self._audio_proc = proc
                stream = proc.stdout
            if stream is None:
                return

            chunk_bytes = int(self._chunk_seconds * _BYTES_PER_SECOND)
            min_flush_bytes = int(MIN_FLUSH_SECONDS * _BYTES_PER_SECOND)
            buf = bytearray()
            chunk_start = max(0.0, self._clock() - session.started_monotonic)

            while not self._stop_event.is_set():
                data = stream.read(4096)
                if not data:
                    break
                if not buf:
                    chunk_start = max(0.0, self._clock() - session.started_monotonic)
                buf.extend(data)
                if len(buf) >= chunk_bytes:
                    self._flush_audio(session, bytes(buf), chunk_start)
                    buf.clear()

            if len(buf) >= min_flush_bytes:
                self._flush_audio(session, bytes(buf), chunk_start)
        except Exception:  # noqa: BLE001 - best-effort audio capture
            pass
        finally:
            if proc is not None:
                with contextlib.suppress(OSError):
                    proc.terminate()
                with contextlib.suppress(OSError, subprocess.SubprocessError):
                    proc.wait(timeout=2.0)
                with self._lock:
                    if self._audio_proc is proc:
                        self._audio_proc = None
            if stream is not None and proc is None:
                with contextlib.suppress(Exception):
                    stream.close()

    def _flush_audio(self, session: WatchSession, pcm: bytes, at_seconds: float) -> None:
        if self._transcribe is None:
            return
        if _pcm_rms(pcm) < self._silence_rms:
            return
        text = (self._transcribe(pcm) or "").strip()
        if not text:
            return
        with self._lock:
            session.transcripts.append(TranscriptSegment(at_seconds=at_seconds, text=text))
        self._append_live(session, f"- **[{_format_ts(at_seconds)}]** {text}\n")
        self._emit_status()

    def _build_synthesis_prompt(self, session: WatchSession) -> str:
        lines = [
            f"You are writing clean, structured study notes in Markdown for a course/video titled: {session.title}",
            "Use the timestamped desktop audio transcript and captured slide list below.",
            "Produce ONLY the final Markdown document with:",
            "- `# <Title>`",
            "- `## Summary` (2-4 bullet points)",
            "- `## Key Notes` (grouped by topic with `[MM:SS]` timestamps, clear explanations, and any code/commands mentioned)",
            "- `## Captured Slides` (keep the relative markdown image links for important slides)",
            "Be accurate to the transcript. Do not invent facts that weren't in the transcript or slides.",
            "",
            "### Transcript",
        ]
        if session.transcripts:
            for seg in session.transcripts:
                lines.append(f"[{_format_ts(seg.at_seconds)}] {seg.text}")
        else:
            lines.append("(No spoken audio transcript captured.)")
        lines.append("")
        lines.append("### Captured Slides")
        if session.slides:
            for idx, sl in enumerate(session.slides, 1):
                rel = os.path.relpath(sl.path, session.output_path.parent)
                lines.append(f"- [{_format_ts(sl.at_seconds)}] Slide {idx}: ![Slide {idx}]({rel})")
        else:
            lines.append("(No slide changes captured.)")
        return "\n".join(lines)

    def _fallback_markdown(self, session: WatchSession, duration_seconds: float) -> str:
        out = [
            f"# {session.title}",
            "",
            f"- **Date:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            f"- **Duration:** {_format_ts(duration_seconds)}",
            f"- **Slides captured:** {len(session.slides)}",
            f"- **Transcript segments:** {len(session.transcripts)}",
            "",
            "## Transcript",
            "",
        ]
        if session.transcripts:
            for seg in session.transcripts:
                out.append(f"- **[{_format_ts(seg.at_seconds)}]** {seg.text}")
        else:
            out.append("_No audio transcript was captured._")
        if session.slides:
            out.extend(["", "## Captured Slides", ""])
            for idx, sl in enumerate(session.slides, 1):
                rel = os.path.relpath(sl.path, session.output_path.parent)
                out.append(f"### Slide {idx} ({_format_ts(sl.at_seconds)})")
                out.append(f"![Slide {idx}]({rel})")
                out.append("")
        return "\n".join(out).rstrip() + "\n"

    def stop(self) -> dict[str, Any]:
        with self._lock:
            session = self._session
            if session is None:
                return {
                    "contractVersion": CONTRACT_VERSION,
                    "ok": True,
                    "active": False,
                    "summary": "Doji isn't watching anything right now.",
                }
            threads = list(self._threads)
            proc = self._audio_proc

        self._stop_event.set()
        if proc is not None:
            with contextlib.suppress(OSError):
                proc.terminate()
        for t in threads:
            t.join(timeout=8.0)

        duration = max(0.0, self._clock() - session.started_monotonic)

        with self._lock:
            self._session = None
            self._threads = []
            self._audio_proc = None

        self._emit_status()

        synthesized = False
        markdown = ""
        if self._synthesize is not None and (session.transcripts or session.slides):
            try:
                prompt = self._build_synthesis_prompt(session)
                candidate = (self._synthesize(prompt, session) or "").strip()
                if candidate:
                    markdown = candidate + "\n"
                    synthesized = True
            except Exception:  # noqa: BLE001 - fall back to structured raw notes
                markdown = ""

        if not markdown:
            markdown = self._fallback_markdown(session, duration)

        session.output_path.write_text(markdown, encoding="utf-8")
        how = "Synthesized" if synthesized else "Saved"
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": True,
            "active": False,
            "sessionId": session.session_id,
            "title": session.title,
            "outputPath": str(session.output_path),
            "slidesDir": str(session.slides_dir),
            "durationSeconds": round(duration, 1),
            "slideCount": len(session.slides),
            "transcriptCount": len(session.transcripts),
            "synthesized": synthesized,
            "summary": (
                f"{how} course notes to {session.output_path} "
                f"({len(session.slides)} slides, {len(session.transcripts)} transcript segments, {_format_ts(duration)})."
            ),
        }

    def close(self) -> None:
        if self.active:
            with contextlib.suppress(Exception):
                self.stop()
