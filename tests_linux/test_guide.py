"""Guides: Doji shows where things are, waits for the user to do each step, and can't do any of it itself."""

from __future__ import annotations

import json
import threading
import time
import unittest
import urllib.request
from typing import Any, Callable
from unittest.mock import patch

from doji_linux import desktop_service, run_gate
from doji_linux.action_log import INSTRUMENTED
from doji_linux.agent.classifier import asks_to_be_shown, classify_tier
from doji_linux.agent.fast_engine import FastEngine
from doji_linux.agent.screen_hands import ACTIONS, ScreenHands
from doji_linux.agent.yes_no import says_next
from doji_linux.config import DojiSettings
from doji_linux.run_gate import DONE, ENDED, GUIDE_ONLY, LATE, NEXT, NOBODY, WAITING, RunGate
from tests_linux.fake_codex import FakeCodex
from tests_linux.test_private_mode import Base as Desktop

QUICK = {"click": 0.05, "wheel": 0.05, "keyboard": 0.05}
POINT = {"do": "point", "x": 100, "y": 200, "width": 80, "height": 40, "text": "Click Save"}


def until(true: Callable[[], Any], seconds: float = 3.0) -> bool:
    deadline = time.monotonic() + seconds
    while not true():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.005)
    return True


class WhichRequestsTests(unittest.TestCase):
    def test_how_and_where_on_the_screen(self) -> None:
        for prompt in (
            "Show me how to mute a tab", "where is the settings button?", "Where's the save button?", "how do I turn on dark mode in Firefox",
            "how do i change my password on this page", "point at the save button", "guide me through exporting this as a PDF",
            "Hey Doji, can you show me where the menu is?", "now show me how to add a filter", "teach me how to crop",
            "paano mag-install ng extension dito", "saan yung settings", "Ituro mo sa akin kung paano mag-crop",
            "ipakita mo kung saan ang save button", "nasaan ang download button", "turuan mo ako mag-edit ng video",
        ):
            self.assertTrue(asks_to_be_shown(prompt), prompt)
            self.assertEqual(classify_tier(prompt), "quick", prompt)

    def test_everything_else_is_done_or_answered_as_before(self) -> None:
        for prompt in (
            "open firefox", "show me the weather", "show me the settings", "where is Paris", "how do I get to Cebu from Manila", "how do I cook rice",
            "where is my report.pdf", "where is the config file", "how to rebase a git branch", "how are you", "teach me Spanish",
            "ipakita mo ang downloads folder", "click the save button", "go to settings", "",
        ):
            self.assertFalse(asks_to_be_shown(prompt), prompt)

    def test_the_words_for_the_next_step(self) -> None:
        for words in ("next", "Next please", "done", "ok", "skip it", "tapos na", "susunod", "continue"):
            self.assertTrue(says_next(words), words)
        for words in ("next song", "what is this", "no", ""):
            self.assertFalse(says_next(words), words)


