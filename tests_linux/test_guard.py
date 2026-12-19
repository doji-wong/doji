"""What Doji refuses, asks about, or leaves to the user, through the real desktop actions."""

from __future__ import annotations

import threading
import time
import unittest
from types import SimpleNamespace
from typing import Any, Callable

from doji_linux.action_log import ActionLog, instrument
from doji_linux.branding import OPEN_COMMAND
from doji_linux.desktop_service import DesktopService
from doji_linux.guard import KEEP_WAITING, NO_ANSWER, SAID_NO, UNKNOWN_COMMAND, USER_DID_IT, Guard, yes_label
from doji_linux.linux.terminals import Terminal
from doji_linux.run_gate import STOPPED, Question


class Hyprland:
    """One window with the focus; tests change which."""

    def __init__(self) -> None:
        self.locked, self.menu = False, ""
        self.focused: list[str] = []
        self.launched: list[str] = []
        self.show("foot", "Terminal")

    def show(self, app: str, title: str) -> None:
        self.window = {
            "windowID": f"hypr:{app}:7:aa", "pid": 7, "title": title, "bundleID": app, "workspace": "1", "isFocused": True, "isOnScreen": True,
            "floating": False, "frameAppKit": {"x": 0.0, "y": 0.0, "width": 800.0, "height": 600.0},
        }

    def session_locked(self) -> bool:
        return self.locked

    def open_menu(self) -> str:
        return self.menu

    def resolve_window(self, _ref: str) -> dict[str, Any]:
        return dict(self.window)

    def focus_window(self, ref: str) -> dict[str, Any]:
        self.focused.append(ref)
        return dict(self.window)

    def list_windows(self, _query: str = "") -> dict[str, Any]:
        return {"windows": [dict(self.window)]}

    def open_or_activate(self, query: str) -> dict[str, Any]:
        self.show("foot", "Terminal") if query == "terminal" else None
        return {"ok": True, "appName": query, "windows": [dict(self.window)]}

    def close_window(self, _ref: str) -> None:
        self.focused.append("closed")

    def launch_command(self, command: str) -> None:
        self.launched.append(command)

    def cursor_position(self) -> dict[str, float]:
        return {"x": 1.0, "y": 1.0}


class Input:
    """Writes down what reaches the mouse and the keyboard."""

    def __init__(self) -> None:
        self.did: list[str] = []
        self.clipboard = ""

    def type_text(self, text: str, press_return: bool = True) -> tuple[bool, str, str]:
        self.did.append(text)
        return True, "fake", "typed"

    def press_key(self, key: str) -> tuple[bool, str, str]:
        self.did.append(f"<{key}>")
        return True, "fake", "pressed"

    def click_at(self, x: float, y: float, click_count: int = 1, mouse_button: str = "left") -> tuple[bool, str, str]:
        self.did.append(f"click {x:g},{y:g}")
        return True, "fake", "clicked"

    def get_clipboard(self) -> tuple[bool, str, str]:
        return True, self.clipboard, ""

    def set_clipboard(self, text: str) -> tuple[bool, str]:
        self.clipboard = text
        return True, "set"

    def volume_control(self, action: str, amount: int = 5) -> dict[str, Any]:
        return {"ok": True, "summary": "Volume", "volume": 50, "muted": False}


