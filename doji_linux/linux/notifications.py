"""Non-blocking desktop notifications via notify-send for long-running Doji tasks."""

from __future__ import annotations

import shutil
import subprocess
import threading

from ..branding import APP_NAME, LOGO_PATH


def notify_desktop(title: str, body: str, *, urgency: str = "normal") -> bool:
    """Send a desktop notification asynchronously when notify-send is installed."""
    binary = shutil.which("notify-send")
    if not binary:
        return False
    clean_title = " ".join(str(title or APP_NAME).split()).strip()[:100]
    clean_body = " ".join(str(body or "").split()).strip()[:300]
    if not clean_body:
        return False
    urg = urgency if urgency in ("low", "normal", "critical") else "normal"
    cmd = [binary, "-a", APP_NAME, "-u", urg]
    if LOGO_PATH.is_file():
        cmd.extend(["-i", str(LOGO_PATH)])
    cmd.extend([clean_title, clean_body])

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
