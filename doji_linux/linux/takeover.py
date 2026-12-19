"""Notices when the user touches the mouse or keyboard while Doji is working.

Doji's own virtual mouse and keyboard never appear in /dev/input, so whatever is read there comes
from the user. The devices are open only while a run is on. Of a key press only "a key was pressed"
is used, and whether it was Escape twice (stop) or part of one of Doji's own hotkeys.

Reading them needs the `input` group. Without it the pointer's position is compared with where Doji
left it, which notices the mouse but not the keyboard.
"""

from __future__ import annotations

import os
import re
import select
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

DEVICE_LIST = Path("/proc/bus/input/devices")
DEVICE_DIR = Path("/dev/input")

# struct input_event on 64-bit Linux: two longs of time, type, code, value.
_EVENT = struct.Struct("@llHHi")
_EV_KEY, _EV_REL = 1, 2
_REL_X, _REL_Y = 0, 1
_KEY_ESC, _KEY_ENTER, _KEY_A, _KEY_D = 1, 28, 30, 32
_BTN_LEFT, _BTN_TOUCH = 0x110, 0x14A
_FIRST_BUTTON, _LAST_BUTTON = 0x110, 0x117
_SUPER = (125, 126)
_MODIFIERS = frozenset({29, 97, 42, 54, 56, 100, *_SUPER})
# Volume, playback, brightness, power and microphone keys don't take the desktop away from Doji.
_SIDE_KEYS = frozenset({113, 114, 115, 116, 142, 163, 164, 165, 166, 200, 201, 207, 224, 225, 248})
# Keys of Doji's own hotkeys (with Super): ask, ask about this, talk, stop.
_DOJI_KEYS = frozenset({_KEY_A, _KEY_D, _KEY_ESC})

# A bumped desk moves a mouse a few counts; a hand moves it hundreds.
MOVE_COUNTS = 60
MOVE_WINDOW_SECONDS = 0.35
DOUBLE_ESCAPE_SECONDS = 0.6
# A finger on a touchpad for less than this is a tap, so a click; longer is moving the pointer.
TAP_SECONDS = 0.2
# The fallback: how often it looks, and how far the pointer goes in how many looks in a row.
POLL_SECONDS = 0.08
POLL_PIXELS = 8.0
POLL_LOOKS = 2


@dataclass(frozen=True)
class InputDevice:
    """One mouse, keyboard or touch device of the user."""

    name: str
    event: str
    kind: str  # mouse | keyboard | touch


def _has_bit(bitmap: str, bit: int) -> bool:
    words = bitmap.split()
    index = len(words) - 1 - bit // 64
    return index >= 0 and bool(int(words[index], 16) >> (bit % 64) & 1)


def parse_devices(text: str) -> list[InputDevice]:
    """The user's mice, keyboards and touch devices in /proc/bus/input/devices."""
    found: list[InputDevice] = []
    for block in text.split("\n\n"):
        name = re.search(r'^N: Name="(.*)"', block, re.M)
        event = re.search(r"^H: Handlers=.*\b(event\d+)", block, re.M)
        if not name or not event or "ydotool" in name[1].lower():
            continue
        bits = dict(re.findall(r"^B: (\w+)=(.*)$", block, re.M))
        keys, moves = bits.get("KEY", "0"), bits.get("REL", "0")
        if _has_bit(keys, _KEY_A) and _has_bit(keys, _KEY_ENTER):
            kind = "keyboard"
        elif _has_bit(keys, _BTN_LEFT) and _has_bit(moves, _REL_X):
            kind = "mouse"
        elif _has_bit(keys, _BTN_TOUCH) and "ABS" in bits:
            kind = "touch"
        else:
            continue
        found.append(InputDevice(name[1], event[1], kind))
    return found


class InputReader:
    """Turns raw events into "the user moved the mouse" ("mouse"), "click", "release" (the button is up again), "wheel",
    "keyboard", or asked to stop."""

    def __init__(self, on_input: Callable[[str], None], on_stop: Callable[[], None], clock: Callable[[], float] = time.monotonic) -> None:
        self._on_input = on_input
        self._on_stop = on_stop
        self._clock = clock
        self._moved = 0
        self._moving_since = 0.0
        self._last_move = float("-inf")
        self._escape_at = float("-inf")
        self._held: set[int] = set()
        self._touched_at = float("-inf")

    def feed(self, data: bytes) -> None:
        for offset in range(0, len(data) - _EVENT.size + 1, _EVENT.size):
            _, _, kind, code, value = _EVENT.unpack_from(data, offset)
            if kind == _EV_KEY:
                self._key(code, value)
            elif kind == _EV_REL:
                self._rel(code, value)

    def _rel(self, code: int, value: int) -> None:
        if code not in (_REL_X, _REL_Y):
            self._on_input("wheel")
            return
        now = self._clock()
        if now - self._last_move > MOVE_WINDOW_SECONDS or now - self._moving_since > MOVE_WINDOW_SECONDS:
            self._moved, self._moving_since = 0, now
        self._last_move = now
        self._moved += abs(value)
        if self._moved >= MOVE_COUNTS:
            self._moved, self._moving_since = 0, now
            self._on_input("mouse")

    def _key(self, code: int, value: int) -> None:
        if value == 0:
            self._held.discard(code)
            if code == _BTN_TOUCH and self._clock() - self._touched_at < TAP_SECONDS:
                self._on_input("click")
            if code == _BTN_TOUCH or _FIRST_BUTTON <= code <= _LAST_BUTTON:
                self._on_input("release")
            return
        if value != 1:
            return  # a key held down repeats: that was one press
        if _FIRST_BUTTON <= code <= _LAST_BUTTON:
            self._on_input("click")
            return
        if code == _BTN_TOUCH:
            self._touched_at = self._clock()
            self._on_input("mouse")
            return
        if code in _MODIFIERS:
            self._held.add(code)
            return
        if code in _SIDE_KEYS or code > 0xFF:
            return
        with_super = any(key in self._held for key in _SUPER)
        if with_super and code in _DOJI_KEYS:
            return
        if code == _KEY_ESC and not self._held:
            now = self._clock()
            if now - self._escape_at < DOUBLE_ESCAPE_SECONDS:
                self._escape_at = float("-inf")
                self._on_stop()
                return
            self._escape_at = now
        self._on_input("keyboard")


