"""Eyes and hands of the fast engine: pictures of the screen out, groups of actions in.

The model sees a picture, then names steps with positions measured on that picture. This module
turns each step into the matching DesktopService call, so undo, preview blocking and Stop work the
same as for every other run, and takes the next picture.

A picture shows the focused window only, unless a menu is open or nothing has focus: the rest of
the screen is usually not needed, so it isn't sent.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from PIL import Image, ImageChops, ImageStat

from ..desktop_service import TURN_SETTLE_SECONDS, DesktopService, changed, small_picture
from ..guard import LOOK_AND_DO
from ..linux.hyprland import monitor_box
from ..run_gate import GUIDE_ONLY, YES

MAX_ACTIONS_PER_CALL = 12
MAX_PICTURE_SIDE = 1920
MAX_LISTED_WINDOWS = 14
# Scroll by this many notches when the model doesn't say.
DEFAULT_SCROLL = 5
# After the user's yes, a click goes ahead when this many pixels around it still look the same.
SAME_AREA = 40
SAME_ENOUGH = 4.0  # average difference per pixel, of 255

# How long the screen gets to change after the last step of a group, in seconds.
SETTLE: dict[str, float] = {
    "open_app": 0.5, "open_url": 1.0, "click": 0.25, "double_click": 0.35, "right_click": 0.22, "drag": 0.2,
    "drag_window": 0.25,
    "scroll": 0.15, "type": 0.1, "key": 0.25, "focus": 0.18, "close_window": 0.35, "workspace": 0.3,
    "send_to_workspace": 0.3, "fullscreen": 0.3, "move": 0.12, "volume": 0.0, "media": 0.15, "wait": 0.0, "look": 0.0, "point": 0.1,
    "your_turn": 0.0,
}
SUBMIT_SETTLE = 0.5
# Brief pause between two steps inside one batched `act` call so focus, selection, and clipboard commit cleanly.
# Never applied after the last step (which uses SETTLE) or on single-step calls.
INTER_STEP_SETTLE: dict[str, float] = {
    "click": 0.05, "double_click": 0.06, "right_click": 0.08, "drag": 0.05, "drag_window": 0.08,
    "focus": 0.10, "open_app": 0.25, "open_url": 0.45, "workspace": 0.15,
    "key": 0.04, "type": 0.03,
}
_CLIPBOARD_KEYS = frozenset({"ctrl+c", "cmd+c", "command+c", "ctrl+x", "cmd+x", "command+x", "ctrl+shift+c"})


def _inter_step_pause(kind: str, step: dict[str, Any]) -> float:
    if kind == "key":
        norm = str(step.get("key") or "").strip().lower().replace(" ", "")
        if norm in _CLIPBOARD_KEYS:
            return 0.08
    return INTER_STEP_SETTLE.get(kind, 0.0)

ACTIONS = tuple(SETTLE)

ACT_TOOL: dict[str, Any] = {
    "type": "function",
    "name": "act",
    "description": (
        "Do one or more steps on the user's screen, in order, then get a new picture. "
        "Batch every step that doesn't need a fresh picture (such as click+type+submit or drag+key(ctrl+c)+focus+key(ctrl+v)) into one call; "
        "stop before clicking coordinates in a newly opened or focused window. "
        "x and y are pixels on the newest picture. The list stops at the first step that fails."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "steps": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_ACTIONS_PER_CALL,
                "items": {
                    "type": "object",
                    "properties": {
                        "do": {"type": "string", "enum": list(ACTIONS)},
                        "x": {"type": "number"},
                        "y": {"type": "number"},
                        "to_x": {"type": "number", "description": "drag: where to let go"},
                        "to_y": {"type": "number"},
                        "width": {"type": "number", "description": "point, your_turn: how wide the thing or the board is, with x and y in its middle"},
                        "height": {"type": "number"},
                        "text": {"type": "string", "description": (
                            "type: the text, typed where the keyboard focus is. point: what the user does there, in at most eight words")},
                        "clicks": {"type": "integer", "description": "your_turn: how many clicks one move takes in this game: chess 2, tic-tac-toe 1"},
                        "only_show": {"type": "boolean", "description": "point: don't wait for the user to do it"},
                        "clear": {"type": "boolean", "description": "type: replace what is in the field"},
                        "submit": {"type": "boolean", "description": "type: press Return afterwards"},
                        "key": {"type": "string", "description": "key: one key or combination, such as Return, Escape, Page_Down, ctrl+l"},
                        "times": {"type": "integer", "description": "key: how often to press it"},
                        "app": {"type": "string", "description": "open_app: its name; switches to it if it is open"},
                        "url": {"type": "string", "description": "open_url: the address; opens a new browser tab"},
                        "browser": {"type": "string", "description": "open_url: browser name if a specific one was asked for"},
                        "new_tab": {"type": "boolean", "description": "open_url: default true; false to use the current tab"},
                        "window": {"type": "string", "description": "focus, close_window, send_to_workspace, fullscreen, drag_window: a handle such as w2"},
                        "workspace": {"type": "string", "description": "workspace: the one to go to. send_to_workspace: where the window goes"},
                        "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                        "amount": {"type": "integer", "description": "scroll: wheel notches (5 is about half a page, 10 is about a full page); volume: percent"},
                        "action": {"type": "string", "description": "volume: up, down, set, mute, unmute. media: play, pause, next, previous"},
                        "seconds": {"type": "number", "description": "wait: up to 10"},
                        "whole_screen": {"type": "boolean", "description": "look: show every window, not just the focused one"},
                        "confirm": {"type": "string", "description": (
                            "Required on the one step that sends or posts something, buys or pays, deletes for good, or turns the computer off: "
                            "a yes-or-no question for the user that starts with the verb and says what and to whom, such as "
                            "\"Send 'On my way' to Ana?\". Doji asks and does the step only after a yes.")},
                    },
                    "required": ["do"],
                },
            }
        },
        "required": ["steps"],
    },
}

# In a game: a piece that moved leaves a bare square behind, so little detail is left around the spot it came from.
PIECE_AREA = 16
BARE = 14.0  # standard deviation of the grey values, of 255
NOT_MOVED = (
    "the game doesn't seem to have taken your move, so it isn't possible. Look at the board: if your move isn't there, it is still "
    "your turn. Look where every piece stands and what is in between, then make another move"
)


class StepFailed(RuntimeError):
    """A step that could not be done; its text goes to the model."""


@dataclass(frozen=True)
class View:
    """What a picture shows: where its top left corner is on the desktop, and its scale."""

    x: float
    y: float
    scale_x: float
    scale_y: float
    width: int
    height: int
    path: str

    def to_desktop(self, px: float, py: float) -> tuple[float, float]:
        return self.x + px * self.scale_x, self.y + py * self.scale_y

    def contains(self, px: float, py: float) -> bool:
        return -2 <= px <= self.width + 2 and -2 <= py <= self.height + 2


@dataclass
class Look:
    """One observation: a description for the model and, when it worked, a picture."""

    text: str
    view: View | None


class ScreenHands:
    """Runs one request's steps and keeps the picture they refer to."""

    def __init__(
        self,
        desktop: DesktopService,
        cursor_id: str,
        *,
        record: Callable[[dict[str, Any]], None] | None = None,
        status: Callable[[str], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._desktop = desktop
        self._cursor = {"id": cursor_id}
        self._record = record or (lambda _step: None)
        self._status = status or (lambda _label: None)
        self._sleep = sleep
        self._handles: dict[str, str] = {}  # window id -> w1, w2...
        self._shown: tuple[tuple[int, int, int, int], tuple[str, float] | None] | None = None  # what the picture was taken of
        self.view: View | None = None
        self.steps_done = 0
        self.turns = 0  # how often the user had the turn in a game

    # -- looking --------------------------------------------------------------

    def look(self, whole_screen: bool = False) -> Look:
        windows = self._desktop.list_windows("").get("windows") or []
        only = self._desktop.privacy.name() if self._desktop.privacy.only() else ""
        for win in windows:
            self._handles.setdefault(win["windowID"], f"w{len(self._handles) + 1}")
        focused = next((w for w in windows if w.get("isFocused")), None)
        box, what, alone = self._frame_to_show(focused, whole_screen)
        lines = []
        if box is None:
            self.view = None
            lines.append("No picture: Doji couldn't find a screen.")
        else:
            self.view, self._shown = self._capture(box, alone), (box, alone)
            size = f", {self.view.width}x{self.view.height}" if self.view else ""
            lines.append(f"Picture: {what}{size}." if self.view else "The picture failed. Use look to try again.")
        if windows:
            listed = []
            for win in windows[:MAX_LISTED_WINDOWS]:
                title = " ".join(str(win.get("title") or "").split())[:70]
                focus = ", focused" if win.get("isFocused") else ""
                listed.append(f"{self._handles[win['windowID']]} {win.get('bundleID')} \"{title}\" (workspace {win.get('workspace')}{focus})")
            lines.append("Windows: " + "; ".join(listed))
        else:
            lines.append(f"{only} isn't open." if only else "No windows are open.")
        if only and windows and focused is None:
            lines.append(f"Another window is in front. It is hidden from you: use focus on a window of {only} first.")
        return Look("\n".join(lines), self.view)

    def adopt(self, path: str, window: dict[str, Any], width: int, height: int) -> None:
        """Use a picture taken earlier (the screen the user asked about) as the newest one."""
        frame = window["frameAppKit"]
        self.view = View(frame["x"], frame["y"], frame["width"] / max(1, width), frame["height"] / max(1, height), width, height, path)

    def _frame_to_show(
        self, focused: dict[str, Any] | None, whole_screen: bool
    ) -> tuple[tuple[int, int, int, int] | None, str, tuple[str, float] | None]:
        """Which part of the desktop to show, what it is called, and how to picture a window alone."""
        try:
            monitors = self._desktop.hyprland.monitors()
        except Exception:
            monitors = []
        active = next((m for m in monitors if m.get("focused")), monitors[0] if monitors else None)
        if active is None:
            return None, "", None
        if focused is not None and not whole_screen and not self._desktop.hyprland.open_menu():
            frame = focused["frameAppKit"]
            boxes = [monitor_box(m) for m in monitors]
            center = (frame["x"] + frame["width"] / 2, frame["y"] + frame["height"] / 2)
            screen = next((b for b in boxes if b[0] <= center[0] < b[0] + b[2] and b[1] <= center[1] < b[1] + b[3]), monitor_box(active))
            left, top = max(screen[0], int(frame["x"])), max(screen[1], int(frame["y"]))
            right = min(screen[0] + screen[2], int(frame["x"] + frame["width"]))
            bottom = min(screen[1] + screen[3], int(frame["y"] + frame["height"]))
            if right - left > 40 and bottom - top > 40:
                box = (left, top, right - left, bottom - top)
                return box, f"the focused window {self._handles[focused['windowID']]}", self._desktop.hyprland.capture_handle(focused)
        return monitor_box(active), "the whole screen", None

    def _capture(self, box: tuple[int, int, int, int], alone: tuple[str, float] | None = None) -> View | None:
        shot = self._desktop.screenshots.capture_area(*box, max_dimension=MAX_PICTURE_SIDE, alone=alone)
        image = shot.get("image") or {}
        if shot.get("status") != "captured" or not image.get("imagePath"):
            return None
        width, height = int(image["pixelWidth"]), int(image["pixelHeight"])
        return View(box[0], box[1], box[2] / width, box[3] / height, width, height, str(image["imagePath"]))

    # -- acting ---------------------------------------------------------------

    def act(self, steps: Any) -> Look:
        """Do the steps in order and look again. Never raises: problems are told to the model."""
        if not isinstance(steps, list) or not steps:
            return Look("Give at least one step.", None)
        results: list[str] = []
        last = "wait"
        whole = False
        clicked: list[tuple[float, float]] = []  # where it clicked in this list, on the picture
        batch = steps[:MAX_ACTIONS_PER_CALL]
        total = len(batch)
        for number, step in enumerate(batch, 1):
            kind = str((step or {}).get("do") or "") if isinstance(step, dict) else ""
            try:
                if kind not in SETTLE:
                    raise StepFailed(f"there is no step called '{kind}'")
                if kind == "look":
                    whole = whole or bool(step.get("whole_screen", True))
                    results.append(f"{number} look: ok")
                    continue
                if kind == "your_turn" and clicked and not self._move_was_taken(step, clicked):
                    raise StepFailed(NOT_MOVED)
                results.append(f"{number} {kind}: {self._do(kind, step)}")
                if kind in ("click", "double_click", "drag"):
                    clicked.append((float(step["x"]), float(step["y"])))
                    if kind == "drag":
                        clicked.append((float(step["to_x"]), float(step["to_y"])))
                last = "submit" if kind == "type" and step.get("submit") else kind
                if number < total:
                    next_step = batch[number]
                    next_kind = str((next_step or {}).get("do") or "") if isinstance(next_step, dict) else ""
                    if next_kind not in ("look", "wait", "your_turn"):
                        pause = _inter_step_pause(kind, step)
                        if pause > 0:
                            self._sleep(pause)
            except StepFailed as exc:
                results.append(f"{number} {kind or 'step'}: FAILED, {exc}")
                if number < len(steps):
                    results.append(f"Steps {number + 1} to {len(steps)} were not done.")
                break
        else:
            if len(steps) > MAX_ACTIONS_PER_CALL:
                results.append(f"Only the first {MAX_ACTIONS_PER_CALL} steps were done.")
        self._sleep(SUBMIT_SETTLE if last == "submit" else SETTLE.get(last, 0.2))
        seen = self.look(whole_screen=whole)
        return Look("\n".join([*results, seen.text]), seen.view)

    def _do(self, kind: str, step: dict[str, Any]) -> str:
        if self._desktop.gate.guiding and kind not in ("point", "wait"):
            raise StepFailed(GUIDE_ONLY)
        tool, args, label, call = self._plan_step(kind, step)
        if kind not in ("point", "your_turn"):  # the pill says it already
            self._status(label)
        self._ask_first(kind, step)
        entry = {
            "index": 0, "tool": tool, "ok": True, "summary": label, "targetWindow": None,
            "request": ", ".join(f"{k}={v}" for k, v in args.items())[:240], "args": args, "responsePreview": None,
            **({"asked": True} if step.get("confirm") else {}),
        }
        try:
            result = call()
        except (KeyError, ValueError, RuntimeError, OSError) as exc:
            message = str(exc.args[0]) if exc.args else str(exc)
            entry.update(ok=False, responsePreview=message[:240])
            self._record(entry)
            raise StepFailed(message) from exc
        ok = not (isinstance(result, dict) and result.get("ok") is False)
        if ok and step.get("confirm") and self._desktop.guard is not None:
            self._desktop.guard.forget_yes()
        summary = str((result or {}).get("summary") or "done") if isinstance(result, dict) else "done"
        entry.update(ok=ok, responsePreview=summary[:240])
        self._record(entry)
        self.steps_done += 1
        if not ok:
            raise StepFailed(summary)
        return "ok" if kind in ("click", "double_click", "right_click", "move", "drag", "scroll", "type", "key") else summary

    # -- asking first -----------------------------------------------------------

    def _ask_first(self, kind: str, step: dict[str, Any]) -> None:
        """Wait for the user's yes when the step comes with a question."""
        question, guard = str(step.get("confirm") or "").strip(), self._desktop.guard
        if not question or guard is None:
            return
        before = self._focused()
        answer, told = guard.ask_user(question, str(step.get("text") or ""))
        if answer != YES:
            raise StepFailed(told)
        if before is not None:
            try:  # the card had the keyboard, and the mouse may have passed over other windows
                self._desktop.hyprland.focus_window(before[0])
            except (LookupError, RuntimeError, OSError):
                pass
        if self._focused() != before or (kind in ("click", "double_click", "right_click") and not self._looks_the_same(step)):
            raise StepFailed(f"{LOOK_AND_DO} Keep the same `confirm`.")

    def _focused(self) -> tuple[str, str] | None:
        """The window with the focus, and where it is."""
        for window in self._desktop.list_windows("").get("windows") or []:
            if window.get("isFocused"):
                return window["windowID"], str(window.get("frameAppKit"))
        return None

    def _looks_the_same(self, step: dict[str, Any]) -> bool:
        """The screen around the step's point hasn't changed since the picture the model chose it on."""
        if self.view is None or self._shown is None:
            return False
        now = self._capture(*self._shown)
        if now is None or (now.width, now.height) != (self.view.width, self.view.height):
            return False
        x, y = float(step["x"]), float(step["y"])
        area = (max(0, int(x - SAME_AREA)), max(0, int(y - SAME_AREA)), min(now.width, int(x + SAME_AREA)), min(now.height, int(y + SAME_AREA)))
        try:
            with Image.open(self.view.path) as old, Image.open(now.path) as new:
                difference = ImageChops.difference(old.convert("L").crop(area), new.convert("L").crop(area))
                return float(ImageStat.Stat(difference).mean[0]) < SAME_ENOUGH
        except OSError:
            return False

    def _move_was_taken(self, step: dict[str, Any], clicked: list[tuple[float, float]]) -> bool:
        """In a game: did Doji's clicks do anything? Not when the board looks as it did before, or when the piece is still where
        it was. True when it can't tell."""
        if self.view is None or self._shown is None:
            return True
        self._desktop.cursor.hide_hand(self._cursor["id"])  # the arrow would be a difference
        self._sleep(TURN_SETTLE_SECONDS)
        now = self._capture(*self._shown)
        if now is None or (now.width, now.height) != (self.view.width, self.view.height):
            return True
        x, y, wide, high = (step.get(name) for name in ("x", "y", "width", "height"))
        crop = None
        if all(isinstance(n, (int, float)) for n in (x, y, wide, high)) and wide > 8 and high > 8:
            crop = (max(0, int(x - wide / 2)), max(0, int(y - high / 2)), min(now.width, int(x + wide / 2)), min(now.height, int(y + high / 2)))
        if not changed(small_picture(self.view.path, crop), small_picture(now.path, crop)):
            return False
        if int(step.get("clicks") or 2) != 2 or len(clicked) < 2:
            return True  # only where a move goes from one spot to another
        left, top = (int(n) - PIECE_AREA for n in clicked[-2])
        spot = (max(0, left), max(0, top), min(now.width, left + 2 * PIECE_AREA), min(now.height, top + 2 * PIECE_AREA))
        try:
            with Image.open(self.view.path) as old, Image.open(now.path) as new:
                before, after = (ImageStat.Stat(picture.convert("L").crop(spot)).stddev[0] for picture in (old, new))
        except OSError:
            return True
        return before < BARE or after < BARE

    def _point(self, step: dict[str, Any], x: str = "x", y: str = "y") -> tuple[float, float]:
        if not isinstance(step.get(x), (int, float)) or not isinstance(step.get(y), (int, float)):
            raise StepFailed(f"it needs {x} and {y}")
        if self.view is None:
            raise StepFailed("there is no picture to measure on; use look first")
        px, py = float(step[x]), float(step[y])
        if not self.view.contains(px, py):
            raise StepFailed(f"({px:.0f}, {py:.0f}) is outside the picture, which is {self.view.width}x{self.view.height}")
        return self.view.to_desktop(px, py)

    def _window(self, step: dict[str, Any]) -> str:
        ref = str(step.get("window") or "").strip()
        if not ref:
            raise StepFailed("it needs window")
        return next((wid for wid, handle in self._handles.items() if handle == ref), ref)

    def _app_of(self, window_id: str) -> str:
        """The app name behind a window id, so a learned step still works for its next window."""
        parts = window_id.split(":")
        return parts[1] if len(parts) == 4 and parts[0] == "hypr" else window_id

    def _plan_step(self, kind: str, step: dict[str, Any]) -> tuple[str, dict[str, Any], str, Callable[[], Any]]:
        """(tool name, its arguments as recorded, what the user sees, the call) for one step."""
        d, cur = self._desktop, self._cursor

        def text_of(name: str) -> str:
            value = str(step.get(name) or "").strip()
            if not value:
                raise StepFailed(f"it needs {name}")
            return value

        if kind in ("click", "double_click", "right_click"):
            x, y = self._point(step)
            button, count = ("right" if kind == "right_click" else "left"), (2 if kind == "double_click" else 1)
            return "click", {"x": round(x), "y": round(y), "button": button, "count": count}, "Clicking", lambda: d.click(
                "", x=x, y=y, click_count=count, mouse_button=button, cursor=cur, coordinate_space="screen")
        def size_of() -> dict[str, float | None]:
            assert self.view is not None
            wide, high = (max(1.0, float(step.get(name) or 0)) if step.get(name) else None for name in ("width", "height"))
            return {"width": wide * self.view.scale_x if wide else None, "height": high * self.view.scale_y if high else None}

        if kind == "your_turn":
            x, y = self._point(step) if step.get("x") is not None and step.get("y") is not None else (None, None)
            size, clicks = size_of() if x is not None else {}, int(step.get("clicks") or 2)
            self.turns += 1
            return "your_turn", {"clicks": clicks}, "Your turn", lambda: d.your_turn(x=x, y=y, **size, clicks=clicks, cursor=cur)
        if kind == "point":
            x, y = self._point(step)
            words, wait, size = text_of("text"), not step.get("only_show"), size_of()
            return "point_at", {"x": round(x), "y": round(y), "text": words}, "Pointing", lambda: d.point_at(
                words, x=x, y=y, **size, wait=wait, cursor=cur)
        if kind == "move":
            x, y = self._point(step)
            return "move_mouse", {"x": round(x), "y": round(y)}, "Pointing", lambda: d.move_mouse("", x=x, y=y, cursor=cur)
        if kind == "drag":
            x, y = self._point(step)
            tx, ty = self._point(step, "to_x", "to_y")
            return "pointer_drag", {"fromX": round(x), "fromY": round(y), "toX": round(tx), "toY": round(ty)}, "Dragging", lambda: d.pointer_drag(
                "", from_x=x, from_y=y, to_x=tx, to_y=ty, cursor=cur)
        if kind == "drag_window":
            window = self._window(step)
            tx, ty = self._point(step, "to_x", "to_y")
            return "drag", {"window": self._app_of(window), "toX": round(tx), "toY": round(ty)}, "Dragging a window", lambda: d.drag_window(
                window, tx, ty, cursor=cur)
        if kind == "scroll":
            if self.view is None:
                raise StepFailed("there is no picture to measure on; use look first")
            middle = {"x": self.view.width / 2, "y": self.view.height / 2}
            x, y = self._point({**middle, **{k: v for k, v in step.items() if v is not None}})
            direction, pages = str(step.get("direction") or "down"), max(1, min(40, int(step.get("amount") or DEFAULT_SCROLL)))
            return "scroll", {"direction": direction, "pages": pages}, "Scrolling", lambda: d.scroll(
                "", direction=direction, pages=pages, cursor=cur, x=x, y=y)
        if kind == "type":
            text = str(step.get("text") or "")
            if not text and not step.get("submit") and not step.get("clear"):
                raise StepFailed("it needs text")
            if step.get("clear"):
                return "clear_and_type", {"window": "", "text": text, "submit": bool(step.get("submit"))}, "Typing", lambda: d.clear_and_type(
                    "", text, submit=bool(step.get("submit")), cursor=cur)
            if step.get("submit"):
                return "type_text", {"window": "", "text": text, "submit": True}, "Typing", lambda: d.type_text("", text, cursor=cur, submit=True)
            return "type_text", {"window": "", "text": text}, "Typing", lambda: d.type_text("", text, cursor=cur)
        if kind == "key":
            key, times = text_of("key"), max(1, min(50, int(step.get("times") or 1)))

            def press() -> Any:
                result: Any = None
                for _ in range(times):
                    result = d.press_key("", key, cursor=cur)
                    if isinstance(result, dict) and result.get("ok") is False:
                        break
                return result

            return "press_key", {"window": "", "key": key}, f"Pressing {key}", press
        if kind == "open_app":
            app = text_of("app")
            return "open_app", {"app": app}, f"Opening {app}", lambda: self._open_app(app)
        if kind == "open_url":
            url = text_of("url")
            browser = str(step.get("browser") or "").strip() or None
            new_tab = True if step.get("new_tab") is None else bool(step.get("new_tab"))
            args: dict[str, Any] = {"url": url, "newTab": new_tab}
            if browser:
                args["browser"] = browser
            return "open_url", args, "Opening a page", lambda: d.open_url(url, browser=browser, cursor=cur, new_tab=new_tab)
        if kind == "focus":
            window = self._window(step)
            return "highlight_window", {"window": self._app_of(window)}, "Switching window", lambda: d.highlight_window(window, cursor=cur, hold_seconds=0.6)
        if kind == "close_window":
            window = self._window(step)
            return "close_window", {"window": self._app_of(window)}, "Closing a window", lambda: d.close_window(window, cursor=cur)
        if kind == "send_to_workspace":
            window, number = self._window(step), text_of("workspace")
            return "move_to_workspace", {"window": self._app_of(window), "workspace": number}, f"Moving a window to workspace {number}", lambda: d.move_to_workspace(
                window, number, cursor=cur)
        if kind == "fullscreen":
            window = self._window(step)
            return "toggle_fullscreen", {"window": self._app_of(window)}, "Switching full screen", lambda: d.toggle_fullscreen(window, cursor=cur)
        if kind == "workspace":
            number = text_of("workspace")
            return "switch_workspace", {"workspace": number}, f"Going to workspace {number}", lambda: d.switch_workspace(number)
        if kind == "volume":
            action, amount = text_of("action"), int(step.get("amount") or 5)
            return "volume_control", {"action": action, "amount": amount}, "Changing the volume", lambda: d.volume_control(action, amount=amount)
        if kind == "media":
            action = text_of("action")
            return "music_control", {"action": action}, "Controlling playback", lambda: d.music_control(action)
        seconds = max(0.1, min(10.0, float(step.get("seconds") or 1.0)))
        return "wait", {"seconds": seconds}, "Waiting", lambda: d.wait(seconds)

    def _open_app(self, app: str) -> Any:
        result = self._desktop.open_app(app)
        if isinstance(result, dict) and not result.get("summary"):
            name = result.get("appName") or app
            if not result.get("windows"):
                return {**result, "summary": f"started {name}, but its window isn't there yet: wait, then look"}
            return {**result, "summary": f"{'opened' if result.get('launched') else 'switched to'} {name}"}
        return result
