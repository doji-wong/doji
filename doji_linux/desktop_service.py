"""Core desktop action orchestration combining Hyprland, grim, AT-SPI2, input, and cursor presence."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import threading
import time
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from typing import Any, Callable

from .branding import CONTRACT_VERSION, IS_MAC, OPEN_COMMAND
from .cursor_hub import CursorHub
from .linux.atspi import AtspiBackend
from .linux.hyprland import HyprlandBackend, monitor_box
from .linux.input_backend import LinuxInputBackend
from .linux.screenshot import ScreenshotService
from .private_mode import PrivateMode
from .run_gate import DONE, ENDED, LATE, MAX_TURN_SECONDS, NEXT, NOBODY, STOPPED, WAITING, Run, RunGate

KNOWN_SITES: dict[str, str] = {
    "youtube": "https://youtube.com",
    "you tube": "https://youtube.com",
    "openai": "https://openai.com",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "google": "https://google.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "spotify": "https://open.spotify.com",
    "figma": "https://figma.com",
    "notion": "https://notion.so",
    "reddit": "https://reddit.com",
    "x": "https://x.com",
    "twitter": "https://x.com",
    "medium": "https://medium.com",
    "linkedin": "https://linkedin.com",
    "facebook": "https://facebook.com",
    "instagram": "https://instagram.com",
    "netflix": "https://netflix.com",
    "twitch": "https://twitch.tv",
    "wikipedia": "https://en.wikipedia.org",
    "amazon": "https://amazon.com",
    "substack": "https://substack.com",
    "perplexity": "https://perplexity.ai",
    "hackernews": "https://news.ycombinator.com",
    "hacker news": "https://news.ycombinator.com",
    "google docs": "https://docs.google.com",
    "google sheets": "https://sheets.google.com",
    "google slides": "https://slides.google.com",
    "google drive": "https://drive.google.com",
    "google calendar": "https://calendar.google.com",
    "google maps": "https://maps.google.com",
}


_TERMINALS = ("foot", "kitty", "alacritty", "ghostty", "wezterm", "konsole", "xterm", "terminal", "console", "iterm", "warp")


# Pointing: how big the box is when nobody says, how much text fits next to it, and how long it stays
# when Doji doesn't wait for the user.
POINT_SIZE = (44.0, 32.0)
MAX_POINT_WORDS = 90
POINT_SECONDS = 12.0
# What the agent hears after the user's turn (RunGate.wait_for_step).
_POINTED = {
    DONE: (
        "The user did something. Look at the screen: if it was this step, show the next one; if it was something else, "
        "go on from where they are now. If nothing is left, finish."
    ),
    NEXT: "The user pressed Next: this step is done or not needed. Show the next one, or finish if there is none.",
    WAITING: "The user hasn't done it yet. Repeat the same call to go on waiting.",
    LATE: "Nobody did this step for three minutes. Don't point any more: finish, and say in one or two sentences what is left to do.",
    NOBODY: "Nobody is there to see it. Answer in words.",
    ENDED: STOPPED,
}
# What the agent hears after the user's turn in a game.
_YOUR_TURN = {
    DONE: (
        "The user did something and the screen changed. If their move is finished, make yours and call your_turn again. "
        "If it is still their turn, call your_turn again without doing anything."
    ),
    NEXT: (
        "The user pressed Done, so it is your turn: move now. If your last move isn't on the board, it wasn't possible: make another. "
        "Finish only when the board shows that the game is over."
    ),
    WAITING: "The user hasn't moved yet. Repeat the same call to go on waiting.",
    LATE: "The user hasn't moved for fifteen minutes. Finish: say in one sentence how the game stands.",
    NOBODY: "Nobody is there to play. Finish.",
    ENDED: STOPPED,
}
# How long a move takes to be drawn, and how different a spot must get to count (0 to 255).
TURN_SETTLE_SECONDS = 0.5
TURN_CHANGED = 10
TURN_GRID = 48


@dataclass
class _Turn:
    """The user's turn in a game, and what the board looked like when it began."""

    run: Run
    box: tuple[int, int, int, int]
    window: str
    picture: Any
    actions: int
    deadline: float
    open: bool = True  # the last call ended before the user had moved


def _same_box(one: tuple[int, int, int, int], other: tuple[int, int, int, int]) -> bool:
    """The same board: a model never measures it exactly the same twice."""
    return all(abs(a - b) <= 40 for a, b in zip(one, other))


def small_picture(path: Any, crop: tuple[int, int, int, int] | None = None) -> Any:
    """A tiny grey copy of a picture or a part of it, only to see whether something changed; None when it can't be read."""
    try:
        from PIL import Image

        with Image.open(path) as picture:
            return picture.convert("L").crop(crop or (0, 0, *picture.size)).resize((TURN_GRID, TURN_GRID), Image.Resampling.BOX)
    except (ImportError, OSError, AttributeError, TypeError, ValueError):
        return None


def changed(before: Any, now: Any) -> bool:
    """True when a spot on the board looks different, or when there is no picture to tell."""
    if before is None or now is None:
        return True
    return max(abs(a - b) for a, b in zip(before.tobytes(), now.tobytes())) >= TURN_CHANGED


def is_terminal(window_class: str) -> bool:
    low = window_class.lower()
    return any(name in low for name in _TERMINALS)


