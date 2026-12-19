"""Doji's own Wayland mouse and keyboard, against a fake compositor."""

from __future__ import annotations

import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from doji_linux.linux.input_backend import NO_POINTER, LinuxInputBackend, keyboard_key
from doji_linux.linux.virtual_keyboard import CHARACTERS, MAX_EXTRA, VirtualKeyboard, keymap_text
from doji_linux.linux.virtual_pointer import VirtualPointer
from doji_linux.linux.wayland_device import DeviceUnavailable
from tests_linux.fake_compositor import KEYBOARD, FakeCompositor


def no_sleep(_seconds: float) -> None:
    """Tests don't wait for apps to catch up."""


@unittest.skipIf(sys.platform == "darwin", "Wayland is only on Linux")
class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.screen = FakeCompositor(self.dir / "wayland")
        self.addCleanup(self.screen.close)


class PointerTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.pointer = VirtualPointer(self.dir / "wayland")
        self.addCleanup(self.pointer.close)

    def requests(self) -> list[tuple[int, bytes]]:
        self.screen.settle()
        return [(op, body) for kind, op, body in self.screen.events if kind == "pointer"]

    def test_moves_inside_the_area_of_all_monitors(self) -> None:
        self.pointer.move_to(100.4, 5000, 3840, 1080)
        (op, body), (frame, _) = self.requests()
        self.assertEqual((op, frame), (1, 4))
        self.assertEqual(struct.unpack("=IIIII", body)[1:], (100, 1079, 3840, 1080))

    def test_a_click_is_a_press_and_a_release(self) -> None:
        self.pointer.press("right")
        self.pointer.release("right")
        buttons = [struct.unpack("=III", body)[1:] for op, body in self.requests() if op == 2]
        self.assertEqual(buttons, [(0x111, 1), (0x111, 0)])

    def test_release_all_lets_go_of_held_buttons_only(self) -> None:
        self.pointer.press("left")
        self.assertEqual(self.pointer.release_all(), ["left"])
        self.assertEqual(self.pointer.release_all(), [])

    def test_scrolling_down_is_positive(self) -> None:
        self.pointer.scroll(0, 3)
        steps = [struct.unpack("=IIii", body)[1:] for op, body in self.requests() if op == 7]
        self.assertEqual(steps, [(0, 15 * 3 * 256, 3)])

    def test_connects_again_after_the_compositor_restarted(self) -> None:
        self.pointer.move_to(1, 1, 10, 10)
        self.screen.settle()
        self.screen.hang_up()
        self.pointer.move_to(2, 2, 10, 10)
        self.screen.settle()
        self.assertEqual(self.screen.connections, 2)
        self.assertEqual(len(self.requests()), 4)

    def test_a_compositor_without_the_protocol_is_reported(self) -> None:
        other = FakeCompositor(self.dir / "plain", interfaces=("wl_seat", KEYBOARD))
        self.addCleanup(other.close)
        pointer = VirtualPointer(self.dir / "plain")
        self.assertFalse(pointer.available())
        with self.assertRaises(DeviceUnavailable):
            pointer.press("left")


class KeyboardTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.keyboard = VirtualKeyboard(self.dir / "wayland", sleep=no_sleep)
        self.addCleanup(self.keyboard.close)

    def test_types_every_kind_of_character(self) -> None:
        text = "Hello, Ñoño! 50% off @ ₱99 {ok}\n\tJosé 🙂"
        self.assertEqual(self.keyboard.type(text, 0), len(text))
        self.assertEqual(self.screen.text(), text)

    def test_more_unusual_characters_than_one_layout_holds(self) -> None:
        text = "".join(chr(0x3041 + i) for i in range(MAX_EXTRA * 2 + 5))
        self.keyboard.type(text, 0)
        self.assertEqual(self.screen.text(), text)

    def test_shortcuts_hold_their_modifiers(self) -> None:
        self.keyboard.press("l", ["ctrl"])
        self.keyboard.press("Return")
        self.keyboard.press("?")
        self.assertEqual(self.screen.keys(), ["ctrl+l", "Return", "?"])

    def test_stopping_halfway_lets_go_of_shift(self) -> None:
        left = [2]

        def keep_going() -> bool:
            left[0] -= 1
            return left[0] >= 0

        self.assertEqual(self.keyboard.type("ABCDEF", 0, keep_going=keep_going), 2)
        self.screen.settle()
        last_mods = [body for _, op, body in self.screen.events if op == 2][-1]
        self.assertEqual(struct.unpack("=IIII", last_mods)[0], 0)
        self.assertEqual(self.screen.text(), "AB")

    def test_unknown_keys_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.keyboard.press("NoSuchKey")

    def test_the_layout_names_every_extra_character(self) -> None:
        text = keymap_text(["ñ", "₱", "🙂"])
        self.assertIn("U00F1, U20B1", text)
        self.assertIn("U1F642", text)

    def test_key_names_in_any_spelling(self) -> None:
        for spelling, name in (("Prior", "Prior"), ("f5", "F5"), ("minus", "-"), ("printscreen", "Print"), ("super", "Super_L"), ("a", "a")):
            self.assertEqual(keyboard_key(spelling), name)
        self.assertIsNone(keyboard_key("hyper_x"))
        self.assertIn("~", CHARACTERS)