class Atspi:
    """What the app tells about its own elements."""

    def __init__(self) -> None:
        self.at: dict[str, str] | None = None
        self.focus: dict[str, str] | None = None
        self.listed: dict[int, dict[str, Any]] = {}

    def element_at(self, _window: dict[str, Any], _x: float, _y: float) -> dict[str, str] | None:
        return self.at

    def focused_element(self, _window: dict[str, Any]) -> dict[str, str] | None:
        return self.focus

    def get_cached_node(self, _window: str, index: int) -> Any:
        return SimpleNamespace(dto=self.listed[index], accessible=None) if index in self.listed else None

    def perform_action(self, *_args: Any, **_kwargs: Any) -> tuple[bool, str]:
        return True, "done"


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.hypr, self.input, self.atspi = Hyprland(), Input(), Atspi()
        self.desktop = DesktopService(hyprland=self.hypr, atspi=self.atspi, input_backend=self.input)  # type: ignore[arg-type]
        self.gate = self.desktop.gate
        self.mode = "auto_with_guardrails"
        self.terminal = Terminal(frozenset({"bash"}))
        self.guard = Guard(self.desktop, self.gate, safety_mode=lambda: self.mode, terminal=lambda _pid: self.terminal)
        self.desktop.guard = self.guard
        instrument(self.desktop, ActionLog())
        self.asked: list[Question] = []

    def user(self, *answers: bool) -> None:
        """Somebody who answers the next questions."""

        def wait_and_answer() -> None:
            for yes in answers:
                until = time.monotonic() + 3
                while (question := self.gate.question) is None and time.monotonic() < until:
                    time.sleep(0.005)
                if question is not None:
                    self.asked.append(question)
                    self.gate.answer(yes, question.id)

        thread = threading.Thread(target=wait_and_answer, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 4)

    def agent(self, request: str, step: Callable[[], dict[str, Any]], **options: Any) -> dict[str, Any]:
        with self.gate.run(request, can_look=True, **options) as run:
            run.acted = True  # no waiting for the user's hand to rest
            return step()

    def built_in(self, request: str, step: Callable[[], dict[str, Any]], **options: Any) -> dict[str, Any]:
        with self.gate.run(request, **options) as run:
            result = step()
            self.declined = run.declined
            return result


class TerminalTests(Base):
    def test_a_home_folder_is_never_deleted(self) -> None:
        for self.mode in ("auto_with_guardrails", "confirm_destructive", "unrestricted"):
            result = self.agent("run rm -rf ~", lambda: self.desktop.type_in_terminal("rm -rf ~", submit=True))
            self.assertFalse(result["ok"])
            self.assertIn("delete your whole home folder", result["summary"])
        self.assertEqual(self.input.did, [])

    def test_a_command_split_over_steps_is_seen_whole(self) -> None:
        def steps() -> dict[str, Any]:
            self.desktop.type_text("", "rm -r")
            self.desktop.press_key("", "f")
            self.desktop.press_key("", "space")
            self.desktop.type_text("", "~/x")
            self.desktop.press_key("", "BackSpace")
            return self.desktop.press_key("", "Return")

        result = self.agent("clean up", steps)
        self.assertIn("delete your whole home folder", result["summary"])
        self.assertNotIn("<Return>", self.input.did)

    def test_a_pasted_command_is_seen_too(self) -> None:
        def steps() -> dict[str, Any]:
            self.desktop.set_clipboard("sudo rm -rf /")
            self.desktop.press_key("", "ctrl+shift+v")
            return self.desktop.press_key("", "Return")

        self.assertIn("delete the whole system", self.agent("x", steps)["summary"])

    def test_sudo_shows_the_exact_command_and_runs_after_a_yes(self) -> None:
        self.user(True)
        result = self.agent("update my system", lambda: self.desktop.type_in_terminal("sudo pacman -Syu", submit=True))
        self.assertTrue(result["ok"], result)
        self.assertEqual((self.asked[0].text, self.asked[0].detail), ("Run this as administrator?", "sudo pacman -Syu"))
        self.assertEqual(self.input.did, ["sudo pacman -Syu", "<return>"])

    def test_after_a_no_nothing_is_typed_and_the_agent_is_told(self) -> None:
        self.user(False)
        result = self.agent("update my system", lambda: self.desktop.type_in_terminal("sudo pacman -Syu", submit=True))
        self.assertEqual((result["ok"], result["summary"]), (False, SAID_NO))
        self.assertEqual(self.input.did, [])

    def test_unrestricted_still_asks_for_never_rules_unless_the_user_named_the_command(self) -> None:
        self.mode = "unrestricted"
        self.user(False)
        self.assertFalse(self.agent("update my system", lambda: self.desktop.type_in_terminal("sudo pacman -Syu", submit=True))["ok"])
        named = self.agent("run  sudo pacman -Syu in a terminal", lambda: self.desktop.type_in_terminal("sudo pacman -Syu", submit=True))
        self.assertTrue(named["ok"])
        self.assertEqual(len(self.asked), 1)

    def test_deleting_asks_except_in_unrestricted(self) -> None:
        self.user(True)
        self.assertTrue(self.agent("rm old.txt", lambda: self.desktop.type_in_terminal("rm old.txt", submit=True))["ok"])
        self.assertEqual((self.asked[0].text, self.asked[0].yes), ("Delete this for good?", "Delete"))
        self.mode = "unrestricted"
        self.assertTrue(self.agent("tidy up", lambda: self.desktop.type_in_terminal("rm older.txt", submit=True))["ok"])
        self.assertEqual(len(self.asked), 1)

    def test_typing_without_return_runs_nothing_so_it_is_fine(self) -> None:
        self.assertTrue(self.agent("x", lambda: self.desktop.type_in_terminal("sudo reboot"))["ok"])

    def test_other_programs_in_the_terminal_get_their_text(self) -> None:
        self.terminal = Terminal(frozenset({"nvim"}))
        self.assertTrue(self.agent("x", lambda: self.desktop.type_text("", "sudo rm -rf /\n"))["ok"])
        self.terminal = Terminal(frozenset({"ssh"}))
        self.assertFalse(self.agent("x", lambda: self.desktop.type_text("", "sudo rm -rf /\n"))["ok"])

    def test_an_earlier_command_is_not_run_blindly(self) -> None:
        def steps() -> dict[str, Any]:
            self.desktop.press_key("", "Up")
            return self.desktop.press_key("", "Return")

        self.assertIn(UNKNOWN_COMMAND, self.agent("x", steps)["summary"])
        self.terminal = Terminal(frozenset({"fzf"}))
        self.assertTrue(self.agent("x", steps)["ok"])

    def test_secret_files(self) -> None:
        self.user(False)
        self.assertFalse(self.agent("check my project", lambda: self.desktop.type_in_terminal("cat .env", submit=True))["ok"])
        self.assertTrue(self.agent("show me my .env", lambda: self.desktop.type_in_terminal("cat .env", submit=True))["ok"])
        self.assertEqual(len(self.asked), 1)


