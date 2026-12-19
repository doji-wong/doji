"""Doji's own small sounds, played without making the step they belong to wait."""

from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path
from typing import Callable

from ..branding import IS_MAC, SOUNDS_DIR
from .tts import SpeechOutput  # noqa: F401

# script/make_sounds.py makes them.
SOUNDS = ("move", "click", "type", "drag", "chat")


class SoundPlayer:
    """`through` plays a file in its own way. On a Mac Doji's app does: macOS's sound service gets stuck when many programs
    come and go that play one short sound each."""

    def __init__(self, sounds_dir: Path | None = None, enabled_provider=None, through: Callable[[Path], bool] | None = None) -> None:
        self._sounds_dir = sounds_dir or SOUNDS_DIR
        self._enabled_provider = enabled_provider or (lambda: True)
        self._through = through
        self._player = self._detect_player()

    @staticmethod
    def _detect_player() -> list[str] | None:
        if IS_MAC:
            return None
        # pw-play comes with Omarchy and starts soonest.
        if shutil.which("pw-play"):
            return ["pw-play"]
        if shutil.which("ffplay"):
            return ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"]
        if shutil.which("mpv"):
            return ["mpv", "--no-video", "--really-quiet"]
        return None

    def available(self) -> bool:
        return self._through is not None or self._player is not None

    def play(self, kind: str) -> bool:
        if kind not in SOUNDS or not self.available() or not self._enabled_provider():
            return False
        path = self._sounds_dir / f"{kind}.wav"
        if not path.exists():
            return False
        if self._through is not None:
            return self._through(path)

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