class StepTests(unittest.TestCase):
    """RunGate.wait_for_step: when is a step done?"""

    def setUp(self) -> None:
        patcher = patch.object(run_gate, "STEP_REST", QUICK)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.gate = RunGate()
        self.events: list[str] = []
        self.gate.listen(lambda e: self.events.append(e["state"]))

    def wait(self, user: Callable[[], Any], **run: Any) -> str:
        """The answer when the user does this once the step is on the screen."""

        def act() -> None:
            if until(lambda: self.gate.showing):
                user()

        threading.Thread(target=act, daemon=True).start()
        with self.gate.run("show me how", can_look=True, **run):
            return self.gate.wait_for_step("Click Save")

    def test_a_click_scrolling_or_typing_is_the_step(self) -> None:
        for what in ("click", "wheel", "keyboard"):
            self.assertEqual(self.wait(lambda what=what: self.gate.user_input(what)), DONE)
        self.assertEqual(self.events[:4], ["working", "showing", "working", "idle"])
        self.assertNotIn("paused", self.events)

    def test_it_waits_until_the_typing_is_over(self) -> None:
        with patch.object(run_gate, "STEP_REST", {"keyboard": 0.2}):
            typed: list[float] = []

            def typing() -> None:
                for _ in range(4):
                    self.gate.user_input("keyboard")
                    typed.append(time.monotonic())
                    time.sleep(0.08)

            self.assertEqual(self.wait(typing), DONE)
            self.assertGreaterEqual(time.monotonic() - typed[-1], 0.19)
            self.assertEqual(len(typed), 4)

    def test_moving_the_mouse_is_only_the_way_there(self) -> None:
        with patch.object(run_gate, "MAX_STEP_SECONDS", 0.25):
            self.assertEqual(self.wait(lambda: self.gate.user_input("mouse")), LATE)

    def test_typing_to_doji_is_not_the_step(self) -> None:
        def ask() -> None:
            self.gate.hold(True)
            self.gate.user_input("keyboard")

        with patch.object(run_gate, "MAX_STEP_SECONDS", 0.25):
            self.assertEqual(self.wait(ask), LATE)

    def test_next_and_stop(self) -> None:
        self.assertFalse(self.gate.next_step())
        self.assertEqual(self.wait(self.gate.next_step), NEXT)
        self.assertEqual(self.wait(self.gate.stop), ENDED)
        self.assertEqual(self.gate.showing, "")

    def test_nobody_watches_an_automation(self) -> None:
        self.assertEqual(self.wait(lambda: None, unattended=True), NOBODY)
        self.assertEqual(self.gate.wait_for_step("Click Save"), NOBODY)  # no run at all

    def test_the_shell_knows_whose_turn_it_is_and_the_agent_isn_t_stuck(self) -> None:
        seen: list[Any] = []

        def look() -> None:
            seen.append((self.gate.snapshot()["state"], self.gate.waiting_for_user))
            self.gate.next_step()

        self.wait(look)
        self.assertEqual(seen, [("showing", True)])

    def test_an_agent_over_http_asks_again_and_misses_nothing(self) -> None:
        with patch.object(run_gate, "REMOTE_WAIT_SECONDS", 0.05), self.gate.run("show me how", can_look=True):
            answers: list[str] = []

            def call() -> None:
                answers.append(self.gate.wait_for_step("Click Save"))

            def remote() -> None:
                thread = threading.Thread(target=call)  # its own thread: it doesn't say which run it is for
                thread.start()
                thread.join(3)

            remote()
            self.gate.user_input("click")  # between its two calls
            time.sleep(0.06)
            remote()
        self.assertEqual(answers, [WAITING, DONE])

    def test_after_the_first_step_the_rest_is_the_user_s_too(self) -> None:
        with self.gate.run("how do I turn it off?", can_look=True):
            threading.Thread(target=lambda: until(lambda: self.gate.showing) and self.gate.next_step(), daemon=True).start()
            self.gate.wait_for_step("Click the switch")
            self.assertEqual(self.gate.enter(), GUIDE_ONLY)

    def test_a_run_that_acts_may_leave_one_step_to_the_user(self) -> None:
        with self.gate.run("fill in the form", can_look=True):
            self.assertIsNone(self.gate.enter())
            self.gate.leave()
            threading.Thread(target=lambda: until(lambda: self.gate.showing) and self.gate.next_step(), daemon=True).start()
            self.gate.wait_for_step("Pick your date")
            self.assertIsNone(self.gate.enter())


