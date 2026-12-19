"""Tests for "ask about this": screen capture, context store, prompt block, and routing a run with contextId."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from doji_linux.agent import screen_context as sc
from doji_linux.agent.automations import AutomationStore
from doji_linux.agent.coding_agent_planner import CodingAgentPlanner
from doji_linux.agent.service import AgentRouteService
from doji_linux.agent.skill_memory import SkillMemory
from doji_linux.config import DojiSettings, SettingsStore
from doji_linux.desktop_service import DesktopService
from doji_linux.linux.input_backend import LinuxInputBackend
from doji_linux.server import DojiRuntime


class FakeClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeDesktop(DesktopService):
    """Hyprland, clipboard and window state are faked; nothing touches the real desktop."""

    def __init__(self, shot: Path | None, *, selection: str = "def add(a, b): return a - b", window: bool = True) -> None:
        super().__init__()
        self._shot = shot
        self._selection = selection
        self._window = window
        self.window_state_calls: list[str] = []
        self.observe_calls = 0
        self.input.get_clipboard = self._clipboard  # type: ignore[method-assign]
        self.hyprland.active_window = self._active  # type: ignore[method-assign]

    def _clipboard(self, max_chars: int = 20000, primary: bool = False):
        assert primary, "screen capture must read the primary selection, not the clipboard"
        return True, self._selection[:max_chars], "ok"

    def _active(self):
        if not self._window:
            return None
        return {"address": "0xabc", "class": "code", "title": "calc.py — Code", "pid": 42}

    def get_window_state(self, window_ref: str, max_nodes: int = 650, image_mode: str = "path") -> dict:
        self.window_state_calls.append(window_ref)
        image = {"imagePath": str(self._shot), "pixelWidth": 800, "pixelHeight": 600} if self._shot else {}
        return {
            "screenshot": {"image": image},
            "tree": {"renderedText": "def add(a, b):\n    return a - b\nTests: 1 failed"},
            "focusedElement": {"role": "text", "name": "editor", "value": None},
        }

    def observe_desktop(self, *a, **k) -> dict:
        self.observe_calls += 1
        return {"frontmostApp": None, "runningApps": [], "frontmostWindows": [], "observedWindow": None}

    def list_apps(self) -> dict:
        return {"apps": [], "frontmostApp": None}


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.shot = Path(self.tmp.name) / "shot.jpg"
        self.shot.write_bytes(b"\xff\xd8")
        self.clock = FakeClock()
        self.desktop = FakeDesktop(self.shot)
        self.store = sc.ScreenContextStore(self.desktop, clock=self.clock)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_capture_contents_and_summary(self) -> None:
        ctx = self.store.capture()
        self.assertEqual(ctx["window"]["app"], "code")
        self.assertEqual(ctx["window"]["title"], "calc.py — Code")
        self.assertTrue(ctx["window"]["windowID"].startswith("hypr:"))
        self.assertEqual(self.desktop.window_state_calls, [ctx["window"]["windowID"]])
        self.assertEqual(ctx["selection"], "def add(a, b): return a - b")
        self.assertEqual(ctx["screenshotPath"], str(self.shot))
        self.assertIn("1 failed", ctx["screenText"])
        summary = sc.public_summary(ctx)
        self.assertEqual(summary["selectionChars"], len("def add(a, b): return a - b"))
        self.assertTrue(summary["hasScreenshot"])
        self.assertEqual(summary["defaultQuestion"], sc.DEFAULT_QUESTION_SELECTION)
        self.assertNotIn("screenText", summary, "the pill summary never carries the full window text")

    def test_long_selection_truncated_and_previewed(self) -> None:
        self.desktop._selection = "word " * 5000
        ctx = self.store.capture()
        self.assertEqual(len(ctx["selection"]), sc.MAX_SELECTION_CHARS)
        self.assertTrue(ctx["selectionTruncated"])
        self.assertLessEqual(len(sc.public_summary(ctx)["selectionPreview"]), 81)
        self.assertIn("(truncated)", sc.prompt_block(ctx))

    def test_no_window_still_captures_selection(self) -> None:
        self.desktop._window = False
        ctx = self.store.capture()
        self.assertIsNone(ctx["window"])
        self.assertTrue(ctx["selection"])
        self.assertIn("No focused window.", ctx["notes"])

    def test_expiry_limit_and_drop_selection(self) -> None:
        first = self.store.capture()
        self.assertIsNotNone(self.store.get(first["id"]))
        dropped = self.store.drop_selection(first["id"])
        self.assertEqual(dropped["selection"], "")
        self.assertEqual(sc.public_summary(dropped)["defaultQuestion"], sc.DEFAULT_QUESTION_SCREEN)
        self.clock.now += sc.CONTEXT_TTL_SECONDS + 1
        self.assertIsNone(self.store.get(first["id"]))
        ids = [self.store.capture()["id"] for _ in range(sc.MAX_CONTEXTS + 2)]
        self.assertIsNone(self.store.get(ids[0]))
        self.assertIsNotNone(self.store.get(ids[-1]))
        self.assertIsNone(self.store.get(None))

    def test_prompt_block(self) -> None:
        block = sc.prompt_block(self.store.capture())
        self.assertIn('code — "calc.py — Code"', block)
        self.assertIn("<<<SELECTION\ndef add(a, b): return a - b\nSELECTION>>>", block)
        self.assertIn(str(self.shot), block)
        self.assertIn("Tests: 1 failed", block)


class PrimarySelectionTests(unittest.TestCase):
    def test_primary_flag_reaches_wl_paste(self) -> None:
        calls = []

        def runner(cmd, timeout=None, input_text=None):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="picked", stderr="")

        backend = LinuxInputBackend(runner=runner)
        with mock.patch.object(shutil, "which", return_value="/usr/bin/wl-paste"):
            self.assertEqual(backend.get_clipboard(primary=True)[1], "picked")
            backend.get_clipboard()
        self.assertIn("--primary", calls[0])
        self.assertNotIn("--primary", calls[1])


class PlannerPromptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.shot = Path(self.tmp.name) / "shot.jpg"
        self.shot.write_bytes(b"\xff\xd8")
        self.desktop = FakeDesktop(self.shot)
        self.planner = CodingAgentPlanner(self.desktop, base_url_provider=lambda: None)
        self.ctx = sc.ScreenContextStore(self.desktop).capture()
        self.settings = DojiSettings()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_screen_context_block_and_attached_screenshot(self) -> None:
        self.planner._local.screen_context = self.ctx
        try:
            for tier in ("answer", "quick"):
                prompt, shot = self.planner.build_context_prompt("explain this", None, self.settings, tier=tier)
                self.assertIn("Screen context", prompt)
                self.assertIn("<<<SELECTION", prompt)
                self.assertEqual(shot, str(self.shot))
            self.assertEqual(self.desktop.observe_calls, 0, "no fresh snapshot (it would show Doji's own bubble)")
            self.planner.build_context_prompt("fix this and run the tests", None, self.settings, tier="task")
            self.assertEqual(self.desktop.observe_calls, 1, "multi-step tasks still get a live snapshot")
        finally:
            self.planner._local.screen_context = None
        prompt, shot = self.planner.build_context_prompt("explain this", None, self.settings, tier="answer")
        self.assertNotIn("Screen context", prompt)
        self.assertIsNone(shot)

    def test_run_clears_context_afterwards(self) -> None:
        seen = {}

        def fake_inner(prompt, settings, selected_window, cursor, on_delta):
            seen["ctx"] = getattr(self.planner._local, "screen_context", None)
            return {"ok": True}

        self.planner._run = fake_inner  # type: ignore[method-assign]
        self.planner.run("explain this", self.settings, screen_context=self.ctx)
        self.assertIs(seen["ctx"], self.ctx)
        self.assertIsNone(self.planner._local.screen_context)


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.shot = tmp / "shot.jpg"
        self.shot.write_bytes(b"\xff\xd8")
        self.service = AgentRouteService(
            desktop=FakeDesktop(self.shot),
            settings_store=SettingsStore(path=tmp / "settings.json"),
            base_url_provider=lambda: None,
            automation_store=AutomationStore(path=tmp / "automations.json"),
            skill_memory=SkillMemory(path=tmp / "skills.json"),
        )
        self.calls: list[dict] = []

        def fake_coding_run(prompt, *, settings, selected_window=None, cursor=None, on_delta=None, screen_context=None):
            self.calls.append({"prompt": prompt, "window": selected_window, "ctx": screen_context})
            return {"ok": True, "summary": "It subtracts instead of adding.", "steps": [], "tier": "answer"}

        self.service._coding.run = fake_coding_run

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_ask_about_this(self) -> None:
        cap = self.service.capture_context()
        cid = cap["context"]["id"]
        r = self.service.run({"prompt": "why does this fail?", "contextId": cid})
        self.assertTrue(r["ok"])
        call = self.calls[-1]
        self.assertEqual(call["ctx"]["id"], cid)
        self.assertEqual(call["window"], cap["context"]["windowID"])
        self.assertTrue(self.service.sessions()["recentRuns"][-1]["screenContext"])

    def test_empty_question_uses_default(self) -> None:
        cid = self.service.capture_context()["context"]["id"]
        self.service.run({"prompt": "", "contextId": cid})
        self.assertEqual(self.calls[-1]["prompt"], sc.DEFAULT_QUESTION_SELECTION)
        dropped = self.service.drop_context_selection(cid)
        self.assertEqual(dropped["context"]["selectionChars"], 0)
        self.service.run({"prompt": "", "contextId": cid})
        self.assertEqual(self.calls[-1]["prompt"], sc.DEFAULT_QUESTION_SCREEN)

    def test_context_skips_learned_skills_and_automation_parsing(self) -> None:
        self.service._skills.learn("summarize this", [{"tool": "open_url", "args": {"url": "x.com"}, "ok": True}])
        cid = self.service.capture_context()["context"]["id"]
        self.service.run({"prompt": "every day at 9am open github.com", "contextId": cid})
        self.assertEqual(self.service.list_automations()["count"], 0)
        self.assertEqual(len(self.calls), 1)
        self.assertNotEqual(self.service.predict_tier({"prompt": "summarize this", "contextId": cid}), "learned")

    def test_expired_context_warns_and_still_answers(self) -> None:
        r = self.service.run({"prompt": "why does this fail?", "contextId": "gone"})
        self.assertTrue(r["ok"])
        self.assertIsNone(self.calls[-1]["ctx"])
        self.assertIn("expired", r["warnings"][0])
        self.assertFalse(self.service.drop_context_selection("gone")["ok"])


class HttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        shot = tmp / "shot.jpg"
        shot.write_bytes(b"\xff\xd8")
        self.runtime = DojiRuntime(
            settings_store=SettingsStore(path=tmp / "settings.json"),
            desktop_service=FakeDesktop(shot),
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

    def test_capture_and_drop_routes(self) -> None:
        cap = self._post("/v1/context/capture", {})
        self.assertTrue(cap["ok"])
        self.assertEqual(cap["context"]["app"], "code")
        dropped = self._post("/v1/context/drop_selection", {"id": cap["context"]["id"]})
        self.assertEqual(dropped["context"]["selectionChars"], 0)


if __name__ == "__main__":
    unittest.main()
