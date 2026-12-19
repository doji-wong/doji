"""Tests for plan preview: known plans shown before acting, then run, cancelled or expired."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from typing import Any

from doji_linux.agent.automations import AutomationStore
from doji_linux.agent.service import AgentRouteService
from doji_linux.agent.skill_memory import SkillMemory
from doji_linux.config import SettingsStore
from doji_linux.guard import Verdict
from doji_linux.server import DojiRuntime
from tests_linux.test_action_log import QuietDesktop as _BaseDesktop


class Desktop(_BaseDesktop):
    def music_control(self, action, *a, **k):  # type: ignore[override]
        self.state.calls.append(("music", action))
        return {"ok": True, "summary": f"Music {action}."}

    def type_text(self, window_ref, text, *a, **k):  # type: ignore[override]
        self.state.calls.append(("type", text))
        return {"ok": True, "summary": "Typed."}

    def close_window(self, window_ref, *a, **k):  # type: ignore[override]
        self.state.calls.append(("close", window_ref))
        return {"ok": True, "summary": "Closed."}

    def scroll(self, *a, **k):  # type: ignore[override]
        return {"ok": True, "summary": "Scrolled."}

    def open_url(self, *a, **k):  # type: ignore[override]
        return {"ok": True, "summary": "Opened."}

    def acted(self) -> list[tuple[Any, ...]]:
        return list(self.state.calls)


def no_agent(*a: Any, **k: Any) -> Any:
    raise AssertionError("test reached the coding agent")


def make_service(tmp: Path, desktop: Desktop) -> AgentRouteService:
    service = AgentRouteService(
        desktop=desktop,
        settings_store=SettingsStore(path=tmp / "settings.json"),
        base_url_provider=lambda: None,
        skill_memory=SkillMemory(path=tmp / "skills.json"),
        automation_store=AutomationStore(path=tmp / "automations.json"),
    )
    # Never reach a real coding agent from tests (it would spend quota and act for real).
    service._coding.run = no_agent  # type: ignore[method-assign]
    return service


class PreviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.desktop = Desktop()
        self.service = make_service(self.dir, self.desktop)
        self.service.create_skill("focus mode", "pause music\nswitch to workspace 3")
        self.service.create_skill("go three", "switch to workspace 3")
        self.service.create_skill("say hi", 'type "hi" into calc')
        self.desktop.state.focused = "calc"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def ask(self, prompt: str, **extra: Any) -> dict[str, Any]:
        return self.service.run({"prompt": prompt, "preview": True, **extra})

    def test_multi_step_skill_waits_then_runs(self) -> None:
        r = self.ask("focus mode")
        self.assertEqual(r["status"], "needs_confirmation")
        self.assertEqual(self.desktop.acted(), [], "nothing runs before Run")
        plan = r["plan"]
        self.assertEqual([s["text"] for s in plan["steps"]], ["pause music", "switch to workspace 3"])
        self.assertTrue(all(s["undoable"] for s in plan["steps"]))
        self.assertEqual(plan["source"], "learned")
        self.assertEqual(r["summary"], "Ready to run 2 steps. Run it?")
        done = self.service.run_plan(plan["id"])
        self.assertTrue(done["ok"], done)
        self.assertEqual(self.desktop.acted(), [("music", "pause"), ("switch", "3")])
        self.assertEqual(done["undoable"], 2)
        self.assertFalse(self.service.run_plan(plan["id"])["ok"], "a plan runs once")

    def test_single_safe_step_runs_right_away(self) -> None:
        r = self.ask("go three")
        self.assertNotEqual(r["status"], "needs_confirmation")
        self.assertEqual(self.desktop.acted(), [("switch", "3")])

    def test_typing_step_is_previewed_and_marked(self) -> None:
        r = self.ask("say hi")
        self.assertEqual(r["status"], "needs_confirmation")
        self.assertFalse(r["plan"]["steps"][0]["undoable"])
        self.assertIn("1 can't be undone", r["summary"])

    def test_built_in_chain_is_previewed(self) -> None:
        r = self.ask("pause music and switch to workspace 4")
        self.assertEqual(r["status"], "needs_confirmation", r)
        self.assertEqual(r["plan"]["source"], "instant")
        self.assertEqual([s["text"] for s in r["plan"]["steps"]], ["pause music", "switch to workspace 4"])
        self.service.run_plan(r["plan"]["id"])
        self.assertEqual(self.desktop.acted(), [("music", "pause"), ("switch", "4")])

    def test_typed_yes_and_no(self) -> None:
        self.ask("focus mode")
        r = self.service.run({"prompt": "Yes", "preview": True})
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(self.desktop.acted()), 2)
        self.ask("focus mode")
        c = self.service.run({"prompt": "cancel", "preview": True})
        self.assertEqual(c["status"], "cancelled")
        self.assertEqual(len(self.desktop.acted()), 2, "cancel changed nothing")
        self.assertEqual(self.service.pending_plans()["count"], 0)

    def test_modes(self) -> None:
        self.service._settings.update({"previewMode": "off"})
        self.assertNotEqual(self.ask("focus mode")["status"], "needs_confirmation")
        self.service._settings.update({"previewMode": "always"})
        self.assertEqual(self.ask("go three")["status"], "needs_confirmation")
        self.service._settings.update({"previewMode": "sometimes"})  # invalid: ignored
        self.assertEqual(self.service._settings.get().previewMode, "always")

    def test_no_preview_without_the_flag_or_when_unattended(self) -> None:
        self.assertNotEqual(self.service.run({"prompt": "focus mode"})["status"], "needs_confirmation")
        r = self.service.run({"prompt": "focus mode", "preview": True, "unattended": True, "automationId": "a1"})
        self.assertNotEqual(r["status"], "needs_confirmation")
        self.assertEqual(len(self.desktop.acted()), 4)

    def test_steps_that_lose_nothing_run_right_away(self) -> None:
        for prompt in ("scroll down", "open wikipedia.org"):
            self.assertNotEqual(self.ask(prompt)["status"], "needs_confirmation", prompt)

    def test_every_built_in_command_that_loses_something_is_previewed(self) -> None:
        for prompt, text in (
            ("close this window", "close “Calculator”"),
            ("press Return", "press Return"),
            ("type hello in this window", 'type "hello" into “Calculator”'),
            ("close tab", "close the current tab"),
        ):
            r = self.ask(prompt)
            self.assertEqual(r["status"], "needs_confirmation", prompt)
            self.assertIs(r["plan"]["steps"][0]["undoable"], False, prompt)
            self.assertIn(text, r["plan"]["steps"][0]["text"])
        self.assertEqual(self.desktop.acted(), [])

    def test_this_window_stays_the_one_that_was_meant(self) -> None:
        plan = self.ask("close this window")["plan"]
        self.desktop.state.focused = "firefox"  # the mouse went over another window on its way to Run
        self.assertTrue(self.service.run_plan(plan["id"])["ok"])
        self.assertEqual(self.desktop.acted(), [("focus", "calc"), ("close", "calc")])

    def test_a_command_about_the_captured_screen_is_previewed_too(self) -> None:
        self.service.screen.get = lambda _id: {"id": "c1", "window": {"windowID": "firefox", "title": "Firefox"}}  # type: ignore[method-assign, assignment]
        r = self.ask("close this", contextId="c1")
        self.assertEqual(r["status"], "needs_confirmation", r)
        self.assertIn("Firefox", r["plan"]["steps"][0]["text"])

    def test_a_skill_started_from_the_panel_shows_its_steps_first(self) -> None:
        skill = self.service._skills.match("say hi")
        assert skill is not None
        held = self.service.run_skill(skill.skill.id, preview=True)
        self.assertEqual(held["status"], "needs_confirmation")
        self.assertEqual(self.desktop.acted(), [])
        self.assertTrue(self.service.run_plan(held["plan"]["id"])["ok"])
        self.assertEqual(self.desktop.acted(), [("type", "hi")])

    def test_teaching_a_shortcut_is_not_previewed(self) -> None:
        r = self.ask("when I say lights out, pause music and switch to workspace 9")
        self.assertNotEqual(r["status"], "needs_confirmation")
        self.assertEqual(self.desktop.acted(), [])
        self.assertIsNotNone(self.service._skills.match("lights out"))

    def test_expired_plan(self) -> None:
        r = self.ask("focus mode")
        self.service._pending_plans[r["plan"]["id"]]["plan"]["expiresAt"] = 0
        done = self.service.run_plan(r["plan"]["id"])
        self.assertFalse(done["ok"])
        self.assertIn("expired", done["summary"])
        self.assertEqual(self.desktop.acted(), [])

    def test_latest_plan_wins_and_old_ones_are_capped(self) -> None:
        ids = [self.ask("focus mode")["plan"]["id"] for _ in range(7)]
        self.assertEqual(self.service.pending_plans()["count"], 5)
        self.assertEqual(self.service._latest_plan_id(), ids[-1])


class RefusedStepTests(unittest.TestCase):
    """A step the guard doesn't let through ends the run; the agent is not asked to do it instead."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.desktop = Desktop()
        self.service = make_service(Path(tmp.name), self.desktop)
        self.events = self.desktop.cursor.subscribe()
        self.verdict = Verdict("ask", "Send this?", "", "Send", about="send")
        self.service.guard._judge = lambda _tool, _args: self.verdict  # type: ignore[method-assign]

    def ended(self) -> dict[str, Any]:
        found: dict[str, Any] = {}
        while not self.events.empty():
            event = self.events.get_nowait()
            found = event if event["type"] == "finish_run" else found
        return found

    def answer_with(self, yes: bool) -> None:
        def wait_and_answer() -> None:
            until = time.monotonic() + 3
            while not self.service.answer(yes)["ok"] and time.monotonic() < until:
                time.sleep(0.01)

        thread = threading.Thread(target=wait_and_answer, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 4)

    def test_a_no_is_no_failure(self) -> None:
        self.answer_with(False)
        r = self.service.run({"prompt": "switch to workspace 4"})
        self.assertEqual((r["ok"], r["status"], r["summary"]), (False, "cancelled", "Cancelled. You said no."))
        self.assertTrue(self.ended()["cancelled"])
        self.assertEqual(self.desktop.acted(), [])

    def test_a_refusal_says_why(self) -> None:
        self.verdict = Verdict("refuse", "Doji doesn't do that.")
        r = self.service.run({"prompt": "switch to workspace 4"})
        self.assertEqual((r["status"], r["summary"]), ("failed", "Doji doesn't do that."))
        self.assertFalse(self.ended()["cancelled"])

    def test_a_typed_yes_answers_the_open_question(self) -> None:
        done: list[dict[str, Any]] = []
        thread = threading.Thread(target=lambda: done.append(self.service.run({"prompt": "switch to workspace 4"})), daemon=True)
        thread.start()
        until = time.monotonic() + 3
        while self.service.gate.question is None and time.monotonic() < until:
            time.sleep(0.01)
        self.assertEqual(self.service.run({"prompt": "yes", "preview": True})["summary"], "Going on.")
        thread.join(5)
        self.assertTrue(done[0]["ok"])
        self.assertEqual(self.desktop.acted(), [("switch", "4")])


class HttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.desktop = Desktop()
        self.runtime = DojiRuntime(
            settings_store=SettingsStore(path=tmp / "settings.json"),
            desktop_service=self.desktop,
            manifest_path=tmp / "manifest.json",
            automation_store=AutomationStore(path=tmp / "automations.json"),
        )
        self.runtime.agent._skills = SkillMemory(path=tmp / "skills.json")
        self.runtime.agent._coding.run = no_agent  # type: ignore[method-assign]
        self.runtime.agent.create_skill("focus mode", "pause music\nswitch to workspace 3")
        self.base = self.runtime.start(write_manifest=False)

    def tearDown(self) -> None:
        self.runtime.stop()
        self.tmp.cleanup()

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **self.runtime.auth_headers}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read())

    def test_routes(self) -> None:
        held = self.runtime.agent.run({"prompt": "focus mode", "preview": True})
        with urllib.request.urlopen(urllib.request.Request(self.base + "/v1/agent/plans", headers=self.runtime.auth_headers), timeout=5) as resp:
            self.assertEqual(json.loads(resp.read())["plans"][0]["id"], held["plan"]["id"])
        cancelled = self._post("/v1/agent/plans/cancel", {"planId": held["plan"]["id"]})
        self.assertEqual(cancelled["status"], "cancelled")
        again = self.runtime.agent.run({"prompt": "focus mode", "preview": True})
        ran = self._post("/v1/agent/plans/run", {"planId": again["plan"]["id"]})
        self.assertTrue(ran["ok"], ran)
        self.assertEqual(self.desktop.acted(), [("music", "pause"), ("switch", "3")])


if __name__ == "__main__":
    unittest.main()
