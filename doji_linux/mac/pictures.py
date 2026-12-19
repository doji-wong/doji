"""Pictures of the screen on macOS, taken by Doji's Mac app. Doji's own pill is never in them."""

from __future__ import annotations

import subprocess
from pathlib import Path

from ..linux.screenshot import ScreenshotService
from .app_line import AppError, AppLine


class MacPictures(ScreenshotService):
    def __init__(self, line: AppLine, out_dir: Path | None = None) -> None:
        super().__init__(out_dir)
        self._line = line

    def _missing(self) -> str:
        return ""

    def _take(
        self, path: Path, scale: float, box: tuple[int, int, int, int], window: tuple[str, float] | None = None
    ) -> subprocess.CompletedProcess:
        x, y, w, h = box
        try:
            self._line.ask("picture", timeout=10.0, path=str(path), scale=scale, x=x, y=y, width=w, height=h, window=int(window[0]) if window else 0)
            return subprocess.CompletedProcess([], 0, "", "")
        except AppError as exc:
            return subprocess.CompletedProcess([], 1, "", str(exc))
