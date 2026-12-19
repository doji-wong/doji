"""Stop and pause through the service, the planner and the web routes."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from typing import Any
from unittest.mock import patch

from doji_linux.agent.automations import AutomationStore
from doji_linux.agent.fast_engine import FastEngine
from doji_linux.agent.service import AgentRouteService
from doji_linux.agent.skill_memory import SkillMemory
from doji_linux.config import SettingsStore
from doji_linux.server import DojiRuntime
from doji_linux.usage_ledger import UsageLedger
from tests_linux.fake_codex import FakeCodex
from tests_linux.fake_desktop import FakeDesktop
from tests_linux.test_action_log import QuietDesktop


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.desktop = QuietDesktop()

    def service(self, codex: FakeCodex | None = None) -> AgentRouteService:
        engine = None
        if codex is not None:
            engine = FastEngine(command=["codex"], server_factory=codex.factory, is_signed_in=lambda: True, work_dir=self.dir / "work")  # type: ignore[arg-type]
            self.addCleanup(engine.close)
        service = AgentRouteService(
            desktop=self.desktop, settings_store=SettingsStore(path=self.dir / "settings.json"), base_url_provider=lambda: None,
            skill_memory=SkillMemory(path=self.dir / "skills.json"), automation_store=AutomationStore(path=self.dir / "automations.json"),
            fast_engine=engine,
        )
        service._coding.usage_ledger = UsageLedger(self.dir / "usage.json")
        return service


class ServiceTests(Base):
    def test_stopping_a_skill_does_not_start_the_agent_instead(self) -> None:
        service = self.service()
        service.create_skill("morning setup", "switch to workspace 3\nswitch to workspace 4")
        status = self.desktop.cursor.status

        def stop_at_the_second_step(cursor_id: str, label: str) -> None:
            status(cursor_id, label)
            if label.startswith("Step 2"):
                service.cancel()

        with patch.object(self.desktop.cursor, "status", side_effect=stop_at_the_second_step), \
                patch.object(service._coding, "run", side_effect=AssertionError("the agent must not start")):
            result = service.run({"prompt": "morning setup"})
        self.assertEqual((result["ok"], result["status"], result["summary"]), (False, "stopped", "Stopped after 1 step."))
        self.assertEqual(self.desktop.state.workspace, "3")

    def test_cancel_says_whether_anything_was_running(self) -> None:
        service = self.service()
        self.assertEqual(service.cancel()["summary"], "Nothing is running.")
        with service.gate.run("task"):
            self.assertEqual(service.cancel()["summary"], "Stopped.")

    def test_stop_interrupts_the_fast_engine_and_says_what_was_done(self) -> None:
        codex = FakeCodex([("act", [{"do": "workspace", "workspace": "3"}]), ("wait",), ("say", "Never said.")])
        self.desktop = FakeDesktop()  # type: ignore[assignment]
        service = self.service(codex)
        threading.Timer(0.6, service.cancel).start()
        with patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True), \
                patch("doji_linux.agent.coding_agent_planner.shutil.which", return_value="/usr/bin/claude"), \
                patch.object(service._coding, "_run_agent", side_effect=AssertionError("the agent must not start")):
            result = service.run({"prompt": "look at this page and find the button"})
        self.assertEqual((result["status"], result["summary"]), ("stopped", "Stopped after 1 step."))


class RouteTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.runtime = DojiRuntime(
            port=0, settings_store=SettingsStore(path=self.dir / "settings.json"), desktop_service=self.desktop,
            manifest_path=self.dir / "manifest.json", automation_store=AutomationStore(path=self.dir / "automations.json"),
        )
        self.url = self.runtime.start(write_manifest=False)
        self.addCleanup(self.runtime.stop)

    def call(self, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data=data, headers={"Content-Type": "application/json", **self.runtime.auth_headers})
        with urllib.request.urlopen(request, timeout=5) as reply:
            return json.loads(reply.read())

    def test_pause_resume_and_stop_over_http(self) -> None:
        self.assertEqual(self.call("/v1/agent/state")["state"], "idle")
        self.assertFalse(self.call("/v1/agent/pause", {})["ok"])
        events = self.runtime.cursor_hub.subscribe()
        self.assertEqual(events.get(timeout=1)["run"]["state"], "idle")
        with self.runtime.agent.gate.run("tidy up", can_look=True):
            self.assertEqual(self.call("/v1/agent/pause", {})["state"], "paused")
            self.assertTrue(self.call("/v1/agent/resume", {})["ok"])
            self.assertTrue(self.call("/v1/agent/cancel", {})["cancelled"])
        seen = []
        while not events.empty():
            seen.append(events.get()["state"])
        self.assertEqual(seen, ["working", "paused", "working", "stopped", "idle"])

    def test_an_action_over_http_waits_while_paused_and_is_refused_after_stop(self) -> None:
        with self.runtime.agent.gate.run("task", can_look=True):
            self.call("/v1/agent/pause", {})
            threading.Timer(0.3, lambda: self.call("/v1/agent/resume", {})).start()
            started = time.monotonic()
            first = self.call("/v1/switch_workspace", {"workspace": "3"})
            self.assertGreater(time.monotonic() - started, 0.25)
            self.assertIn("Look at the screen again", first["summary"])
            self.assertTrue(self.call("/v1/switch_workspace", {"workspace": "3"})["ok"])
            self.call("/v1/agent/cancel", {})
            self.assertIn("The user stopped Doji", self.call("/v1/switch_workspace", {"workspace": "4"})["summary"])
        self.assertEqual(self.desktop.state.workspace, "3")

    def test_the_input_watcher_is_off_unless_asked_for(self) -> None:
        self.assertIsNone(self.runtime.takeover)


if __name__ == "__main__":
    unittest.main()
