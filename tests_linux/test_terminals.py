"""Looking inside a terminal: who reads what is typed, and is it a password? On private terminals."""

from __future__ import annotations

import os
import pty
import signal
import time
import unittest
from typing import Callable

from doji_linux.linux.terminals import Terminal, look_inside


class LookInsideTests(unittest.TestCase):
    def inside(self, *command: str, until: Callable[[Terminal], bool]) -> Terminal:
        """Start a program on a terminal of its own, the way a terminal window does, and look at it."""
        pid, master = pty.fork()
        if pid == 0:
            os.execvp(command[0], command)
        def clean() -> None:
            os.close(master)  # first, or macOS holds waitpid while the shell's output waits in the pty
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)

        self.addCleanup(clean)
        end = time.monotonic() + 5
        while not until(seen := look_inside(os.getpid())) and time.monotonic() < end:
            time.sleep(0.02)
        return seen

    def test_a_shell_runs_what_is_typed(self) -> None:
        seen = self.inside("sh", until=lambda t: t.at_prompt)
        self.assertTrue(seen.at_prompt)
        self.assertTrue(seen.runs_commands)
        self.assertFalse(seen.wants_password)

    def test_a_program_in_front_gets_the_text_itself(self) -> None:
        seen = self.inside("sh", "-mic", "cat; true", until=lambda t: t.programs == {"cat"})
        self.assertEqual((seen.programs, seen.at_prompt, seen.runs_commands), ({"cat"}, False, False))

    def test_a_hidden_prompt_wants_a_password(self) -> None:
        self.assertTrue(self.inside("sh", "-c", "stty -echo; read word", until=lambda t: t.wants_password).wants_password)

    def test_nothing_known_counts_as_a_shell(self) -> None:
        self.assertTrue(look_inside(0).runs_commands)


if __name__ == "__main__":
    unittest.main()
