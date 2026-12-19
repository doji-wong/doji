"""Stop, pause and the user taking over: the gate itself, and that every action passes it."""

from __future__ import annotations

import struct
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

from doji_linux import run_gate
from doji_linux.action_log import HANDS, INSTRUMENTED, ActionLog, instrument
from doji_linux.linux import takeover
from doji_linux.linux.takeover import InputReader, PointerGuess, TakeoverWatcher, parse_devices
from doji_linux.run_gate import INTERRUPTED, LOOK_AGAIN, STEPPED_ASIDE, STILL_PAUSED, STOPPED, RunGate


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def on_thread(work: Callable[[], Any]) -> tuple[threading.Thread, list[Any]]:
    out: list[Any] = []
    thread = threading.Thread(target=lambda: out.append(work()), daemon=True)
    thread.start()
    return thread, out


def wait_until(true: Callable[[], Any], seconds: float = 3.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if true():
            return True
        time.sleep(0.005)
    return False


class StopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.gate = RunGate()
        self.events: list[str] = []
        self.gate.listen(lambda e: self.events.append(e["state"]))

    def test_nothing_starts_after_stop(self) -> None:
        with self.gate.run("open things") as run:
            self.assertIsNone(self.gate.enter())
            self.assertTrue(self.gate.stop())
            self.assertFalse(self.gate.may_go_on())
            self.assertEqual(self.gate.leave(), STOPPED)
            self.assertEqual(self.gate.enter(), STOPPED)
            self.assertTrue(run.stopped)
        self.assertEqual(self.events, ["working", "stopped", "idle"])

    def test_a_new_run_is_not_affected_but_the_old_one_stays_stopped(self) -> None:
        old_ready, stopped, old_result = threading.Event(), threading.Event(), []

        def old_run() -> None:
            with self.gate.run("old"):
                old_ready.set()
                stopped.wait(2)
                time.sleep(0.05)
                old_result.append(self.gate.enter())

        thread = threading.Thread(target=old_run)
        thread.start()
        old_ready.wait(2)
        self.gate.stop()
        stopped.set()
        with self.gate.run("new"):
            self.assertIsNone(self.gate.enter())
            thread.join(2)
        self.assertEqual(old_result, [STOPPED])

    def test_agents_calling_over_http_are_refused_for_a_while(self) -> None:
        clock = Clock()
        gate = RunGate(clock)
        self.assertIsNone(gate.enter())
        gate.stop()
        self.assertEqual(gate.enter(), STOPPED)
        clock.now += 21
        self.assertIsNone(gate.enter())

    def test_stop_by_id_leaves_other_runs_alone(self) -> None:
        with self.gate.run("one") as one, self.gate.run("two"):
            self.assertTrue(self.gate.stop(one.id))
            self.assertFalse(self.gate.stop("unknown"))
            self.assertIsNone(self.gate.enter())

    def test_stop_ends_a_wait(self) -> None:
        with self.gate.run("wait"):
            threading.Timer(0.1, self.gate.stop).start()
            started = time.monotonic()
            self.gate.sleep(5)
            self.assertLess(time.monotonic() - started, 1.0)


class PauseTests(unittest.TestCase):
    def test_an_agent_looks_again_after_a_pause(self) -> None:
        gate = RunGate()
        with gate.run("task", can_look=True):
            self.assertIsNone(gate.enter())
            self.assertIsNone(gate.leave())
            self.assertTrue(gate.pause("You moved the mouse."))
            threading.Timer(0.1, gate.resume).start()
            self.assertEqual(gate.enter(), LOOK_AGAIN)
            self.assertIsNone(gate.enter())

    def test_a_fixed_list_of_steps_goes_on_where_it_was(self) -> None:
        gate = RunGate()
        with gate.run("skill"):
            gate.pause()
            threading.Timer(0.1, gate.resume).start()
            self.assertIsNone(gate.enter())

    def test_stop_ends_a_pause(self) -> None:
        gate = RunGate()
        with gate.run("task", can_look=True):
            gate.pause()
            threading.Timer(0.1, gate.stop).start()
            self.assertEqual(gate.enter(), STOPPED)
        self.assertEqual(gate.snapshot()["state"], "idle")

    def test_an_interrupted_step_reports_back_only_after_resume(self) -> None:
        gate = RunGate()
        with gate.run("task", can_look=True):
            gate.enter()
            gate.pause()
            self.assertFalse(gate.may_go_on())
            threading.Timer(0.15, gate.resume).start()
            started = time.monotonic()
            self.assertEqual(gate.leave(), INTERRUPTED)
            self.assertGreater(time.monotonic() - started, 0.1)
            gate.enter()
            gate.pause()
            threading.Timer(0.1, gate.stop).start()
            self.assertEqual(gate.leave(), STOPPED)

    def test_an_agent_outside_waits_only_as_long_as_its_call_can(self) -> None:
        clock = Clock()
        gate = RunGate(clock)
        with gate.run("task", can_look=True):
            def remote() -> list[str | None]:
                first = gate.enter()
                gate.pause()
                clock.now += 46
                return [first, gate.leave(), gate.enter()]

            thread, out = on_thread(remote)
            time.sleep(0.1)
            clock.now += 46
            thread.join(3)
            self.assertEqual(out, [[None, STILL_PAUSED, STILL_PAUSED]])

    def test_pausing_never_cuts_a_fixed_step_in_half(self) -> None:
        gate = RunGate()
        with gate.run("skill"):
            gate.enter()
            self.assertTrue(gate.pause())
            self.assertTrue(gate.may_go_on())
            self.assertIsNone(gate.leave())
            self.assertFalse(gate.paused)

    def test_nothing_to_pause_or_resume(self) -> None:
        gate = RunGate()
        self.assertFalse(gate.pause())
        self.assertFalse(gate.resume())

    def test_the_shell_learns_the_state(self) -> None:
        gate = RunGate()
        with gate.run("open the calculator", can_look=True):
            gate.pause("You moved the mouse.")
            state = gate.snapshot()
            self.assertEqual((state["state"], state["reason"], state["prompt"]), ("paused", "You moved the mouse.", "open the calculator"))

    def test_nothing_is_typed_while_doji_s_own_field_is_open(self) -> None:
        gate = RunGate()
        with gate.run("task"):
            gate.hold(True)
            threading.Timer(0.15, gate.hold, args=(False,)).start()
            started = time.monotonic()
            self.assertIsNone(gate.enter())
            self.assertGreater(time.monotonic() - started, 0.1)


class AskingTests(unittest.TestCase):
    """More about questions is in test_guard.py; here is what the rest of Doji notices of one."""

    def setUp(self) -> None:
        self.gate = RunGate()
        self.events: list[dict[str, Any]] = []
        self.gate.listen(self.events.append)

    def question(self) -> Any:
        until = time.monotonic() + 3
        while (question := self.gate.question) is None and time.monotonic() < until:
            time.sleep(0.005)
        return question

    def test_the_shell_gets_the_question_also_when_it_connects_later(self) -> None:
        def work() -> str:
            with self.gate.run("write to Ana", can_look=True):
                return self.gate.ask("Send this?", detail="Hi", yes="Send")

        thread, result = on_thread(work)
        question = self.question()
        shown = self.gate.snapshot()
        self.assertEqual((shown["state"], shown["prompt"], shown["question"]["text"], shown["question"]["detail"]), ("asking", "write to Ana", "Send this?", "Hi"))
        self.assertTrue(self.gate.waiting_for_user)
        self.assertFalse(self.gate.answer(True, "another question"))
        self.assertTrue(self.gate.answer(True, question.id))
        thread.join(3)
        self.assertEqual(result, ["yes"])
        self.assertEqual([(e["state"], bool(e["question"])) for e in self.events], [("working", False), ("asking", True), ("working", False), ("idle", False)])

    def test_everything_else_waits_and_answering_is_not_taking_over(self) -> None:
        def ask() -> str:
            with self.gate.run("write to Ana", can_look=True) as run:
                run.acted = True
                return self.gate.ask("Send this?")

        asking, answer = on_thread(ask)
        question = self.question()
        other, entered = on_thread(self.gate.enter)
        for _ in range(3):
            self.gate.user_input("mouse")  # on its way to the button
        time.sleep(0.1)
        self.assertEqual((entered, self.gate.paused), ([], False))
        self.gate.answer(False, question.id)
        asking.join(3)
        other.join(3)
        self.assertEqual((answer, entered), (["no"], [None]))

    def test_after_a_yes_the_card_first_gives_the_keyboard_back(self) -> None:
        self.gate.hold(True)
        asking, answer = on_thread(lambda: self.gate.ask("Send this?"))
        self.gate.answer(True, self.question().id)
        time.sleep(0.15)
        self.assertEqual(answer, [])
        self.gate.hold(False)
        asking.join(3)
        self.assertEqual(answer, ["yes"])


class TakingOverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.gate = RunGate(self.clock)

    def test_moving_the_mouse_pauses_once_doji_has_acted(self) -> None:
        with self.gate.run("task", can_look=True):
            self.clock.now += 5
            self.gate.user_input("mouse")
            self.assertFalse(self.gate.paused)
            self.clock.now += 5
            self.gate.enter()
            self.gate.leave()
            self.gate.user_input("mouse")
            self.assertEqual(self.gate.snapshot()["reason"], "You moved the mouse.")

    def test_the_hand_that_pressed_resume_may_move_away(self) -> None:
        with self.gate.run("task", can_look=True):
            self.clock.now += 5
            self.gate.enter()
            self.gate.leave()
            self.gate.user_input("keyboard")
            self.assertTrue(self.gate.paused)
            self.gate.resume()
            for _ in range(10):
                self.clock.now += 0.1
                self.gate.user_input("mouse")
            self.assertFalse(self.gate.paused)
            self.clock.now += 1.0  # the hand rested, so moving again is on purpose
            self.gate.user_input("mouse")
            self.assertTrue(self.gate.paused)

    def test_endless_movement_after_resume_pauses_again(self) -> None:
        with self.gate.run("task", can_look=True):
            self.clock.now += 5
            self.gate.enter()
            self.gate.leave()
            self.gate.user_input("mouse")
            self.gate.resume()
            for _ in range(40):
                self.clock.now += 0.1
                self.gate.user_input("mouse")
            self.assertTrue(self.gate.paused)

    def test_a_built_in_command_that_is_about_to_end_shows_no_pause(self) -> None:
        with self.gate.run("open firefox"):
            self.clock.now += 5
            self.gate.enter()
            self.gate.user_input("mouse")
            self.assertFalse(self.gate.paused)
            self.assertIsNone(self.gate.leave())
            threading.Timer(0.1, self.gate.resume).start()
            paused: list[bool] = []
            threading.Timer(0.05, lambda: paused.append(self.gate.paused)).start()
            self.assertIsNone(self.gate.enter())  # a second step does wait
            self.assertEqual(paused, [True])

    def test_automations_and_typing_to_doji_are_not_taking_over(self) -> None:
        with self.gate.run("nightly", unattended=True):
            self.clock.now += 60
            self.gate.enter()
            self.gate.user_input("mouse")
            self.assertFalse(self.gate.paused)
        with self.gate.run("task", can_look=True):
            self.clock.now += 5
            self.gate.enter()
            self.gate.leave()
            self.gate.hold(True)
            self.gate.user_input("keyboard")
            self.assertFalse(self.gate.paused)

    def test_the_first_action_waits_for_the_hand_to_rest(self) -> None:
        gate = RunGate()
        with gate.run("task", can_look=True):
            gate.user_input("mouse")
            started = time.monotonic()
            self.assertIsNone(gate.enter())
            self.assertGreater(time.monotonic() - started, 0.4)
            gate.leave()


class WaitingTests(unittest.TestCase):
    """The setting "wait": between two steps Doji waits until the user's hands rest, looks again and goes on."""

    def setUp(self) -> None:
        self.gate = RunGate()
        self.gate.waits = lambda: True
        self.states: list[str] = []
        self.gate.listen(lambda event: self.states.append(event["state"]))
        for name, value in (("YIELD_REST_SECONDS", 0.15), ("SHARED_MAX_WAIT", 0.5), ("FIRST_ACTION_REST_SECONDS", 0.0), ("REST_SECONDS", 0.0)):
            patcher = patch.object(run_gate, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def step(self, **kw: Any) -> None:
        self.assertIsNone(self.gate.enter(**kw))
        self.assertIsNone(self.gate.leave())

    def test_it_waits_looks_again_and_goes_on(self) -> None:
        with self.gate.run("task", can_look=True):
            self.step()
            self.gate.user_input("mouse")
            self.assertEqual(self.gate.snapshot()["state"], "working")  # Doji may still be thinking
            started = time.monotonic()
            self.assertEqual(self.gate.enter(), STEPPED_ASIDE)
            self.assertGreater(time.monotonic() - started, 0.1)
            self.step()
        self.assertEqual(self.states, ["working", "waiting", "working", "idle"])

    def test_every_movement_starts_the_wait_again(self) -> None:
        with self.gate.run("task", can_look=True):
            self.step()
            self.gate.user_input("keyboard")
            started = time.monotonic()
            threading.Timer(0.1, self.gate.user_input, args=("mouse",)).start()
            self.assertEqual(self.gate.enter(), STEPPED_ASIDE)
            self.assertGreater(time.monotonic() - started, 0.22)

    def test_a_held_button_is_a_busy_hand(self) -> None:
        with self.gate.run("task", can_look=True):
            self.step()
            self.gate.user_input("click")
            started = time.monotonic()
            threading.Timer(0.3, self.gate.user_input, args=("release",)).start()
            self.assertEqual(self.gate.enter(), STEPPED_ASIDE)
            self.assertGreater(time.monotonic() - started, 0.42)

    def test_hands_that_do_not_rest_pause_it(self) -> None:
        with self.gate.run("task", can_look=True):
            self.step()
            self.gate.user_input("click")  # and never let go
            doji, said = on_thread(self.gate.enter)
            self.assertTrue(wait_until(lambda: self.gate.paused))
            self.assertEqual(self.states[-2:], ["waiting", "paused"])
            self.gate.resume()
            doji.join(3)
            self.assertEqual(said, [LOOK_AGAIN])
            self.step()

    def test_in_the_middle_of_a_step_it_pauses(self) -> None:
        with self.gate.run("task", can_look=True):
            self.assertIsNone(self.gate.enter())
            self.gate.user_input("mouse")
            self.assertTrue(self.gate.paused)
            self.assertFalse(self.gate.may_go_on())
            self.gate.resume()
            self.assertEqual(self.gate.leave(), INTERRUPTED)
            self.step()

    def test_a_step_without_mouse_or_keyboard_is_finished_first(self) -> None:
        with self.gate.run("task", can_look=True):
            self.assertIsNone(self.gate.enter(hands=False))  # an app that takes a while to open
            self.gate.user_input("mouse")
            self.assertFalse(self.gate.paused)
            self.assertTrue(self.gate.may_go_on())
            self.assertIsNone(self.gate.leave())
            self.assertEqual(self.gate.enter(), STEPPED_ASIDE)

    def test_stop_and_pause_work_while_it_waits(self) -> None:
        for act, said in ((self.gate.stop, STOPPED), (self.gate.pause, LOOK_AGAIN)):
            with patch.object(run_gate, "YIELD_REST_SECONDS", 5), patch.object(run_gate, "SHARED_MAX_WAIT", 9), self.gate.run("task", can_look=True):
                self.step()
                self.gate.user_input("mouse")
                doji, answers = on_thread(self.gate.enter)
                self.assertTrue(wait_until(lambda: self.gate.snapshot()["state"] == "waiting"))
                self.assertTrue(self.gate.waiting_for_user)
                act()
                self.gate.resume()
                doji.join(3)
                self.assertEqual(answers, [said])
                self.assertNotEqual(self.gate.snapshot()["state"], "waiting")

    def test_a_fixed_list_of_steps_pauses(self) -> None:
        with self.gate.run("open firefox"):
            self.step()
            self.gate.user_input("mouse")
            threading.Timer(0.1, self.gate.resume).start()
            self.step()
        self.assertIn("paused", self.states)

    def test_every_action_with_hands_is_a_real_one(self) -> None:
        self.assertLessEqual(HANDS, set(INSTRUMENTED))


class FakeInput:
    keep_going = None


class Desktop:
    """Two actions, one made of the other, the way DesktopService has them."""

    def __init__(self) -> None:
        self.gate = RunGate()
        self.did: list[str] = []
        self.during: Callable[[], None] = lambda: None

    def press_key(self, window_ref: str, key: str) -> dict[str, Any]:
        self.did.append(key)
        self.during()
        return {"ok": True, "summary": f"Pressed {key}."}

    def open_url(self, url: str) -> dict[str, Any]:
        for key in ("ctrl+t", url, "return"):
            self.press_key("", key)
        return {"ok": True, "summary": f"Opened {url}."}


class ActionsPassTheGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.desktop = Desktop()
        instrument(self.desktop, ActionLog())

    def test_stop_in_the_middle_of_a_bigger_action(self) -> None:
        with self.desktop.gate.run("open a page"):
            self.desktop.during = self.desktop.gate.stop  # type: ignore[assignment]
            result = self.desktop.open_url("example.com")
            self.assertEqual((result["ok"], result["blocked"], result["summary"]), (False, True, STOPPED))
            self.assertEqual(self.desktop.did, ["ctrl+t"])
            self.desktop.open_url("other.com")
            self.assertEqual(self.desktop.did, ["ctrl+t"])

    def test_the_result_never_claims_an_interrupted_action_worked(self) -> None:
        with self.desktop.gate.run("open a page", can_look=True):
            self.desktop.during = lambda: self.desktop.gate.pause("You moved the mouse.") and None
            threading.Timer(0.1, self.desktop.gate.resume).start()
            self.assertEqual(self.desktop.open_url("example.com")["summary"], INTERRUPTED)

    def test_no_action_starts_within_half_a_second_of_stop(self) -> None:
        starts: list[float] = []
        self.desktop.during = lambda: starts.append(time.monotonic())

        def agent() -> None:
            with self.desktop.gate.run("task"):
                for _ in range(400):
                    self.desktop.press_key("", "a")
                    time.sleep(0.002)

        thread, _ = on_thread(agent)
        time.sleep(0.15)
        self.desktop.gate.stop()
        pressed = time.monotonic()
        thread.join(3)
        self.assertGreater(len(starts), 5)
        self.assertLess(max(starts) - pressed, 0.05)


def event(kind: int, code: int, value: int) -> bytes:
    return struct.pack("@llHHi", 0, 0, kind, code, value)


class InputReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.seen: list[str] = []
        self.reader = InputReader(self.seen.append, lambda: self.seen.append("stop"), self.clock)

    def move(self, *steps: int, gap: float = 0.01) -> None:
        for step in steps:
            self.clock.now += gap
            self.reader.feed(event(2, 0, step))

    def key(self, code: int, value: int = 1) -> None:
        self.reader.feed(event(1, code, value))

    def test_a_bumped_desk_is_not_a_hand(self) -> None:
        self.move(3, -2, 4)
        self.move(*[2] * 20, gap=0.5)
        self.assertEqual(self.seen, [])
        self.move(*[12] * 8)
        self.assertEqual(self.seen, ["mouse"])

    def test_clicks_the_wheel_and_touch_count_at_once(self) -> None:
        self.key(0x110)
        self.reader.feed(event(2, 8, 1))
        self.key(0x14A)
        self.assertEqual(self.seen, ["click", "wheel", "mouse"])

    def test_a_tap_on_the_touchpad_is_a_click_and_a_stroke_is_not(self) -> None:
        for held in (0.1, 0.8):
            self.seen.clear()
            self.key(0x14A)
            self.clock.now += held
            self.key(0x14A, 0)
            self.assertEqual(self.seen, ["mouse", "click", "release"] if held < 0.2 else ["mouse", "release"])

    def test_letters_count_but_releases_repeats_and_volume_do_not(self) -> None:
        self.key(30)
        self.key(30, 2)
        self.key(30, 0)
        self.key(115)
        self.assertEqual(self.seen, ["keyboard"])

    def test_doji_s_own_hotkeys_do_not_count(self) -> None:
        for modifier, key in ((125, 30), (126, 32), (125, 1)):
            self.key(modifier)
            self.key(42)
            self.key(key)
            self.key(42, 0)
            self.key(modifier, 0)
        self.assertEqual(self.seen, [])
        self.key(125)
        self.key(2)  # Super+1 changes the workspace: that is taking over
        self.assertEqual(self.seen, ["keyboard"])

    def test_escape_twice_stops(self) -> None:
        self.key(1)
        self.clock.now += 0.3
        self.key(1)
        self.assertEqual(self.seen, ["keyboard", "stop"])
        self.clock.now += 2
        self.key(1)
        self.clock.now += 2
        self.key(1)
        self.assertEqual(self.seen[2:], ["keyboard", "keyboard"])


DEVICES = """I: Bus=0003 Vendor=046d Product=c08b Version=0111
N: Name="Logitech G502"
H: Handlers=mouse0 event3
B: EV=17
B: KEY=ffff0000 0 0 0 0
B: REL=1943

I: Bus=0003 Vendor=3434 Product=0121 Version=0111
N: Name="Keychron Q1"
H: Handlers=sysrq kbd leds event5
B: EV=120013
B: KEY=1000000000007 ff9f207ac14057ff febeffdfffefffff fffffffffffffffe

I: Bus=0019 Vendor=0000 Product=0001 Version=0000
N: Name="Power Button"
H: Handlers=kbd event0
B: EV=3
B: KEY=8000 10000000000000 0

I: Bus=0018 Vendor=06cb Product=ce44 Version=0100
N: Name="SYNA Touchpad"
H: Handlers=mouse1 event7
B: EV=1b
B: KEY=e520 10000 0 0 0 0
B: ABS=2e0800000000003

I: Bus=0006 Vendor=2333 Product=6666 Version=0001
N: Name="ydotoold virtual device"
H: Handlers=sysrq mouse2 kbd event9
B: EV=7
B: KEY=ffffffffffffffff ffffffffffffffff ffffffffffffffff ffffffffffffffff ffffffffffffffff
B: REL=103
"""


class DeviceTests(unittest.TestCase):
    def test_the_user_s_devices_without_ydotool_s(self) -> None:
        found = [(d.name, d.event, d.kind) for d in parse_devices(DEVICES)]
        self.assertEqual(found, [("Logitech G502", "event3", "mouse"), ("Keychron Q1", "event5", "keyboard"), ("SYNA Touchpad", "event7", "touch")])

    def test_the_watcher_reads_them_until_it_is_stopped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "devices").write_text(DEVICES)
            (root / "event5").write_bytes(event(1, 30, 1))  # a file reads like a device that has one event waiting
            seen: list[str] = []
            watcher = TakeoverWatcher(seen.append, lambda: None, device_list=root / "devices", device_dir=root)
            self.assertEqual(watcher.sees(), {"keyboard"})
            watcher.start()
            deadline = time.monotonic() + 2
            while not seen and time.monotonic() < deadline:
                time.sleep(0.01)
            watcher.stop()
            self.assertEqual(seen[:1], ["keyboard"])

    def test_without_access_the_pointer_tells_a_hand_from_doji(self) -> None:
        guess = PointerGuess()
        for _ in range(3):
            self.assertFalse(guess.look((10.0, 10.0), 0))
        # Doji moves it: counted first, arrives a moment later.
        self.assertFalse(guess.look((10.0, 10.0), 1))
        self.assertFalse(guess.look((300.0, 300.0), 1))
        self.assertFalse(guess.look((300.0, 300.0), 1))
        # Hyprland puts it on the window that got the focus: one jump.
        self.assertFalse(guess.look((960.0, 540.0), 1))
        self.assertFalse(guess.look((960.0, 540.0), 1))
        # A hand keeps going.
        self.assertFalse(guess.look((940.0, 540.0), 1))
        self.assertTrue(guess.look((900.0, 530.0), 1))

    def test_without_access_the_watcher_still_notices_the_mouse(self) -> None:
        x, seen = [0.0], []

        def pointer() -> tuple[float, float]:
            x[0] += 20
            return (x[0], 5.0)

        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.object(takeover, "POLL_SECONDS", 0.01):
            watcher = TakeoverWatcher(seen.append, lambda: None, pointer=pointer, device_list=Path(tmp) / "none", device_dir=Path(tmp))
            self.assertEqual(watcher.sees(), {"mouse"})
            watcher.start()
            deadline = time.monotonic() + 2
            while not seen and time.monotonic() < deadline:
                time.sleep(0.01)
            watcher.stop()
        self.assertEqual(seen[:1], ["pointer"])


if __name__ == "__main__":
    unittest.main()
