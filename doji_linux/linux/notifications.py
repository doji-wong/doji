"""Desktop notifications for long tasks: notify-send on Linux, AppleScript on macOS. They never hold anything up."""

from __future__ import annotations

import shutil
import subprocess
import threading

from ..branding import APP_NAME, IS_MAC, LOGO_PATH

_MAC_SCRIPT = ("on run said", "display notification (item 2 of said) with title (item 1 of said)", "end run")


def notify_desktop(title: str, body: str, *, urgency: str = "normal") -> bool:
    """Send a desktop notification asynchronously."""
    binary = "/usr/bin/osascript" if IS_MAC else shutil.which("notify-send")
    if not binary:
        return False
    clean_title = " ".join(str(title or APP_NAME).split()).strip()[:100]
    clean_body = " ".join(str(body or "").split()).strip()[:300]
    if not clean_body:
        return False
    urg = urgency if urgency in ("low", "normal", "critical") else "normal"
    if IS_MAC:
        # The words go in as arguments, so nothing in them can become a part of the script.
        cmd = [binary, *(part for line in _MAC_SCRIPT for part in ("-e", line)), clean_title, clean_body]
    else:
        cmd = [binary, "-a", APP_NAME, "-u", urg, *(["-i", str(LOGO_PATH)] if LOGO_PATH.is_file() else []), clean_title, clean_body]

    def _run() -> None:
        try:
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()
    return True
