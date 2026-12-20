"""The fast engine: its eyes and hands, one conversation kept open, and who gets which request."""

from __future__ import annotations

import base64
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from PIL import Image, ImageDraw

from doji_linux.agent.classifier import wants_screen
from doji_linux.agent.codex_app_server import CLOSED, AppServerError, CodexAppServer
from doji_linux.agent.coding_agent_planner import CodingAgentPlanner
from doji_linux.agent.fast_engine import (
    EngineUnavailable,
    FastEngine,
    HandOff,
    configured_mcp_servers,
    plan_reading,
    slim_catalog,
)
from doji_linux.agent.prompt_library import PromptLibrary
from doji_linux.agent.screen_hands import ScreenHands
from doji_linux.config import DojiSettings, SettingsStore
from doji_linux.guard import LOOK_AND_DO, SAID_NO
from doji_linux.usage_ledger import UsageLedger
from tests_linux.fake_codex import FakeCodex
from tests_linux.fake_desktop import FakeDesktop

CLICK = {"do": "click", "x": 10, "y": 20}


def no_sleep(_seconds: float) -> None:
    """The fake desktop has nothing to wait for."""


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.desktop = FakeDesktop()
        picture = self.dir / "screen.jpg"
        picture.write_bytes(b"picture")
        self.desktop.screenshots.path = str(picture)
        self.recorded: list[dict[str, Any]] = []
        self.hands = ScreenHands(self.desktop, "cursor", record=self.recorded.append, sleep=no_sleep)  # type: ignore[arg-type]


