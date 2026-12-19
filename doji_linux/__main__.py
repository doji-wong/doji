"""CLI entrypoint for launching the Doji Linux daemon."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time

from .branding import APP_NAME, DEFAULT_PORT, IS_MAC
from .setup_check import check_pillow, from_terminal, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Doji's daemon: it runs requests and serves the control panel")
    parser.add_argument("--host", default=os.environ.get("DOJI_HOST", "127.0.0.1"))
    # A fixed port keeps the control panel at the same address (http://127.0.0.1:4747/control).
    # DOJI_PORT=0 picks a random free port; a taken port falls back to a free one.
    parser.add_argument("--port", type=int, default=int(os.environ.get("DOJI_PORT", str(DEFAULT_PORT))))
    parser.add_argument("--check", action="store_true", help="say what Doji needs on this computer, and how to fix what is missing")
    parser.add_argument("--wait", type=float, default=0.0, metavar="SECONDS", help="with --check: how long Doji may take to start")
    args = parser.parse_args(argv)
    app = None
    if IS_MAC:
        from .mac import app_line, shell_path

        app_line.take()
        shell_path.add()
        app = app_line.line() if app_line.line().open else None
    if args.check:
        return from_terminal(args.wait)
    if missing := check_pillow():
        # For the shell (DojiService.qml): what /v1/setup would say, and it all in a sentence.
        print(json.dumps(report([missing])), flush=True)
        print(f"{missing.detail} Run this in a terminal: {missing.fix}", file=sys.stderr, flush=True)
        return 3

    from .agent.fast_engine import FastEngine
    from .server import AlreadyRunning, DojiRuntime

    runtime = DojiRuntime(host=args.host, port=args.port, fast_engine=FastEngine(), watch_input=True)
    runtime.agent.ensure_user_files()
    try:
        base_url = runtime.start(write_manifest=True)
    except AlreadyRunning as error:
        print(error, flush=True)
        return 0
    if os.environ.get("DOJI_AUTOMATIONS", "1") != "0":
        runtime.agent.automations.start()
    print(f"{APP_NAME} running at {base_url}", flush=True)
    print(f"Control panel: {base_url}/control", flush=True)
    print(f"Runtime manifest: {runtime.manifest_path}", flush=True)

    stop_flag = {"stop": False}

    def _handle_signal(_sig: int, _frame) -> None:
        stop_flag["stop"] = True

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        # Without its Mac app Doji can't do much, and the next app starts a daemon of its own.
        while not stop_flag["stop"] and (app is None or app.open):
            time.sleep(0.25)
    finally:
        runtime.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
