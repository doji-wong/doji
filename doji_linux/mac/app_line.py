"""The line to Doji's Mac app, which alone may see the screen and use the mouse and keyboard.

The app starts this process and gives it one end of a pair of sockets as its standard input (mac/Sources/Line.swift). Each
question is a line of JSON with a number; the answer carries the same number. Without the app there is no line, and what
needs one says so.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import json
import os
import queue
import socket
import threading
from typing import Any, Callable

NO_APP = "Doji can't see or use the screen, because it wasn't started by its Mac app. Open Doji from the Applications folder."


class AppError(RuntimeError):
    """The app couldn't do it. The words say why, for the user and the agent."""


class AppLine:
    def __init__(self, end: socket.socket | None) -> None:
        self._end = end
        self._lock = threading.Lock()
        self._number = 0
        self._waiting: dict[int, queue.SimpleQueue[dict[str, Any]]] = {}
        # What the app tells by itself: the kind, such as "click", when the user touches the mouse or keyboard, and what the
        # microphone hears, with the number of the recording. on_sound must not wait for anything.
        self.on_hands: Callable[[str], None] | None = None
        self.on_sound: Callable[[int, bytes], None] | None = None
        self.on_system_sound: Callable[[int, bytes], None] | None = None
        self._hands: queue.SimpleQueue[str | None] = queue.SimpleQueue()
        if end is not None:
            threading.Thread(target=self._read, args=(end,), name="doji-app-line", daemon=True).start()
            threading.Thread(target=self._pass_on, name="doji-app-hands", daemon=True).start()

    @property
    def open(self) -> bool:
        return self._end is not None

    def ask(self, what: str, timeout: float = 5.0, **details: Any) -> dict[str, Any]:
        answer: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
        with self._lock:
            if self._end is None:
                raise AppError(NO_APP)
            self._number += 1
            number = self._number
            self._waiting[number] = answer
            try:
                self._end.sendall(json.dumps({"id": number, "do": what, **details}).encode() + b"\n")
            except OSError as exc:
                del self._waiting[number]
                raise AppError(NO_APP) from exc
        try:
            said = answer.get(timeout=timeout)
        except queue.Empty:
            raise AppError("Doji's Mac app didn't answer in time.") from TimeoutError()
        finally:
            with self._lock:
                self._waiting.pop(number, None)
        if said.get("error"):
            raise AppError(str(said["error"]))
        return said

    def tell(self, what: str, **details: Any) -> bool:
        """For what needs no answer, such as a sound. False without an app."""
        with self._lock:
            if self._end is None:
                return False
            try:
                self._end.sendall(json.dumps({"do": what, **details}).encode() + b"\n")
            except OSError:
                return False
        return True

    def _read(self, end: socket.socket) -> None:
        try:
            with end.makefile("rb") as lines:
                for line in lines:
                    self._take(line)
        except (OSError, ValueError):
            pass
        with self._lock:
            self._end = None
            waiting, self._waiting = list(self._waiting.values()), {}
        for one in waiting:
            one.put({"error": NO_APP})
        self._hands.put(None)

    def _pass_on(self) -> None:
        """On a thread of its own: stopping a job asks the app things too, and the thread that reads the answers must be free."""
        while (kind := self._hands.get()) is not None:
            if self.on_hands is not None:
                self.on_hands(kind)

    def _take(self, line: bytes) -> None:
        try:
            said = json.loads(line)
        except ValueError:
            return
        if said.get("event") == "hands":
            self._hands.put(str(said.get("kind") or ""))
            return
        if said.get("event") == "sound":
            if self.on_sound is not None:
                with contextlib.suppress(binascii.Error, ValueError, TypeError):
                    self.on_sound(int(said.get("of")), base64.b64decode(said.get("pcm")))
            return
        if said.get("event") == "systemSound":
            if self.on_system_sound is not None:
                with contextlib.suppress(binascii.Error, ValueError, TypeError):
                    self.on_system_sound(int(said.get("of")), base64.b64decode(said.get("pcm")))
            return
        with self._lock:
            answer = self._waiting.pop(said.get("id"), None)
        if answer is not None:
            answer.put(said)


_line = AppLine(None)


def line() -> AppLine:
    return _line


def take() -> None:
    """Called once, when the core starts. What the core starts later gets neither the line nor its number."""
    global _line
    if os.environ.pop("DOJI_APP_LINE", "") != "0":
        return
    end = os.dup(0)  # not inherited by the programs the core starts
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    try:
        _line = AppLine(socket.socket(fileno=end))
    except OSError:
        os.close(end)