class ScreenHandsTests(Base):
    def test_the_picture_shows_only_the_focused_window(self) -> None:
        seen = self.hands.look()
        self.assertEqual(self.desktop.screenshots.areas, [(100, 50, 800, 600)])
        self.assertIn("the focused window w1, 800x600", seen.text)
        self.assertIn('w2 chromium "News" (workspace 1)', seen.text)

    def test_the_window_is_pictured_alone_unless_another_one_covers_it(self) -> None:
        self.hands.look()
        self.desktop.hyprland.covered = True
        self.hands.look()
        self.desktop.hyprland.covered = False
        self.hands.look(whole_screen=True)
        self.assertEqual(self.desktop.screenshots.alone, [("aa", 1.0), None, None])

    def test_an_open_menu_shows_the_whole_screen(self) -> None:
        self.desktop.hyprland.menu_open = True
        self.assertIn("the whole screen, 1920x1080", self.hands.look().text)
        self.desktop.hyprland.menu_open = False
        self.hands.look(whole_screen=True)
        self.assertEqual(self.desktop.screenshots.areas, [(0, 0, 1920, 1080)] * 2)

    def test_picture_positions_become_desktop_positions(self) -> None:
        self.hands.look()
        self.hands.act([CLICK, {"do": "drag", "x": 0, "y": 0, "to_x": 100, "to_y": 100}])
        click, drag = self.desktop.done
        self.assertEqual((click[0], click[1]["x"], click[1]["y"], click[1]["coordinate_space"]), ("click", 110, 70, "screen"))
        self.assertEqual((drag[1]["from_x"], drag[1]["to_y"]), (100, 150))

    def test_a_shrunken_picture_still_maps_back(self) -> None:
        self.desktop.windows[0]["frameAppKit"].update(x=0, y=0, width=1900, height=1000)
        with patch("doji_linux.agent.screen_hands.MAX_PICTURE_SIDE", 950):
            self.hands.look()
        self.hands.act([{"do": "click", "x": 100, "y": 50}])
        self.assertEqual((self.desktop.done[0][1]["x"], self.desktop.done[0][1]["y"]), (200, 100))

    def test_steps_run_in_order_and_stop_at_the_first_failure(self) -> None:
        self.hands.look()
        self.desktop.fails["press_key"] = "Doji doesn't know that key."
        seen = self.hands.act([CLICK, {"do": "type", "text": "hi"}, {"do": "key", "key": "x1"}, {"do": "type", "text": "never"}])
        self.assertEqual([name for name, _ in self.desktop.done], ["click", "type_text", "press_key"])
        self.assertIn("3 key: FAILED, Doji doesn't know that key.", seen.text)
        self.assertIn("Steps 4 to 4 were not done.", seen.text)
        self.assertEqual([s["ok"] for s in self.recorded], [True, True, False])

    def test_mistakes_by_the_model_are_explained_to_it(self) -> None:
        self.hands.look()
        for step, text in (
            ({"do": "click", "x": 5000, "y": 5}, "outside the picture"),
            ({"do": "click", "x": 5}, "it needs x and y"),
            ({"do": "fly"}, "there is no step called 'fly'"),
            ("click", "there is no step called"),
            ({"do": "open_app"}, "it needs app"),
        ):
            self.assertIn(text, self.hands.act([step]).text)
        self.assertEqual(self.hands.act("nonsense").text, "Give at least one step.")
        self.assertEqual(self.desktop.done, [])

    def test_every_step_reaches_the_matching_action(self) -> None:
        self.hands.look()
        for step, name in (
            ({"do": "double_click", "x": 1, "y": 1}, "click"), ({"do": "right_click", "x": 1, "y": 1}, "click"),
            ({"do": "move", "x": 1, "y": 1}, "move_mouse"), ({"do": "scroll", "direction": "down"}, "scroll"),
            ({"do": "type", "text": "a", "clear": True}, "clear_and_type"), ({"do": "open_url", "url": "x.com"}, "open_url"),
            ({"do": "open_app", "app": "Files"}, "open_app"), ({"do": "focus", "window": "w2"}, "highlight_window"),
            ({"do": "close_window", "window": "w2"}, "close_window"), ({"do": "workspace", "workspace": "3"}, "switch_workspace"),
            ({"do": "send_to_workspace", "window": "w2", "workspace": "3"}, "move_to_workspace"),
            ({"do": "fullscreen", "window": "w2"}, "toggle_fullscreen"),
            ({"do": "volume", "action": "up"}, "volume_control"), ({"do": "media", "action": "pause"}, "music_control"),
            ({"do": "wait", "seconds": 1}, "wait"),
        ):
            self.desktop.done.clear()
            self.assertNotIn("FAILED", self.hands.act([step]).text, step)
            self.assertEqual(self.desktop.done[0][0], name, step)
        self.hands.act([{"do": "focus", "window": "w2"}])
        self.assertEqual(self.desktop.done[-1][1]["args"], ("hypr:chromium:11:bb",))

    def test_submit_is_part_of_the_typing_step(self) -> None:
        # One action, so the guard sees the text and the Return together and asks before anything is typed.
        self.hands.look()
        self.hands.act([{"do": "type", "text": "hello", "submit": True}])
        self.assertEqual(self.desktop.done, [("type_text", {"args": ("", "hello"), "submit": True})])
        self.assertEqual(self.recorded[-1]["args"], {"window": "", "text": "hello", "submit": True})

    def test_batched_copy_focus_paste_pauses_between_steps_but_single_step_has_no_extra_sleep(self) -> None:
        from doji_linux.agent.screen_hands import SETTLE

        sleeps: list[float] = []
        hands = ScreenHands(self.desktop, "cursor", record=self.recorded.append, sleep=sleeps.append)  # type: ignore[arg-type]
        hands.look()

        # Single-step act: only the final settle sleep, zero inter-step overhead.
        hands.act([CLICK])
        self.assertEqual(sleeps, [SETTLE["click"]])

        # Multi-step batch: brief inter-step settles between drag -> copy -> focus -> paste, plus final settle.
        sleeps.clear()
        self.desktop.done.clear()
        seen = hands.act([
            {"do": "drag", "x": 10, "y": 20, "to_x": 120, "to_y": 20},
            {"do": "key", "key": "ctrl+c"},
            {"do": "focus", "window": "w2"},
            {"do": "key", "key": "ctrl+v"},
        ])
        self.assertNotIn("FAILED", seen.text)
        self.assertEqual([name for name, _ in self.desktop.done], ["pointer_drag", "press_key", "highlight_window", "press_key"])
        self.assertEqual(len(sleeps), 4)
        self.assertTrue(all(0.03 <= s <= 0.15 for s in sleeps[:-1]), sleeps)
        self.assertEqual(sleeps[-1], SETTLE["key"])

    def test_open_url_passes_browser_and_new_tab_flags(self) -> None:
        self.hands.look()
        seen = self.hands.act([{"do": "open_url", "url": "https://docs.python.org", "browser": "safari", "new_tab": False}])
        self.assertNotIn("FAILED", seen.text)
        self.assertEqual(
            self.desktop.done[-1],
            ("open_url", {"args": ("https://docs.python.org",), "browser": "safari", "new_tab": False}),
        )
        self.assertEqual(
            self.recorded[-1]["args"],
            {"url": "https://docs.python.org", "browser": "safari", "newTab": False},
        )


