"""Keyboard input through Wayland's virtual keyboard protocol (zwp_virtual_keyboard_v1).

One keyboard stays connected for as long as Doji runs. Tools that plug one in for every key press
(wtype) race with the app loading its layout, and the first key is often lost.

The keyboard carries its own US layout with the usual key codes, so it types the same text
whatever layout the user has. Characters the layout lacks (ñ, €, emoji) are put on spare keys.
"""

from __future__ import annotations

import os
import struct
import time
from typing import Callable

from .wayland_device import DeviceUnavailable, WaylandDevice

_KEYMAP, _KEY, _MODIFIERS = 0, 1, 2
_FORMAT_XKB_V1 = 1

MODIFIERS = {"shift": (42, 1 << 0), "ctrl": (29, 1 << 2), "alt": (56, 1 << 3), "logo": (125, 1 << 6), "altgr": (100, 1 << 7)}

# Linux key codes (input-event-codes.h).
KEYS: dict[str, int] = {
    "Escape": 1, "BackSpace": 14, "Tab": 15, "Return": 28, "space": 57, "Caps_Lock": 58,
    "Home": 102, "Up": 103, "Prior": 104, "Left": 105, "Right": 106, "End": 107, "Down": 108, "Next": 109,
    "Insert": 110, "Delete": 111, "Print": 99, "Pause": 119, "Menu": 127,
    "Shift_L": 42, "Control_L": 29, "Alt_L": 56, "Super_L": 125,
    "XF86AudioMute": 113, "XF86AudioLowerVolume": 114, "XF86AudioRaiseVolume": 115,
    "XF86AudioNext": 163, "XF86AudioPlay": 164, "XF86AudioPrev": 165, "XF86AudioStop": 166,
    "XF86MonBrightnessDown": 224, "XF86MonBrightnessUp": 225,
    **{f"F{n}": 58 + n for n in range(1, 11)}, "F11": 87, "F12": 88,
}

# The US layout: each character's key and whether it needs Shift.
CHARACTERS: dict[str, tuple[int, bool]] = {" ": (57, False), "\n": (28, False), "\t": (15, False)}
for _first, _plain, _shifted in (
    (2, "1234567890-=", "!@#$%^&*()_+"),
    (16, "qwertyuiop[]", "QWERTYUIOP{}"),
    (30, "asdfghjkl;'`", 'ASDFGHJKL:"~'),
    (43, "\\zxcvbnm,./", "|ZXCVBNM<>?"),
):
    for _i, (_a, _b) in enumerate(zip(_plain, _shifted)):
        CHARACTERS[_a] = (_first + _i, False)
        CHARACTERS[_b] = (_first + _i, True)

# Keys almost no keyboard has, free to carry other characters: F13 to F24.
_SPARE_KEYS = {f"FK{n}": 183 + n - 13 for n in range(13, 25)}
MAX_EXTRA = len(_SPARE_KEYS) * 2

# How long an app gets to load Doji's layout when another keyboard was in use before.
SETTLE_SECONDS = 0.03
# After this long without a Doji key the user may have typed, so let apps switch layouts again.
BURST_SECONDS = 0.25


def keymap_text(extra: list[str]) -> str:
    """Doji's layout, with up to MAX_EXTRA other characters on the spare keys."""
    lines = []
    for (name, _code), start in zip(_SPARE_KEYS.items(), range(0, len(extra), 2)):
        symbols = ", ".join(f"U{ord(ch):04X}" for ch in extra[start : start + 2])
        lines.append(f'  replace key <{name}> {{ type[Group1] = "TWO_LEVEL", [ {symbols} ] }};')
    return (
        "xkb_keymap {\n"
        'xkb_keycodes { include "evdev+aliases(qwerty)" };\n'
        'xkb_types { include "complete" };\n'
        'xkb_compat { include "complete" };\n'
        'xkb_symbols { include "pc+us+inet(evdev)"\n' + "\n".join(lines) + "\n};\n};\n"
    )


