"""Windows and apps on macOS.

Not here yet: seeing and moving windows, which comes with Doji's Mac app (docs/ideas/macos.md, stage 3). Until then there are
no windows as far as Doji knows, and what would use one says so. Opening apps, files and addresses works.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any

from ..branding import CONTRACT_VERSION
from ..linux.hyprland import HyprlandBackend

NOT_YET = "Doji can't see or use windows on the Mac yet."
_HANDLERS = "~/Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist"


def _no_windows(args: list[str], timeout: float = 2.5) -> subprocess.CompletedProcess:
    """In the place of hyprctl: there is nothing to list, and nothing can be done."""
    asks = "-j" in args
    empty = "{}" if any(a in args for a in ("activewindow", "cursorpos", "activeworkspace", "layers")) else "[]"
    return subprocess.CompletedProcess(args, 0 if asks else 1, empty if asks else "", "" if asks else NOT_YET)


class MacWindows(HyprlandBackend):
    def __init__(self) -> None:
        super().__init__(_no_windows)

    def launch_command(self, cmd: str) -> None:
        subprocess.Popen(
            ["/bin/sh", "-c", cmd], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
        )

    def open_or_activate(self, query: str) -> dict[str, Any]:
        name = (query or "").strip()
        if not name:
            raise ValueError("Missing required argument: app")
        # "browser" is the user's own browser, which only an address can name.
        how = ["-a", name] if name.lower() != "browser" else ["-b", _default_browser()]
        done = subprocess.run(["/usr/bin/open", *how], capture_output=True, text=True, timeout=15.0, check=False)
        if done.returncode != 0:
            raise ValueError(f"No app on this Mac is called '{name}'.")
        return {
            "contractVersion": CONTRACT_VERSION, "ok": True, "query": name, "appName": name, "bundleID": None, "launched": True,
            "activated": True, "windows": [], "notes": [NOT_YET],
        }


def _default_browser() -> str:
    """The bundle id of the app that opens web addresses."""
    said = subprocess.run(
        ["/usr/bin/plutil", "-convert", "json", "-o", "-", os.path.expanduser(_HANDLERS)], capture_output=True, text=True, timeout=5.0, check=False
    )
    return browser_in(said.stdout) or "com.apple.Safari"


def browser_in(handlers: str) -> str:
    try:
        found = json.loads(handlers)["LSHandlers"]
    except (ValueError, KeyError, TypeError):
        return ""
    return next((str(one["LSHandlerRoleAll"]) for one in found if one.get("LSHandlerURLScheme") == "https" and one.get("LSHandlerRoleAll")), "")