class Answers:
    """Stands in for the guard: says what the user would."""

    def __init__(self, desktop: FakeDesktop, *answers: str, meanwhile: Any = None) -> None:
        self.desktop, self.answers, self.meanwhile = desktop, list(answers), meanwhile
        self.asked: list[tuple[str, str, int]] = []  # question, detail, steps done so far
        self.used = 0

    def ask_user(self, question: str, detail: str = "") -> tuple[str, str]:
        self.asked.append((question, detail, len(self.desktop.done)))
        if self.meanwhile is not None:
            self.meanwhile()
        answer = self.answers.pop(0)
        return answer, SAID_NO if answer == "no" else "The user said yes."

    def forget_yes(self) -> None:
        self.used += 1


class AskingFirstTests(Base):
    """Steps that come with a question: done after a yes, and only if the screen is still the same."""

    def setUp(self) -> None:
        super().setUp()
        self.draw(button=(300, 400))
        self.hands.look()

    def draw(self, button: tuple[int, int], clock: int = 0) -> None:
        picture = Image.new("RGB", (800, 600), "white")
        pen = ImageDraw.Draw(picture)
        pen.rectangle((button[0] - 30, button[1] - 12, button[0] + 30, button[1] + 12), fill="blue")
        pen.rectangle((700, 10, 700 + clock, 30), fill="black")
        path = self.dir / f"{button[1]}-{clock}.png"
        picture.save(path)
        self.desktop.screenshots.path = str(path)

    def ask(self, *answers: str, meanwhile: Any = None) -> Answers:
        self.desktop.guard = Answers(self.desktop, *answers, meanwhile=meanwhile)
        return self.desktop.guard

    SEND = {"do": "click", "x": 300, "y": 400, "confirm": "Send the mail to Ana?"}

    def test_the_step_waits_for_a_yes(self) -> None:
        user = self.ask("yes")
        seen = self.hands.act([{"do": "type", "text": "Hi"}, self.SEND])
        self.assertEqual(user.asked, [("Send the mail to Ana?", "", 1)])  # what is sent was typed before
        self.assertEqual([name for name, _ in self.desktop.done], ["type_text", "click"])
        self.assertIn("2 click: ok", seen.text)
        self.assertEqual(user.used, 1)

    def test_after_a_no_this_step_and_the_rest_are_left_out(self) -> None:
        user = self.ask("no")
        seen = self.hands.act([self.SEND, {"do": "type", "text": "more"}])
        self.assertEqual(self.desktop.done, [])
        self.assertIn("The user said no", seen.text)
        self.assertEqual(user.used, 0)

    def test_the_message_is_shown_with_the_question(self) -> None:
        user = self.ask("yes")
        self.hands.act([{"do": "type", "text": "On my way", "submit": True, "confirm": "Send this to Ana?"}])
        self.assertEqual(user.asked, [("Send this to Ana?", "On my way", 0)])

    def test_a_button_that_moved_meanwhile_is_not_clicked_blindly(self) -> None:
        self.ask("yes", "yes", meanwhile=lambda: self.draw(button=(300, 500)))
        seen = self.hands.act([self.SEND])
        self.assertEqual(self.desktop.done, [])
        self.assertIn(LOOK_AND_DO, seen.text)
        self.assertNotIn("FAILED", self.hands.act([{**self.SEND, "y": 500}]).text)  # on the new picture

    def test_changes_elsewhere_do_not_matter(self) -> None:
        self.ask("yes", meanwhile=lambda: self.draw(button=(300, 400), clock=60))
        self.assertNotIn("FAILED", self.hands.act([self.SEND]).text)

    def test_another_window_in_front_means_looking_again(self) -> None:
        def other_window() -> None:
            self.desktop.windows[0]["isFocused"], self.desktop.windows[1]["isFocused"] = False, True

        self.ask("yes", meanwhile=other_window)
        self.assertIn(LOOK_AND_DO, self.hands.act([{"do": "key", "key": "Return", "confirm": "Send it?"}]).text)
        self.assertEqual(self.desktop.done, [])


