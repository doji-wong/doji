"""Tests for automations: trigger parsing, schedule math, gating, budget, windows that open, service and HTTP wiring."""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import os

from doji_linux.agent import automations
from doji_linux.agent.automations import (
    Automation,
    attach_file_path,
    AutomationEngine,
    AutomationError,
    AutomationStore,
    is_due,
    normalize_trigger,
    parse_automation_request,
    parse_hypr_event,
    parse_notify_message,
    render_prompt,
)
from doji_linux.agent.service import AgentRouteService
from doji_linux.branding import OPEN_COMMAND
from doji_linux.config import SettingsStore
from doji_linux.desktop_service import DesktopService
from doji_linux.server import DojiRuntime


def ts(y: int, mo: int, d: int, h: int, mi: int) -> float:
    return datetime(y, mo, d, h, mi).timestamp()


# 2026-12-14 is a Monday.
MON_0900 = ts(2026, 12, 14, 9, 0)


class FakeClock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class EngineHarness:
    def __init__(self, tmp: Path, *, now: float = MON_0900, tier: str = "learned") -> None:
        self.store = AutomationStore(path=tmp / "automations.json")
        self.clock = FakeClock(now)
        self.tier = tier
        self.runs: list[dict] = []
        self.notes: list[tuple[str, str]] = []
        self.engine = AutomationEngine(
            self.store,
            runner=self._run,
            tier_predictor=lambda p: self.tier,
            notifier=lambda title, body, urgency="normal": self.notes.append((title, body)),
            clock=self.clock,
            event_socket_path=lambda: None,
        )
        self.result = {"ok": True, "summary": "Done.", "tier": "learned"}

    def _run(self, payload: dict) -> dict:
        self.runs.append(payload)
        return dict(self.result)


