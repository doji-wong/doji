"""Mouse, keyboard, clipboard, sound and the user's own hands on macOS, through Doji's Mac app (mac/Sources/Hands.swift)."""

from __future__ import annotations

import re
import subprocess
import time
import unicodedata
from typing import Any, Callable, Iterator

from ..linux.input_backend import PASTE_SETTLE_SECONDS, STOPPED_HALFWAY, LinuxInputBackend, keyboard_key, parse_key_chord
from ..linux.virtual_pointer import PointerUnavailable
from ..linux.wayland_device import DeviceUnavailable
from .app_line import NO_APP, AppError, AppLine

_HELD = {
    "cmd": "cmd", "command": "cmd", "super": "cmd", "meta": "cmd", "logo": "cmd", "win": "cmd", "ctrl": "ctrl", "control": "ctrl",
    "alt": "alt", "opt": "alt", "option": "alt", "shift": "shift",
}


def on_a_mac(held: list[str], key: str, in_terminal: bool) -> list[str]:
    """Shortcuts are written the same everywhere in Doji: ctrl+c copies. On a Mac that is Command, except in a terminal, where
    Control has its own meaning, and with keys like Tab and the arrows, where both exist."""
    if "ctrl" not in held or "cmd" in held or len(key) != 1:
        return held
    if in_terminal and not ("shift" in held and key.lower() in "cvtwn"):
        return held
    return ["cmd", *(h for h in held if h != "ctrl" and not (in_terminal and h == "shift"))]


def letters(text: str) -> Iterator[str]:
    """What the user sees as one letter, such as a flag or an e with its accent, stays one key press."""
    piece = ""
    for ch in text:
        joins = unicodedata.combining(ch) or ch in "\u200d\ufe0e\ufe0f\u20e3" or "\U0001f3fb" <= ch <= "\U0001f3ff" or piece.endswith("\u200d") or (
            len(piece) == 1 and "\U0001f1e6" <= piece <= "\U0001f1ff" and "\U0001f1e6" <= ch <= "\U0001f1ff")
        if piece and not joins:
            yield piece
            piece = ""
        piece += ch
    if piece:
        yield piece


class _Device:
    unavailable: type[Exception] = DeviceUnavailable

    def __init__(self, line: AppLine) -> None:
        self._line = line
        self._looked: tuple[bool, float] = (False, float("-inf"))
        self.native_motion: bool = False
        self.native_typing: bool = False

    def available(self) -> bool:
        now = time.monotonic()
        if now - self._looked[1] > 1.0:
            try:
                said = self._line.ask("allowed")
                self._looked = (bool(said.get("control")), now)
                self.native_motion = bool(said.get("nativeMotion"))
                self.native_typing = bool(said.get("nativeTyping"))
            except AppError:
                self._looked = (False, now)
        return self._looked[0]

    def _do(self, what: str, **details: Any) -> None:
        try:
            self._line.ask(what, **details)
        except AppError as exc:
            raise self.unavailable(str(exc)) from exc


class _Mouse(_Device):
    """Like linux/virtual_pointer.py. Places count from the corner of the whole desktop there."""

    unavailable = PointerUnavailable

    def __init__(self, line: AppLine, corner: Callable[[], tuple[float, float]]) -> None:
        super().__init__(line)
        self._corner = corner

    def move_to(self, x: float, y: float, _width: int, _height: int) -> None:
        left, top = self._corner()
        self._do("move", x=x + left, y=y + top)

    def press(self, button: str = "left") -> None:
        self._do("down", button=button)

    def release(self, button: str = "left") -> None:
        self._do("up", button=button)

    def scroll(self, right: int, down: int) -> None:
        self._do("scroll", right=right, down=down)


