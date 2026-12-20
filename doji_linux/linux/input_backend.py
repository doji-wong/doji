"""Wayland keyboard, pointer, clipboard, volume and D-Bus MPRIS2 media input.

Typing and clicking use the compositor's virtual keyboard and pointer (virtual_keyboard.py,
virtual_pointer.py). wtype and ydotool are the fallbacks for compositors without them.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from ..branding import script_command
from .virtual_keyboard import KEYS, VirtualKeyboard
from .virtual_pointer import PointerUnavailable, VirtualPointer
from .wayland_device import DeviceUnavailable

KEY_NAME_MAP: dict[str, str] = {
    "return": "Return",
    "enter": "Return",
    "tab": "Tab",
    "space": "space",
    "escape": "Escape",
    "esc": "Escape",
    "backspace": "BackSpace",
    "delete": "Delete",
    "del": "Delete",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "page_up": "Prior",
    "pagedown": "Next",
    "page_down": "Next",
    "minus": "minus",
    "plus": "plus",
    "equal": "equal",
}

# Other spellings of keys, for the virtual keyboard.
KEY_SYNONYMS: dict[str, str] = {
    "minus": "-",
    "plus": "+",
    "equal": "=",
    "equals": "=",
    "asterisk": "*",
    "multiply": "*",
    "divide": "/",
    "comma": ",",
    "period": ".",
    "dot": ".",
    "slash": "/",
    "backslash": "\\",
    "semicolon": ";",
    "apostrophe": "'",
    "grave": "`",
    "printscreen": "Print",
    "prtsc": "Print",
    "super": "Super_L",
    "meta": "Super_L",
    "win": "Super_L",
    "alt": "Alt_L",
    "shift": "Shift_L",
    "ctrl": "Control_L",
    "control": "Control_L",
    "volumeup": "XF86AudioRaiseVolume",
    "volumedown": "XF86AudioLowerVolume",
    "playpause": "XF86AudioPlay",
}
_KEYS_BY_LOWER = {name.lower(): name for name in KEYS}


def keyboard_key(name: str) -> str | None:
    """The virtual keyboard's name for a parsed key, or None when it has no such key."""
    low = name.lower()
    found = KEY_SYNONYMS.get(low) or _KEYS_BY_LOWER.get(low) or _KEYS_BY_LOWER.get(low.replace("_", ""))
    if found:
        return found
    return name if len(name) == 1 else None

MODIFIER_MAP: dict[str, str] = {
    "ctrl": "ctrl",
    "control": "ctrl",
    # Map macOS-style 'command'/'cmd' to Linux 'ctrl' for cross-platform recipes/prompts
    "cmd": "ctrl",
    "command": "ctrl",
    "alt": "alt",
    "opt": "alt",
    "option": "alt",
    "shift": "shift",
    "super": "logo",
    "meta": "logo",
    "logo": "logo",
    "win": "logo",
}


def parse_key_chord(key_spec: str, held: dict[str, str] = MODIFIER_MAP) -> tuple[list[str], str]:
    """Parse a key specification like 'ctrl+l', 'command+shift+p', or 'return'."""
    raw = (key_spec or "").strip()
    if not raw:
        raise ValueError("Key specification cannot be empty.")
    if raw == "+" or re.search(r"[+\s]\+$", raw):
        raw = raw[:-1] + "plus"  # the plus key itself, as in "+" and "ctrl++"

    tokens = [t.strip() for t in re.split(r"[\+\s]+", raw) if t.strip()]
    modifiers: list[str] = []
    main_key: str | None = None
    for idx, token in enumerate(tokens):
        low = token.lower()
        if idx < len(tokens) - 1 and low in held:
            mod = held[low]
            if mod not in modifiers:
                modifiers.append(mod)
        elif len(tokens) == 1 and low in held:
            main_key = KEY_NAME_MAP.get(low, token)
        else:
            main_key = KEY_NAME_MAP.get(low, token if len(token) == 1 else KEY_NAME_MAP.get(low, token))

    if not main_key:
        raise ValueError(f"Could not parse key from '{key_spec}'.")
    return modifiers, main_key


MOUSE_CLICK_CODES: dict[str, str] = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}
MOUSE_DOWN_CODES: dict[str, str] = {"left": "0x40", "right": "0x41", "middle": "0x42"}
MOUSE_UP_CODES: dict[str, str] = {"left": "0x80", "right": "0x81", "middle": "0x82"}

# How long a click holds the button, and the pause between the clicks of a double click.
CLICK_HOLD_SECONDS = 0.018
MULTI_CLICK_GAP_SECONDS = 0.045

