"""Tests for the action log: recording desktop actions, grouping by run, and undo."""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.request
from pathlib import Path
from typing import Any

from doji_linux.action_log import ActionLog, instrument
from doji_linux.agent.automations import AutomationStore
from doji_linux.agent.service import AgentRouteService
from doji_linux.agent.skill_memory import SkillMemory
from doji_linux.config import SettingsStore
from doji_linux.desktop_service import DesktopService
from doji_linux.server import DojiRuntime


class FakeHypr:
    def __init__(self, state: "FakeState") -> None:
        self.s = state

    def _hyprctl_json(self, what: str) -> Any:
        assert what == "activeworkspace"
        return {"id": int(self.s.workspace), "name": self.s.workspace}

    def resolve_window(self, ref: str) -> dict[str, Any]:
        win = self.s.windows.get(ref or self.s.focused or "")
        if win is None:
            raise LookupError(ref)
        return dict(win)

    def active_window(self) -> dict[str, Any] | None:
        return {"address": self.s.focused} if self.s.focused else None

    def open_menu(self) -> str:
        return ""

    def make_window_id(self, client: dict[str, Any]) -> str:
        return client["address"]

    def focus_window(self, ref: str) -> dict[str, Any]:
        self.s.focused = ref
        self.s.calls.append(("focus", ref))
        return {"ok": True}


class FakeInput:
    def __init__(self, state: "FakeState") -> None:
        self.s = state

    def volume_control(self, action: str, amount: int = 5) -> dict[str, Any]:
        return {"ok": True, "volume": self.s.volume, "muted": self.s.muted}

    def get_clipboard(self, max_chars: int = 20000, primary: bool = False) -> tuple[bool, str, str]:
        return (True, self.s.clipboard, "")


class FakeState:
    def __init__(self) -> None:
        self.workspace = "1"
        self.volume = 40
        self.muted = False
        self.clipboard = "original"
        self.focused: str | None = "kitty"
        self.windows = {
            "firefox": {"windowID": "firefox", "workspace": "2", "title": "Firefox", "floating": False, "frameAppKit": {}},
            "calc": {"windowID": "calc", "workspace": "1", "title": "Calculator", "floating": True,
                     "frameAppKit": {"x": 10.0, "y": 20.0, "width": 300.0, "height": 400.0}},
        }
        self.calls: list[tuple[Any, ...]] = []


class FakeDesktop:
    """Just enough of DesktopService for the instrumented methods, with real-looking signatures."""

    def __init__(self) -> None:
        self.s = FakeState()
        self.hyprland = FakeHypr(self.s)
        self.input = FakeInput(self.s)

    def switch_workspace(self, workspace: str) -> dict[str, Any]:
        self.s.workspace = str(workspace)
        self.s.calls.append(("switch", str(workspace)))
        return {"ok": True}

    def move_to_workspace(self, window_ref: str, workspace: str, follow: bool = False, cursor: dict | None = None) -> dict[str, Any]:
        self.s.windows[window_ref]["workspace"] = str(workspace)
        self.s.calls.append(("move", window_ref, str(workspace), follow))
        if follow:
            self.s.workspace = str(workspace)
        return {"ok": True}

    def set_window_frame(self, window_ref: str, x: float, y: float, width: float, height: float, cursor: dict | None = None) -> dict[str, Any]:
        self.s.windows[window_ref]["frameAppKit"] = {"x": x, "y": y, "width": width, "height": height}
        return {"ok": True}

    def volume_control(self, action: str, amount: int = 5) -> dict[str, Any]:
        if action == "set":
            self.s.volume = amount
        elif action == "up":
            self.s.volume += amount
        elif action == "mute":
            self.s.muted = True
        elif action == "unmute":
            self.s.muted = False
        return {"ok": True, "volume": self.s.volume, "muted": self.s.muted}

    def set_clipboard(self, text: str) -> dict[str, Any]:
        self.s.clipboard = text
        return {"ok": True}

    def type_text(self, window_ref: str, text: str, element_index: int | None = None, focus_assist_mode: str | None = None, cursor: dict | None = None) -> dict[str, Any]:
        self.s.calls.append(("type", text))
        return {"ok": True}

    def press_key(self, window_ref: str, key: str, cursor: dict | None = None) -> dict[str, Any]:
        self.s.calls.append(("key", key))
        return {"ok": True}

    def search_web(self, query: str, browser: str | None = None, cursor: dict | None = None, new_tab: bool = False) -> dict[str, Any]:
        # A recipe: internally types and presses keys, which must not be logged separately.
        self.press_key("firefox", "ctrl+l")
        self.type_text("firefox", query)
        return {"ok": True}

    def open_app(self, query: str) -> dict[str, Any]:
        if query == "calc":
            self.s.focused = "calc"
            return {"ok": True, "launched": False, "windows": [{"windowID": "calc"}]}
        self.s.focused = "new-" + query
        return {"ok": True, "launched": True, "appName": query, "windows": [{"windowID": "new-" + query}]}

    def close_window(self, window_ref: str, cursor: dict | None = None) -> dict[str, Any]:
        self.s.calls.append(("close", window_ref))
        return {"ok": True}

    def music_control(self, action: str, app_hint: str | None = None) -> dict[str, Any]:
        self.s.calls.append(("music", action))
        return {"ok": True}


class ActionLogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.d = FakeDesktop()
        self.log = ActionLog()
        instrument(self.d, self.log)

    def run_group(self, label: str, fn) -> str:
        gid = self.log.begin_group(label)
        try:
            fn()
        finally:
            self.log.end_group(gid)
        return gid

    def test_workspace_and_move_with_follow_undo_in_reverse(self) -> None:
        self.run_group("tidy", lambda: (self.d.switch_workspace("3"), self.d.move_to_workspace("firefox", "5", follow=True)))
        self.assertEqual(self.d.s.workspace, "5")
        r = self.log.undo_group()
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.d.s.windows["firefox"]["workspace"], "2")
        self.assertEqual(self.d.s.workspace, "1", "back where the run started")
        self.assertEqual(len(r["undone"]), 2)
        self.assertEqual(self.log.undo_group()["summary"], "Nothing to undo.")

    def test_volume_clipboard_and_frame(self) -> None:
        self.d.s.muted = True
        self.run_group("mix", lambda: (
            self.d.volume_control("set", 80),
            self.d.volume_control("unmute"),
            self.d.set_clipboard("new text"),
            self.d.set_window_frame("calc", 0, 0, 500, 500),
        ))
        self.log.undo_group()
        self.assertEqual((self.d.s.volume, self.d.s.muted), (40, True))
        self.assertEqual(self.d.s.clipboard, "original")
        self.assertEqual(self.d.s.windows["calc"]["frameAppKit"], {"x": 10.0, "y": 20.0, "width": 300.0, "height": 400.0})

    def test_volume_reads_are_not_logged_and_empty_groups_vanish(self) -> None:
        self.run_group("status", lambda: self.d.volume_control("get"))
        self.assertEqual(self.log.groups(), [])

    def test_recipes_record_once_and_irreversible_is_labelled(self) -> None:
        gid = self.run_group("search", lambda: self.d.search_web("lofi"))
        [group] = self.log.groups()
        self.assertEqual([e["tool"] for e in group["entries"]], ["search_web"])
        self.assertFalse(group["entries"][0]["reversible"])
        self.assertIn("close the tab", group["entries"][0]["irreversibleReason"])
        self.assertEqual(self.log.undo_group()["summary"], "Nothing to undo.")
        r = self.log.undo_group(gid)
        self.assertFalse(r["ok"])
        self.assertIn("Can't be undone", r["summary"])

    def test_mixed_group_reports_what_stayed(self) -> None:
        self.run_group("x", lambda: (self.d.switch_workspace("4"), self.d.type_text("kitty", "rm -rf build")))
        r = self.log.undo_group()
        self.assertTrue(r["ok"])
        self.assertIn("back to workspace 1", r["summary"])
        self.assertIn("Can't be undone", r["summary"])

    def test_open_app_closes_new_window_or_refocuses(self) -> None:
        self.run_group("launch", lambda: self.d.open_app("gimp"))
        self.log.undo_group()
        self.assertIn(("close", "new-gimp"), self.d.s.calls)
        self.d.s.focused = "kitty"
        self.run_group("focus", lambda: self.d.open_app("calc"))
        self.log.undo_group()
        self.assertEqual(self.d.s.focused, "kitty")

    def test_music_inverse(self) -> None:
        self.run_group("pause", lambda: self.d.music_control("pause"))
        self.log.undo_group()
        self.assertEqual(self.d.s.calls[-1], ("music", "play"))

    def test_undo_failure_is_reported(self) -> None:
        self.run_group("move", lambda: self.d.switch_workspace("7"))
        self.d.switch_workspace = lambda workspace: {"ok": False, "summary": "hyprctl died"}  # type: ignore[method-assign]
        r = self.log.undo_group()
        self.assertFalse(r["ok"])
        self.assertIn("hyprctl died", r["summary"])
        self.assertTrue(self.log.groups()[0]["entries"][0]["undoError"])

    def test_actions_outside_a_run_get_their_own_group_and_open_runs_cannot_be_undone(self) -> None:
        self.d.switch_workspace("2")
        self.assertEqual(self.log.groups()[0]["source"], "api")
        gid = self.log.begin_group("long task")
        self.d.switch_workspace("3")
        self.assertIn("still going", self.log.undo_group(gid)["summary"])
        self.assertEqual(self.log.undo_group()["groupId"], self.log.groups()[1]["id"], "default skips the open run")
        self.log.end_group(gid)

    def test_failed_action_is_not_undoable(self) -> None:
        def boom(workspace: str) -> dict[str, Any]:
            raise RuntimeError("nope")

        d = FakeDesktop()
        d.switch_workspace = boom  # type: ignore[method-assign]
        log = ActionLog()
        instrument(d, log)
        gid = log.begin_group("x")
        with self.assertRaises(RuntimeError):
            d.switch_workspace("3")
        log.end_group(gid)
        entry = log.groups()[0]["entries"][0]
        self.assertFalse(entry["ok"])
        self.assertFalse(entry["reversible"])


