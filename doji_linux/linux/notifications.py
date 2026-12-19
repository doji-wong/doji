"""Desktop notifications for long tasks: notify-send on Linux, Doji's app on a Mac. They never hold anything up."""

from __future__ import annotations

import shutil
import subprocess
import threading

from ..branding import APP_NAME, IS_MAC, LOGO_PATH
from ..mac import app_line


def notify_desktop(title: str, body: str, *, urgency: str = "normal") -> bool:
    """Send a desktop notification asynchronously."""
    clean_title = " ".join(str(title or APP_NAME).split()).strip()[:100]
    clean_body = " ".join(str(body or "").split()).strip()[:300]
    if not clean_body:
        return False
    if IS_MAC:
        return app_line.line().tell("notify", title=clean_title, body=clean_body)  # so it comes under Doji's own name
    binary = shutil.which("notify-send")
    if not binary:
        return False
    urg = urgency if urgency in ("low", "normal", "critical") else "normal"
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