class Base(Desktop):
    def setUp(self) -> None:
        super().setUp()
        patcher = patch.object(run_gate, "STEP_REST", QUICK)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.gate = self.desktop.gate
        self.shown: list[dict[str, Any]] = []
        emit = self.desktop.cursor.emit

        def note(kind: str, **fields: Any) -> dict[str, Any]:
            if kind in ("point", "point_end"):
                self.shown.append({"type": kind, **fields})
            return emit(kind, **fields)

        self.desktop.cursor.emit = note  # type: ignore[method-assign]

    def user(self, *does: str) -> None:
        """Does these things, one for each step that comes up."""

        def act() -> None:
            for what in does:
                if not until(lambda: self.gate.showing):
                    return
                self.gate.next_step() if what == "next" else self.gate.stop() if what == "stop" else self.gate.user_input(what)
                until(lambda: not self.gate.showing)

        threading.Thread(target=act, daemon=True).start()


class NeverActsTests(Base):
    def test_no_action_gets_through(self) -> None:
        with self.gate.run("show me how", can_look=True) as run:
            run.guide = True
            for name in INSTRUMENTED:
                action = getattr(self.desktop, name, None)
                if action is None:
                    continue
                with self.subTest(action=name):
                    answer = action("notes", "x") if name in ("move_to_workspace", "type_text", "clear_and_type", "set_value") else action("notes")
                    self.assertEqual((answer["ok"], answer["summary"]), (False, GUIDE_ONLY))
        self.assertEqual(self.keys.did, [])
        self.assertFalse([a for a in self.computer.ran if a[1:2] == ["dispatch"]])

    def test_nor_over_http(self) -> None:
        base = self.runtime.start(write_manifest=False)
        self.addCleanup(self.runtime.stop)
        with self.gate.run("show me how", can_look=True) as run:
            run.guide = True
            for route, body in (
                ("click", {"window": "notes", "x": 5, "y": 5}), ("type_text", {"text": "hi"}), ("press_key", {"key": "Return"}),
                ("open_app", {"app": "notes"}), ("close_window", {"window": "notes"}), ("switch_workspace", {"workspace": "2"}),
            ):
                request = urllib.request.Request(f"{base}/v1/{route}", json.dumps(body).encode(), {"Content-Type": "application/json", **self.runtime.auth_headers})
                with urllib.request.urlopen(request, timeout=5) as reply:
                    self.assertEqual(json.load(reply)["summary"], GUIDE_ONLY, route)
        self.assertEqual(self.keys.did, [])

    def test_the_fast_engine_can_only_point_look_and_wait(self) -> None:
        hands = ScreenHands(self.desktop, "c", sleep=lambda _s: None)
        hands.look()
        asked: list[str] = []
        self.desktop.guard.ask_user = lambda question, _detail="": asked.append(question) or ("yes", "")
        with self.gate.run("show me how", can_look=True) as run:
            run.guide = True
            for kind in set(ACTIONS) - {"point", "look", "wait"}:
                step = {"do": kind, "x": 5, "y": 5, "to_x": 9, "to_y": 9, "text": "a", "key": "a", "app": "notes", "url": "x.com", "window": "w1",
                        "workspace": "2", "action": "up", "confirm": "Send it?"}
                self.assertIn(GUIDE_ONLY, hands.act([step]).text, kind)
        self.assertEqual((self.keys.did, asked), ([], []))


