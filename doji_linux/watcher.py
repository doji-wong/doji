"""Watch a video course or window, capture changed slides and desktop audio locally, and save Markdown notes.

Bridges all six core requirements cleanly on Linux (PipeWire) and macOS (ScreenCaptureKit):
1. Slide text/code extraction: runs local OCR (tesseract when installed) on each saved slide and
   passes both extracted slide text and saved slide paths to the synthesis prompt.
2. Pause-aware audio chunking: accumulates 12-25s PCM windows and cuts at natural silence pauses
   (or the quietest 200ms frame in the trailing 3s) instead of chopping mid-word.
3. App-targeted & sink-resilient audio: targets the course app's PipeWire playback stream when
   present, falling back to dynamic default-sink capture (`stream.capture.sink = true`) so output
   switches (speakers <-> Bluetooth) never stall recording; on macOS uses ScreenCaptureKit audio.
4. Smart slide capture: masks bottom 10% player progress bars during diffing, debounces active
   motion/scrolling until the screen settles, enforces a cooldown, and caps total frames per session.
5. Live mid-lecture recall: exposes rolling timestamped transcript + slide OCR via `live_context()`
   so questions asked mid-course automatically know what was covered minutes earlier.
6. Efficiency & parity: skips silent audio via RMS, supports `slides_only` low-power mode, and
   supports macOS native ScreenCaptureKit system-audio streams via `audio_stream_factory`.
"""

from __future__ import annotations

import array
import contextlib
import json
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
DEFAULT_MIN_CHUNK_SECONDS = 12.0
DEFAULT_CHUNK_SECONDS = 20.0
DEFAULT_MAX_CHUNK_SECONDS = 25.0
DEFAULT_PAUSE_SECONDS = 0.35
DEFAULT_FRAME_SECONDS = 0.20
MIN_FLUSH_SECONDS = 2.0
DEFAULT_SLIDE_INTERVAL = 5.0
DEFAULT_SLIDE_DIFF = 6.0
DEFAULT_MOTION_THRESHOLD = 8.0
DEFAULT_MIN_SLIDE_GAP = 10.0
DEFAULT_MAX_SLIDES = 60
DEFAULT_SILENCE_RMS = 120.0
MAX_OCR_CHARS = 1200
_THUMB_SIZE = (32, 18)


def _format_ts(seconds: float) -> str:
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def _clean_title(title: str) -> str:
    """Strip noisy browser suffixes like ' - YouTube and 5 more pages - Personal 2 - Microsoft Edge'."""
    text = (title or "").replace("\u200b", "").strip()
    text = re.sub(r"\s+and\s+\d+\s+more\s+pages?\b.*$", "", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\s*[-—|]\s*(?:Personal(?:\s+\d+)?|Work|Profile\s+\d+|Microsoft\s+Edge|Google\s+Chrome|Mozilla\s+Firefox|Brave|Safari|Arc|Chromium).*$",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\s*[-—|]\s*YouTube\s*$", "", text, flags=re.IGNORECASE)
    return text.strip() or "Course Notes"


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
    """Return a 32x18 grayscale byte buffer of the top 90% of the frame (masking video seek bars)."""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(path) as img:
            w, h = img.size
            crop_h = max(1, int(h * 0.90)) if h >= 20 else h
            region = img.crop((0, 0, w, crop_h))
            return region.convert("L").resize(_THUMB_SIZE).tobytes()
    except OSError:
        return None


def _frame_diff(prev: bytes | None, curr: bytes | None) -> float:
    if prev is None or curr is None or len(prev) != len(curr):
        return 255.0
    if not prev:
        return 0.0
    return sum(abs(a - b) for a, b in zip(prev, curr)) / len(prev)


