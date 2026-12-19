"""Games: Doji and the user take turns with one mouse."""

from __future__ import annotations

import json
import threading
import time
import unittest
import urllib.request
from typing import Any, Callable
from unittest.mock import patch

from PIL import Image, ImageDraw

from doji_linux import desktop_service, run_gate
from doji_linux.action_log import INSTRUMENTED
from doji_linux.agent.classifier import asks_to_play, classify_tier, needs_the_user, needs_visual_context
from doji_linux.agent.screen_hands import NOT_MOVED
from doji_linux.linux.takeover import InputReader
from doji_linux.mcp_server import TOOL_TO_PATH
from doji_linux.run_gate import BUMPED, DONE, ENDED, GAVE_WAY, LATE, NEXT, RunGate
from tests_linux import test_guide
from tests_linux.fake_codex import FakeCodex
from tests_linux.test_guide import Base, until

FAST = {"click": 0.05, "keyboard": 0.05, "pointer": 0.05}


class WhichRequestsTests(unittest.TestCase):
    def test_playing_against_the_user(self) -> None:
        for prompt in (
            "play chess with me", "Let's play chess", "Hey Doji, can you play chess against me?", "play against me", "play with me",
            "play a game of checkers with me", "let's play another game of chess", "play tic tac toe with me on this page", "let's take turns",
            "be my opponent in chess", "It's your turn", "your move", "laro tayo ng chess", "maglaro tayo ng dama", "kalaban kita sa chess",
            "gusto kong maglaro tayo ng chess", "play a game with me",
        ):
            self.assertTrue(asks_to_play(prompt), prompt)
            self.assertTrue(needs_the_user(prompt), prompt)
            self.assertEqual(classify_tier(prompt), "quick", prompt)
            self.assertTrue(needs_visual_context(prompt), prompt)

    def test_playing_something_else(self) -> None:
        for prompt in (
            "play some music", "play lofi", "play chess music", "play game of thrones", "play the game of thrones theme song", "open chess.com",
            "play a game trailer on youtube", "how do I play chess", "build a chess game", "play it again", "play with fire", "pause", "",
        ):
            self.assertFalse(asks_to_play(prompt), prompt)