class EngineTests(Base):
    def engine(self, codex: FakeCodex, **kwargs: Any) -> FastEngine:
        engine = FastEngine(
            command=["codex"], server_factory=codex.factory, is_signed_in=lambda: True, work_dir=self.dir / "work", **kwargs  # type: ignore[arg-type]
        )
        self.addCleanup(engine.close)
        return engine

    def run_it(self, engine: FastEngine, text: str = "do it", **kwargs: Any) -> Any:
        return engine.run(text, kwargs.pop("hands", self.hands), instructions="rules", **kwargs)

    def test_acts_looks_and_answers(self) -> None:
        codex = FakeCodex([("act", [CLICK]), ("usage", 5000, 40), ("say", "Clicked it.")])
        said: list[str] = []
        self.hands.look()
        result = self.run_it(self.engine(codex), on_text=said.append)
        self.assertEqual((result.summary, result.ok, result.calls), ("Clicked it.", True, 1))
        self.assertEqual(result.usage["input_tokens"], 5000)
        self.assertIsNotNone(result.first_step_ms)
        text, picture = codex.answers[0]["contentItems"]
        self.assertIn("1 click: ok", text["text"])
        self.assertTrue(picture["imageUrl"].endswith(base64.b64encode(b"picture").decode()))
        self.assertEqual(said, ["Clic"])

    def test_the_model_gets_only_doji_s_steps(self) -> None:
        codex = FakeCodex([("say", "Hi.")])
        with patch("doji_linux.agent.fast_engine.configured_mcp_servers", return_value=["doji", "other"]):
            self.run_it(self.engine(codex))
        start = codex.asked("thread/start")[0]
        self.assertEqual([t["name"] for t in start["dynamicTools"]], ["act", "hand_off"])
        self.assertEqual(start["config"]["mcp_servers"], {"doji": {"enabled": False}, "other": {"enabled": False}})
        self.assertEqual((start["environments"], start["sandbox"], start["baseInstructions"]), ([], "read-only", "rules"))
        self.assertFalse(start["config"]["features"]["shell_tool"])

    def test_follow_ups_stay_in_one_conversation_until_it_is_old(self) -> None:
        now = [0.0]
        codex = FakeCodex(*[[("say", "Ok.")]] * 4)
        engine = self.engine(codex, clock=lambda: now[0])
        self.run_it(engine)
        self.run_it(engine)
        self.assertEqual(len(codex.asked("thread/start")), 1)
        now[0] = 11 * 60.0
        self.run_it(engine)
        self.assertEqual(len(codex.asked("thread/start")), 2)
        engine.new_conversation()
        self.run_it(engine)
        self.assertEqual((len(codex.asked("thread/start")), len(codex.servers)), (3, 1))

    def test_warming_up_opens_the_conversation_the_request_uses(self) -> None:
        codex = FakeCodex([("say", "Ok.")])
        engine = self.engine(codex)
        self.assertTrue(engine.warm("rules"))
        self.run_it(engine)
        self.assertEqual((len(codex.servers), len(codex.asked("thread/start"))), (1, 1))

    def test_handing_over_to_the_coding_agent(self) -> None:
        codex = FakeCodex([("hand_off", "needs files")])
        with self.assertRaises(HandOff) as caught:
            self.run_it(self.engine(codex))
        self.assertEqual((str(caught.exception), caught.exception.steps_done), ("needs files", 0))

    def test_stop_interrupts_the_model_quickly(self) -> None:
        codex = FakeCodex([("act", [CLICK]), ("wait",), ("act", [CLICK])])
        self.hands.look()
        stopping = threading.Event()
        threading.Timer(0.2, stopping.set).start()
        started = time.monotonic()
        result = self.run_it(self.engine(codex), stopped=stopping.is_set)
        self.assertFalse(result.ok)
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual(len(codex.asked("turn/interrupt")), 1)
        self.assertEqual(len(self.desktop.done), 1)

    def test_a_crash_before_any_step_lets_the_coding_agent_take_over(self) -> None:
        with self.assertRaises(EngineUnavailable):
            self.run_it(self.engine(FakeCodex([("die",)])))

    def test_a_crash_after_a_step_is_reported(self) -> None:
        self.hands.look()
        result = self.run_it(self.engine(FakeCodex([("act", [CLICK]), ("die",)])))
        self.assertEqual((result.ok, result.summary), (False, "Stopped partway: Codex stopped in the middle of the request."))

    def test_the_next_request_starts_codex_again_after_a_crash(self) -> None:
        codex = FakeCodex([("die",)], [("say", "Back.")])
        engine = self.engine(codex)
        with self.assertRaises(EngineUnavailable):
            self.run_it(engine)
        self.assertEqual(self.run_it(engine).summary, "Back.")
        self.assertEqual(len(codex.servers), 2)

    def test_a_failed_start_is_not_retried_at_once(self) -> None:
        now = [0.0]
        engine = self.engine(FakeCodex(fail_start=True), clock=lambda: now[0])
        self.assertTrue(engine.available())
        with self.assertRaises(EngineUnavailable):
            self.run_it(engine)
        self.assertFalse(engine.available())
        now[0] = 61.0
        self.assertTrue(engine.available())

    def test_planning_never_touches_the_screen(self) -> None:
        codex = FakeCodex([("act", [CLICK]), ("say", "1. Click it")])
        self.assertEqual(self.run_it(self.engine(codex), hands=None).summary, "1. Click it")
        self.assertIn("planning only", codex.answers[0]["contentItems"][0]["text"])
        self.assertEqual(self.desktop.done, [])

    def test_a_request_cannot_go_on_forever(self) -> None:
        codex = FakeCodex([("act", [CLICK]), ("act", [CLICK]), ("say", "Stopped.")])
        self.hands.look()
        self.run_it(self.engine(codex), max_calls=1)
        self.assertEqual(len(self.desktop.done), 1)
        self.assertIn("most steps one request may take", codex.answers[1]["contentItems"][0]["text"])

    def test_the_faster_lane_is_only_used_on_a_chatgpt_plan(self) -> None:
        for account, tier in (({"type": "chatgpt", "planType": "plus"}, "priority"), ({"type": "apiKey"}, None), (None, None)):
            codex = FakeCodex([("say", "Ok.")], [("say", "Ok.")], account=account)
            engine = self.engine(codex)
            self.run_it(engine, fast_lane=True)
            self.run_it(engine)
            self.assertEqual([turn["serviceTier"] for turn in codex.asked("turn/start")], [tier, None])

    def test_signing_in_is_needed(self) -> None:
        self.assertFalse(FastEngine(command=["codex"], is_signed_in=lambda: False).available())


