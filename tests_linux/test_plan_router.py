"""Whose plan pays for a job, and who goes on when one is used up."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from doji_linux.agent.coding_agent_planner import ASK_FOR_MORE, CodingAgentPlanner
from doji_linux.agent.prompt_library import PromptLibrary
from doji_linux.config import DojiSettings, SettingsStore
from doji_linux.plan_router import choose, model_for, room, used_up
from doji_linux.usage_ledger import UsageAccumulator, UsageLedger

from .test_action_log import QuietDesktop

NOW = 1_000_000.0
FILES = "fix the bug in my python script"
SHORT = "how much disk space is left"


def plan(five: float, week: float = 0.0, *, resets: float = NOW + 900, at: float = NOW) -> dict[str, Any]:
    return {"updatedAt": at, "windows": {"five_hour": {"utilization": five, "resetsAt": resets}, "seven_day": {"utilization": week, "resetsAt": NOW + 9e5}}}


class ChooseTests(unittest.TestCase):
    def pick(self, mine: Any, other: Any, how: str = "most", **more: Any) -> str:
        move = choose("claude", ["claude", "codex"], {"claude": mine, "codex": other}, how, now=NOW, **more)
        return move.agent if move else ""

    def test_the_fuller_limit_counts(self) -> None:
        self.assertAlmostEqual(room(plan(0.2, 0.7), NOW) or 0, 0.3)
        self.assertAlmostEqual(room(plan(0.9, 0.1, resets=NOW - 1), NOW) or 0, 0.9)   # it has started again since
        for unknown in (None, {}, {"windows": {}}, plan(0.1, at=NOW - 9000)):
            self.assertIsNone(room(unknown, NOW))

    def test_most(self) -> None:
        self.assertEqual(self.pick(plan(0.8), plan(0.2)), "codex")
        self.assertEqual(self.pick(plan(0.3), plan(0.2)), "")   # not worth a move
        self.assertEqual(self.pick(plan(0.2), plan(0.8)), "")

    def test_low(self) -> None:
        self.assertEqual(self.pick(plan(0.8), plan(0.0), "low"), "")
        self.assertEqual(self.pick(plan(0.95), plan(0.5), "low"), "codex")
        self.assertEqual(self.pick(plan(0.95), plan(0.9), "low"), "")

    def test_never_and_unknown(self) -> None:
        self.assertEqual(self.pick(plan(1.0), plan(0.0), "mine"), "")
        self.assertEqual(self.pick(None, plan(0.0)), "")
        self.assertEqual(self.pick(plan(1.0), None), "")

    def test_in_a_conversation_it_stays_until_the_plan_is_used_up(self) -> None:
        self.assertEqual(self.pick(plan(0.9), plan(0.0), talking=True), "")
        self.assertEqual(self.pick(plan(0.98), plan(0.0), talking=True), "codex")

    def test_it_says_why(self) -> None:
        move = choose("claude", ["codex"], {"claude": plan(0.92), "codex": plan(0.2)}, "most", now=NOW)
        self.assertEqual(move and move.why, "Codex did this: its plan is 20% used, Claude's 92%.")

    def test_the_model_for_who_steps_in(self) -> None:
        settings = DojiSettings(codingAgent="claude", codingAgentModel="opus", quickAgent="claude", quickModel="haiku", fastModel="small")
        self.assertEqual([model_for(a, t, settings) for a in ("claude", "codex", "agy") for t in ("quick", "task")], ["haiku", "opus", "small", "", "", ""])

    def test_words_for_a_plan_that_is_used_up(self) -> None:
        self.assertTrue(used_up("You've hit your limit · resets 6pm"))
        self.assertTrue(used_up("Claude AI usage limit reached|1760000000"))
        self.assertFalse(used_up("the file limits.txt is missing"))


class InARunTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.ledger = UsageLedger(self.tmp / "usage.json")
        self.planner = CodingAgentPlanner(
            QuietDesktop(), lambda: "http://127.0.0.1:1",  # type: ignore[arg-type]
            prompts=PromptLibrary(memory_path=self.tmp / "USER.md"), usage_ledger=self.ledger,
        )
        self.settings = DojiSettings(
            codingAgent="claude", codingAgentModel="opus", quickAgent="claude", quickModel="haiku", screenEngine="agent", screenAgent="claude",
            screenModel="sonnet", fastModel="small",
        )
        self.did: list[tuple[str, str]] = []
        self.prompts: list[str] = []
        self.replies: list[Any] = []
        there = [{"id": a, "path": a, "available": True} for a in ("claude", "codex")]
        module = "doji_linux.agent.coding_agent_planner."
        for patcher in (
            patch.object(self.planner, "_run_agent", side_effect=self.agent), patch.object(self.planner, "_start_plan_probe", return_value=None),
            patch(module + "has_default_network_route", return_value=True), patch(module + "agent_signed_in", return_value=True),
            patch(module + "shutil.which", side_effect=lambda name: name), patch(module + "detect_coding_agents", return_value=there),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def agent(self, agent: str, _binary: str, prompt: str, *rest: Any) -> str:
        self.did.append((agent, rest[-1].model))
        self.prompts.append(prompt)
        reply = self.replies.pop(0) if self.replies else "Done."
        if isinstance(reply, Exception):
            raise reply
        return str(reply)

    def plans(self, **used: float) -> None:
        for agent, share in used.items():
            reading = UsageAccumulator(agent)
            reading.feed_plan_reading({"five_hour": {"utilization": share, "resetsAt": time.time() + 5000}})
            self.ledger.record_plan(agent, reading)

    def ask(self, request: str, **changes: Any) -> dict[str, Any]:
        self.did.clear()
        self.prompts.clear()
        for key, value in changes.items():
            setattr(self.settings, key, value)
        return self.planner.run(request, self.settings)

    def test_the_plan_with_more_room_does_it_and_says_so(self) -> None:
        self.plans(claude=0.9, codex=0.1)
        self.assertEqual(self.ask(FILES)["note"], "Codex did this: its plan is 10% used, Claude's 90%.")
        self.assertEqual(self.did, [("codex", "")])
        self.assertNotIn("note", self.ask(FILES, planChoice="mine"))
        self.assertEqual(self.did, [("claude", "opus")])

    def test_it_stays_with_who_knows_what_it_is_about(self) -> None:
        self.plans(claude=0.9, codex=0.1)
        self.ask(FILES)
        self.plans(claude=0.0, codex=0.6)   # Claude's plan has started again
        self.assertNotIn("note", self.ask(FILES))
        self.assertEqual(self.did[0][0], "codex")
        self.ask(FILES, codingAgent="codex", codingAgentModel="big")   # the user chose someone, so that is who it is
        self.assertEqual(self.did[0], ("codex", "big"))

    def test_a_plan_that_runs_out_halfway(self) -> None:
        self.replies = [RuntimeError("You've hit your limit · resets 6pm")]
        result = self.ask(FILES)
        self.assertEqual((result["ok"], self.did), (True, [("claude", "opus"), ("codex", "")]))
        self.assertEqual(result["note"], "Codex did this, because Claude's plan is used up.")
        self.ask("click the blue button")   # known for a while
        self.assertEqual(self.did[0][0], "codex")

    def test_when_every_plan_is_used_up_it_fails_once(self) -> None:
        self.replies = [RuntimeError("usage limit reached")] * 5
        self.assertFalse(self.ask(FILES)["ok"])
        self.assertEqual([agent for agent, _ in self.did], ["claude", "codex"])
        self.replies = [RuntimeError("usage limit reached")]
        self.planner._used_up.clear()
        self.assertFalse(self.ask(FILES, planChoice="mine")["ok"])
        self.assertEqual(len(self.did), 1)

    def test_a_short_job_that_is_too_big_moves_up(self) -> None:
        self.replies = ["NEEDS_MORE", "Done, all of it."]
        result = self.ask(SHORT)
        self.assertEqual(self.did, [("claude", "haiku"), ("claude", "opus")])
        self.assertEqual((result["summary"], result["tier"]), ("Done, all of it.", "task"))
        self.assertIn(ASK_FOR_MORE, self.prompts[0])
        self.assertNotIn(ASK_FOR_MORE, self.prompts[1])

    def test_with_one_model_there_is_nothing_to_move_up_to(self) -> None:
        self.ask(SHORT, quickModel="opus")
        self.assertNotIn(ASK_FOR_MORE, self.prompts[0])

    def test_tests_and_one_chosen_agent_never_read_or_move_plans(self) -> None:
        self.assertFalse(self.planner.reads_plans)
        self.settings.use_only("codex")
        self.assertEqual(self.settings.planChoice, "mine")

    def test_the_settings(self) -> None:
        store = SettingsStore(self.tmp / "settings.json")
        self.assertEqual((store.get().planChoice, store.get().keepFiles), ("most", True))
        store.update({"planChoice": "low", "keepFiles": 0})
        store.update({"planChoice": "cheapest"})
        again = SettingsStore(self.tmp / "settings.json").get()
        self.assertEqual((again.planChoice, again.keepFiles), ("low", False))


if __name__ == "__main__":
    unittest.main()
