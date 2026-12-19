"""The models the user can pick: where the lists come from, how the panels show them, and that picking one ends nothing."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from doji_linux.agent.coding_agent_planner import CodingAgentPlanner, tier_profile, who_works
from doji_linux.agent.fast_engine import EngineUnavailable, FastEngine
from doji_linux.agent.prompt_library import PromptLibrary
from doji_linux.config import SUPPORTED_CODING_AGENTS as ALL, DojiSettings, SettingsStore
from doji_linux.models import ModelLists, codex_models, read_list
from doji_linux.server import DojiRuntime
from doji_linux.usage_ledger import UsageLedger
from doji_linux.web_panel import page_file

from .fake_codex import FakeCodex
from .test_action_log import QuietDesktop

ROWS = {row["key"]: row for group in json.loads(page_file("/assets/settings.json")[0]) for row in group["rows"]}


class ListTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        home = patch("doji_linux.models.codex_home", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)

    def write(self, *models: dict[str, Any]) -> Path:
        path = self.home / "models_cache.json"
        path.write_text(json.dumps({"models": models}))
        return path

    def test_codex_offers_what_is_shown_and_can_see(self) -> None:
        path = self.write(
            {"slug": "a", "display_name": "A", "visibility": "list", "input_modalities": ["text", "image"]},
            {"slug": "b", "visibility": "list"},
            {"slug": "hidden", "visibility": "hide"},
            {"slug": "blind", "visibility": "list", "input_modalities": ["text"]},
        )
        self.assertEqual(codex_models(path), [{"value": "a", "label": "A"}, {"value": "b", "label": "b"}])
        self.assertEqual(ModelLists().of("codex"), ModelLists().codex())

    def test_a_codex_file_that_is_gone_or_different_is_no_list(self) -> None:
        self.assertEqual(ModelLists().codex(), [])
        path = self.home / "models_cache.json"
        for text in ("", "[]", '{"models": 5}', '{"models": ["a"]}', '{"models": [{"visibility": "list"}]}'):
            path.write_text(text)
            self.assertEqual(codex_models(path), [], text)

    def test_what_the_others_print(self) -> None:
        self.assertEqual(
            read_list("Fetching available models...\ngemini-high\tGemini (High)\n\nAvailable models:\nopencode/pickle\nnot a model\n"),
            [{"value": "gemini-high", "label": "Gemini (High)"}, {"value": "opencode/pickle", "label": "pickle"}],
        )

    def test_a_slow_list_comes_later_and_is_asked_for_once(self) -> None:
        now, arrived, asked = [0.0], threading.Event(), []

        def ask(agent: str) -> list[dict[str, str]]:
            asked.append(agent)
            return [{"value": "m", "label": "M"}]

        lists = ModelLists(arrived.set, ask=ask, clock=lambda: now[0])
        self.assertEqual(lists.of("agy"), [])
        self.assertTrue(arrived.wait(5))
        self.assertEqual(lists.of("agy"), [{"value": "m", "label": "M"}])
        now[0] = 3600.0
        lists.of("agy")
        self.assertEqual(asked, ["agy"])

    def test_a_failure_is_tried_again_later(self) -> None:
        now, asked = [0.0], threading.Semaphore(0)

        def ask(agent: str) -> list[dict[str, str]]:
            asked.release()
            return []

        lists = ModelLists(lambda: self.fail("nothing arrived"), ask=ask, clock=lambda: now[0])
        lists.of("opencode")
        self.assertTrue(asked.acquire(timeout=5))
        lists.of("opencode")
        self.assertFalse(asked.acquire(timeout=0.1))
        now[0] = 301.0
        lists.of("opencode")
        self.assertTrue(asked.acquire(timeout=5))

    def test_an_agent_without_a_list(self) -> None:
        self.assertEqual(ModelLists().of("something"), [])
        self.assertIn("opus", [m["value"] for m in ModelLists().of("claude")])


class SavingTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "settings.json"
        there = patch("doji_linux.config.detect_coding_agents", side_effect=lambda: [{"id": a, "available": a in self.installed} for a in ALL])
        there.start()
        self.addCleanup(there.stop)
        self.installed = ["claude", "codex", "agy"]

    def store(self, **saved: Any) -> SettingsStore:
        self.path.write_text(json.dumps(saved))
        return SettingsStore(self.path)

    def chosen(self, store: SettingsStore) -> list[tuple[str, str]]:
        s = store.get()
        return [(s.codingAgent, s.codingAgentModel), (s.quickAgent, s.quickModel), (s.screenAgent, s.screenModel)]

    def test_the_settings_come_with_the_lists(self) -> None:
        runtime = SimpleNamespace(
            settings_store=SimpleNamespace(to_response_dict=dict), speech_output=MagicMock(), speech_input=MagicMock(), _open_apps=list,
            models=ModelLists(ask=lambda agent: []),
        )
        with patch("doji_linux.models.detect_coding_agents", return_value=[{"id": "claude", "available": True}, {"id": "agy", "available": False}]):
            payload = DojiRuntime.settings_payload(runtime)  # type: ignore[arg-type]
        self.assertEqual(payload["models"], {"claude": ModelLists().of("claude")})

    def test_a_model_belongs_to_its_agent(self) -> None:
        store = self.store(codingAgent="claude", codingAgentModel="opus", quickAgent="agy", quickModel="flash")
        store.update({"codingAgent": "codex"})
        self.assertEqual(self.chosen(store), [("codex", ""), ("agy", "flash"), ("", "")])
        store.update({"quickAgent": "claude", "quickModel": "haiku", "screenAgent": "agy", "screenModel": "pro"})
        store.update({"codingAgent": "codex", "maxSteps": 20})
        self.assertEqual(self.chosen(SettingsStore(self.path)), [("codex", ""), ("claude", "haiku"), ("agy", "pro")])
        store.update({"quickAgent": "", "screenAgent": "", "codingAgentModel": "gpt"})
        self.assertEqual(self.chosen(store), [("codex", "gpt"), ("", ""), ("", "")])
        store.update({"quickAgent": "rocket", "screenAgent": 5})
        self.assertEqual(self.chosen(store)[1:], [("", ""), ("", "")])

    def test_settings_from_before_each_job_had_its_agent(self) -> None:
        store = self.store(codingAgent="claude", codingAgentModel="opus", quickModel="sonnet")
        store.update({"codingAgent": "codex"})
        self.assertEqual(self.chosen(store), [("codex", ""), ("claude", "sonnet"), ("", "")])

    def test_an_agent_that_is_gone_takes_its_model_along(self) -> None:
        self.installed = ["codex"]
        store = self.store(codingAgent="claude", codingAgentModel="opus", quickModel="sonnet", screenAgent="agy", screenModel="pro")
        self.assertEqual(self.chosen(store), [("codex", ""), ("", ""), ("", "")])

    def test_one_agent_for_everything(self) -> None:
        mixed = DojiSettings(codingAgent="claude", codingAgentModel="opus", quickAgent="codex", quickModel="gpt", screenAgent="agy")
        for agent, big, small in (("claude", ("claude", "opus"), ("claude", "opus")), ("codex", ("codex", ""), ("codex", "gpt")), ("agy", ("agy", ""), ("agy", ""))):
            settings = replace(mixed)
            settings.use_only(agent)
            self.assertEqual((who_works("task", settings, on_screen=True), who_works("quick", settings, on_screen=True)), (big, small))


class WhoWorksTests(unittest.TestCase):
    """Each kind of work goes to the agent and model the user chose for it."""

    MIXED = DojiSettings(codingAgent="claude", codingAgentModel="opus", quickAgent="codex", quickModel="gpt", screenEngine="agent", screenAgent="agy", screenModel="pro")

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.planner = CodingAgentPlanner(
            QuietDesktop(), lambda: "http://127.0.0.1:1",  # type: ignore[arg-type]
            prompts=PromptLibrary(memory_path=Path(tmp.name) / "USER.md"), usage_ledger=UsageLedger(Path(tmp.name) / "usage.json"),
        )
        self.did: list[tuple[str, str]] = []
        self.installed = ["claude", "codex", "agy"]
        there = [{"id": a, "path": a, "available": True} for a in ("codex", "claude")]
        for patcher in (
            patch.object(self.planner, "_run_agent", side_effect=self.agent),
            patch.object(self.planner, "_start_plan_probe", return_value=None),
            patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True),
            patch("doji_linux.agent.coding_agent_planner.shutil.which", side_effect=lambda name: name if name in self.installed else None),
            patch("doji_linux.agent.coding_agent_planner.detect_coding_agents", side_effect=lambda: [a for a in there if a["id"] in self.installed]),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def agent(self, agent: str, _binary: str, _prompt: str, *rest: Any) -> str:
        self.did.append((agent, rest[-1].model))
        return "Done."

    def ask(self, *requests: str, settings: DojiSettings | None = None) -> list[tuple[str, str]]:
        self.did.clear()
        for request in requests:
            self.assertTrue(self.planner.run(request, settings or self.MIXED)["ok"])
        return list(self.did)

    def test_by_kind_of_work(self) -> None:
        self.assertEqual(
            self.ask("click the blue button", "fix the bug in my python script", "how much disk space is left"),
            [("agy", "pro"), ("claude", "opus"), ("codex", "gpt")],
        )

    def test_the_screen_by_size_of_the_job(self) -> None:
        settings = replace(self.MIXED, screenAgent="", screenModel="")
        self.assertEqual(self.ask("click the blue button", settings=settings), [("codex", "gpt")])

    def test_the_effort_in_a_model_s_name_counts(self) -> None:
        efforts = [tier_profile("quick", DojiSettings(quickAgent="agy", quickModel=m)).agy_effort for m in ("gemini-high", "gemini", "")]
        self.assertEqual(efforts, ["", "low", "low"])

    def test_an_answer_goes_to_whoever_asked(self) -> None:
        self.assertEqual(self.ask("fix the bug in my python script", "yes", "the second one"), [("claude", "opus")] * 3)
        self.assertEqual(self.ask("click the blue button", "go ahead"), [("agy", "pro")] * 2)
        self.assertEqual(self.ask("fix the bug in my python script", "now click save"), [("claude", "opus"), ("agy", "pro")])
        self.planner.reset_sessions()
        self.assertEqual(self.ask("yes")[0][0], "agy")

    def test_without_that_agent_another_one_does_it_with_its_own_model(self) -> None:
        self.installed = ["claude", "codex"]
        self.assertEqual(self.ask("click the blue button"), [("claude", "opus")])
        self.installed = ["codex"]
        self.assertEqual(self.ask("fix the bug in my python script"), [("codex", "")])


@unittest.skipUnless(shutil.which("node"), "needs Node to run the panels' shared code")
class PanelTests(unittest.TestCase):
    SETTINGS = {
        "backend": "coding_agent", "screenEngine": "fast", "fastModel": "terra", "codingAgent": "claude", "codingAgentModel": "opus",
        "quickAgent": "", "quickModel": "", "screenAgent": "", "screenModel": "",
        "detectedCodingAgents": [{"id": "claude", "name": "Claude", "available": True}, {"id": "codex", "name": "Codex", "available": True},
                                 {"id": "opencode", "name": "OpenCode", "available": True}, {"id": "agy", "name": "Antigravity", "available": False}],
        "models": {"claude": [{"value": "opus", "label": "Opus"}], "codex": [{"value": "terra", "label": "Terra"}], "opencode": []},
    }

    def js(self, expression: str, **settings: Any) -> Any:
        code = page_file("/assets/shared.js")[0].decode() + f"""
            const all = {page_file("/assets/words.json")[0].decode()}, words = {{ t: (key) => all[key] }}
            const rows = {json.dumps(ROWS)}, settings = {json.dumps({**self.SETTINGS, **settings})}
            const labels = (row) => Panel.optionsFor(row, settings, words).map((o) => o.label)
            console.log(JSON.stringify({expression}))"""
        return json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=20, check=True).stdout)

    def test_every_agent_there_is_can_be_picked(self) -> None:
        every = ["Claude: its default", "Claude: Opus", "Codex: its default", "Codex: Terra", "OpenCode: its default"]
        self.assertEqual(
            self.js("[labels(rows.codingAgentModel), labels(rows.quickModel), labels(rows.screenModel)]"),
            [every, ["As for bigger jobs", *every],
             ["By size, as below", "Codex: Terra", "Claude: its default", "Claude: Opus", "OpenCode: its default"]],
        )
        self.assertEqual(self.js("Object.values(rows).filter((r) => r.kind === 'model' && Panel.shown(r, settings)).length", detectedCodingAgents=[]), 0)

    def test_what_is_saved_is_what_is_shown(self) -> None:
        pick = "((row, value) => { const now = { ...settings, ...Panel.change(row, value) }; return [Panel.change(row, value), Panel.valueOf(row, now) === value] })"
        for row, value, patch_ in (
            ("codingAgentModel", "codex/terra", {"codingAgent": "codex", "codingAgentModel": "terra"}),
            ("codingAgentModel", "opencode/", {"codingAgent": "opencode", "codingAgentModel": ""}),
            ("quickModel", "opencode/opencode/pickle", {"quickAgent": "opencode", "quickModel": "opencode/pickle"}),
            ("quickModel", "", {"quickAgent": "", "quickModel": ""}),
            ("screenModel", "codex/terra", {"screenEngine": "fast", "fastModel": "terra"}),
            ("screenModel", "claude/opus", {"screenEngine": "agent", "screenAgent": "claude", "screenModel": "opus"}),
            ("screenModel", "", {"screenEngine": "agent", "screenAgent": "", "screenModel": ""}),
        ):
            self.assertEqual(self.js(f"{pick}(rows.{row}, {json.dumps(value)})"), [patch_, True], value)

    def test_a_model_the_user_wrote_down_stays_in_the_list(self) -> None:
        self.assertEqual(self.js("labels(rows.codingAgentModel)", codingAgentModel="my-own")[2], "Claude: my-own")
        self.assertIn("Codex: my-own", self.js("labels(rows.screenModel)", fastModel="my-own"))

    def test_the_mac_s_own_voices(self) -> None:
        status = {"system": True, "systemVoices": ["Ava (Premium)", "Samantha"], "espeakNg": False, "piper": False, "kokoro": False}
        self.assertEqual(self.js("labels(rows.voice)", ttsStatus=status), ["Automatic", "The Mac's own", "Ava (Premium)", "Samantha"])
        self.assertEqual(self.js("Panel.change(rows.voice, 'system/Ava (Premium)')"), {"ttsEngine": "system", "ttsVoice": "Ava (Premium)"})
        self.assertEqual(self.js("Panel.valueOf(rows.voice, settings)", ttsEngine="system", ttsVoice="auto"), "system")
        # One that this list no longer has stays in it.
        self.assertEqual(self.js("labels(rows.voice)", ttsStatus=status, ttsEngine="system", ttsVoice="Zoe (Enhanced)")[-1], "Zoe (Enhanced)")

    def test_without_codex_the_screen_goes_by_size(self) -> None:
        claude = self.SETTINGS["detectedCodingAgents"][:1]  # type: ignore[index]
        self.assertEqual(self.js("Panel.valueOf(rows.screenModel, settings)", detectedCodingAgents=claude), "")


class ChangingDuringARunTests(unittest.TestCase):
    def test_another_model_never_ends_the_run_that_is_on(self) -> None:
        codex = FakeCodex([("wait",)], [("say", "Ok.")])
        with tempfile.TemporaryDirectory() as tmp:
            engine = FastEngine(command=["codex"], server_factory=codex.factory, is_signed_in=lambda: True, work_dir=Path(tmp))  # type: ignore[arg-type]
            self.addCleanup(engine.close)
            stopping, ready = threading.Event(), threading.Event()
            game = threading.Thread(target=lambda: engine.run(
                "play", None, instructions="rules", model="one", stopped=stopping.is_set, on_ready=ready.set))
            game.start()
            try:
                self.assertTrue(ready.wait(5))
                self.assertFalse(engine.warm("rules", "two"))
                with self.assertRaises(EngineUnavailable):
                    engine.run("click", None, instructions="rules", model="two")
                self.assertEqual((len(codex.servers), codex.servers[0].alive, engine.available()), (1, True, True))
            finally:
                stopping.set()
                game.join(5)
            self.assertFalse(game.is_alive())
            self.assertEqual(engine.run("click", None, instructions="rules", model="two").summary, "Ok.")
            self.assertEqual(len(codex.servers), 2)


if __name__ == "__main__":
    unittest.main()
