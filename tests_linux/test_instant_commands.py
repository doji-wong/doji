"""Instant commands that need no model: how far to scroll, typing into the focused window, again, folders, zoom, screenshot."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from doji_linux.agent.heuristic_planner import BLIND_TYPING, HeuristicAgentPlanner, parse_single_command
from doji_linux.cursor_hub import CursorHub
from doji_linux.linux.input_backend import LinuxInputBackend
from tests_linux.test_plan_preview import Desktop


def parsed(prompt: str) -> tuple[Any, ...] | None:
    cmd = parse_single_command(prompt)
    return None if cmd is None else (cmd.intent, cmd.action, cmd.key, cmd.direction, cmd.numbers, cmd.text, cmd.target)


class ParseTests(unittest.TestCase):
    def test_music_with_the_little_words(self) -> None:
        for prompt, action in (
            ("pause the music", "pause"), ("play the music", "play"), ("Hey Doji, pause my music please", "pause"),
            ("skip this song", "next"), ("play the next song", "next"), ("go to the previous track", None), ("pause the song", "pause"),
        ):
            cmd = parse_single_command(prompt)
            self.assertEqual(cmd.action if cmd and cmd.intent == "music_control" else None, action, prompt)

    def test_one_word_is_too_little_to_skip_a_song(self) -> None:
        for prompt in ("skip", "next", "pause", "play", "more"):
            self.assertIsNone(parse_single_command(prompt), prompt)

    def test_scroll_says_how_far(self) -> None:
        for prompt, pages, where in (
            ("scroll down", 1.0, None), ("scroll up a bit", 0.5, None), ("scroll down a little", 0.5, None), ("scroll down slightly", 0.5, None),
            ("scroll down a lot", 3.0, None), ("scroll down 3 times", 3.0, None), ("scroll down by 2", 2.0, None),
            ("scroll down two pages", 2.0, None), ("scroll down a page", 1.0, None), ("scroll down 99 pages", 10.0, None),
            ("scroll down a bit in firefox", 0.5, "firefox"), ("scroll down in firefox", 1.0, "firefox"), ("page down", 1.0, None),
        ):
            cmd = parse_single_command(prompt)
            self.assertEqual((cmd.intent, cmd.numbers, cmd.target), ("scroll", [pages], where), prompt)
        self.assertEqual(parse_single_command("page up").direction, "up")

    def test_top_and_bottom_of_the_page(self) -> None:
        self.assertEqual(parsed("scroll to the top")[:3], ("press_key", None, "Home"))
        self.assertEqual(parsed("go to the bottom of the page")[:3], ("press_key", None, "End"))
        self.assertEqual(parsed("jump to the bottom in firefox")[6], "firefox")
        self.assertIsNone(parsed("top"))

    def test_typing_into_what_has_the_focus(self) -> None:
        for prompt, text in (
            ("type hello", "hello"), ("type hello world", "hello world"), ('type "see you at 5, ok"', "see you at 5, ok"),
            ("type 'fish and chips, press go'", "fish and chips, press go"),
        ):
            cmd = parse_single_command(prompt)
            self.assertEqual((cmd.intent, cmd.text, cmd.target), ("type_text", text, None), prompt)
        self.assertEqual(parsed("type hello in kitty")[5:], ("hello", "kitty"))

    def test_a_task_that_starts_with_type_is_not_typed(self) -> None:
        for prompt in (
            "type up a report on sales", "type the report", "type my email address", "type a poem about the sea",
            "type hello and press enter", "type hello then send it", "type one two three four five", "type",
        ):
            self.assertIsNone(parsed(prompt), prompt)

    def test_screenshot(self) -> None:
        for prompt in ("take a screenshot", "screenshot", "take screenshot", "grab a screenshot", "capture the screen", "Can you take a screenshot?"):
            self.assertEqual(parsed(prompt)[:2], ("omarchy_action", "screenshot"), prompt)
        for prompt in ("screen", "what is on my screen", "screenshot of this window and send it to ana"):
            self.assertIsNone(parsed(prompt), prompt)

    def test_zoom(self) -> None:
        self.assertEqual([parsed(p)[2] for p in ("zoom in", "zoom out", "reset zoom", "actual size")], ["ctrl+equal", "ctrl+minus", "ctrl+0", "ctrl+0"])

    def test_a_folder_by_name_only_when_it_is_there(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / "Downloads").mkdir()
            with patch("doji_linux.agent.heuristic_planner.Path.home", return_value=Path(home)):
                self.assertEqual(parsed("open the downloads folder")[:2], ("open_file", None))
                self.assertEqual(parse_single_command("open my downloads folder").target, str(Path(home) / "Downloads"))
                self.assertEqual(parse_single_command("show the home folder").target, home)
                self.assertIsNone(parse_single_command("open the pictures folder"))

    def test_again_and_a_little_more(self) -> None:
        for prompt in ("again", "once more", "one more time", "do it again", "Again, please."):
            self.assertEqual(parsed(prompt)[:2], ("repeat", None), prompt)
        for prompt in ("a little more", "a bit more"):
            self.assertEqual(parsed(prompt)[:2], ("repeat", "half"), prompt)


class Silent:
    def play(self, kind: str) -> bool:
        return False


class MovingDesktop(Desktop):
    """The test desktop, noting how far it was told to scroll."""

    def __init__(self) -> None:
        super().__init__()
        self.state.focused = "calc"
        self.cursor = CursorHub(sound_player=Silent())  # type: ignore[arg-type]
        self.takes_text: bool | None = True
        self.scrolled: list[tuple[str, float]] = []
        self.keys: list[str] = []
        self.volumes: list[tuple[str, int]] = []

    def focus_takes_text(self, window_ref: str = "") -> bool | None:  # type: ignore[override]
        return self.takes_text

    def scroll(self, window_ref: str, direction: str = "down", pages: float = 1, *a: Any, **k: Any) -> dict[str, Any]:  # type: ignore[override]
        self.scrolled.append((direction, pages))
        return {"ok": True, "summary": f"Scrolled {direction}."}

    def press_key(self, window_ref: str, key: str, *a: Any, **k: Any) -> dict[str, Any]:  # type: ignore[override]
        self.keys.append(key)
        return {"ok": True, "summary": f"Pressed {key}."}

    def volume_control(self, action: str, amount: int = 5, *a: Any, **k: Any) -> dict[str, Any]:  # type: ignore[override]
        self.volumes.append((action, amount))
        return {"ok": True, "summary": "Volume changed."}


class RunTests(unittest.TestCase):
    def setUp(self) -> None:
        self.desktop = MovingDesktop()
        self.now = 100.0
        self.planner = HeuristicAgentPlanner(self.desktop, clock=lambda: self.now)  # type: ignore[arg-type]

    def test_the_scroll_goes_as_far_as_said(self) -> None:
        for prompt in ("scroll down a bit", "scroll up a lot", "scroll down"):
            self.assertTrue(self.planner.run(prompt)["ok"], prompt)
        self.assertEqual(self.desktop.scrolled, [("down", 0.5), ("up", 3.0), ("down", 1.0)])

    def test_again_repeats_the_scroll_and_a_little_more_half_of_it(self) -> None:
        self.planner.run("scroll down 2 pages")
        self.planner.run("again")
        self.planner.run("a little more")
        self.planner.run("a little more")
        self.assertEqual(self.desktop.scrolled, [("down", 2.0), ("down", 2.0), ("down", 1.0), ("down", 0.5)])

    def test_again_repeats_a_volume_step_and_a_skip(self) -> None:
        self.planner.run("turn the volume up")
        self.planner.run("again")
        self.assertEqual(self.desktop.volumes, [("up", 5), ("up", 5)])
        with patch.object(self.desktop, "music_control", return_value={"ok": True, "summary": "Skipped."}) as music:
            self.planner.run("skip this song")
            self.planner.run("again")
        self.assertEqual([c.args for c in music.call_args_list], [("next",), ("next",)])

    def test_it_forgets_after_fifteen_seconds(self) -> None:
        self.planner.run("scroll down")
        self.now += 16
        result = self.planner.run("again")
        self.assertFalse(result["ok"])
        self.assertEqual(result["summary"], "There is nothing to repeat.")
        self.assertEqual(len(self.desktop.scrolled), 1)

    def test_nothing_to_repeat_at_the_start(self) -> None:
        self.assertEqual(self.planner.run("again")["summary"], "There is nothing to repeat.")

    def test_that_answer_is_not_handed_to_an_agent(self) -> None:
        from tests_linux.test_plan_preview import make_service

        with tempfile.TemporaryDirectory() as tmp:
            service = make_service(Path(tmp), self.desktop)  # its agent raises if it is ever reached
            answer = service.run({"prompt": "again"})
        self.assertEqual((answer["tier"], answer["ok"], answer["summary"]), ("instant", False, "There is nothing to repeat."))
        self.assertNotIn("final", answer)

    def test_only_what_is_harmless_twice_is_repeated(self) -> None:
        self.planner.run("close this window")
        self.assertFalse(self.planner.run("again")["ok"])
        self.planner.run("type hello")
        self.assertFalse(self.planner.run("again")["ok"])
        self.assertEqual(self.desktop.acted().count(("close", "calc")), 1)

    def test_again_means_the_last_thing_done(self) -> None:
        self.planner.run("scroll down")
        with patch.object(self.desktop, "music_control", return_value={"ok": True, "summary": "Paused."}):
            self.planner.run("pause the music")
        self.assertEqual(self.planner.run("again")["summary"], "There is nothing to repeat.")
        self.assertEqual(len(self.desktop.scrolled), 1)

    def test_a_scroll_that_comes_after_is_the_one_repeated(self) -> None:
        self.planner.run("scroll down")
        self.planner.run("scroll up a bit")
        self.planner.run("again")
        self.assertEqual(self.desktop.scrolled[-1], ("up", 0.5))

    def test_typing_without_a_place_needs_proof_that_it_is_a_text_box(self) -> None:
        for says in (False, None):
            self.desktop.takes_text = says
            result = self.planner.run("type hello")
            self.assertEqual((result["ok"], result["summary"]), (False, BLIND_TYPING), says)
            self.assertNotIn("final", result)  # the agent may look at the screen and do it
        self.assertEqual([call for call in self.desktop.acted() if call[0] == "type"], [])

    def test_a_named_window_is_the_users_say(self) -> None:
        self.desktop.takes_text = False
        self.assertTrue(self.planner.run("type hello in calc")["ok"])
        self.assertIn(("type", "hello"), self.desktop.acted())

    def test_type_goes_to_the_focused_window_and_zoom_is_a_key(self) -> None:
        self.assertTrue(self.planner.run("type hello")["ok"])
        self.assertIn(("type", "hello"), self.desktop.acted())
        self.planner.run("zoom in")
        self.planner.run("scroll to the bottom")
        self.assertEqual(self.desktop.keys, ["ctrl+equal", "End"])


class WheelTests(unittest.TestCase):
    def test_half_a_page_is_two_notches(self) -> None:
        calls: list[list[str]] = []

        class Done:
            returncode, stdout, stderr = 0, "", ""

        backend = LinuxInputBackend(
            runner=lambda args, **kw: (calls.append(list(args)) or Done()),  # type: ignore[arg-type,return-value]
            cursor_mover=lambda _x, _y: True,
            cursor_position_provider=lambda: {"x": 200.0, "y": 200.0},
            interaction_mode_provider=lambda: "end_user",
            sleep_fn=lambda _s: None,
        )
        with patch("shutil.which", return_value="/usr/bin/ydotool"):
            for pages, notches in ((0.5, 2), (1, 4), (3, 12)):
                calls.clear()
                ok, _, _ = backend.scroll_at(200.0, 200.0, "down", pages=pages)
                self.assertTrue(ok)
                self.assertEqual(sum(abs(int(c[c.index("-y") + 1])) for c in calls), notches, pages)


class FakeAtspi:
    def __init__(self, answer: bool | None) -> None:
        self.answer = answer
        self.asked = 0

    def focus_takes_text(self, window: dict[str, Any]) -> bool | None:
        self.asked += 1
        return self.answer


class FocusTests(unittest.TestCase):
    def desktop(self, window_class: str, answer: bool | None):
        from doji_linux.desktop_service import DesktopService

        atspi = FakeAtspi(answer)
        desktop = DesktopService(atspi=atspi)  # type: ignore[arg-type]
        desktop.hyprland = type("Hypr", (), {"resolve_window": lambda self, ref: {"windowID": "hypr:x:1:0x1", "bundleID": window_class}})()  # type: ignore[assignment]
        return desktop, atspi

    def test_a_terminal_is_a_place_for_text(self) -> None:
        desktop, atspi = self.desktop("foot", False)
        self.assertTrue(desktop.focus_takes_text(""))
        self.assertEqual(atspi.asked, 0)

    def test_anything_else_has_to_say_so(self) -> None:
        for answer in (True, False, None):
            desktop, _ = self.desktop("microsoft-edge", answer)
            self.assertIs(desktop.focus_takes_text(""), answer)


class OmarchyScreenshotTests(unittest.TestCase):
    def test_the_screenshot_action_starts_omarchy_s_own(self) -> None:
        from doji_linux.desktop_service import DesktopService

        desktop = DesktopService()
        with patch.object(desktop.hyprland, "launch_command") as launch:
            result = desktop.trigger_omarchy_action("screenshot")
        launch.assert_called_once_with("omarchy-capture-screenshot")
        self.assertTrue(result["ok"])


if __name__ == "__main__":
    unittest.main()
