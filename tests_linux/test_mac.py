"""What is different on a Mac. Most of it runs on any computer; what needs macOS itself is skipped elsewhere."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from doji_linux import clones, config, setup_check
from doji_linux.agent import prompt_library
from doji_linux.branding import BUNDLED_PROMPTS_DIR, IS_MAC
from doji_linux.desktop_service import DesktopService
from doji_linux.linux import notifications, permissions, terminals
from doji_linux.mac import shell_path
from doji_linux.mac.windows import NOT_YET, MacWindows, browser_in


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

    def test_there_are_no_windows_yet_and_doji_says_so(self) -> None:
        desktop = DesktopService(hyprland=MacWindows())
        self.assertEqual(desktop.list_windows()["windows"], [])
        self.assertIsNone(desktop.hyprland.active_window())
        self.assertFalse(desktop.hyprland.session_locked())
        with self.assertRaisesRegex(RuntimeError, NOT_YET):
            desktop.switch_workspace("2")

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

    def test_words_never_become_a_part_of_the_notification_s_script(self) -> None:
        with patch.object(notifications, "IS_MAC", True), patch.object(notifications.subprocess, "Popen") as started, \
                patch.object(notifications.threading, "Thread", side_effect=lambda target, daemon: Mock(start=target)):
            self.assertTrue(notifications.notify_desktop("Done", '" & (do shell script "id") & "'))
        command = started.call_args.args[0]
        self.assertEqual(command[-2:], ["Done", '" & (do shell script "id") & "'])
        self.assertNotIn("do shell script", " ".join(command[:-2]))

    def test_the_setup_names_nothing_from_omarchy(self) -> None:
        self.assertTrue(setup_check.report(setup_check.check_mac())["ready"])
        with patch.object(permissions, "IS_MAC", True):
            self.assertNotRegex(json.dumps(permissions.probe_permissions("http://127.0.0.1:1")), r"(?i)hyprland|omarchy pkg")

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
