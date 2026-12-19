"""Seeing and using the screen on a Mac: the core's side, with a pretend app at the other end of the line."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from doji_linux import desktop_service, guard, mcp_server, run_gate
from doji_linux.agent.automations import AutomationEngine, AutomationStore
from doji_linux.agent.heuristic_planner import HeuristicAgentPlanner, parse_single_command
from doji_linux.desktop_service import DesktopService
from doji_linux.guard import Guard
from doji_linux.linux import hyprland
from doji_linux.mac import app_line
from doji_linux.mac import windows as mac_windows
from doji_linux.mac.app_line import AppError, AppLine
from doji_linux.mac.elements import MacElements, role
from doji_linux.mac.hands import MacHands, MacTakeover, letters, on_a_mac
from doji_linux.mac.pictures import MacPictures
from doji_linux.mac.windows import MacWindows

from .fake_mac_app import FakeMacApp, window


class Base(unittest.TestCase):
    def setUp(self) -> None:
        for module in (hyprland, desktop_service, guard):
            patcher = patch.object(module, "IS_MAC", True)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(hyprland, "APP_ALIASES", hyprland.MAC_ALIASES)
        patcher.start()
        self.addCleanup(patcher.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.app = FakeMacApp()
        self.addCleanup(self.app.close)
        line = self.app.line
        self.windows = MacWindows(line)
        self.hands = MacHands(line)
        self.hands._sleep = lambda _s: None
        self.desktop = DesktopService(
            hyprland=self.windows, screenshots=MacPictures(line, Path(folder.name)), atspi=MacElements(line), input_backend=self.hands,
            interaction_mode_provider=lambda: "fast",
        )

    def colors(self, shot: dict) -> set[str]:
        with Image.open(shot["image"]["imagePath"]) as picture:
            small = picture.convert("RGB")
            seen = {small.getpixel((x, y)) for x in range(3, small.width, 20) for y in range(3, small.height, 20)}
        return {"red" if r > 90 else "green" if g > 90 else "blue" if b > 90 else "black" for r, g, b in seen}  # type: ignore[misc]


class LineTests(unittest.TestCase):
    def test_without_the_app_it_says_so_at_once(self) -> None:
        with self.assertRaisesRegex(AppError, "Mac app"):
            AppLine(None).ask("windows")

    def test_an_app_that_goes_away_leaves_nobody_waiting(self) -> None:
        app = FakeMacApp()
        app._answer = lambda _a: (app.close(), {})[1]  # type: ignore[method-assign]
        began = time.monotonic()
        with self.assertRaises(AppError):
            app.line.ask("windows", timeout=5)
        self.assertLess(time.monotonic() - began, 2)
        self.assertFalse(app.line.open)

    def test_answers_find_the_one_who_asked(self) -> None:
        app = FakeMacApp()
        self.addCleanup(app.close)
        wrong: list[str] = []

        def ask() -> None:
            for _ in range(30):
                if "x" not in app.line.ask("pointer") or "control" not in app.line.ask("allowed"):
                    wrong.append("mixed up")

        threads = [threading.Thread(target=ask) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(wrong, [])

    def test_what_the_core_starts_doesn_t_get_the_line(self) -> None:
        # Agents run as the core's children. With the line they could use the screen past the gate and the guard.
        code = (
            "import os,socket,subprocess,sys\nfrom doji_linux.mac import app_line\n"
            "app_line.take()\n"
            "print(app_line.line().open, 'DOJI_APP_LINE' in os.environ)\n"
            "print(subprocess.run([sys.executable,'-c','import os,stat\\nprint([f for f in range(0,20) if os.path.exists(\"/dev/fd/%d\"%f) and stat.S_ISSOCK(os.fstat(f).st_mode)])'],"
            "capture_output=True,text=True,close_fds=False).stdout)"
        )
        import socket

        one, other = socket.socketpair()
        with one, other:
            said = subprocess.run(
                [sys.executable, "-c", code], stdin=other, capture_output=True, text=True, env={**os.environ, "DOJI_APP_LINE": "0"}, timeout=20,
                cwd=Path(__file__).parents[1],
            )
        self.assertEqual(said.stdout.split("\n")[:2], ["True False", "[]"], said.stderr)


class WindowTests(Base):
    def test_windows_go_by_the_names_of_their_apps(self) -> None:
        apps = self.desktop.list_apps()
        self.assertEqual([a["name"] for a in apps["runningApps"]], ["Notes", "Bank"])
        self.assertEqual(apps["frontmostApp"]["name"], "Notes")
        self.assertEqual(self.desktop.list_windows("bank")["windows"][0]["title"], "SECRET balance")
        self.app.windows.append(window(3, "Google Chrome", "News", (0, 0, 10, 10), 2))
        self.windows._invalidate_window_cache()
        self.assertEqual(self.windows.resolve_window("chrome")["bundleID"], "Google Chrome")
        self.assertEqual(self.windows.resolve_window("browser")["bundleID"], "Google Chrome")

    def test_an_automation_starts_when_an_app_opens(self) -> None:
        store = AutomationStore(path=self.folder / "automations.json")
        store.create({"prompt": "move it to the left", "trigger": {"type": "window_open", "match": "zoom"}})
        ran: list[str] = []
        engine = AutomationEngine(
            store, runner=lambda p: ran.append(p["prompt"]) or {"ok": True, "summary": "Done."}, tier_predictor=lambda _p: "instant",
            notifier=lambda *_a, **_k: None, every_window=self.desktop.hyprland.every_window,
        )
        self.assertEqual(engine.look_for_windows(), 0)
        self.app.windows.append(window(9, "zoom.us", "Meeting", (0, 25, 300, 300), 2))
        self.assertEqual([engine.look_for_windows(), engine.look_for_windows()], [1, 0])
        engine.drain()
        self.assertEqual(ran, ["move it to the left"])

    def test_moving_and_filling_the_screen_and_back(self) -> None:
        before = self.windows.resolve_window("notes")["frameAppKit"]
        self.desktop.toggle_fullscreen("notes")
        self.assertEqual(self.windows.resolve_window("notes")["frameAppKit"], {"x": 0, "y": 25, "width": 1000, "height": 575})
        self.desktop.toggle_fullscreen("notes")
        self.assertEqual(self.windows.resolve_window("notes")["frameAppKit"], before)

    def test_spaces_can_t_be_switched_and_doji_says_why(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "Spaces"):
            self.desktop.switch_workspace("2")

    def test_what_the_user_says_to_omarchy_works_here_too(self) -> None:
        planner, started = HeuristicAgentPlanner(self.desktop), []
        with patch.object(self.windows, "launch_command", started.append):
            for said, summary in {
                "open spotlight": "Opened Spotlight.", "lock my screen": "Locked the screen.", "take a screenshot": "Started a screenshot. Pick what to capture.",
                "open launcher": "Opened the list of apps.",
            }.items():
                self.assertEqual(planner.run(said)["summary"], summary)
        self.assertEqual(self.app.keys, ["cmd+space", "ctrl+cmd+q"])
        self.assertEqual(started, ["open -a Screenshot", "open -a Launchpad || open -a Apps"])
        for said in ("open theme menu", "omarchy menu"):  # there is no such thing on a Mac
            self.assertNotEqual(getattr(parse_single_command(said), "intent", ""), "omarchy_action", said)
        self.app.allowed["control"] = False
        self.hands._pointer._looked = self.hands._keyboard._looked = (False, float("-inf"))
        self.assertFalse(self.desktop.trigger_omarchy_action("lock")["ok"])  # it must not say that it is locked

    def test_without_permission_files_still_work_and_the_screen_says_why(self) -> None:
        self.app.allowed["control"] = False
        self.assertEqual(self.desktop.list_windows()["windows"], [])
        self.assertIsNone(self.windows.active_window())
        with self.assertRaisesRegex(RuntimeError, "No mouse yet"):
            self.desktop.get_window_state("")
        said = self.desktop.input.click_at(5, 5)
        self.assertEqual((said[0], said[2]), (False, "No mouse yet."))
        self.assertEqual(self.hands.type_text("hi")[2], "No mouse yet.")

    def test_opening_an_app_waits_until_it_is_in_front(self) -> None:
        def opened(args: list[str], **_how: object) -> Mock:
            self.assertEqual(args, ["/usr/bin/open", "-a", "Google Chrome"])
            self.app.windows = [window(3, "Google Chrome", "News", (0, 0, 10, 10), 0), *({**w, "focused": False, "focusHistoryID": 5} for w in self.app.windows)]
            return Mock(returncode=0)

        with patch.object(mac_windows.subprocess, "run", side_effect=opened):
            said = self.desktop.open_app("chrome")
        self.assertEqual([w["title"] for w in said["windows"]], ["News"])
        self.assertTrue(said["launched"])
        with patch.object(mac_windows.subprocess, "run", return_value=Mock(returncode=1)), self.assertRaisesRegex(ValueError, "No app on this Mac"):
            self.desktop.open_app("nonsense")


class PictureTests(Base):
    def test_a_window_in_front_comes_with_its_menus_and_a_covered_one_alone(self) -> None:
        self.assertEqual(self.colors(self.desktop.get_window_state("notes")["screenshot"]), {"green"})
        self.assertEqual(self.app.did("picture")[-1]["window"], 0)
        self.assertEqual(self.colors(self.desktop.get_window_state("bank")["screenshot"]), {"red"})
        self.assertEqual(self.app.did("picture")[-1]["window"], 2)

    def test_a_click_lands_where_the_picture_shows_it(self) -> None:
        self.app.windows[0].update(at=[100, 50], size=[3200, 1600])  # the picture is half as big
        shot = self.desktop.get_window_state("notes")["screenshot"]["image"]
        self.assertEqual((shot["pixelWidth"], shot["pixelHeight"]), (1600, 800))
        self.desktop.click("notes", x=200, y=100)
        self.assertEqual((self.app.at["x"], self.app.at["y"]), (500, 250))

    def test_the_whole_screen_in_points(self) -> None:
        shot = self.desktop.screenshot_screen()["screenshot"]
        self.assertEqual((shot["image"]["pixelWidth"], shot["image"]["pixelHeight"]), (1000, 600))
        self.assertEqual(self.colors(shot), {"green", "red", "blue"})

    def test_no_permission_for_pictures_is_said(self) -> None:
        self.app.allowed["pictures"] = False
        self.assertIn("No pictures yet", self.desktop.screenshot_screen()["summary"])


class HandTests(Base):
    def test_control_means_command_where_it_does_the_same(self) -> None:
        for held, key, terminal, now in [
            (["ctrl"], "c", False, ["cmd"]), (["ctrl", "shift"], "t", False, ["cmd", "shift"]), (["cmd"], "c", True, ["cmd"]), (["ctrl"], "c", True, ["ctrl"]),
            (["ctrl", "shift"], "v", True, ["cmd"]), (["ctrl"], "Tab", False, ["ctrl"]), (["ctrl"], "Left", False, ["ctrl"]), (["ctrl", "cmd"], "q", False, ["ctrl", "cmd"]),
            (["alt"], "e", False, ["alt"]),
        ]:
            self.assertEqual(on_a_mac(held, key, terminal), now, (held, key, terminal))
        for spec in ("ctrl+l", "Command+Shift+P", "super+c", "Return", "option+left"):
            self.assertTrue(self.hands.press_key(spec)[0])
        self.assertEqual(self.app.keys, ["cmd+l", "cmd+shift+P", "cmd+c", "Return", "alt+Left"])

    def test_one_letter_stays_one_key_press(self) -> None:
        for text in ("e\u0301a", "\U0001f1f5\U0001f1ed!", "\U0001f469\u200d\U0001f4bb", "\U0001f44d\U0001f3fd", "plain"):
            self.assertEqual("".join(letters(text)), text)
        self.assertEqual([len(list(letters(t))) for t in ("e\u0301a", "\U0001f1f5\U0001f1ed!", "\U0001f469\u200d\U0001f4bb", "\U0001f44d\U0001f3fd")], [2, 2, 1, 1])
        self.assertTrue(self.hands.type_text("Magandang umaga 👩‍💻")[0])
        self.assertEqual(self.app.typed, "Magandang umaga 👩‍💻")

    def test_words_go_in_whole_where_macos_would_correct_them(self) -> None:
        self.app.corrects = True
        self.assertTrue(self.hands.type_text("  Magandang umaga,  Ana ")[0])
        self.assertEqual([d["text"] for d in self.app.did("insert")], ["  Magandang ", "umaga,  ", "Ana "])
        self.assertEqual(self.app.typed, "")

    def test_stop_ends_typing_halfway(self) -> None:
        left = iter([True] * 5)
        self.hands.keep_going = lambda: next(left, False)
        self.assertFalse(self.hands.type_text("a long sentence")[0])
        self.assertEqual(self.app.typed, "a lo")

    def test_several_lines_are_pasted_and_the_clipboard_comes_back(self) -> None:
        self.assertTrue(self.desktop.type_text("notes", "one\ntwo")["ok"])
        self.assertEqual([d["do"] for d in self.app.done if "lipboard" in d["do"] or d["do"] in ("copy", "key")], ["keepClipboard", "copy", "key", "returnClipboard"])
        self.assertEqual(self.app.keys, ["cmd+v"])

    def test_a_button_is_let_go_after_a_drag(self) -> None:
        self.assertTrue(self.hands.drag_pointer(10, 10, 90, 90)[0])
        order = [d["do"] for d in self.app.done if d["do"] in ("down", "up")]
        self.assertEqual(order, ["down", "up"])

    def test_the_play_key_only_when_it_does_what_was_asked(self) -> None:
        self.assertEqual(self.hands.music_control("pause")["summary"], "Nothing is playing.")
        self.assertEqual(self.app.did("media"), [])
        self.app.playing = True
        self.hands.music_control("pause")
        self.hands.music_control("next")
        self.assertEqual([d["key"] for d in self.app.did("media")], ["XF86AudioPlay", "XF86AudioNext"])

    def test_the_user_s_hands_and_escape_twice(self) -> None:
        seen: list[str] = []
        said = threading.Event()
        watcher = MacTakeover(self.app.line, seen.append, lambda: (watcher.stop(), said.set()))  # stopping asks the app something too
        watcher.start()
        self.app.touch("click")
        self.app.touch("stop")
        self.assertTrue(said.wait(1.5))
        self.assertEqual(seen, ["click"])
        self.assertEqual([d["on"] for d in self.app.did("watch")], [True, False])


class WithTheUserTests(Base):
    """Guides and games: the app shows where something is, and says what the user's hands do."""

    def setUp(self) -> None:
        super().setUp()
        for module, name, value in ((run_gate, "STEP_REST", {"click": 0.05}), (run_gate, "TURN_REST", {"click": 0.05}), (desktop_service, "TURN_SETTLE_SECONDS", 0.02)):
            patcher = patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.gate = self.desktop.gate
        MacTakeover(self.app.line, self.gate.user_input, self.gate.stop).start()
        self.shown: list[dict] = []
        emit = self.desktop.cursor.emit
        self.desktop.cursor.emit = lambda kind, **fields: (self.shown.append({"type": kind, **fields}), emit(kind, **fields))[1]  # type: ignore[method-assign]

    def user(self, *touches: str, first=lambda: None) -> None:
        def act() -> None:
            while not self.gate.showing:
                time.sleep(0.005)
            first()
            for kind in touches:
                self.app.touch(kind)

        threading.Thread(target=act, daemon=True).start()

    def test_a_guide_points_in_points_and_waits_for_the_click(self) -> None:
        self.app.windows[0].update(at=[100, 50], size=[3200, 1600])  # the picture is half as big
        with self.gate.run("how do I save this?", can_look=True):
            self.desktop.get_window_state("notes")
            self.user("mouse", "click", "release")
            answer = self.desktop.point_at("Click Save", window_ref="notes", x=200, y=100, width=40, height=20)
        self.assertEqual((answer["ok"], answer["user"]), (True, "done"))
        shown = [e for e in self.shown if e["type"].startswith("point")]
        self.assertEqual([e["type"] for e in shown], ["point", "point_end"])
        self.assertEqual(shown[0]["frame"], {"x": 460, "y": 230, "width": 80, "height": 40})
        self.assertEqual(self.app.did("down") + self.app.did("press"), [])  # only the user acts

    def test_a_game_goes_on_when_the_user_has_moved(self) -> None:
        def move() -> None:
            self.app.COLORS = {1: (250, 250, 250), 2: (200, 0, 0)}

        with self.gate.run("play chess with me", can_look=True) as run:
            self.desktop.get_window_state("notes")
            self.user("click", "release", "mouse", "click", "release", first=move)
            answer = self.desktop.your_turn("Your turn", window_ref="notes", x=150, y=150, width=200, height=200)
            self.assertTrue(run.sharing)
            self.assertFalse(self.gate.paused)
        self.assertEqual((answer["ok"], answer["user"]), (True, "done"))


