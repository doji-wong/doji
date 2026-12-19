"""Wayland screenshot capture via grim + Pillow normalization for Doji."""

from __future__ import annotations

import base64
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from ..branding import screenshots_dir


class ScreenshotService:
    """Captures window or full-monitor PNGs via `grim` with exact coordinate contracts."""

    def __init__(self, out_dir: Path | None = None, runner=None) -> None:
        self._out_dir = out_dir or screenshots_dir()
        self._runner = runner or self._default_runner
        # Private mode (private_mode.py): (handle, scale, box) of each window that may be shown; None for no limit.
        self.only: Callable[[], list[tuple[str, float, tuple[int, int, int, int]]] | None] = lambda: None

    @staticmethod
    def _default_runner(args: list[str], timeout: float = 5.0) -> subprocess.CompletedProcess:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)

    def _missing(self) -> str:
        """Why there can be no pictures, or ""."""
        return "" if shutil.which("grim") else "grim is not installed (run: omarchy pkg add grim)."

    def _take(
        self, path: Path, scale: float, box: tuple[int, int, int, int], window: tuple[str, float] | None = None
    ) -> subprocess.CompletedProcess:
        """A picture of a part of the desktop, or of one window (handle, scale of its screen) with nothing that is on top of it."""
        # Downscale inside grim (no PIL re-encode) and emit JPEG: ~15ms instead of ~230ms for a PNG,
        # and a ~4x smaller payload when the image is attached to the model.
        args = ["grim", "-t", "ppm"] if path.suffix == ".ppm" else ["grim", "-t", "jpeg", "-q", "82"]
        if window is not None:
            # grim scales a window's picture from its real pixels, not from logical ones.
            return self._runner([*args, "-T", window[0], "-s", f"{scale / window[1]:.4f}", str(path)])
        x, y, w, h = box
        return self._runner([*args, "-g", f"{x},{y} {w}x{h}", "-s", f"{scale:.4f}", str(path)])

    def capture_window(
        self,
        window: dict[str, Any],
        state_token: str,
        image_mode: str = "path",
        max_dimension: int = 1600,
        alone: tuple[str, float] | None = None,
    ) -> dict[str, Any]:
        """Capture one window. `alone` (HyprlandService.capture_handle) leaves out what covers it."""
        mode = (image_mode or "path").lower()
        if mode == "omit":
            return {
                "status": "omitted",
                "image": None,
                "rawRetinaCapture": None,
                "coordinateContract": None,
                "captureError": None,
            }

        if missing := self._missing():
            return {
                "status": "tool_missing",
                "image": None,
                "rawRetinaCapture": None,
                "coordinateContract": None,
                "captureError": missing,
            }

        frame = window.get("frameAppKit") or {}
        x = int(round(float(frame.get("x", 0))))
        y = int(round(float(frame.get("y", 0))))
        w = int(round(float(frame.get("width", 0))))
        h = int(round(float(frame.get("height", 0))))
        if w <= 1 or h <= 1:
            return {
                "status": "failed",
                "image": None,
                "rawRetinaCapture": None,
                "coordinateContract": None,
                "captureError": f"Invalid window geometry ({w}x{h}).",
            }

        return self._capture_region(x, y, w, h, state_token, mode, max_dimension, "grim_window_region", alone)

    def capture_output(
        self,
        output: dict[str, Any],
        state_token: str,
        image_mode: str = "path",
        max_dimension: int = 1600,
    ) -> dict[str, Any]:
        """Capture a whole monitor (Hyprland `monitors -j` entry) in global logical coordinates."""
        if missing := self._missing():
            return {"status": "tool_missing", "image": None, "rawRetinaCapture": None, "coordinateContract": None, "captureError": missing}
        scale = float(output.get("scale") or 1.0) or 1.0
        x = int(output.get("x") or 0)
        y = int(output.get("y") or 0)
        w = int(round(float(output.get("width") or 0) / scale))
        h = int(round(float(output.get("height") or 0) / scale))
        return self._capture_region(x, y, w, h, state_token, (image_mode or "path").lower(), max_dimension, "grim_monitor")

    def capture_area(
        self, x: int, y: int, w: int, h: int, *, max_dimension: int = 1920, alone: tuple[str, float] | None = None
    ) -> dict[str, Any]:
        """Capture any part of the desktop, given in global logical coordinates, or the window there."""
        if missing := self._missing():
            return {"status": "tool_missing", "image": None, "rawRetinaCapture": None, "coordinateContract": None, "captureError": missing}
        return self._capture_region(x, y, w, h, "view", "path", max_dimension, "grim_area", alone)

    def _capture_region(
        self,
        x: int,
        y: int,
        w: int,
        h: int,
        state_token: str,
        mode: str,
        max_dimension: int,
        capture_kind: str,
        alone: tuple[str, float] | None = None,
    ) -> dict[str, Any]:
        self._out_dir.mkdir(parents=True, exist_ok=True)
        self._prune_old_screenshots()
        stamp = time.time_ns() // 1000
        safe_token = "".join(ch for ch in state_token if ch.isalnum() or ch in "-_")[:24] or "shot"
        raw_path = self._out_dir / f"doji-{safe_token}-{stamp}.jpg"

        # Always pin the scale so HiDPI outputs don't produce 2x images: image pixels == logical pixels
        # unless the window is larger than max_dimension.
        scale = min(1.0, max_dimension / float(max(w, h)))
        res = None
        only = self.only()
        if alone is not None:
            res = self._take(raw_path, scale, (x, y, w, h), alone)
        if only is not None and (res is None or res.returncode != 0 or not raw_path.exists()):
            self._compose(only, (x, y, w, h), scale, raw_path)
        elif res is None or res.returncode != 0 or not raw_path.exists():
            res = self._take(raw_path, scale, (x, y, w, h))
        if not raw_path.exists() or (only is None and res is not None and res.returncode != 0):
            return {
                "status": "failed",
                "image": None,
                "rawRetinaCapture": None,
                "coordinateContract": None,
                "captureError": f"No picture of {w}x{h} at {x},{y}: {(res.stderr or '').strip() if res is not None else 'nothing came'}",
            }

        try:
            with Image.open(raw_path) as img:  # header read only; cheap
                pixel_w, pixel_h = img.size
        except Exception as exc:
            return {
                "status": "failed",
                "image": None,
                "rawRetinaCapture": None,
                "coordinateContract": None,
                "captureError": f"Failed to inspect captured image: {exc}",
            }

        image_b64: str | None = None
        if mode == "base64":
            image_b64 = base64.b64encode(raw_path.read_bytes()).decode("ascii")

        scale_x = float(w) / float(pixel_w) if pixel_w else 1.0
        scale_y = float(h) / float(pixel_h) if pixel_h else 1.0

        image_dto = {
            "imagePath": str(raw_path),
            "imageBase64": image_b64,
            "mimeType": "image/jpeg",
            "pixelWidth": pixel_w,
            "pixelHeight": pixel_h,
            "coordinateOrigin": "top_left",
            "coordinateSpace": "window_image_pixels",
            "captureKind": capture_kind,
        }
        coord_contract = {
            "windowLogicalFrame": {"x": x, "y": y, "width": w, "height": h},
            "imagePixelSize": {"width": pixel_w, "height": pixel_h},
            "scaleToWindowLogical": {"x": round(scale_x, 6), "y": round(scale_y, 6)},
            "origin": "top_left",
        }
        return {
            "status": "captured",
            "image": image_dto,
            "rawRetinaCapture": None,
            "coordinateContract": coord_contract,
            "captureError": None,
        }

    def _compose(
        self, windows: list[tuple[str, float, tuple[int, int, int, int]]], area: tuple[int, int, int, int], scale: float, path: Path
    ) -> None:
        """A picture of this part of the desktop with only these windows on it. What can't be pictured stays black."""
        x, y, w, h = area
        canvas = Image.new("RGB", (max(1, round(w * scale)), max(1, round(h * scale))))
        for handle, screen_scale, (wx, wy, ww, wh) in windows:
            if wx >= x + w or wy >= y + h or wx + ww <= x or wy + wh <= y:
                continue
            part = path.with_suffix(".ppm")
            try:
                done = self._take(part, scale, (wx, wy, ww, wh), (handle, screen_scale))
                if done.returncode == 0:
                    with Image.open(part) as picture:
                        fitted = picture.convert("RGB").resize((max(1, round(ww * scale)), max(1, round(wh * scale))))
                    canvas.paste(fitted, (round((wx - x) * scale), round((wy - y) * scale)))
            except (OSError, subprocess.SubprocessError):
                continue
            finally:
                part.unlink(missing_ok=True)
        canvas.save(path, "JPEG", quality=82)

    def forget(self) -> None:
        """Throw away the pictures Doji took earlier."""
        self._prune_old_screenshots(keep=0)

    def _prune_old_screenshots(self, keep: int = 40) -> None:
        try:
            files = sorted(self._out_dir.glob("doji-*.*"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old in files[keep:]:
                old.unlink(missing_ok=True)
        except Exception:
            pass