class BackendTests(Base):
    """LinuxInputBackend prefers these devices and never starts wtype or ydotool then."""

    def setUp(self) -> None:
        super().setUp()
        self.ran: list[list[str]] = []
        self.clipboard = ""
        self.backend = LinuxInputBackend(
            runner=self._run,
            sleep_fn=no_sleep,
            pointer=VirtualPointer(self.dir / "wayland"),
            keyboard=VirtualKeyboard(self.dir / "wayland", sleep=no_sleep),
        )
        self.backend.set_layout_provider(lambda: (-1920, 0, 3840, 1080))

    def _run(self, args: list[str], input_text: str | None = None, timeout: float = 5.0) -> subprocess.CompletedProcess:
        self.ran.append(args)
        if args == ["wl-copy"] or args == ["wl-copy", "--sensitive"]:
            self.clipboard = input_text or ""
        return subprocess.CompletedProcess(args, 0, "", "")

    def test_click_lands_at_the_global_position(self) -> None:
        ok, how, _ = self.backend.click_at(-1900, 20)
        self.assertEqual((ok, how), (True, "virtual_pointer"))
        self.screen.settle()
        moves = [struct.unpack("=IIIII", body)[1:] for kind, op, body in self.screen.events if kind == "pointer" and op == 1]
        self.assertEqual(moves[-1], (20, 20, 3840, 1080))
        self.assertEqual(self.ran, [])

    def test_typing_stops_when_the_run_is_stopped(self) -> None:
        self.backend.keep_going = lambda: False
        ok, _, note = self.backend.type_text("hello")
        self.assertFalse(ok)
        self.assertIn("Stopped after typing 0 of 5", note)
        self.assertEqual(self.screen.text(), "")

    def test_held_buttons_are_released_when_a_run_stops(self) -> None:
        self.backend.mouse_down(5, 5)
        self.assertEqual(self.backend.release_buttons(), ["left"])
        self.assertEqual(self.backend.release_buttons(), [])

    def test_several_lines_are_pasted_in_a_chat_box(self) -> None:
        kept = []
        with (
            patch("shutil.which", return_value="/usr/bin/tool"),
            patch.object(self.backend, "_save_clipboard", return_value=("text/plain", b"old")),
            patch.object(self.backend, "_restore_clipboard", side_effect=kept.append),
        ):
            ok, how, _ = self.backend.type_text("one\ntwo", press_return=False)
        self.assertEqual((ok, how), (True, "virtual_keyboard_paste"))
        self.assertEqual(self.clipboard, "one\ntwo")
        self.assertEqual(self.screen.keys(), ["ctrl+v"])
        self.assertEqual(kept, [("text/plain", b"old")])

    def test_a_clipboard_that_cannot_be_kept_is_left_alone(self) -> None:
        with patch("shutil.which", return_value="/usr/bin/tool"), patch.object(self.backend, "_save_clipboard", return_value=None):
            ok, how, _ = self.backend.type_text("one\ntwo", press_return=False)
        self.assertEqual((ok, how), (True, "virtual_keyboard"))
        self.assertEqual(self.screen.text(), "one\ntwo")

    def test_without_any_pointer_clicking_says_how_to_fix_it(self) -> None:
        backend = LinuxInputBackend(pointer=VirtualPointer(self.dir / "nothing"), keyboard=VirtualKeyboard(self.dir / "nothing"))
        with patch("shutil.which", return_value=None):
            ok, _, note = backend.click_at(1, 1)
        self.assertEqual((ok, note), (False, NO_POINTER))


if __name__ == "__main__":
    unittest.main()
