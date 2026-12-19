"""The tests run where the real desktop and the user's own files cannot be reached.

Importing this takes away the names of the running Wayland and Hyprland sessions, so nothing in a test can connect to the
compositor or run `hyprctl` against it. A test that needs a compositor starts a fake one (`fake_compositor.py`). It also gives
the tests folders of their own: settings, skills and token usage that a test forgets to put somewhere else land there, not in
`~/.config/doji`. Nor can a test see who is signed in to Claude or Codex here.

No test makes a sound either: a program that plays or speaks doesn't start. On a Mac the names above don't keep one from the
speakers, and a few hundred short sounds in a minute leave its sound service stuck until the Mac restarts.

`discover` imports this only with `-t .`; without it the tests run as loose files, next to the user's own.
"""

from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import tempfile

RUNTIME_DIR = tempfile.mkdtemp(prefix="doji-test-")
os.environ["XDG_RUNTIME_DIR"] = RUNTIME_DIR
for _name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME"):
    os.environ[_name] = os.path.join(RUNTIME_DIR, _name.lower())
for _name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
    os.environ[_name] = os.path.join(RUNTIME_DIR, _name.lower())
for _name in ("WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "DISPLAY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY"):
    os.environ.pop(_name, None)
atexit.register(shutil.rmtree, RUNTIME_DIR, True)

_LOUD = {"afplay", "say", "pw-play", "paplay", "aplay", "ffplay", "mpv", "espeak-ng"}
_start = subprocess.Popen.__init__


def _start_silently(self, args, *more, **how) -> None:
    program = os.path.basename(str(args[0]) if isinstance(args, (list, tuple)) else str(args).split(" ")[0])
    if program in _LOUD:
        raise FileNotFoundError(f"A test may not start {program}: it would make a sound.")
    _start(self, args, *more, **how)


subprocess.Popen.__init__ = _start_silently  # type: ignore[method-assign]

# The tests speak of Omarchy's apps, menus and folders on every computer. A Mac's have tests of their own (test_mac_screen.py).
from doji_linux import desktop_service  # noqa: E402
from doji_linux.agent import automations  # noqa: E402
from doji_linux.linux import hyprland  # noqa: E402

automations.IS_MAC = desktop_service.IS_MAC = hyprland.IS_MAC = False
hyprland.APP_ALIASES = hyprland.LINUX_ALIASES
