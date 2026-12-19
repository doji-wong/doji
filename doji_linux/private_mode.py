"""Private mode: the agent sees and uses one app only.

The user picks the app (the `privateApp` setting, or "private mode" as a command). From then on:

- windows: hyprland.py leaves every other window out of what it lists and finds, so no title,
  text or picture of it can be asked for by name either.
- pictures: screenshot.py builds them from pictures of the app's own windows on black, never from
  the screen, so a notification or a window on top isn't in them.
- the clipboard and the selected text are refused: they may come from any app.
- mouse and keyboard: refuses() stops a step that would land in another window or a menu.

This holds for whatever reaches a model: the fast engine, and anything that comes in over HTTP.
Doji's built-in commands and skills run on this computer and send nothing, so they go on working
with every window. When it isn't clear who asks, it counts as a model.

A coding agent also has a shell of its own. agent_environment() keeps the usual ways to the screen
out of its reach; it is no wall against a program that sets out to find them.
"""

from __future__ import annotations

import contextlib
import os
import threading
from typing import Any, Callable, Iterator

from .linux.hyprland import app_class, app_name, on_screen

_POINTER = {"click", "scroll", "mouse_down", "pointer_drag"}
_KEYBOARD = {"type_text", "clear_and_type", "press_key", "find_in_app"}


