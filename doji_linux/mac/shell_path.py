"""The folders the user's terminal finds programs in. An app started from the Dock doesn't get them, and agents live there."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Callable

# Where the agents' own installers and Homebrew put programs.
USUAL = ("~/.local/bin", "~/.opencode/bin", "/opt/homebrew/bin", "/usr/local/bin")
_MARK = "doji-path:"


def ask_shell() -> str:
    """What the user's own shell says. Its startup files may print something too, or hang."""
    shell = os.environ.get("SHELL") or "/bin/zsh"
    try:
        said = subprocess.run(
            [shell, "-lic", f'echo "{_MARK}$(printenv PATH)"'], capture_output=True, text=True, stdin=subprocess.DEVNULL,
            timeout=5.0, start_new_session=True, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    found = re.findall(rf"{_MARK}(.*)", said)
    return found[-1].strip() if found else ""


def add(ask: Callable[[], str] = ask_shell) -> None:
    """Put those folders into this process's PATH, the user's own order first."""
    usual = [str(Path(p).expanduser()) for p in USUAL]
    folders = [*ask().split(":"), *os.environ.get("PATH", "").split(":"), *(p for p in usual if os.path.isdir(p))]
    os.environ["PATH"] = ":".join(dict.fromkeys(p for p in folders if p))
