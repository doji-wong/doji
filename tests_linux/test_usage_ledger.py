"""Tests for Doji's share of the Claude plan windows (5-hour and weekly pies)."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import json
import os

from unittest.mock import patch

from doji_linux import plan_limits
from doji_linux.agent.coding_agent_planner import CodingAgentPlanner
from doji_linux.config import DojiSettings
from doji_linux.cursor_hub import CursorHub
from doji_linux.desktop_service import DesktopService
from doji_linux.usage_ledger import UsageAccumulator, UsageLedger

FIVE_H_RESET = 1_800_000_000
WEEK_RESET = 1_800_500_000


def rate_event(five_h: float, week: float, five_reset: int = FIVE_H_RESET) -> dict:
    return {
        "type": "rate_limit_event",
        "rate_limit_info": {
            "unifiedWindows": {
                "five_hour": {"utilization": five_h, "resetsAt": five_reset},
                "seven_day": {"utilization": week, "resetsAt": WEEK_RESET},
            }
        },
    }


def run(*events: dict) -> UsageAccumulator:
    acc = UsageAccumulator("claude")
    for event in events:
        acc.feed(event)
    return acc


class PlanShareTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ledger = UsageLedger(Path(self._tmp.name) / "usage.json")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def windows(self) -> dict:
        return self.ledger.summary()["limits"]["claude"]["windows"]

    def test_run_delta_counts_as_doji_share(self) -> None:
        self.ledger.record("claude", run(rate_event(0.40, 0.10), rate_event(0.46, 0.12)))
        w = self.windows()
        self.assertAlmostEqual(w["five_hour"]["utilization"], 0.46)
        self.assertAlmostEqual(w["five_hour"]["dojiUtilization"], 0.06)
        self.assertAlmostEqual(w["seven_day"]["dojiUtilization"], 0.02)

    def test_use_between_runs_is_not_doji(self) -> None:
        self.ledger.record("claude", run(rate_event(0.40, 0.10), rate_event(0.45, 0.11)))
        # The user spent 20% of the 5-hour window outside Doji before the next run.
        self.ledger.record("claude", run(rate_event(0.65, 0.15), rate_event(0.70, 0.16)))
        w = self.windows()
        self.assertAlmostEqual(w["five_hour"]["dojiUtilization"], 0.10)
        self.assertAlmostEqual(w["five_hour"]["utilization"], 0.70)
        self.assertAlmostEqual(w["seven_day"]["dojiUtilization"], 0.02)

    def test_share_restarts_when_window_resets(self) -> None:
        self.ledger.record("claude", run(rate_event(0.40, 0.10), rate_event(0.50, 0.12)))
        next_reset = FIVE_H_RESET + 5 * 3600
        self.ledger.record("claude", run(rate_event(0.01, 0.13, next_reset), rate_event(0.04, 0.14, next_reset)))
        w = self.windows()
        self.assertAlmostEqual(w["five_hour"]["dojiUtilization"], 0.03)
        # The weekly window did not reset, so its share keeps accumulating.
        self.assertAlmostEqual(w["seven_day"]["dojiUtilization"], 0.03)

    def test_rollover_mid_run_measures_from_new_window(self) -> None:
        next_reset = FIVE_H_RESET + 5 * 3600
        acc = run(rate_event(0.95, 0.10), rate_event(0.02, 0.11, next_reset), rate_event(0.05, 0.12, next_reset))
        self.ledger.record("claude", acc)
        self.assertAlmostEqual(self.windows()["five_hour"]["dojiUtilization"], 0.03)

    def test_share_never_exceeds_used(self) -> None:
        self.ledger.record("claude", run(rate_event(0.10, 0.10), rate_event(0.30, 0.20)))
        w = self.windows()
        self.assertLessEqual(w["five_hour"]["dojiUtilization"], w["five_hour"]["utilization"])

    def test_single_reading_records_zero_share(self) -> None:
        self.ledger.record("claude", run(rate_event(0.40, 0.10)))
        self.assertEqual(self.windows()["five_hour"]["dojiUtilization"], 0.0)

    def test_a_reading_after_the_run_adds_only_what_came_after_the_last_one(self) -> None:
        acc = run(rate_event(0.40, 0.10), rate_event(0.43, 0.11))
        self.ledger.record("claude", acc)
        acc.feed_plan_reading({"five_hour": {"utilization": 0.45, "resetsAt": FIVE_H_RESET}})
        self.ledger.record_plan("claude", acc)
        self.assertAlmostEqual(self.windows()["five_hour"]["dojiUtilization"], 0.05)

    def test_reading_the_plan_again_changes_the_total_and_not_doji_s_part(self) -> None:
        self.ledger.record("claude", run(rate_event(0.40, 0.10), rate_event(0.45, 0.11)))
        self.ledger.record_plan("claude", run(rate_event(0.77, 0.20)))
        w = self.windows()["five_hour"]
        self.assertAlmostEqual(w["utilization"], 0.77)
        self.assertAlmostEqual(w["dojiUtilization"], 0.05)

    def test_reset_clears_share(self) -> None:
        self.ledger.record("claude", run(rate_event(0.40, 0.10), rate_event(0.50, 0.12)))
        self.ledger.reset()
        self.assertEqual(self.ledger.summary()["limits"], {})



def agy_usage(gemini_week: float, gemini_5h: float, tp_week: float = 0.5, tp_5h: float = 1.0) -> dict:
    def bucket(bid: str, window: str, remaining: float, reset: str = "2026-12-22T05:42:22Z") -> dict:
        return {"id": bid, "window": window, "remaining_fraction": remaining, "reset_time": reset}

    return {
        "command": {
            "data": {
                "groups": [
                    {"name": "Gemini Models", "buckets": [
                        bucket("gemini-weekly", "weekly", gemini_week),
                        bucket("gemini-5h", "5h", gemini_5h, "2026-12-17T10:35:06Z"),
                    ]},
                    {"name": "Claude and GPT models", "buckets": [
                        bucket("3p-weekly", "weekly", tp_week),
                        {"id": "3p-5h", "window": "5h", "remaining_fraction": tp_5h},
                    ]},
                ]
            }
        }
    }


CLAUDE_SAYS = """You are currently using your subscription to power your Claude Code usage