class PointingTests(Base):
    def test_the_box_the_words_and_the_user_s_turn(self) -> None:
        hands = ScreenHands(self.desktop, "c", sleep=lambda _s: None)
        self.computer.notes.update(at=[300, 0])
        hands.look()
        self.user("click")
        with self.gate.run("show me how", can_look=True):
            seen = hands.act([POINT])
        self.assertEqual([e["type"] for e in self.shown], ["point", "point_end"])
        self.assertEqual(self.shown[0]["frame"], {"x": 360, "y": 180, "width": 80, "height": 40})
        self.assertEqual((self.shown[0]["text"], self.shown[0]["holdSeconds"]), ("Click Save", None))
        self.assertIn("The user did something", seen.text)
        self.assertIsNotNone(seen.view)

    def test_only_showing_does_not_wait(self) -> None:
        hands = ScreenHands(self.desktop, "c", sleep=lambda _s: None)
        hands.look()
        with self.gate.run("where is it", can_look=True):
            self.assertIn("points at it", hands.act([{**POINT, "only_show": True}]).text)
            self.assertEqual(self.gate.showing, "")
        self.assertEqual([(e["type"], e["holdSeconds"]) for e in self.shown], [("point", desktop_service.POINT_SECONDS)])

    def test_next_stop_and_nobody(self) -> None:
        self.user("next")
        with self.gate.run("show me how", can_look=True):
            self.assertIn("pressed Next", self.desktop.point_at("Click Save", x=50, y=50)["summary"])
        self.user("stop")
        with self.gate.run("show me how", can_look=True):
            self.assertFalse(self.desktop.point_at("Click Save", x=50, y=50)["ok"])
            self.assertEqual(self.shown[-1]["type"], "point_end")
            shown = len(self.shown)
            self.assertFalse(self.desktop.point_at("Click Save", x=50, y=50)["ok"])
        with self.gate.run("every day", can_look=True, unattended=True):
            self.assertIn("Nobody is there", self.desktop.point_at("Click Save", x=50, y=50)["summary"])
        self.assertEqual(len(self.shown), shown)

    def test_places_in_a_window(self) -> None:
        self.desktop._shot_scale["hypr:org.notes:113:notes-1"] = (2.0, 2.0)
        window = self.desktop.hyprland.resolve_window("notes")["windowID"]
        self.desktop._shot_scale[window] = (2.0, 2.0)
        self.desktop.point_at("Click Save", window_ref="notes", x=100, y=50, width=20, height=10)
        self.assertEqual(self.shown[-1]["frame"], {"x": 180, "y": 90, "width": 40, "height": 20})
        with patch.object(self.desktop, "_element_frame", return_value={"x": 7, "y": 8, "width": 9, "height": 10}):
            self.desktop.point_at("Click Save", window_ref="notes", element_index=3)
        self.assertEqual(self.shown[-1]["frame"], {"x": 7, "y": 8, "width": 9, "height": 10})
        self.computer.bank.update(visible=False, workspace={"id": 5, "name": "5"}, hidden=True)
        self.assertIn("isn't on the screen", self.desktop.point_at("Click", window_ref="com.bank")["summary"])

    def test_words_are_needed_and_kept_short(self) -> None:
        with self.assertRaises(ValueError):
            self.desktop.point_at("  ", x=1, y=1)
        with self.assertRaises(ValueError):
            self.desktop.point_at("Click Save")
        self.desktop.point_at("Click " * 60, x=1, y=1)
        self.assertLessEqual(len(self.shown[-1]["text"]), desktop_service.MAX_POINT_WORDS)

    def test_private_mode_holds_here_too(self) -> None:
        self.share()
        with self.gate.run("where is it", can_look=True):
            self.assertIn("Private mode is on", self.desktop.point_at("Click here", x=1000, y=100, wait=False)["summary"])
            self.assertEqual(self.shown, [])
            self.assertTrue(self.desktop.point_at("Click here", x=100, y=100, wait=False)["ok"])