class _Keys(_Device):
    """Like linux/virtual_keyboard.py."""

    def type(self, text: str, delay: float = 0.01, keep_going: Callable[[], bool] | None = None) -> int:
        # macOS corrects words as they are typed ("umaga" became "usage"). Where that happens they are put in whole.
        done = 0
        for piece in re.findall(r"\s*\S+\s*", text) if len(text) > 1 else []:
            if keep_going is not None and not keep_going():
                return done
            try:
                put = self._line.ask("insert", text=piece).get("ok")
            except AppError as exc:
                raise self.unavailable(str(exc)) from exc
            if not put:
                break  # no such place
            done += len(piece)
            time.sleep(min(0.12, delay * len(piece)))
        return done + self._keys(text[done:], delay, keep_going)

    def _keys(self, text: str, delay: float, keep_going: Callable[[], bool] | None) -> int:
        if not text:
            return 0
        if self.native_typing:
            pieces = list(letters(text))
            if len(pieces) > 1:
                return self._keys_batch(pieces, delay, keep_going)
        done = 0
        for piece in letters(text):
            if keep_going is not None and not keep_going():
                return done
            self._do("type", text=piece)
            done += len(piece)
            if delay > 0:
                time.sleep(delay)
        return done

    def _keys_batch(self, pieces: list[str], delay: float, keep_going: Callable[[], bool] | None) -> int:
        delay_ms = max(0, int(round(delay * 1000.0)))
        chunk_size = 32 if delay_ms == 0 else max(4, min(16, int(120 / max(1, delay_ms))))
        done = 0
        for start in range(0, len(pieces), chunk_size):
            if keep_going is not None and not keep_going():
                return done
            chunk = pieces[start : start + chunk_size]
            timeout = max(5.0, (len(chunk) * max(1, delay_ms)) / 1000.0 + 3.0)
            try:
                self._line.ask("typeBatch", timeout=timeout, pieces=chunk, delayMs=delay_ms)
            except AppError as exc:
                raise self.unavailable(str(exc)) from exc
            done += sum(len(p) for p in chunk)
            if delay > 0 and start + chunk_size < len(pieces):
                time.sleep(delay)
        return done

    def press(self, key: str, held: list[str]) -> None:
        self._do("key", key=key, **{"with": held})