class PrivateMode:
    """Knows the shared app, and who is asking. One per DesktopService."""

    def __init__(self, desktop: Any) -> None:
        self._desktop = desktop
        self._local = threading.local()
        # AgentRouteService sets both: the setting, and what changes it.
        self.setting: Callable[[], str] = lambda: ""
        self.save: Callable[[str], Any] = lambda _app: None

    # -- who sees what ---------------------------------------------------------------

    def app(self) -> str:
        """The window class of the shared app, or "" when private mode is off."""
        return self.setting()

    def only(self) -> str:
        """The app that whoever asks now is limited to, or "" when they may see everything."""
        app = self.app()
        who = getattr(self._local, "who", "")
        if not app or who == "doji":
            return ""
        run = self._desktop.gate.current()
        if who == "model" or run is None or run.can_look:
            return app
        return ""  # a built-in command or a skill

    @contextlib.contextmanager
    def _as(self, who: str) -> Iterator[None]:
        before = getattr(self._local, "who", "")
        self._local.who = who
        try:
            yield
        finally:
            self._local.who = before

    def for_model(self) -> contextlib.AbstractContextManager[None]:
        """What this thread reads in here goes to a model."""
        return self._as("model")

    def for_doji(self) -> contextlib.AbstractContextManager[None]:
        """What this thread reads in here stays on this computer."""
        return self._as("doji")

    # -- words -------------------------------------------------------------------------

    def name(self) -> str:
        return app_name(self.app())

    def told(self) -> str:
        """What the model is told with every request, or ""."""
        if not self.only():
            return ""
        return (
            f"Private mode is on: the user shares only {self.name()} with you. Every other window, the clipboard and selected text are hidden, "
            f"pictures are black around it, and the mouse and keyboard only work in it. Don't look for another way to see the rest, "
            f"also not from a shell. If the request needs another app, say so and stop: the user can turn private mode off.\n"
        )

    def _no(self, why: str) -> str:
        return f"{why} Private mode is on: you only see and use {self.name()}. Don't look for another way; if the request needs more, tell the user."

    # -- turning it on and off ------------------------------------------------------------

    def open_apps(self) -> list[dict[str, str]]:
        """The apps the user can pick from: [{value, label}]."""
        with self.for_doji():
            classes = {app_class(c).lower(): app_class(c) for c in self._desktop.hyprland.raw_clients() if app_class(c)}
        if (chosen := self.app()) and chosen.lower() not in classes:
            classes[chosen.lower()] = chosen  # closed for now
        return sorted(({"value": c, "label": app_name(c)} for c in classes.values()), key=lambda a: a["label"].lower())

    def share(self, window_ref: str) -> str:
        """Share only the app of this window. Returns its name; KeyError when there is no such window."""
        with self.for_doji():
            window = self._desktop.hyprland.resolve_window(window_ref)
        self.save(str(window["bundleID"]))
        return app_name(str(window["bundleID"]))

    def shared(self, window_ref: Any) -> str | None:
        """The window reference if the model may know about it, else None."""
        if not window_ref or not self.app():
            return window_ref
        try:
            with self.for_model():
                return str(self._desktop.hyprland.resolve_window(str(window_ref))["windowID"])
        except (LookupError, RuntimeError, OSError):
            return None

    # -- pictures ---------------------------------------------------------------------------

    def pictures(self) -> list[tuple[str, float, tuple[int, int, int, int]]] | None:
        """(handle, scale of its screen, box) of each window that may be in a picture, the lowest first. None: no limit."""
        if not self.only():
            return None
        hyprland = self._desktop.hyprland
        scales = {m.get("id"): float(m.get("scale") or 1.0) or 1.0 for m in hyprland.monitors()}
        shown = [c for c in hyprland.raw_clients() if c.get("stableId") and on_screen(c)]
        shown.sort(key=lambda c: (bool(c.get("floating")), -int(c.get("focusHistoryID") or 0)))
        return [(str(c["stableId"]), scales.get(c.get("monitor"), 1.0), _box(c)) for c in shown]

    # -- acting -------------------------------------------------------------------------------

    def refuses(self, tool: str, a: dict[str, Any]) -> str:
        """Why this step can't be done in private mode, or "" to go ahead."""
        if not self.only():
            return ""
        try:
            return self._refuses(tool, a)
        except (LookupError, RuntimeError, OSError, ValueError, TypeError) as exc:
            return self._no(str(exc.args[0]) if exc.args else "Doji can't tell which window that is.")

    def _refuses(self, tool: str, a: dict[str, Any]) -> str:
        from .desktop_service import is_terminal  # desktop_service needs this module

        hyprland, app = self._desktop.hyprland, self.app()
        if tool == "open_app":
            return "" if self.names(str(a.get("query") or "")) else self._no("That app isn't shared.")
        if tool == "point_at":
            return "" if self._lands_in_app(float(a["x"]), float(a["y"]), None) else self._no("Another window or nothing of the app is at that place.")
        if tool == "type_in_terminal":
            return "" if is_terminal(app) else self._no("The terminal isn't shared.")
        if tool in _KEYBOARD | _POINTER and hyprland.open_menu() and str(a.get("key") or "").strip().lower() not in ("escape", "esc"):
            return self._no("A menu is open on top, and it is hidden from you; Escape closes it.")
        if tool in _KEYBOARD:
            hyprland.resolve_window(str(a.get("window_ref") or ""))  # raises when another app has the keyboard
        elif tool in _POINTER:
            for x, y, window in self._points(tool, a):
                if not self._lands_in_app(x, y, window):
                    return self._no("Another window or nothing of the app is at that place.")
        return ""

    def names(self, query: str) -> bool:
        """Does this mean the shared app?"""
        hyprland, app = self._desktop.hyprland, self.app()
        if hyprland._matches_app_query({"class": app, "initialClass": app}, query) >= 70:
            return bool(query.strip())
        entry = hyprland._find_desktop_entry(query)
        return entry is not None and app.lower() in (str(entry.wm_class or "").lower(), entry.desktop_id.removesuffix(".desktop").lower())

    def _points(self, tool: str, a: dict[str, Any]) -> Iterator[tuple[float, float, dict[str, Any] | None]]:
        """Where on the desktop the mouse would press, and the window that is brought to the front first."""
        d, ref = self._desktop, str(a.get("window_ref") or "").strip()
        ends = [("from_x", "from_y", "from_element_index"), ("to_x", "to_y", "to_element_index")] if tool == "pointer_drag" else [("x", "y", "element_index")]
        for name_x, name_y, name_element in ends:
            x, y, element = a.get(name_x), a.get(name_y), a.get(name_element)
            on_desktop = a.get("coordinate_space") == "screen" if tool == "click" else not ref
            if on_desktop and x is not None and y is not None:
                yield float(x), float(y), None
                continue
            if tool == "mouse_down" and not ref:
                spot = d.hyprland.cursor_position()
                yield float(spot["x"]), float(spot["y"]), None
                continue
            window = d.hyprland.resolve_window(ref)
            if tool == "scroll":
                x = y = element = None  # it scrolls in the middle
            _, px, py = d._resolve_point(window["windowID"], element_index=element, x=x, y=y)
            yield px, py, window

    def _lands_in_app(self, x: float, y: float, window: dict[str, Any] | None) -> bool:
        """True when a window of the app is at this point and nothing else can be above it."""
        hyprland = self._desktop.hyprland
        with self.for_doji():
            clients = hyprland.raw_clients()
        own = next((c for c in clients if window is not None and c.get("address") == window.get("address")), None)
        if own is not None and not on_screen(own):  # another workspace: what is there when it comes up
            space = (own.get("workspace") or {}).get("id")
            clients = [c for c in clients if (c.get("workspace") or {}).get("id") == space and not c.get("hidden")]
        else:
            clients = [c for c in clients if on_screen(c)]
        here = [c for c in clients if (b := _box(c))[0] <= x < b[0] + b[2] and b[1] <= y < b[1] + b[3]]
        app = self.app().lower()
        mine = [c for c in here if app_class(c).lower() == app]
        if not mine or (own is not None and own not in mine):
            return False
        if own is not None and "onTop" in own:  # macOS says which window is in front, and this one is brought there first
            return True
        top = max(_height(c) for c in mine)
        return all(_height(c) < top for c in here if app_class(c).lower() != app)


def _box(client: dict[str, Any]) -> tuple[int, int, int, int]:
    (x, y), (w, h) = client.get("at") or (0, 0), client.get("size") or (0, 0)
    return int(x), int(y), int(w), int(h)


def _height(client: dict[str, Any]) -> int:
    """How far in front a window is. Two of the same height: Doji can't tell which one is on top."""
    if "onTop" in client:  # macOS knows
        return int(client["onTop"])
    special = str((client.get("workspace") or {}).get("name") or "").startswith("special")
    return 4 * special + (2 if client.get("floating") else 1 if client.get("fullscreen") else 0)


def agent_environment(private: bool) -> dict[str, str]:
    """The environment for a coding agent. In private mode its shell can't reach the screen, the windows or the clipboard."""
    env = dict(os.environ)
    if private:
        env.pop("DISPLAY", None)
        # Named, not left out: without a name, programs try the usual ones.
        env["WAYLAND_DISPLAY"] = env["HYPRLAND_INSTANCE_SIGNATURE"] = "doji-private-mode"
    return env
