"""Tests for coding-agent plan preview: plan-only CLI flags, blocked actions, approve and run."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from doji_linux.agent.coding_agent_planner import PLAN_ONLY_PROMPT, parse_plan_steps, tier_profile
from doji_linux.config import DojiSettings
from tests_linux.test_plan_preview import Desktop, make_service

TASK = "open github in firefox, find my newest repository and add a README"


class ParseTests(unittest.TestCase):
    def test_numbered_bulleted_and_marked(self) -> None:
        steps = parse_plan_steps(
            "Sure! Here's the plan:\n1. Open Firefox\n2) **Go to github.com**\n- Type the README text (can't undo)\n\nDone."
        )
        self.assertEqual([s["text"] for s in steps], ["Open Firefox", "Go to github.com", "Type the README text"])
        self.assertEqual([s["undoable"] for s in steps], [None, None, False])

    def test_unnumbered_falls_back_to_lines_and_caps(self) -> None:
        self.assertEqual(len(parse_plan_steps("\n".join(f"step {i}" for i in range(20)))), 8)
        self.assertEqual(parse_plan_steps(""), [])

    def test_removing_the_mark_leaves_clean_punctuation(self) -> None:
        [step] = parse_plan_steps("1. Type `ls ~/Downloads` and press Return (can't undo).")
        self.assertEqual(step["text"], "Type `ls ~/Downloads` and press Return.")
        self.assertFalse(step["undoable"])


class CliFlagTests(unittest.TestCase):
    """Each CLI gets its read-only/plan mode only while planning."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.service = make_service(Path(self.tmp.name), Desktop())
        self.planner = self.service._coding
        self.cmds: list[list[str]] = []
        self.planner._stream_ndjson_cli = lambda *, cmd, **kw: self.cmds.append(cmd) or "ok"  # type: ignore[method-assign]
        self.planner.build_context_prompt = lambda *a, **k: ("PROMPT", None)  # type: ignore[method-assign]
        self.settings = DojiSettings(workspaceDir=self.tmp.name, safetyMode="auto_with_guardrails")
        self.profile = tier_profile("task", self.settings)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def build(self, agent: str, plan_only: bool) -> list[str]:
        self.cmds.clear()
        self.planner._local.plan_only = plan_only
        try:
            fn = getattr(self.planner, f"_run_{agent}")
            fn(f"/usr/bin/{agent}", "task", self.settings, None, "cid", [], [], None, self.profile)
        finally:
            self.planner._local.plan_only = False
        return self.cmds[-1]

    def test_claude(self) -> None:
        normal = self.build("claude", False)
        self.assertEqual(normal[normal.index("--permission-mode") + 1], "auto")
        plan = self.build("claude", True)
        self.assertEqual(plan[plan.index("--permission-mode") + 1], "plan")

    def test_codex(self) -> None:
        self.assertIn('sandbox_mode="workspace-write"', self.build("codex", False))
        plan = self.build("codex", True)
        self.assertIn('sandbox_mode="read-only"', plan)
        self.assertNotIn('sandbox_mode="workspace-write"', plan)

    def test_agy(self) -> None:
        self.settings.warmWorker = True
        normal = self.build("agy", False)
        self.assertIn("--dangerously-skip-permissions", normal)
        plan = self.build("agy", True)
        self.assertEqual(plan[plan.index("--mode") + 1], "plan")
        self.assertNotIn("--dangerously-skip-permissions", plan)
        self.assertNotIn("--input-format", plan, "planning never uses the warm auto-mode worker")

    def test_opencode(self) -> None:
        self.assertIn("--auto", self.build("opencode", False))
        plan = self.build("opencode", True)
        self.assertEqual(plan[plan.index("--agent") + 1], "plan")
        self.assertNotIn("--auto", plan)


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.desktop = Desktop()
        self.service = make_service(Path(self.tmp.name), self.desktop)
        self.service._settings.update({"agentPlanPreview": True})
        self.plan_calls: list[dict[str, Any]] = []
        self.run_prompts: list[str] = []
        planner = self.service._coding

        def fake_plan_run(prompt, settings, selected_window, cursor, on_delta):
            self.plan_calls.append(
                {
                    "prompt": prompt,
                    "plan_only": planner._plan_only(),
                    "tier": planner._local.tier_override,
                    "persist": settings.persistSession,
                    # The agent tries to act while planning: it must be refused.
                    "action": self.desktop.switch_workspace("9"),
                }
            )
            return {"ok": True, "summary": "1. Open Firefox\n2. Go to github.com\n3. Commit a README (can't undo)", "tier": "task"}

        def fake_run(prompt, settings, selected_window=None, cursor=None, on_delta=None, screen_context=None):
            self.run_prompts.append(prompt)
            return {"ok": True, "status": "completed", "summary": "Done.", "steps": []}

        planner._run = fake_plan_run  # type: ignore[method-assign]
        planner.run = fake_run  # type: ignore[method-assign]
        self.assertEqual(self.service.predict_tier({"prompt": TASK}), "task")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_plan_then_run(self) -> None:
        r = self.service.run({"prompt": TASK, "preview": True})
        self.assertEqual(r["status"], "needs_confirmation", r)
        [call] = self.plan_calls
        self.assertTrue(call["plan_only"])
        self.assertEqual(call["tier"], "task")
        self.assertFalse(call["persist"], "plan calls don't touch the shared session")
        self.assertEqual(call["prompt"], PLAN_ONLY_PROMPT.format(task=TASK))
        self.assertTrue(call["action"]["blocked"])
        self.assertEqual(self.desktop.acted(), [], "nothing ran while planning")
        self.assertEqual(self.service.actions.block_reason, None, "block released after planning")
        self.assertEqual(r["plan"]["source"], "agent")
        self.assertEqual(r["summary"], "Here's the agent's plan (3 steps). Run it?")
        self.assertEqual(self.service.predict_tier({"planId": r["plan"]["id"]}), "task")
        self.assertEqual(self.run_prompts, [])

        done = self.service.run({"planId": r["plan"]["id"]})
        self.assertTrue(done["ok"], done)
        [prompt] = self.run_prompts
        self.assertTrue(prompt.startswith(TASK))
        self.assertIn("approved this plan", prompt)
        self.assertIn("3. Commit a README (can't undo)", prompt)

    def test_off_by_default_and_respects_preview_off(self) -> None:
        self.service._settings.update({"agentPlanPreview": False})
        self.service.run({"prompt": TASK, "preview": True})
        self.assertEqual(self.plan_calls, [])
        self.assertEqual(len(self.run_prompts), 1)
        self.service._settings.update({"agentPlanPreview": True, "previewMode": "off"})
        self.service.run({"prompt": TASK, "preview": True})
        self.assertEqual(self.plan_calls, [])

    def test_answers_are_not_planned(self) -> None:
        self.service.run({"prompt": "what is the capital of France?", "preview": True})
        self.assertEqual(self.plan_calls, [])

    def test_failed_plan_runs_nothing(self) -> None:
        self.service._coding._run = lambda *a, **k: {"ok": False, "summary": "You are offline."}  # type: ignore[method-assign]
        r = self.service.run({"prompt": TASK, "preview": True})
        self.assertFalse(r["ok"])
        self.assertIn("nothing ran", r["summary"])
        self.assertEqual(self.run_prompts, [])
        self.assertEqual(self.service.pending_plans()["count"], 0)


if __name__ == "__main__":
    unittest.main()