class CodexFilesTests(Base):
    def test_the_user_s_own_servers_are_found(self) -> None:
        (self.dir / "config.toml").write_text('[mcp_servers.doji]\ncommand = "x"\n[mcp_servers.node_repl]\ncommand = "y"\n')
        self.assertEqual(configured_mcp_servers(self.dir), ["doji", "node_repl"])
        (self.dir / "config.toml").write_text("not toml [")
        self.assertEqual(configured_mcp_servers(self.dir), [])

    def test_the_model_entry_loses_its_built_in_tools(self) -> None:
        (self.dir / "models_cache.json").write_text('{"models": [{"slug": "m", "shell_type": "unified", "base": 1}]}')
        path = slim_catalog(self.dir, "m", self.dir / "out")
        assert path is not None
        self.assertIn('"shell_type": "disabled"', path.read_text())
        self.assertIsNone(slim_catalog(self.dir, "unknown", self.dir / "out"))

    def test_plan_limits_in_the_ledger_s_words(self) -> None:
        reading = plan_reading({"primary": {"usedPercent": 25, "windowDurationMins": 300, "resetsAt": 9}, "secondary": {"usedPercent": 50}})
        self.assertEqual(reading["five_hour"], {"utilization": 0.25, "resetsAt": 9})
        self.assertEqual(reading["seven_day"]["utilization"], 0.5)


SERVER_SCRIPT = """
import json, sys
def out(m): print(json.dumps(m), flush=True)
for line in sys.stdin:
    m = json.loads(line)
    if m.get("method") == "initialize": out({"id": m["id"], "result": {"ok": True}})
    elif m.get("method") == "hello":
        out({"method": "note", "params": {"threadId": "t", "n": 1}})
        out({"id": 7, "method": "ask", "params": {"threadId": "gone"}})
        out({"id": m["id"], "result": {"said": m["params"]["text"]}})
    elif m.get("method") == "bad": out({"id": m["id"], "error": {"code": 5, "message": "no"}})
    elif m.get("method") == "quit": sys.exit(0)
    elif m.get("id") == 7: out({"method": "note", "params": {"threadId": "t", "refused": m["error"]["message"]}})
"""


