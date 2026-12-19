"""Tier triage, markdown prompt library, memory, and per-tier CLI wiring."""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from doji_linux.agent.classifier import classify_tier, is_follow_up_reply, needs_visual_context
from doji_linux.agent.coding_agent_planner import CodingAgentPlanner, _duration, codex_sandbox_args, tier_profile
from doji_linux.agent.prompt_library import USER_MEMORY_HEADER, PromptLibrary
from doji_linux.config import ADD_AGENT, DojiSettings
from doji_linux.cursor_hub import CursorHub
from doji_linux.desktop_service import DesktopService
from doji_linux.usage_ledger import UsageLedger

FAKE_OBS = {
    "frontmostApp": {"name": "foot"},
    "runningApps": [{"name": "foot", "bundleID": "foot", "onscreenWindowCount": 1}],
    "frontmostWindows": [],
    "currentMouseAppKit": {"x": 1, "y": 2},
    "observedWindow": {
        "screenshot": {"imagePath": "/tmp/doji-test-shot.png", "pixelWidth": 800, "pixelHeight": 600},
        "tree": {"renderedTextPreview": "[1] push button: Save"},
    },
}


class TestTierClassification(unittest.TestCase):
    CASES = {
        # questions
        "who invented Linux?": "answer",
        "what's the capital of France": "answer",
        # one goal on the desktop / machine
        "open firefox and maximize it": "quick",
        "what's on my screen?": "quick",
        "hey doji open my downloads folder": "quick",
        "how much disk space do I have left?": "quick",
        "summarize this page": "quick",
        "remember that I prefer Firefox": "quick",
        "click the save button": "quick",
        "search youtube for lofi and play the first video": "quick",
        # several steps, files, or cross-app work
        "organize my Downloads folder by file type": "task",
        "fix the failing tests": "task",
        "open firefox and write an email to bob": "task",
        "find the PDF I downloaded yesterday, rename it and open it": "task",
        "list the three largest files in my Downloads folder then open that folder": "task",
        "open spotify, play my liked songs and set volume to 30": "task",
        "can you please create a new note called groceries": "task",
    }

    def test_tier_table(self) -> None:
        for prompt, expected in self.CASES.items():
            with self.subTest(prompt=prompt):
                self.assertEqual(classify_tier(prompt), expected)

    def test_empty_prompt_is_answer(self) -> None:
        self.assertEqual(classify_tier(""), "answer")

    def test_visual_context_detection(self) -> None:
        self.assertTrue(needs_visual_context("what's on my screen?"))
        self.assertTrue(needs_visual_context("click the save button"))
        self.assertTrue(needs_visual_context("summarize this tab"))
        self.assertFalse(needs_visual_context("open firefox and maximize it"))
        self.assertFalse(needs_visual_context("who invented Linux?"))
        self.assertFalse(needs_visual_context("search youtube on new tab"))
        self.assertFalse(needs_visual_context("open theme menu"))