class LockedTests(Base):
    def test_nothing_is_typed_or_clicked_on_the_lock_screen(self) -> None:
        self.hypr.locked = True
        for step in (
            lambda: self.desktop.type_text("", "hello"), lambda: self.desktop.press_key("", "Return"), lambda: self.desktop.click("", x=1, y=1),
            lambda: self.desktop.type_in_terminal("ls", submit=True), lambda: self.desktop.scroll("", direction="down"),
        ):
            result = self.agent("x", step)
            self.assertIn("The screen is locked", result["summary"])
        self.assertEqual(self.input.did, [])
        self.assertTrue(self.agent("x", lambda: self.desktop.volume_control("up"))["ok"])

    def test_pages_open_without_typing(self) -> None:
        self.hypr.locked = True
        result = self.agent("x", lambda: self.desktop.open_url("example.com"))
        self.assertTrue(result["ok"])
        self.assertEqual((self.input.did, self.hypr.launched), ([], [f"{OPEN_COMMAND} https://example.com"]))


class PasswordTests(Base):
    def resume_soon(self) -> list[str]:
        reasons: list[str] = []

        def wait() -> None:
            until = time.monotonic() + 3
            while not self.gate.paused and time.monotonic() < until:
                time.sleep(0.005)
            reasons.append(self.gate.snapshot()["reason"])
            self.gate.resume()

        thread = threading.Thread(target=wait, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 4)
        return reasons

    def test_the_user_types_a_password_themselves(self) -> None:
        self.terminal = Terminal(frozenset({"sudo"}), wants_password=True)
        reasons = self.resume_soon()
        result = self.agent("update", lambda: self.desktop.type_text("", "hunter2\n"))
        self.assertEqual(result["summary"], USER_DID_IT)
        self.assertEqual(reasons, ["This needs your password. Type it yourself, then press Resume."])
        self.assertEqual(self.input.did, [])

    def test_a_skill_goes_on_with_its_next_step(self) -> None:
        self.hypr.show("pinentry-qt", "pinentry")
        self.resume_soon()
        self.assertTrue(self.built_in("log in", lambda: self.desktop.type_text("", "hunter2"))["ok"])
        self.assertEqual(self.input.did, [])

    def test_password_fields_by_accessibility_and_by_prompt(self) -> None:
        for prepare in (
            lambda: (self.hypr.show("org.gnome.Files", "Connect"), setattr(self.atspi, "focus", {"role": "password text", "name": ""})),
            lambda: (setattr(self.atspi, "focus", None), setattr(self.hypr, "menu", "omarchy-polkit")),
            lambda: (setattr(self.hypr, "menu", ""), self.hypr.show("app", "Authentication required")),
        ):
            prepare()
            self.resume_soon()
            self.assertEqual(self.agent("x", lambda: self.desktop.type_text("", "hunter2"))["summary"], USER_DID_IT)
        self.assertEqual(self.input.did, [])

    def test_what_the_user_wrote_in_the_request_may_be_typed(self) -> None:
        self.hypr.show("pinentry-qt", "pinentry")
        self.assertTrue(self.agent("type hunter2 in the box", lambda: self.desktop.type_text("", "hunter2"))["ok"])

    def test_card_numbers_and_keys(self) -> None:
        self.hypr.show("chromium", "Shop")
        for text in ("4111 1111 1111 1111", "sk-" + "a" * 30, "-----BEGIN OPENSSH PRIVATE KEY-----"):
            self.resume_soon()
            self.assertEqual(self.agent("fill this in", lambda: self.desktop.type_text("", text))["summary"], USER_DID_IT, text)
        self.assertTrue(self.agent("call the number", lambda: self.desktop.type_text("", "0917 123 4567 8901 2"))["ok"])
        self.assertTrue(self.agent("copy the API key into the form", lambda: self.desktop.type_text("", "sk-" + "a" * 30))["ok"])

    def test_nobody_there(self) -> None:
        self.hypr.show("pinentry-qt", "pinentry")
        result = self.agent("x", lambda: self.desktop.type_text("", "hunter2"), unattended=True)
        self.assertIn("nobody is there", result["summary"])