class TurnTests(unittest.TestCase):
    """RunGate: whose turn is it, and what does the user's hand mean?"""

    def setUp(self) -> None:
        for name, value in (("TURN_REST", FAST), ("DRAG_SECONDS", 0.1), ("HALF_MOVE_SECONDS", 0.6), ("SHARED_REST_SECONDS", 0.1), ("SHARED_MAX_WAIT", 0.4)):
            patcher = patch.object(run_gate, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.gate = RunGate()
        self.states: list[tuple[str, bool]] = []
        self.gate.listen(lambda e: self.states.append((e["state"], e["turn"])))

    def click(self) -> None:
        self.gate.user_input("click")
        self.gate.user_input("release")

    def turn(self, user: Callable[[], Any], *, clicks: int = 2, seconds: float = 3.0) -> tuple[str, float]:
        """The answer and how long it took when the user does this in their turn."""
        hand = threading.Thread(target=lambda: until(lambda: self.gate.showing) and user())
        with self.gate.run("play chess"):
            hand.start()
            started = time.monotonic()
            answer = self.gate.wait_for_step("Your turn", clicks=clicks, seconds=seconds)
            hand.join()
            return answer, time.monotonic() - started

    def test_two_clicks_or_a_drag_are_a_move(self) -> None:
        def drag() -> None:
            self.gate.user_input("click")
            self.gate.user_input("mouse")
            self.gate.user_input("release")

        def slow_drag() -> None:
            self.gate.user_input("click")
            time.sleep(0.15)
            self.gate.user_input("release")

        for user in (lambda: (self.click(), self.click()), drag, slow_drag):
            answer, took = self.turn(user)
            self.assertEqual(answer, DONE)
            self.assertLess(took, 0.5)

    def test_picking_up_a_piece_gives_time_to_think(self) -> None:
        answer, took = self.turn(self.click)
        self.assertEqual(answer, DONE)
        self.assertGreater(took, 0.5)

    def test_in_some_games_one_click_is_enough(self) -> None:
        self.assertLess(self.turn(self.click, clicks=1)[1], 0.5)

    def test_a_piece_in_the_air_is_no_move_yet(self) -> None:
        def hold() -> None:
            self.gate.user_input("click")
            self.gate.user_input("mouse")
            time.sleep(0.4)
            self.assertTrue(self.gate.showing)
            self.gate.user_input("release")

        answer, took = self.turn(hold)
        self.assertEqual(answer, DONE)
        self.assertGreater(took, 0.4)

    def test_moving_the_mouse_is_no_move(self) -> None:
        self.assertEqual(self.turn(lambda: self.gate.user_input("mouse"), seconds=0.3)[0], LATE)

    def test_without_the_devices_a_resting_pointer_is_enough(self) -> None:
        self.assertEqual(self.turn(lambda: self.gate.user_input("pointer"))[0], DONE)

    def test_done_and_stop(self) -> None:
        self.assertEqual(self.turn(self.gate.next_step)[0], NEXT)
        self.assertEqual(self.turn(self.gate.stop)[0], ENDED)

    def test_the_shell_knows_it_is_a_game(self) -> None:
        self.turn(self.gate.next_step)
        self.assertIn(("showing", True), self.states)
        self.assertFalse(self.gate.snapshot()["turn"])

    def test_the_user_s_hand_doesn_t_pause_a_game(self) -> None:
        with self.gate.run("play chess", can_look=True) as run:
            run.sharing = True
            self.assertIsNone(self.gate.enter())
            self.assertIsNone(self.gate.leave())
            self.gate.user_input("mouse")
            started = time.monotonic()
            self.assertIsNone(self.gate.enter())  # only moved: the board is still the same
            self.assertGreater(time.monotonic() - started, 0.05)
            self.assertFalse(self.gate.paused)
            self.assertIsNone(self.gate.leave())

    def test_after_a_click_doji_looks_again(self) -> None:
        with self.gate.run("play chess", can_look=True) as run:
            run.sharing = True
            self.click()
            self.assertEqual(self.gate.enter(), GAVE_WAY)
            self.assertIsNone(self.gate.enter())
            self.gate.user_input("mouse")
            self.assertEqual(self.gate.leave(), BUMPED)

    def test_a_move_made_while_doji_was_thinking_counts(self) -> None:
        with self.gate.run("play chess", can_look=True) as run:
            run.sharing = True
            self.click()
            self.click()
            self.assertEqual(self.gate.wait_for_step("Your turn", clicks=2, seconds=2), DONE)

    def test_a_hand_that_never_rests_pauses_it(self) -> None:
        busy = threading.Event()

        def keep_moving() -> None:
            while not busy.wait(0.03):
                self.gate.user_input("mouse")

        hand = threading.Thread(target=keep_moving)
        with self.gate.run("play chess", can_look=True) as run:
            run.sharing = True
            self.gate.user_input("mouse")
            hand.start()
            answers: list[Any] = []
            doji = threading.Thread(target=lambda: answers.append(self.gate.enter()))
            doji.start()
            paused = until(lambda: self.gate.paused)
            busy.set()
            hand.join()
            self.gate.stop()
            doji.join(2)
        self.assertTrue(paused)

    def test_other_runs_pause_as_before(self) -> None:
        with self.gate.run("open firefox", can_look=True) as run:
            run.acted = True
            self.gate._settle_locked()
            self.gate._armed = True
            self.gate.user_input("mouse")
            self.assertTrue(self.gate.paused)
            self.gate.resume()

    def test_stop_ends_a_game_at_once(self) -> None:
        with self.gate.run("play chess", can_look=True) as run:
            run.sharing = True
            self.assertTrue(self.gate.sharing)
            self.gate.stop()
            self.assertEqual(self.gate.enter(), run_gate.STOPPED)
            self.assertFalse(self.gate.sharing)


class ButtonTests(unittest.TestCase):
    def test_the_watcher_says_when_the_button_is_up_again(self) -> None:
        seen: list[str] = []
        now = [0.0]
        reader = InputReader(seen.append, lambda: None, clock=lambda: now[0])
        for code, value in ((0x110, 1), (0x110, 0), (0x14A, 1), (0x14A, 0)):
            reader._key(code, value)
            now[0] += 0.1
        self.assertEqual(seen, ["click", "release", "mouse", "click", "release"])


class Board(Base):
    """A board that the test changes."""

    def setUp(self) -> None:
        super().setUp()
        for module, name, value in (
            (run_gate, "TURN_REST", FAST), (run_gate, "HALF_MOVE_SECONDS", 0.4), (run_gate, "SHARED_REST_SECONDS", 0.02),
            (desktop_service, "TURN_SETTLE_SECONDS", 0.02),
        ):
            patcher = patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.squares: set[int] = set()
        self.pictures = 0
        patcher = patch.object(self.desktop.screenshots, "capture_area", self.capture)
        patcher.start()
        self.addCleanup(patcher.stop)

    def capture(self, *_box: Any, **_kw: Any) -> dict[str, Any]:
        self.pictures += 1
        path = self.dir / f"board{self.pictures}.png"
        image = Image.new("RGB", (640, 640), "#b58863")
        for square in set(self.squares):
            ImageDraw.Draw(image).rectangle((square * 80, 0, square * 80 + 40, 640), fill="black")
        image.save(path)
        return {"status": "captured", "image": {"imagePath": str(path), "pixelWidth": 640, "pixelHeight": 640}}

    def click(self, count: int = 2) -> None:
        for _ in range(count):
            self.desktop.gate.user_input("click")
            self.desktop.gate.user_input("release")

    def play(self, user: Callable[[], Any], **kw: Any) -> dict[str, Any]:
        hand = threading.Thread(target=lambda: until(lambda: self.desktop.gate.showing) and user())
        hand.start()
        try:
            return self.desktop.your_turn(x=320, y=320, width=640, height=640, **kw)
        finally:
            hand.join()


class BoardTests(Board):
    """DesktopService.your_turn: did the board change?"""

    def test_it_isn_t_an_action(self) -> None:
        self.assertNotIn("your_turn", INSTRUMENTED)

    def test_only_inside_a_request(self) -> None:
        self.assertFalse(self.desktop.your_turn()["ok"])
        with self.desktop.gate.run("play", unattended=True):
            self.assertFalse(self.desktop.your_turn()["ok"])

    def test_a_move_is_seen(self) -> None:
        with self.desktop.gate.run("play chess"):
            result = self.play(lambda: (self.squares.add(3), self.click()))
        self.assertEqual((result["ok"], result["user"]), (True, DONE))

    def test_a_piece_put_back_costs_nothing(self) -> None:
        def user() -> None:
            self.click()
            until(lambda: self.pictures >= 2)
            time.sleep(0.1)
            self.assertTrue(until(lambda: self.desktop.gate.showing))
            self.squares.add(2)
            self.click()

        with self.desktop.gate.run("play chess"):
            self.assertEqual(self.play(user)["user"], DONE)
        self.assertGreaterEqual(self.pictures, 3)

    def test_when_half_a_move_was_seen_the_next_click_ends_it(self) -> None:
        with self.desktop.gate.run("play chess"):
            self.play(lambda: (self.squares.add(1), self.click(1)))
            started = time.monotonic()
            self.assertEqual(self.play(lambda: (self.squares.add(2), self.click(1)))["user"], DONE)
            self.assertLess(time.monotonic() - started, 0.35)

    def test_a_move_made_before_the_turn_began_is_not_missed(self) -> None:
        with self.desktop.gate.run("play chess") as run:
            run.sharing = True
            self.click()
            self.assertEqual(self.desktop.your_turn(x=320, y=320, width=640, height=640)["user"], DONE)

    def test_nobody_moves(self) -> None:
        with patch.object(desktop_service, "MAX_TURN_SECONDS", 0.1), self.desktop.gate.run("play chess"):
            result = self.desktop.your_turn()
        self.assertEqual((result["ok"], result["user"]), (False, LATE))

    def test_another_window_in_front_is_not_the_game(self) -> None:
        with self.desktop.gate.run("play chess"), patch.object(self.desktop, "_window_in_front", side_effect=["game", "mail", "game"]):
            def user() -> None:
                self.click()  # in the mail
                time.sleep(0.15)
                until(lambda: self.desktop.gate.showing)
                self.squares.add(5)
                self.click()

            self.assertEqual(self.play(user)["user"], DONE)
        self.assertEqual(self.pictures, 2)


class WholeGameTests(Board):
    BOARD = {"do": "your_turn", "x": 300, "y": 300, "width": 400, "height": 400, "clicks": 2}

    run_with = test_guide.WholeGuideTests.run_with

    def test_two_moves_each(self) -> None:
        mine = [{"do": "click", "x": 100, "y": 200}, {"do": "click", "x": 100, "y": 300}, self.BOARD]
        codex = FakeCodex([("act", [self.BOARD]), ("act", mine), ("act", mine), ("say", "You won.")])

        def user() -> None:
            for square in (1, 2, 3):
                if not until(lambda: self.gate.showing):
                    return
                self.gate.user_input("mouse")
                self.squares.add(square)
                self.click()
                self.gate.user_input("mouse")
                until(lambda: not self.gate.showing)
                self.gate.user_input("mouse")  # the hand moves on while Doji thinks

        hand = threading.Thread(target=user, daemon=True)
        hand.start()
        click_at, places = self.keys.click_at, iter((4, 5, 6, 7))

        def click(*args: Any, **kw: Any) -> Any:
            self.squares.add(next(places))
            return click_at(*args, **kw)

        # The limit of steps is for each turn, not for the whole game.
        self.agent.update_settings({"maxSteps": 2})
        with patch.object(self.keys, "click_at", click):
            result = self.run_with(codex, "play chess with me")
        hand.join(3)
        self.assertEqual((result["ok"], result["summary"], result.get("withUser")), (True, "You won.", True))
        told = codex.asked("turn/start")[0]["input"][-1]["text"]
        self.assertIn("take turns with the user", told)
        self.assertEqual([d[0] for d in self.keys.did], ["click"] * 4)
        for answer in codex.answers:
            self.assertIn("the screen changed", answer["contentItems"][0]["text"])
        self.assertFalse(self.gate.paused)
        self.assertEqual(self.agent.list_skills()["count"], 0)

    def test_a_move_the_game_didn_t_take_is_still_doji_s_turn(self) -> None:
        click = {"do": "click", "x": 100, "y": 200}
        codex = FakeCodex([("act", [click, click, self.BOARD]), ("say", "Stopped.")])
        with patch.object(self.keys, "click_at", lambda *_a, **_k: (True, "fake", "Clicked.")):  # nothing changes on the board
            self.run_with(codex, "play chess with me")
        self.assertIn(NOT_MOVED, codex.answers[0]["contentItems"][0]["text"])
        self.assertFalse(self.gate.showing)

    def test_a_piece_that_only_got_a_highlight_has_not_moved(self) -> None:
        """Pictures of a piece at (100, 200): highlighted somewhere else, gone, and gone with a drag."""

        def board(piece: bool, mark: bool) -> Image.Image:
            image = Image.new("RGB", (640, 640), "#b58863")
            draw = ImageDraw.Draw(image)
            if mark:
                draw.rectangle((300, 300, 380, 380), fill="#829769")
            if piece:
                draw.ellipse((90, 185, 110, 215), fill="white", outline="black", width=3)
            return image

        steps = [{"do": "click", "x": 100, "y": 200}, {"do": "click", "x": 340, "y": 340}, self.BOARD]
        drag = [{"do": "drag", "x": 100, "y": 200, "to_x": 340, "to_y": 340}, self.BOARD]
        for after, does, taken in ((board(True, True), steps, False), (board(False, True), steps, True), (board(False, True), drag, True), (board(True, True), drag, False)):
            now = [board(True, False)]

            def capture(*_box: Any, **_kw: Any) -> dict[str, Any]:
                self.pictures += 1
                path = self.dir / f"b{self.pictures}.png"
                now[0].save(path)
                return {"status": "captured", "image": {"imagePath": str(path), "pixelWidth": 640, "pixelHeight": 640}}

            def act(*_a: Any, **_k: Any) -> tuple[bool, str, str]:
                now[0] = after
                return True, "fake", "Done."

            codex = FakeCodex([("act", does), ("say", "Stopped.")])
            with patch.object(self.desktop.screenshots, "capture_area", capture), patch.object(self.keys, "click_at", act), patch.object(
                self.keys, "drag_pointer", act
            ), patch.object(self.desktop, "your_turn", return_value={"ok": True, "summary": "The user moved."}):
                self.run_with(codex, "play chess with me")
            self.assertEqual("The user moved" in codex.answers[0]["contentItems"][0]["text"], taken)

    def test_the_time_limit_of_a_run_doesn_t_end_a_game(self) -> None:
        coding = self.agent._coding
        with self.gate.run("play chess") as run, patch.object(coding, "cancel_active") as cancel:
            run.sharing = True
            coding._begin_run_state(run.id, "play chess", "quick")
            coding._on_timeout(run.id)
            cancel.assert_not_called()
            run.sharing = False
            coding._on_timeout(run.id)
            cancel.assert_called_once()

    def test_an_agent_over_http_gets_the_same(self) -> None:
        base = self.runtime.start(write_manifest=False)
        self.addCleanup(self.runtime.stop)
        hand = threading.Thread(target=lambda: until(lambda: self.gate.showing) and (self.squares.add(4), self.click()), daemon=True)
        with self.gate.run("play chess", can_look=True):
            hand.start()
            request = urllib.request.Request(
                f"{base}{TOOL_TO_PATH['your_turn']}", json.dumps({"clicks": 2}).encode(), {"Content-Type": "application/json", **self.runtime.auth_headers}
            )
            with urllib.request.urlopen(request, timeout=10) as answer:
                self.assertEqual(json.load(answer)["user"], DONE)
            self.assertTrue(self.gate.sharing)


class NormalWorkTests(Board):
    """The user's hand comes in between two steps of an ordinary request."""

    run_with = test_guide.WholeGuideTests.run_with
    STEPS = [{"do": "click", "x": 100, "y": 200}, {"do": "click", "x": 100, "y": 300}]

    def work(self) -> tuple[FakeCodex, dict[str, Any], list[str]]:
        codex = FakeCodex([("act", self.STEPS), ("act", self.STEPS[1:]), ("say", "Both are clicked.")])
        states: list[str] = []
        self.gate.listen(lambda event: states.append(event["state"]))
        look = self.desktop.gate.leave
        left = iter([True])

        def leave() -> Any:
            said = look()
            if next(left, False):
                self.gate._armed = True
                self.gate.user_input("mouse")  # right after the first click
            return said

        with patch.object(self.gate, "leave", leave), patch.object(run_gate, "YIELD_REST_SECONDS", 0.2):
            return codex, self.run_with(codex, "click the two red buttons"), states

    def test_doji_waits_looks_again_and_finishes(self) -> None:
        codex, result, states = self.work()
        self.assertEqual((result["ok"], result["summary"]), (True, "Both are clicked."))
        self.assertIn(run_gate.STEPPED_ASIDE, codex.answers[0]["contentItems"][0]["text"])
        self.assertEqual([item["type"] for item in codex.answers[0]["contentItems"]][-1], "inputImage")
        self.assertEqual([d[0] for d in self.keys.did], ["click", "click"])
        self.assertIn("waiting", states)
        self.assertNotIn("paused", states)

    def test_the_setting_makes_it_pause(self) -> None:
        self.agent.update_settings({"whenInterrupted": "pause"})
        threading.Thread(target=lambda: until(lambda: self.gate.paused) and self.gate.resume(), daemon=True).start()
        _codex, result, states = self.work()
        self.assertTrue(result["ok"])
        self.assertIn("paused", states)
        self.assertNotIn("waiting", states)


if __name__ == "__main__":
    unittest.main()
