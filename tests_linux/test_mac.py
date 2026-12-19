"""What is different on a Mac. Most of it runs on any computer; what needs macOS itself is skipped elsewhere."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from doji_linux import __main__, clones, config, setup_check
from doji_linux.agent import prompt_library
from doji_linux.branding import BUNDLED_PROMPTS_DIR, IS_MAC
from doji_linux.linux import notifications, permissions, terminals
from doji_linux.mac import app_line, shell_path
from doji_linux.mac.windows import browser_in

from .fake_mac_app import FakeMacApp


class CoreTests(unittest.TestCase):
    def test_the_prompts_don_t_speak_of_omarchy(self) -> None:
        every = prompt_library.FALLBACK_AGENT + "".join(p.read_text() for p in BUNDLED_PROMPTS_DIR.rglob("*.md"))
        for words in prompt_library.ON_A_MAC:
            self.assertIn(words, every)   # or the prompt was changed and this one no longer fits
        with tempfile.TemporaryDirectory() as tmp, patch.object(prompt_library, "IS_MAC", True):
            library = prompt_library.PromptLibrary(user_dir=Path(tmp))
            for path in BUNDLED_PROMPTS_DIR.rglob("*.md"):
                said = library.load(str(path.relative_to(BUNDLED_PROMPTS_DIR)))
                self.assertNotRegex(said, r"(?i)omarchy|hyprland|arch linux", path.name)
            self.assertIn("own Mac", library.load("AGENT.md"))

    def test_the_browser_the_user_chose(self) -> None:
        chosen = {"LSHandlers": [{"LSHandlerURLScheme": "mailto", "LSHandlerRoleAll": "a"}, {"LSHandlerURLScheme": "https", "LSHandlerRoleAll": "com.google.chrome"}]}
        self.assertEqual(browser_in(json.dumps(chosen)), "com.google.chrome")
        for nothing in ("", "{}", "[]", '{"LSHandlers": []}'):
            self.assertEqual(browser_in(nothing), "")

    def test_programs_are_found_where_the_terminal_finds_them(self) -> None:
        with patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            shell_path.add(lambda: "/Users/me/.local/bin:/usr/bin")
            self.assertEqual(os.environ["PATH"].split(":")[:3], ["/Users/me/.local/bin", "/usr/bin", "/bin"])

    def test_a_shell_that_prints_more_than_its_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            shell = Path(tmp) / "shell"
            shell.write_text('#!/bin/sh\necho "Welcome back"\nPATH="/mine:$PATH"\nshift\neval "$1"\n')
            shell.chmod(0o755)
            with patch.dict(os.environ, {"SHELL": str(shell), "PATH": "/usr/bin:/bin"}):
                self.assertEqual(shell_path.ask_shell(), "/mine:/usr/bin:/bin")
            with patch.dict(os.environ, {"SHELL": "/no/such/shell"}):
                self.assertEqual(shell_path.ask_shell(), "")

    def test_claude_s_sign_in_is_in_the_keychain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"HOME": tmp}), patch.object(config, "_in_keychain", return_value=True) as looked:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
            with patch.object(config, "IS_MAC", True):
                self.assertTrue(config.sign_in_found("claude"))
            looked.reset_mock()
            with patch.object(config, "IS_MAC", False):
                self.assertFalse(config.sign_in_found("claude"))
            looked.assert_not_called()

    def test_notifications_come_from_the_app(self) -> None:
        app = FakeMacApp()
        self.addCleanup(app.close)
        with patch.object(notifications, "IS_MAC", True), patch.object(notifications.subprocess, "Popen", side_effect=AssertionError("no program for it")):
            self.assertFalse(notifications.notify_desktop("Doji finished", "Nobody shows this one."))
            with patch.object(app_line, "_line", app.line):
                self.assertTrue(notifications.notify_desktop("Doji finished", "Moved  3 files.\n"))
                app.line.ask("allowed")  # it answers in order, so the one before has arrived
        self.assertEqual(app.did("notify"), [{"do": "notify", "title": "Doji finished", "body": "Moved 3 files."}])

    def test_the_setup_names_nothing_from_omarchy(self) -> None:
        for allowed in ({"control": True, "pictures": True}, {"control": True, "pictures": False}, {"why": "No app."}):
            checks = setup_check.check_mac(allowed)
            self.assertTrue(setup_check.report(checks)["ready"])  # files work without the screen
            self.assertEqual([c.ok for c in checks], [True, bool(allowed.get("control")), bool(allowed.get("pictures")), True])
            self.assertNotRegex(" ".join(c.detail for c in checks), r"(?i)omarchy|hyprland")
        with patch.object(permissions, "IS_MAC", True):
            self.assertNotRegex(json.dumps(permissions.probe_permissions("http://127.0.0.1:1")), r"(?i)hyprland|omarchy pkg")

    def test_what_the_setup_says_about_talking(self) -> None:
        def talking(listening: dict, **more: bool) -> tuple[bool, str, str]:
            one = setup_check.check_voice(config.DojiSettings(), listening, {}, setup_check.MAC_KEYS, **more)[0]
            return one.ok, one.detail, one.fix

        self.assertEqual(talking({"ready": True}), (True, "Hold Control + Option + S and talk.", ""))
        self.assertEqual(talking({"ready": True}, closed=True),
                         (False, "Doji may not use the microphone yet. Hold Control + Option + S and talk: macOS asks you then.", ""))
        # There the app sets it up, so there is no command to paste.
        self.assertEqual(talking({"ready": False, "fix": "", "setupHint": "Click the dog."}), (False, "Click the dog.", ""))

    def test_the_core_ends_with_its_app(self) -> None:
        app, runtime = FakeMacApp(), Mock()
        with patch.object(__main__, "IS_MAC", True), patch.object(app_line, "take"), patch.object(app_line, "_line", app.line), \
                patch.object(shell_path, "add"), patch.object(__main__.signal, "signal"), patch.dict(os.environ, {"DOJI_AUTOMATIONS": "0"}), \
                patch("doji_linux.server.DojiRuntime", return_value=runtime), patch("doji_linux.agent.fast_engine.FastEngine"), \
                patch("builtins.print"):
            core = threading.Thread(target=__main__.main, args=(["--port", "0"],), daemon=True)
            core.start()
            core.join(0.6)
            self.assertTrue(core.is_alive())
            app.close()
            core.join(3)
        self.assertFalse(core.is_alive())
        runtime.stop.assert_called_once_with()

    def test_what_ps_says_about_a_terminal(self) -> None:
        said = "  10     1     0 ??       /System/Terminal.app/Terminal\n  20    10    22 ttys003  login\n  21    20    22 ttys003  -zsh\n  22    21    22 ttys003  /usr/bin/ssh\n"
        with patch.object(terminals.subprocess, "run", return_value=Mock(stdout=said)):
            self.assertEqual(terminals._look_inside_mac(10).programs, {"ssh"})
            self.assertEqual(terminals._look_inside_mac(99).programs, frozenset())


class CloneTests(unittest.TestCase):
    def test_a_clone_is_a_file_of_its_own(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first, second = Path(tmp) / "a", Path(tmp) / "b"
            first.write_bytes(b"x" * 100_000)
            with first.open("rb") as source:
                if not clones.clone(source.fileno(), str(second)):
                    self.assertFalse(second.exists())
                    self.assertFalse(IS_MAC, "APFS can do this")
                    return
                with self.assertRaises(FileExistsError):
                    clones.clone(source.fileno(), str(second))
            first.write_bytes(b"changed")
            self.assertEqual(second.read_bytes(), b"x" * 100_000)

    @unittest.skipUnless(IS_MAC, "only macOS locks files this way")
    def test_a_clone_of_a_locked_file_isn_t_locked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first, second = Path(tmp) / "a", Path(tmp) / "b"
            first.write_text("x")
            os.chflags(first, 2)  # type: ignore[attr-defined]
            try:
                with first.open("rb") as source:
                    self.assertTrue(clones.clone(source.fileno(), str(second)))
                second.unlink()
            finally:
                os.chflags(first, 0)  # type: ignore[attr-defined]


if __name__ == "__main__":
    unittest.main()