class ElementTests(Base):
    def test_names_the_guard_and_the_agents_know(self) -> None:
        self.assertEqual(role({"role": "AXButton"}), "push button")
        self.assertEqual(role({"role": "AXTextField", "subrole": "AXSecureTextField"}), "password text")
        self.assertEqual(role({"role": "AXTimeline"}), "timeline")
        self.app.nodes = [
            {"role": "AXWindow", "name": "Groceries", "flags": [], "actions": [], "box": [0, 25, 600, 500]},
            {"role": "AXButton", "name": "Send", "flags": ["enabled", "actionable"], "actions": ["AXPress"], "box": [500, 480, 60, 30]},
            {"role": "AXTextField", "name": "To", "value": "Ana", "length": 3, "flags": ["focused", "editable"], "actions": [], "box": [10, 60, 200, 20]},
        ]
        state = self.desktop.get_window_state("notes")
        self.assertEqual(state["tree"]["renderedText"].split("\n"), ["[0] frame: Groceries", "[1] push button: Send", "[2] entry: To = Ana"])
        self.assertEqual(state["focusedElement"]["index"], 2)
        self.desktop.click("notes", element_index=1)
        self.assertEqual(self.app.did("press")[0] | {"id": 0}, {"id": 0, "do": "press", "window": 1, "index": 1, "action": ""})

    def test_the_guard_sees_buttons_passwords_and_logging_out(self) -> None:
        judge = Guard(self.desktop, self.desktop.gate)
        self.app.element = {"role": "AXButton", "subrole": "", "name": "Send"}
        self.assertEqual(judge._judge_press("click", {"window_ref": "notes", "x": 5, "y": 5}).about, "send")
        self.app.focused = {"role": "AXTextField", "subrole": "AXSecureTextField", "name": "Password"}
        self.assertEqual(judge._judge_typing("type_text", {"window_ref": "notes", "text": "hunter2"}).kind, "hand_over")
        self.assertEqual(judge._judge_key({"bundleID": "Finder", "title": "x"}, "cmd+shift+delete").about, "delete")
        self.assertEqual(judge._judge_key({"bundleID": "Notes", "title": "x"}, "command+shift+q").about, "power")
        self.assertEqual(judge._judge_key({"bundleID": "Mail", "title": "x"}, "cmd+shift+d").about, "send")
        self.assertEqual(judge._judge_return({"bundleID": "Messages", "title": "Ana"}, "").about, "send")
        self.assertIsNone(judge._judge_key({"bundleID": "Notes", "title": "x"}, "cmd+c"))
        self.app.menus = ["askpass SecurityAgent"]
        self.windows._invalidate_window_cache()
        self.app.focused = {}
        self.assertEqual(judge._judge_typing("type_text", {"window_ref": "notes", "text": "hunter2"}).kind, "hand_over")


class PrivateTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.desktop.privacy.setting = lambda: "Notes"

    def test_nothing_of_another_app_gets_out(self) -> None:
        said = repr([self.desktop.list_apps(), self.desktop.list_windows(), self.desktop.observe_desktop(), self.desktop.get_clipboard()])
        self.assertNotIn("SECRET", said)
        with self.assertRaises(KeyError):
            self.desktop.get_window_state("bank")
        self.assertNotIn("red", self.colors(self.desktop.screenshot_screen()["screenshot"]))
        self.assertEqual({p["window"] for p in self.app.did("picture")}, {1}, "a picture of the screen itself was taken")

    def test_clicks_only_where_the_app_is_in_front(self) -> None:
        refuses = self.desktop.privacy.refuses
        everywhere = {"coordinate_space": "screen"}
        self.assertEqual(refuses("click", {**everywhere, "x": 500, "y": 100}), "")  # on both, and the notes are on top
        self.assertIn("Another window", refuses("click", {**everywhere, "x": 900, "y": 100}))
        self.app._answer({"do": "focus", "window": 2})  # now the bank is in front
        self.windows._invalidate_window_cache()
        self.assertIn("Another window", refuses("click", {**everywhere, "x": 500, "y": 100}))
        self.assertEqual(refuses("click", {"window_ref": "notes", "x": 450, "y": 100}), "")  # it is brought to the front first
        self.assertIn("in front", refuses("type_text", {"window_ref": ""}))


class ToolTests(unittest.TestCase):
    def test_an_agent_on_a_mac_hears_nothing_of_omarchy(self) -> None:
        with patch.object(mcp_server, "IS_MAC", True):
            tools = mcp_server.tools_here()
        self.assertNotRegex(repr(tools), r"Omarchy|Hyprland|AT-SPI")
        self.assertNotIn("switch_workspace", [t["name"] for t in tools])
        self.assertGreater(len(tools), 30)


if __name__ == "__main__":
    unittest.main()