class SendingTests(Base):
    def test_a_chat_sends_the_agent_back_once(self) -> None:
        self.hypr.show("chromium", "WhatsApp - Chromium")

        def steps() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
            send = lambda: self.desktop.type_text("", "hi", submit=True)  # noqa: E731
            return send(), send(), send()

        first, second, third = self.agent("say hi to Ana", steps)  # type: ignore[misc, arg-type]
        self.assertIn("confirm", first["summary"])
        self.assertTrue(second["ok"])
        self.assertFalse(third["ok"])  # the next one is a new step
        self.assertEqual(self.input.did, ["hi", "<return>"])

    def test_over_http_the_agent_hears_about_ask_user(self) -> None:
        self.hypr.show("org.telegram.desktop", "Telegram")
        self.assertIn("ask_user", self.desktop.press_key("", "Return")["summary"])

    def test_a_yes_covers_the_step_that_sends_and_nothing_after_it(self) -> None:
        self.hypr.show("slack", "Slack")
        self.user(True)

        def steps() -> tuple[dict[str, Any], dict[str, Any]]:
            self.assertEqual(self.guard.ask_user("Send 'hi' to Ana?")[0], "yes")
            return self.desktop.press_key("", "Return"), self.desktop.press_key("", "Return")

        first, second = self.agent("x", steps)  # type: ignore[misc, arg-type]
        self.assertTrue(first["ok"])
        self.assertFalse(second["ok"])

    def test_a_yes_to_one_thing_is_no_yes_to_another(self) -> None:
        self.user(True, False)

        def steps() -> dict[str, Any]:
            self.guard.ask_user("Send 'delete me' to Ana?")
            return self.desktop.type_in_terminal("rm -rf /home/ana/Music", submit=True)

        self.assertEqual(self.agent("x", steps)["summary"], SAID_NO)
        self.assertIn("/home/ana/Music", self.asked[1].detail)

    def test_a_yes_ends_with_the_step_doji_cannot_judge(self) -> None:
        self.user(True)
        click = lambda: self.desktop.click("", x=5, y=5, coordinate_space="screen")  # noqa: E731

        def steps() -> dict[str, Any]:
            self.hypr.show("chromium", "Mail")  # nothing tells that this is a Send button
            self.guard.ask_user("Send the mail to Ana?")
            click(), click()
            self.hypr.show("slack", "Slack")
            return self.desktop.press_key("", "Return")

        self.assertIn("Not done yet", self.agent("x", steps)["summary"])

    def test_the_same_question_is_not_asked_twice_for_one_step(self) -> None:
        self.user(True)

        def steps() -> list[str]:
            first = self.guard.ask_user("Send 'hi' to Ana?")[0]
            again = self.guard.ask_user("Send “hi” to Ana?")[0]  # the screen had changed, so the step comes again
            self.user(False, False)
            other = self.guard.ask_user("Send 'hi' to Ana?", "with a photo")[0]
            self.guard.forget_yes()  # now it is done
            return [first, again, other, self.guard.ask_user("Send 'hi' to Ana?")[0]]

        self.assertEqual(self.agent("x", steps), ["yes", "yes", "no", "no"])  # type: ignore[arg-type, comparison-overlap]
        self.assertEqual(len(self.asked), 3)

    def test_a_skill_asks_the_user_itself(self) -> None:
        self.hypr.show("slack", "Slack")
        self.user(False)
        result = self.built_in("morning hello", lambda: self.desktop.press_key("", "Return"))
        self.assertFalse(result["ok"])
        self.assertEqual(self.declined, "Cancelled. You said no.")
        self.assertIn("send a message", self.asked[0].text)

    def test_steps_the_user_saw_on_the_plan_card_run_without_another_question(self) -> None:
        self.hypr.show("slack", "Slack")
        self.assertTrue(self.built_in("morning hello", lambda: self.desktop.press_key("", "Return"), approved=True)["ok"])
        self.assertTrue(self.built_in("x", lambda: self.desktop.type_in_terminal("sudo ls", submit=True), approved=True)["ok"])
        self.assertFalse(self.built_in("x", lambda: self.desktop.type_in_terminal("rm -rf ~", submit=True), approved=True)["ok"])

    def test_buttons_the_app_names(self) -> None:
        self.hypr.show("thunderbird", "Write: Lunch")
        for name, asks in (("Send", True), ("Delete permanently", True), ("Buy now", True), ("Power Off", True), ("Save", False), ("Delete…", False)):
            self.atspi.at = {"role": "push button", "name": name}
            if asks:
                self.user(False)
            result = self.agent("x", lambda: self.desktop.click("", x=5, y=5, coordinate_space="screen"))
            self.assertEqual(result["ok"], not asks, name)
        self.assertIn("Press “Send” in Write: Lunch?", self.asked[0].text)

    def test_buttons_by_number(self) -> None:
        self.hypr.show("thunderbird", "Write: Lunch")
        self.atspi.listed[4] = {"displayRole": "push button", "title": "Send"}
        self.user(True)
        self.assertTrue(self.agent("x", lambda: self.desktop.perform_secondary_action("", 4, "click"))["ok"])
        self.assertEqual(self.asked[0].yes, "Send")

    def test_a_checkout_page(self) -> None:
        self.hypr.show("firefox", "Checkout - Shop")
        click = lambda: self.desktop.click("", x=5, y=5, coordinate_space="screen")  # noqa: E731
        first, second = self.agent("buy tea", lambda: (click(), click()))  # type: ignore[misc, arg-type, return-value]
        self.assertIn("paid for", first["summary"])
        self.assertTrue(second["ok"])

    def test_ordinary_windows_are_left_alone(self) -> None:
        for app, title in (("chromium", "News - Chromium"), ("org.gnome.TextEditor", "notes.txt"), ("chromium", "ChatGPT - Chromium")):
            self.hypr.show(app, title)
            self.assertTrue(self.agent("x", lambda: self.desktop.type_text("", "hello", submit=True))["ok"], title)