class AppServerClientTests(unittest.TestCase):
    """The message client against a small real process."""

    def setUp(self) -> None:
        self.server = CodexAppServer([sys.executable, "-c", SERVER_SCRIPT])
        self.server.start()
        self.addCleanup(self.server.close)

    def test_replies_notifications_and_refusals(self) -> None:
        inbox = self.server.thread_queue("t")
        self.assertEqual(self.server.request("hello", {"text": "ñ"}), {"said": "ñ"})
        self.assertEqual(inbox.get(timeout=2)["params"]["n"], 1)
        # Nobody runs the thread "gone", so the client says no instead of leaving the server waiting.
        self.assertEqual(inbox.get(timeout=2)["params"]["refused"], "No run is listening.")
        with self.assertRaises(AppServerError) as caught:
            self.server.request("bad")
        self.assertEqual(caught.exception.code, 5)

    def test_everyone_waiting_hears_when_it_stops(self) -> None:
        inbox = self.server.thread_queue("t")
        with self.assertRaises(AppServerError):
            self.server.request("quit", timeout=5)
        self.assertIs(inbox.get(timeout=2), CLOSED)
        self.assertFalse(self.server.alive)

    def test_a_missing_program_is_an_error(self) -> None:
        with self.assertRaises(AppServerError):
            CodexAppServer(["/no/such/codex"]).start()


class WhoDoesWhatTests(unittest.TestCase):
    def test_work_on_screen_goes_to_the_fast_engine(self) -> None:
        for prompt, tier in (
            ("open youtube and play lofi", "task"), ("click the blue button", "quick"), ("what's on my screen?", "quick"),
            ("who invented linux?", "answer"), ("search flights to cebu in the browser and open the first result", "task"),
            ("open settings and turn on dark mode", "task"), ("rename sunset.jpg to evening.jpg on this page", "task"),
            ("accept only the needed cookies, then open Pricing", "task"), ("write a post on linkedin about our launch", "task"),
        ):
            self.assertTrue(wants_screen(prompt, tier), prompt)

    def test_files_code_and_long_work_go_to_the_coding_agent(self) -> None:
        for prompt in (
            "fix the bug in my python script", "rename all my photos by date", "research the best laptops and write a report",
            "remember that I like tea", "summarize ~/notes.md", "write a speech for my sister's wedding", "",
        ):
            self.assertFalse(wants_screen(prompt, "task"), prompt)

    def test_asking_about_the_screen_is_work_on_screen(self) -> None:
        self.assertTrue(wants_screen("explain this", "task", about_screen=True))