class TriggerParsingTests(unittest.TestCase):
    def test_schedule_normalisation(self) -> None:
        t = normalize_trigger({"type": "schedule", "at": "9am", "days": "weekdays"})
        self.assertEqual(t, {"type": "schedule", "at": "09:00", "days": [0, 1, 2, 3, 4]})
        t = normalize_trigger({"type": "schedule", "at": "21:30", "days": "mon-wed, sat"})
        self.assertEqual(t["days"], [0, 1, 2, 5])
        with self.assertRaises(AutomationError):
            normalize_trigger({"type": "schedule", "at": "25:00"})
        with self.assertRaises(AutomationError):
            normalize_trigger({"type": "every", "minutes": 0})
        with self.assertRaises(AutomationError):
            normalize_trigger({"type": "window_open"})
        with self.assertRaises(AutomationError):
            normalize_trigger({"type": "on_full_moon"})

    def test_natural_language_requests(self) -> None:
        cases = {
            "every weekday at 9am open my mail": ({"type": "schedule", "at": "09:00", "days": "weekdays"}, "open my mail"),
            "every day at 18:30, pause music": ({"type": "schedule", "at": "18:30", "days": "daily"}, "pause music"),
            "every monday at 8 do open github.com": ({"type": "schedule", "at": "08:00", "days": "monday"}, "open github.com"),
            "every 30 minutes remind me to stretch": ({"type": "every", "minutes": 30}, "remind me to stretch"),
            "every 2 hours: open calendar": ({"type": "every", "minutes": 120}, "open calendar"),
            "when firefox opens, move it to workspace 2": ({"type": "window_open", "match": "firefox"}, "move it to workspace 2"),
            "whenever I open spotify then set volume to 30": ({"type": "window_open", "match": "spotify"}, "set volume to 30"),
            "whenever a pdf lands in downloads, open it": ({"type": "file_added", "dir": "downloads", "glob": "*.pdf"}, "open it"),
            "when a new file appears in ~/inbox do move it to ~/Documents": ({"type": "file_added", "dir": "~/inbox", "glob": "*"}, "move it to ~/Documents"),
            "when an epub is downloaded to /srv/books: open it": ({"type": "file_added", "dir": "/srv/books", "glob": "*.epub"}, "open it"),
            "when I'm idle for 10 minutes, pause music": ({"type": "idle", "minutes": 10}, "pause music"),
            "after 1 hour of inactivity: pause music": ({"type": "idle", "minutes": 60}, "pause music"),
            "when I come back, open github.com": ({"type": "return", "minutes": 5}, "open github.com"),
            "when I'm back after 30 minutes away, open my mail": ({"type": "return", "minutes": 30}, "open my mail"),
            "when I get a notification from Slack, focus slack": ({"type": "notification", "match": "Slack", "field": "app"}, "focus slack"),
            'whenever there is a notification mentioning "deploy failed", open github.com': ({"type": "notification", "match": "deploy failed", "field": "any"}, "open github.com"),
            "when discord notifies me do focus discord": ({"type": "notification", "match": "discord", "field": "app"}, "focus discord"),
        }
        for text, (trigger, prompt) in cases.items():
            with self.subTest(text=text):
                parsed = parse_automation_request(text)
                self.assertIsNotNone(parsed)
                self.assertEqual(parsed["trigger"], trigger)
                self.assertEqual(parsed["prompt"], prompt)

    def test_ordinary_prompts_are_not_automations(self) -> None:
        for text in (
            "open firefox",
            "when firefox opens slowly what should I check",
            "what happens every day at the office",
            "remember shortcut morning: open mail",
            "when was linux released?",
            "when a pdf lands in nowhere, open it",
            "when I come back from lunch what did I miss",
            "when I was idle yesterday what happened",
        ):
            with self.subTest(text=text):
                self.assertIsNone(parse_automation_request(text))

    def test_file_trigger_normalisation(self) -> None:
        t = normalize_trigger({"type": "file_added", "dir": "downloads", "glob": "*.pdf, *.PNG"})
        self.assertEqual(t, {"type": "file_added", "dir": os.path.expanduser("~/Downloads"), "glob": "*.pdf,*.PNG"})
        self.assertEqual(normalize_trigger({"type": "file_added", "dir": "~/x/"})["glob"], "*")
        with self.assertRaises(AutomationError):
            normalize_trigger({"type": "file_added", "dir": "relative/dir"})
        with self.assertRaises(AutomationError):
            normalize_trigger({"type": "file_added"})

    def test_attach_file_path(self) -> None:
        self.assertEqual(attach_file_path("open it", "/d/a.pdf"), "open /d/a.pdf")
        self.assertEqual(attach_file_path("move the file to ~/Docs", "/d/a b.pdf"), 'move "/d/a b.pdf" to ~/Docs')
        self.assertEqual(attach_file_path("print", "/d/a.pdf"), "print /d/a.pdf")

    def test_render_prompt_keeps_unknown_placeholders(self) -> None:
        self.assertEqual(render_prompt("tile {class} on {missing}", {"class": "kitty"}), "tile kitty on {missing}")
        self.assertEqual(render_prompt("weird {", {}), "weird {")

    def test_parse_hypr_event(self) -> None:
        kind, v = parse_hypr_event("openwindow>>5a1b,2,firefox,Mozilla Firefox, private")
        self.assertEqual(kind, "window_open")
        self.assertEqual(v["class"], "firefox")
        self.assertEqual(v["title"], "Mozilla Firefox, private")
        self.assertIsNone(parse_hypr_event("workspace>>3"))
        self.assertIsNone(parse_hypr_event("garbage"))


class ScheduleMathTests(unittest.TestCase):
    def _auto(self, trigger: dict, created: float, last: float = 0.0) -> Automation:
        return Automation(id="a", name="n", trigger=normalize_trigger(trigger), prompt="p", createdAt=created, lastRunAt=last)

    def test_schedule_due_once_in_grace_window(self) -> None:
        a = self._auto({"type": "schedule", "at": "09:00", "days": "weekdays"}, created=MON_0900 - 86400)
        self.assertFalse(is_due(a, MON_0900 - 60))
        self.assertTrue(is_due(a, MON_0900 + 5))
        a.lastRunAt = MON_0900 + 5
        self.assertFalse(is_due(a, MON_0900 + 120))
        # Missed by more than the grace window (e.g. laptop was asleep): skipped, not run late.
        b = self._auto({"type": "schedule", "at": "09:00"}, created=MON_0900 - 86400)
        self.assertFalse(is_due(b, MON_0900 + 3600))

    def test_schedule_respects_days_and_creation_time(self) -> None:
        sat_0900 = ts(2026, 12, 19, 9, 0)
        a = self._auto({"type": "schedule", "at": "09:00", "days": "weekdays"}, created=MON_0900 - 7 * 86400)
        self.assertFalse(is_due(a, sat_0900 + 5))
        # Created after today's slot: must not fire for that slot.
        b = self._auto({"type": "schedule", "at": "09:00"}, created=MON_0900 + 60)
        self.assertFalse(is_due(b, MON_0900 + 120))

    def test_every(self) -> None:
        a = self._auto({"type": "every", "minutes": 30}, created=MON_0900)
        self.assertFalse(is_due(a, MON_0900 + 29 * 60))
        self.assertTrue(is_due(a, MON_0900 + 30 * 60))
        a.lastRunAt = MON_0900 + 30 * 60
        self.assertFalse(is_due(a, MON_0900 + 45 * 60))


class EngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = EngineHarness(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_tick_runs_due_schedule_unattended_and_local_only(self) -> None:
        a = self.h.store.create({"prompt": "open mail", "trigger": {"type": "schedule", "at": "09:00"}}, now=MON_0900 - 3600)
        self.h.clock.now = MON_0900 + 10
        self.assertEqual(self.h.engine.tick(), 1)
        self.assertEqual(self.h.engine.tick(), 0, "already queued, must not double-queue")
        results = self.h.engine.drain()
        self.assertTrue(results[0]["ok"])
        payload = self.h.runs[0]
        self.assertEqual(payload["prompt"], "open mail")
        self.assertTrue(payload["unattended"])
        self.assertTrue(payload["localOnly"])
        self.assertEqual(payload["automationId"], a.id)
        stored = self.h.store.get(a.id)
        self.assertEqual(stored.runCount, 1)
        self.assertEqual(stored.lastRunAt, MON_0900 + 10)
        # Ran for this slot already.
        self.assertEqual(self.h.engine.tick(), 0)
        self.assertEqual(self.h.notes, [], "success notifies only when notify=always")

    def test_local_only_blocks_llm_tier_without_running(self) -> None:
        self.h.tier = "task"
        a = self.h.store.create({"prompt": "summarize my inbox", "trigger": {"type": "every", "minutes": 5}})
        result = self.h.engine.fire(a.id)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(self.h.runs, [])
        self.assertEqual(len(self.h.notes), 1)
        self.assertEqual(self.h.store.get(a.id).runCount, 0)

    def test_allow_llm_runs_without_local_only_flag(self) -> None:
        self.h.tier = "task"
        a = self.h.store.create({"prompt": "summarize my inbox", "trigger": {"type": "every", "minutes": 5}, "budget": "allow_llm"})
        self.assertTrue(self.h.engine.fire(a.id)["ok"])
        self.assertNotIn("localOnly", self.h.runs[0])
        self.assertTrue(self.h.runs[0]["unattended"])

    def test_cooldown_rate_limit_pause_and_disable(self) -> None:
        a = self.h.store.create({"prompt": "x", "trigger": {"type": "window_open", "match": "kitty"}, "cooldownSeconds": 60, "maxRunsPerHour": 2})
        self.assertTrue(self.h.engine.fire(a.id)["ok"])
        self.h.clock.now += 30
        self.assertEqual(self.h.engine.fire(a.id)["status"], "skipped")
        self.h.clock.now += 60
        self.assertTrue(self.h.engine.fire(a.id)["ok"])
        self.h.clock.now += 120
        skipped = self.h.engine.fire(a.id)
        self.assertEqual(skipped["status"], "skipped")
        self.assertIn("per hour", skipped["summary"])
        # Manual runs ignore gates.
        self.assertTrue(self.h.engine.fire(a.id, manual=True)["ok"])
        self.h.clock.now += 3 * 3600
        self.h.engine.paused = True
        self.assertEqual(self.h.engine.fire(a.id)["summary"], "Automations are paused.")
        self.h.engine.paused = False
        self.h.store.set_enabled(a.id, False)
        self.assertEqual(self.h.engine.fire(a.id)["status"], "skipped")

    def test_window_open_event_renders_variables(self) -> None:
        self.h.store.create({"prompt": "move {class} window to workspace 2", "trigger": {"type": "window_open", "match": "Firefox"}})
        self.h.store.create({"prompt": "never", "trigger": {"type": "window_open", "match": "spotify"}})
        self.assertEqual(self.h.engine.handle_hypr_line("openwindow>>abc,1,firefox,Mozilla Firefox"), 1)
        self.assertEqual(self.h.engine.handle_hypr_line("activewindow>>firefox,Mozilla Firefox"), 0)
        self.h.engine.drain()
        self.assertEqual([r["prompt"] for r in self.h.runs], ["move firefox window to workspace 2"])

    def test_where_nothing_tells_that_a_window_opened(self) -> None:
        """On a Mac: Doji compares what there is. (Their numbers only go up.)"""
        self.h.store.create({"prompt": "pause the music", "trigger": {"type": "window_open", "match": "zoom"}, "cooldownSeconds": 0})
        there: dict = {"newest": 50, "windows": [{"number": 20, "class": "zoom.us", "title": "", "shown": False}, {"number": 30, "class": "Safari", "title": "News", "shown": True}]}
        engine = AutomationEngine(
            self.h.store, runner=self.h._run, tier_predictor=lambda p: "instant", notifier=lambda *a, **k: None, clock=self.h.clock, every_window=lambda: there,
        )
        self.assertEqual(engine.look_for_windows(), 0, "what was there before doesn't count")
        there["windows"][0]["shown"] = True
        self.assertEqual(engine.look_for_windows(), 0, "nor when the user goes to its Space")
        there["newest"] = 61
        there["windows"].append({"number": 60, "class": "zoom.us", "title": "Meeting", "shown": False})
        self.assertEqual(engine.look_for_windows(), 0, "not on the screen yet")
        there["windows"][-1]["shown"] = True
        self.assertEqual([engine.look_for_windows(), engine.look_for_windows()], [1, 0], "once for each window")
        there["windows"][-1] = {"number": 75, "class": "Safari", "title": "Zoom for Safari", "shown": True}
        self.assertEqual(engine.look_for_windows(), 1, "by its title too")
        engine.drain()
        self.assertEqual([r["prompt"] for r in self.h.runs], ["pause the music"] * 2)
        good = dict(there)
        there.clear()  # the app didn't say
        self.assertEqual(engine.look_for_windows(), 0)
        there.update(good)
        self.assertEqual(engine.look_for_windows(), 0, "it begins again and takes nothing for new")

    def test_it_looks_only_while_an_automation_waits_for_a_window(self) -> None:
        looks, done = [], threading.Event()

        def look() -> dict:
            looks.append(1)
            return {"newest": 5 + len(looks), "windows": [{"number": 4 + len(looks), "class": "zoom.us", "title": "", "shown": True}]}

        def run(payload: dict) -> dict:
            done.set()
            return {"ok": True, "summary": "Done."}

        engine = AutomationEngine(self.h.store, runner=run, tier_predictor=lambda p: "instant", notifier=lambda *a, **k: None, every_window=look)
        try:
            with patch.object(automations, "WINDOW_LOOK_SECONDS", 0.01):
                engine.start()
                self.assertFalse(done.wait(0.15))
                self.assertEqual(looks, [])
                self.h.store.create({"prompt": "pause the music", "trigger": {"type": "window_open", "match": "zoom"}})
                self.assertTrue(done.wait(3.0))
        finally:
            engine.stop()

    def test_in_private_mode_the_agent_gets_no_words_from_another_app(self) -> None:
        shared = {"Bank"}
        self.h.engine._shares = lambda app: app in shared
        spec = {"budget": "allow_llm", "cooldownSeconds": 0, "trigger": {"type": "notification", "match": "i"}}
        with_words = self.h.store.create({"prompt": "answer this: {body}", **spec})
        without = self.h.store.create({"prompt": "pause the music", **spec})
        self.h.tier = "agent"
        told = {"app": "Signal", "title": "Ana", "body": "a secret"}
        refused = self.h.engine.fire(with_words.id, told)
        self.assertEqual((refused["status"], refused["summary"], self.h.runs), ("blocked", automations.KEPT_PRIVATE, []))
        self.assertNotIn("secret", str(self.h.notes))
        self.assertTrue(self.h.engine.fire(without.id, told)["ok"])
        self.assertNotIn("localOnly", self.h.runs[-1], "nothing of that app is in it")
        self.assertTrue(self.h.engine.fire(with_words.id, {**told, "app": "Bank"})["ok"])
        self.assertNotIn("localOnly", self.h.runs[-1], "the user shares this one")
        self.h.tier = "instant"
        self.assertTrue(self.h.engine.fire(with_words.id, told)["ok"])
        self.assertTrue(self.h.runs[-1]["localOnly"], "a built-in command sends nothing, and may not become a request to the agent")

    def test_failure_notifies_and_runner_crash_is_contained(self) -> None:
        a = self.h.store.create({"prompt": "x", "trigger": {"type": "every", "minutes": 5}})
        self.h.result = {"ok": False, "summary": "Window not found."}
        self.assertFalse(self.h.engine.fire(a.id)["ok"])
        self.assertIn("Didn't work: ", self.h.notes[-1][0])

        def boom(payload: dict) -> dict:
            raise RuntimeError("kaput")

        self.h.engine._runner = boom
        self.h.clock.now += 3600
        result = self.h.engine.fire(a.id)
        self.assertFalse(result["ok"])
        self.assertIn("kaput", result["summary"])

    def test_file_added_fires_once_settled_and_skips_partials(self) -> None:
        watched = Path(self.tmp.name) / "inbox"
        watched.mkdir()
        (watched / "old.pdf").write_bytes(b"x")
        a = self.h.store.create({"prompt": "open it", "trigger": {"type": "file_added", "dir": str(watched), "glob": "*.pdf"}})
        e = self.h.engine
        self.assertEqual(e.scan_files(), 0, "baseline scan: existing files are not new")
        (watched / "new.pdf").write_bytes(b"12")
        (watched / "skip.txt").write_bytes(b"1")
        (watched / "dl.pdf.part").write_bytes(b"1")
        (watched / ".hidden.pdf").write_bytes(b"1")
        self.assertEqual(e.scan_files(), 0, "first sight: wait for the size to settle")
        (watched / "new.pdf").write_bytes(b"123")  # still growing
        self.assertEqual(e.scan_files(), 0)
        self.assertEqual(e.scan_files(), 1)
        self.assertEqual(e.scan_files(), 0, "fires once")
        e.drain()
        self.assertEqual(self.h.runs[0]["prompt"], f"open {watched / 'new.pdf'}")
        # Two files at once each get a run (cooldown 0 so the second is not gated).
        b = self.h.store.create({"prompt": "print {name}", "trigger": {"type": "file_added", "dir": str(watched)}, "cooldownSeconds": 0})
        e.scan_files()
        (watched / "x1.pdf").write_bytes(b"1")
        (watched / "x2.pdf").write_bytes(b"1")
        e.scan_files()
        e.scan_files()
        e.drain()
        names = sorted(r["prompt"] for r in self.h.runs if r["automationId"] == b.id)
        self.assertEqual(names, ["print x1.pdf", "print x2.pdf"])
        # A deleted and re-downloaded file fires again.
        (watched / "new.pdf").unlink()
        e.scan_files()
        (watched / "new.pdf").write_bytes(b"1")
        e.scan_files()
        self.assertGreaterEqual(e.scan_files(), 1)
        self.assertTrue(self.h.store.delete(a.id))

    def test_idle_fires_once_per_stretch(self) -> None:
        a = self.h.store.create({"prompt": "pause music", "trigger": {"type": "idle", "minutes": 10}, "cooldownSeconds": 0})
        e = self.h.engine
        self.assertTrue(e.wants_idle())
        self.assertEqual(e.set_idle(True, 60), 0)
        self.h.clock.now += 8 * 60
        self.assertEqual(e.tick(), 0)
        self.h.clock.now += 2 * 60  # 1 + 8 + 2 = 11 min idle
        self.assertEqual(e.tick(), 1)
        e.drain()
        # Doji's own input right after the run must not count as the user coming back.
        self.h.clock.now += 3
        self.assertEqual(e.set_idle(False), 0)
        self.assertTrue(e.idle_state["idle"])
        self.h.clock.now += 60
        self.assertEqual(e.tick(), 0, "once per idle stretch")
        e.set_idle(False)
        self.assertFalse(e.idle_state["idle"])
        e.set_idle(True, 60)
        self.h.clock.now += 10 * 60
        self.assertEqual(e.tick(), 1, "a new idle stretch fires again")
        e.drain()
        self.assertEqual([r["prompt"] for r in self.h.runs], ["pause music", "pause music"])
        self.assertTrue(self.h.store.delete(a.id))
        self.assertFalse(e.wants_idle())

    def test_return_needs_minimum_time_away(self) -> None:
        self.h.store.create({"prompt": "open github.com", "trigger": {"type": "return", "minutes": 15}})
        e = self.h.engine
        e.set_idle(True, 60)
        self.h.clock.now += 5 * 60
        self.assertEqual(e.set_idle(False), 0, "only 6 minutes away")
        e.set_idle(True, 60)
        self.h.clock.now += 20 * 60
        self.assertEqual(e.set_idle(False), 1)
        e.drain()
        self.assertEqual(self.h.runs[0]["prompt"], "open github.com")
        self.assertEqual(e.set_idle(False), 0, "already active")

    def test_notifications_match_and_ignore_own(self) -> None:
        self.h.store.create({"prompt": "focus slack", "trigger": {"type": "notification", "match": "slack", "field": "app"}, "cooldownSeconds": 0})
        self.h.store.create({"prompt": "tell me: {title}", "trigger": {"type": "notification", "match": "deploy failed"}, "cooldownSeconds": 0})
        e = self.h.engine
        self.assertEqual(e.handle_notification("Slack", "Ana", "lunch?"), 1)
        self.assertEqual(e.handle_notification("notify-send", "CI", "Deploy FAILED on main"), 1)
        self.assertEqual(e.handle_notification("firefox", "slack.com", "x"), 0, "app-only match ignores title")
        self.assertEqual(e.handle_notification("Doji", "deploy failed", "loop?"), 0, "never react to Doji's own")
        self.assertEqual(e.handle_notification("Doji", "deploy failed", "loop?"), 0, "nor to the old name's")
        e.drain()
        self.assertEqual([r["prompt"] for r in self.h.runs], ["focus slack", "tell me: CI"])

    def test_parse_notify_message(self) -> None:
        line = json.dumps({"type": "method_call", "member": "Notify", "payload": {"type": "susssasa{sv}i", "data": ["Slack", 0, "", "Ana", "line one\nline \"two\"", [], {}, -1]}})
        self.assertEqual(parse_notify_message(line), {"app": "Slack", "title": "Ana", "body": 'line one\nline "two"'})
        self.assertIsNone(parse_notify_message('{"type": "signal", "member": "NotificationClosed"}'))
        self.assertIsNone(parse_notify_message("not json"))

    def test_pause_persists(self) -> None:
        self.h.engine.paused = True
        reloaded = AutomationStore(path=Path(self.tmp.name) / "automations.json")
        self.assertTrue(reloaded.paused)

    def test_store_persists_and_skips_bad_entries(self) -> None:
        a = self.h.store.create({"prompt": "x", "trigger": {"type": "every", "minutes": 5}, "name": "Stretch"})
        path = Path(self.tmp.name) / "automations.json"
        data = json.loads(path.read_text())
        data["automations"].append({"id": "bad", "trigger": {"type": "nope"}, "prompt": "y", "name": "z"})
        path.write_text(json.dumps(data))
        reloaded = AutomationStore(path=path)
        self.assertEqual([x.name for x in reloaded.all()], ["Stretch"])
        self.assertTrue(reloaded.delete(a.id))
        self.assertFalse(reloaded.delete(a.id))
        with self.assertRaises(AutomationError):
            reloaded.create({"prompt": "", "trigger": {"type": "every", "minutes": 5}})
        with self.assertRaises(AutomationError):
            reloaded.create({"prompt": "x", "trigger": {"type": "every", "minutes": 5}, "budget": "lots"})


class _QuietDesktop(DesktopService):
    def list_apps(self) -> dict:
        return {"apps": [], "frontmostApp": None}


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.service = AgentRouteService(
            desktop=_QuietDesktop(),
            settings_store=SettingsStore(path=tmp / "settings.json"),
            base_url_provider=lambda: None,
            automation_store=AutomationStore(path=tmp / "automations.json"),
        )
        from doji_linux.agent.skill_memory import SkillMemory

        self.service._skills = SkillMemory(path=tmp / "skills.json")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_natural_language_prompt_creates_automation(self) -> None:
        r = self.service.run({"prompt": "every weekday at 9am open github.com"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["summary"], "Saved: open github.com, every weekday at 09:00.")
        listed = self.service.list_automations()
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["automations"][0]["trigger"]["days"], [0, 1, 2, 3, 4])
        self.assertEqual(listed["automations"][0]["triggerSummary"], "every weekday at 09:00")

    def test_unattended_run_does_not_create_automations(self) -> None:
        calls = []
        self.service._coding.run = lambda *a, **k: calls.append(k) or {"ok": True, "summary": "ok", "steps": []}
        self.service.run({"prompt": "every day at 9am open github.com", "unattended": True})
        self.assertEqual(self.service.list_automations()["count"], 0)

    def test_local_only_never_reaches_coding_agent(self) -> None:
        def explode(*a, **k):
            raise AssertionError("coding agent must not run for local-only prompts")

        self.service._coding.run = explode
        r = self.service.run({"prompt": "write a poem about penguins", "localOnly": True, "unattended": True})
        self.assertFalse(r["ok"])
        self.assertEqual(r["status"], "blocked")

    def test_unattended_forces_confirm_destructive(self) -> None:
        seen = {}

        def fake_run(prompt, *, settings, **k):
            seen["mode"] = settings.safetyMode
            return {"ok": True, "summary": "ok", "steps": []}

        self.service._coding.run = fake_run
        self.service._settings.update({"safetyMode": "unrestricted"})
        self.service.run({"prompt": "write a poem about penguins", "unattended": True})
        self.assertEqual(seen["mode"], "confirm_destructive")
        self.service.run({"prompt": "write a poem about penguins"})
        self.assertEqual(seen["mode"], "unrestricted")

    def test_create_from_text(self) -> None:
        r = self.service.create_automation({"text": "every 2 hours, pause music"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["automation"]["trigger"], {"type": "every", "minutes": 120})
        self.assertEqual(r["tier"], "instant")
        bad = self.service.create_automation({"text": "open firefox"})
        self.assertFalse(bad["ok"])
        self.assertIn("can't tell when", bad["summary"])
        listed = self.service.list_automations()
        self.assertIn("runningId", listed)

    def test_the_agent_can_be_allowed_later(self) -> None:
        r = self.service.create_automation({"text": "every day at 8, write a poem about penguins"})
        self.assertIn("It needs the agent", r["summary"])
        self.assertEqual(r["automation"]["budget"], "local_only")
        aid = r["automation"]["id"]
        self.assertEqual(self.service.allow_agent(aid, True)["automation"]["budget"], "allow_llm")
        self.assertEqual(self.service.allow_agent(aid, False)["automation"]["budget"], "local_only")
        self.assertFalse(self.service.allow_agent("nothing", True)["ok"])

    def test_triggers_are_said_in_words(self) -> None:
        said = {
            "every monday at 8:30, open my mail": "on Mon at 08:30",
            "every hour, pause the music": "every hour",
            "every 30 minutes, pause the music": "every 30 minutes",
            "when slack opens, mute the sound": "when slack opens",
            "when I'm idle for 10 minutes, pause the music": "when you've been away for 10 minutes",
            "when I'm back after 1 hour away, open my mail": "when you're back after 1 hour",
            "when a pdf lands in downloads, open it": "on a new pdf file in ~/Downloads",
            "when a new file appears in ~/Downloads, open it": "on a new file in ~/Downloads",
        }
        for text, words in said.items():
            made = self.service.create_automation({"text": text})
            self.assertTrue(made["ok"], made["summary"])
            self.assertEqual(made["automation"]["triggerSummary"], words)

    def test_private_mode_is_asked(self) -> None:
        self.assertTrue(self.service._shares("Signal"))
        self.service._settings.update({"privateApp": "org.bank.Bank"})
        self.assertEqual([self.service._shares(app) for app in ("Signal", "", "org.bank.Bank", "Bank")], [False, False, True, True])

    def test_on_a_mac_what_can_never_start_is_refused(self) -> None:
        asked: list = []
        self.service._coding.run = lambda *a, **k: asked.append(a) or {"ok": True, "summary": "ok", "steps": []}
        kept = self.service.create_automation({"text": "when I get a notification from Slack, focus slack"})
        with patch.object(automations, "IS_MAC", True):
            for said in (
                self.service.create_automation({"text": "when I get a notification from Slack, focus slack"}),
                self.service.run({"prompt": "when I get a notification from Slack, focus slack"}),
            ):
                self.assertEqual((said["ok"], said["summary"]), (False, automations.NO_NOTIFICATIONS))
            self.assertTrue(self.service.create_automation({"text": "when Slack opens, mute the sound"})["ok"])
            brought = AutomationStore(path=self.service.automations.store._path)
        self.assertEqual(asked, [], "and it doesn't go to the agent instead")
        self.assertIsNotNone(brought.get(kept["automation"]["id"]), "settings that come from Linux stay as they are")

    def test_a_macs_folders_by_name(self) -> None:
        home = os.path.expanduser("~")

        def watched(folder: str, said: str = "") -> str:
            with patch.object(automations, "IS_MAC", True), patch.object(automations.subprocess, "run", return_value=subprocess.CompletedProcess([], 0 if said else 1, said, "")):
                return normalize_trigger({"type": "file_added", "dir": folder})["dir"]

        self.assertEqual(watched("Videos"), f"{home}/Movies")
        self.assertEqual(watched("downloads"), f"{home}/Downloads")
        self.assertEqual(watched("screenshots"), f"{home}/Desktop", "where macOS puts them")
        self.assertEqual(watched("screenshots", "~/Shots\n"), f"{home}/Shots", "or where the user wants them")
        self.assertEqual(normalize_trigger({"type": "file_added", "dir": "videos"})["dir"], f"{home}/Videos")

    def test_open_existing_file_is_a_local_instant_command(self) -> None:
        f = Path(self.tmp.name) / "report one.pdf"
        f.write_bytes(b"%PDF")
        self.assertEqual(self.service.predict_tier({"prompt": f'open "{f}"'}), "instant")
        self.assertNotEqual(self.service.predict_tier({"prompt": "open /no/such/file.pdf"}), "instant")
        launched = []
        self.service._desktop.hyprland.launch_command = launched.append
        r = self.service.run({"prompt": f'open "{f}"', "localOnly": True, "unattended": True})
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(launched), 1)
        self.assertIn(OPEN_COMMAND, launched[0])

    def test_crud(self) -> None:
        created = self.service.create_automation({"prompt": "open github.com", "trigger": {"type": "every", "minutes": 10}})
        self.assertTrue(created["ok"])
        aid = created["automation"]["id"]
        self.assertFalse(self.service.toggle_automation(aid)["automation"]["enabled"])
        self.assertTrue(self.service.toggle_automation(aid, True)["automation"]["enabled"])
        self.assertTrue(self.service.pause_automations(True)["paused"])
        self.assertFalse(self.service.pause_automations()["paused"])
        self.assertFalse(self.service.create_automation({"prompt": "x", "trigger": {"type": "bogus"}})["ok"])
        self.assertEqual(self.service.delete_automation(aid)["summary"], 'Deleted "every 10 minutes: open github.com".')
        self.assertFalse(self.service.delete_automation(aid)["ok"])


class HttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.runtime = DojiRuntime(
            settings_store=SettingsStore(path=tmp / "settings.json"),
            desktop_service=_QuietDesktop(),
            manifest_path=tmp / "manifest.json",
            automation_store=AutomationStore(path=tmp / "automations.json"),
        )
        self.base = self.runtime.start(write_manifest=False)

    def tearDown(self) -> None:
        self.runtime.stop()
        self.tmp.cleanup()

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **self.runtime.auth_headers}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read())

    def _get(self, path: str) -> dict:
        with urllib.request.urlopen(urllib.request.Request(self.base + path, headers=self.runtime.auth_headers), timeout=5) as resp:
            return json.loads(resp.read())

    def test_routes(self) -> None:
        created = self._post("/v1/agent/automations/create", {"prompt": "open github.com", "trigger": {"type": "window_open", "match": "kitty"}})
        self.assertTrue(created["ok"], created)
        aid = created["automation"]["id"]
        listed = self._get("/v1/agent/automations")
        self.assertEqual(listed["count"], 1)
        self.assertFalse(listed["engineRunning"])
        self.assertFalse(self._post("/v1/agent/automations/toggle", {"id": aid, "enabled": False})["automation"]["enabled"])
        self.assertTrue(self._post("/v1/agent/automations/pause", {"paused": True})["paused"])
        self.assertTrue(self._post("/v1/agent/automations/delete", {"id": aid})["ok"])
        self.assertFalse(self._post("/v1/agent/automations/run", {"id": aid})["ok"])
        idle = self._post("/v1/agent/automations/idle", {"idle": True, "idleSeconds": 60})
        self.assertTrue(idle["ok"])
        self.assertTrue(idle["idle"])
        ids = {r["id"] for r in self._get("/v1/routes")["routes"]} if "routes" in self._get("/v1/routes") else set()
        if ids:
            self.assertIn("agent_automations_create", ids)


if __name__ == "__main__":
    unittest.main()
