"""Tests for long-running Doji tasks: unlimited timeout, inactivity watchdog, SSE keepalive, and notifications."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from doji_linux.agent import service as agent_service_mod
from doji_linux.agent.coding_agent_planner import CodingAgentPlanner, tier_profile
from doji_linux.config import DojiSettings, SettingsStore
from doji_linux.desktop_service import DesktopService
from doji_linux.server import DojiRuntime
from doji_linux.usage_ledger import UsageLedger


class _MinimalDesktop(DesktopService):
    def __init__(self) -> None:
        super().__init__()

    def list_apps(self) -> dict:
        return {"apps": [], "frontmostApp": None}

    def observe_desktop(self, selected_window=None, max_nodes=500, image_mode="path") -> dict:
        return {"apps": [], "windows": [], "frontmostWindow": None, "screenshot": None, "tree": None}


def _write_fake_cli(directory: Path, name: str, body: str) -> str:
    script = directory / name
    script.write_text(f"#!{sys.executable}\nimport sys\nif sys.argv[1:] == ['once']:\n    sys.exit()\n{body}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    subprocess.run([script, "once"], check=True)  # macOS takes seconds to check a program the first time it starts
    return str(script)


class TestLongTaskSettings(unittest.TestCase):
    def test_defaults_are_unlimited_and_caps_allow_multi_hour_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(path=Path(tmp) / "settings.json")
            s = store.get()
            self.assertEqual(s.timeoutSeconds, 0)
            self.assertEqual(s.inactivityTimeoutSeconds, 0)

            # 4-hour timeout, 1-hour inactivity safeguard, 250 steps
            s = store.update({"timeoutSeconds": 14400, "inactivityTimeoutSeconds": 3600, "maxSteps": 250})
            self.assertEqual(s.timeoutSeconds, 14400)
            self.assertEqual(s.inactivityTimeoutSeconds, 3600)
            self.assertEqual(s.maxSteps, 250)

            # Caps at 24h and 500 steps
            s = store.update({"timeoutSeconds": 999999, "inactivityTimeoutSeconds": 999999, "maxSteps": 9999})
            self.assertEqual(s.timeoutSeconds, 86400)
            self.assertEqual(s.inactivityTimeoutSeconds, 86400)
            self.assertEqual(s.maxSteps, 500)

    def test_tier_profile_propagates_unlimited_and_inactivity_timeout(self) -> None:
        s = DojiSettings(timeoutSeconds=0, inactivityTimeoutSeconds=600)
        p = tier_profile("task", s)
        self.assertEqual(p.timeout, 0)
        self.assertEqual(p.inactivity_timeout, 600)


class TestInactivityWatchdog(unittest.TestCase):
    def test_inactivity_watchdog_kills_silent_process(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_cli = _write_fake_cli(
                Path(tmp),
                "claude",
                "import time; time.sleep(30)",
            )
            planner = CodingAgentPlanner(
                _MinimalDesktop(), lambda: "http://127.0.0.1:1", usage_ledger=UsageLedger(Path(tmp) / "usage.json")
            )
            settings = DojiSettings(
                codingAgent="claude",
                timeoutSeconds=0,
                inactivityTimeoutSeconds=1,
                workspaceDir=tmp,
            )
            with mock.patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True), \
                 mock.patch("shutil.which", return_value=fake_cli):
                res = planner.run("scrape all products", settings=settings)

            self.assertFalse(res["ok"])
            self.assertIn("Claude was silent for 1 second", res["summary"])

    def test_inactivity_watchdog_allows_active_progress_past_inactivity_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Emits progress every 0.35 s for ~1.4 s total — longer than inactivityTimeoutSeconds=1,
            # so it MUST complete because activity keeps resetting the watchdog.
            fake_cli = _write_fake_cli(
                Path(tmp),
                "claude",
                (
                    "import json, sys, time\n"
                    "for i in range(4):\n"
                    "    print(json.dumps({'type': 'content_block_delta', 'delta': {'text': f'page {i} '}}), flush=True)\n"
                    "    time.sleep(0.35)\n"
                    "print(json.dumps({'type': 'result', 'result': 'Scraped 4 pages.'}), flush=True)\n"
                ),
            )
            planner = CodingAgentPlanner(
                _MinimalDesktop(), lambda: "http://127.0.0.1:1", usage_ledger=UsageLedger(Path(tmp) / "usage.json")
            )
            settings = DojiSettings(
                codingAgent="claude",
                timeoutSeconds=0,
                inactivityTimeoutSeconds=1,
                workspaceDir=tmp,
            )
            with mock.patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True), \
                 mock.patch("shutil.which", return_value=fake_cli):
                res = planner.run("scrape 4 pages", settings=settings)

            self.assertTrue(res["ok"], res)
            self.assertEqual(res["summary"], "Scraped 4 pages.")


class TestSSEKeepaliveAndNotifications(unittest.TestCase):
    def test_agent_ask_sse_emits_keepalive_during_long_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_store = SettingsStore(path=Path(tmp) / "settings.json")
            runtime = DojiRuntime(
                host="127.0.0.1",
                port=0,
                settings_store=settings_store,
                manifest_path=Path(tmp) / "runtime-manifest.json",
            )
            runtime.ask_keepalive_seconds = 0.08
            base_url = runtime.start(write_manifest=False)
            try:
                def slow_run(body, on_delta=None):
                    time.sleep(0.28)
                    if on_delta:
                        on_delta("Working...")
                    return {"ok": True, "summary": "Finished long scrape.", "steps": [], "warnings": []}

                with mock.patch.object(runtime.agent, "predict_tier", return_value="task"), \
                     mock.patch.object(runtime.agent, "run", side_effect=slow_run):
                    req = urllib.request.Request(
                        f"{base_url}/v1/agent/ask",
                        data=json.dumps({"prompt": "scrape everything"}).encode("utf-8"),
                        headers={"Content-Type": "application/json", **runtime.auth_headers},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        raw = resp.read().decode("utf-8")

                self.assertIn(": keepalive", raw)
                frames = [
                    json.loads(line[5:].strip())
                    for line in raw.splitlines()
                    if line.startswith("data:")
                ]
                self.assertEqual([f["type"] for f in frames], ["start", "delta", "done"])
                self.assertEqual(frames[-1]["result"]["summary"], "Finished long scrape.")
            finally:
                runtime.stop()

    def test_long_run_triggers_desktop_notification_and_short_run_does_not(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(path=Path(tmp) / "settings.json")
            svc = agent_service_mod.AgentRouteService(
                desktop=_MinimalDesktop(),
                settings_store=store,
                base_url_provider=lambda: "http://127.0.0.1:1",
            )
            with mock.patch.object(
                svc._coding,
                "run",
                return_value={"ok": True, "status": "completed", "summary": "Scraped 500 rows.", "steps": [], "warnings": []},
            ), mock.patch.object(agent_service_mod, "notify_desktop") as mock_notify:
                # Short run (< threshold): no desktop notification
                with mock.patch.object(agent_service_mod, "LONG_RUN_NOTIFY_SECONDS", 15.0):
                    svc.run({"prompt": "quick task"})
                mock_notify.assert_not_called()

                # Long run (>= threshold): triggers desktop notification
                with mock.patch.object(agent_service_mod, "LONG_RUN_NOTIFY_SECONDS", 0.0):
                    svc.run({"prompt": "long scrape task"})
                mock_notify.assert_called_once()
                args, kwargs = mock_notify.call_args
                self.assertEqual(args[0], "Doji finished")
                self.assertEqual(args[1], "Scraped 500 rows.")

    def test_a_long_run_the_user_stopped_sends_no_notification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc = agent_service_mod.AgentRouteService(
                desktop=_MinimalDesktop(),
                settings_store=SettingsStore(path=Path(tmp) / "settings.json"),
                base_url_provider=lambda: "http://127.0.0.1:1",
            )
            stopped = {"ok": False, "status": "stopped", "summary": "Stopped after 3 steps.", "steps": [], "warnings": []}
            with mock.patch.object(svc._coding, "run", return_value=stopped), mock.patch.object(
                agent_service_mod, "notify_desktop"
            ) as mock_notify, mock.patch.object(agent_service_mod, "LONG_RUN_NOTIFY_SECONDS", 0.0):
                svc.run({"prompt": "long scrape task"})
                mock_notify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