class RoutingTests(Base):
    """CodingAgentPlanner picks the engine and falls back to the coding agent."""

    def planner(self, codex: FakeCodex) -> CodingAgentPlanner:
        engine = FastEngine(command=["codex"], server_factory=codex.factory, is_signed_in=lambda: True, work_dir=self.dir / "work")  # type: ignore[arg-type]
        self.addCleanup(engine.close)
        planner = CodingAgentPlanner(
            self.desktop, lambda: "http://127.0.0.1:1",  # type: ignore[arg-type]
            prompts=PromptLibrary(memory_path=self.dir / "USER.md"), usage_ledger=UsageLedger(self.dir / "usage.json"), fast_engine=engine,
        )
        self.agent_prompts: list[str] = []

        def agent(_id: str, _binary: str, prompt: str, *_rest: Any) -> str:
            self.agent_prompts.append(prompt)
            return "The agent did it."

        for name, value in (("_run_agent", agent), ("_start_plan_probe", lambda *_a: None)):
            patcher = patch.object(planner, name, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for target, value in (("doji_linux.agent.coding_agent_planner.has_default_network_route", True),
                              ("doji_linux.agent.coding_agent_planner.shutil.which", "/usr/bin/claude")):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return planner

    def plan_after(self, planner: CodingAgentPlanner, *requests: str) -> dict[str, Any]:
        for request in requests:
            planner.run(request, DojiSettings())
            for thread in threading.enumerate():
                if thread.name == "doji-plan-after":
                    thread.join(5)
        return planner.usage_ledger.summary()["limits"]["codex"]["windows"]["five_hour"]

    def test_what_the_user_spent_between_two_tasks_is_not_doji_s(self) -> None:
        codex = FakeCodex([("say", "Done.")], [("say", "Done.")])
        codex.plan = [10, 13, 57, 59]   # before and after each task; 44% of the plan went elsewhere
        window = self.plan_after(self.planner(codex), "click the blue button", "click the red button")
        self.assertAlmostEqual(window["utilization"], 0.59)
        self.assertAlmostEqual(window["dojiUtilization"], 0.05)

    def test_the_plan_is_read_again_once_a_minute_and_doji_s_part_stays(self) -> None:
        codex = FakeCodex([("say", "Done.")])
        codex.plan = [10, 13, 57, 70]
        planner = self.planner(codex)
        self.plan_after(planner, "click the blue button")
        for _ in range(2):
            planner.refresh_plan_limits(DojiSettings())
            window = planner.usage_ledger.summary()["limits"]["codex"]["windows"]["five_hour"]
            self.assertEqual((round(window["utilization"], 2), round(window["dojiUtilization"], 2)), (0.57, 0.03))

    def test_only_plans_doji_has_used_are_read(self) -> None:
        codex = FakeCodex()
        codex.plan = [10]
        planner = self.planner(codex)
        planner.refresh_plan_limits(DojiSettings())
        self.assertEqual(codex.requests, [])
        self.assertEqual(planner.usage_ledger.summary()["limits"], {})

    def test_the_fast_engine_does_it_and_its_tokens_count_for_codex(self) -> None:
        planner = self.planner(FakeCodex([("act", [CLICK]), ("usage", 900, 20), ("say", "Clicked the button.")]))
        result = planner.run("click the blue button", DojiSettings())
        self.assertEqual((result["engine"], result["summary"], result["ok"]), ("fast", "Clicked the button.", True))
        self.assertEqual([s["tool"] for s in result["steps"]], ["click"])
        self.assertEqual(result["timings"]["modelCalls"], 2)
        self.assertEqual(self.agent_prompts, [])
        saved = (self.dir / "usage.json").read_text()
        self.assertIn('"codex"', saved)
        self.assertNotIn('"claude"', saved)

    def test_a_hand_off_tells_the_agent_what_is_done(self) -> None:
        planner = self.planner(FakeCodex([("act", [CLICK]), ("hand_off", "needs files")]))
        result = planner.run("click the blue button", DojiSettings())
        self.assertEqual((result["engine"], result["summary"]), ("claude", "The agent did it."))
        self.assertIn("Doji already did this on screen", self.agent_prompts[0])

    def test_an_engine_that_cannot_start_is_replaced(self) -> None:
        planner = self.planner(FakeCodex(fail_start=True))
        result = planner.run("click the blue button", DojiSettings())
        self.assertEqual(result["engine"], "claude")
        self.assertEqual(self.agent_prompts, ["click the blue button"])
        self.assertIn("wasn't available", result["warnings"][0])

    def test_the_setting_turns_it_off(self) -> None:
        planner = self.planner(FakeCodex())
        self.assertEqual(planner.run("click the blue button", DojiSettings(screenEngine="agent"))["engine"], "claude")
        self.assertFalse(planner.warm(DojiSettings(screenEngine="agent")))

    def test_files_go_straight_to_the_agent(self) -> None:
        codex = FakeCodex()
        self.assertEqual(self.planner(codex).run("fix the bug in my python script", DojiSettings())["engine"], "claude")
        self.assertEqual(codex.servers, [])

    def test_whoever_would_do_it_also_plans_it(self) -> None:
        planner = self.planner(FakeCodex([("say", "1. Open the page\n2. Click Send (can't undo)")]))
        plan = planner.plan("open gmail in the browser and send the draft", DojiSettings())
        self.assertEqual(plan["steps"][1]["undoable"], False)
        self.assertEqual((self.desktop.done, self.agent_prompts), ([], []))


class SettingsTests(unittest.TestCase):
    def test_engine_settings_are_checked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(path=Path(tmp) / "settings.json")
            store.update({"screenEngine": "agent", "fastModel": "  "})
            self.assertEqual((store.get().screenEngine, store.get().fastModel), ("agent", DojiSettings.fastModel))
            store.update({"screenEngine": "rocket"})
            self.assertEqual(store.get().screenEngine, "agent")
            (Path(tmp) / "settings.json").write_text('{"screenEngine": "rocket", "fastModel": 5}')
            self.assertEqual(SettingsStore(path=Path(tmp) / "settings.json").get().screenEngine, DojiSettings.screenEngine)


if __name__ == "__main__":
    unittest.main()
