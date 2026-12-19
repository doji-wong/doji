"""Run by Claude Code before each of its own shell commands, file reads and edits: may it go ahead?

coding_agent_planner.py passes this script to Claude Code as a hook. Most commands are fine and
pass right here; the others go to Doji's daemon, which refuses them or asks the user (guard.py).
Without an answer from the daemon they are refused.

Before a command or an edit goes on, the files it names are copied, so the user can undo it (file_undo.py).

Usage: guard_hook.py <address of the daemon> [<folder for the copies>]   (the hook's JSON comes in on stdin)
"""

from __future__ import annotations

import http.client
import json
import os
import shlex
import sys
import time
from typing import Any

if __package__ in (None, ""):  # run as a script
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.remove(os.path.dirname(os.path.abspath(__file__)))  # our own linux/ and agent/ aren't top-level modules

from doji_linux.branding import read_runtime_manifest  # noqa: E402
from doji_linux.shell_commands import inspect, touched_paths  # noqa: E402

# A little longer than a question stays open (run_gate.MAX_QUESTION_SECONDS).
GIVE_UP_SECONDS = 140.0
_EDITS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
NO_DOJI = "Doji couldn't be asked whether this is allowed, so it was not run."


def command_of(event: dict[str, Any]) -> str:
    """What to judge: the shell command, or the file Claude wants to read."""
    given = event.get("tool_input") or {}
    if event.get("tool_name") == "Read":
        return shlex.join(["cat", str(given.get("file_path") or "")])
    return str(given.get("command") or "")


def read_api_token() -> str:
    """Read Doji's local key from env or the 0600 runtime manifest — never from command-line args."""
    if token := os.environ.get("DOJI_API_TOKEN", "").strip():
        return token
    return str(read_runtime_manifest().get("token") or "").strip()


def ask_doji(address: str, command: str, folder: str | None) -> dict[str, Any]:
    body = json.dumps({"command": command, "folder": folder})
    headers = {"Content-Type": "application/json"}
    if token := read_api_token():
        headers["Authorization"] = f"Bearer {token}"
    until = time.monotonic() + GIVE_UP_SECONDS
    while True:
        connection = http.client.HTTPConnection(address.split("//", 1)[-1].rstrip("/"), timeout=75)
        try:
            connection.request("POST", "/v1/check_command", body, headers)
            answer = json.loads(connection.getresponse().read())
        finally:
            connection.close()
        if not answer.get("waiting") or time.monotonic() > until:
            return answer


def decide(event: dict[str, Any], address: str) -> dict[str, Any] | None:
    """The hook's reply, or None to leave the decision to Claude Code."""
    command, folder = command_of(event), str(event.get("cwd") or "") or None
    if inspect(command, folder) is None:
        return None
    try:
        answer = ask_doji(address, command, folder)
    except (OSError, ValueError, http.client.HTTPException):
        answer = {"allow": False, "summary": NO_DOJI}
    allowed = answer.get("allow") is True
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow" if allowed else "deny",
            "permissionDecisionReason": "The user said yes." if allowed else str(answer.get("summary") or NO_DOJI),
        }
    }


def keep_copies(event: dict[str, Any], keep: str) -> None:
    """Copy what this step is about to change. A copy that fails never stops the step."""
    given = event.get("tool_input") or {}
    whole: list[str] = []
    if event.get("tool_name") in _EDITS:
        path = str(given.get("file_path") or given.get("notebook_path") or "")
        paths = [os.path.normpath(path)] if path.startswith("/") else []
    elif event.get("tool_name") == "Bash":
        paths, whole = touched_paths(str(given.get("command") or ""), str(event.get("cwd") or "") or None)
    else:
        return
    if paths or whole:
        from pathlib import Path

        from doji_linux.file_undo import keep_now

        keep_now(Path(keep), paths, whole)


def hook_settings(address: str, keep: str = "") -> str:
    """The settings that make Claude Code run this script."""
    command = shlex.join([sys.executable, os.path.abspath(__file__), address, *([keep] if keep else [])])
    tools = "|".join(["Bash", "Read", *(_EDITS if keep else ())])
    hook = {"type": "command", "command": command, "timeout": int(GIVE_UP_SECONDS) + 80}
    return json.dumps({"hooks": {"PreToolUse": [{"matcher": tools, "hooks": [hook]}]}})


def main() -> None:
    event = json.load(sys.stdin)
    reply = decide(event, sys.argv[1] if len(sys.argv) > 1 else "") if event.get("tool_name") not in _EDITS else None
    if len(sys.argv) > 2 and (reply is None or reply["hookSpecificOutput"]["permissionDecision"] == "allow"):
        try:
            keep_copies(event, sys.argv[2])
        except Exception:  # noqa: BLE001 - without a copy there is no undo, but the work goes on
            pass
    if reply is not None:
        print(json.dumps(reply))


if __name__ == "__main__":
    main()