def ocr_image(path: Path, timeout: float = 6.0) -> str:
    """Extract on-screen text/code locally with tesseract when available; empty string otherwise."""
    exe = shutil.which("tesseract")
    if not exe or not path.is_file():
        return ""
    try:
        proc = subprocess.run(
            [exe, str(path), "stdout", "--psm", "6"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            return ""
        lines = [line.rstrip() for line in proc.stdout.splitlines() if line.strip()]
        text = "\n".join(lines).strip()
        if len(text) > MAX_OCR_CHARS:
            text = text[: MAX_OCR_CHARS - 3].rstrip() + "..."
        return text
    except (OSError, subprocess.SubprocessError):
        return ""


def _split_audio_chunk(
    buf: bytes,
    *,
    min_bytes: int,
    max_bytes: int,
    silence_rms: float,
    pause_bytes: int,
    frame_bytes: int,
) -> tuple[bytes, bytes] | None:
    """Return (chunk_to_transcribe, remainder) when a natural pause or max ceiling is reached, else None."""
    n = len(buf)
    if n < min_bytes:
        return None

    # 1. Natural pause at the trailing edge: cut right here cleanly.
    if pause_bytes > 0 and n >= pause_bytes:
        tail = buf[n - pause_bytes :]
        if _pcm_rms(tail) < silence_rms:
            return buf, b""

    # 2. Still under max ceiling: wait for a pause.
    if n < max_bytes:
        return None

    # 3. Speaker talked continuously up to max ceiling: cut at the quietest frame in the last 3s
    #    and carry the remainder forward so no word is chopped off.
    step = max(2, frame_bytes // 2 * 2)
    search_start = max(min_bytes, n - int(3.0 * _BYTES_PER_SECOND))
    search_start = (search_start // 2) * 2
    best_pos = n
    best_rms = float("inf")
    pos = search_start
    while pos + step <= n:
        r = _pcm_rms(buf[pos : pos + step])
        if r < best_rms:
            best_rms = r
            best_pos = pos + (step // 2 // 2 * 2)
        pos += step
    if best_pos <= 0 or best_pos >= n:
        return buf, b""
    return buf[:best_pos], buf[best_pos:]


def _norm_token(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def find_pulse_app_stream(window: dict[str, Any] | None, *, dump_json: str | None = None) -> int | None:
    """Find the PipeWire/PulseAudio sink-input index belonging to `window` (for safe `parec --monitor-stream`)."""
    if IS_MAC or not window:
        return None
    raw = dump_json
    if raw is None:
        if not shutil.which("pactl"):
            return None
        try:
            proc = subprocess.run(
                ["pactl", "-f", "json", "list", "sink-inputs"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            if proc.returncode != 0:
                return None
            raw = proc.stdout
        except (OSError, subprocess.SubprocessError):
            return None
    try:
        items = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(items, list):
        return None

    target_pid = str(window.get("pid") or "").strip()
    bundle = _norm_token(window.get("bundleID"))
    aliases = {bundle} if bundle else set()
    if "edge" in bundle:
        aliases.update({"msedge", "microsoftedge", "edge"})
    elif "chrome" in bundle:
        aliases.update({"chrome", "googlechrome", "chromium"})
    elif "firefox" in bundle:
        aliases.update({"firefox", "librewolf"})

    pid_match: int | None = None
    name_match: int | None = None
    for item in items:
        if not isinstance(item, dict):
            continue
        idx = item.get("index")
        if not isinstance(idx, int):
            continue
        props = item.get("properties") or {}
        if target_pid and str(props.get("application.process.id") or "").strip() == target_pid:
            pid_match = idx
            break
        candidates = {
            _norm_token(props.get("application.name")),
            _norm_token(props.get("application.icon_name")),
            _norm_token(props.get("application.process.binary")),
            _norm_token(props.get("node.name")),
        }
        if aliases and any(a and c and (a in c or c in a) for a in aliases for c in candidates):
            name_match = idx
    return pid_match if pid_match is not None else name_match


def _dynamic_sink_audio_command() -> tuple[list[str] | None, str]:
    """Capture the default output monitor without ever touching a microphone or switching Bluetooth A2DP to HFP."""
    if IS_MAC:
        return None, "none"
    if shutil.which("pw-record"):
        at_once = ["stdbuf", "-o0"] if shutil.which("stdbuf") else []
        # Both `stream.capture.sink = true` AND `stream.monitor = true` are required:
        # without `stream.monitor = true`, WirePlumber's autoswitch-bluetooth-profile.lua
        # treats the capture stream as a voice call and drops Bluetooth headsets from A2DP into HFP mono.
        return (
            [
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
                '{ stream.capture.sink = true, stream.monitor = true, application.name = "Doji", node.name = "doji-course-audio" }',
                "-",
            ],
            "system",
        )
    if shutil.which("parec"):
        return (
            [
                "parec",
                "--raw",
                f"--rate={SAMPLE_RATE}",
                "--channels=1",
                "--format=s16le",
                "--device=@DEFAULT_MONITOR@",
                "--client-name=Doji",
            ],
            "system",
        )
    return None, "none"


def system_audio_command(window: dict[str, Any] | None = None) -> tuple[list[str] | None, str]:
    """Return (command, scope) streaming 16 kHz mono s16le PCM to stdout safely (never switching Bluetooth to HFP).

    scope is 'app' (isolated playback monitor via `parec --monitor-stream`), 'system' (dynamic sink monitor), or 'none'.
    """
    if IS_MAC:
        return None, "none"
    if shutil.which("parec"):
        stream_idx = find_pulse_app_stream(window)
        if stream_idx is not None:
            return (
                [
                    "parec",
                    "--raw",
                    f"--rate={SAMPLE_RATE}",
                    "--channels=1",
                    "--format=s16le",
                    f"--monitor-stream={stream_idx}",
                    "--client-name=Doji",
                ],
                "app",
            )
    return _dynamic_sink_audio_command()


@dataclass
class TranscriptSegment:
    at_seconds: float
    text: str


@dataclass
class SlideCapture:
    at_seconds: float
    path: Path
    diff_score: float
    ocr_text: str = ""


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
    audio_scope: str = "none"
    transcripts: list[TranscriptSegment] = field(default_factory=list)
    slides: list[SlideCapture] = field(default_factory=list)
    last_fingerprint: bytes | None = None
    last_poll_fingerprint: bytes | None = None
    last_slide_monotonic: float = float("-inf")
    slide_cap_reached: bool = False
    audio_note: str = ""


class CourseWatcher:
    """Watches a screen or window, captures changed slides + desktop audio locally, and writes Markdown notes."""

    def __init__(
        self,
        *,
        desktop: Any,
        transcribe: Callable[[bytes], str] | None = None,
        ocr: Callable[[Path], str] | None = ocr_image,
        audio_command: Callable[[dict[str, Any] | None], tuple[list[str] | None, str]] = system_audio_command,
        audio_stream_factory: Callable[..., Any] | None = None,
        synthesize: Callable[[str, WatchSession], str | None] | None = None,
        emit: Callable[..., Any] | None = None,
        notes_dir: Path | None = None,
        min_chunk_seconds: float = DEFAULT_MIN_CHUNK_SECONDS,
        chunk_seconds: float = DEFAULT_CHUNK_SECONDS,
        max_chunk_seconds: float = DEFAULT_MAX_CHUNK_SECONDS,
        pause_seconds: float = DEFAULT_PAUSE_SECONDS,
        slide_interval: float = DEFAULT_SLIDE_INTERVAL,
        slide_diff_threshold: float = DEFAULT_SLIDE_DIFF,
        motion_threshold: float = DEFAULT_MOTION_THRESHOLD,
        min_slide_gap_seconds: float = DEFAULT_MIN_SLIDE_GAP,
        max_slides: int = DEFAULT_MAX_SLIDES,
        silence_rms: float = DEFAULT_SILENCE_RMS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._desktop = desktop
        self._transcribe = transcribe
        self._ocr = ocr
        self._audio_command = audio_command
        self._audio_stream_factory = audio_stream_factory
        self._synthesize = synthesize
        self._emit = emit or (lambda *a, **kw: None)
        self._notes_dir = notes_dir
        self._min_chunk_seconds = max(0.5, min(float(min_chunk_seconds), float(chunk_seconds)))
        self._chunk_seconds = max(self._min_chunk_seconds, float(chunk_seconds))
        self._max_chunk_seconds = max(self._chunk_seconds, float(max_chunk_seconds))
        self._pause_seconds = max(0.0, float(pause_seconds))
        self._slide_interval = max(0.05, float(slide_interval))
        self._slide_diff_threshold = float(slide_diff_threshold)
        self._motion_threshold = float(motion_threshold)
        self._min_slide_gap = max(0.0, float(min_slide_gap_seconds))
        self._max_slides = max(1, int(max_slides))
        self._silence_rms = float(silence_rms)
        self._clock = clock

        self._lock = threading.Lock()
        self._session: WatchSession | None = None
        self._stop_event = threading.Event()
        self._audio_proc: subprocess.Popen[bytes] | None = None
        self._audio_stream: Any = None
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
                "slideCapReached": sess.slide_cap_reached,
                "captureAudio": sess.capture_audio,
                "audioScope": sess.audio_scope,
                "audioNote": sess.audio_note,
            }

    def live_context(self, max_chars: int = 4000) -> str:
        """Return rolling timestamped transcript + slide OCR while watching, for mid-lecture Q&A."""
        with self._lock:
            sess = self._session
            if sess is None:
                return ""
            elapsed = max(0.0, self._clock() - sess.started_monotonic)
            title = sess.title
            output_path = str(sess.output_path)
            transcripts = list(sess.transcripts)
            slides = list(sess.slides)

        header = (
            f"Active course watch session: {title} (elapsed {_format_ts(elapsed)}, notes file: {output_path})\n"
            "Use this live transcript and slide OCR to answer questions about what was covered earlier in the video. "
            "If OCR on a slide looks incomplete or shows a diagram/code, inspect the slide image file directly.\n"
        )
        parts: list[str] = []
        if slides:
            recent_slides = slides[-6:]
            slide_lines = ["Recent captured slides:"]
            for idx_offset, sl in enumerate(recent_slides, len(slides) - len(recent_slides) + 1):
                snippet = " ".join(sl.ocr_text.split())[:220] if sl.ocr_text else "(no OCR text)"
                slide_lines.append(f"- [{_format_ts(sl.at_seconds)}] Slide {idx_offset} ({sl.path}): {snippet}")
            parts.append("\n".join(slide_lines))

        if transcripts:
            budget = max(400, max_chars - len(header) - sum(len(p) for p in parts) - 64)
            selected: list[str] = []
            used = 0
            for seg in reversed(transcripts):
                line = f"[{_format_ts(seg.at_seconds)}] {seg.text}"
                if used + len(line) + 1 > budget and selected:
                    break
                selected.append(line)
                used += len(line) + 1
            selected.reverse()
            parts.append("Recent audio transcript:\n" + "\n".join(selected))

        if not parts:
            return header + "(Just started — no transcript or slides captured yet.)\n"
        return header + "\n".join(parts) + "\n"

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

    def _resolve_audio_source(self, target_win: dict[str, Any] | None) -> tuple[list[str] | None, str]:
        result = self._audio_command(target_win)
        if isinstance(result, tuple):
            return result
        return result, ("system" if result else "none")

    def start(
        self,
        *,
        window: str | None = None,
        output_path: str | None = None,
        title: str | None = None,
        slides_only: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if self._session is not None:
                snap = self.status()
                return {
                    **snap,
                    "summary": f"Already watching '{self._session.title}' (saving to {self._session.output_path}). Say 'stop taking notes' when you're ready.",
                }

        target_win, detected_title = self._resolve_target(window)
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

        final_title = _clean_title((title or "").strip() or detected_title)
        out_path, slides_dir = self._resolve_output_path(output_path, final_title)
        slides_dir.mkdir(parents=True, exist_ok=True)

        audio_cmd: list[str] | None = None
        audio_scope = "none"
        can_audio = False
        audio_note = ""
        if slides_only:
            audio_note = "Low-power slides-only mode."
        elif self._transcribe is None:
            audio_note = "Capturing slides only (local Whisper speech isn't set up yet)."
        elif self._audio_stream_factory is not None:
            can_audio = True
            audio_scope = "app" if (target_win and target_win.get("pid")) else "system"
        else:
            audio_cmd, audio_scope = self._resolve_audio_source(target_win)
            can_audio = audio_cmd is not None
            if not can_audio:
                audio_note = (
                    "Capturing slides only (macOS ScreenCaptureKit audio requires Screen Recording permission)."
                    if IS_MAC
                    else "Capturing slides only (PipeWire audio monitor unavailable)."
                )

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
            audio_scope=audio_scope,
            audio_note=audio_note,
        )

        header = (
            f"# {final_title}\n\n"
            f"- **Started:** {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
            f"- **Audio:** {audio_scope if can_audio else 'off'}\n"
            f"- **Status:** Watching live (key takeaways will be written here when stopped)\n"
        )
        out_path.write_text(header, encoding="utf-8")

        self._stop_event.clear()
        with self._lock:
            self._session = session
            self._threads = []

        slide_thread = threading.Thread(target=self._slide_loop, args=(session,), name="doji-watch-slides", daemon=True)
        threads = [slide_thread]
        if can_audio:
            audio_thread = threading.Thread(
                target=self._audio_loop, args=(session, audio_cmd), name="doji-watch-audio", daemon=True
            )
            threads.append(audio_thread)

        with self._lock:
            self._threads = threads
        for t in threads:
            t.start()

        self._emit_status()
        if can_audio:
            mode_desc = "slides + app audio" if audio_scope == "app" else "slides + desktop audio"
        else:
            mode_desc = "slides only"
        extra = f" {audio_note}" if audio_note else ""
        return {
            **self.status(),
            "summary": f"Watching '{final_title}' ({mode_desc}) and saving notes to {out_path}.{extra} Say 'stop taking notes' when done.",
        }

    def _slide_loop(self, session: WatchSession) -> None:
        while not self._stop_event.is_set():
            try:
                self._capture_slide_once(session)
            except Exception:  # noqa: BLE001 - never crash background watcher
                pass
            if self._stop_event.wait(self._slide_interval):
                break

    def _capture_slide_once(self, session: WatchSession) -> None:
        with self._lock:
            if len(session.slides) >= self._max_slides:
                if not session.slide_cap_reached:
                    session.slide_cap_reached = True
                    self._emit_status()
                return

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
        now = self._clock()

        with self._lock:
            prev_saved = session.last_fingerprint
            prev_poll = session.last_poll_fingerprint
            since_last = now - session.last_slide_monotonic
            session.last_poll_fingerprint = fp

        diff_saved = _frame_diff(prev_saved, fp)
        # Skip unchanged frames.
        if prev_saved is not None and diff_saved < self._slide_diff_threshold:
            with contextlib.suppress(OSError):
                src.unlink()
            return

        # Cooldown prevents talking-head webcams or continuous scrolling from flooding -slides/.
        if prev_saved is not None and since_last < self._min_slide_gap:
            with contextlib.suppress(OSError):
                src.unlink()
            return

        # Stability debounce: after the first slide, if the frame is still actively changing vs the
        # immediately preceding poll (mid-scroll / mid-transition), wait one tick for it to settle.
        if prev_saved is not None and prev_poll is not None:
            motion = _frame_diff(prev_poll, fp)
            if motion >= self._motion_threshold:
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

        ocr_text = ""
        if self._ocr is not None:
            with contextlib.suppress(Exception):
                ocr_text = (self._ocr(dest) or "").strip()

        elapsed = max(0.0, now - session.started_monotonic)
        with self._lock:
            session.last_fingerprint = fp
            session.last_slide_monotonic = now
            session.slides.append(SlideCapture(at_seconds=elapsed, path=dest, diff_score=round(diff_saved, 2), ocr_text=ocr_text))
            if len(session.slides) >= self._max_slides:
                session.slide_cap_reached = True

        self._emit_status()

    def _open_audio_stream(self, session: WatchSession, audio_cmd: list[str] | None) -> tuple[Any, subprocess.Popen[bytes] | None]:
        if self._audio_stream_factory is not None:
            try:
                stream = self._audio_stream_factory(session.window)
            except TypeError:
                stream = self._audio_stream_factory()
            return stream, None
        if not audio_cmd:
            return None, None
        proc = subprocess.Popen(audio_cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        with self._lock:
            self._audio_proc = proc
        return proc.stdout, proc

    def _audio_loop(self, session: WatchSession, audio_cmd: list[str] | None) -> None:
        min_bytes = int(self._min_chunk_seconds * _BYTES_PER_SECOND)
        max_bytes = int(self._max_chunk_seconds * _BYTES_PER_SECOND)
        pause_bytes = int(self._pause_seconds * _BYTES_PER_SECOND)
        frame_bytes = int(DEFAULT_FRAME_SECONDS * _BYTES_PER_SECOND)
        min_flush_bytes = int(MIN_FLUSH_SECONDS * _BYTES_PER_SECOND)
        buf = bytearray()
        chunk_start = max(0.0, self._clock() - session.started_monotonic)
        active_cmd = audio_cmd
        fell_back = False

        while not self._stop_event.is_set():
            stream: Any = None
            proc: subprocess.Popen[bytes] | None = None
            try:
                stream, proc = self._open_audio_stream(session, active_cmd)
                if stream is None:
                    break
                with self._lock:
                    self._audio_stream = stream

                while not self._stop_event.is_set():
                    data = stream.read(4096)
                    if not data:
                        break
                    if not buf:
                        chunk_start = max(0.0, self._clock() - session.started_monotonic)
                    buf.extend(data)
                    split = _split_audio_chunk(
                        bytes(buf),
                        min_bytes=min_bytes,
                        max_bytes=max_bytes,
                        silence_rms=self._silence_rms,
                        pause_bytes=pause_bytes,
                        frame_bytes=frame_bytes,
                    )
                    if split is not None:
                        ready, remainder = split
                        self._flush_audio(session, ready, chunk_start)
                        buf = bytearray(remainder)
                        if buf:
                            chunk_start = max(0.0, self._clock() - session.started_monotonic - len(buf) / _BYTES_PER_SECOND)
            except Exception:  # noqa: BLE001 - best-effort audio capture
                break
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
                with self._lock:
                    if self._audio_stream is stream:
                        self._audio_stream = None

            # If an app-isolated `--monitor-stream` ended mid-session (e.g., tab reload / next video),
            # fall back once to dynamic default-sink monitor so recording keeps going without losing audio.
            if (
                not self._stop_event.is_set()
                and self._audio_stream_factory is None
                and session.audio_scope == "app"
                and not fell_back
            ):
                fallback_cmd, fallback_scope = _dynamic_sink_audio_command()
                if fallback_cmd:
                    fell_back = True
                    active_cmd = fallback_cmd
                    with self._lock:
                        session.audio_scope = fallback_scope
                    self._emit_status()
                    continue
            break

        if len(buf) >= min_flush_bytes:
            self._flush_audio(session, bytes(buf), chunk_start)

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
        self._emit_status()

    def _build_synthesis_prompt(self, session: WatchSession) -> str:
        lines = [
            f"You are writing concise, high-signal takeaways in Markdown for a video/course titled: {session.title}",
            "Use the timestamped source audio and on-screen slide OCR below as source material ONLY.",
            "Do NOT call any tools, do NOT write files yourself, and do NOT include a raw or verbatim transcript section.",
            "Skip sponsor segments, filler, and repeated browser UI noise. Reply directly with ONLY the final Markdown text:",
            f"- `# {session.title}`",
            "- `## Key Takeaways` (crisp, scannable bullet points grouped by topic with `[MM:SS]` timestamps, concrete insights, and any code/commands/formulas)",
            "- `## Notable Slides` (ONLY include relative markdown image links for slides that show actual diagrams, code, or meaningful visuals — omit redundant talking-head or browser-tab captures; omit this section if none are notable)",
            "Be strictly faithful to what was actually said or shown. Never invent facts.",
            "",
            "### Source Audio (do not reproduce verbatim)",
        ]
        if session.transcripts:
            for seg in session.transcripts:
                lines.append(f"[{_format_ts(seg.at_seconds)}] {seg.text}")
        else:
            lines.append("(No spoken audio captured.)")
        lines.append("")
        lines.append("### Source Slides & On-Screen OCR")
        if session.slides:
            for idx, sl in enumerate(session.slides, 1):
                rel = os.path.relpath(sl.path, session.output_path.parent)
                lines.append(f"- [{_format_ts(sl.at_seconds)}] Slide {idx}: ![Slide {idx}]({rel}) (file: {sl.path})")
                if sl.ocr_text:
                    indented = "\n".join(f"  > {ln}" for ln in sl.ocr_text.splitlines()[:25])
                    lines.append(indented)
        else:
            lines.append("(No slide changes captured.)")
        return "\n".join(lines)

    def _fallback_markdown(self, session: WatchSession, duration_seconds: float) -> str:
        out = [
            f"# {session.title}",
            "",
            f"- **Date:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            f"- **Duration:** {_format_ts(duration_seconds)}",
            f"- **Audio source:** {session.audio_scope if session.capture_audio else 'off'}",
            f"- **Slides captured:** {len(session.slides)}" + (" (session cap reached)" if session.slide_cap_reached else ""),
            "",
            "## Key Takeaways",
            "",
            "_Automatic AI summary could not run (no model answered). Key captured highlights:_",
            "",
        ]
        if session.transcripts:
            # Keep only concise first-sentence highlights (never dump the full verbatim transcript).
            for seg in session.transcripts[:12]:
                first = re.split(r"(?<=[.!?])\s+", seg.text.strip(), maxsplit=1)[0][:180]
                out.append(f"- **[{_format_ts(seg.at_seconds)}]** {first}")
        else:
            out.append("- _No audio highlights were captured._")
        if session.slides:
            out.extend(["", "## Notable Slides", ""])
            for idx, sl in enumerate(session.slides, 1):
                rel = os.path.relpath(sl.path, session.output_path.parent)
                out.append(f"### Slide {idx} ({_format_ts(sl.at_seconds)})")
                out.append(f"![Slide {idx}]({rel})")
                if sl.ocr_text:
                    out.extend(["", "```text", sl.ocr_text, "```"])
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
            stream = self._audio_stream

        self._stop_event.set()
        if proc is not None:
            with contextlib.suppress(OSError):
                proc.terminate()
        elif stream is not None:
            with contextlib.suppress(Exception):
                stream.close()
        for t in threads:
            t.join(timeout=8.0)

        duration = max(0.0, self._clock() - session.started_monotonic)

        with self._lock:
            self._session = None
            self._threads = []
            self._audio_proc = None
            self._audio_stream = None

        self._emit_status()

        synthesized = False
        markdown = ""
        if self._synthesize is not None and (session.transcripts or session.slides):
            try:
                prompt = self._build_synthesis_prompt(session)
                candidate = (self._synthesize(prompt, session) or "").strip()
                if candidate.startswith("```") and candidate.endswith("```"):
                    inner = candidate.splitlines()
                    if len(inner) >= 3:
                        candidate = "\n".join(inner[1:-1]).strip()
                if candidate:
                    markdown = candidate + "\n"
                    synthesized = True
            except Exception:  # noqa: BLE001 - fall back to concise highlights
                markdown = ""

        if not markdown:
            markdown = self._fallback_markdown(session, duration)

        session.output_path.write_text(markdown, encoding="utf-8")
        how = "Synthesized" if synthesized else "Saved"
        ocr_count = sum(1 for sl in session.slides if sl.ocr_text)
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
            "slideOcrCount": ocr_count,
            "slideCapReached": session.slide_cap_reached,
            "transcriptCount": len(session.transcripts),
            "audioScope": session.audio_scope,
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
