"""A desktop for engine tests: two windows on one monitor, and a list of everything done to it."""

from __future__ import annotations

from typing import Any

from doji_linux.cursor_hub import CursorHub
from doji_linux.private_mode import PrivateMode
from doji_linux.run_gate import RunGate


class FakeHyprland:
    def __init__(self) -> None:
        self.menu_open = False
        self.covered = False  # a floating window lies over the focused one

    def monitors(self) -> list[dict[str, Any]]:
        return [{"name": "DP-1", "x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.0, "transform": 0, "focused": True}]

    def capture_handle(self, window: dict[str, Any]) -> tuple[str, float] | None:
        return None if self.covered else (str(window["windowID"]).rsplit(":", 1)[-1], 1.0)

    def open_menu(self) -> str:
        return "omarchy-menu" if self.menu_open else ""

    def focus_window(self, _ref: str) -> None:
        """The card gives the focus back."""


class FakeScreenshots:
    def forget(self) -> None:
        """Private mode throws old pictures away; there are none."""

    def __init__(self) -> None:
        self.areas: list[tuple[int, int, int, int]] = []
        self.alone: list[tuple[str, float] | None] = []
        self.path = ""

    def capture_area(
        self, x: int, y: int, w: int, h: int, max_dimension: int = 1920, alone: tuple[str, float] | None = None
    ) -> dict[str, Any]:
        self.areas.append((x, y, w, h))
        self.alone.append(alone)
        shrink = max(1.0, max(w, h) / max_dimension)
        size = {"pixelWidth": round(w / shrink), "pixelHeight": round(h / shrink)}
        return {"status": "captured", "image": {"imagePath": self.path or "/nowhere.jpg", **size}}


class FakeDesktop:
    """Answers like DesktopService. Names in `fails` fail with that text."""

    def __init__(self) -> None:
        self.cursor = CursorHub()
        self.gate = RunGate()
        self.guard: Any = None
        self.privacy = PrivateMode(self)
        self.hyprland = FakeHyprland()
        self.screenshots = FakeScreenshots()
        self.done: list[tuple[str, dict[str, Any]]] = []
        self.fails: dict[str, str] = {}
        self.windows = [
            self._window("hypr:foot:10:aa", "foot", "Terminal", 100, 50, 800, 600, True),
            self._window("hypr:chromium:11:bb", "chromium", "News", 900, 50, 900, 900, False),
        ]

    @staticmethod
    def _window(wid: str, app: str, title: str, x: int, y: int, w: int, h: int, focused: bool) -> dict[str, Any]:
        return {"windowID": wid, "bundleID": app, "title": title, "workspace": "1", "isFocused": focused,
                "frameAppKit": {"x": x, "y": y, "width": w, "height": h}}

    def list_windows(self, _app: str) -> dict[str, Any]:
        return {"windows": self.windows}

    def list_apps(self) -> dict[str, Any]:
        return {"runningApps": [], "frontmostApp": None}

    def open_app(self, app: str) -> dict[str, Any]:
        self._note("open_app", app=app)
        return {"ok": True, "appName": app, "launched": True, "windows": self.windows[:1]}

    def _note(self, name: str, **args: Any) -> dict[str, Any]:
        self.done.append((name, args))
        if name in self.fails:
            return {"ok": False, "summary": self.fails[name]}
        return {"ok": True, "summary": f"{name} worked"}

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*args: Any, **kwargs: Any) -> dict[str, Any]:
            kwargs.pop("cursor", None)
            if args:
                kwargs["args"] = args
            return self._note(name, **kwargs)

        return call