class DesktopService:
    """Implements all Doji v1 desktop inspection, window motion, and input routes on Arch Linux."""

    def __init__(
        self,
        hyprland: HyprlandBackend | None = None,
        screenshots: ScreenshotService | None = None,
        atspi: AtspiBackend | None = None,
        input_backend: LinuxInputBackend | None = None,
        cursor_hub: CursorHub | None = None,
        interaction_mode_provider: Callable[[], str] | None = None,
    ) -> None:
        self.hyprland = hyprland or HyprlandBackend()
        self.screenshots = screenshots or ScreenshotService()
        self.atspi = atspi or AtspiBackend()
        self.input = input_backend or LinuxInputBackend()
        self.cursor = cursor_hub or CursorHub()
        # Stop, pause and the user taking over; asked before every action (see action_log.py).
        self.gate = RunGate()
        self._turn: _Turn | None = None
        # What Doji refuses or asks about first; AgentRouteService sets it, as it knows the safety mode.
        self.guard: Any = None
        # The one app the agent may see, when the user shares only that.
        self.privacy = PrivateMode(self)
        self.hyprland.only = self.privacy.only
        self.screenshots.only = self.privacy.pictures
        self.atspi.sure = lambda: bool(self.privacy.only())
        if hasattr(self.input, "keep_going"):
            self.input.keep_going = self.gate.may_go_on
        self._interaction_mode_provider = interaction_mode_provider
        self._lane_guard = threading.Lock()
        self._window_lanes: dict[str, threading.RLock] = {}
        # windowID -> (scaleX, scaleY) mapping pixels of the latest screenshot to window-logical points,
        # so models can click at coordinates they measured on the (possibly downscaled) image.
        self._shot_scale: dict[str, tuple[float, float]] = {}
        if hasattr(self.input, "set_cursor_mover") and hasattr(self.hyprland, "move_cursor"):
            self.input.set_cursor_mover(self.hyprland.move_cursor)
        if hasattr(self.input, "set_cursor_position_provider") and hasattr(self.hyprland, "cursor_position"):
            self.input.set_cursor_position_provider(self.hyprland.cursor_position)
        if hasattr(self.input, "set_layout_provider") and hasattr(self.hyprland, "layout_bounds"):
            self.input.set_layout_provider(self.hyprland.layout_bounds)
        if hasattr(self.input, "set_interaction_mode_provider"):
            self.input.set_interaction_mode_provider(self.interaction_mode)
        if hasattr(self.cursor, "set_cursor_position_provider") and hasattr(self.hyprland, "cursor_position"):
            self.cursor.set_cursor_position_provider(self.hyprland.cursor_position)

    def interaction_mode(self) -> str:
        if self._interaction_mode_provider is None:
            return "end_user"
        try:
            mode = str(self._interaction_mode_provider() or "end_user")
            return mode if mode in ("end_user", "fast") else "end_user"
        except Exception:
            return "end_user"

    def _is_end_user_mode(self) -> bool:
        return self.interaction_mode() == "end_user"

    def _window_lock(self, window_id: str) -> threading.RLock:
        with self._lane_guard:
            lock = self._window_lanes.get(window_id)
            if lock is None:
                lock = threading.RLock()
                self._window_lanes[window_id] = lock
            return lock

    def list_apps(self) -> dict[str, Any]:
        return self.hyprland.list_apps()

    def list_windows(self, app_query: str = "") -> dict[str, Any]:
        return self.hyprland.list_windows(app_query)

    def open_app(self, query: str) -> dict[str, Any]:
        return self.hyprland.open_or_activate(query)

    def get_window_state(
        self,
        window_ref: str,
        max_nodes: int = 650,
        image_mode: str = "path",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        active_before = self.hyprland.active_window()
        frontmost_before = str(active_before.get("class")) if active_before else None

        t_res0 = time.perf_counter()
        resolved = self.hyprland.resolve_window(window_ref)
        resolve_ms = (time.perf_counter() - t_res0) * 1000.0

        state_token = f"st-{uuid.uuid4().hex[:12]}"
        alone = self.hyprland.capture_handle(resolved)

        # Capture the accessibility tree and screenshot concurrently; both are read-only and independent.
        shot_box: dict[str, Any] = {}

        def _capture_shot() -> None:
            t_shot0 = time.perf_counter()
            try:
                shot_box["screenshot"] = self.screenshots.capture_window(
                    resolved, state_token=state_token, image_mode=image_mode, alone=alone
                )
            except BaseException as exc:  # noqa: BLE001
                shot_box["error"] = exc
            finally:
                shot_box["ms"] = (time.perf_counter() - t_shot0) * 1000.0

        shot_thread = threading.Thread(target=_capture_shot, name="doji-shot", daemon=True)
        shot_thread.start()

        t_ax0 = time.perf_counter()
        try:
            tree, focused_element, ax_notes = self.atspi.capture_window_tree(resolved, max_nodes=max_nodes)
            capture_ms = (time.perf_counter() - t_ax0) * 1000.0
        finally:
            shot_thread.join()

        if "error" in shot_box:
            raise shot_box["error"]
        screenshot = shot_box["screenshot"]
        screenshot_ms = float(shot_box.get("ms") or 0.0)
        self._remember_screenshot_scale(resolved["windowID"], screenshot)

        active_after = self.hyprland.active_window()
        frontmost_after = str(active_after.get("class")) if active_after else None

        notes = list(ax_notes)
        if screenshot.get("captureError"):
            notes.append(str(screenshot["captureError"]))

        total_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "contractVersion": CONTRACT_VERSION,
            "stateToken": state_token,
            "window": resolved,
            "screenshot": screenshot,
            "tree": tree,
            "menuPresentation": None,
            "focusedElement": focused_element,
            "selectionSummary": None,
            "backgroundSafety": {
                "frontmostBefore": {"bundleID": frontmost_before},
                "frontmostAfter": {"bundleID": frontmost_after},
                "backgroundSafeReadObserved": frontmost_before == frontmost_after,
                "backgroundSafeObserved": frontmost_before == frontmost_after,
            },
            "performance": {
                "resolveMs": round(resolve_ms, 2),
                "captureMs": round(capture_ms, 2),
                "projectionMs": 0.0,
                "screenshotMs": round(screenshot_ms, 2),
                "totalMs": round(total_ms, 2),
            },
            "debug": None,
            "notes": notes,
        }

    def _remember_screenshot_scale(self, window_id: str, screenshot: dict[str, Any]) -> None:
        contract = (screenshot or {}).get("coordinateContract") or {}
        scale = contract.get("scaleToWindowLogical") or {}
        if scale.get("x") and scale.get("y"):
            self._shot_scale[window_id] = (float(scale["x"]), float(scale["y"]))

    def screenshot_point_to_global(self, window_id: str, frame: dict[str, Any], x: float, y: float) -> tuple[float, float]:
        """Convert pixel coordinates measured on the latest screenshot of a window into global logical coordinates."""
        sx, sy = self._shot_scale.get(window_id, (1.0, 1.0))
        return frame["x"] + float(x) * sx, frame["y"] + float(y) * sy

    def _element_frame(self, resolved: dict[str, Any], element_index: int) -> dict[str, float] | None:
        """Where a listed element is now, in global coordinates; None when it has no position."""
        cached = self.atspi.get_cached_node(resolved["windowID"], int(element_index))
        if not cached:
            return None
        locate = getattr(self.atspi, "element_frame", None)
        return (locate(resolved, int(element_index)) if callable(locate) else None) or cached.dto.get("frameAppKit")

    def _keyboard_target(self, window_ref: str | None) -> tuple[dict[str, Any] | None, bool]:
        """The window to type into, and whether to focus it first. With no window given, the keyboard
        focus stays where it is: it may be in a menu or launcher, which isn't a window."""
        if (window_ref or "").strip():
            return self.hyprland.resolve_window(str(window_ref)), True
        try:
            return self.hyprland.resolve_window(""), False
        except KeyError:
            return None, False

    def _type_into(self, resolved: dict[str, Any] | None, text: str) -> tuple[bool, str, str]:
        if "\n" not in text or (resolved is not None and is_terminal(str(resolved.get("bundleID") or ""))):
            return self.input.type_text(text)
        # Outside a terminal, Return may send a message, so text with line breaks is pasted whole.
        return self.input.type_text(text, press_return=False)

    def _window_center(self, resolved: dict[str, Any] | None) -> tuple[float, float]:
        if resolved is None:
            pos = self.hyprland.cursor_position()
            return float(pos.get("x") or 0.0), float(pos.get("y") or 0.0)
        frame = resolved["frameAppKit"]
        return frame["x"] + frame["width"] * 0.5, frame["y"] + frame["height"] * 0.5

    def _real_cursor_or_center(self, resolved: dict[str, Any] | None) -> tuple[float, float]:
        """Keep non-pointer overlay events anchored to the real mouse instead of detaching to window center."""
        try:
            pos = self.hyprland.cursor_position() or {}
            if pos.get("x") is not None and pos.get("y") is not None:
                return float(pos["x"]), float(pos["y"])
        except Exception:
            pass
        return self._window_center(resolved)

    def _is_native_input(self, method: str) -> bool:
        """True when self.input.<method> is LinuxInputBackend or MacHands' real method (not a test override/fake)."""
        fn = getattr(self.input, method, None)
        return str(getattr(fn, "__qualname__", "")).startswith(("LinuxInputBackend.", "MacHands."))

    def _step_cb(self, cursor_id: str, *, dragging: bool = False) -> Callable[[float, float], None] | None:
        """Per-frame overlay tracking callback on Linux; None on macOS so native single-IPC Swift glides stay fast."""
        if IS_MAC or getattr(getattr(self.input, "_pointer", None), "native_motion", False):
            return None
        return lambda px, py: self.cursor.pointer_step(cursor_id, px, py, dragging=dragging)

    def _glide_pointer_live(
        self,
        cursor_id: str,
        x: float,
        y: float,
        *,
        duration_ms: int | None = None,
        dragging: bool = False,
    ) -> bool:
        """Visibly glide the real pointer in end_user mode with pixel-locked blue overlay tracking."""
        if not self._is_end_user_mode() or not self.input.pointer_available():
            return False
        move_fn = getattr(self.input, "move_to", None)
        if not callable(move_fn):
            return False
        try:
            if self._is_native_input("move_to"):
                ok, _, _ = move_fn(x, y, duration_ms=duration_ms, on_step=self._step_cb(cursor_id, dragging=dragging))
            else:
                ok, _, _ = move_fn(x, y)
            return bool(ok)
        except Exception:
            return False

    def _scroll_anchor(self, resolved: dict[str, Any]) -> tuple[float, float]:
        """Keep the cursor where it is when it already sits inside the window's content area; else use center."""
        frame = resolved["frameAppKit"]
        try:
            pos = self.hyprland.cursor_position()
            px, py = float(pos.get("x", -1.0)), float(pos.get("y", -1.0))
        except Exception:
            return self._window_center(resolved)
        margin_x = min(24.0, frame["width"] * 0.15)
        margin_top = min(64.0, frame["height"] * 0.25)
        margin_bot = min(24.0, frame["height"] * 0.15)
        if (
            frame["x"] + margin_x <= px <= frame["x"] + frame["width"] - margin_x
            and frame["y"] + margin_top <= py <= frame["y"] + frame["height"] - margin_bot
        ):
            return px, py
        return self._window_center(resolved)

    def window_at(self, x: float, y: float) -> dict[str, Any] | None:
        """The visible window under a point: the focused one first, then floating ones, then tiled."""
        hits = []
        for win in self.list_windows("").get("windows") or []:
            f = win.get("frameAppKit") or {}
            if win.get("isOnScreen") and f.get("x", 0) <= x < f.get("x", 0) + f.get("width", 0) and f.get("y", 0) <= y < f.get("y", 0) + f.get("height", 0):
                hits.append(win)
        if not IS_MAC:  # there they come with the front one first
            hits.sort(key=lambda w: (not w.get("isFocused"), not w.get("floating")))
        return hits[0] if hits else None

    def observe_desktop(
        self,
        selected_window: str | None = None,
        max_nodes: int = 500,
        image_mode: str = "path",
        include_window_state: bool = True,
    ) -> dict[str, Any]:
        apps = self.list_apps()
        mouse = self.hyprland.cursor_position()
        frontmost = apps.get("frontmostApp")
        front_windows: list[dict[str, Any]] = []
        if frontmost and frontmost.get("bundleID"):
            front_windows = self.list_windows(frontmost["bundleID"])["windows"]

        target_window_id = (selected_window or "").strip() or None
        if not target_window_id and front_windows:
            best = next((w for w in front_windows if w.get("isFocused") or w.get("isOnScreen")), front_windows[0])
            target_window_id = best["windowID"]

        observed_summary = None
        if target_window_id and include_window_state:
            try:
                state = self.get_window_state(target_window_id, max_nodes=max_nodes, image_mode=image_mode)
                shot = state.get("screenshot") or {}
                img = shot.get("image") or {}
                tree = state.get("tree") or {}
                nodes = tree.get("nodes") or []
                observed_summary = {
                    "stateToken": state["stateToken"],
                    "window": state["window"],
                    "screenshot": {
                        "status": shot.get("status"),
                        "imagePath": img.get("imagePath"),
                        "pixelWidth": img.get("pixelWidth"),
                        "pixelHeight": img.get("pixelHeight"),
                        "coordinateOrigin": img.get("coordinateOrigin"),
                        "coordinateSpace": img.get("coordinateSpace"),
                        "captureKind": img.get("captureKind"),
                        "captureError": shot.get("captureError"),
                        "attachedToModel": bool(img.get("imagePath")),
                    },
                    "focusedElement": state["focusedElement"],
                    "tree": {
                        "nodeCount": tree.get("nodeCount", 0),
                        "truncated": tree.get("truncated", False),
                        "renderedTextPreview": str(tree.get("renderedText") or "")[:1500],
                        "nodes": nodes[:120],
                    },
                    "notes": state.get("notes", []),
                }
            except Exception:
                observed_summary = None

        notes = [
            "Observed active Hyprland desktop and captured a screenshot for visual context."
            if observed_summary
            else "No active window screenshot was available. Use list_windows or open_app first."
        ]
        return {
            "contractVersion": CONTRACT_VERSION,
            "currentMouseAppKit": mouse,
            "selectedWindowHint": selected_window,
            "frontmostApp": frontmost,
            "runningApps": (apps.get("runningApps") or [])[:24],
            "frontmostWindows": front_windows[:12],
            "observedWindow": observed_summary,
            "notes": notes,
        }

    def highlight_window(
        self,
        window_ref: str,
        cursor: dict[str, Any] | None = None,
        hold_seconds: float = 1.2,
    ) -> dict[str, Any]:
        cursor_dto = self.cursor.resolve_session(cursor)
        active_before = self.hyprland.active_window()
        frontmost_before = str(active_before.get("class")) if active_before else None

        resolved = self.hyprland.focus_window(window_ref)
        frame = resolved["frameAppKit"]
        anchor_x = frame["x"] + frame["width"] * 0.5
        anchor_y = frame["y"] + min(24.0, max(12.0, frame["height"] * 0.05))
        self._glide_pointer_live(cursor_dto["id"], anchor_x, anchor_y)
        self.cursor.highlight(cursor_dto["id"], anchor_x, anchor_y, frame=frame, hold_seconds=hold_seconds)

        active_after = self.hyprland.active_window()
        frontmost_after = str(active_after.get("class")) if active_after else None

        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": True,
            "cursor": cursor_dto,
            "window": resolved,
            "points": [{"label": "titlebar_anchor", "x": anchor_x, "y": anchor_y}],
            "backgroundSafety": {
                "frontmostBefore": {"bundleID": frontmost_before},
                "frontmostAfter": {"bundleID": frontmost_after},
                "backgroundSafeObserved": False,
            },
            "notes": [f"Focused and highlighted '{resolved['title']}' with Doji cursor."],
        }

    def point_at(
        self,
        text: str,
        *,
        x: float | None = None,
        y: float | None = None,
        width: float | None = None,
        height: float | None = None,
        window_ref: str = "",
        element_index: int | None = None,
        wait: bool = True,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Show the user where something is, with a few words next to it, and wait until they have done it.

        Nothing is clicked or typed, so this works where actions are refused: it isn't one (action_log.py).
        x and y are the middle: global, or with a window pixels on its latest screenshot.
        """
        words = " ".join(str(text or "").split())
        if not words:
            raise ValueError("Say in a few words what the user has to do there.")
        if len(words) > MAX_POINT_WORDS:
            words = words[: MAX_POINT_WORDS - 1].rstrip() + "…"
        owner = self.gate.owner()
        if owner is not None and (owner.stopped or owner.unattended):
            return self._pointed(False, STOPPED if owner.stopped else "Nobody is there to see it. Answer in words.")
        frame = self._point_frame(window_ref, element_index, x, y, width, height)
        if frame is None:
            return self._pointed(False, "That window isn't on the screen now. First tell the user how to get to it.")
        middle = {"x": frame["x"] + frame["width"] / 2, "y": frame["y"] + frame["height"] / 2}
        if hidden := self.privacy.refuses("point_at", middle):
            return self._pointed(False, hidden)
        cid = self.cursor.resolve_session(cursor)["id"]
        if not wait or owner is None:  # outside a run Doji doesn't notice what the user does
            self.cursor.point(cid, frame, words, hold_seconds=POINT_SECONDS)
            return self._pointed(True, f"Doji points at it for {POINT_SECONDS:.0f} seconds.")
        if self.gate.showing != words:  # else an agent goes on waiting for the same step
            self.cursor.point(cid, frame, words)
        answer = self.gate.wait_for_step(words)
        if answer != WAITING:
            self.cursor.point_end(cid)
        return self._pointed(answer in (DONE, NEXT, WAITING), _POINTED[answer], answer)

    def your_turn(
        self,
        text: str = "",
        *,
        clicks: int = 2,
        x: float | None = None,
        y: float | None = None,
        width: float | None = None,
        height: float | None = None,
        window_ref: str = "",
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Wait while the user makes their move in a game. Doji looks by itself whether anything changed, so a piece that is
        picked up and put back doesn't cost a model call.

        `clicks` is how many clicks one move takes. The box is the board, in the same coordinates as in point_at; without it the
        whole window counts. Like point_at this isn't an action (action_log.py): the user's mouse is what it waits for.
        """
        words = " ".join(str(text or "").split())[:MAX_POINT_WORDS] or "Your turn"
        owner = self.gate.owner()
        if owner is None:
            return self._pointed(False, "Only inside a request to Doji: nobody is playing.")
        if owner.stopped or owner.unattended:
            return self._pointed(False, _YOUR_TURN[ENDED if owner.stopped else NOBODY])
        self.cursor.hide_hand(self.cursor.resolve_session(cursor)["id"])
        clicks = max(1, min(6, int(clicks or 1)))
        turn, box = self._turn, self._turn_box(window_ref, x, y, width, height)
        if turn is None or turn.run is not owner or turn.actions != self.gate.actions or not _same_box(turn.box, box):
            early = owner.touched  # they moved while Doji was finishing its own move
            self.gate.sleep(TURN_SETTLE_SECONDS)
            picture = None if early or owner.touched else self._board(box)
            turn = self._turn = _Turn(owner, box, self._window_in_front(), picture, self.gate.actions, time.monotonic() + MAX_TURN_SECONDS)
        elif not turn.open:
            clicks = 1  # the model saw half a move, such as a piece picked up: the next click ends it
            turn.deadline = time.monotonic() + MAX_TURN_SECONDS
        turn.open = True
        while True:
            answer = self.gate.wait_for_step(words, clicks=clicks, seconds=max(0.0, turn.deadline - time.monotonic()))
            if answer != DONE:
                break
            if turn.window and self._window_in_front() not in ("", turn.window):
                continue  # they are doing something else for a moment
            self.gate.sleep(TURN_SETTLE_SECONDS)
            before, turn.picture = turn.picture, self._board(turn.box)
            if changed(before, turn.picture):
                break
        turn.open = answer == WAITING
        return self._pointed(answer in (DONE, NEXT, WAITING), _YOUR_TURN[answer], answer)

    def _turn_box(
        self, window_ref: str, x: float | None, y: float | None, width: float | None, height: float | None
    ) -> tuple[int, int, int, int]:
        """The board in global coordinates, or the window in front, or the screen."""
        frame = None
        if None not in (x, y, width, height):
            frame = self._point_frame(window_ref, None, x, y, width, height)
        elif window := next((w for w in self.list_windows("").get("windows") or [] if w.get("isFocused")), None):
            frame = window["frameAppKit"]
        if frame is None:
            monitors = self.hyprland.monitors()
            active = next((m for m in monitors if m.get("focused")), monitors[0] if monitors else None)
            return monitor_box(active) if active else (0, 0, 1, 1)
        return round(frame["x"]), round(frame["y"]), max(1, round(frame["width"])), max(1, round(frame["height"]))

    def _window_in_front(self) -> str:
        return next((w["windowID"] for w in self.list_windows("").get("windows") or [] if w.get("isFocused")), "")

    def _board(self, box: tuple[int, int, int, int]) -> Any:
        return small_picture((self.screenshots.capture_area(*box).get("image") or {}).get("imagePath"))

    @staticmethod
    def _pointed(ok: bool, summary: str, answer: str = "") -> dict[str, Any]:
        return {"contractVersion": CONTRACT_VERSION, "ok": ok, "summary": summary, **({"user": answer} if answer else {})}

    def _point_frame(
        self, window_ref: str, element_index: int | None, x: float | None, y: float | None, width: float | None, height: float | None
    ) -> dict[str, float] | None:
        """The box to point at, in global coordinates; None when its window can't be seen."""
        size = (float(width or POINT_SIZE[0]), float(height or POINT_SIZE[1]))
        if not window_ref.strip():
            if x is None or y is None:
                raise ValueError("Give x and y, or a window.")
            left, top, (wide, high) = float(x) - size[0] / 2, float(y) - size[1] / 2, size
        else:
            window = self.hyprland.resolve_window(window_ref)
            if not window.get("isOnScreen"):
                return None
            box = dict(window["frameAppKit"])
            if element_index is not None:
                box = self._element_frame(window, element_index) or box
            elif x is not None and y is not None:
                across, down = self._shot_scale.get(window["windowID"], (1.0, 1.0))
                middle_x, middle_y = self.screenshot_point_to_global(window["windowID"], window["frameAppKit"], x, y)
                box = {"width": size[0] * across, "height": size[1] * down}
                box |= {"x": middle_x - box["width"] / 2, "y": middle_y - box["height"] / 2}
            left, top, wide, high = (float(box[k]) for k in ("x", "y", "width", "height"))
        return {"x": left, "y": top, "width": wide, "height": high}

    def click(
        self,
        window_ref: str,
        element_index: int | None = None,
        x: float | None = None,
        y: float | None = None,
        click_count: int = 1,
        mouse_button: str = "left",
        cursor: dict[str, Any] | None = None,
        image_mode: str = "omit",
        coordinate_space: str = "window",
    ) -> dict[str, Any]:
        """Click in a window, or with coordinate_space="screen" at global x/y on whatever is there
        (a menu, a launcher or a popup isn't a window)."""
        cursor_dto = self.cursor.resolve_session(cursor)
        if coordinate_space == "screen":
            if x is None or y is None:
                raise ValueError("A screen click needs x and y.")
            pressed = {"done": False}

            def _on_press(px: float, py: float) -> None:
                pressed["done"] = True
                self.cursor.click(cursor_dto["id"], px, py, click_count=click_count)

            if self._is_native_input("click_at"):
                ok, primitive, detail = self.input.click_at(
                    float(x),
                    float(y),
                    click_count=click_count,
                    mouse_button=mouse_button,
                    on_step=self._step_cb(cursor_dto["id"]),
                    on_press=_on_press,
                )
            else:
                ok, primitive, detail = self.input.click_at(float(x), float(y), click_count=click_count, mouse_button=mouse_button)
            if not pressed["done"]:
                self.cursor.click(cursor_dto["id"], float(x), float(y), click_count=click_count)
            return self._click_response(
                ok=ok,
                classification="success" if ok else "unsupported",
                summary=detail,
                resolved=self.window_at(float(x), float(y)),
                cursor_dto=cursor_dto,
                final_route="coordinate_xy" if ok else "rejected",
                click_count=click_count,
                mouse_button=mouse_button,
                element_index=None,
                x=float(x),
                y=float(y),
                notes=[f"{primitive}: {detail}"],
                warnings=[] if ok else [detail],
            )
        resolved = self.hyprland.resolve_window(window_ref)
        with self._window_lock(resolved["windowID"]):
            frame = resolved["frameAppKit"]
            notes: list[str] = []
            warnings: list[str] = []

            # 1. Resolve element_index if provided.
            # In end_user mode, prefer a physical pointer glide+click when coordinates and a pointer are available,
            # so Doji visibly moves the mouse and clicks like a real user.
            if element_index is not None and mouse_button == "left" and click_count == 1:
                ef = self._element_frame(resolved, element_index)
                has_bounds = ef is not None
                prefer_physical = self._is_end_user_mode() and has_bounds and self.input.pointer_available()

                if not prefer_physical:
                    if ef is not None:
                        cx = ef["x"] + ef["width"] * 0.5
                        cy = ef["y"] + ef["height"] * 0.5
                        self.cursor.click(cursor_dto["id"], cx, cy, click_count=1)
                    ok_ax, ax_note = self.atspi.perform_action(resolved["windowID"], int(element_index))
                    notes.append(ax_note)
                    if ok_ax:
                        return self._click_response(
                            ok=True,
                            classification="success",
                            summary=f"Clicked element {element_index} via AT-SPI2.",
                            resolved=resolved,
                            cursor_dto=cursor_dto,
                            final_route="semantic_ax",
                            click_count=click_count,
                            mouse_button=mouse_button,
                            element_index=element_index,
                            x=x,
                            y=y,
                            notes=notes,
                            warnings=warnings,
                        )
                # Physical pointer click using cached element center coordinates
                if ef is not None:
                    gx = ef["x"] + ef["width"] * 0.5
                    gy = ef["y"] + ef["height"] * 0.5
                else:
                    return self._click_response(
                        ok=False,
                        classification="unsupported",
                        summary=f"Element {element_index} had no AT-SPI2 action or coordinates.",
                        resolved=resolved,
                        cursor_dto=cursor_dto,
                        final_route="rejected",
                        click_count=click_count,
                        mouse_button=mouse_button,
                        element_index=element_index,
                        x=x,
                        y=y,
                        notes=notes,
                        warnings=["Call get_window_state first or supply window-relative x/y coordinates."],
                    )
            else:
                if element_index is not None:
                    ef = self._element_frame(resolved, element_index)
                    if ef is not None:
                        gx = ef["x"] + ef["width"] * 0.5
                        gy = ef["y"] + ef["height"] * 0.5
                    elif x is not None and y is not None:
                        gx, gy = self.screenshot_point_to_global(resolved["windowID"], frame, float(x), float(y))
                    else:
                        gx = frame["x"] + frame["width"] * 0.5
                        gy = frame["y"] + frame["height"] * 0.5
                elif x is None or y is None:
                    gx = frame["x"] + frame["width"] * 0.5
                    gy = frame["y"] + frame["height"] * 0.5
                else:
                    # x/y are pixels on the latest screenshot of this window (window_image_pixels contract);
                    # rescale to logical points because screenshots may be downscaled or HiDPI.
                    gx, gy = self.screenshot_point_to_global(resolved["windowID"], frame, float(x), float(y))

            self.hyprland.focus_window(resolved["windowID"])
            pressed = {"done": False}

            def _on_press_win(px: float, py: float) -> None:
                pressed["done"] = True
                self.cursor.click(cursor_dto["id"], px, py, click_count=click_count)

            if self._is_native_input("click_at"):
                ok, primitive, detail = self.input.click_at(
                    gx,
                    gy,
                    click_count=click_count,
                    mouse_button=mouse_button,
                    on_step=self._step_cb(cursor_dto["id"]),
                    on_press=_on_press_win,
                )
            else:
                ok, primitive, detail = self.input.click_at(gx, gy, click_count=click_count, mouse_button=mouse_button)
            if not pressed["done"]:
                self.cursor.click(cursor_dto["id"], gx, gy, click_count=click_count)
            notes.append(f"{primitive}: {detail}")
            if not ok:
                warnings.append(detail)
            return self._click_response(
                ok=ok,
                classification="success" if ok else "unsupported",
                summary=detail,
                resolved=resolved,
                cursor_dto=cursor_dto,
                final_route="coordinate_xy" if ok else "rejected",
                click_count=click_count,
                mouse_button=mouse_button,
                element_index=element_index,
                x=gx,
                y=gy,
                notes=notes,
                warnings=warnings,
            )

    @staticmethod
    def _click_response(
        *,
        ok: bool,
        classification: str,
        summary: str,
        resolved: dict[str, Any] | None,
        cursor_dto: dict[str, Any],
        final_route: str,
        click_count: int,
        mouse_button: str,
        element_index: int | None,
        x: float | None,
        y: float | None,
        notes: list[str],
        warnings: list[str],
    ) -> dict[str, Any]:
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": ok,
            "classification": classification,
            "failureDomain": None if ok else "transport",
            "summary": summary,
            "window": resolved,
            "requestedTarget": {
                "kind": "element" if element_index is not None else "coordinate",
                "elementIndex": element_index,
                "x": x,
                "y": y,
                "coordinateSpace": "window_image_pixels",
            },
            "clickCount": click_count,
            "mouseButton": mouse_button,
            "finalRoute": final_route,
            "fallbackReason": "none" if ok else "transport_failed",
            "cursor": {
                "session": cursor_dto,
                "targetPointAppKit": {"x": x or 0.0, "y": y or 0.0},
                "moved": True,
                "movement": "swoopy",
                "warnings": [],
            },
            "warnings": warnings,
            "notes": notes,
        }

    def scroll(
        self,
        window_ref: str,
        direction: str = "down",
        pages: float = 1,
        element_index: int | None = None,
        cursor: dict[str, Any] | None = None,
        x: float | None = None,
        y: float | None = None,
    ) -> dict[str, Any]:
        """Scroll a window at its center, or whatever is under global x/y when they are given."""
        cursor_dto = self.cursor.resolve_session(cursor)
        at_point = x is not None and y is not None and not (window_ref or "").strip()
        resolved = self.window_at(float(x), float(y)) if at_point else self.hyprland.resolve_window(window_ref)  # type: ignore[arg-type]
        with self._window_lock(resolved["windowID"] if resolved else ""):
            if at_point:
                cx, cy = float(x), float(y)  # type: ignore[arg-type]
            else:
                assert resolved is not None
                self.hyprland.focus_window(resolved["windowID"])
                cx, cy = self._scroll_anchor(resolved)
            if self._is_native_input("scroll_at"):
                ok, primitive, detail = self.input.scroll_at(cx, cy, direction=direction, pages=pages, on_step=self._step_cb(cursor_dto["id"]))
            else:
                ok, primitive, detail = self.input.scroll_at(cx, cy, direction=direction, pages=pages)
            self.cursor.scroll(cursor_dto["id"], cx, cy, direction=direction)
            if not ok and direction.lower() in ("up", "down"):
                # Keyboard fallback when there is no pointer to scroll with
                key = "Page_Down" if direction.lower() == "down" else "Page_Up"
                all_ok = True
                for _ in range(max(1, min(10, int(pages)))):
                    k_ok, _, k_note = self.input.press_key(key)
                    all_ok = all_ok and k_ok
                ok = all_ok
                primitive = "wtype_page_key_fallback"
                detail = f"Scrolled {direction} using {pages}x {key} fallback ({detail})."
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": ok,
                "classification": "success" if ok else "unsupported",
                "summary": detail,
                "window": resolved,
                "cursor": cursor_dto,
                "notes": [f"{primitive}: {detail}"],
                "warnings": [] if ok else [detail],
            }

    def perform_secondary_action(
        self,
        window_ref: str,
        element_index: int,
        action: str,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cursor_dto = self.cursor.resolve_session(cursor)
        resolved = self.hyprland.resolve_window(window_ref)
        with self._window_lock(resolved["windowID"]):
            ok, note = self.atspi.perform_action(resolved["windowID"], int(element_index), action_name=action)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": ok,
                "classification": "success" if ok else "unsupported",
                "summary": note,
                "window": resolved,
                "cursor": cursor_dto,
                "notes": [note],
                "warnings": [] if ok else [note],
            }

    def type_text(
        self,
        window_ref: str,
        text: str,
        element_index: int | None = None,
        focus_assist_mode: str | None = None,
        cursor: dict[str, Any] | None = None,
        submit: bool = False,
    ) -> dict[str, Any]:
        cursor_dto = self.cursor.resolve_session(cursor)
        resolved, needs_focus = self._keyboard_target(window_ref)
        with self._window_lock(resolved["windowID"] if resolved else ""):
            if needs_focus and resolved is not None:
                self.hyprland.focus_window(resolved["windowID"])
            tx, ty = self._real_cursor_or_center(resolved)
            if element_index is not None and resolved is not None:
                ef = self._element_frame(resolved, element_index)
                if ef is not None:
                    tx = ef["x"] + ef["width"] * 0.5
                    ty = ef["y"] + ef["height"] * 0.5
                    if self._is_native_input("click_at"):
                        self.input.click_at(tx, ty, click_count=1, on_step=self._step_cb(cursor_dto["id"]))
                    else:
                        self.input.click_at(tx, ty, click_count=1)
            self.cursor.typing(cursor_dto["id"], tx, ty, text_length=len(text))
            ok, primitive, detail = self._type_into(resolved, text) if text or not submit else (True, "none", "")
            if ok and submit:
                ok, primitive, detail = self.input.press_key("return")
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": ok,
                "classification": "success" if ok else "unsupported",
                "summary": detail,
                "window": resolved,
                "cursor": {
                    "session": cursor_dto,
                    "targetPointAppKit": {"x": tx, "y": ty},
                    "moved": True,
                    "movement": "swoopy",
                    "warnings": [],
                },
                "notes": [f"{primitive}: {detail}"],
                "warnings": [] if ok else [detail],
            }

    def press_key(
        self,
        window_ref: str,
        key: str,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cursor_dto = self.cursor.resolve_session(cursor)
        resolved, needs_focus = self._keyboard_target(window_ref)
        with self._window_lock(resolved["windowID"] if resolved else ""):
            if needs_focus and resolved is not None:
                self.hyprland.focus_window(resolved["windowID"])
            kx, ky = self._real_cursor_or_center(resolved)
            self.cursor.keycap(cursor_dto["id"], kx, ky, key=key)
            ok, primitive, detail = self.input.press_key(key)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": ok,
                "classification": "success" if ok else "unsupported",
                "summary": detail,
                "window": resolved,
                "cursor": cursor_dto,
                "notes": [f"{primitive}: {detail}"],
                "warnings": [] if ok else [detail],
            }

    def set_value(
        self,
        window_ref: str,
        element_index: int,
        value: str,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cursor_dto = self.cursor.resolve_session(cursor)
        resolved = self.hyprland.resolve_window(window_ref)
        with self._window_lock(resolved["windowID"]):
            ok, note = self.atspi.set_value(resolved["windowID"], int(element_index), value)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": ok,
                "classification": "success" if ok else "unsupported",
                "summary": note,
                "window": resolved,
                "requestedValue": {"original": value},
                "cursor": cursor_dto,
                "notes": [note],
                "warnings": [] if ok else [note],
            }

    def _resolve_point(
        self,
        window_ref: str | None,
        *,
        element_index: int | None = None,
        x: float | None = None,
        y: float | None = None,
    ) -> tuple[dict[str, Any] | None, float, float]:
        """Resolve a target point to global logical coordinates (supports window element, screenshot pixels, or global x/y)."""
        win_ref = (window_ref or "").strip()
        if not win_ref:
            if x is None or y is None:
                raise ValueError("Provide either a window or global (x, y) coordinates.")
            return None, float(x), float(y)

        resolved = self.hyprland.resolve_window(win_ref)
        frame = resolved["frameAppKit"]
        if element_index is not None:
            ef = self._element_frame(resolved, element_index)
            if ef is not None:
                return resolved, ef["x"] + ef["width"] * 0.5, ef["y"] + ef["height"] * 0.5
        if x is not None and y is not None:
            gx, gy = self.screenshot_point_to_global(resolved["windowID"], frame, float(x), float(y))
            return resolved, gx, gy
        return resolved, frame["x"] + frame["width"] * 0.5, frame["y"] + frame["height"] * 0.5

    def move_mouse(
        self,
        window_ref: str | None = None,
        x: float | None = None,
        y: float | None = None,
        element_index: int | None = None,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Smoothly move/hover the real mouse cursor to a target point without clicking."""
        cursor_dto = self.cursor.resolve_session(cursor)
        resolved, gx, gy = self._resolve_point(window_ref, element_index=element_index, x=x, y=y)
        if self._is_native_input("move_to"):
            ok, primitive, detail = self.input.move_to(gx, gy, on_step=self._step_cb(cursor_dto["id"]))
        else:
            ok, primitive, detail = self.input.move_to(gx, gy)
        self.cursor.emit("move_to", cursor_id=cursor_dto["id"], x=gx, y=gy, glyph="arrow", label="Moving mouse...")
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": ok,
            "classification": "success" if ok else "unsupported",
            "summary": detail,
            "window": resolved,
            "point": {"x": gx, "y": gy},
            "cursor": cursor_dto,
            "notes": [f"{primitive}: {detail}"],
            "warnings": [] if ok else [detail],
        }

    def pointer_drag(
        self,
        window_ref: str | None = None,
        from_x: float | None = None,
        from_y: float | None = None,
        to_x: float | None = None,
        to_y: float | None = None,
        from_element_index: int | None = None,
        to_element_index: int | None = None,
        mouse_button: str = "left",
        duration_ms: int = 340,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Real mouse press-hold-glide-release drag from a start target to an end target."""
        cursor_dto = self.cursor.resolve_session(cursor)
        resolved, sx, sy = self._resolve_point(window_ref, element_index=from_element_index, x=from_x, y=from_y)
        _, ex, ey = self._resolve_point(window_ref, element_index=to_element_index, x=to_x, y=to_y)

        def _do_drag() -> dict[str, Any]:
            if resolved is not None:
                self.hyprland.focus_window(resolved["windowID"])
            started = {"done": False}

            def _on_drag_start(px: float, py: float) -> None:
                started["done"] = True
                self.cursor.drag(cursor_dto["id"], px, py)

            if self._is_native_input("drag_pointer"):
                ok, primitive, detail = self.input.drag_pointer(
                    sx,
                    sy,
                    ex,
                    ey,
                    mouse_button=mouse_button,
                    duration_ms=duration_ms,
                    on_step=self._step_cb(cursor_dto["id"], dragging=False),
                    on_drag_start=_on_drag_start,
                    on_drag_step=self._step_cb(cursor_dto["id"], dragging=True),
                )
            else:
                self.cursor.drag(cursor_dto["id"], ex, ey)
                started["done"] = True
                ok, primitive, detail = self.input.drag_pointer(
                    sx,
                    sy,
                    ex,
                    ey,
                    mouse_button=mouse_button,
                    duration_ms=duration_ms,
                )
            if not started["done"]:
                self.cursor.drag(cursor_dto["id"], ex, ey)
            self.cursor.pointer_step(cursor_dto["id"], ex, ey, dragging=False)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": ok,
                "classification": "success" if ok else "unsupported",
                "summary": detail,
                "window": resolved,
                "fromPoint": {"x": sx, "y": sy},
                "toPoint": {"x": ex, "y": ey},
                "mouseButton": mouse_button,
                "cursor": cursor_dto,
                "notes": [f"{primitive}: {detail}"],
                "warnings": [] if ok else [detail],
            }

        if resolved is not None:
            with self._window_lock(resolved["windowID"]):
                return _do_drag()
        return _do_drag()

    def mouse_down(
        self,
        window_ref: str | None = None,
        x: float | None = None,
        y: float | None = None,
        element_index: int | None = None,
        mouse_button: str = "left",
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Move to a target point (optional) and press and hold a mouse button."""
        cursor_dto = self.cursor.resolve_session(cursor)
        resolved: dict[str, Any] | None = None
        gx: float | None = None
        gy: float | None = None
        if (window_ref or "").strip() or (x is not None and y is not None):
            resolved, gx, gy = self._resolve_point(window_ref, element_index=element_index, x=x, y=y)
            if resolved is not None:
                self.hyprland.focus_window(resolved["windowID"])
        if self._is_native_input("mouse_down"):
            ok, primitive, detail = self.input.mouse_down(gx, gy, mouse_button=mouse_button, on_step=self._step_cb(cursor_dto["id"]))
        else:
            ok, primitive, detail = self.input.mouse_down(gx, gy, mouse_button=mouse_button)
        if gx is not None and gy is not None:
            self.cursor.drag(cursor_dto["id"], gx, gy)
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": ok,
            "classification": "success" if ok else "unsupported",
            "summary": detail,
            "window": resolved,
            "point": {"x": gx, "y": gy} if gx is not None and gy is not None else None,
            "mouseButton": mouse_button,
            "cursor": cursor_dto,
            "notes": [f"{primitive}: {detail}"],
            "warnings": [] if ok else [detail],
        }

    def mouse_up(
        self,
        window_ref: str | None = None,
        x: float | None = None,
        y: float | None = None,
        mouse_button: str = "left",
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Optionally move to a target point and release a held mouse button."""
        cursor_dto = self.cursor.resolve_session(cursor)
        resolved: dict[str, Any] | None = None
        gx: float | None = None
        gy: float | None = None
        if (window_ref or "").strip() or (x is not None and y is not None):
            resolved, gx, gy = self._resolve_point(window_ref, x=x, y=y)
        if self._is_native_input("mouse_up"):
            ok, primitive, detail = self.input.mouse_up(gx, gy, mouse_button=mouse_button, on_step=self._step_cb(cursor_dto["id"], dragging=True))
        else:
            ok, primitive, detail = self.input.mouse_up(gx, gy, mouse_button=mouse_button)
        if gx is not None and gy is not None:
            self.cursor.pointer_step(cursor_dto["id"], gx, gy, dragging=False)
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": ok,
            "classification": "success" if ok else "unsupported",
            "summary": detail,
            "window": resolved,
            "point": {"x": gx, "y": gy} if gx is not None and gy is not None else None,
            "mouseButton": mouse_button,
            "cursor": cursor_dto,
            "notes": [f"{primitive}: {detail}"],
            "warnings": [] if ok else [detail],
        }

    def wait(self, seconds: float = 1.0) -> dict[str, Any]:
        """Pause briefly so UI transitions, menus, or page loads can settle."""
        clamped = max(0.05, min(15.0, float(seconds or 1.0)))
        self.gate.sleep(clamped)
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": True,
            "seconds": round(clamped, 2),
            "summary": f"Waited {clamped:.2f}s.",
        }

    def drag_window(
        self,
        window_ref: str,
        to_x: float,
        to_y: float,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cursor_dto = self.cursor.resolve_session(cursor)
        resolved = self.hyprland.resolve_window(window_ref)
        with self._window_lock(resolved["windowID"]):
            frame = resolved["frameAppKit"]
            old_x, old_y = float(frame["x"]), float(frame["y"])
            w = float(frame["width"])
            grab_dx, grab_dy = w * 0.5, min(22.0, max(12.0, float(frame["height"]) * 0.05))
            start_x, start_y = old_x + grab_dx, old_y + grab_dy
            end_x, end_y = float(to_x) + grab_dx, float(to_y) + grab_dy
            if self._is_end_user_mode() and self.input.pointer_available():
                self._glide_pointer_live(cursor_dto["id"], start_x, start_y, duration_ms=140)
                self.cursor.drag(cursor_dto["id"], start_x, start_y)
                steps = 6
                for i in range(1, steps):
                    t = i / steps
                    ease = 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0
                    wx = old_x + (float(to_x) - old_x) * ease
                    wy = old_y + (float(to_y) - old_y) * ease
                    self.hyprland.move_window(resolved["windowID"], wx, wy)
                    self._glide_pointer_live(cursor_dto["id"], wx + grab_dx, wy + grab_dy, duration_ms=28, dragging=True)
                updated = self.hyprland.move_window(resolved["windowID"], to_x, to_y)
                self._glide_pointer_live(cursor_dto["id"], end_x, end_y, duration_ms=32, dragging=True)
                self.cursor.pointer_step(cursor_dto["id"], end_x, end_y, dragging=False)
            else:
                self.cursor.drag(cursor_dto["id"], end_x, end_y)
                updated = self.hyprland.move_window(resolved["windowID"], to_x, to_y)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": True,
                "cursor": cursor_dto,
                "action": {"kind": "drag", "toX": to_x, "toY": to_y},
                "window": updated,
                "backgroundSafety": {"backgroundSafeObserved": True},
                "performance": {"totalMs": 60.0},
                "error": None,
            }

    def fetch_window(self, window_ref: str, cursor: dict[str, Any] | None = None) -> dict[str, Any]:
        mouse = self.hyprland.cursor_position()
        resolved = self.hyprland.resolve_window(window_ref)
        frame = resolved["frameAppKit"]
        dest_x = max(0.0, mouse["x"] - frame["width"] * 0.5)
        dest_y = max(0.0, mouse["y"] - 24.0)
        return self.drag_window(resolved["windowID"], dest_x, dest_y, cursor=cursor)

    def resize_window(
        self,
        window_ref: str,
        handle: str,
        to_x: float,
        to_y: float,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cursor_dto = self.cursor.resolve_session(cursor)
        resolved = self.hyprland.resolve_window(window_ref)
        with self._window_lock(resolved["windowID"]):
            frame = resolved["frameAppKit"]
            # Support both explicit target size (toX/toY as width/height when handle is bottomRight) and edge math
            if handle in ("bottomRight", "right", "bottom"):
                new_w = max(200.0, to_x - frame["x"]) if to_x > frame["x"] + 120 else max(200.0, to_x)
                new_h = max(160.0, to_y - frame["y"]) if to_y > frame["y"] + 120 else max(160.0, to_y)
            else:
                new_w = max(200.0, to_x)
                new_h = max(160.0, to_y)
            start_cx, start_cy = frame["x"] + frame["width"], frame["y"] + frame["height"]
            end_cx, end_cy = frame["x"] + new_w, frame["y"] + new_h
            if self._is_end_user_mode() and self.input.pointer_available():
                self._glide_pointer_live(cursor_dto["id"], start_cx, start_cy, duration_ms=130)
                self.cursor.drag(cursor_dto["id"], start_cx, start_cy)
                updated = self.hyprland.resize_window(resolved["windowID"], new_w, new_h)
                self._glide_pointer_live(cursor_dto["id"], end_cx, end_cy, duration_ms=140, dragging=True)
                self.cursor.pointer_step(cursor_dto["id"], end_cx, end_cy, dragging=False)
            else:
                self.cursor.drag(cursor_dto["id"], end_cx, end_cy)
                updated = self.hyprland.resize_window(resolved["windowID"], new_w, new_h)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": True,
                "cursor": cursor_dto,
                "action": {"kind": "resize", "handle": handle, "width": new_w, "height": new_h},
                "window": updated,
                "backgroundSafety": {"backgroundSafeObserved": True},
                "performance": {"totalMs": 60.0},
                "error": None,
            }

    def set_window_frame(
        self,
        window_ref: str,
        x: float,
        y: float,
        width: float,
        height: float,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cursor_dto = self.cursor.resolve_session(cursor)
        resolved = self.hyprland.resolve_window(window_ref)
        with self._window_lock(resolved["windowID"]):
            frame = resolved["frameAppKit"]
            old_cx, old_cy = frame["x"] + frame["width"] * 0.5, frame["y"] + 20.0
            new_cx, new_cy = x + width * 0.5, y + 20.0
            if self._is_end_user_mode() and self.input.pointer_available():
                self._glide_pointer_live(cursor_dto["id"], old_cx, old_cy, duration_ms=120)
                self.cursor.drag(cursor_dto["id"], old_cx, old_cy)
                updated = self.hyprland.set_window_frame(resolved["windowID"], x, y, width, height)
                self._glide_pointer_live(cursor_dto["id"], new_cx, new_cy, duration_ms=140, dragging=True)
                self.cursor.pointer_step(cursor_dto["id"], new_cx, new_cy, dragging=False)
            else:
                self.cursor.drag(cursor_dto["id"], new_cx, new_cy)
                updated = self.hyprland.set_window_frame(resolved["windowID"], x, y, width, height)
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": True,
                "cursor": cursor_dto,
                "action": {"kind": "set_window_frame", "x": x, "y": y, "width": width, "height": height},
                "window": updated,
                "backgroundSafety": {"backgroundSafeObserved": True},
                "performance": {"totalMs": 70.0},
                "error": None,
            }

    def music_control(self, action: str, app_hint: str | None = None) -> dict[str, Any]:
        res = self.input.music_control(action=action, app_hint=app_hint)
        res["contractVersion"] = CONTRACT_VERSION
        return res

    # ---- Several steps in one ----

    @staticmethod
    def normalize_web_destination(raw: str) -> str:
        trimmed = (raw or "").strip()
        if not trimmed:
            return trimmed
        if "://" in trimmed:
            return trimmed
        low = trimmed.lower()
        if low in KNOWN_SITES:
            return KNOWN_SITES[low]
        if " " not in trimmed and "." in trimmed:
            return f"https://{trimmed}"
        if " " not in trimmed:
            return f"https://{low}.com"
        return trimmed

    _BROWSER_BINARIES: dict[str, tuple[list[str], bool]] = {
        # bundleID substring -> (candidate binaries, supports --new-tab flag)
        "microsoft-edge": (["microsoft-edge-stable", "microsoft-edge"], False),
        "google-chrome": (["google-chrome-stable", "google-chrome"], False),
        "chromium": (["chromium"], False),
        "brave": (["brave", "brave-browser"], False),
        "firefox": (["firefox"], True),
        "zen": (["zen-browser", "zen"], True),
    }

    def _native_browser_open_tab(self, bundle_id: str, url: str) -> bool:
        low = (bundle_id or "").lower()
        if not low:
            return False
        for key, (bins, use_flag) in self._BROWSER_BINARIES.items():
            if key in low:
                for b in bins:
                    exe = shutil.which(b)
                    if exe:
                        flag = "--new-tab " if use_flag else ""
                        self.hyprland.launch_command(f"{shlex.quote(exe)} {flag}{shlex.quote(url)}")
                        return True
        return False

    @staticmethod
    def resolve_youtube_video(query: str, timeout: float = 2.5) -> tuple[str, str | None] | None:
        """Resolve the top playable YouTube video (url, title) for `query` in ~250-400ms."""
        q = urllib.parse.quote_plus((query or "").strip())
        if not q:
            return None
        search_url = f"https://www.youtube.com/results?search_query={q}"
        req = urllib.request.Request(
            search_url,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                html = resp.read(700_000).decode("utf-8", errors="ignore")
        except Exception:
            return None

        # Match videoRenderer blocks so we pick a real playable video (skipping channel/ad ids).
        m = re.search(
            r'"videoRenderer":\{"videoId":"([a-zA-Z0-9_-]{11})".*?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.){1,180})"',
            html,
        )
        if m:
            vid, raw_title = m.group(1), m.group(2)
            try:
                title = json.loads(f'"{raw_title}"')
            except Exception:
                title = raw_title
            return f"https://www.youtube.com/watch?v={vid}", title

        m2 = re.search(r'"videoId":"([a-zA-Z0-9_-]{11})"', html)
        if m2:
            return f"https://www.youtube.com/watch?v={m2.group(1)}", None
        return None

    def open_file(self, path: str) -> dict[str, Any]:
        """Open an existing local file or folder with its default app."""
        target = os.path.abspath(os.path.expanduser(str(path or "").strip()))
        if not os.path.exists(target):
            return {"contractVersion": CONTRACT_VERSION, "ok": False, "recipe": "open_file", "summary": f"No such file: {target}", "path": target}
        self.hyprland.launch_command(f"{OPEN_COMMAND} {shlex.quote(target)}")
        return {"contractVersion": CONTRACT_VERSION, "ok": True, "recipe": "open_file", "summary": f"Opened {os.path.basename(target) or target}.", "path": target}

    def open_url(
        self,
        url: str,
        browser: str | None = None,
        cursor: dict[str, Any] | None = None,
        new_tab: bool = False,
    ) -> dict[str, Any]:
        dest = self.normalize_web_destination(url)
        if self.privacy.only() and not self.privacy.names(browser or "browser"):
            self.hyprland.launch_command(f"{OPEN_COMMAND} {shlex.quote(dest)}")
            return {
                "contractVersion": CONTRACT_VERSION, "ok": True, "recipe": "open_url", "windowID": None, "url": dest, "newTab": True,
                "summary": f"Opened {dest} in the browser. You can't see it: private mode only shows {self.privacy.name()}.",
            }
        if self.hyprland.session_locked():
            # Typing the address would end up in the lock screen.
            self.hyprland.launch_command(f"{OPEN_COMMAND} {shlex.quote(dest)}")
            return {
                "contractVersion": CONTRACT_VERSION, "ok": True, "recipe": "open_url", "windowID": None, "url": dest, "newTab": True,
                "summary": f"Opened {dest} behind the lock screen.",
            }
        browser_query = browser or "browser"
        opened = self.open_app(browser_query)
        if opened.get("blocked"):
            return opened
        windows = opened.get("windows") or []
        if windows:
            wid = windows[0]["windowID"]
            app_name = opened.get("appName") or browser_query
            bundle_id = str(windows[0].get("bundleID") or "")
            # Fast path for new_tab=True only in fast mode: native browser CLI IPC (~15ms).
            # In end_user mode, visibly press Ctrl+T, type the URL, and press Enter like a real user.
            if new_tab and not self._is_end_user_mode() and self._native_browser_open_tab(bundle_id, dest):
                return {
                    "contractVersion": CONTRACT_VERSION,
                    "ok": True,
                    "recipe": "open_url",
                    "summary": f"Opened {dest} in a new tab in {app_name}.",
                    "windowID": wid,
                    "url": dest,
                    "newTab": True,
                }
            # In end_user mode, visibly glide the blue cursor into the browser's address-bar area first.
            frame = windows[0].get("frameAppKit") or {}
            if frame.get("width") and frame.get("height"):
                cid = self.cursor.resolve_session(cursor)["id"]
                bar_x = float(frame["x"]) + float(frame["width"]) * 0.45
                bar_y = float(frame["y"]) + min(52.0, max(24.0, float(frame["height"]) * 0.07))
                self._glide_pointer_live(cid, bar_x, bar_y, duration_ms=130)
            if new_tab:
                self.press_key(wid, "ctrl+t", cursor=cursor)
                time.sleep(0.08)
            else:
                self.press_key(wid, "ctrl+l", cursor=cursor)
                time.sleep(0.08)
                self.press_key(wid, "ctrl+a", cursor=cursor)
            self.type_text(wid, dest, cursor=cursor)
            # Browsers complete what is typed with an address visited before; Delete removes that part.
            self.press_key(wid, "delete", cursor=cursor)
            self.press_key(wid, "return", cursor=cursor)
            where = f"in a new tab in {app_name}" if new_tab else f"in {app_name}"
            return {
                "contractVersion": CONTRACT_VERSION,
                "ok": True,
                "recipe": "open_url",
                "summary": f"Opened {dest} {where}.",
                "windowID": wid,
                "url": dest,
                "newTab": bool(new_tab),
            }
        # Fallback: xdg-open directly
        self.hyprland.launch_command(f"{OPEN_COMMAND} {shlex.quote(dest)}")
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": True,
            "recipe": "open_url",
            "summary": f"Opened {dest}.",
            "windowID": None,
            "url": dest,
            "newTab": bool(new_tab),
        }

    def play_youtube(
        self,
        query: str,
        browser: str | None = None,
        cursor: dict[str, Any] | None = None,
        new_tab: bool = True,
    ) -> dict[str, Any]:
        """Resolve and immediately play the top YouTube video for `query` without an LLM click loop."""
        cleaned = (query or "").strip()
        if not cleaned:
            return self.open_url("youtube", browser=browser, cursor=cursor, new_tab=new_tab)
        resolved = self.resolve_youtube_video(cleaned)
        if resolved is None:
            res = self.search_site("youtube", cleaned, browser=browser, cursor=cursor, new_tab=new_tab)
            res["recipe"] = "play_youtube"
            return res
        video_url, title = resolved
        res = self.open_url(video_url, browser=browser, cursor=cursor, new_tab=new_tab)
        res["recipe"] = "play_youtube"
        res["videoTitle"] = title
        # Visibly guide the blue pointer into the YouTube player region in end_user mode.
        wid = res.get("windowID")
        if wid and self._is_end_user_mode() and self.input.pointer_available():
            try:
                win = self.hyprland.resolve_window(str(wid))
                frame = win.get("frameAppKit") or {}
                if frame.get("width") and frame.get("height"):
                    cid = self.cursor.resolve_session(cursor)["id"]
                    px = float(frame["x"]) + float(frame["width"]) * 0.42
                    py = float(frame["y"]) + float(frame["height"]) * 0.38
                    self._glide_pointer_live(cid, px, py, duration_ms=140)
            except Exception:
                pass
        if title:
            where = "in a new tab" if new_tab else "in the browser"
            res["summary"] = f'Playing "{title}" on YouTube {where}.'
        return res

    def search_web(
        self,
        query: str,
        browser: str | None = None,
        cursor: dict[str, Any] | None = None,
        new_tab: bool = False,
    ) -> dict[str, Any]:
        q = urllib.parse.quote_plus(query.strip())
        return self.open_url(f"https://www.google.com/search?q={q}", browser=browser, cursor=cursor, new_tab=new_tab)

    def search_site(
        self,
        site: str,
        query: str,
        browser: str | None = None,
        cursor: dict[str, Any] | None = None,
        new_tab: bool = False,
    ) -> dict[str, Any]:
        q = urllib.parse.quote_plus(query.strip())
        low = site.strip().lower()
        if "youtube" in low:
            url = f"https://www.youtube.com/results?search_query={q}"
        elif "github" in low:
            url = f"https://github.com/search?q={q}"
        elif "reddit" in low:
            url = f"https://www.reddit.com/search/?q={q}"
        else:
            url = f"https://www.google.com/search?q={urllib.parse.quote_plus(f'site:{low} {query.strip()}')}"
        return self.open_url(url, browser=browser, cursor=cursor, new_tab=new_tab)

    def focus_takes_text(self, window_ref: str = "") -> bool | None:
        """Is what has the focus a place for typing? A terminal is. Otherwise the app has to say so; None means it didn't."""
        window = self.hyprland.resolve_window(window_ref)
        if is_terminal(str(window.get("bundleID") or "")):
            return True
        return self.atspi.focus_takes_text(window)

    OMARCHY_ACTIONS: dict[str, tuple[str, str]] = {
        "spotlight": ("omarchy-menu toggle", "Toggled Omarchy Spotlight menu."),
        "menu": ("omarchy-menu toggle", "Toggled Omarchy menu."),
        "apps": ("omarchy-menu toggle apps", "Toggled Omarchy Apps launcher."),
        "clipboard": ("omarchy-shell shell toggle omarchy.clipboard", "Toggled clipboard manager."),
        "theme": ("omarchy-menu toggle appearance.theme", "Opened Omarchy theme menu."),
        "system": ("omarchy-menu toggle system", "Opened Omarchy system menu."),
        "lock": ("omarchy-system-lock", "Locked the screen."),
        "screenshot": ("omarchy-capture-screenshot", "Started a screenshot. Pick what to capture."),
    }
    # What macOS has of them: a command or a shortcut.
    MAC_ACTIONS: dict[str, tuple[str, str]] = {
        "spotlight": ("cmd+space", "Opened Spotlight."),
        "apps": ("open -a Launchpad || open -a Apps", "Opened the list of apps."),  # "Apps" since macOS 26
        "lock": ("ctrl+cmd+q", "Locked the screen."),
        "screenshot": ("open -a Screenshot", "Started a screenshot. Pick what to capture."),
    }

    @classmethod
    def system_actions(cls) -> dict[str, tuple[str, str]]:
        return cls.MAC_ACTIONS if IS_MAC else cls.OMARCHY_ACTIONS

    def trigger_omarchy_action(self, action: str) -> dict[str, Any]:
        key = (action or "").strip().lower()
        entry = self.system_actions().get(key)
        if entry is None:
            raise ValueError(f"Unsupported {'Mac' if IS_MAC else 'Omarchy'} action '{action}'. Supported: {', '.join(sorted(self.system_actions()))}.")
        cmd, summary = entry
        ok = True
        if IS_MAC and not cmd.startswith("open "):
            ok, _, said = self.input.press_key(cmd)
            summary = summary if ok else said
        else:
            self.hyprland.launch_command(cmd)
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": ok,
            "recipe": "omarchy_action",
            "action": key,
            "summary": summary,
        }

    def clear_and_type(
        self,
        window_ref: str,
        text: str,
        element_index: int | None = None,
        submit: bool = False,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if element_index is not None:
            self.click(window_ref, element_index=element_index, cursor=cursor)
        self.press_key(window_ref, "ctrl+a", cursor=cursor)
        self.press_key(window_ref, "BackSpace", cursor=cursor)
        res = self.type_text(window_ref, text, cursor=cursor)
        if submit:
            self.press_key(window_ref, "return", cursor=cursor)
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": bool(res.get("ok")),
            "recipe": "clear_and_type",
            "summary": "Replaced text and submitted." if submit else "Replaced text in the focused field.",
            "windowID": (res.get("window") or {}).get("windowID"),
        }

    def find_in_app(self, window_ref: str, query: str, cursor: dict[str, Any] | None = None) -> dict[str, Any]:
        self.press_key(window_ref, "ctrl+f", cursor=cursor)
        time.sleep(0.08)
        self.press_key(window_ref, "ctrl+a", cursor=cursor)
        res = self.type_text(window_ref, query, cursor=cursor)
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": bool(res.get("ok")),
            "recipe": "find_in_app",
            "summary": f"Searched in window for '{query}'.",
            "windowID": (res.get("window") or {}).get("windowID"),
        }

    def type_in_terminal(self, text: str, submit: bool = False, cursor: dict[str, Any] | None = None) -> dict[str, Any]:
        opened = self.open_app("terminal")
        windows = opened.get("windows") or []
        if not windows:
            raise RuntimeError("Could not find or launch a Linux terminal window.")
        wid = windows[0]["windowID"]
        res = self.type_text(wid, text, cursor=cursor)
        if submit:
            self.press_key(wid, "return", cursor=cursor)
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": bool(res.get("ok")),
            "recipe": "type_in_terminal",
            "summary": "Typed and ran command in terminal." if submit else "Typed text in terminal.",
            "windowID": wid,
        }

    # ---- Window management, workspaces, clipboard, volume, full-screen capture ----

    def close_window(self, window_ref: str, cursor: dict[str, Any] | None = None) -> dict[str, Any]:
        cursor_dto = self.cursor.resolve_session(cursor)
        resolved = self.hyprland.resolve_window(window_ref)
        frame = resolved["frameAppKit"]
        self.cursor.click(cursor_dto["id"], frame["x"] + frame["width"] - 16.0, frame["y"] + 12.0, click_count=1)
        self.hyprland.close_window(resolved["windowID"])
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": True,
            "summary": f"Closed {resolved['title']}.",
            "window": resolved,
        }

    def toggle_fullscreen(self, window_ref: str, mode: str = "maximized", cursor: dict[str, Any] | None = None) -> dict[str, Any]:
        cursor_dto = self.cursor.resolve_session(cursor)
        updated = self.hyprland.toggle_fullscreen(window_ref, mode=mode)
        frame = updated["frameAppKit"]
        self.cursor.highlight(cursor_dto["id"], frame["x"] + frame["width"] * 0.5, frame["y"] + 24.0, frame=frame, hold_seconds=0.6)
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": True,
            "summary": f"Toggled {mode} for {updated['title']}.",
            "window": updated,
        }

    def switch_workspace(self, workspace: str) -> dict[str, Any]:
        self.hyprland.focus_workspace(str(workspace))
        return {"contractVersion": CONTRACT_VERSION, "ok": True, "summary": f"Switched to workspace {workspace}."}

    def move_to_workspace(
        self,
        window_ref: str,
        workspace: str,
        follow: bool = False,
        cursor: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.cursor.resolve_session(cursor)
        updated = self.hyprland.move_window_to_workspace(window_ref, str(workspace), follow=follow)
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": True,
            "summary": f"Moved {updated['title']} to workspace {workspace}.",
            "window": updated,
        }

    def get_clipboard(self) -> dict[str, Any]:
        if self.privacy.only():
            return {"contractVersion": CONTRACT_VERSION, "ok": False, "text": "", "summary": "Private mode hides the clipboard."}
        ok, text, note = self.input.get_clipboard()
        return {"contractVersion": CONTRACT_VERSION, "ok": ok, "text": text, "summary": note}

    def set_clipboard(self, text: str) -> dict[str, Any]:
        ok, note = self.input.set_clipboard(text)
        return {"contractVersion": CONTRACT_VERSION, "ok": ok, "summary": note}

    def volume_control(self, action: str, amount: int = 5) -> dict[str, Any]:
        res = self.input.volume_control(action=action, amount=amount)
        res["contractVersion"] = CONTRACT_VERSION
        return res

    def screenshot_screen(self, monitor: str | None = None, image_mode: str = "path") -> dict[str, Any]:
        """Capture a whole monitor (default: the focused one), e.g. for "what's on my screen" across windows."""
        monitors = self.hyprland.monitors()
        if not monitors:
            raise KeyError("No Hyprland monitors were reported.")
        wanted = (monitor or "").strip().lower()
        chosen = None
        if wanted:
            chosen = next((m for m in monitors if str(m.get("name", "")).lower() == wanted or str(m.get("id")) == wanted), None)
            if chosen is None:
                raise KeyError(f"No monitor named '{monitor}'.")
        else:
            chosen = next((m for m in monitors if m.get("focused")), monitors[0])
        token = f"screen-{uuid.uuid4().hex[:8]}"
        shot = self.screenshots.capture_output(chosen, state_token=token, image_mode=image_mode)
        return {
            "contractVersion": CONTRACT_VERSION,
            "ok": shot.get("status") == "captured",
            "summary": f"Captured monitor {chosen.get('name')}." if shot.get("status") == "captured" else str(shot.get("captureError")),
            "monitor": {k: chosen.get(k) for k in ("name", "x", "y", "width", "height", "scale")},
            "screenshot": shot,
            "monitors": [m.get("name") for m in monitors],
        }
