"""Non-blocking sound effect and optional TTS voice output for Linux (PipeWire/FFmpeg)."""

from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path

from ..branding import SOUNDS_DIR
from .tts import SpeechOutput  # noqa: F401

# script/make_sounds.py makes them.
SOUNDS = ("move", "click", "type", "drag", "chat")


class SoundPlayer:
    """Plays Doji's bundled sound effects asynchronously without blocking action routes."""

    def __init__(self, sounds_dir: Path | None = None, enabled_provider=None) -> None:
        self._sounds_dir = sounds_dir or SOUNDS_DIR
        self._enabled_provider = enabled_provider or (lambda: True)
        self._player = self._detect_player()

    @staticmethod
    def _detect_player() -> list[str] | None:
        # pw-play comes with Omarchy and starts soonest.
        if shutil.which("pw-play"):
            return ["pw-play"]
        if shutil.which("afplay"):  # macOS
            return ["afplay"]
        if shutil.which("ffplay"):
            return ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"]
        if shutil.which("mpv"):
            return ["mpv", "--no-video", "--really-quiet"]
        return None

    def available(self) -> bool:
        return self._player is not None

    def play(self, kind: str) -> bool:
        if not self._enabled_provider():
            return False
        if kind not in SOUNDS or not self._player:
            return False
        path = self._sounds_dir / f"{kind}.wav"
        if not path.exists():
            return False

        def _run() -> None:
            try:
                subprocess.Popen(
                    [*self._player, str(path)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except Exception:
                pass

        threading.Thread(target=_run, daemon=True).start()
        return True