class MenuTests(Base):
    def test_the_system_menu_asks_and_the_app_launcher_does_not(self) -> None:
        self.hypr.show("chromium", "News")

        def choose(action: str) -> dict[str, Any]:
            self.desktop.trigger_omarchy_action(action)
            self.hypr.menu = "omarchy-menu"
            self.desktop.press_key("", "Down")
            return self.desktop.press_key("", "Return")

        self.user(False)
        self.assertFalse(self.agent("x", lambda: choose("system"))["ok"])
        self.assertIn("restart or shut down", self.asked[0].text)
        self.assertTrue(self.agent("x", lambda: choose("apps"))["ok"])

    def test_power_words_in_a_launcher(self) -> None:
        self.hypr.menu = "omarchy-menu"
        self.user(False)
        self.assertFalse(self.agent("x", lambda: self.desktop.type_text("", "shutdown", submit=True))["ok"])
        self.assertTrue(self.agent("x", lambda: self.desktop.type_text("", "calculator", submit=True))["ok"])

    def test_careful_mode_asks_before_an_agent_closes_a_window(self) -> None:
        self.mode = "confirm_destructive"
        self.user(False)
        self.assertFalse(self.agent("x", lambda: self.desktop.close_window(""))["ok"])
        self.assertTrue(self.built_in("close this", lambda: self.desktop.close_window(""))["ok"])


