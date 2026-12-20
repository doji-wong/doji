"""System / app audio capture on macOS 14+ via ScreenCaptureKit (mac/Sources/Voice.swift).

Mirrors MacMicrophone: Doji's signed Mac app owns Screen Recording permission and streams 16 kHz
mono s16le PCM over AppLine (`event: "systemSound"`). Here it exposes a simple blocking `.read(n)`
/ `.close()` stream that CourseWatcher consumes identically to PipeWire's `pw-record` stdout.
"""

from __future__ import annotations

import contextlib
import itertools
import os
import threading
from typing import Any

from .app_line import AppError, AppLine

OPEN_SECONDS = 5.0
_MOST_WAITING = 640_000  # ~20s of 16 kHz mono s16le PCM


class MacSystemAudio:
    """One ScreenCaptureKit system/app audio capture stream for CourseWatcher."""

    _numbers = itertools.count(1)

    def __init__(self, line: AppLine, *, pid: int | None = None) -> None:
        self.trouble = ""
        self._line = line
        self._pid = int(pid) if pid else 0
        self._number = next(self._numbers)
        self._lock = threading.Lock()
        self._waiting = b""
        self._out, self._in = os.pipe()
        os.set_blocking(self._in, False)
        line.on_system_sound = self._take
        threading.Thread(target=self._open, name="doji-mac-sysaudio", daemon=True).start()

    def read(self, size: int = 4096) -> bytes:
        with self._lock:
            fd = self._out
        if fd < 0:
            return b""
        try:
            return os.read(fd, max(1, int(size)))
        except OSError:
            return b""

    def close(self) -> None:
        self._line.tell("watchAudio", on=False, of=self._number)
        self._hang_up()
        with self._lock:
            if self._out >= 0:
                with contextlib.suppress(OSError):
                    os.close(self._out)
                self._out = -1

    def _open(self) -> None:
        try:
            payload: dict[str, Any] = {"on": True, "of": self._number}
            if self._pid > 0:
                payload["pid"] = self._pid
            self._line.ask("watchAudio", timeout=OPEN_SECONDS, **payload)
        except AppError as exc:
            self.trouble = str(exc)
            self._hang_up()

    def _take(self, number: int, sound: bytes) -> None:
        with self._lock:
            if number != self._number or self._in < 0:
                return
            if len(self._waiting) < _MOST_WAITING:
                self._waiting += sound
            with contextlib.suppress(BlockingIOError, OSError):
                written = os.write(self._in, self._waiting)
                self._waiting = self._waiting[written:]

    def _hang_up(self) -> None:
        with self._lock:
            if self._in >= 0:
                with contextlib.suppress(OSError):
                    os.close(self._in)
                self._in = -1