class VirtualKeyboard(WaylandDevice):
    """One virtual keyboard."""

    MANAGER = "zwp_virtual_keyboard_manager_v1"
    LABEL = "virtual keyboard"

    def __init__(self, socket_path=None, timeout: float = 1.0, sleep: Callable[[float], None] = time.sleep) -> None:
        super().__init__(socket_path, timeout)
        self._sleep = sleep
        self._extra: list[str] = []
        self._mods = 0
        self._last_key_at = 0.0

    def _create(self, manager: int, names: dict[str, int]) -> None:
        if "wl_seat" not in names:
            raise DeviceUnavailable("The compositor reports no seat.")
        seat = self._bind(names["wl_seat"], "wl_seat")
        self._device = self._new_id()
        self._send(manager, 0, struct.pack("=II", seat, self._device))
        self._send_keymap()
        self._mods = 0
        self._last_key_at = 0.0

    def _send_keymap(self) -> None:
        data = keymap_text(self._extra).encode("utf-8") + b"\0"
        fd = os.memfd_create("doji-keymap", os.MFD_CLOEXEC)
        try:
            os.write(fd, data)
            self._send(self._device, _KEYMAP, struct.pack("=II", _FORMAT_XKB_V1, len(data)), (fd,))
        finally:
            os.close(fd)

    def _modifiers(self, mask: int) -> tuple[int, bytes]:
        self._mods = mask
        return _MODIFIERS, struct.pack("=IIII", mask, 0, 0, 0)

    def _key(self, code: int, down: bool) -> tuple[int, bytes]:
        return _KEY, struct.pack("=III", self._now(), code, 1 if down else 0)

    def _wake(self) -> None:
        """Make this the active keyboard and let the app load its layout before the first key."""
        if time.monotonic() - self._last_key_at > BURST_SECONDS:
            self._emit(self._modifiers(0))
            self._sleep(SETTLE_SECONDS)

    # -- events ------------------------------------------------------------------

    @staticmethod
    def knows(key: str) -> bool:
        return key in KEYS or len(key) == 1

    def press(self, key: str, modifiers: list[str] | tuple[str, ...] = ()) -> None:
        """Press and release one key, with modifiers held ("shift", "ctrl", "alt", "logo")."""
        with self._lock:
            if key in KEYS:
                code, shift = KEYS[key], False
            elif len(key) == 1:
                self._ensure(key)
                code, shift = self._locate(key)
            else:
                raise ValueError(f"Doji doesn't know the key '{key}'.")
            held = [m for m in modifiers if m in MODIFIERS]
            if shift and "shift" not in held and not (held and key.isalpha()):
                held.append("shift")
            self._wake()
            mask = 0
            for name in held:
                mask |= MODIFIERS[name][1]
                self._emit(self._key(MODIFIERS[name][0], True), self._modifiers(mask))
            try:
                self._emit(self._key(code, True))
                self._sleep(0.004)
            finally:
                self._emit(self._key(code, False))
                for name in reversed(held):
                    mask &= ~MODIFIERS[name][1]
                    self._emit(self._key(MODIFIERS[name][0], False), self._modifiers(mask))
                self._last_key_at = time.monotonic()

    def type(self, text: str, delay: float = 0.01, keep_going: Callable[[], bool] | None = None) -> int:
        """Type text one character at a time. Returns how many characters were typed: fewer than
        asked when keep_going() said to stop."""
        done = 0
        with self._lock:
            while done < len(text):
                chunk = self._next_chunk(text[done:])
                self._ensure(chunk)
                self._wake()
                try:
                    for ch in chunk:
                        if keep_going is not None and not keep_going():
                            return done
                        code, shift = self._locate(ch)
                        want = MODIFIERS["shift"][1] if shift else 0
                        if want != self._mods:
                            self._emit(self._key(MODIFIERS["shift"][0], bool(want)), self._modifiers(want))
                        self._emit(self._key(code, True), self._key(code, False))
                        self._last_key_at = time.monotonic()
                        done += 1
                        if delay > 0:
                            self._sleep(delay)
                finally:
                    if self._mods:  # never leave Shift held, also when stopped halfway
                        self._emit(self._key(MODIFIERS["shift"][0], False), self._modifiers(0))
        return done

    # -- characters the US layout lacks ----------------------------------------------

    def _locate(self, ch: str) -> tuple[int, bool]:
        if ch in CHARACTERS:
            return CHARACTERS[ch]
        index = self._extra.index(ch)
        return list(_SPARE_KEYS.values())[index // 2], bool(index % 2)

    @staticmethod
    def _next_chunk(text: str) -> str:
        """As much of the text as one layout can hold."""
        extra: set[str] = set()
        for i, ch in enumerate(text):
            if ch not in CHARACTERS:
                extra.add(ch)
                if len(extra) > MAX_EXTRA:
                    return text[:i]
        return text

    def _ensure(self, text: str) -> None:
        missing = [ch for ch in dict.fromkeys(text) if ch not in CHARACTERS and ch not in self._extra]
        if not missing:
            return
        if len(self._extra) + len(missing) > MAX_EXTRA:
            needed = [ch for ch in dict.fromkeys(text) if ch not in CHARACTERS]
            self._extra = []
            missing = needed
            if self._last_key_at:
                self._sleep(SETTLE_SECONDS)  # let the app read the last keys with the old layout
        self._extra += missing
        if self._sock is not None:
            try:
                self._send_keymap()
            except OSError:
                self._drop()  # the next event reconnects and sends the new layout
        self._last_key_at = 0.0  # a new layout: give the app time to load it
