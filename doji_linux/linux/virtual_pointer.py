"""Mouse input through Wayland's virtual pointer protocol (zwlr_virtual_pointer_v1).

The compositor applies these events itself, so clicking and scrolling need no daemon, no
/dev/uinput access and no extra process per event.
"""

from __future__ import annotations

import struct

from .wayland_device import DeviceUnavailable, WaylandDevice

PointerUnavailable = DeviceUnavailable

BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112}

# Request opcodes of zwlr_virtual_pointer_v1, in protocol order.
_MOTION, _MOTION_ABSOLUTE, _BUTTON, _AXIS, _FRAME, _AXIS_SOURCE, _AXIS_STOP, _AXIS_DISCRETE = range(8)
_AXIS_VERTICAL, _AXIS_HORIZONTAL = 0, 1
_SOURCE_WHEEL = 0
# What one notch of a mouse wheel scrolls, in the units Wayland compositors use for a wheel.
WHEEL_STEP = 15.0


def _fixed(value: float) -> int:
    """Wayland's 24.8 signed fixed-point number."""
    return int(round(value * 256.0))


class VirtualPointer(WaylandDevice):
    """One virtual mouse."""

    MANAGER = "zwlr_virtual_pointer_manager_v1"
    LABEL = "virtual pointer"

    def __init__(self, socket_path=None, timeout: float = 1.0) -> None:
        super().__init__(socket_path, timeout)
        self._held: set[int] = set()

    def _create(self, manager: int, names: dict[str, int]) -> None:
        self._device = self._new_id()
        self._send(manager, 0, struct.pack("=II", 0, self._device))

    def _drop(self) -> None:
        super()._drop()
        self._held.clear()

    def _event(self, *requests: tuple[int, bytes]) -> None:
        self._emit(*requests, (_FRAME, b""))

    def move_to(self, x: float, y: float, width: int, height: int) -> None:
        """Move to (x, y) inside an area of width by height covering every monitor."""
        px = min(max(0, int(round(x))), max(0, width - 1))
        py = min(max(0, int(round(y))), max(0, height - 1))
        self._event((_MOTION_ABSOLUTE, struct.pack("=IIIII", self._now(), px, py, width, height)))

    def press(self, button: str = "left") -> None:
        code = BUTTONS[button]
        self._event((_BUTTON, struct.pack("=III", self._now(), code, 1)))
        self._held.add(code)

    def release(self, button: str = "left") -> None:
        code = BUTTONS[button]
        self._event((_BUTTON, struct.pack("=III", self._now(), code, 0)))
        self._held.discard(code)

    def release_all(self) -> list[str]:
        """Let go of any button still held; returns their names."""
        names = [name for name, code in BUTTONS.items() if code in self._held]
        for name in names:
            self.release(name)
        return names

    def scroll(self, notches_x: int, notches_y: int) -> None:
        """Turn the wheel. Positive y scrolls down, positive x scrolls right."""
        requests: list[tuple[int, bytes]] = [(_AXIS_SOURCE, struct.pack("=I", _SOURCE_WHEEL))]
        for axis, notches in ((_AXIS_VERTICAL, notches_y), (_AXIS_HORIZONTAL, notches_x)):
            if notches:
                requests.append(
                    (_AXIS_DISCRETE, struct.pack("=IIii", self._now(), axis, _fixed(WHEEL_STEP * notches), notches))
                )
        if len(requests) > 1:
            self._event(*requests)
