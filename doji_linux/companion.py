"""Where Doji's own pill is, so a click can reach what is under it.

The pill sits at the top of the screen, often over a window's tabs or toolbar. The shell reports the
rectangles it covers. Before the mouse presses inside one of them the pill is asked to step aside:
it turns see-through, lets clicks pass, and comes back a moment later.

The pill is glass: light over a light page, dark over a dark window. `look_behind` tells the shell
which. Its picture of the screen stays in memory and is thrown away at once.
"""

from __future__ import annotations

import io
import subprocess
import threading
from typing import Any, Callable

from PIL import Image

# The shell needs a frame or two to let clicks through. If it doesn't answer, click anyway.
MAX_WAIT_SECONDS = 0.3
MARGIN = 4.0
# How far around the pill to look, and how far to stay away from the pill itself and its glow.
AROUND = 30.0
CLEAR = 8.0
# One pixel for this many on the screen: about as soft as the glass itself.
COARSE = 6
# White words are easier to read below this luminance, dark ones above it.
LIGHT_FROM = 0.3
# Around that the glass keeps the shade it has, or it would flip on a wallpaper in between.
KEEPS = 0.1


class CompanionSpot:
    """The pill's place in global desktop coordinates. Thread-safe."""

    def __init__(self, emit: Callable[..., Any] | None = None) -> None:
        self._emit = emit
        self._cond = threading.Condition()
        self._boxes: list[tuple[float, float, float, float]] = []
        self._aside = False

    def place(self, boxes: Any, aside: bool) -> None:
        """What the shell reports whenever the pill appears, moves, steps aside or goes away."""
        kept = []
        for box in boxes if isinstance(boxes, list) else []:
            try:
                kept.append(tuple(float(box[key]) for key in ("x", "y", "width", "height")))
            except (KeyError, TypeError, ValueError):
                continue
        with self._cond:
            self._boxes = kept[:8]
            self._aside = bool(aside)
            self._cond.notify_all()

    def covers(self, x: float, y: float) -> bool:
        with self._cond:
            return any(
                left - MARGIN <= x <= left + width + MARGIN and top - MARGIN <= y <= top + height + MARGIN
                for left, top, width, height in self._boxes
            )

    def make_way(self, x: float, y: float) -> bool:
        """Called just before the mouse presses or scrolls at (x, y). True when the pill was there."""
        if self._emit is None or not self.covers(x, y):
            return False
        self._emit("make_way", x=x, y=y)
        with self._cond:
            self._cond.wait_for(lambda: self._aside, MAX_WAIT_SECONDS)
        return True


def _grab(geometry: str) -> bytes:
    command = ["grim", "-t", "ppm", "-s", str(1 / COARSE), "-g", geometry, "-"]
    return subprocess.run(command, capture_output=True, timeout=2.0, check=True).stdout


def _luminance(value: int) -> float:
    part = value / 255
    return part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4


def look_behind(boxes: Any, area: Any, grab: Callable[[str], bytes] = _grab) -> dict[str, Any] | None:
    """Is the screen around these boxes light or dark? `area` is the screen without the bar.

    `area["light"]` is the shade the glass has now. None when it can't be told; the glass then stays as it was.
    """
    try:
        taken = [tuple(float(box[key]) for key in ("x", "y", "width", "height")) for box in boxes]
        left, top, width, height = (float(area[key]) for key in ("x", "y", "width", "height"))
        x0 = int(max(left, min(box[0] for box in taken) - AROUND))
        y0 = int(max(top, min(box[1] for box in taken) - AROUND))
        x1 = int(min(left + width, max(box[0] + box[2] for box in taken) + AROUND))
        y1 = int(min(top + height, max(box[1] + box[3] for box in taken) + AROUND))
        if x1 - x0 < COARSE or y1 - y0 < COARSE:
            return None
        with Image.open(io.BytesIO(grab(f"{x0},{y0} {x1 - x0}x{y1 - y0}"))) as picture:
            seen = picture.convert("RGB")
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
        return None

    def covered(x: float, y: float) -> bool:
        return any(
            bx - CLEAR <= x <= bx + bw + CLEAR and by - CLEAR <= y <= by + bh + CLEAR for bx, by, bw, bh in taken
        )

    step_x, step_y = (x1 - x0) / seen.width, (y1 - y0) / seen.height
    pixels = seen.load()
    found = sorted(
        0.2126 * _luminance(red) + 0.7152 * _luminance(green) + 0.0722 * _luminance(blue)
        for row in range(seen.height)
        for column in range(seen.width)
        if not covered(x0 + (column + 0.5) * step_x, y0 + (row + 0.5) * step_y)
        for red, green, blue in (pixels[column, row],)
    )
    if not found:
        return None
    # The outermost 5% are single letters and icons.
    edge = len(found) // 20
    was = area.get("light")
    light_from = LIGHT_FROM if was is None else LIGHT_FROM - KEEPS if was else LIGHT_FROM + KEEPS
    return {
        "light": found[len(found) // 2] >= light_from,
        "darkest": round(found[edge], 3),
        "lightest": round(found[-1 - edge], 3),
    }