class QuietDesktop(DesktopService):
    """A real DesktopService (so instrumentation sees its real signatures) with a fake compositor."""

    def __init__(self) -> None:
        super().__init__()
        self.state = FakeState()
        self.hyprland = FakeHypr(self.state)  # type: ignore[assignment]

    def list_apps(self) -> dict:
        return {"apps": [], "frontmostApp": None}

    def switch_workspace(self, workspace, *a, **k):  # type: ignore[override]
        self.state.workspace = str(workspace)
        self.state.calls.append(("switch", str(workspace)))
        return {"ok": True, "summary": f"Switched to workspace {workspace}."}


class ServiceUndoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.desktop = QuietDesktop()
        self.service = AgentRouteService(
            desktop=self.desktop,
            settings_store=SettingsStore(path=d / "settings.json"),
            base_url_provider=lambda: None,
            skill_memory=SkillMemory(path=d / "skills.json"),
            automation_store=AutomationStore(path=d / "automations.json"),
        )
        self.service.create_skill("focus mode", "switch to workspace 3")
        # Never reach a real coding agent from tests (it would spend quota and act for real).
        self.service._coding.run = self._no_agent  # type: ignore[method-assign]

    def _no_agent(self, *a: Any, **k: Any) -> Any:
        raise AssertionError("test reached the coding agent")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_run_offers_undo_and_undo_that_reverts(self) -> None:
        r = self.service.run({"prompt": "focus mode"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.desktop.state.workspace, "3")
        self.assertEqual(r["undoable"], 1)
        self.assertTrue(r["actionGroupId"])
        self.assertEqual(r["suggestedActions"][0]["prompt"], "undo that")
        u = self.service.run({"prompt": "Undo that"})
        self.assertTrue(u["ok"], u)
        self.assertEqual(self.desktop.state.workspace, "1")
        self.assertEqual(self.service.run({"prompt": "undo"})["summary"], "Nothing to undo.")

    def test_undo_phrases(self) -> None:
        for phrase in ("undo", "undo that", "please undo what you just did", "revert the last action", "hey doji, take that back"):
            with self.subTest(phrase=phrase):
                self.service.run({"prompt": "focus mode"})
                self.assertEqual(self.service.run({"prompt": phrase})["summary"], "Undid: back to workspace 1.")
        # Not undo commands: these must reach the normal routes.
        from doji_linux.agent.service import _UNDO_RE

        for phrase in ("undo the last git commit", "how do I undo in vim", "revert my changes to main.py"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(_UNDO_RE.match(phrase))

    def test_unattended_runs_offer_no_undo_button_and_cannot_undo(self) -> None:
        r = self.service.run({"prompt": "focus mode", "unattended": True, "source": "automation", "automationId": "a1"})
        self.assertNotIn("undo that", [a.get("prompt") for a in r.get("suggestedActions") or []])
        self.assertEqual(self.service.action_history()["groups"][0]["source"], "automation")

    def test_skill_run_from_editor_is_undoable(self) -> None:
        sid = self.service.list_skills()["skills"][0]["id"]
        self.service.run_skill(sid)
        self.assertEqual(self.service.action_history()["groups"][0]["source"], "skill")
        self.assertTrue(self.service.undo()["ok"])
        self.assertEqual(self.desktop.state.workspace, "1")


class HttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.desktop = QuietDesktop()
        self.runtime = DojiRuntime(
            settings_store=SettingsStore(path=tmp / "settings.json"),
            desktop_service=self.desktop,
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

    def test_routes(self) -> None:
        self.desktop.switch_workspace("6")  # a direct API action, outside any run
        with urllib.request.urlopen(urllib.request.Request(self.base + "/v1/agent/actions", headers=self.runtime.auth_headers), timeout=5) as resp:
            listed = json.loads(resp.read())
        self.assertEqual(listed["count"], 1)
        gid = listed["groups"][0]["id"]
        undone = self._post("/v1/agent/actions/undo", {"groupId": gid})
        self.assertTrue(undone["ok"], undone)
        self.assertEqual(self.desktop.state.workspace, "1")
        self.assertTrue(self._post("/v1/agent/actions/clear", {})["ok"])
        with urllib.request.urlopen(urllib.request.Request(self.base + "/v1/agent/actions", headers=self.runtime.auth_headers), timeout=5) as resp:
            self.assertEqual(json.loads(resp.read())["count"], 0)


if __name__ == "__main__":
    unittest.main()
