"""The check Claude Code runs before its own shell commands, against a small stand-in for the daemon."""

from __future__ import annotations

import json
import shlex
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from doji_linux.guard_hook import NO_DOJI, decide, hook_settings


class Daemon(BaseHTTPRequestHandler):
    answers: list[dict[str, Any]] = []
    asked: list[dict[str, Any]] = []

    def do_POST(self) -> None:
        self.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        body = json.dumps(self.answers.pop(0)).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: Any) -> None:
        """Quiet."""


def bash(command: str) -> dict[str, Any]:
    return {"tool_name": "Bash", "cwd": "/srv/work", "tool_input": {"command": command}}


class GuardHookTests(unittest.TestCase):
    def setUp(self) -> None:
        Daemon.answers, Daemon.asked = [], []
        server = ThreadingHTTPServer(("127.0.0.1", 0), Daemon)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.address = f"http://127.0.0.1:{server.server_address[1]}"

    def decision(self, event: dict[str, Any], address: str = "") -> tuple[str, str]:
        reply = decide(event, address or self.address)
        assert reply is not None
        out = reply["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PreToolUse")
        return out["permissionDecision"], out["permissionDecisionReason"]

    def test_ordinary_work_passes_without_asking_anybody(self) -> None:
        for event in (bash("ls -la && git status"), {"tool_name": "Read", "tool_input": {"file_path": "/srv/work/README.md"}}):
            self.assertIsNone(decide(event, self.address))
        self.assertEqual(Daemon.asked, [])

    def test_the_user_decides_and_a_slow_answer_is_waited_for(self) -> None:
        Daemon.answers = [{"allow": False, "waiting": True, "summary": "wait"}, {"allow": True, "summary": ""}]
        self.assertEqual(self.decision(bash("sudo pacman -Syu"))[0], "allow")
        self.assertEqual(Daemon.asked, [{"command": "sudo pacman -Syu", "folder": "/srv/work"}] * 2)

    def test_a_no_reaches_the_agent_with_its_reason(self) -> None:
        Daemon.answers = [{"allow": False, "summary": "The user said no."}]
        self.assertEqual(self.decision(bash("rm -rf /srv/work")), ("deny", "The user said no."))

    def test_files_with_secrets_are_judged_like_cat(self) -> None:
        Daemon.answers = [{"allow": False, "summary": "no"}]
        self.assertEqual(self.decision({"tool_name": "Read", "tool_input": {"file_path": "/srv/my app/.env"}})[0], "deny")
        self.assertEqual(shlex.split(Daemon.asked[0]["command"]), ["cat", "/srv/my app/.env"])

    def test_without_the_daemon_risky_commands_are_refused(self) -> None:
        self.assertEqual(self.decision(bash("sudo true"), "http://127.0.0.1:9"), ("deny", NO_DOJI))

    def test_claude_code_can_run_it_as_a_program(self) -> None:
        hook = json.loads(hook_settings(self.address))["hooks"]["PreToolUse"][0]
        self.assertEqual(hook["matcher"], "Bash|Read")
        Daemon.answers = [{"allow": False, "summary": "The user said no."}]
        for command, words in (("ls", ""), ("sudo ls", "The user said no.")):
            run = subprocess.run(hook["hooks"][0]["command"], shell=True, cwd="/", input=json.dumps(bash(command)), capture_output=True, text=True, timeout=20)
            self.assertEqual((run.returncode, run.stderr), (0, ""))
            self.assertIn(words, run.stdout)
            self.assertEqual(bool(run.stdout), bool(words))


if __name__ == "__main__":
    unittest.main()
