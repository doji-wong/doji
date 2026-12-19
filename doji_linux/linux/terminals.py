"""What is going on inside a terminal window: which program has the keyboard, and whether it wants a password.

Read from /proc and from the terminal's settings; nothing is typed or changed. Programs inside tmux
or on another computer can't be seen: there the outer program (tmux, ssh) is reported.
"""

from __future__ import annotations

import os
import termios
from dataclasses import dataclass
from pathlib import Path

SHELLS = frozenset({"sh", "bash", "zsh", "fish", "dash", "ksh", "nu"})
# Programs that pass what is typed on to a shell.
CARRIERS = frozenset({"ssh", "mosh-client", "tmux", "tmux: client", "screen", "zellij", "sudo", "su", "doas", "docker", "podman", "distrobox", "machinectl"})


@dataclass(frozen=True)
class Terminal:
    """The programs in front, one for each tab or split the window's process has."""

    programs: frozenset[str] = frozenset()
    wants_password: bool = False

    @property
    def at_prompt(self) -> bool:
        """A shell waits for a command."""
        return bool(self.programs & SHELLS)

    @property
    def runs_commands(self) -> bool:
        """What is typed and ended with Return may run as a command. Also true when nothing is known."""
        return not self.programs or bool(self.programs & (SHELLS | CARRIERS))


def _stat(pid: int) -> tuple[str, int, int] | None:
    """(name, parent, process group that has the keyboard) of a process."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    name = text[text.index("(") + 1 : text.rindex(")")]
    fields = text[text.rindex(")") + 2 :].split()
    return name, int(fields[1]), int(fields[5])


def _hides_typing(pid: int) -> bool:
    """Line by line and without showing what is typed: that is how programs read a password."""
    try:
        tty = os.readlink(f"/proc/{pid}/fd/0")
        if not tty.startswith("/dev/pts/"):
            return False
        fd = os.open(tty, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        local = termios.tcgetattr(fd)[3]
    except termios.error:
        return False
    finally:
        os.close(fd)
    return bool(local & termios.ICANON) and not local & termios.ECHO


def look_inside(window_pid: int) -> Terminal:
    """The state of the terminal whose window belongs to this process."""
    if window_pid <= 0:
        return Terminal()
    programs: set[str] = set()
    password = False
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        stat = _stat(int(entry))
        if stat is None or stat[1] != window_pid or stat[2] <= 0:
            continue
        front = _stat(stat[2])
        if front is not None:
            programs.add(front[0])
        password = password or _hides_typing(int(entry))
    return Terminal(frozenset(programs), password)
