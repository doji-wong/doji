"""What Doji needs on this computer, and the command that fixes it when it isn't there."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from doji_linux import __main__ as command_line
from doji_linux import config, setup_check
from doji_linux.config import DojiSettings, SettingsStore
from doji_linux.server import DojiRuntime
from doji_linux.setup_check import Check, as_text, check_agents, check_desktop, check_hotkeys, check_running, check_voice, hotkeys, report
from tests_linux.test_action_log import QuietDesktop

INPUT = SimpleNamespace(keyboard_available=lambda: True, pointer_available=lambda: True)
NO_INPUT = SimpleNamespace(keyboard_available=lambda: False, pointer_available=lambda: False)
BINDS = [
    {"description": "Ask Doji", "modmask": 65, "key": "A"},
    {"description": "Stop Doji", "modmask": 65, "key": "Escape"},
    {"description": "Talk to Doji", "modmask": 72, "key": "d"},
    {"description": "", "modmask": 64, "key": "Return"},
]


def named(checks: list[Check]) -> dict[str, Check]:
    return {check.id: check for check in checks}


def agents(installed: list[str], signed_in: dict[str, bool | None] | None = None) -> Any:
    """Pretend only these agents are on this computer."""
    found = [{"id": a, "available": a in installed, "path": None} for a in config.SUPPORTED_CODING_AGENTS]
    stack = contextlib.ExitStack()
    stack.enter_context(patch.object(setup_check, "detect_coding_agents", return_value=found))
    stack.enter_context(patch.object(config, "detect_coding_agents", return_value=found))
    stack.enter_context(patch.object(setup_check, "agent_signed_in", side_effect=lambda agent: (signed_in or {}).get(agent, True)))
    return stack


class CheckTests(unittest.TestCase):
    def test_everything_that_fails_comes_with_a_command(self) -> None:
        with patch.object(setup_check, "check_hyprland", return_value=(False, "")), patch.object(setup_check, "check_atspi", return_value=(False, "")), \
                patch.object(setup_check.shutil, "which", return_value=None), agents([]):
            checks = [
                *check_desktop(NO_INPUT, set()),
                *check_agents(DojiSettings()),
                check_hotkeys([], ""),
                *check_voice(DojiSettings(voiceMode="summaries"), {"ready": False, "fix": "setup_speech.sh"}, {"ready": False}, {}),
                check_running(Path("/nowhere"), 0.0, None),
            ]
        for check in checks:
            self.assertFalse(check.ok, check.name)
            self.assertTrue(check.fix, check.name)
            self.assertTrue(check.detail.endswith("."), check.detail)
        found = report(checks)
        self.assertFalse(found["ready"])
        self.assertRegex(found["summary"], r"^Doji needs \d+ more things\.( .* could be better\.)?$")

    def test_what_is_only_better_does_not_stop_doji(self) -> None:
        fine = Check("a", "A", True, "Fine.")
        self.assertEqual(report([fine])["summary"], "Doji has everything it needs.")
        found = report([fine, Check("b", "B", False, "Slow.", "make it fast", needed=False)])
        self.assertTrue(found["ready"])
        self.assertEqual(found["summary"], "Doji works. One thing could be better.")
        text = as_text(found)
        self.assertIn("✓ A: Fine.", text)
        self.assertIn("– B: Slow.\n      make it fast", text)
        self.assertEqual(report([fine, Check("c", "C", False, "Gone.", "x")])["summary"], "Doji needs one more thing.")

    def test_typing_into_your_own_keyboard_is_only_noticed_with_the_input_group(self) -> None:
        with patch.object(setup_check, "check_hyprland", return_value=(True, "")), patch.object(setup_check, "check_atspi", return_value=(True, "")):
            self.assertTrue(named(check_desktop(INPUT, {"mouse", "keyboard"}))["takeover"].ok)
            takeover = named(check_desktop(INPUT, {"mouse"}))["takeover"]
        self.assertFalse(takeover.ok)
        self.assertFalse(takeover.needed)
        self.assertTrue(takeover.fix.startswith("sudo usermod -aG input "))

    def test_agents(self) -> None:
        with agents([]):
            agent = named(check_agents(DojiSettings()))["agent"]
            self.assertEqual((agent.ok, agent.fix), (False, config.ADD_AGENT))
            self.assertTrue(named(check_agents(DojiSettings(backend="instant")))["agent"].ok)
            self.assertFalse(named(check_agents(DojiSettings(backend="api")))["agent"].ok)
            self.assertTrue(named(check_agents(DojiSettings(backend="api", apiModel="qwen")))["agent"].ok)
        with agents(["claude"], {"claude": False}):
            found = named(check_agents(DojiSettings(codingAgent="claude")))
            self.assertEqual((found["agent"].ok, found["agent"].fix), (False, "claude auth login"))
            self.assertEqual((found["engine"].ok, found["engine"].needed), (False, False))
            self.assertIn("codex && codex login", found["engine"].fix)
            self.assertNotIn("engine", named(check_agents(DojiSettings(codingAgent="claude", screenEngine="agent"))))
        with agents(["claude", "codex"], {"codex": False}):
            self.assertEqual(named(check_agents(DojiSettings(codingAgent="claude")))["engine"].fix, "codex login")
        with agents(["codex"]):  # it does both, so there is nothing more to say
            self.assertEqual([c.id for c in check_agents(DojiSettings(codingAgent="codex"))], ["agent"])
        with agents(["claude", "codex", "agy"], {"agy": None, "codex": False}):  # everyone with work to do must be signed in
            found = check_agents(DojiSettings(codingAgent="claude", quickAgent="codex", screenEngine="agent", screenAgent="agy"))
            self.assertEqual([(c.id, c.ok) for c in found], [("agent", True), ("agent-codex", False), ("agent-agy", True)])
        with agents(["opencode"], {"opencode": None}):
            self.assertTrue(named(check_agents(DojiSettings(codingAgent="opencode")))["agent"].ok)

    def test_hotkeys(self) -> None:
        self.assertEqual(hotkeys(BINDS), {"ask": "Super + Shift + A", "stop": "Super + Shift + Escape", "talk": "Super + Alt + D"})
        self.assertEqual(check_hotkeys(BINDS, "").detail, "Super + Shift + A asks, Super + Shift + Escape stops Doji.")
        missing = check_hotkeys([], 'o.bind("SUPER + D", "Mine", "omarchy-shell doji toggleMini")')
        self.assertEqual((missing.ok, missing.detail), (False, "There is no hotkey to stop Doji."))
        own = check_hotkeys([], "omarchy-shell doji toggleMini\n~/.config/omarchy/plugins/doji/script/stop.sh")
        self.assertEqual((own.ok, own.detail), (True, "Your own keys are set."))

    def test_voice(self) -> None:
        quiet = DojiSettings(voiceMode="off")
        self.assertEqual(check_voice(quiet, {"ready": True}, {}, hotkeys(BINDS))[0].detail, "Hold Super + Alt + D and talk.")
        self.assertEqual(len(check_voice(quiet, {"ready": True}, {}, {})), 1)
        self.assertEqual(len(check_voice(DojiSettings(voiceMode="actions"), {"ready": True}, {"ready": True}, {})), 2)

    def test_an_older_doji_is_noticed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("qml/a.qml", "doji_linux/b.py", "doji_linux/prompts/c.md"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).touch()
                os.utime(root / name, (1000, 1000))
            self.assertTrue(check_running(root, 1001, 1001).ok)
            self.assertEqual(check_running(root, 1001, 999).fix, "omarchy-restart-shell")
            self.assertTrue(check_running(root, 999, 1001).fix.endswith("start.sh"))
            self.assertTrue(check_running(root, 1001, None).needed)
            os.utime(root / "doji_linux/prompts/c.md", (2000, 2000))  # read again for every request
            self.assertTrue(check_running(root, 1001, 1001).ok)
            # The page in the browser gets its files anew each time; the shell keeps the one it shares with it.
            for name, ok in (("doji_linux/web/panel.js", True), ("qml/panel.js", False)):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).touch()
                self.assertIs(check_running(root, 1001, 1001).ok, ok, name)


class SignInTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "OPENAI_", "CLAUDE_", "CODEX_"))}
        env = patch.dict(os.environ, {**clean, "HOME": tmp.name}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        keychain = patch.object(config, "_in_keychain", return_value=False)  # the Mac's own
        keychain.start()
        self.addCleanup(keychain.stop)

    def test_the_default_agent_is_one_that_is_signed_in(self) -> None:
        found = [{"id": a, "available": a != "opencode"} for a in config.SUPPORTED_CODING_AGENTS]
        with patch.object(config, "detect_coding_agents", return_value=found), patch.object(config.subprocess, "run", side_effect=AssertionError("slow")):
            self.assertEqual(config.default_coding_agent(), "claude")
            (self.home / ".codex").mkdir()
            (self.home / ".codex/auth.json").touch()
            self.assertEqual(config.default_coding_agent(), "codex")
            (self.home / ".claude").mkdir()
            (self.home / ".claude/.credentials.json").touch()
            self.assertEqual(config.default_coding_agent(), "claude")
        with patch.object(config, "detect_coding_agents", return_value=[]):
            self.assertEqual(config.default_coding_agent(), "claude")

    def test_the_program_is_asked_when_there_is_nothing_to_find(self) -> None:
        def says(words: str) -> Any:
            return patch.object(config.subprocess, "run", return_value=SimpleNamespace(stdout=words, stderr=""))

        with says('{\n  "loggedIn": false\n}'):
            self.assertIs(config.agent_signed_in("claude"), False)
        with says('{\n  "loggedIn": true\n}'):
            self.assertIs(config.agent_signed_in("claude"), True)
        with says("Not logged in"):
            self.assertIs(config.agent_signed_in("codex"), False)
        with says("Logged in using ChatGPT"):
            self.assertIs(config.agent_signed_in("codex"), True)
        with patch.object(config.subprocess, "run", side_effect=OSError):
            self.assertIsNone(config.agent_signed_in("codex"))
        self.assertIsNone(config.agent_signed_in("agy"))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "x"}):
            self.assertIs(config.agent_signed_in("codex"), True)


@unittest.skipIf(setup_check.IS_MAC, "about Omarchy's shell; test_mac.py has the Mac's")
class RouteTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.runtime = DojiRuntime(
            settings_store=SettingsStore(path=folder / "settings.json"), desktop_service=QuietDesktop(), manifest_path=folder / "manifest.json"
        )
        self.base = self.runtime.start()
        self.addCleanup(self.runtime.stop)
        for name, value in {"hyprland_binds": BINDS, "hyprland_config": "", "check_hyprland": (True, ""), "check_atspi": (True, "")}.items():
            patched = patch.object(setup_check, name, return_value=value)
            patched.start()
            self.addCleanup(patched.stop)
        signed_in = agents(["claude", "codex"])
        self.addCleanup(signed_in.__exit__, None, None, None)
        manifest = patch.object(setup_check, "runtime_manifest_path", return_value=folder / "manifest.json")
        manifest.start()
        self.addCleanup(manifest.stop)

    def setup(self) -> dict[str, Any]:
        with urllib.request.urlopen(urllib.request.Request(self.base + "/v1/setup", headers=self.runtime.auth_headers), timeout=10) as reply:
            return json.load(reply)

    def test_only_the_shell_counts_as_doji_on_the_screen(self) -> None:
        def running() -> dict[str, Any]:
            return next(c for c in self.setup()["checks"] if c["id"] == "running")

        def connected(path: str) -> Any:
            reply = urllib.request.urlopen(urllib.request.Request(self.base + path, headers=self.runtime.auth_headers), timeout=10)
            reply.readline()  # the snapshot: it is connected
            return reply

        with connected("/v1/cursor/events"), connected("/v1/cursor/events?loaded=soon"):
            self.assertEqual(running()["detail"], "The shell doesn't show Doji.")
        with connected(f"/v1/cursor/events?loaded={time.time():.0f}"):
            self.assertTrue(running()["ok"])
            self.assertIsNotNone(self.runtime.cursor_hub.shell_loaded)

    def terminal(self, *args: str) -> tuple[int, str]:
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out):
            code = command_line.main([*args])
        return code, out.getvalue()

    def test_in_a_terminal(self) -> None:
        shell = self.runtime.cursor_hub.subscribe(shell_loaded=time.time())
        code, text = self.terminal("--check", "--wait", "5")
        self.assertIn("✓ Hotkeys: Super + Shift + A asks, Super + Shift + Escape stops Doji.", text)
        self.assertIn("✓ Agent: Claude is signed in.", text)
        self.assertEqual(code, 0 if "Doji needs" not in text else 1, text)
        self.runtime.cursor_hub.unsubscribe(shell)
        code, text = self.terminal("--check")
        self.assertEqual(code, 1)
        self.assertIn("The shell doesn't show Doji.\n      omarchy-restart-shell", text)

    def test_in_a_terminal_without_doji(self) -> None:
        self.runtime.stop()
        code, text = self.terminal("--check")
        self.assertEqual(code, 1)
        self.assertRegex(text, r"Doji isn't running\.\n      \S+/script/start\.sh")

    def test_pillow_is_missing(self) -> None:
        with patch.object(setup_check.importlib.util, "find_spec", return_value=None):
            code, text = self.terminal("--check", "--wait", "5")
            self.assertEqual(code, 1)
            self.assertIn("omarchy pkg add python-pillow", text)
            code, text = self.terminal()
        self.assertEqual(code, 3)
        # The shell shows both: the list in the settings, the sentence everywhere else.
        for_shell, sentence = text.splitlines()
        self.assertEqual(sentence, "Doji can't start, because Python can't open pictures yet. Run this in a terminal: omarchy pkg add python-pillow")
        found = json.loads(for_shell)
        self.assertFalse(found["ready"])
        self.assertEqual([c["fix"] for c in found["checks"]], ["omarchy pkg add python-pillow"])


if __name__ == "__main__":
    unittest.main()