class TestPromptLibrary(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.user_dir = self.tmp / "prompts"
        self.memory = self.tmp / "USER.md"
        self.lib = PromptLibrary(user_dir=self.user_dir, memory_path=self.memory)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def compose(self, tier: str, mode: str = "auto_with_guardrails") -> str:
        return self.lib.compose_system_prompt(tier, safety_mode=mode, workspace_dir="/home/u", base_url="http://127.0.0.1:5")

    def test_tiers_get_their_own_instructions(self) -> None:
        answer, quick, task = self.compose("answer"), self.compose("quick"), self.compose("task")
        self.assertIn("This request: a question", answer)
        self.assertNotIn("Using Doji's desktop tools", answer)  # TOOLS.md skipped for questions
        self.assertIn("This request: a quick task", quick)
        self.assertIn("Using Doji's desktop tools", quick)
        self.assertIn("This request: a multi-step task", task)
        for text in (answer, quick, task):
            self.assertNotIn("{{", text)
            self.assertIn("# Doji", text)

    def test_only_active_safety_mode_is_included(self) -> None:
        text = self.compose("task", mode="confirm_destructive")
        self.assertIn("Mode: confirm destructive", text)
        self.assertNotIn("Mode: unrestricted", text)
        self.assertNotIn("<!-- mode:", text)
        self.assertIn("Never run, without the user naming", text)  # shared rules kept
        self.assertIn("Mode: auto with guardrails", self.compose("task", mode="bogus"))

    def test_user_override_wins_and_reloads_on_change(self) -> None:
        override = self.user_dir / "tiers" / "quick.md"
        override.parent.mkdir(parents=True)
        override.write_text("# Custom quick rules v1\n", encoding="utf-8")
        self.assertIn("Custom quick rules v1", self.compose("quick"))
        self.assertNotIn("This request: a quick task", self.compose("quick"))
        time.sleep(0.01)
        override.write_text("# Custom quick rules v2\n", encoding="utf-8")
        later = override.stat().st_mtime + 1
        import os

        os.utime(override, (later, later))
        self.assertIn("Custom quick rules v2", self.compose("quick"))

    def test_missing_agent_file_falls_back(self) -> None:
        lib = PromptLibrary(bundled_dir=self.tmp / "empty", user_dir=self.user_dir, memory_path=self.memory)
        text = lib.compose_system_prompt("task", safety_mode="auto_with_guardrails", workspace_dir="/", base_url="")
        self.assertIn("You are Doji", text)

    def test_memory_is_included_without_header_and_capped(self) -> None:
        self.assertIn("(nothing saved yet)", self.compose("quick"))
        self.assertFalse(self.memory.exists())  # reading never creates the file
        self.lib.ensure_memory_file()
        self.assertEqual(self.memory.read_text(encoding="utf-8"), USER_MEMORY_HEADER)
        with self.memory.open("a", encoding="utf-8") as fh:
            fh.write("- Browser is Firefox\n")
        text = self.compose("quick")
        self.assertIn("- Browser is Firefox", text)
        self.assertNotIn("# About me", text)
        self.assertIn(str(self.memory), text)

        with self.memory.open("a", encoding="utf-8") as fh:
            for i in range(200):
                fh.write(f"- fact number {i:03d} padding padding\n")
        facts = self.lib.read_memory()
        self.assertLessEqual(len(facts), 2100)
        self.assertIn("fact number 199", facts)  # newest kept
        self.assertNotIn("Browser is Firefox", facts)  # oldest dropped
        self.assertTrue(facts.startswith("(older entries omitted)"))


class TestPlannerTiers(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.desktop = DesktopService(cursor_hub=CursorHub())
        self.planner = CodingAgentPlanner(
            desktop=self.desktop,
            base_url_provider=lambda: "http://127.0.0.1:9",
            prompts=PromptLibrary(user_dir=tmp / "p", memory_path=tmp / "USER.md"),
            usage_ledger=UsageLedger(tmp / "usage.json"),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def observe_calls(self, prompt: str) -> tuple[list[dict], str, str | None]:
        calls: list[dict] = []

        def fake_observe(**kwargs):
            calls.append(kwargs)
            return FAKE_OBS

        with patch.object(self.desktop, "observe_desktop", side_effect=fake_observe):
            text, shot = self.planner.build_context_prompt(prompt, None, DojiSettings())
        return calls, text, shot

    def test_answer_tier_skips_desktop_snapshot(self) -> None:
        calls, text, shot = self.observe_calls("who invented Linux?")
        self.assertEqual(calls, [])
        self.assertIsNone(shot)
        self.assertNotIn("Desktop snapshot", text)
        self.assertIn("User request: who invented Linux?", text)

    def test_quick_tier_screenshots_only_when_visual(self) -> None:
        calls, _, _ = self.observe_calls("open firefox and maximize it")
        self.assertEqual(calls[0]["image_mode"], "omit")
        self.assertFalse(calls[0]["include_window_state"])

        calls, text, shot = self.observe_calls("what's on my screen?")
        self.assertEqual(calls[0]["image_mode"], "path")
        self.assertTrue(calls[0]["include_window_state"])
        self.assertEqual(shot, "/tmp/doji-test-shot.png")
        self.assertIn("push button: Save", text)

    def test_task_tier_takes_full_snapshot(self) -> None:
        calls, _, _ = self.observe_calls("organize my Downloads folder by file type")
        self.assertEqual(calls[0]["image_mode"], "path")
        self.assertTrue(calls[0]["include_window_state"])

    def test_tier_profiles(self) -> None:
        settings = DojiSettings(codingAgentModel="opus", quickModel="haiku", timeoutSeconds=240, persistSession=True)
        quick = tier_profile("quick", settings)
        task = tier_profile("task", settings)
        self.assertEqual((quick.model, quick.resume, quick.timeout), ("haiku", False, 240))
        self.assertEqual((task.model, task.resume, task.timeout), ("opus", True, 240))
        self.assertEqual(tier_profile("answer", settings).timeout, 240)
        # 0 disables the timeout across every tier.
        self.assertEqual(tier_profile("answer", DojiSettings(timeoutSeconds=0)).timeout, 0)
        # The user's own timeout still caps every tier.
        self.assertEqual(tier_profile("quick", DojiSettings(timeoutSeconds=30)).timeout, 30)
        # No quick model set -> everything uses the main model.
        self.assertEqual(tier_profile("quick", DojiSettings(codingAgentModel="opus")).model, "opus")

    def claude_cmd(self, prompt: str, settings: DojiSettings) -> tuple[list[str], dict]:
        captured: dict = {}

        def fake_stream(**kwargs):
            captured.update(kwargs)
            return "ok"

        with patch.object(self.planner, "build_context_prompt", return_value=("prompt", None)), patch.object(
            self.planner, "_stream_ndjson_cli", side_effect=fake_stream
        ):
            self.planner._run_claude("claude", prompt, settings, None, "doji", [], [], None)
        return captured["cmd"], captured

    def test_quick_runs_fresh_with_quick_model_and_task_resumes(self) -> None:
        self.planner._session_ids["claude"] = "sess-1"
        settings = DojiSettings(codingAgent="claude", codingAgentModel="opus", quickModel="haiku")

        cmd, kw = self.claude_cmd("open firefox and maximize it", settings)
        self.assertNotIn("--resume", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "haiku")
        self.assertFalse(kw["capture_session"])
        self.assertIn("This request: a quick task", cmd[cmd.index("--append-system-prompt") + 1])

        cmd, kw = self.claude_cmd("organize my Downloads folder by file type", settings)
        self.assertEqual(cmd[cmd.index("--resume") + 1], "sess-1")
        self.assertEqual(cmd[cmd.index("--model") + 1], "opus")
        self.assertTrue(kw["capture_session"])
        self.assertIn("This request: a multi-step task", cmd[cmd.index("--append-system-prompt") + 1])

    def test_codex_gets_tier_prompt_inline(self) -> None:
        captured: dict = {}

        def fake_stream(**kwargs):
            captured.update(kwargs)
            return "ok"

        with patch.object(self.planner, "build_context_prompt", return_value=("User request: hi\n", None)), patch.object(
            self.planner, "_stream_ndjson_cli", side_effect=fake_stream
        ):
            self.planner._run_codex("codex", "who invented Linux?", DojiSettings(codingAgent="codex"), None, "doji", [], [], None)
        cmd = captured["cmd"]
        self.assertEqual(cmd[-2], "--")
        self.assertIn("This request: a question", cmd[-1])
        self.assertTrue(cmd[-1].rstrip().endswith("User request: hi"))

    def test_timeout_is_reported_as_timeout_not_cancel(self) -> None:
        settings = DojiSettings(codingAgent="claude")

        def fake_run_claude(*args, **kwargs):
            self.planner._on_timeout(self.planner._local.run_id)
            return ""

        with patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True), patch(
            "doji_linux.agent.coding_agent_planner.shutil.which", return_value="/usr/bin/claude"
        ), patch.object(self.planner, "_run_claude", side_effect=fake_run_claude):
            result = self.planner.run("organize my Downloads folder by file type", settings)
        self.assertFalse(result["ok"])
        self.assertEqual(result["tier"], "task")
        self.assertRegex(result["summary"], r"^Doji stopped after .+ You can change that in the settings\.$")
        self.assertNotEqual(result["runId"], "doji")  # unique per run, not the shared cursor id
        self.assertFalse(self.planner.session_snapshot()["activeRun"])  # state released

    def test_a_failure_says_why_and_what_to_do(self) -> None:
        planner = "doji_linux.agent.coding_agent_planner"
        settings = DojiSettings(codingAgent="claude")

        def ask(which: str | None, signed_in: bool | None = True) -> str:
            detected = [{"id": "claude", "available": which is not None, "path": which}]
            with patch(f"{planner}.has_default_network_route", return_value=True), patch(f"{planner}.shutil.which", return_value=which), \
                    patch(f"{planner}.detect_coding_agents", return_value=detected), patch(f"{planner}.agent_signed_in", return_value=signed_in), \
                    patch.object(self.planner, "_run_claude", side_effect=RuntimeError("the file is locked.")):
                return self.planner.run("organize my Downloads folder by file type", settings)["summary"]

        self.assertEqual(
            ask(None), f"Doji needs an agent for this, and there is none on this computer. Run this in a terminal: {ADD_AGENT}"
        )
        self.assertEqual(ask("/usr/bin/claude", False), "Claude isn't signed in. Run this in a terminal: claude auth login")
        self.assertEqual(ask("/usr/bin/claude"), "Claude couldn't finish this: the file is locked.")

    def test_an_agent_that_cant_work_never_looks_like_an_answer(self) -> None:
        """Claude and agy end with a normal looking result when nobody is signed in or the plan is used up."""
        planner = "doji_linux.agent.coding_agent_planner"

        def ask(agent: str, *events: dict) -> tuple[dict, list[str]]:
            with tempfile.TemporaryDirectory() as folder:
                program = Path(folder) / agent
                lines = "\n".join(json.dumps(event) for event in events)
                program.write_text(f"#!/bin/sh\ncat <<'EOF'\n{lines}\nEOF\nexit 1\n", encoding="utf-8")
                program.chmod(0o755)
                said: list[str] = []
                # Without this the planner would look at the real desktop (hyprctl), and fail where there is none.
                with patch(f"{planner}.has_default_network_route", return_value=True), patch(f"{planner}.shutil.which", return_value=str(program)), \
                        patch(f"{planner}.agent_signed_in", return_value=True), \
                        patch.object(self.planner, "build_context_prompt", return_value=("organize my Downloads folder by file type", None)):
                    result = self.planner.run("organize my Downloads folder by file type", DojiSettings(codingAgent=agent, warmWorker=False), on_delta=said.append)
            return result, said

        def claude(text: str) -> tuple[dict, list[str]]:
            return ask("claude", {"type": "assistant", "error": "authentication_failed", "message": {"content": [{"type": "text", "text": text}]}},
                       {"type": "result", "subtype": "success", "is_error": True, "result": text})

        for result, said, expected in (
            (*claude("Not logged in · Please run /login"), "Claude isn't signed in. Run this in a terminal: claude auth login"),
            (*claude("unexpected status 402 Payment Required, auth error code: deactivated_workspace"), "Claude is signed in to a ChatGPT workspace that was closed. Sign in with another account. Run this in a terminal: claude auth login"),
            (*claude("API Error: 401 OAuth token has expired."), "Claude isn't signed in. Run this in a terminal: claude auth login"),
            (*claude("You've hit your weekly limit · resets 1pm"), "Claude couldn't finish this: You've hit your weekly limit · resets 1pm"),
            (*ask("agy", {"event": "result", "result": {"status": "ERROR", "response": "", "error": "authentication failed or timed out"}}),
             "Antigravity isn't signed in. Run this in a terminal: agy"),
        ):
            self.assertEqual((result["ok"], result["status"], result["summary"]), (False, "failed", expected))
            self.assertEqual(said, [])

    def test_limits_are_said_in_round_units(self) -> None:
        said = [_duration(seconds) for seconds in (3600, 7200, 60, 1800, 90, 45)]
        self.assertEqual(said, ["1 hour", "2 hours", "1 minute", "30 minutes", "90 seconds", "45 seconds"])

    def test_concurrent_runs_on_shared_cursor_get_separate_state(self) -> None:
        """Regression: runs were keyed by cursor id, and every panel run shares cursor 'doji'."""
        import threading

        settings = DojiSettings(codingAgent="claude")
        started = threading.Barrier(3)
        release = threading.Event()
        results: dict[str, dict] = {}

        def fake_run_claude(*args, **kwargs):
            started.wait(timeout=5)
            release.wait(timeout=5)
            return "done"

        def worker(name: str) -> None:
            results[name] = self.planner.run("who invented Linux?", settings)

        with patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True), patch(
            "doji_linux.agent.coding_agent_planner.shutil.which", return_value="/usr/bin/claude"
        ), patch.object(self.planner, "_run_claude", side_effect=fake_run_claude):
            threads = [threading.Thread(target=worker, args=(n,)) for n in ("one", "two")]
            for t in threads:
                t.start()
            started.wait(timeout=5)
            ids = self.planner.session_snapshot()["activeRunIds"]
            self.assertEqual(len(ids), 2)
            self.planner.cancel_active(ids[0])
            release.set()
            for t in threads:
                t.join(timeout=5)

        statuses = sorted(r["summary"] for r in results.values())
        self.assertEqual(statuses, ["Stopped.", "done"])
        self.assertNotEqual(results["one"]["runId"], results["two"]["runId"])


class TestConcurrentRuns(unittest.TestCase):
    def setUp(self) -> None:
        self.planner = CodingAgentPlanner(desktop=DesktopService(cursor_hub=CursorHub()), base_url_provider=lambda: "")
        self.procs: list[subprocess.Popen] = []

    def tearDown(self) -> None:
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
            proc.wait()

    def sleeper(self) -> subprocess.Popen:
        proc = subprocess.Popen(["sleep", "30"], start_new_session=True)
        self.procs.append(proc)
        return proc

    def test_timeout_of_one_run_leaves_the_other_running(self) -> None:
        for rid in ("a", "b"):
            self.planner._begin_run_state(rid)
        a, b = self.sleeper(), self.sleeper()
        self.planner._attach_proc("a", a)
        self.planner._attach_proc("b", b)

        self.planner._on_timeout("a")
        a.wait(timeout=5)
        self.assertTrue(self.planner._was_timed_out("a"))
        self.assertIsNone(b.poll())
        self.assertFalse(self.planner._was_cancelled("b"))
        self.assertEqual(self.planner.session_snapshot()["activeRunIds"], ["b"])

    def test_cancel_by_id_and_cancel_all(self) -> None:
        for rid in ("a", "b", "c"):
            self.planner._begin_run_state(rid)
            self.planner._attach_proc(rid, self.sleeper())
        self.assertTrue(self.planner.cancel_active("b"))
        self.assertFalse(self.planner._was_cancelled("a"))
        self.assertFalse(self.planner.cancel_active("missing"))
        self.assertTrue(self.planner.cancel_active())
        self.assertTrue(all(self.planner._was_cancelled(r) for r in ("a", "b", "c")))
        for proc in self.procs:
            proc.wait(timeout=5)

    def test_stop_before_process_starts_is_not_lost(self) -> None:
        self.planner._begin_run_state("a")
        self.planner.cancel_active()  # Stop pressed while the snapshot was still being taken
        proc = self.sleeper()
        self.planner._attach_proc("a", proc)
        self.assertIsNotNone(proc.wait(timeout=5))
        self.assertTrue(self.planner._was_cancelled("a"))

    def test_finished_run_state_is_released(self) -> None:
        self.planner._begin_run_state("a")
        self.planner._end_run_state("a")
        self.assertFalse(self.planner.session_snapshot()["activeRun"])


class TestFollowUps(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.planner = CodingAgentPlanner(
            desktop=DesktopService(cursor_hub=CursorHub()),
            base_url_provider=lambda: "",
            prompts=PromptLibrary(user_dir=tmp / "p", memory_path=tmp / "USER.md"),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_reply_detection(self) -> None:
        for text in ("yes", "go ahead", "the second one", "also rename the other one", "no", "what about the pdf?"):
            with self.subTest(text=text):
                self.assertTrue(is_follow_up_reply(text))
        for text in ("who invented linux?", "open firefox", "yesterday I downloaded a file"):
            with self.subTest(text=text):
                self.assertFalse(is_follow_up_reply(text))

    def test_short_reply_continues_a_recent_task_only(self) -> None:
        self.assertEqual(self.planner.effective_tier("yes"), "answer")  # no task yet
        self.planner._last_task_at = time.time()
        self.assertEqual(self.planner.effective_tier("yes"), "task")
        self.assertEqual(self.planner.effective_tier("who invented Linux?"), "answer")  # new question
        self.planner._last_task_at = time.time() - 3600
        self.assertEqual(self.planner.effective_tier("yes"), "answer")  # too long ago
        self.planner._last_task_at = time.time()
        self.planner.reset_sessions()
        self.assertEqual(self.planner.effective_tier("yes"), "answer")

    def codex_cmd(self, prompt: str) -> list[str]:
        captured: dict = {}

        def fake_stream(**kwargs):
            captured.update(kwargs)
            return "ok"

        with patch.object(self.planner, "build_context_prompt", return_value=("User request: x\n", None)), patch.object(
            self.planner, "_stream_ndjson_cli", side_effect=fake_stream
        ):
            self.planner._run_codex("codex", prompt, DojiSettings(codingAgent="codex"), None, "doji", [], [], None)
        return captured["cmd"]

    def test_codex_resumes_task_thread(self) -> None:
        self.assertNotIn("resume", self.codex_cmd("organize my Downloads folder by file type"))  # no thread yet
        self.planner._session_ids["codex"] = "thread-123"
        cmd = self.codex_cmd("organize my Downloads folder by file type")
        self.assertEqual(cmd[1:4], ["exec", "resume", "--json"])
        self.assertEqual(cmd[-3:], ["--", "thread-123", "User request: x\n"])  # instructions not resent
        self.assertIn('sandbox_mode="workspace-write"', cmd)
        # Quick one-offs never resume the task thread.
        quick = self.codex_cmd("open firefox and maximize it")
        self.assertNotIn("resume", quick)
        self.assertNotIn("thread-123", quick)

class TestCodexMessages(unittest.TestCase):
    def test_summary_is_last_message_and_bubble_keeps_them_apart(self) -> None:
        planner = CodingAgentPlanner(desktop=DesktopService(cursor_hub=CursorHub()), base_url_provider=lambda: "")
        acc: list[str] = []
        deltas: list[str] = []
        state: dict = {"partial": False}
        kwargs = dict(agent_key="codex", cid="doji", steps=[], accumulated_text=acc, on_delta=deltas.append, stream_state=state)
        for text in ("I'll save that to memory.", "I'll remember you like dark themes."):
            planner._consume_stream_event(event={"type": "item.completed", "item": {"type": "agent_message", "text": text}}, **kwargs)
        self.assertEqual(state["last_message"], "I'll remember you like dark themes.")
        self.assertEqual(deltas[-1], "I'll save that to memory.\n\nI'll remember you like dark themes.")

class TestCodexSandbox(unittest.TestCase):
    def test_safety_mode_maps_to_sandbox(self) -> None:
        self.assertEqual(codex_sandbox_args("unrestricted"), ["-c", 'sandbox_mode="danger-full-access"'])
        for mode in ("auto_with_guardrails", "confirm_destructive", "unknown"):
            args = codex_sandbox_args(mode)
            self.assertIn('sandbox_mode="workspace-write"', args)
            self.assertIn("sandbox_workspace_write.network_access=true", args)

    def test_codex_command_uses_sandbox_for_safety_mode(self) -> None:
        planner = CodingAgentPlanner(desktop=DesktopService(cursor_hub=CursorHub()), base_url_provider=lambda: "")
        captured: dict = {}

        def fake_stream(**kwargs):
            captured.update(kwargs)
            return "ok"

        with patch.object(planner, "build_context_prompt", return_value=("p", None)), patch.object(
            planner, "_stream_ndjson_cli", side_effect=fake_stream
        ):
            planner._run_codex("codex", "hi", DojiSettings(safetyMode="confirm_destructive"), None, "doji", [], [], None)
        cmd = captured["cmd"]
        self.assertIn('sandbox_mode="workspace-write"', cmd)
        # Regression: sandboxed runs refused every Doji tool call until they were pre-approved.
        self.assertIn('mcp_servers.doji.default_tools_approval_mode="approve"', cmd)
        self.assertFalse(any("danger-full-access" in part for part in cmd))
        # Quick / answer tiers pass low reasoning effort.
        self.assertIn('model_reasoning_effort="low"', cmd)

    def test_agy_uses_low_effort_and_http_prompt_for_quick_tier(self) -> None:
        planner = CodingAgentPlanner(desktop=DesktopService(cursor_hub=CursorHub()), base_url_provider=lambda: "http://127.0.0.1:9999")
        captured: dict = {}

        def fake_stream(**kwargs):
            captured.update(kwargs)
            return "ok"

        with patch.object(planner, "build_context_prompt", return_value=("User request: open firefox\n", None)), patch.object(
            planner, "_stream_ndjson_cli", side_effect=fake_stream
        ):
            planner._run_agy("agy", "open firefox and maximize it", DojiSettings(codingAgent="agy", warmWorker=False), None, "doji", [], [], None)
        cmd = captured["cmd"]
        self.assertIn("--effort", cmd)
        self.assertEqual(cmd[cmd.index("--effort") + 1], "low")
        prompt_arg = cmd[cmd.index("-p") + 1]
        self.assertIn("Direct HTTP desktop calls", prompt_arg)
        self.assertIn("http://127.0.0.1:9999/v1/", prompt_arg)

        captured.clear()
        with patch.object(planner, "build_context_prompt", return_value=("User request: organize\n", None)), patch.object(
            planner, "_stream_ndjson_cli", side_effect=fake_stream
        ):
            planner._run_agy("agy", "organize my Downloads folder by file type", DojiSettings(codingAgent="agy", warmWorker=False), None, "doji", [], [], None)
        self.assertNotIn("--effort", captured["cmd"])


if __name__ == "__main__":
    unittest.main()
