"""Private mode: nothing of another app's windows reaches a model, and no step lands in them."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from unittest.mock import patch

from PIL import Image

from doji_linux.agent.automations import AutomationStore
from doji_linux.agent.heuristic_planner import parse_single_command
from doji_linux.agent.screen_hands import ScreenHands
from doji_linux.agent.skill_memory import SkillMemory
from doji_linux.branding import OPEN_COMMAND
from doji_linux.config import SettingsStore
from doji_linux.desktop_service import DesktopService
from doji_linux.linux.atspi import AtspiBackend
from doji_linux.linux.hyprland import HyprlandBackend
from doji_linux.linux.input_backend import LinuxInputBackend
from doji_linux.linux.screenshot import ScreenshotService
from doji_linux.private_mode import agent_environment
from doji_linux.server import DojiRuntime
from doji_linux.shell_commands import inspect

NOTES, BANK = "org.notes", "com.bank"
GREEN, RED = (0, 200, 0), (200, 0, 0)
COLORS = {"notes-1": GREEN, "bank-1": RED}


def window(address: str, app: str, title: str, x: int, y: int, w: int, h: int, **more: Any) -> dict[str, Any]:
    return {
        "address": address, "class": app, "initialClass": app, "title": title, "pid": 100 + len(title), "mapped": True, "hidden": False,
        "visible": True, "at": [x, y], "size": [w, h], "workspace": {"id": 1, "name": "1"}, "floating": False, "fullscreen": 0, "monitor": 0,
        "focusHistoryID": 0, "stableId": address, **more,
    }


class Computer:
    """hyprctl and grim for two apps side by side: green notes, and a red bank nobody may see."""

    def __init__(self) -> None:
        self.notes = window("notes-1", NOTES, "Shopping list", 0, 0, 800, 800)
        self.bank = window("bank-1", BANK, "SECRET balance 12,34", 800, 0, 800, 800, focusHistoryID=1)
        self.focused = self.notes
        self.menu = False
        self.alone_works = True
        self.ran: list[list[str]] = []

    def __call__(self, args: list[str], timeout: float = 2.5) -> subprocess.CompletedProcess:
        self.ran.append(args)
        if args[0] == "grim":
            return self.grim(args)
        if args[1] == "dispatch":
            for one in (self.notes, self.bank):
                if "focus" in args[2] and one["address"] in args[2]:
                    self.focused = one
            return subprocess.CompletedProcess(args, 0, "ok", "")
        answers: dict[str, Any] = {
            "clients": [self.notes, self.bank], "activewindow": self.focused, "cursorpos": {"x": 1000, "y": 100},
            "monitors": [{"id": 0, "name": "DP-1", "x": 0, "y": 0, "width": 1600, "height": 800, "scale": 1.0, "focused": True}],
            "layers": {"DP-1": {"levels": {"3": [{"namespace": "omarchy-menu"}]}}} if self.menu else {},
        }
        return subprocess.CompletedProcess(args, 0, json.dumps(answers.get(args[1], [])), "")

    def grim(self, args: list[str]) -> subprocess.CompletedProcess:
        if "-T" in args:
            if not self.alone_works:
                return subprocess.CompletedProcess(args, 1, "", "cannot find toplevel")
            picture = Image.new("RGB", (800, 800), COLORS[args[args.index("-T") + 1]])
        else:
            picture = Image.new("RGB", (800, 800), RED)  # the screen itself: everything is on it
        picture.save(args[-1])
        return subprocess.CompletedProcess(args, 0, "", "")


class Keys(LinuxInputBackend):
    """Writes down what would be typed and clicked."""

    def __init__(self) -> None:
        super().__init__(runner=lambda args, **_: subprocess.CompletedProcess(args, 0, "", ""), sleep_fn=lambda _s: None)
        self.did: list[tuple[Any, ...]] = []

    def get_clipboard(self, max_chars: int = 20000, primary: bool = False) -> tuple[bool, str, str]:
        return True, "SECRET copied", "ok"

    def type_text(self, text: str, press_return: bool = True) -> tuple[bool, str, str]:
        self.did.append(("type", text))
        return True, "fake", "Typed."

    def press_key(self, key: str) -> tuple[bool, str, str]:
        self.did.append(("key", key))
        return True, "fake", "Pressed."

    def click_at(self, x: float, y: float, click_count: int = 1, mouse_button: str = "left") -> tuple[bool, str, str]:
        self.did.append(("click", x, y))
        return True, "fake", "Clicked."

    def scroll_at(self, x: float, y: float, direction: str = "down", pages: float = 1) -> tuple[bool, str, str]:
        self.did.append(("scroll", x, y))
        return True, "fake", "Scrolled."

    def drag_pointer(self, sx: float, sy: float, ex: float, ey: float, **_: Any) -> tuple[bool, str, str]:
        self.did.append(("drag", sx, sy, ex, ey))
        return True, "fake", "Dragged."

    def mouse_down(self, x: float | None = None, y: float | None = None, mouse_button: str = "left") -> tuple[bool, str, str]:
        self.did.append(("down", x, y))
        return True, "fake", "Down."


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.computer, self.keys = Computer(), Keys()
        atspi = AtspiBackend()
        atspi.is_available = lambda: False  # type: ignore[method-assign]
        self.desktop = DesktopService(
            hyprland=HyprlandBackend(runner=self.computer), screenshots=ScreenshotService(out_dir=self.dir / "shots", runner=self.computer),
            atspi=atspi, input_backend=self.keys,
        )
        self.settings = SettingsStore(self.dir / "settings.json")
        with patch("doji_linux.agent.service.SkillMemory", lambda: SkillMemory(path=self.dir / "skills.json")):
            self.runtime = DojiRuntime(
                port=0, settings_store=self.settings, desktop_service=self.desktop, manifest_path=self.dir / "manifest.json",
                automation_store=AutomationStore(path=self.dir / "automations.json"),
            )
        self.agent = self.runtime.agent
        which = patch("doji_linux.linux.screenshot.shutil.which", side_effect=lambda name: "/usr/bin/grim" if name == "grim" else None)
        which.start()
        self.addCleanup(which.stop)

    def share(self, app: str = NOTES) -> None:
        self.agent.update_settings({"privateApp": app})

    def colors(self, path: str) -> set[str]:
        """The colors in a picture, by name; JPEG changes them a little."""
        with Image.open(path) as picture:
            small = picture.convert("RGB")
            seen = {small.getpixel((x, y)) for x in range(4, small.width, 16) for y in range(4, small.height, 16)}
        return {"red" if r > 60 else "green" if g > 60 else "black" for r, g, _b in seen}  # type: ignore[misc]


class SeeingTests(Base):
    def test_without_it_everything_is_there(self) -> None:
        self.assertEqual(len(self.desktop.list_windows()["windows"]), 2)
        self.assertIn("SECRET", self.desktop.get_clipboard()["text"])

    def test_no_answer_to_an_agent_tells_of_another_app(self) -> None:
        self.share()
        base = self.runtime.start(write_manifest=False)
        self.addCleanup(self.runtime.stop)
        for focused in (self.computer.notes, self.computer.bank):
            self.computer.focused = focused
            for route, body in (
                ("list_apps", {}), ("list_windows", {}), ("list_windows", {"app": "bank"}), ("list_windows", {"app": "SECRET"}),
                ("observe_desktop", {}), ("observe_desktop", {"selectedWindow": "SECRET"}),
                ("get_window_state", {"window": ""}), ("get_window_state", {"window": "SECRET"}), ("get_window_state", {"window": "bank-1"}),
                ("get_window_state", {"window": "notes"}), ("highlight_window", {"window": "SECRET"}), ("get_clipboard", {}),
                ("screenshot_screen", {}), ("close_window", {"window": "SECRET"}), ("click", {"window": "SECRET", "x": 5, "y": 5}),
                ("type_text", {"window": "SECRET", "text": "hi"}), ("fetch_window", {"window": "SECRET"}), ("open_app", {"app": "bank"}),
                ("agent/context", {}),
            ):
                request = urllib.request.Request(f"{base}/v1/{route}", json.dumps(body).encode(), {"Content-Type": "application/json", **self.runtime.auth_headers})
                try:
                    with urllib.request.urlopen(request, timeout=5) as reply:
                        said = reply.read().decode()
                except urllib.error.HTTPError as exc:
                    said = exc.read().decode()
                with self.subTest(route=route, body=body, focused=focused["class"]):
                    for word in ("balance", "12,34", "copied", "com.bank\"", "com.bank:"):
                        self.assertNotIn(word, said)
        for picture in (self.dir / "shots").glob("*.jpg"):
            self.assertNotIn("red", self.colors(str(picture)), picture.name)
        self.assertGreater(len(list((self.dir / "shots").glob("*.jpg"))), 2)

    def test_a_picture_of_the_screen_is_black_around_the_app(self) -> None:
        self.share()
        self.computer.bank.update(at=[400, 0], floating=True)  # on top of the notes
        shot = self.desktop.screenshot_screen()["screenshot"]
        self.assertEqual(self.colors(shot["image"]["imagePath"]), {"green", "black"})
        self.assertFalse([a for a in self.computer.ran if a[0] == "grim" and "-g" in a], "a picture of the screen itself was taken")
        with Image.open(shot["image"]["imagePath"]) as picture:
            self.assertEqual(picture.size, (1600, 800))
            self.assertGreater(picture.getpixel((700, 400))[1], 150)  # type: ignore[index]
            self.assertLess(max(picture.getpixel((1000, 400))), 20)  # type: ignore[type-var]

    def test_a_window_that_cannot_be_pictured_stays_black(self) -> None:
        self.share()
        self.computer.alone_works = False
        state = self.desktop.get_window_state("notes")
        self.assertEqual(self.colors(state["screenshot"]["image"]["imagePath"]), {"black"})

    def test_the_fast_engine_is_told_what_it_cannot_see(self) -> None:
        self.share()
        self.computer.focused = self.computer.bank
        seen = ScreenHands(self.desktop, "c", sleep=lambda _s: None).look()
        self.assertNotIn("SECRET", seen.text)
        self.assertNotIn("bank", seen.text)
        self.assertIn("Another window is in front", seen.text)
        self.assertEqual(self.colors(seen.view.path if seen.view else ""), {"green", "black"})
        self.share("gone.app")
        self.assertIn("isn't open", ScreenHands(self.desktop, "c", sleep=lambda _s: None).look().text)

    def test_asking_about_the_window_in_front(self) -> None:
        before = self.agent.screen.capture()
        self.assertIn("SECRET", before["selection"])
        self.share()
        self.assertIsNone(self.agent.screen.get(before["id"]), "a picture from before private mode was kept")
        self.computer.focused = self.computer.bank
        hidden = self.agent.screen.capture()
        self.assertIsNone(hidden["window"])
        self.assertEqual((hidden["selection"], hidden["screenText"], hidden["screenshotPath"]), ("", "", None))
        self.computer.focused = self.computer.notes
        self.assertEqual(self.agent.screen.capture()["window"]["title"], "Shopping list")

    def test_turning_it_on_throws_old_pictures_away(self) -> None:
        self.desktop.screenshot_screen()
        self.assertTrue(list((self.dir / "shots").glob("doji-*")))
        with patch.object(self.agent._coding, "reset_sessions") as fresh:
            self.share()
            self.share()
            self.assertEqual(fresh.call_count, 1)
        self.assertFalse(list((self.dir / "shots").glob("doji-*")))


class PromptTests(Base):
    """What a coding agent or a model behind an address gets with the request."""

    def prompt_for(self, request: str, **payload: Any) -> str:
        sent: list[str] = []

        def answer(_prompt: str, settings: Any, selected: Any, _cursor: Any, _delta: Any) -> dict[str, Any]:
            sent.append(self.agent._coding.build_context_prompt(request, selected, settings, tier="task")[0])
            return {"ok": True, "status": "completed", "summary": "Done.", "steps": []}

        with patch.object(self.agent._coding, "_run", side_effect=answer):
            self.agent.run({"prompt": request, **payload})
        self.assertEqual(len(sent), 1)
        return sent[0]

    def test_the_snapshot_has_only_the_shared_app(self) -> None:
        self.computer.focused = self.computer.bank
        self.assertIn("SECRET", self.prompt_for("tidy up my notes by topic"))
        self.share()
        said = self.prompt_for("tidy up my notes by topic", selectedWindow="SECRET")
        self.assertIn("Private mode is on", said)
        self.assertNotIn("SECRET", said)
        self.assertNotIn("bank", said.lower())

    def test_it_holds_before_a_run_is_marked_as_an_agents(self) -> None:
        self.share()
        with self.desktop.gate.run("tidy up"), self.desktop.privacy.for_model():
            self.assertEqual(len(self.desktop.list_windows()["windows"]), 1)

    def test_an_agents_shell_cannot_reach_the_screen(self) -> None:
        with patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "DISPLAY": ":0", "HYPRLAND_INSTANCE_SIGNATURE": "abc", "HOME": "/home/x"}):
            self.assertEqual(agent_environment(False)["WAYLAND_DISPLAY"], "wayland-1")
            env = agent_environment(True)
        self.assertNotIn("DISPLAY", env)
        self.assertNotIn("wayland-1", env.values())
        self.assertNotIn("abc", env.values())
        self.assertEqual(env["HOME"], "/home/x")

    def test_an_agent_cannot_turn_it_off(self) -> None:
        for route in ("settings", "run", "ask"):
            danger = inspect(f"curl -X POST http://127.0.0.1:4747/v1/agent/{route} -d '{{}}'")
            self.assertEqual(danger.kind if danger else "", "doji", route)


class ActingTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.share()

    def refused(self, result: dict[str, Any]) -> None:
        self.assertFalse(result["ok"])
        self.assertTrue(result["blocked"])
        self.assertIn("Private mode is on", result["summary"])
        self.assertEqual(self.keys.did, [])

    def test_in_the_shared_app_everything_works(self) -> None:
        self.assertTrue(self.desktop.type_text("", "milk")["ok"])
        self.assertTrue(self.desktop.click("", x=100, y=100, coordinate_space="screen")["ok"])
        self.assertTrue(self.desktop.click("notes", x=50, y=60)["ok"])
        self.assertTrue(self.desktop.scroll("", x=300, y=300)["ok"])
        self.assertEqual([d[0] for d in self.keys.did], ["type", "click", "click", "scroll"])

    def test_the_keyboard_does_not_reach_another_app(self) -> None:
        self.computer.focused = self.computer.bank
        self.refused(self.desktop.type_text("", "milk"))
        self.refused(self.desktop.press_key("", "Return"))
        self.refused(self.desktop.clear_and_type("", "milk"))
        self.refused(self.desktop.type_text("SECRET", "milk"))
        self.refused(self.desktop.type_in_terminal("ls"))
        self.assertTrue(self.desktop.type_text("notes", "milk")["ok"])  # brings it to the front first
        self.assertIs(self.computer.focused, self.computer.notes)

    def test_the_mouse_does_not_reach_another_app(self) -> None:
        self.refused(self.desktop.click("", x=1000, y=100, coordinate_space="screen"))
        self.refused(self.desktop.scroll("", x=1000, y=100))
        self.refused(self.desktop.pointer_drag("", from_x=100, from_y=100, to_x=1000, to_y=100))
        self.refused(self.desktop.mouse_down())  # where the pointer is now
        self.computer.bank.update(at=[400, 0], floating=True)
        self.refused(self.desktop.click("", x=500, y=100, coordinate_space="screen"))
        self.refused(self.desktop.click("notes", x=500, y=100))
        self.assertTrue(self.desktop.click("notes", x=100, y=100)["ok"])

    def test_what_is_in_front(self) -> None:
        lands = lambda: self.desktop.privacy._lands_in_app(500, 100, None)  # noqa: E731
        bank, notes = self.computer.bank, self.computer.notes
        bank.update(at=[400, 0])
        self.assertFalse(lands(), "two tiled windows at one place: Doji can't tell")
        notes["floating"] = True
        self.assertTrue(lands())
        bank["floating"] = True
        self.assertFalse(lands())
        bank.update(floating=False, workspace={"id": -98, "name": "special:scratch"})
        self.assertFalse(lands())
        bank["visible"] = False
        self.assertTrue(lands())

    def test_a_menu_is_hidden_so_only_escape_goes_there(self) -> None:
        self.computer.menu = True
        self.refused(self.desktop.type_text("", "milk"))
        self.refused(self.desktop.click("", x=100, y=100, coordinate_space="screen"))
        self.assertTrue(self.desktop.press_key("", "Escape")["ok"])

    def test_only_the_shared_app_is_opened(self) -> None:
        self.refused(self.desktop.open_app("bank"))
        self.refused(self.desktop.open_app(""))
        self.assertTrue(self.desktop.open_app("org.notes")["ok"])

    def test_a_page_opens_where_the_agent_cannot_see_it(self) -> None:
        with patch.object(self.desktop.hyprland, "launch_command") as launched:
            opened = self.desktop.open_url("github.com")
        self.assertEqual(launched.call_args.args, (f"{OPEN_COMMAND} https://github.com",))
        self.assertIn("You can't see it", opened["summary"])
        self.assertEqual(self.keys.did, [])

    def test_built_in_commands_still_reach_every_window(self) -> None:
        done = self.agent.run({"prompt": "go to bank"})
        with self.desktop.gate.run("close the bank"):
            self.assertEqual(len(self.desktop.list_windows()["windows"]), 2)
            self.assertTrue(self.desktop.close_window("bank")["ok"])
        self.assertNotIn("Private mode", done["summary"])


class CommandTests(Base):
    def test_words(self) -> None:
        for said, action, target in (
            ("private mode", "on", "this"), ("Hey Doji, turn on private mode please", "on", "this"), ("only look at this app", "on", "this"),
            ("share only this window", "on", "this"), ("private mode for Firefox", "on", "firefox"), ("share only firefox", "on", "firefox"),
            ("turn off private mode", "off", None), ("private mode off", "off", None), ("show everything again", "off", None),
        ):
            command = parse_single_command(said)
            self.assertIsNotNone(command, said)
            assert command is not None
            self.assertEqual((command.intent, command.action, command.target), ("private_mode", action, target), said)
        for said in ("what is private mode", "open a private window", "only look at the second paragraph", "share this with ana"):
            command = parse_single_command(said)
            self.assertNotEqual(command.intent if command else "", "private_mode", said)

    def test_on_and_off(self) -> None:
        with patch.object(self.agent, "_run_coding", side_effect=AssertionError("the agent was asked")):
            on = self.agent.run({"prompt": "private mode"})
            self.assertEqual((on["ok"], self.settings.get().privateApp), (True, NOTES), on["summary"])
            self.assertIn("only sees", on["summary"])
            self.assertTrue(self.agent.run({"prompt": "private mode for bank"})["ok"])
            self.assertEqual(self.settings.get().privateApp, BANK)
            self.assertTrue(self.agent.run({"prompt": "turn off private mode"})["ok"])
            self.assertEqual(self.settings.get().privateApp, "")
            nothing = self.agent.run({"prompt": "share only gimp"})
            self.assertFalse(nothing["ok"])
            self.assertIn("Open the app first", nothing["summary"])
            self.assertEqual(self.settings.get().privateApp, "")

    def test_the_settings_list_the_open_apps(self) -> None:
        apps = {a["value"] for a in self.runtime.settings_payload()["openApps"]}
        self.assertEqual(apps, {NOTES, BANK})
        self.share("gone.app")
        self.assertIn("gone.app", {a["value"] for a in self.runtime.settings_payload()["openApps"]})


class TextTests(unittest.TestCase):
    """One program can have windows of several apps: a browser and its web apps."""

    class Node:
        def __init__(self, name: str, *children: Any) -> None:
            self.name, self.children = name, children

        def get_name(self) -> str:
            return self.name

        def get_child_count(self) -> int:
            return len(self.children)

        def get_child_at_index(self, i: int) -> Any:
            return self.children[i]

    def test_no_guess_about_which_window_the_text_is_from(self) -> None:
        find = AtspiBackend._find_window_in_app
        bank, news = self.Node("SECRET bank"), self.Node("News")
        self.assertIs(find(self.Node("browser", bank, news), "gone"), bank)  # fine when everything is shared
        self.assertIsNone(find(self.Node("browser", bank, news), "gone", sure=True))
        self.assertIs(find(self.Node("browser", bank, news), "news", sure=True), news)
        self.assertIsNone(find(self.Node("browser", self.Node("News"), news), "news", sure=True))
        self.assertIs(find(self.Node("notes", news), "another title", sure=True), news)


if __name__ == "__main__":
    unittest.main()
