"""Regression tests for the performance + capability pass (session resume, click scaling, MCP payloads, fast path)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from doji_linux import mcp_server
from doji_linux.agent.coding_agent_planner import CodingAgentPlanner, extract_session_id
from doji_linux.agent.heuristic_planner import parse_single_command
from doji_linux.config import DojiSettings
from doji_linux.cursor_hub import CursorHub
from doji_linux.desktop_service import DesktopService
from doji_linux.usage_ledger import UsageLedger


class TestSessionResume(unittest.TestCase):
    def test_claude_session_id_is_captured_from_plain_events(self) -> None:
        # Regression: a mis-parenthesised conditional made every claude event yield None,
        # so --resume was never passed and "persistSession" silently did nothing.
        self.assertEqual(extract_session_id({"type": "system", "subtype": "init", "session_id": "abc"}), "abc")
        self.assertEqual(extract_session_id({"type": "result", "result": "done", "session_id": "abc"}), "abc")
        self.assertEqual(extract_session_id({"event": "result", "result": {"conversation_id": "c1"}}), "c1")
        self.assertEqual(extract_session_id({"thread_id": "t1"}), "t1")
        self.assertIsNone(extract_session_id({"type": "assistant"}))


class TestClaudeStreaming(unittest.TestCase):
    def _planner(self) -> CodingAgentPlanner:
        return CodingAgentPlanner(desktop=DesktopService(cursor_hub=CursorHub()), base_url_provider=lambda: "http://x")

    def test_partial_deltas_stream_and_are_not_duplicated(self) -> None:
        planner = self._planner()
        acc: list[str] = []
        deltas: list[str] = []
        state = {"partial": False}
        kwargs = dict(agent_key="claude", cid="doji", steps=[], accumulated_text=acc, on_delta=deltas.append, stream_state=state)
        for chunk in ("Opened ", "Edge."):
            planner._consume_stream_event(
                event={"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": chunk}}},
                **kwargs,
            )
        # The final assistant message repeats the text; it must not be appended again.
        planner._consume_stream_event(
            event={"type": "assistant", "message": {"content": [{"type": "text", "text": "Opened Edge."}]}},
            **kwargs,
        )
        self.assertEqual("".join(acc), "Opened Edge.")
        self.assertEqual(deltas, ["Opened ", "Opened Edge."])

    def test_claude_command_is_lean_and_preapproves_doji_tools(self) -> None:
        planner = self._planner()
        captured: dict = {}

        def fake_stream(**kwargs):
            captured.update(kwargs)
            return "ok"

        with patch.object(planner, "build_context_prompt", return_value=("prompt", None)), patch.object(
            planner, "_stream_ndjson_cli", side_effect=fake_stream
        ):
            planner._run_claude("claude", "hi", DojiSettings(codingAgent="claude"), None, "doji", [], [], on_delta=lambda t: None)
        cmd = captured["cmd"]
        self.assertIn("--strict-mcp-config", cmd)
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1], "mcp__doji")
        self.assertIn("--include-partial-messages", cmd)


class TestClickScaling(unittest.TestCase):
    def test_screenshot_pixels_are_rescaled_to_window_points(self) -> None:
        desktop = DesktopService(cursor_hub=CursorHub())
        frame = {"x": 12.0, "y": 331.0, "width": 1896.0, "height": 944.0}
        wid = "hypr:microsoft-edge:1:0x1"
        # Without a screenshot, coordinates are treated as logical points.
        self.assertEqual(desktop.screenshot_point_to_global(wid, frame, 100, 50), (112.0, 381.0))
        # A 1896px-wide window downscaled to a 1600px screenshot -> scale 1.185.
        desktop._remember_screenshot_scale(wid, {"coordinateContract": {"scaleToWindowLogical": {"x": 1.185, "y": 1.185}}})
        gx, gy = desktop.screenshot_point_to_global(wid, frame, 800, 400)
        self.assertAlmostEqual(gx, 12.0 + 948.0)
        self.assertAlmostEqual(gy, 331.0 + 474.0)


class TestMcpPayloads(unittest.TestCase):
    def test_window_state_is_compacted_and_image_attached(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "shot.jpg"
            img.write_bytes(b"\xff\xd8\xff\xe0fakejpeg")
            result = {
                "contractVersion": "x",
                "ok": True,
                "stateToken": "st-1",
                "window": {"windowID": "w1", "title": "Edge", "bundleID": "microsoft-edge", "pid": 1, "address": "0x1",
                           "frameAppKit": {"x": 0, "y": 0, "width": 10, "height": 10}, "windowNumber": 3},
                "screenshot": {"status": "captured", "image": {"imagePath": str(img), "imageBase64": "AAAA" * 1000,
                                                               "pixelWidth": 10, "pixelHeight": 10}},
                "tree": {"nodeCount": 2, "renderedText": "[0] push button: Save", "nodes": [{"big": "x" * 5000}]},
                "backgroundSafety": {"x": 1},
                "performance": {"totalMs": 1},
                "notes": [],
            }
            content = mcp_server.build_tool_content("get_window_state", result)
        text = json.loads(content[0]["text"])
        self.assertEqual(text["elements"], "[0] push button: Save")
        self.assertNotIn("tree", text)
        self.assertNotIn("backgroundSafety", text)
        self.assertNotIn("imageBase64", json.dumps(text))
        self.assertNotIn("pid", text["window"])
        self.assertEqual(content[1]["type"], "image")
        self.assertEqual(content[1]["mimeType"], "image/jpeg")

    def test_new_tools_are_listed_and_routed(self) -> None:
        names = {t["name"] for t in mcp_server.TOOLS}
        for tool in ("close_window", "switch_workspace", "move_to_workspace", "toggle_fullscreen",
                     "get_clipboard", "set_clipboard", "volume_control", "screenshot_screen"):
            self.assertIn(tool, names)
            self.assertIn(tool, mcp_server.TOOL_TO_PATH)
        self.assertEqual(names, set(mcp_server.TOOL_TO_PATH))


class TestFastPathAdditions(unittest.TestCase):
    def test_new_intents(self) -> None:
        cases = {
            "volume up": ("volume", "up"),
            "set volume to 40%": ("volume", "set"),
            "mute": ("volume", "mute"),
            "switch to workspace 3": ("switch_workspace", None),
            "move spotify to workspace 5": ("move_to_workspace", None),
            "close spotify": ("close_window", None),
            "maximize edge": ("fullscreen", "maximized"),
        }
        for prompt, (intent, action) in cases.items():
            cmd = parse_single_command(prompt)
            self.assertIsNotNone(cmd, prompt)
            assert cmd is not None
            self.assertEqual(cmd.intent, intent, prompt)
            if action:
                self.assertEqual(cmd.action, action, prompt)
        # "switch to workspace 3" must not be treated as launching an app called "workspace 3".
        self.assertEqual(parse_single_command("switch to workspace 3").target, "3")  # type: ignore[union-attr]
        self.assertIsNone(parse_single_command("close the tab and then open github"))

    def test_close_refuses_title_only_matches(self) -> None:
        from doji_linux.agent.heuristic_planner import HeuristicAgentPlanner

        planner = HeuristicAgentPlanner(MagicMock())
        self.assertFalse(planner._target_names_app("notes", "hypr:microsoft-edge:1:0x2"))
        self.assertTrue(planner._target_names_app("browser", "hypr:microsoft-edge:1:0x2"))
        self.assertTrue(planner._target_names_app("this window", "hypr:foot:1:0x2"))

    def test_browser_new_tab_and_site_search_variants(self) -> None:
        cmd = parse_single_command("search youtube on new tab")
        self.assertIsNotNone(cmd)
        assert cmd is not None
        self.assertEqual((cmd.intent, cmd.target, cmd.new_tab), ("open_url", "youtube", True))

        cmd2 = parse_single_command("open github in a new tab")
        self.assertIsNotNone(cmd2)
        assert cmd2 is not None
        self.assertEqual((cmd2.intent, cmd2.target, cmd2.new_tab), ("open_url", "github", True))

        cmd3 = parse_single_command("search lofi beats on youtube in a new tab")
        self.assertIsNotNone(cmd3)
        assert cmd3 is not None
        self.assertEqual((cmd3.intent, cmd3.site, cmd3.text, cmd3.new_tab), ("search_site", "youtube", "lofi beats", True))

        cmd4 = parse_single_command("google arch wiki on new tab")
        self.assertIsNotNone(cmd4)
        assert cmd4 is not None
        self.assertEqual((cmd4.intent, cmd4.text, cmd4.new_tab), ("search_web", "arch wiki", True))

    def test_browser_tab_shortcuts_and_omarchy_actions(self) -> None:
        self.assertEqual(parse_single_command("open spotlight search").intent, "omarchy_action")  # type: ignore[union-attr]
        self.assertEqual(parse_single_command("open spotlight search").action, "spotlight")  # type: ignore[union-attr]
        self.assertEqual(parse_single_command("open omarchy menu").action, "menu")  # type: ignore[union-attr]
        self.assertEqual(parse_single_command("open app launcher").action, "apps")  # type: ignore[union-attr]
        self.assertEqual(parse_single_command("open clipboard history").action, "clipboard")  # type: ignore[union-attr]
        self.assertEqual(parse_single_command("lock screen").action, "lock")  # type: ignore[union-attr]

        tab_cmd = parse_single_command("new tab")
        self.assertIsNotNone(tab_cmd)
        assert tab_cmd is not None
        self.assertEqual((tab_cmd.intent, tab_cmd.key), ("browser_key", "ctrl+t"))
        self.assertEqual(parse_single_command("close tab").key, "ctrl+w")  # type: ignore[union-attr]
        self.assertEqual(parse_single_command("reopen closed tab").key, "ctrl+shift+t")  # type: ignore[union-attr]

    def test_open_url_new_tab_sends_ctrl_t_instead_of_ctrl_l(self) -> None:
        desktop = DesktopService(cursor_hub=CursorHub())
        keys: list[str] = []
        with patch.object(desktop, "open_app", return_value={"appName": "Microsoft Edge", "windows": [{"windowID": "w1"}]}), \
             patch.object(desktop, "press_key", side_effect=lambda wid, key, cursor=None: keys.append(key)), \
             patch.object(desktop, "type_text", return_value={"ok": True}):
            res = desktop.open_url("youtube", new_tab=True)
        self.assertTrue(res["ok"])
        self.assertTrue(res["newTab"])
        self.assertIn("in a new tab", res["summary"])
        self.assertEqual(keys, ["ctrl+t", "delete", "return"])

    def test_omarchy_action_launches_allowlisted_command(self) -> None:
        desktop = DesktopService(cursor_hub=CursorHub())
        with patch.object(desktop.hyprland, "launch_command") as mock_launch:
            res = desktop.trigger_omarchy_action("spotlight")
        self.assertTrue(res["ok"])
        mock_launch.assert_called_once_with("omarchy-menu toggle")
        with self.assertRaises(ValueError):
            desktop.trigger_omarchy_action("rm -rf /")


class TestWarmAgyWorker(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.fake_agy = self.tmp / "fake_agy.py"
        # Minimal fake `agy --input-format stream-json --output-format stream-json` process
        self.fake_agy.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "print(json.dumps({'event': 'init', 'conversation_id': 'c-warm'}), flush=True)\n"
            "turn = 0\n"
            "for line in sys.stdin:\n"
            "    line = line.strip()\n"
            "    if not line:\n"
            "        continue\n"
            "    msg = json.loads(line)\n"
            "    turn += 1\n"
            "    content = msg['message']['content']\n"
            "    has_sys = '# Doji' in content\n"
            "    reply = f'pid={os.getpid()} turn={turn} has_sys={has_sys}'\n"
            "    print(json.dumps({'event': 'step_update', 'step_update': {'step_type': 'agent_response', 'state': 'DONE', 'text_delta': reply}}), flush=True)\n"
            "    print(json.dumps({'event': 'result', 'result': {'conversation_id': 'c-warm', 'status': 'SUCCESS', 'response': reply, 'num_turns': turn}}), flush=True)\n",
            encoding="utf-8",
        )
        self.fake_agy.chmod(0o755)
        self.planner = CodingAgentPlanner(
            desktop=DesktopService(cursor_hub=CursorHub()),
            base_url_provider=lambda: "http://127.0.0.1:9999",
            usage_ledger=UsageLedger(Path(self._tmp.name) / "usage.json"),
        )

    def tearDown(self) -> None:
        self.planner.reset_sessions()
        self._tmp.cleanup()

    def test_warm_worker_reuses_process_and_skips_system_prompt_on_turn_2(self) -> None:
        settings = DojiSettings(codingAgent="agy", warmWorker=True)
        with patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True), \
             patch("doji_linux.agent.coding_agent_planner.shutil.which", return_value=str(self.fake_agy)), \
             patch.object(self.planner, "build_context_prompt", return_value=("User request: hi\n", None)):
            r1 = self.planner.run("who invented Linux?", settings)
            r2 = self.planner.run("what is 2 + 2?", settings)

        self.assertTrue(r1["ok"])
        self.assertTrue(r2["ok"])
        self.assertIn("turn=1 has_sys=True", r1["summary"])
        self.assertIn("turn=2 has_sys=False", r2["summary"])
        # Same underlying worker PID reused across both turns.
        pid1 = r1["summary"].split()[0]
        pid2 = r2["summary"].split()[0]
        self.assertEqual(pid1, pid2)
        self.assertEqual(r1["timings"].get("warmWorker"), 0.0)
        self.assertEqual(r2["timings"].get("warmWorker"), 1.0)

        # reset_sessions tears down the warm worker so the next run spawns a new PID.
        self.planner.reset_sessions()
        with patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True), \
             patch("doji_linux.agent.coding_agent_planner.shutil.which", return_value=str(self.fake_agy)), \
             patch.object(self.planner, "build_context_prompt", return_value=("User request: hi\n", None)):
            r3 = self.planner.run("who invented git?", settings)
        self.assertNotEqual(pid1, r3["summary"].split()[0])
        self.assertEqual(r3["timings"].get("warmWorker"), 0.0)

    def test_broken_warm_worker_falls_back_to_oneshot(self) -> None:
        crash_agy = self.tmp / "crash_agy.py"
        crash_agy.write_text("#!/usr/bin/env python3\nimport sys\nsys.exit(1)\n", encoding="utf-8")
        crash_agy.chmod(0o755)
        settings = DojiSettings(codingAgent="agy", warmWorker=True)
        with patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True), \
             patch("doji_linux.agent.coding_agent_planner.shutil.which", return_value=str(crash_agy)), \
             patch.object(self.planner, "build_context_prompt", return_value=("User request: hi\n", None)), \
             patch.object(self.planner, "_stream_ndjson_cli", return_value="oneshot fallback ok") as mock_oneshot:
            res = self.planner.run("who invented Linux?", settings)
        self.assertTrue(res["ok"])
        self.assertEqual(res["summary"], "oneshot fallback ok")
        mock_oneshot.assert_called_once()

    def test_prewarm_agy_hits_warm_worker_on_first_turn(self) -> None:
        settings = DojiSettings(codingAgent="agy", screenEngine="agent", warmWorker=True, persistSession=True)
        with patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=True), \
             patch("doji_linux.agent.coding_agent_planner.shutil.which", return_value=str(self.fake_agy)), \
             patch.object(self.planner, "build_context_prompt", return_value=("User request: hi\n", None)):
            self.assertTrue(self.planner.warm(settings))
            r1 = self.planner.run("who invented Linux?", settings)
            r2 = self.planner.run("what is 2 + 2?", settings)
        self.assertTrue(r1["ok"])
        self.assertTrue(r2["ok"])
        self.assertEqual(r1["timings"].get("warmWorker"), 1.0)
        self.assertEqual(r2["timings"].get("warmWorker"), 1.0)
        self.assertEqual(r1["summary"].split()[0], r2["summary"].split()[0])
        self.assertIn("turn=1 has_sys=True", r1["summary"])
        self.assertIn("turn=2 has_sys=False", r2["summary"])
        self.assertEqual(self.planner._session_ids.get("agy"), "c-warm")

    def test_get_window_state_captures_tree_and_screenshot_concurrently(self) -> None:
        import threading

        desktop = DesktopService(cursor_hub=CursorHub())
        barrier = threading.Barrier(2, timeout=2.0)
        win = {
            "windowID": "w1",
            "title": "Browser",
            "bundleID": "Safari",
            "class": "Safari",
            "frameAppKit": {"x": 0.0, "y": 0.0, "width": 800.0, "height": 600.0},
            "isFocused": True,
            "isOnScreen": True,
        }

        def fake_tree(_win, max_nodes=650):
            barrier.wait()
            return {"nodeCount": 0, "truncated": False, "renderedText": "", "nodes": []}, {}, []

        def fake_shot(_win, state_token="", image_mode="path", alone=None):
            barrier.wait()
            return {"status": "captured", "image": {"imagePath": "/tmp/fake.jpg"}}

        with patch.object(desktop.hyprland, "active_window", return_value=win), \
             patch.object(desktop.hyprland, "resolve_window", return_value=win), \
             patch.object(desktop.hyprland, "capture_handle", return_value=None), \
             patch.object(desktop.atspi, "capture_window_tree", side_effect=fake_tree), \
             patch.object(desktop.screenshots, "capture_window", side_effect=fake_shot):
            state = desktop.get_window_state("w1")
        self.assertEqual(state["screenshot"]["status"], "captured")

    def test_wants_screen_keeps_article_reading_on_screen_but_writing_on_agent(self) -> None:
        from doji_linux.agent.classifier import wants_screen

        self.assertTrue(wants_screen("scroll this article and highlight the quote", "task"))
        self.assertTrue(wants_screen("highlight the key line on this article", "quick"))
        self.assertFalse(wants_screen("write an article about startups", "task"))

    def test_instant_fast_path_browser_qualifiers_and_shortcuts(self) -> None:
        cmd1 = parse_single_command("open youtube for me using edge")
        self.assertIsNotNone(cmd1)
        assert cmd1 is not None
        self.assertEqual((cmd1.intent, cmd1.target, cmd1.browser, cmd1.new_tab), ("open_url", "youtube", "edge", True))

        cmd2 = parse_single_command("open medium using edge")
        self.assertIsNotNone(cmd2)
        assert cmd2 is not None
        self.assertEqual((cmd2.intent, cmd2.target, cmd2.browser), ("open_url", "medium", "edge"))

        cmd3 = parse_single_command("search startups on github in safari")
        self.assertIsNotNone(cmd3)
        assert cmd3 is not None
        self.assertEqual((cmd3.intent, cmd3.site, cmd3.text, cmd3.browser), ("search_site", "github", "startups", "safari"))

        cmd4 = parse_single_command("open our medium in this tab using chrome")
        self.assertIsNotNone(cmd4)
        assert cmd4 is not None
        self.assertEqual((cmd4.intent, cmd4.target, cmd4.browser, cmd4.new_tab), ("open_url", "medium", "chrome", False))

        # Unknown "open foo using bar" must not fall through to open_app("foo using bar").
        self.assertIsNone(parse_single_command("open foo using bar"))

        for phrase, key in (("copy", "ctrl+c"), ("paste it", "ctrl+v"), ("select all", "ctrl+a"), ("save file", "ctrl+s")):
            c = parse_single_command(phrase)
            self.assertIsNotNone(c, phrase)
            assert c is not None
            self.assertEqual((c.intent, c.key), ("press_key", key))

    def test_scroll_anchor_stays_in_place_when_pointer_already_in_window(self) -> None:
        desktop = DesktopService(cursor_hub=CursorHub())
        win = {"frameAppKit": {"x": 100.0, "y": 50.0, "width": 800.0, "height": 600.0}}
        with patch.object(desktop.hyprland, "cursor_position", return_value={"x": 320.0, "y": 240.0}):
            self.assertEqual(desktop._scroll_anchor(win), (320.0, 240.0))
        with patch.object(desktop.hyprland, "cursor_position", return_value={"x": 10.0, "y": 10.0}):
            self.assertEqual(desktop._scroll_anchor(win), (500.0, 350.0))

    def test_mac_hands_uses_single_ipc_native_glide_and_drag(self) -> None:
        from doji_linux.mac.hands import MacHands
        from .fake_mac_app import FakeMacApp

        app = FakeMacApp()
        self.addCleanup(app.close)
        app.allowed = {"control": True, "pictures": True, "nativeMotion": True}
        hands = MacHands(app.line)
        ok, err = hands.glide_to(420.0, 280.0, duration_ms=140, smooth=True)
        self.assertTrue(ok, err)
        self.assertEqual(len(app.did("glide")), 1)
        self.assertEqual(app.did("move"), [])
        self.assertEqual(app.did("glide")[0]["x"], 420.0)

        ok_d, prim, _ = hands.drag_pointer(100.0, 200.0, 300.0, 220.0, duration_ms=250)
        self.assertTrue(ok_d)
        self.assertEqual(prim, "mac_drag")
        self.assertEqual(len(app.did("drag")), 1)
        self.assertEqual((app.did("drag")[0]["fromX"], app.did("drag")[0]["toX"]), (100.0, 300.0))

    def test_mac_hands_batches_typing_when_native_typing_supported(self) -> None:
        from doji_linux.mac.hands import MacHands
        from .fake_mac_app import FakeMacApp

        app = FakeMacApp()
        self.addCleanup(app.close)
        app.allowed = {"control": True, "pictures": True, "nativeMotion": True, "nativeTyping": True}
        hands = MacHands(app.line)
        hands._sleep = lambda _s: None

        # Fast mode: 45-char URL sent in 1-2 batched IPC calls instead of 45 per-character round-trips.
        url = "https://en.wikipedia.org/wiki/Calm_technology"
        ok, _, _ = hands.type_text(url, human=False)
        self.assertTrue(ok)
        self.assertEqual(app.did("type"), [])
        batches = app.did("typeBatch")
        self.assertGreaterEqual(len(batches), 1)
        self.assertLessEqual(len(batches), 2)
        self.assertEqual("".join(p for b in batches for p in b["pieces"]), url)
        self.assertEqual(batches[0]["delayMs"], 0)

        # Grapheme clusters stay intact as single pieces inside a batch.
        app.done.clear()
        text = "e\u0301 Magandang 👩‍💻!"
        ok_g, _, _ = hands.type_text(text, human=False)
        self.assertTrue(ok_g)
        self.assertEqual(app.did("type"), [])
        pieces = [p for b in app.did("typeBatch") for p in b["pieces"]]
        self.assertIn("e\u0301", pieces)
        self.assertIn("👩‍💻", pieces)
        self.assertEqual("".join(pieces), text)

        # End-user mode chunks typing so stopping midway halts after the first chunk.
        app.done.clear()
        allowed_checks = iter([True, True, False])
        hands.keep_going = lambda: next(allowed_checks, False)
        ok_stop, _, _ = hands.type_text("this sentence should stop midway cleanly", char_delay_ms=15, human=True)
        self.assertFalse(ok_stop)
        sent = "".join(p for b in app.did("typeBatch") for p in b["pieces"])
        self.assertTrue(0 < len(sent) < len("this sentence should stop midway cleanly"))
        self.assertEqual(app.did("typeBatch")[0]["delayMs"], 15)

        # Legacy Mac app without nativeTyping falls back to per-character "type".
        legacy = FakeMacApp()
        self.addCleanup(legacy.close)
        legacy_hands = MacHands(legacy.line)
        legacy_hands._sleep = lambda _s: None
        ok_leg, _, _ = legacy_hands.type_text("hello", human=False)
        self.assertTrue(ok_leg)
        self.assertEqual(legacy.did("typeBatch"), [])
        self.assertEqual(legacy.typed, "hello")


class TestSkillMemoryAndOffline(unittest.TestCase):
    def test_learns_from_curl_and_generalizes_template(self) -> None:
        from doji_linux.agent.skill_memory import SkillMemory

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "learned_skills.json"
            mem = SkillMemory(path=path)
            # Simulate an agy run that called Doji's HTTP API via curl
            steps = [
                {
                    "tool": "run_command",
                    "ok": True,
                    "args": {
                        "CommandLine": (
                            "curl -sS -X POST http://127.0.0.1:38469/v1/search_site "
                            "-H 'Content-Type: application/json' "
                            "-d '{\"site\":\"youtube\",\"query\":\"we are young\",\"newTab\":true}'"
                        )
                    },
                }
            ]
            learned = mem.learn("play we are young on youtube", steps)
            self.assertIsNotNone(learned)
            assert learned is not None
            self.assertEqual(learned.templatePattern, "play {arg0} on {arg1}")

            # Reload from disk to prove persistence
            mem2 = SkillMemory(path=path)
            exact = mem2.match("play we are young on youtube")
            self.assertIsNotNone(exact)
            assert exact is not None
            self.assertEqual(exact.matchType, "exact")

            # Parameterized replay with a brand new song!
            tpl = mem2.match("play bohemian rhapsody on youtube")
            self.assertIsNotNone(tpl)
            assert tpl is not None
            self.assertEqual(tpl.matchType, "template")
            self.assertEqual(tpl.actions[0]["tool"], "search_site")
            self.assertEqual(tpl.actions[0]["args"]["site"], "youtube")
            self.assertEqual(tpl.actions[0]["args"]["query"], "bohemian rhapsody")
            self.assertTrue(tpl.actions[0]["args"]["newTab"])

            # Arbitrary shell commands are NOT learned as replayable desktop skills.
            self.assertIsNone(mem2.learn("delete temp files", [{"tool": "run_command", "ok": True, "args": {"CommandLine": "rm -rf /tmp/foo"}}]))

    def test_offline_route_detection_and_fast_local_fallback(self) -> None:
        from doji_linux.agent.coding_agent_planner import has_default_network_route

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "route"
            p.write_text("Iface\tDestination\tGateway\tFlags\nwlan0\t00000000\t0101A8C0\t0003\n", encoding="utf-8")
            self.assertTrue(has_default_network_route(p))
            p.write_text("Iface\tDestination\tGateway\tFlags\nlo\t0000007F\t00000000\t0001\n", encoding="utf-8")
            self.assertFalse(has_default_network_route(p))

        planner = CodingAgentPlanner(desktop=DesktopService(cursor_hub=CursorHub()), base_url_provider=lambda: "http://127.0.0.1:9")
        with patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=False), \
             patch("doji_linux.agent.coding_agent_planner.discover_local_api_target", return_value=None):
            res = planner.run("explain quantum entanglement", DojiSettings(codingAgent="agy"))
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "offline")

        with patch("doji_linux.agent.coding_agent_planner.has_default_network_route", return_value=False), \
             patch("doji_linux.agent.coding_agent_planner.discover_local_api_target", return_value=("http://127.0.0.1:11434/v1", "llama3.2")), \
             patch.object(planner, "_run_openai_compatible_api", return_value={"ok": True, "status": "completed", "summary": "Local answer.", "steps": [], "warnings": []}) as mock_local:
            res2 = planner.run("explain quantum entanglement", DojiSettings(codingAgent="agy"))
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["tier"], "offline_local")
        mock_local.assert_called_once()


class TestRepetitiveSpeedups(unittest.TestCase):
    def test_skill_memory_v2_numeric_slots_fuzzy_intent_and_question_guard(self) -> None:
        from doji_linux.agent.skill_memory import SkillMemory

        with tempfile.TemporaryDirectory() as tmp:
            mem = SkillMemory(path=Path(tmp) / "skills.json")

            # 1. Numeric / 1-char arg template ("switch workspace to 1" -> workspace=4 as int)
            s_ws = mem.learn("switch workspace to 1", [{"tool": "switch_workspace", "ok": True, "args": {"workspace": 1}}])
            self.assertIsNotNone(s_ws)
            assert s_ws is not None
            self.assertEqual(s_ws.templatePattern, "switch workspace to {arg0}")
            matched_ws = mem.match("switch workspace to 4")
            self.assertIsNotNone(matched_ws)
            assert matched_ws is not None
            self.assertEqual(matched_ws.matchType, "template")
            self.assertEqual(matched_ws.actions[0]["args"]["workspace"], 4)
            self.assertIsInstance(matched_ws.actions[0]["args"]["workspace"], int)

            # 2. Fuzzy canonical intent match ("increase the volume a bit enough" -> "increase volume")
            mem.learn(
                "can you increase the volume a bit enough",
                [{"tool": "volume_control", "ok": True, "args": {"action": "up", "amount": 15}}],
            )
            matched_vol = mem.match("increase volume a bit")
            self.assertIsNotNone(matched_vol)
            assert matched_vol is not None
            self.assertEqual(matched_vol.matchType, "intent")
            self.assertEqual(matched_vol.actions[0]["args"]["amount"], 15)

            # 3. Clarification question runs & incomplete multi-clause runs must NOT pollute SkillMemory
            self.assertIsNone(
                mem.learn(
                    "open youtube and play my favorite music",
                    [{"tool": "open_url", "ok": True, "args": {"url": "https://youtube.com", "newTab": True}}],
                    summary="I opened YouTube, what would you like me to play?",
                )
            )
            self.assertIsNone(
                mem.learn(
                    "open youtube and play some jazz",
                    [{"tool": "open_url", "ok": True, "args": {"url": "https://youtube.com", "newTab": True}}],
                    summary="Opened YouTube.",
                )
            )

            # 4. Cross-run auto-pattern generalization across two similar runs
            mem.learn("launch project docs", [{"tool": "open_url", "ok": True, "args": {"url": "https://docs.example.com"}}])
            s2 = mem.learn("launch project blog", [{"tool": "open_url", "ok": True, "args": {"url": "https://blog.example.com"}}])
            self.assertIsNotNone(s2)
            assert s2 is not None
            self.assertEqual(s2.templatePattern, "launch project {arg0}")
            tpl_hit = mem.match("launch project wiki")
            self.assertIsNotNone(tpl_hit)
            assert tpl_hit is not None
            self.assertEqual(tpl_hit.actions[0]["args"]["url"], "https://wiki.example.com")

    def test_natural_phrasings_play_youtube_and_compound_fast_path(self) -> None:
        from doji_linux.agent.heuristic_planner import HeuristicAgentPlanner, parse_compound_commands

        self.assertEqual(parse_single_command("switch workspace to 2").intent, "switch_workspace")  # type: ignore[union-attr]
        self.assertEqual(parse_single_command("switch workspace to 2").target, "2")  # type: ignore[union-attr]

        vol_cmd = parse_single_command("can you increase the volume a bit enough")
        self.assertIsNotNone(vol_cmd)
        assert vol_cmd is not None
        self.assertEqual((vol_cmd.intent, vol_cmd.action, vol_cmd.numbers), ("volume", "up", [5.0]))

        yt_cmd = parse_single_command("play we are young fun on youtube")
        self.assertIsNotNone(yt_cmd)
        assert yt_cmd is not None
        self.assertEqual((yt_cmd.intent, yt_cmd.text, yt_cmd.new_tab), ("play_youtube", "we are young fun", True))
        # Vague personal preference should NOT blindly search YouTube for "my favorite music"
        self.assertIsNone(parse_single_command("play my favorite music on youtube"))

        # Compound multi-step fast-path
        cmds = parse_compound_commands("switch workspace to 2 and open terminal")
        self.assertIsNotNone(cmds)
        assert cmds is not None
        self.assertEqual([c.intent for c in cmds], ["switch_workspace", "open_app"])

        cmds2 = parse_compound_commands("open firefox and maximize it")
        self.assertIsNotNone(cmds2)
        assert cmds2 is not None
        self.assertEqual([c.intent for c in cmds2], ["open_app", "fullscreen"])

        desktop = MagicMock()
        desktop.cursor.begin_run.return_value = {"id": "doji"}
        desktop.open_app.return_value = {"ok": True, "appName": "Firefox", "windows": [{"windowID": "w-ff"}]}
        desktop.hyprland.resolve_window.return_value = {"windowID": "w-ff"}
        desktop.toggle_fullscreen.return_value = {"ok": True, "summary": "Toggled maximized for Firefox."}
        planner = HeuristicAgentPlanner(desktop)
        res = planner.run("open firefox and maximize it")
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["steps"]), 2)
        desktop.toggle_fullscreen.assert_called_once()

    def test_play_youtube_resolves_video_id_and_opens_directly(self) -> None:
        desktop = DesktopService(cursor_hub=CursorHub())
        fake_html = b'{"videoRenderer":{"videoId":"Sv6dMFF_yts","title":{"runs":[{"text":"Fun.: We Are Young ft. Janelle Mon\\u00e1e"}]}}}'

        class _FakeResp:
            def read(self, n: int = -1) -> bytes:
                return fake_html

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch("urllib.request.urlopen", return_value=_FakeResp()), \
             patch.object(desktop, "open_url", return_value={"ok": True, "summary": "Opened", "url": "https://www.youtube.com/watch?v=Sv6dMFF_yts", "newTab": True}) as mock_open:
            res = desktop.play_youtube("we are young fun", new_tab=True)
        self.assertTrue(res["ok"])
        mock_open.assert_called_once_with(
            "https://www.youtube.com/watch?v=Sv6dMFF_yts",
            browser=None,
            cursor=None,
            new_tab=True,
        )
        self.assertIn("We Are Young", res["summary"])

    def test_quick_follow_up_keeps_quick_tier_and_shortcut_teaching(self) -> None:
        import time as _time
        from doji_linux.agent.service import AgentRouteService
        from doji_linux.agent.skill_memory import SkillMemory
        from doji_linux.config import SettingsStore

        planner = CodingAgentPlanner(desktop=DesktopService(cursor_hub=CursorHub()), base_url_provider=lambda: "")
        planner._last_quick_at = _time.time()
        self.assertEqual(planner.effective_tier("you choose"), "quick")
        self.assertEqual(planner.effective_tier("not available"), "quick")
        self.assertEqual(planner.effective_tier("change it to we are young fun"), "quick")

        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(path=Path(tmp) / "settings.json")
            mem = SkillMemory(path=Path(tmp) / "skills.json")
            svc = AgentRouteService(DesktopService(cursor_hub=CursorHub()), store, lambda: "", skill_memory=mem)
            res = svc.run({"prompt": "remember shortcut work mode: switch workspace to 2 and open terminal"})
            self.assertTrue(res["ok"])
            self.assertEqual(res["tier"], "learned")
            matched = mem.match("work mode")
            self.assertIsNotNone(matched)
            assert matched is not None
            self.assertTrue(matched.skill.pinned)
            self.assertEqual([a["tool"] for a in matched.actions], ["switch_workspace", "open_app"])

    def test_greeting_and_open_youtube_and_play_fast_path(self) -> None:
        from doji_linux.agent.heuristic_planner import parse_single_command

        cmd = parse_single_command("hi open youtube on edge and play thedog aot ost")
        self.assertIsNotNone(cmd)
        assert cmd is not None
        self.assertEqual(cmd.intent, "play_youtube")
        self.assertEqual(cmd.text, "thedog aot ost")
        self.assertEqual(cmd.browser, "edge")

        cmd2 = parse_single_command("open youtube and play the dog aot")
        self.assertIsNotNone(cmd2)
        assert cmd2 is not None
        self.assertEqual(cmd2.intent, "play_youtube")
        self.assertEqual(cmd2.text, "the dog aot")
        self.assertIsNone(cmd2.browser)

        # Vague requests and bare greetings must still defer to the agent.
        self.assertIsNone(parse_single_command("open youtube and play my favorite music"))
        self.assertIsNone(parse_single_command("play the first video on youtube"))
        self.assertIsNone(parse_single_command("hi"))

    def test_hyprland_open_or_activate_detects_new_window_with_different_class(self) -> None:
        from doji_linux.linux.hyprland import DesktopEntry, HyprlandBackend

        backend = HyprlandBackend()
        calls = {"n": 0}
        existing = [{"windowID": "hypr:t3:1:0x1", "bundleID": "t3", "title": "T3"}]
        after = existing + [{"windowID": "hypr:com.mitchellh.ghostty:1:0x2", "bundleID": "com.mitchellh.ghostty", "title": "Terminal"}]

        def fake_list_windows(app_query: str = ""):
            if app_query:
                return {"windows": []}
            calls["n"] += 1
            # First call is before_ids; second call (first poll) sees the newly mapped window.
            return {"windows": existing if calls["n"] == 1 else after}

        with patch.object(backend, "list_windows", side_effect=fake_list_windows), \
             patch.object(backend, "_find_desktop_entry", return_value=DesktopEntry("xdg-terminal-exec.desktop", "Terminal", "xdg-terminal-exec", "", "/usr/share/applications/xdg-terminal-exec.desktop")), \
             patch.object(backend, "launch_command") as mock_launch, \
             patch.object(backend, "focus_window") as mock_focus, \
             patch("doji_linux.linux.hyprland.time.sleep") as mock_sleep:
            res = backend.open_or_activate("terminal")

        self.assertTrue(res["ok"])
        self.assertTrue(res["launched"])
        self.assertTrue(res["activated"])
        self.assertEqual(res["bundleID"], "com.mitchellh.ghostty")
        self.assertEqual(mock_sleep.call_count, 1)
        mock_launch.assert_called_once()
        mock_focus.assert_called_once_with("hypr:com.mitchellh.ghostty:1:0x2")


if __name__ == "__main__":
    unittest.main()