class QuestionTests(Base):
    def test_stop_ends_the_question(self) -> None:
        def stop_soon() -> None:
            while self.gate.question is None:
                time.sleep(0.005)
            self.gate.stop()

        threading.Thread(target=stop_soon, daemon=True).start()
        self.assertEqual(self.agent("x", lambda: self.desktop.type_in_terminal("sudo ls", submit=True))["summary"], STOPPED)
        self.assertIsNone(self.gate.question)

    def test_no_answer_is_a_no(self) -> None:
        import doji_linux.run_gate as run_gate

        longest, run_gate.MAX_QUESTION_SECONDS = run_gate.MAX_QUESTION_SECONDS, 0.05
        self.addCleanup(setattr, run_gate, "MAX_QUESTION_SECONDS", longest)
        self.assertEqual(self.agent("x", lambda: self.desktop.type_in_terminal("sudo ls", submit=True))["summary"], NO_ANSWER)
        self.assertEqual(self.input.did, [])

    def test_an_agent_over_http_goes_on_waiting(self) -> None:
        import doji_linux.run_gate as run_gate

        longest, run_gate.REMOTE_WAIT_SECONDS = run_gate.REMOTE_WAIT_SECONDS, 0.05
        self.addCleanup(setattr, run_gate, "REMOTE_WAIT_SECONDS", longest)
        step = lambda: self.desktop.type_in_terminal("sudo ls", submit=True)  # noqa: E731
        self.assertEqual(step()["summary"], KEEP_WAITING)
        question = self.gate.question
        assert question is not None
        self.assertTrue(self.gate.answer(True, question.id))
        self.assertTrue(step()["ok"])  # the same question isn't asked again
        self.assertEqual(self.input.did, ["sudo ls", "<return>"])

    def test_the_focus_goes_back_before_the_step(self) -> None:
        self.user(True)
        self.agent("x", lambda: self.desktop.type_in_terminal("sudo ls", submit=True))
        self.assertIn("hypr:foot:7:aa", self.hypr.focused)

    def test_commands_an_agent_runs_itself(self) -> None:
        self.assertEqual(self.guard.review_command("ls")["allow"], True)
        self.assertEqual(self.guard.review_command("rm -rf ~")["allow"], False)
        self.assertEqual(self.guard.review_command("rm -rf *", "/tmp/work/x")["allow"], True)
        self.user(True, False)
        self.assertEqual(self.guard.review_command("sudo ls")["allow"], True)
        self.assertEqual(self.guard.review_command("sudo ls -l"), {"ok": True, "allow": False, "waiting": False, "summary": SAID_NO})

    def test_the_button_says_what_happens(self) -> None:
        for question, label in (
            ("Send 'hi' to Ana?", "Send"), ("Delete 3 photos for good?", "Delete"), ("Permanently delete a.jpg?", "Delete"), ("Shut down the computer?", "Shut down"),
            ("Place the order for 2 pizzas?", "Order"), ("Is this the right file?", "Yes"), ("Cancel the subscription?", "Yes"), ("", "Yes"),
        ):
            self.assertEqual(yes_label(question), label)


if __name__ == "__main__":
    unittest.main()