class WholeGuideTests(Base):
    def run_with(self, codex: FakeCodex, prompt: str) -> dict[str, Any]:
        engine = FastEngine(command=["codex"], server_factory=codex.factory, is_signed_in=lambda: True, work_dir=self.dir / "work")  # type: ignore[arg-type]
        self.addCleanup(engine.close)
        coding = self.agent._coding
        coding.fast = engine
        coding.usage_ledger.path = self.dir / "usage.json"
        with patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True), patch(
            "doji_linux.agent.coding_agent_planner.shutil.which", return_value="/usr/bin/claude"
        ), patch.object(coding, "_start_plan_probe", return_value=None):
            return self.agent.run({"prompt": prompt, "preview": True})

    def test_two_steps_and_a_click_that_is_refused(self) -> None:
        codex = FakeCodex([
            ("act", [POINT]), ("act", [{"do": "click", "x": 100, "y": 200}]), ("act", [{**POINT, "text": "Click Dark"}]), ("say", "Dark mode is on."),
        ])
        self.user("click", "next")
        result = self.run_with(codex, "show me how to turn on dark mode")
        self.assertEqual((result["ok"], result["summary"], result.get("withUser")), (True, "Dark mode is on.", True))
        told = codex.asked("turn/start")[0]["input"][-1]["text"]
        self.assertIn("show, don't do", told)
        self.assertNotIn("{{", told)
        answers = [a["contentItems"][0]["text"] for a in codex.answers]
        self.assertIn("The user did something", answers[0])
        self.assertIn(GUIDE_ONLY, answers[1])
        self.assertIn("pressed Next", answers[2])
        self.assertEqual(self.keys.did, [])
        self.assertEqual(self.agent.list_skills()["count"], 0)
        self.assertNotIn("actionGroupId", result)  # nothing to undo

    def test_the_request_after_it_may_act_again(self) -> None:
        self.run_with(FakeCodex([("say", "It is at the top.")]), "where is the menu button")
        codex = FakeCodex([("act", [{"do": "click", "x": 100, "y": 200}]), ("say", "Clicked.")])
        self.run_with(codex, "click the menu button")
        self.assertNotIn("show, don't do", codex.asked("turn/start")[0]["input"][-1]["text"])
        self.assertEqual([d[0] for d in self.keys.did], ["click"])

    def test_saying_next_goes_on(self) -> None:
        self.assertEqual(self.agent.meaning_of("next"), "")
        codex = FakeCodex([("act", [POINT]), ("say", "That's it.")])
        said: list[Any] = []

        def user() -> None:
            until(lambda: self.gate.showing)
            said.extend([self.agent.meaning_of("next"), self.agent.run({"prompt": "done", "preview": True})["summary"]])

        threading.Thread(target=user, daemon=True).start()
        self.assertEqual(self.run_with(codex, "show me how to save this")["summary"], "That's it.")
        self.assertTrue(until(lambda: len(said) == 2))
        self.assertEqual(said, ["next", "Next step."])


class CodingAgentTests(Base):
    """Without the fast engine a coding agent shows it, and gets no shell or files to change things with."""

    def command(self, agent: str, prompt: str) -> list[str]:
        coding, taken = self.agent._coding, []
        coding.usage_ledger.path = self.dir / "usage.json"

        def stream(**kwargs: Any) -> str:
            taken.append(kwargs["cmd"])
            return "ok"

        with patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True), patch(
            "doji_linux.agent.coding_agent_planner.shutil.which", return_value=f"/usr/bin/{agent}"
        ), patch.object(coding, "_start_plan_probe", return_value=None), patch.object(coding, "_stream_ndjson_cli", side_effect=stream), patch.object(
            coding, "_run_agy_warm", side_effect=lambda **_: stream(cmd=["warm"])
        ):
            coding.run(prompt, DojiSettings(codingAgent=agent, screenEngine="agent", workspaceDir=str(self.dir)))
        return taken[0]

    def test_each_agent_is_read_only(self) -> None:
        ask = "show me how to turn on dark mode"
        claude = self.command("claude", ask)
        self.assertEqual(claude[claude.index("--disallowedTools") + 1], "Bash,Edit,Write,NotebookEdit")
        self.assertIn("`point_at`", claude[-1])
        self.assertIn('sandbox_mode="read-only"', self.command("codex", ask))
        agy = self.command("agy", ask)
        self.assertEqual(agy[agy.index("--mode") + 1], "plan")
        self.assertNotIn("--dangerously-skip-permissions", agy)
        self.assertNotIn("--auto", self.command("opencode", ask))

    def test_other_requests_keep_their_tools(self) -> None:
        self.assertNotIn("--disallowedTools", self.command("claude", "click the save button"))


if __name__ == "__main__":
    unittest.main()