Current session: 5% used · 1h 7m of 5h · resets Dec 19, 6:50pm (Asia/Manila)
Current week (all models): 1% used · day 1 of 7 · resets Dec 26, 1pm (Asia/Manila)
Current week (Fable): 40% used · resets Dec 26, 1pm (Asia/Manila)
"""


class ClaudePlanTests(unittest.TestCase):
    now = datetime(2026, 12, 19, 7, 0, tzinfo=timezone.utc)

    def test_both_windows_with_the_time_they_reset(self) -> None:
        self.assertEqual(plan_limits.parse_claude_usage(CLAUDE_SAYS, self.now), {
            "five_hour": {"utilization": 0.05, "resetsAt": 1797677400},
            "seven_day": {"utilization": 0.01, "resetsAt": 1798261200},
        })

    def test_other_ways_to_say_when(self) -> None:
        def resets(when: str, now: datetime) -> str:
            found = plan_limits.parse_claude_usage(f"Current session: 5% used · resets {when}", now)["five_hour"]["resetsAt"]
            return datetime.fromtimestamp(found, timezone.utc).strftime("%Y-%m-%d %H:%M") if found else ""

        self.assertEqual(resets("9:30pm (UTC)", self.now), "2026-12-19 21:30")
        self.assertEqual(resets("2am (UTC)", self.now), "2026-12-20 02:00")
        self.assertEqual(resets("Jan 2, 1am (UTC)", datetime(2026, 12, 30, tzinfo=timezone.utc)), "2027-01-02 01:00")
        for unknown in ("soon (UTC)", "9:30pm (Nowhere/Here)"):
            self.assertEqual(resets(unknown, self.now), "", unknown)

    def test_nothing_without_a_plan_or_without_claude(self) -> None:
        self.assertEqual(plan_limits.parse_claude_usage("Total cost: $0.55"), {})
        self.assertEqual(plan_limits.claude_reading("/no/such/claude"), {})
        self.assertEqual(plan_limits.claude_reading("/bin/echo"), {})

    def test_an_unused_window_has_no_reset_time(self) -> None:
        self.assertEqual(plan_limits.parse_claude_usage("Current session: 0% used"), {"five_hour": {"utilization": 0.0, "resetsAt": 0}})

    def test_claude_probe_does_not_mix_stream_and_usage_rounding(self) -> None:
        """rate_limit_event can report 0.08/0.17 at the exact moment `/usage` reports 9%/18%; mixing them invents +1% per run."""
        with tempfile.TemporaryDirectory() as tmp:
            ledger = UsageLedger(Path(tmp) / "usage.json")
            planner = CodingAgentPlanner(DesktopService(cursor_hub=CursorHub()), base_url_provider=lambda: "", usage_ledger=ledger)
            settings = DojiSettings(codingAgent="claude", quickAgent="claude", screenEngine="agent", screenAgent="claude")
            readings = iter([
                {"five_hour": {"utilization": 0.09, "resetsAt": FIVE_H_RESET}, "seven_day": {"utilization": 0.18, "resetsAt": WEEK_RESET}},
                {"five_hour": {"utilization": 0.09, "resetsAt": FIVE_H_RESET}, "seven_day": {"utilization": 0.18, "resetsAt": WEEK_RESET}},
                {"five_hour": {"utilization": 0.09, "resetsAt": FIVE_H_RESET}, "seven_day": {"utilization": 0.18, "resetsAt": WEEK_RESET}},
                {"five_hour": {"utilization": 0.10, "resetsAt": FIVE_H_RESET}, "seven_day": {"utilization": 0.19, "resetsAt": WEEK_RESET}},
            ])
            threads: list = []
            real_thread = __import__("threading").Thread

            def track_thread(*args, **kwargs):
                t = real_thread(*args, **kwargs)
                threads.append(t)
                return t

            def fake_run(*_args, **_kwargs):
                planner._local.usage.feed(rate_event(0.08, 0.17))
                return "Done."

            with patch.object(plan_limits, "claude_reading", side_effect=lambda *_a, **_k: next(readings)), \
                 patch.object(planner, "_run_agent", side_effect=fake_run), \
                 patch("doji_linux.agent.coding_agent_planner.shutil.which", return_value="/usr/bin/claude"), \
                 patch("doji_linux.agent.coding_agent_planner.threading.Thread", side_effect=track_thread):
                # Run 1: real usage didn't move (9%/18% before & after), even though rate_limit_event reported 0.08/0.17.
                planner.run("what is 2 + 2?", settings=settings)
                for t in list(threads):
                    t.join(timeout=5)
                w = ledger.summary()["limits"]["claude"]["windows"]
                self.assertAlmostEqual(w["five_hour"]["utilization"], 0.09)
                self.assertAlmostEqual(w["seven_day"]["utilization"], 0.18)
                self.assertAlmostEqual(w["five_hour"]["dojiUtilization"], 0.0)
                self.assertAlmostEqual(w["seven_day"]["dojiUtilization"], 0.0)

                # Run 2: real usage moved +1% on both windows -> counts +1% accurately.
                threads.clear()
                planner.run("what is 3 + 3?", settings=settings)
                for t in list(threads):
                    t.join(timeout=5)
                w = ledger.summary()["limits"]["claude"]["windows"]
                self.assertAlmostEqual(w["five_hour"]["dojiUtilization"], 0.01)
                self.assertAlmostEqual(w["seven_day"]["dojiUtilization"], 0.01)


class AntigravityPlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ledger = UsageLedger(Path(self._tmp.name) / "usage.json")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_parses_groups_as_utilisation(self) -> None:
        groups = plan_limits.parse_agy_usage(agy_usage(0.20, 1.0))
        self.assertEqual(set(groups), {"gemini", "3p"})
        self.assertAlmostEqual(groups["gemini"]["windows"]["seven_day"]["utilization"], 0.80)
        self.assertEqual(groups["3p"]["windows"]["five_hour"]["resetsAt"], 0)

    def test_share_goes_to_group_that_rose(self) -> None:
        before = plan_limits.parse_agy_usage(agy_usage(0.20, 1.0))
        after = plan_limits.parse_agy_usage(agy_usage(0.18, 0.95))
        acc = UsageAccumulator("agy")
        plan_limits.feed_agy(acc, before, after, model=None)
        self.ledger.record_plan("agy", acc)
        entry = self.ledger.summary()["limits"]["agy"]
        self.assertEqual(entry["group"], "Gemini Models")
        self.assertAlmostEqual(entry["windows"]["seven_day"]["dojiUtilization"], 0.02)
        self.assertAlmostEqual(entry["windows"]["five_hour"]["dojiUtilization"], 0.05)

    def test_model_picks_group_when_nothing_moved(self) -> None:
        snap = plan_limits.parse_agy_usage(agy_usage(0.20, 1.0))
        self.assertEqual(plan_limits.pick_agy_group(snap, snap, "claude-opus-5-5"), "3p")
        self.assertEqual(plan_limits.pick_agy_group(snap, snap, None), "gemini")

    def test_groups_keep_separate_shares(self) -> None:
        acc = UsageAccumulator("agy")
        plan_limits.feed_agy(acc, plan_limits.parse_agy_usage(agy_usage(0.20, 1.0)),
                             plan_limits.parse_agy_usage(agy_usage(0.10, 0.90)), None)
        self.ledger.record_plan("agy", acc)
        acc = UsageAccumulator("agy")
        plan_limits.feed_agy(acc, plan_limits.parse_agy_usage(agy_usage(0.10, 0.90, tp_week=0.5)),
                             plan_limits.parse_agy_usage(agy_usage(0.10, 0.90, tp_week=0.45)), None)
        self.ledger.record_plan("agy", acc)
        entry = self.ledger.summary()["limits"]["agy"]
        self.assertEqual(entry["group"], "Claude and GPT models")
        # Only this group's 5% counts, not the Gemini share from the first run.
        self.assertAlmostEqual(entry["windows"]["seven_day"]["dojiUtilization"], 0.05)

    def test_unused_window_without_reset_time_still_counts(self) -> None:
        acc = UsageAccumulator("agy")
        acc.feed_plan_reading({"five_hour": {"utilization": 0.0, "resetsAt": 0}})
        acc.feed_plan_reading({"five_hour": {"utilization": 0.04, "resetsAt": 1_800_000_000}})
        self.assertAlmostEqual(acc.plan_deltas()["five_hour"], 0.04)


class CodexPlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ledger = UsageLedger(self.root / "usage.json")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_rollout(self, thread: str, lines: list[tuple[str, float | None, float | None]]) -> None:
        day = self.root / "sessions" / "2026" / "12" / "17"
        day.mkdir(parents=True, exist_ok=True)
        rows = [{"timestamp": "2026-12-17T00:00:00.000Z", "type": "session_meta", "payload": {"id": thread}}]
        for ts, five, week in lines:
            limits = {"limit_id": "codex", "primary": None, "secondary": None}
            if five is not None:
                limits["primary"] = {"used_percent": five, "window_minutes": 300, "resets_at": 1_800_000_000}
                limits["secondary"] = {"used_percent": week, "window_minutes": 10080, "resets_at": 1_800_500_000}
            rows.append({"timestamp": ts, "type": "event_msg", "payload": {"type": "token_count", "rate_limits": limits}})
        path = day / f"rollout-2026-12-17T08-00-00-{thread}.jsonl"
        path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        last = plan_limits._epoch(lines[-1][0])
        os.utime(path, (last, last))

    def test_reads_this_runs_readings_only(self) -> None:
        thread = "01a2-thread"
        self.write_rollout(thread, [
            ("2026-12-17T07:00:00.000Z", 10.0, 50.0),  # earlier turn of a resumed thread
            ("2026-12-17T08:00:05.000Z", 20.0, 52.0),
            ("2026-12-17T08:00:09.000Z", None, None),  # "premium" entry with no windows
            ("2026-12-17T08:01:00.000Z", 26.0, 53.0),
        ])
        acc = UsageAccumulator("codex")
        acc.feed({"type": "thread.started", "thread_id": thread})
        since = plan_limits._epoch("2026-12-17T08:00:00Z")
        plan_limits.feed_codex(acc, since, root=self.root)
        self.ledger.record_plan("codex", acc)
        w = self.ledger.summary()["limits"]["codex"]["windows"]
        self.assertAlmostEqual(w["five_hour"]["utilization"], 0.26)
        self.assertAlmostEqual(w["five_hour"]["dojiUtilization"], 0.06)
        self.assertAlmostEqual(w["seven_day"]["dojiUtilization"], 0.01)

    def test_no_thread_no_readings(self) -> None:
        acc = UsageAccumulator("codex")
        plan_limits.feed_codex(acc, 0, root=self.root)
        self.assertEqual(acc.limits, {})


if __name__ == "__main__":
    unittest.main()