HUMAN_CHAR_DELAY_MS = 30
HUMAN_MAX_TYPED_CHARS = 600
# The virtual keyboard: fast enough not to bore anyone, slow enough to see.
TYPING_DELAY_SECONDS = 0.010
LONG_TEXT_CHARS = 200
LONG_TEXT_DELAY_SECONDS = 0.004
MAX_TYPED_CHARS = 1500
# An app reads the clipboard a moment after Ctrl+V; only then can the old content go back.
PASTE_SETTLE_SECONDS = 0.4

STOPPED_HALFWAY = "Stopped halfway."
NO_KEYBOARD = (
    "Doji has no way to type here: the compositor offers no virtual keyboard and wtype isn't installed. "
    "Run: omarchy pkg add wtype"
)
NO_POINTER = (
    "Doji has no way to move the mouse here: the compositor offers no virtual pointer and ydotool isn't "
    f"installed. Use the keyboard, or run: {script_command('setup_linux.sh')} --install-optional"
)


class LinuxInputBackend:
    """Dispatches keyboard, pointer, and media actions on Arch Linux / Hyprland."""

    no_pointer, no_keyboard = NO_POINTER, NO_KEYBOARD

    def __init__(
        self,
        runner=None,
        cursor_mover=None,
        cursor_position_provider: Callable[[], dict[str, float]] | None = None,
        interaction_mode_provider: Callable[[], str] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        pointer: VirtualPointer | None = None,
        keyboard: VirtualKeyboard | None = None,
    ) -> None:
        self._runner = runner or self._default_runner
        self._custom_runner = runner is not None
        # A custom runner means a test: never open a connection to the real compositor then.
        self._pointer = pointer if pointer is not None or self._custom_runner else VirtualPointer()
        self._keyboard = keyboard if keyboard is not None or self._custom_runner else VirtualKeyboard()
        # Callable returning (x, y, width, height) of the area all monitors cover.
        self._layout_provider: Callable[[], tuple[int, int, int, int] | None] | None = None
        # Optional callable(x, y) -> bool that warps the pointer to exact global coordinates
        # (Hyprland `hl.dsp.cursor.move`). ydotool's --absolute mode is unreliable on multi-monitor layouts.
        self._cursor_mover = cursor_mover
        self._cursor_position_provider = cursor_position_provider
        self._interaction_mode_provider = interaction_mode_provider
        self._sleep = sleep_fn or time.sleep
        self._held_buttons: set[str] = set()
        self._wl_copy_sensitive: bool | None = None
        # Asked between characters and pointer steps; False ends the action early (see run_gate.py).
        self.keep_going: Callable[[], bool] | None = None
        # Counts Doji's own pointer moves, so a move that isn't Doji's can be told apart.
        self.moves = 0
        # Asked just before the mouse presses or scrolls, so Doji's pill can step aside (companion.py).
        self.make_way: Callable[[float, float], Any] | None = None
        self._at: tuple[float, float] | None = None

    def set_cursor_mover(self, mover) -> None:
        self._cursor_mover = mover

    def set_cursor_position_provider(self, provider: Callable[[], dict[str, float]] | None) -> None:
        self._cursor_position_provider = provider

    def set_layout_provider(self, provider: Callable[[], tuple[int, int, int, int] | None] | None) -> None:
        self._layout_provider = provider

    def set_interaction_mode_provider(self, provider: Callable[[], str] | None) -> None:
        self._interaction_mode_provider = provider

    def is_end_user_mode(self) -> bool:
        if self._interaction_mode_provider is None:
            return True
        try:
            return str(self._interaction_mode_provider() or "end_user") == "end_user"
        except Exception:
            return True

    def _run_ydotool(self, args: list[str], env: dict[str, str], timeout: float = 3.0) -> subprocess.CompletedProcess:
        cmd = ["ydotool", *args]
        if self._custom_runner:
            return self._runner(cmd, timeout=timeout)
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )

    # -- pointer: the compositor's virtual pointer when there is one, else ydotool --------

    def _has_virtual_pointer(self) -> bool:
        return self._pointer is not None and self._pointer.available()

    def pointer_available(self) -> bool:
        """True when Doji can really click (virtual pointer, or ydotool with its daemon)."""
        return self._has_virtual_pointer() or self.ydotool_available()

    def _missing_pointer(self) -> bool:
        return not self._has_virtual_pointer() and not self._custom_runner and not shutil.which("ydotool")

    def _button(self, button: str, action: str, env: dict[str, str], repeat: int = 1) -> tuple[bool, str, str]:
        """Send one button event: 'down', 'up' or 'click'. Returns (ok, how it was sent, error)."""
        if action != "up":
            self._clear_the_spot(env)
            if not self._may_go_on():
                return False, "pointer", STOPPED_HALFWAY
        if self._has_virtual_pointer():
            assert self._pointer is not None
            try:
                if action == "down":
                    self._pointer.press(button)
                elif action == "up":
                    self._pointer.release(button)
                else:
                    for i in range(repeat):
                        if i:
                            self._sleep(MULTI_CLICK_GAP_SECONDS)
                        self._pointer.press(button)
                        self._sleep(CLICK_HOLD_SECONDS)
                        self._pointer.release(button)
                return True, "virtual_pointer", ""
            except PointerUnavailable as exc:
                if not shutil.which("ydotool"):
                    return False, "virtual_pointer", str(exc)
        if action == "down":
            args = ["click", MOUSE_DOWN_CODES[button]]
        elif action == "up":
            args = ["click", MOUSE_UP_CODES[button]]
        else:
            args = ["click", *(["-D", "45"] if repeat > 1 else []), "--repeat", str(repeat), MOUSE_CLICK_CODES[button]]
        res = self._run_ydotool(args, env=env)
        return res.returncode == 0, "ydotool", (res.stderr or "").strip()

    def _wheel(self, right: int, down: int, env: dict[str, str]) -> tuple[bool, str, str]:
        """Turn the wheel by whole notches. Returns (ok, how it was sent, error)."""
        self._clear_the_spot(env)
        if not self._may_go_on():
            return False, "pointer", STOPPED_HALFWAY
        if self._has_virtual_pointer():
            assert self._pointer is not None
            try:
                self._pointer.scroll(right, down)
                return True, "virtual_pointer", ""
            except PointerUnavailable as exc:
                if not shutil.which("ydotool"):
                    return False, "virtual_pointer", str(exc)
        # ydotool counts wheel notches the kernel's way: up is positive.
        res = self._run_ydotool(["mousemove", "-w", "-x", str(right), "-y", str(-down)], env=env)
        return res.returncode == 0, "ydotool", (res.stderr or "").strip()

    def release_buttons(self) -> list[str]:
        """Let go of any mouse button Doji is holding. Used when a run is stopped or paused."""
        held = sorted(self._held_buttons)
        self._held_buttons.clear()
        released = []
        for button in held:
            ok, _, _ = self._button(button, "up", self._ydotool_env())
            if ok:
                released.append(button)
        return released

    def _clear_the_spot(self, env: dict[str, str]) -> None:
        """Ask Doji's own pill to let the mouse through, when it is in the way."""
        if self.make_way is None or self._at is None:
            return
        x, y = self._at
        if self.make_way(x, y):
            # The compositor looks again at what is under the pointer only when it moves.
            self._warp_pointer(x + 1, y, env)
            self._warp_pointer(x, y, env)

    def _warp_pointer(self, x: float, y: float, env: dict[str, str]) -> tuple[bool, str]:
        if not self._may_go_on():
            return False, STOPPED_HALFWAY
        self.moves += 1
        self._at = (float(x), float(y))
        if self._has_virtual_pointer():
            bounds = self._layout_provider() if self._layout_provider is not None else None
            if bounds:
                left, top, width, height = bounds
                try:
                    assert self._pointer is not None
                    self._pointer.move_to(float(x) - left, float(y) - top, width, height)
                    return True, ""
                except PointerUnavailable:
                    pass
        if self._cursor_mover is not None:
            try:
                if self._cursor_mover(x, y):
                    return True, ""
            except Exception:
                pass
        res = self._run_ydotool(
            ["mousemove", "--absolute", "-x", str(int(round(x))), "-y", str(int(round(y)))],
            env=env,
        )
        return res.returncode == 0, (res.stderr or "").strip()

    @staticmethod
    def _cubic_ease_in_out(t: float) -> float:
        if t < 0.5:
            return 4.0 * t * t * t
        return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0

    def _current_cursor_pos(self) -> tuple[float, float] | None:
        if self._cursor_position_provider is None:
            return None
        try:
            pos = self._cursor_position_provider() or {}
            if pos.get("x") is not None and pos.get("y") is not None:
                return float(pos["x"]), float(pos["y"])
        except Exception:
            return None
        return None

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
        """Smoothly glide the real pointer from its current position to (x, y) along a gentle arc."""
        ydo_env = env if env is not None else self._ydotool_env()
        use_smooth = self.is_end_user_mode() if smooth is None else bool(smooth)
        start = self._current_cursor_pos() if use_smooth else None

        if not use_smooth or start is None:
            ok, err = self._warp_pointer(x, y, ydo_env)
            if ok and on_step is not None:
                on_step(x, y)
            return ok, err

        sx, sy = start
        dx = float(x) - sx
        dy = float(y) - sy
        dist = math.hypot(dx, dy)
        if dist < 4.0:
            ok, err = self._warp_pointer(x, y, ydo_env)
            if ok and on_step is not None:
                on_step(x, y)
            return ok, err

        # Crisp human duration scaled gently by distance (~100-190ms default)
        dur = duration_ms if duration_ms is not None else int(max(100, min(190, 95 + dist * 0.09)))
        steps = max(12, min(24, int(round(dur / 14.0))))
        dur_s = dur / 1000.0

        # Subtle perpendicular Bézier control point so motion feels natural rather than robotic
        arc = min(18.0, dist * 0.06)
        nx = -dy / dist
        ny = dx / dist
        cx = (sx + float(x)) * 0.5 + nx * arc
        cy = (sy + float(y)) * 0.5 + ny * arc

        last_err = ""
        t0 = time.monotonic()
        for i in range(1, steps + 1):
            t = self._cubic_ease_in_out(i / steps)
            inv = 1.0 - t
            px = inv * inv * sx + 2.0 * inv * t * cx + t * t * float(x)
            py = inv * inv * sy + 2.0 * inv * t * cy + t * t * float(y)
            ok, err = self._warp_pointer(px, py, ydo_env)
            if not ok:
                last_err = err
                return False, last_err
            if on_step is not None:
                on_step(px, py)
            if i < steps and dur_s > 0:
                rem = (t0 + (i / steps) * dur_s) - time.monotonic()
                if rem > 0.001:
                    self._sleep(rem)
        return True, ""

    @staticmethod
    def _default_runner(args: list[str], input_text: str | None = None, timeout: float = 5.0) -> subprocess.CompletedProcess:
        if args[0] == "wl-copy" and "--help" not in args:
            # wl-copy stays behind to serve the clipboard and keeps its output open: don't wait for it.
            done = subprocess.run(
                args, input=input_text, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True, timeout=timeout, check=False
            )
            return subprocess.CompletedProcess(args, done.returncode, "", "")
        return subprocess.run(
            args,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def _ydotool_env(self) -> dict[str, str]:
        env = dict(os.environ)
        if not env.get("YDOTOOL_SOCKET"):
            uid = os.getuid()
            for candidate in (f"/run/user/{uid}/.ydotool_socket", "/tmp/.ydotool_socket"):
                if Path(candidate).exists():
                    env["YDOTOOL_SOCKET"] = candidate
                    break
        return env

    def ydotool_available(self) -> bool:
        if not shutil.which("ydotool"):
            return False
        env = self._ydotool_env()
        sock = env.get("YDOTOOL_SOCKET")
        if sock and Path(sock).exists():
            return True
        res = self._runner(["pgrep", "-x", "ydotoold"], timeout=1.0)
        return res.returncode == 0

    def type_text(
        self,
        text: str,
        *,
        char_delay_ms: int | None = None,
        human: bool | None = None,
        press_return: bool = True,
    ) -> tuple[bool, str, str]:
        """Type text wherever the keyboard focus is (at a visible pace in end_user mode).

        press_return=False pastes text with line breaks instead of pressing Return for each:
        in a chat box every Return would send a message.
        """
        use_human = self.is_end_user_mode() if human is None else bool(human)
        if self._has_virtual_keyboard():
            delay = char_delay_ms / 1000.0 if char_delay_ms is not None else None
            return self._type_native(text, use_human, delay, press_return)
        if not shutil.which("wtype"):
            return False, "keyboard_missing", self.no_keyboard

        if use_human:
            # For very large paste blocks, use clipboard so we don't stall for a minute.
            if len(text) > HUMAN_MAX_TYPED_CHARS and shutil.which("wl-copy"):
                cp = self._runner(["wl-copy"], input_text=text)
                if cp.returncode == 0:
                    ok, _prim, note = self.press_key("ctrl+v")
                    return ok, "wl_copy_paste", note

            delay = HUMAN_CHAR_DELAY_MS if char_delay_ms is None else max(0, int(char_delay_ms))
            lines = text.split("\n")
            for idx, line in enumerate(lines):
                if line:
                    timeout = max(5.0, (len(line) * max(1, delay)) / 1000.0 + 4.0)
                    cmd = ["wtype", "-d", str(delay), "--", line] if delay > 0 else ["wtype", "--", line]
                    res = self._runner(cmd, timeout=timeout)
                    if res.returncode != 0:
                        return False, "wtype", f"wtype failed: {res.stderr.strip() or res.stdout.strip()}"
                if idx < len(lines) - 1:
                    k_ok, _k_prim, k_note = self.press_key("Return")
                    if not k_ok:
                        return False, "wtype", k_note
                    if delay > 0:
                        self._sleep(min(0.08, (delay * 2) / 1000.0))
            return True, "wtype_human", f"Typed {len(text)} character(s) via wtype ({delay}ms/char)."

        if "\n" in text or len(text) > 180:
            if shutil.which("wl-copy"):
                cp = self._runner(["wl-copy"], input_text=text)
                if cp.returncode == 0:
                    ok, prim, note = self.press_key("ctrl+v")
                    return ok, "wl_copy_paste", note
        res = self._runner(["wtype", "--", text])
        if res.returncode == 0:
            return True, "wtype", f"Typed {len(text)} character(s) via wtype."
        return False, "wtype", f"wtype failed: {res.stderr.strip() or res.stdout.strip()}"

    def _type_native(self, text: str, human: bool, delay: float | None, press_return: bool) -> tuple[bool, str, str]:
        assert self._keyboard is not None
        wants_paste = len(text) > MAX_TYPED_CHARS or ("\n" in text.strip("\n") and not press_return)
        if wants_paste and (pasted := self._paste(text)) is not None:
            return pasted
        if delay is None:
            delay = 0.0 if not human else LONG_TEXT_DELAY_SECONDS if len(text) > LONG_TEXT_CHARS else TYPING_DELAY_SECONDS
        try:
            typed = self._keyboard.type(text, delay, keep_going=self._may_go_on)
        except (DeviceUnavailable, OSError) as exc:
            return False, "virtual_keyboard", f"Could not type: {exc}"
        if typed < len(text):
            return False, "virtual_keyboard", f"Stopped after typing {typed} of {len(text)} characters."
        return True, "virtual_keyboard", f"Typed {len(text)} character(s)."

    def _paste(self, text: str) -> tuple[bool, str, str] | None:
        """Paste text with Ctrl+V and put the old clipboard back. None when that isn't possible."""
        if not shutil.which("wl-copy") or not shutil.which("wl-paste"):
            return None
        before = self._save_clipboard()
        if before is None:
            return None  # it holds something Doji couldn't put back: type instead
        if self._runner(["wl-copy", *self._sensitive_flag()], input_text=text).returncode != 0:
            return None
        try:
            self._sleep(0.03)
            ok, _, note = self.press_key("ctrl+v")
            self._sleep(PASTE_SETTLE_SECONDS)
        finally:
            self._restore_clipboard(before)
        return ok, "virtual_keyboard_paste", f"Pasted {len(text)} characters." if ok else note

    def _sensitive_flag(self) -> list[str]:
        """Keep Doji's temporary clipboard text out of clipboard history, where wl-copy can say so."""
        if self._wl_copy_sensitive is None:
            try:
                res = self._runner(["wl-copy", "--help"])
                self._wl_copy_sensitive = "--sensitive" in (res.stdout or "") + (res.stderr or "")
            except (OSError, subprocess.SubprocessError):
                self._wl_copy_sensitive = False
        return ["--sensitive"] if self._wl_copy_sensitive else []

    def _save_clipboard(self) -> tuple[str, bytes] | None:
        """(type, content) of the clipboard; ("", b"") when empty, None when it can't be saved."""
        try:
            types = subprocess.run(["wl-paste", "--list-types"], capture_output=True, text=True, timeout=2.0, check=False)
            offered = types.stdout.split("\n") if types.returncode == 0 else []
            if not any(t.strip() for t in offered):
                return "", b""
            for wanted in ("image/png", "text/uri-list", "text/plain;charset=utf-8", "text/plain", "UTF8_STRING"):
                if wanted in offered:
                    got = subprocess.run(["wl-paste", "-n", "-t", wanted], capture_output=True, timeout=3.0, check=False)
                    return (wanted, got.stdout) if got.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            pass
        return None

    def _restore_clipboard(self, saved: tuple[str, bytes]) -> None:
        kind, content = saved
        try:
            if not kind:
                subprocess.run(["wl-copy", "--clear"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2.0, check=False)
            else:
                target = [] if kind.startswith("text/plain") or kind == "UTF8_STRING" else ["-t", kind]
                subprocess.run(
                    ["wl-copy", *self._sensitive_flag(), *target],
                    input=content, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3.0, check=False,
                )
        except (OSError, subprocess.SubprocessError):
            pass

    def _has_virtual_keyboard(self) -> bool:
        return self._keyboard is not None and self._keyboard.available()

    def keyboard_available(self) -> bool:
        return self._has_virtual_keyboard() or shutil.which("wtype") is not None

    def _may_go_on(self) -> bool:
        """False once the run was stopped or paused, so long typing ends at once."""
        return self.keep_going is None or bool(self.keep_going())

    def press_key(self, key_spec: str) -> tuple[bool, str, str]:
        modifiers, main_key = parse_key_chord(key_spec)
        if not self._may_go_on():
            return False, "keyboard", STOPPED_HALFWAY
        if self._has_virtual_keyboard() and (native := keyboard_key(main_key)) is not None:
            assert self._keyboard is not None
            try:
                self._keyboard.press(native, modifiers)
                return True, "virtual_keyboard_key", f"Pressed {'+'.join([*modifiers, main_key])}."
            except (DeviceUnavailable, OSError) as exc:
                return False, "virtual_keyboard_key", f"Could not press {key_spec}: {exc}"
        if not shutil.which("wtype"):
            return False, "keyboard_missing", self.no_keyboard
        cmd = ["wtype"]
        for mod in modifiers:
            cmd.extend(["-M", mod])
        cmd.extend(["-k", main_key])
        for mod in reversed(modifiers):
            cmd.extend(["-m", mod])
        res = self._runner(cmd)
        if res.returncode == 0:
            return True, "wtype_key", f"Pressed {'+'.join([*modifiers, main_key])} via wtype."
        return False, "wtype_key", f"wtype key failed: {res.stderr.strip() or res.stdout.strip()}"

    def move_to(
        self,
        x: float,
        y: float,
        *,
        smooth: bool | None = None,
        duration_ms: int | None = None,
        on_step: Callable[[float, float], None] | None = None,
    ) -> tuple[bool, str, str]:
        """Move/hover the real pointer to global coordinates (x, y) without clicking."""
        env = self._ydotool_env()
        moved, err = self.glide_to(x, y, env=env, duration_ms=duration_ms, smooth=smooth, on_step=on_step)
        if not moved:
            return False, "pointer_move_failed", f"Could not move the pointer: {err}"
        return True, "pointer_move", f"Moved pointer to ({int(round(x))}, {int(round(y))})."

    def mouse_down(
        self,
        x: float | None = None,
        y: float | None = None,
        mouse_button: str = "left",
        *,
        smooth: bool | None = None,
        on_step: Callable[[float, float], None] | None = None,
    ) -> tuple[bool, str, str]:
        if mouse_button not in MOUSE_DOWN_CODES:
            return False, "unsupported_button", f"Unsupported mouse button '{mouse_button}'."
        if self._missing_pointer():
            return False, "pointer_missing", self.no_pointer
        env = self._ydotool_env()
        if x is not None and y is not None:
            moved, err = self.glide_to(x, y, env=env, smooth=smooth, on_step=on_step)
            if not moved:
                return False, "pointer_move_failed", f"Could not move the pointer: {err}"
            self._sleep(0.03)
        ok, how, err = self._button(mouse_button, "down", env)
        if not ok:
            return False, f"{how}_mouse_down_failed", f"Could not press the mouse button: {err}"
        self._held_buttons.add(mouse_button)
        return True, f"{how}_mouse_down", f"Pressed and held {mouse_button} mouse button."

    def mouse_up(
        self,
        x: float | None = None,
        y: float | None = None,
        mouse_button: str = "left",
        *,
        smooth: bool | None = None,
        on_step: Callable[[float, float], None] | None = None,
    ) -> tuple[bool, str, str]:
        if mouse_button not in MOUSE_UP_CODES:
            return False, "unsupported_button", f"Unsupported mouse button '{mouse_button}'."
        if self._missing_pointer():
            return False, "pointer_missing", self.no_pointer
        env = self._ydotool_env()
        if x is not None and y is not None:
            moved, err = self.glide_to(x, y, env=env, smooth=smooth, on_step=on_step)
            if not moved:
                return False, "pointer_move_failed", f"Could not move the pointer: {err}"
            self._sleep(0.03)
        ok, how, err = self._button(mouse_button, "up", env)
        if not ok:
            return False, f"{how}_mouse_up_failed", f"Could not release the mouse button: {err}"
        self._held_buttons.discard(mouse_button)
        return True, f"{how}_mouse_up", f"Released {mouse_button} mouse button."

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
        """Real press-hold-glide-release pointer drag from (from_x, from_y) to (to_x, to_y)."""
        if mouse_button not in MOUSE_DOWN_CODES:
            return False, "unsupported_button", f"Unsupported mouse button '{mouse_button}'."
        if self._missing_pointer():
            return False, "pointer_missing", self.no_pointer
        env = self._ydotool_env()
        moved, err = self.glide_to(from_x, from_y, env=env, on_step=on_step)
        if not moved:
            return False, "pointer_move_failed", f"Could not move to drag start: {err}"
        self._sleep(0.03)

        pressed, how, press_err = self._button(mouse_button, "down", env)
        if not pressed:
            return False, f"{how}_drag_failed", f"Could not press the mouse button: {press_err}"
        if on_drag_start is not None:
            on_drag_start(from_x, from_y)

        drag_ok = True
        drag_err = ""
        step_cb = on_drag_step or on_step
        try:
            if hold_before_ms > 0:
                self._sleep(hold_before_ms / 1000.0)
            dur = max(80, min(3000, int(duration_ms)))
            steps = max(14, min(40, int(round(dur / 14.0))))
            dur_s = dur / 1000.0
            t0 = time.monotonic()
            for i in range(1, steps + 1):
                t = self._cubic_ease_in_out(i / steps)
                px = float(from_x) + (float(to_x) - float(from_x)) * t
                py = float(from_y) + (float(to_y) - float(from_y)) * t
                ok_step, err_step = self._warp_pointer(px, py, env)
                if not ok_step:
                    drag_ok = False
                    drag_err = err_step
                    break
                if step_cb is not None:
                    step_cb(px, py)
                if i < steps and dur_s > 0:
                    rem = (t0 + (i / steps) * dur_s) - time.monotonic()
                    if rem > 0.001:
                        self._sleep(rem)
            if drag_ok and hold_after_ms > 0:
                self._sleep(hold_after_ms / 1000.0)
        finally:
            # Always release button so the user is never left with a stuck mouse button
            self._button(mouse_button, "up", env)

        if not drag_ok:
            return False, f"{how}_drag_failed", f"Pointer drag interrupted: {drag_err}"
        return (
            True,
            f"{how}_drag",
            f"Dragged {mouse_button} button from ({int(round(from_x))}, {int(round(from_y))}) to ({int(round(to_x))}, {int(round(to_y))}).",
        )

    def click_at(
        self,
        x: float,
        y: float,
        click_count: int = 1,
        mouse_button: str = "left",
        *,
        on_step: Callable[[float, float], None] | None = None,
        on_press: Callable[[float, float], None] | None = None,
    ) -> tuple[bool, str, str]:
        if mouse_button not in MOUSE_CLICK_CODES:
            return False, "unsupported_button", f"Unsupported mouse button '{mouse_button}'."
        if self._missing_pointer():
            return False, "pointer_missing", self.no_pointer
        env = self._ydotool_env()
        moved, move_err = self.glide_to(x, y, env=env, on_step=on_step)
        if not moved:
            return (
                False,
                "pointer_move_failed",
                f"Could not move the pointer: {move_err}",
            )
        if on_press is not None:
            on_press(x, y)
        self._sleep(0.035 if self.is_end_user_mode() else 0.02)
        repeat = max(1, min(3, int(click_count)))
        ok, how, err = self._button(mouse_button, "click", env, repeat=repeat)
        if not ok:
            return False, f"{how}_click_failed", f"Could not click: {err}"
        return True, how, f"Dispatched {repeat}x {mouse_button} click at ({int(round(x))}, {int(round(y))})."

    def scroll_at(
        self,
        x: float,
        y: float,
        direction: str,
        pages: int = 1,
        *,
        on_step: Callable[[float, float], None] | None = None,
    ) -> tuple[bool, str, str]:
        if self._missing_pointer():
            return False, "pointer_missing", self.no_pointer
        env = self._ydotool_env()
        self.glide_to(x, y, env=env, on_step=on_step)
        steps = max(1, min(15, round(float(pages) * 4)))
        d = (direction or "down").lower()
        right = {"left": -1, "right": 1}.get(d, 0)
        down = {"up": -1, "down": 1}.get(d, 0)

        # A hand turns a wheel a notch or two at a time; fast mode sends it all at once.
        chunk = 2 if self.is_end_user_mode() and steps > 2 else steps
        how = ""
        remaining = steps
        while remaining > 0:
            turn = min(chunk, remaining)
            ok, how, err = self._wheel(right * turn, down * turn, env)
            if not ok:
                return False, f"{how}_scroll_failed", f"Could not scroll: {err}"
            remaining -= turn
            if remaining > 0:
                self._sleep(0.035)
        return True, f"{how}_wheel", f"Scrolled {d} ({pages} page(s)) at ({int(round(x))}, {int(round(y))})."

    def music_control(self, action: str, app_hint: str | None = None) -> dict[str, Any]:
        """Control media playback via D-Bus MPRIS2 (works without playerctl)."""
        normalized = (action or "").strip().lower().replace(" ", "")
        method_map = {
            "play": "Play",
            "resume": "Play",
            "pause": "Pause",
            "stop": "Stop",
            "playpause": "PlayPause",
            "play/pause": "PlayPause",
            "toggle": "PlayPause",
            "next": "Next",
            "skip": "Next",
            "previous": "Previous",
            "prev": "Previous",
            "back": "Previous",
            "last": "Previous",
        }
        method = method_map.get(normalized)
        if not method:
            raise ValueError(f"Unsupported music action '{action}'.")

        players = self._list_mpris_players()
        if not players:
            return {
                "ok": False,
                "appName": "MPRIS2",
                "action": action,
                "summary": "No active MPRIS2 media player was found on D-Bus.",
                "notes": ["Open Spotify, a browser media tab, or another MPRIS2 player first."],
            }

        chosen = players[0]
        if app_hint:
            needle = app_hint.strip().lower()
            for p in players:
                if needle in p.lower():
                    chosen = p
                    break

        res = self._runner(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                chosen,
                "--object-path",
                "/org/mpris/MediaPlayer2",
                "--method",
                f"org.mpris.MediaPlayer2.Player.{method}",
            ]
        )
        ok = res.returncode == 0
        player_label = chosen.removeprefix("org.mpris.MediaPlayer2.")
        return {
            "ok": ok,
            "appName": player_label,
            "action": action,
            "summary": f"Sent {method} to {player_label}." if ok else f"MPRIS2 {method} failed: {res.stderr.strip()}",
            "notes": [f"D-Bus destination: {chosen}"],
        }

    def _list_mpris_players(self) -> list[str]:
        res = self._runner(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.DBus",
                "--object-path",
                "/org/freedesktop/DBus",
                "--method",
                "org.freedesktop.DBus.ListNames",
            ]
        )
        if res.returncode != 0:
            return []
        return re.findall(r"org\.mpris\.MediaPlayer2\.[A-Za-z0-9_.\-]+", res.stdout)

    # ---- Clipboard (wl-clipboard) ----

    def get_clipboard(self, max_chars: int = 20000, primary: bool = False) -> tuple[bool, str, str]:
        """Read the clipboard, or with primary=True the primary selection (the highlighted text)."""
        if not shutil.which("wl-paste"):
            return False, "", "wl-paste is not installed (run: omarchy pkg add wl-clipboard)."
        cmd = ["wl-paste", "--no-newline", "--type", "text"]
        if primary:
            cmd.insert(1, "--primary")
        res = self._runner(cmd, timeout=1.0 if primary else 2.0)
        if res.returncode != 0:
            err = (res.stderr or "").strip()
            if "nothing is copied" in err.lower() or "no selection" in err.lower():
                return True, "", "Clipboard is empty."
            if "not available as requested type" in err.lower():
                types = self._runner(["wl-paste", "--list-types"], timeout=2.0)
                kinds = ", ".join((types.stdout or "").split()[:4]) or "unknown"
                return True, "", f"Clipboard holds non-text content ({kinds})."
            return False, "", f"wl-paste failed: {err}"
        text = res.stdout or ""
        truncated = len(text) > max_chars
        return True, text[:max_chars], f"Read {len(text)} character(s) from the clipboard" + (" (truncated)." if truncated else ".")

    def set_clipboard(self, text: str) -> tuple[bool, str]:
        if not shutil.which("wl-copy"):
            return False, "wl-copy is not installed (run: omarchy pkg add wl-clipboard)."
        res = self._runner(["wl-copy"], input_text=text)
        if res.returncode != 0:
            return False, f"wl-copy failed: {(res.stderr or '').strip()}"
        return True, f"Copied {len(text)} character(s) to the clipboard."

    # ---- Volume (PipeWire wpctl) ----

    def volume_control(self, action: str, amount: int = 5) -> dict[str, Any]:
        if not shutil.which("wpctl"):
            return {"ok": False, "summary": "wpctl (PipeWire) is not installed.", "volume": None, "muted": None}
        sink = "@DEFAULT_AUDIO_SINK@"
        act = (action or "").strip().lower().replace("-", "_").replace(" ", "_")
        step = max(1, min(100, int(amount or 5)))
        if act in ("up", "raise", "increase", "louder"):
            args = ["wpctl", "set-volume", "-l", "1.0", sink, f"{step}%+"]
        elif act in ("down", "lower", "decrease", "quieter"):
            args = ["wpctl", "set-volume", sink, f"{step}%-"]
        elif act in ("set",):
            args = ["wpctl", "set-volume", "-l", "1.0", sink, f"{step}%"]
        elif act in ("mute",):
            args = ["wpctl", "set-mute", sink, "1"]
        elif act in ("unmute",):
            args = ["wpctl", "set-mute", sink, "0"]
        elif act in ("toggle_mute", "toggle"):
            args = ["wpctl", "set-mute", sink, "toggle"]
        elif act in ("get", "status", ""):
            args = None
        else:
            raise ValueError(f"Unsupported volume action '{action}'.")
        if args is not None:
            res = self._runner(args, timeout=2.0)
            if res.returncode != 0:
                return {"ok": False, "summary": f"wpctl failed: {(res.stderr or '').strip()}", "volume": None, "muted": None}
        status = self._runner(["wpctl", "get-volume", sink], timeout=2.0)
        volume: int | None = None
        muted = "MUTED" in (status.stdout or "")
        m = re.search(r"([0-9]*\.?[0-9]+)", status.stdout or "")
        if m:
            volume = int(round(float(m.group(1)) * 100))
        label = f"{volume}%" if volume is not None else "unknown"
        return {
            "ok": True,
            "summary": f"Volume is {label}{' (muted)' if muted else ''}.",
            "volume": volume,
            "muted": muted,
        }
