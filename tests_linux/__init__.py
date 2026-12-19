"""The tests run where the real desktop and the user's own files cannot be reached.

Importing this takes away the names of the running Wayland and Hyprland sessions, so nothing in a test can connect to the
compositor, run `hyprctl` against it, or play a sound on the real speakers. A test that needs a compositor starts a fake one
(`fake_compositor.py`). It also gives the tests folders of their own: settings, skills and token usage that a test forgets
to put somewhere else land there, not in `~/.config/doji`. Nor can a test see who is signed in to Claude or Codex here.

`discover` imports this only with `-t .`; without it the tests run as loose files, next to the user's own.
"""

from __future__ import annotations

import atexit
import os
import shutil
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

# The tests speak of Omarchy's apps on every computer. The Mac's names have tests of their own (test_mac_screen.py).
from doji_linux.linux import hyprland  # noqa: E402

hyprland.IS_MAC, hyprland.APP_ALIASES = False, hyprland.LINUX_ALIASES
