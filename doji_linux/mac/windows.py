"""Windows and apps on macOS, through Doji's Mac app (mac/Sources/Desktop.swift).

The app describes a window the way Hyprland does, so finding one, private mode and everything else above it is shared. What is
different: every window floats, the one in front is on top, and nothing can switch Spaces.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from typing import Any

from ..branding import CONTRACT_VERSION
from ..linux.hyprland import HyprlandBackend, app_name
from .app_line import AppError, AppLine

NO_SPACES = "macOS lets no app switch Spaces or move windows between them. The user can do it with Control and an arrow key."
_HANDLERS = "~/Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist"
# What people call an app -> the name macOS opens it by.
OPENS = {
    "chrome": "Google Chrome", "edge": "Microsoft Edge", "brave": "Brave Browser", "vscode": "Visual Studio Code", "vs code": "Visual Studio Code",
    "code": "Visual Studio Code", "files": "Finder", "file manager": "Finder", "settings": "System Settings", "system preferences": "System Settings",
    "word": "Microsoft Word", "excel": "Microsoft Excel", "powerpoint": "Microsoft PowerPoint", "teams": "Microsoft Teams", "outlook": "Microsoft Outlook",
    "iterm": "iTerm", "zoom": "zoom.us", "imessage": "Messages", "text editor": "TextEdit", "editor": "TextEdit",
}


class MacWindows(HyprlandBackend):
    def __init__(self, line: AppLine) -> None:
        super().__init__(self._no_hyprctl)
        self._line = line
        self._use_cache = True
        self._menus: list[str] = []
        self._before: dict[str, tuple[float, float, float, float]] = {}  # where a window was before it filled the screen
        self._screens: tuple[list[dict[str, Any]], bool, float] = ([], False, float("-inf"))

    @staticmethod
    def _no_hyprctl(args: list[str], timeout: float = 2.5) -> subprocess.CompletedProcess:
        """Only "which workspace is this?" is still asked this way, and macOS doesn't say."""
        return subprocess.CompletedProcess(args, 1, "", NO_SPACES)

    # -- looking ---------------------------------------------------------------------

    def _look(self) -> tuple[list[dict[str, Any]], bool]:
        now = time.monotonic()
        if now - self._screens[2] > 1.0:
            try:
                said = self._line.ask("screens")
                self._screens = (said.get("screens") or [], bool(said.get("locked")), now)
            except AppError:
                self._screens = ([], False, now)
        return self._screens[0], self._screens[1]

    def monitors(self) -> list[dict[str, Any]]:
        return self._look()[0]

    def session_locked(self) -> bool:
        return self._look()[1]

    def cursor_position(self) -> dict[str, float]:
        try:
            at = self._line.ask("pointer")
            return {"x": float(at["x"]), "y": float(at["y"])}
        except (AppError, KeyError):
            return {"x": 0.0, "y": 0.0}

    def _all_clients(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        if self._clients_cache is None or now - self._clients_cache_ts >= 0.075:
            try:
                said = self._line.ask("windows")
            except AppError:
                said = {}  # jobs with files go on without it
            self._clients_cache, self._menus = said.get("windows") or [], said.get("menus") or []
            self._clients_cache_ts = time.monotonic()
        screens = self.monitors()
        for client in self._clients_cache:
            client.setdefault("monitor", _screen_of(client, screens))
        return list(self._clients_cache)

    def every_window(self) -> dict[str, Any]:
        """For noticing that one opened (agent/automations.py): what there is, on every Space, and the highest number so far.
        This asks macOS and not the apps, so it costs next to nothing."""
        return self._line.ask("everyWindow")

    def _active_client(self) -> dict[str, Any] | None:
        return next((dict(c) for c in self._all_clients() if c.get("focused")), None)

    def open_menu(self) -> str:
        self._all_clients()
        return self._menus[0] if self._menus else ""

    def layers(self) -> list[dict[str, Any]]:
        self._all_clients()
        return [{"namespace": name, "level": 3} for name in self._menus]

    def capture_handle(self, window: dict[str, Any]) -> tuple[str, float] | None:
        """The window alone only when another app's window covers it: else its menus and dialogs belong in the picture."""
        clients = self._all_clients()
        own = next((c for c in self._seen(clients) if c.get("address") == window.get("address")), None)
        if own is None or own.get("hidden"):
            return None
        if self.only():
            return str(own["stableId"]), 1.0
        (x, y), (w, h) = own["at"], own["size"]
        for other in clients:
            (ox, oy), (ow, oh) = other["at"], other["size"]
            above = other.get("visible") and other["focusHistoryID"] < own["focusHistoryID"] and other.get("pid") != own.get("pid")
            if above and ox < x + w and x < ox + ow and oy < y + h and y < oy + oh:
                return str(own["stableId"]), 1.0
        return None if own.get("visible") else (str(own["stableId"]), 1.0)

    def resolve_window(self, window_ref: str) -> dict[str, Any]:
        if not self._all_clients():
            self._line.ask("windows")  # says why there are none
        return super().resolve_window(window_ref)

    # -- acting ----------------------------------------------------------------------

    def _do(self, what: str, window: dict[str, Any], **details: Any) -> None:
        try:
            self._line.ask(what, window=int(window["address"], 16), **details)
        finally:
            self._invalidate_window_cache()

    def focus_window(self, window_ref: str) -> dict[str, Any]:
        window = self.resolve_window(window_ref)
        if window.get("isFocused"):
            return window
        self._do("focus", window)
        return self.resolve_window(window["windowID"])

    def move_window(self, window_ref: str, x: float, y: float) -> dict[str, Any]:
        frame = self.resolve_window(window_ref)["frameAppKit"]
        return self.set_window_frame(window_ref, x, y, frame["width"], frame["height"])

    def resize_window(self, window_ref: str, width: float, height: float) -> dict[str, Any]:
        frame = self.resolve_window(window_ref)["frameAppKit"]
        return self.set_window_frame(window_ref, frame["x"], frame["y"], width, height)

    def set_window_frame(self, window_ref: str, x: float, y: float, width: float, height: float) -> dict[str, Any]:
        window = self.resolve_window(window_ref)
        self._do("place", window, x=round(x), y=round(y), width=max(120, round(width)), height=max(80, round(height)))
        return self.resolve_window(window["windowID"])

    def close_window(self, window_ref: str) -> dict[str, Any]:
        window = self.resolve_window(window_ref)
        self._do("close", window)
        return window

    def toggle_fullscreen(self, window_ref: str, mode: str = "maximized") -> dict[str, Any]:
        window = self.focus_window(window_ref)
        if mode == "fullscreen":
            self._do("fullscreen", window)
            time.sleep(0.9)  # macOS takes its time to slide it there
            return self.resolve_window(window["windowID"])
        frame = window["frameAppKit"]
        now = (frame["x"], frame["y"], frame["width"], frame["height"])
        screens = self.monitors()
        at = _screen_of({"at": now[:2], "size": now[2:]}, screens)
        free = next((tuple(s["free"]) for s in screens if s.get("id") == at), None)
        if free is None:
            raise AppError("Doji can't tell how big the screen is.")
        fills = all(abs(a - b) < 12 for a, b in zip(now, free))
        box = self._before.pop(window["address"], (free[0] + free[2] * 0.15, free[1] + free[3] * 0.1, free[2] * 0.7, free[3] * 0.8)) if fills else free
        if not fills:
            self._before[window["address"]] = now
        return self.set_window_frame(window["windowID"], *box)

    def focus_workspace(self, workspace: str) -> str:
        raise AppError(NO_SPACES)

    def move_window_to_workspace(self, window_ref: str, workspace: str, follow: bool = False) -> dict[str, Any]:
        raise AppError(NO_SPACES)

    def move_cursor(self, x: float, y: float) -> bool:
        return False  # the mouse in input.py does it

    # -- opening -----------------------------------------------------------------------

    def launch_command(self, cmd: str) -> None:
        subprocess.Popen(
            ["/bin/sh", "-c", cmd], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
        )

    def open_or_activate(self, query: str) -> dict[str, Any]:
        name = (query or "").strip()
        if not name:
            raise ValueError("Missing required argument: app")
        before = self.list_windows("")["windows"]
        # "browser" is the user's own browser, which only an address can name.
        bundle = _default_browser() if name.lower() == "browser" else ""
        wanted = OPENS.get(name.lower(), name)
        done = subprocess.run(["/usr/bin/open", *(["-b", bundle] if bundle else ["-a", wanted])], capture_output=True, text=True, timeout=15.0, check=False)
        if done.returncode != 0:
            # Not an app's name, but perhaps the title of a window.
            found = [w for w in self.list_windows(name)["windows"] if before]
            if not found:
                raise ValueError(f"No app on this Mac is called '{name}'.")
            self.focus_window(found[0]["windowID"])
            return self._opened(name, found, launched=False)
        windows: list[dict[str, Any]] = []
        until = time.monotonic() + (6.0 if self._line.open and self._may_look() else 0.0)
        while time.monotonic() < until:
            self._invalidate_window_cache()
            active = self.active_window()
            # The app asked for is in front now. Its own name isn't always the one it was asked by.
            if active is not None and (bundle or self._matches_app_query(active, wanted) >= 70):
                first = self.client_to_window_dto(active, str(active.get("address")))
                rest = [w for w in self.list_windows(first["bundleID"])["windows"] if w["windowID"] != first["windowID"]]
                windows = [first, *rest]
                break
            time.sleep(0.12)
        return self._opened(name, windows, launched=not any(windows and w["pid"] == windows[0]["pid"] for w in before))

    def _may_look(self) -> bool:
        try:
            return bool(self._line.ask("allowed").get("control"))
        except AppError:
            return False

    @staticmethod
    def _opened(query: str, windows: list[dict[str, Any]], launched: bool) -> dict[str, Any]:
        first = windows[0] if windows else {}
        return {
            "contractVersion": CONTRACT_VERSION, "ok": True, "query": query, "appName": app_name(str(first.get("bundleID") or "")) or query,
            "bundleID": first.get("bundleID"), "launched": launched, "activated": True, "windows": windows,
            "notes": [] if windows else ["It is open, but Doji sees no window of it yet."],
        }


def _screen_of(client: dict[str, Any], screens: list[dict[str, Any]]) -> Any:
    """The screen a window is on: where its middle is, else the first."""
    (x, y), (w, h) = client.get("at") or (0, 0), client.get("size") or (0, 0)
    mx, my = x + w / 2, y + h / 2
    for screen in screens:
        scale = float(screen.get("scale") or 1.0) or 1.0
        if screen["x"] <= mx < screen["x"] + screen["width"] / scale and screen["y"] <= my < screen["y"] + screen["height"] / scale:
            return screen.get("id")
    return screens[0].get("id") if screens else None


def _default_browser() -> str:
    """The bundle id of the app that opens web addresses."""
    said = subprocess.run(
        ["/usr/bin/plutil", "-convert", "json", "-o", "-", os.path.expanduser(_HANDLERS)], capture_output=True, text=True, timeout=5.0, check=False
    )
    return browser_in(said.stdout) or "com.apple.Safari"


def browser_in(handlers: str) -> str:
    try:
        found = json.loads(handlers)["LSHandlers"]
    except (ValueError, KeyError, TypeError):
        return ""
    return next((str(one["LSHandlerRoleAll"]) for one in found if one.get("LSHandlerURLScheme") == "https" and one.get("LSHandlerRoleAll")), "")
