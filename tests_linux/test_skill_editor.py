"""Tests for the skill editor: readable steps, editing, running, export/import and the HTTP routes."""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.request
from pathlib import Path

from doji_linux.agent.automations import AutomationStore
from doji_linux.agent.service import AgentRouteService
from doji_linux.agent.skill_memory import SkillMemory, portable_action
from doji_linux.agent.skill_steps import StepError, action_to_line, describe, line_to_action, lines_to_actions
from doji_linux.config import SettingsStore
from doji_linux.desktop_service import DesktopService
from doji_linux.server import DojiRuntime


class QuietDesktop(DesktopService):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, dict]] = []

    def list_apps(self) -> dict:
        return {"apps": [], "frontmostApp": None}

    def switch_workspace(self, workspace, *a, **k):  # type: ignore[override]
        self.calls.append(("switch_workspace", {"workspace": workspace}))
        return {"ok": True, "summary": f"Switched to workspace {workspace}."}

    def music_control(self, action, *a, **k):  # type: ignore[override]
        self.calls.append(("music_control", {"action": action}))
        return {"ok": True, "summary": f"Music {action}."}


class StepTextTests(unittest.TestCase):
    def test_round_trip_common_commands(self) -> None:
        for text in (
            "open firefox",
            "switch to workspace 3",
            "set volume to 40",
            "volume up by 10",
            "pause music",
            "press ctrl+t in firefox",
            "search youtube for lofi",
            "open github.com",
            "open github.com in this tab",
            "search the web for tea",
            "play lofi on youtube",
            "move firefox to 100, 200",
            "resize firefox to 800 x 600",
            "set frame firefox 0 30 800 600",
            'type "hello" into kitty',
            "move firefox to workspace 2 and follow",
            "lock screen",
            "close spotify",
        ):
            with self.subTest(text=text):
                self.assertEqual(action_to_line(line_to_action(text)), text)

    def test_learned_int_args_still_read_as_text(self) -> None:
        self.assertEqual(action_to_line({"tool": "switch_workspace", "args": {"workspace": 1}}), "switch to workspace 1")

    def test_unparseable_action_falls_back_to_json_and_round_trips(self) -> None:
        action = {"tool": "open_app", "args": {"app": "Files"}}  # "open files" is not a single-app command
        line = action_to_line(action)
        self.assertTrue(line.startswith("{"))
        self.assertEqual(line_to_action(line), action)

    def test_invalid_steps(self) -> None:
        with self.assertRaises(StepError):
            line_to_action("write me a poem about penguins")
        with self.assertRaises(StepError):
            line_to_action('{"tool": "click", "args": {}}')
        with self.assertRaises(StepError):
            line_to_action("{not json")
        with self.assertRaises(StepError):
            lines_to_actions(["", "# just a comment"])
        with self.assertRaises(StepError) as ctx:
            lines_to_actions(["open firefox", "make me a sandwich"])
        self.assertIn("Step 2", str(ctx.exception))
        with self.assertRaises(StepError):
            lines_to_actions(["pause music"] * 7)

    def test_portable(self) -> None:
        action = {"tool": "move_to_workspace", "args": {"window": "hypr:microsoft-edge:18121:18000007", "workspace": 12}}
        self.assertEqual(portable_action(action), {"tool": "move_to_workspace", "args": {"window": "microsoft-edge", "workspace": 12}})
        same = {"tool": "close_window", "args": {"window": "firefox"}}
        self.assertEqual(portable_action(same), same)

    def test_every_step_reads_as_words(self) -> None:
        for tool, args, words in (
            ("open_app", {"app": "Files"}, "open Files"),
            ("switch_workspace", {"workspace": "1"}, "switch to workspace 1"),
            ("type_text", {"window": "", "text": "hello"}, 'type "hello"'),
            ("type_text", {"window": "foot", "text": "htop", "submit": True}, 'type "htop" into foot and press Return'),
            ("type_text", {"window": "", "text": "Hi Ana,\n\nSee you."}, 'type "Hi Ana, See you."'),
            ("type_in_terminal", {"text": "df -h", "submit": True}, 'type "df -h" in a terminal and press Return'),
            ("clear_and_type", {"window": "", "text": "See you at 5", "submit": False}, 'replace the text with "See you at 5"'),
            ("find_in_app", {"window": "firefox", "query": "budget"}, 'find "budget" in firefox'),
            ("press_key", {"window": "", "key": "ctrl+End"}, "press ctrl+End"),
            ("set_clipboard", {"text": "hello"}, 'copy "hello"'),
            ("omarchy_action", {"action": "screenshot"}, "take a screenshot"),
            ("omarchy_action", {"action": "frobnicate"}, "omarchy action: frobnicate"),
        ):
            with self.subTest(words):
                action = {"tool": tool, "args": args}
                self.assertEqual(describe(action), words)
                self.assertEqual(line_to_action(action_to_line(action)), action)  # and the editor's line still means the same


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.desktop = QuietDesktop()
        self.skills = SkillMemory(path=self.dir / "skills.json")
        self.service = AgentRouteService(
            desktop=self.desktop,
            settings_store=SettingsStore(path=self.dir / "settings.json"),
            base_url_provider=lambda: None,
            skill_memory=self.skills,
            automation_store=AutomationStore(path=self.dir / "automations.json"),
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_create_list_and_match(self) -> None:
        r = self.service.create_skill("focus mode", "pause music\nswitch to workspace 3")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["skill"]["steps"], ["pause music", "switch to workspace 3"])
        listed = self.service.list_skills()
        self.assertEqual(listed["count"], 1)
        self.assertTrue(listed["skills"][0]["pinned"])
        self.assertEqual(self.service.predict_tier({"prompt": "focus mode"}), "learned")
        bad = self.service.create_skill("x", "write a poem")
        self.assertFalse(bad["ok"])
        self.assertIn("Step 1", bad["summary"])
        self.assertFalse(self.service.create_skill("", "pause music")["ok"])

    def test_edit_trigger_steps_and_pin(self) -> None:
        sid = self.service.create_skill("focus mode", "pause music")["skill"]["id"]
        r = self.service.update_skill(sid, {"trigger": "deep work", "steps": ["pause music", "switch to workspace 4"]})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["skill"]["promptKey"], "deep work")
        self.assertEqual(len(r["skill"]["actions"]), 2)
        self.assertIsNone(self.skills.match("focus mode"))
        self.assertIsNotNone(self.skills.match("deep work"))
        self.assertFalse(self.service.update_skill(sid, {"pinned": False})["skill"]["pinned"])
        self.service.create_skill("other", "pause music")
        clash = self.service.update_skill(sid, {"trigger": "other"})
        self.assertFalse(clash["ok"])
        self.assertIn("already uses", clash["summary"])
        self.assertFalse(self.service.update_skill(sid, {"steps": ["nonsense words here"]})["ok"])
        self.assertFalse(self.service.update_skill("nope", {"pinned": True})["ok"])

    def test_edit_rebuilds_template(self) -> None:
        sid = self.service.create_skill("go to workspace 3", "switch to workspace 3")["skill"]["id"]
        self.service.update_skill(sid, {"trigger": "jump to 5", "steps": ["switch to workspace 5"]})
        m = self.skills.match("jump to 7")
        self.assertIsNotNone(m, "the edited trigger's number became a slot")
        self.assertEqual(str(m.actions[0]["args"]["workspace"]), "7")

    def test_what_the_list_says(self) -> None:
        sid = self.service.create_skill("away", "move microsoft-edge to workspace 9")["skill"]["id"]
        view = self.service.list_skills()["skills"][0]
        self.assertEqual((view["does"], view["used"], view["risky"]), (["move microsoft-edge to workspace 9"], True, False))
        self.assertFalse(self.service.update_skill(sid, {"pinned": False})["skill"]["used"])  # "away" doesn't say what or where

    def test_delete(self) -> None:
        sid = self.service.create_skill("focus mode", "pause music")["skill"]["id"]
        self.assertEqual(self.service.delete_skill(sid)["summary"], 'Deleted "focus mode".')
        self.assertEqual(self.service.list_skills()["count"], 0)
        again = self.service.delete_skill(sid)
        self.assertEqual((again["ok"], again["summary"]), (False, "That skill isn't there any more."))

    def test_run_replays_steps(self) -> None:
        sid = self.service.create_skill("focus mode", "pause music\nswitch to workspace 3")["skill"]["id"]
        shown = self.desktop.cursor.subscribe()
        r = self.service.run_skill(sid)
        self.assertTrue(r["ok"], r)
        self.assertEqual([c[0] for c in self.desktop.calls], ["music_control", "switch_workspace"])
        said = [event["label"] for event in shown.queue if event["type"] == "status_label"]
        self.assertEqual(said, ["Step 1: Pause music", "Step 2: Switch to workspace 3"])
        self.assertFalse(self.service.run_skill("nope")["ok"])

    def test_export_import_round_trip(self) -> None:
        self.service.create_skill("focus mode", "pause music\nswitch to workspace 3")
        self.skills.remember_shortcut("edge away", [{"tool": "move_to_workspace", "args": {"window": "hypr:microsoft-edge:1:abc", "workspace": 9}}])
        self.service.create_skill("say hi", 'type "hi" into kitty')
        out = self.service.export_skills(str(self.dir / "pack.json"))
        self.assertTrue(out["ok"], out)
        pack = json.loads((self.dir / "pack.json").read_text())
        self.assertEqual(pack["format"], "doji-skills")
        edge = next(s for s in pack["skills"] if s["trigger"] == "edge away")
        self.assertEqual(edge["actions"][0]["args"]["window"], "microsoft-edge", "exports never carry one-off window ids")

        other = AgentRouteService(
            desktop=QuietDesktop(),
            settings_store=SettingsStore(path=self.dir / "s2.json"),
            base_url_provider=lambda: None,
            skill_memory=SkillMemory(path=self.dir / "skills2.json"),
            automation_store=AutomationStore(path=self.dir / "a2.json"),
        )
        first = other.import_skills({"path": str(self.dir / "pack.json")})
        self.assertTrue(first["ok"], first)
        self.assertEqual(first["counts"]["added"], 2)
        self.assertEqual([h["trigger"] for h in first["held"]], ["say hi"], "typing steps are held for review")
        self.assertEqual(first["summary"], "2 added. 1 not added yet, because it types or presses keys: look at the steps first.")
        again = other.import_skills({"path": str(self.dir / "pack.json"), "allowRisky": True})
        self.assertEqual(again["counts"], {"added": 1, "replaced": 0, "skipped": 2})
        replaced = other.import_skills({"path": str(self.dir / "pack.json"), "allowRisky": True, "replace": True})
        self.assertEqual(replaced["counts"]["replaced"], 3)
        self.assertEqual(other.list_skills()["count"], 3)

    def test_import_rejects_bad_input(self) -> None:
        self.assertFalse(self.service.import_skills({})["ok"])
        self.assertFalse(self.service.import_skills({"path": str(self.dir / "missing.json")})["ok"])
        self.assertFalse(self.service.import_skills({"data": {"format": "something-else", "skills": []}})["ok"])
        r = self.service.import_skills(
            {
                "data": {
                    "format": "doji-skills",
                    "skills": [
                        {"trigger": "ok one", "steps": ["pause music"]},
                        {"trigger": "", "steps": ["pause music"]},
                        {"trigger": "bad tool", "actions": [{"tool": "click", "args": {}}]},
                        {"trigger": "bad step", "steps": ["do my taxes"]},
                        "not an object",
                    ],
                }
            }
        )
        self.assertTrue(r["ok"])
        self.assertEqual(r["counts"]["added"], 1)
        self.assertEqual(len(r["errors"]), 4)


class HttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.runtime = DojiRuntime(
            settings_store=SettingsStore(path=tmp / "settings.json"),
            desktop_service=QuietDesktop(),
            manifest_path=tmp / "manifest.json",
            automation_store=AutomationStore(path=tmp / "automations.json"),
        )
        self.runtime.agent._skills = SkillMemory(path=tmp / "skills.json")
        self.tmp_path = tmp
        self.base = self.runtime.start(write_manifest=False)

    def tearDown(self) -> None:
        self.runtime.stop()
        self.tmp.cleanup()

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **self.runtime.auth_headers}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read())

    def test_routes(self) -> None:
        created = self._post("/v1/agent/skills/create", {"trigger": "focus mode", "steps": ["pause music"]})
        self.assertTrue(created["ok"], created)
        sid = created["skill"]["id"]
        self.assertTrue(self._post("/v1/agent/skills/update", {"id": sid, "pinned": False})["ok"])
        self.assertTrue(self._post("/v1/agent/skills/run", {"id": sid})["ok"])
        exported = self._post("/v1/agent/skills/export", {"path": str(self.tmp_path / "p.json")})
        self.assertTrue(exported["ok"])
        imported = self._post("/v1/agent/skills/import", {"path": exported["path"]})
        self.assertEqual(imported["counts"]["skipped"], 1)
        with urllib.request.urlopen(urllib.request.Request(self.base + "/v1/agent/skills", headers=self.runtime.auth_headers), timeout=5) as resp:
            listed = json.loads(resp.read())
        self.assertEqual(listed["skills"][0]["steps"], ["pause music"])


if __name__ == "__main__":
    unittest.main()