class PointerGuess:
    """The fallback without access to the devices: is a hand moving the pointer?

    A hand keeps moving for several looks in a row. One jump isn't a hand: Hyprland itself puts
    the pointer on a window it focuses.
    """

    def __init__(self) -> None:
        self._last: tuple[float, float] | None = None
        self._doji_moves = 0
        self._quiet = 0  # looks in a row in which Doji didn't move the pointer
        self._moving = 0

    def look(self, here: tuple[float, float] | None, doji_moves: int) -> bool:
        """Call every POLL_SECONDS with the pointer's place and how often Doji has moved it."""
        # Doji counts a move just before making it, so the first look after that doesn't count either.
        self._quiet = self._quiet + 1 if doji_moves == self._doji_moves else 0
        self._doji_moves = doji_moves
        last, self._last = self._last, here or self._last
        moved = here is not None and last is not None and abs(here[0] - last[0]) + abs(here[1] - last[1]) > POLL_PIXELS
        self._moving = self._moving + 1 if moved and self._quiet >= 2 else 0
        return self._moving >= POLL_LOOKS


class TakeoverWatcher:
    """Reads the user's devices on a thread between start() and stop()."""

    def __init__(
        self,
        on_input: Callable[[str], None],
        on_stop: Callable[[], None],
        *,
        pointer: Callable[[], tuple[float, float] | None] | None = None,
        moved_by_doji: Callable[[], int] | None = None,
        device_list: Path = DEVICE_LIST,
        device_dir: Path = DEVICE_DIR,
    ) -> None:
        self._on_input = on_input
        self._on_stop = on_stop
        # For the fallback: where the pointer is, and a number that changes whenever Doji moves it.
        self._pointer = pointer
        self._moved_by_doji = moved_by_doji
        self._list = device_list
        self._dir = device_dir
        self._lock = threading.Lock()
        self._wake: tuple[int, int] | None = None

    def devices(self) -> list[InputDevice]:
        try:
            return parse_devices(self._list.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return []

    def sees(self) -> set[str]:
        """What can be noticed here: "keyboard", "mouse", both, or nothing."""
        seen = {"keyboard" if d.kind == "keyboard" else "mouse" for d in self.devices() if os.access(self._dir / d.event, os.R_OK)}
        return seen or ({"mouse"} if self._pointer is not None else set())

    def start(self) -> None:
        with self._lock:
            if self._wake is not None:
                return
            self._wake = os.pipe()
            threading.Thread(target=self._watch, args=(self._wake[0],), name="doji-takeover", daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            wake, self._wake = self._wake, None
        if wake is not None:
            os.close(wake[1])  # the thread sees the end of the pipe, closes its side and ends

    def _open(self) -> list[int]:
        fds = []
        for device in self.devices():
            try:
                fds.append(os.open(self._dir / device.event, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC))
            except OSError:
                continue  # no permission, or just unplugged
        return fds

    def _watch(self, wake: int) -> None:
        fds = self._open()
        try:
            if fds:
                self._read_devices(fds, wake)
            elif self._pointer is not None:
                self._watch_pointer(wake)
            else:
                select.select([wake], [], [])
        finally:
            for fd in [*fds, wake]:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _read_devices(self, fds: list[int], wake: int) -> None:
        reader = InputReader(self._on_input, self._on_stop)
        open_fds = list(fds)
        while True:
            ready, _, _ = select.select([wake, *open_fds], [], [])
            if wake in ready:
                return
            for fd in ready:
                try:
                    data = os.read(fd, _EVENT.size * 64)
                except BlockingIOError:
                    continue
                except OSError:
                    data = b""
                if data:
                    reader.feed(data)
                else:
                    open_fds.remove(fd)  # unplugged

    def _watch_pointer(self, wake: int) -> None:
        assert self._pointer is not None
        guess = PointerGuess()
        while not select.select([wake], [], [], POLL_SECONDS)[0]:
            if guess.look(self._pointer(), self._moved_by_doji() if self._moved_by_doji else 0):
                self._on_input("pointer")  # all it can see: a click goes unnoticed