class MacHands(LinuxInputBackend):
    def __init__(self, line: AppLine, in_terminal: Callable[[], bool] = lambda: False) -> None:
        self._line = line
        self._in_terminal = in_terminal
        super().__init__(pointer=_Mouse(line, self._corner), keyboard=_Keys(line))  # type: ignore[arg-type]
        self.no_pointer = self.no_keyboard = NO_APP

    def _corner(self) -> tuple[float, float]:
        bounds = self._layout_provider() if self._layout_provider is not None else None
        return (float(bounds[0]), float(bounds[1])) if bounds else (0.0, 0.0)

    def _why_not(self) -> str:
        try:
            self._line.ask("windows")
        except AppError as exc:
            return str(exc)
        return ""

    def _missing_pointer(self) -> bool:
        if self._has_virtual_pointer():
            return False
        self.no_pointer = self._why_not() or self.no_pointer
        return True

    def keyboard_available(self) -> bool:
        return self._has_virtual_keyboard()

    def _warp_pointer(self, x: float, y: float, env: dict[str, str]) -> tuple[bool, str]:
        return super()._warp_pointer(x, y, env) if self._has_virtual_pointer() else (False, self._why_not())

    def glide_to(
        self,
        x: float,
        y: float,
        env: dict[str, str] | None = None,
        *,
        duration_ms: int | None = None,
        smooth: bool | None = None,
        on_step: Callable[[float, float], None] | None = None,
    ) -> tuple[bool, str]:
        use_smooth = self.is_end_user_mode() if smooth is None else bool(smooth)
        pointer = self._pointer
        if on_step is None and use_smooth and self._has_virtual_pointer() and getattr(pointer, "native_motion", False):
            if not self._may_go_on():
                return False, STOPPED_HALFWAY
            dur = duration_ms if duration_ms is not None else 150
            try:
                self._line.ask("glide", timeout=max(5.0, dur / 1000.0 + 3.0), x=float(x), y=float(y), durationMs=int(dur))
                self.moves += 1
                self._at = (float(x), float(y))
                return True, ""
            except AppError as exc:
                return False, str(exc)
        return super().glide_to(x, y, env=env, duration_ms=duration_ms, smooth=smooth, on_step=on_step)

    def drag_pointer(
        self,
        from_x: float,
        from_y: float,
        to_x: float,
        to_y: float,
        *,
        mouse_button: str = "left",
        duration_ms: int = 340,
        hold_before_ms: int = 60,
        hold_after_ms: int = 40,
        on_step: Callable[[float, float], None] | None = None,
        on_drag_start: Callable[[float, float], None] | None = None,
        on_drag_step: Callable[[float, float], None] | None = None,
    ) -> tuple[bool, str, str]:
        pointer = self._pointer
        if on_step is None and on_drag_step is None and self._has_virtual_pointer() and getattr(pointer, "native_motion", False):
            if not self._may_go_on():
                return False, "pointer_drag_stopped", STOPPED_HALFWAY
            dur = max(80, min(3000, int(duration_ms)))
            if on_drag_start is not None:
                on_drag_start(from_x, from_y)
            try:
                self._line.ask(
                    "drag",
                    timeout=max(6.0, (dur + hold_before_ms + hold_after_ms) / 1000.0 + 4.0),
                    fromX=float(from_x),
                    fromY=float(from_y),
                    toX=float(to_x),
                    toY=float(to_y),
                    button=mouse_button,
                    durationMs=dur,
                    holdBeforeMs=int(hold_before_ms),
                    holdAfterMs=int(hold_after_ms),
                )
                self.moves += 1
                self._at = (float(to_x), float(to_y))
            except AppError as exc:
                return False, "mac_drag_failed", str(exc)
            return (
                True,
                "mac_drag",
                f"Dragged {mouse_button} button from ({int(round(from_x))}, {int(round(from_y))}) to ({int(round(to_x))}, {int(round(to_y))}).",
            )
        return super().drag_pointer(
            from_x,
            from_y,
            to_x,
            to_y,
            mouse_button=mouse_button,
            duration_ms=duration_ms,
            hold_before_ms=hold_before_ms,
            hold_after_ms=hold_after_ms,
            on_step=on_step,
            on_drag_start=on_drag_start,
            on_drag_step=on_drag_step,
        )

    def _run_ydotool(self, args: list[str], env: dict[str, str], timeout: float = 3.0) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(args, 1, "", self._why_not() or "The Mac didn't take it.")

    def type_text(self, text: str, *, char_delay_ms: int | None = None, human: bool | None = None, press_return: bool = True) -> tuple[bool, str, str]:
        if not self._has_virtual_keyboard():
            return False, "keyboard_missing", self._why_not()
        return super().type_text(text, char_delay_ms=char_delay_ms, human=human, press_return=press_return)

    def press_key(self, key_spec: str) -> tuple[bool, str, str]:
        held, main = parse_key_chord(key_spec, _HELD)
        if not self._may_go_on():
            return False, "keyboard", STOPPED_HALFWAY
        key = keyboard_key(main)
        if key is None:
            return False, "keyboard", f"There is no key “{main}”."
        held = on_a_mac(held, key, self._in_terminal())
        try:
            self._keyboard.press(key, held)  # type: ignore[union-attr]
        except DeviceUnavailable as exc:
            return False, "keyboard", str(exc)
        return True, "keyboard", f"Pressed {'+'.join([*held, main])}."

    # -- clipboard ---------------------------------------------------------------------

    def _paste(self, text: str) -> tuple[bool, str, str] | None:
        try:
            if not self._line.ask("keepClipboard").get("ok"):
                return None  # it holds something too big to put back: type instead
            try:
                self._line.ask("copy", text=text, passing=True)
                self._sleep(0.03)
                self._keyboard.press("v", ["cmd"])  # type: ignore[union-attr]
                self._sleep(PASTE_SETTLE_SECONDS)
            finally:
                self._line.ask("returnClipboard")
        except (AppError, DeviceUnavailable) as exc:
            return False, "paste", str(exc)
        return True, "paste", f"Pasted {len(text)} characters."

    def get_clipboard(self, max_chars: int = 20000, primary: bool = False) -> tuple[bool, str, str]:
        try:
            said = self._line.ask("selected" if primary else "clipboard", timeout=2.0)
        except AppError as exc:
            return False, "", str(exc)
        text, kinds = str(said.get("text") or ""), said.get("kinds") or []
        if not text:
            return True, "", f"Clipboard holds non-text content ({', '.join(map(str, kinds))})." if kinds else "Clipboard is empty."
        return True, text[:max_chars], f"Read {len(text)} character(s) from the clipboard" + (" (truncated)." if len(text) > max_chars else ".")

    def set_clipboard(self, text: str) -> tuple[bool, str]:
        try:
            self._line.ask("copy", text=text)
        except AppError as exc:
            return False, str(exc)
        return True, f"Copied {len(text)} character(s) to the clipboard."

    # -- sound -------------------------------------------------------------------------

    _MEDIA = {"next": ("Next", "XF86AudioNext"), "skip": ("Next", "XF86AudioNext"), "previous": ("Previous", "XF86AudioPrev"),
              "prev": ("Previous", "XF86AudioPrev"), "back": ("Previous", "XF86AudioPrev"), "last": ("Previous", "XF86AudioPrev")}

    def music_control(self, action: str, app_hint: str | None = None) -> dict[str, Any]:
        """The media keys. macOS gives them to the app that played last."""
        wanted = (action or "").strip().lower().replace(" ", "")
        if wanted not in self._MEDIA and wanted not in ("play", "resume", "pause", "stop", "playpause", "play/pause", "toggle"):
            raise ValueError(f"Unsupported music action '{action}'.")
        said = {"ok": True, "appName": "Music", "action": action, "notes": []}
        try:
            if wanted in ("play", "resume", "pause", "stop"):  # the key only turns it around
                playing = bool(self._line.ask("playing").get("on"))
                if playing == (wanted in ("play", "resume")):
                    return {**said, "summary": "Something is already playing." if playing else "Nothing is playing."}
            name, key = self._MEDIA.get(wanted, ("play and pause", "XF86AudioPlay"))
            self._line.ask("media", key=key)
            return {**said, "summary": f"Pressed the {name.lower()} key."}
        except AppError as exc:
            return {**said, "ok": False, "summary": str(exc)}

    def volume_control(self, action: str, amount: int = 5) -> dict[str, Any]:
        act = (action or "").strip().lower().replace("-", "_").replace(" ", "_")
        step = max(1, min(100, int(amount or 5)))
        now = "(output volume of (get volume settings))"
        change = {
            **dict.fromkeys(("up", "raise", "increase", "louder"), f"set volume output volume ({now} + {step})"),
            **dict.fromkeys(("down", "lower", "decrease", "quieter"), f"set volume output volume ({now} - {step})"),
            "set": f"set volume output volume {step}", "mute": "set volume with output muted", "unmute": "set volume without output muted",
            **dict.fromkeys(("toggle_mute", "toggle"), "set volume output muted (not (output muted of (get volume settings)))"),
            **dict.fromkeys(("get", "status", ""), ""),
        }
        if act not in change:
            raise ValueError(f"Unsupported volume action '{action}'.")
        script = [change[act], "set v to get volume settings", '(output volume of v as text) & "," & (output muted of v as text)']
        done = subprocess.run(
            ["/usr/bin/osascript", *(part for line in script if line for part in ("-e", line))], capture_output=True, text=True, timeout=5.0, check=False
        )
        level, _, muted = done.stdout.strip().partition(",")
        if done.returncode != 0 or not level.isdigit():  # a screen or speaker that has a volume of its own
            return {"ok": False, "summary": "This Mac can't change the volume of what is connected now.", "volume": None, "muted": None}
        return {"ok": True, "summary": f"Volume is {level}%{' (muted)' if muted == 'true' else ''}.", "volume": int(level), "muted": muted == "true"}


class MacTakeover:
    """Notices the user's mouse and keyboard while a run is on, like linux/takeover.py. The app leaves out what Doji sends."""

    def __init__(self, line: AppLine, on_input: Callable[[str], None], on_stop: Callable[[], Any]) -> None:
        self._line = line
        line.on_hands = lambda kind: on_stop() if kind == "stop" else on_input(kind)

    def sees(self) -> set[str]:
        try:
            return {"mouse", "keyboard"} if self._line.ask("allowed").get("control") else set()
        except AppError:
            return set()

    def start(self) -> None:
        self._watch(True)

    def stop(self) -> None:
        self._watch(False)

    def _watch(self, on: bool) -> None:
        try:
            self._line.ask("watch", timeout=2.0, on=on)
        except AppError:
            pass
