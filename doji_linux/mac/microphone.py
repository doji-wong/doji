"""The microphone on a Mac. macOS lets Doji's app listen and nothing the core starts, so the app records and sends the sound over
the line (mac/Sources/Voice.swift). Here it comes out of a pipe, as it does from the program that records on Omarchy.
"""

from __future__ import annotations

import contextlib
import itertools
import os
import threading

from .app_line import AppError, AppLine

# Opening takes a moment, longer with headphones. The app has told why by then, unless macOS's sound service is stuck.
OPEN_SECONDS = 5.0
STUCK = "The microphone doesn't open. If this Mac plays no sound either, restart it."
# More than this waiting in the pipe means that nobody reads it.
_MOST_WAITING = 320_000


class MacMicrophone:
    """One recording. It opens by itself; what the app hears can be read from fileno()."""

    _numbers = itertools.count(1)

    def __init__(self, line: AppLine) -> None:
        self.trouble = ""  # why there is no sound, once that is known
        self._line = line
        self._number = next(self._numbers)  # so a late bit of sound never ends up in the next recording
        self._lock = threading.Lock()
        self._waiting = b""
        self._out, self._in = os.pipe()
        os.set_blocking(self._in, False)  # the line must go on, whatever happens to the sound
        line.on_sound = self._take
        threading.Thread(target=self._open, name="doji-microphone", daemon=True).start()

    def fileno(self) -> int:
        return self._out

    def close(self) -> None:
        self._line.tell("listen", on=False, of=self._number)
        self._hang_up()
        with self._lock:
            if self._out >= 0:
                os.close(self._out)
                self._out = -1

    def _open(self) -> None:
        try:
            self._line.ask("listen", timeout=OPEN_SECONDS, on=True, of=self._number)
        except AppError as exc:
            self.trouble = STUCK if isinstance(exc.__cause__, TimeoutError) else str(exc)
            self._hang_up()

    def _take(self, number: int, sound: bytes) -> None:
        with self._lock:
            if number != self._number or self._in < 0:
                return
            if len(self._waiting) < _MOST_WAITING:
                self._waiting += sound
            with contextlib.suppress(BlockingIOError):
                self._waiting = self._waiting[os.write(self._in, self._waiting) :]

    def _hang_up(self) -> None:
        """Who reads this sees that nothing more comes."""
        with self._lock:
            if self._in >= 0:
                os.close(self._in)
                self._in = -1
