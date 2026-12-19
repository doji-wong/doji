"""Unit tests for prompt classification, heuristic parser, coding-agent stream parsing, and MCP RPC."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from doji_linux import mcp_server
from doji_linux.agent.classifier import classify_prompt, is_desktop_observation_prompt
from doji_linux.agent.coding_agent_planner import CodingAgentPlanner
from doji_linux.agent.follow_up import suggest_follow_ups
from doji_linux.agent.heuristic_planner import parse_single_command
from doji_linux.cursor_hub import CursorHub
from doji_linux.desktop_service import DesktopService


class TestAgentAndMCP(unittest.TestCase):
    def test_prompt_classifier_and_observation_detection(self) -> None:
        self.assertEqual(classify_prompt("open YouTube"), "command")
        self.assertEqual(classify_prompt("organize my Downloads folder by file type"), "command")
        self.assertEqual(classify_prompt("what is on my screen right now?"), "command")
        self.assertTrue(is_desktop_observation_prompt("what is on my screen right now?"))
        self.assertEqual(classify_prompt("who invented Linux?"), "answer")
        self.assertFalse(is_desktop_observation_prompt("who invented Linux?"))

    def test_heuristic_fast_path_single_vs_multistep(self) -> None:
        cmd = parse_single_command("open YouTube")
        self.assertIsNotNone(cmd)
        assert cmd is not None
        self.assertEqual(cmd.intent, "open_url")

        cmd_move = parse_single_command("move Foot to 100, 200")
        self.assertIsNotNone(cmd_move)
        assert cmd_move is not None
        self.assertEqual(cmd_move.intent, "move_window")
        self.assertEqual(cmd_move.numbers, [100.0, 200.0])

        # Multi-step and Cowork prompts must delegate to the coding agent (return None)
        self.assertIsNone(parse_single_command("open Edge then click the address bar then type github.com"))
        self.assertIsNone(parse_single_command("open my project folder and summarize all markdown files"))
        self.assertIsNone(parse_single_command("what windows are open?"))

    def test_coding_agent_stream_event_consumption(self) -> None:
        hub = CursorHub()
        desktop = DesktopService(cursor_hub=hub)
        planner = CodingAgentPlanner(desktop=desktop, base_url_provider=lambda: "http://127.0.0.1:9999")
        steps: list[dict] = []
        acc: list[str] = []
        deltas: list[str] = []

        planner._consume_stream_event(
            event={
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "tool_use", "name": "mcp__doji__observe_desktop", "input": {"maxNodes": 300}},
                        {"type": "text", "text": "Found Foot and Edge open."},
                    ]
                },
            },
            agent_key="claude",
            cid="doji",
            steps=steps,
            accumulated_text=acc,
            on_delta=deltas.append,
        )
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["tool"], "observe_desktop")
        self.assertEqual("".join(acc), "Found Foot and Edge open.")
        self.assertEqual(deltas[-1], "Found Foot and Edge open.")

    def test_follow_up_suggestions_for_cowork_runs(self) -> None:
        actions = suggest_follow_ups(
            "organize ~/Downloads",
            {"ok": True, "status": "completed", "steps": [{"tool": "Glob"}, {"tool": "Bash"}]},
            frontmost_app={"name": "Foot"},
        )
        self.assertGreaterEqual(len(actions), 2)
        self.assertTrue(any("Summarize" in a["title"] for a in actions))

    def test_mcp_rpc_initialize_list_and_call(self) -> None:
        init_res = mcp_server.handle_rpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertIsNotNone(init_res)
        assert init_res is not None
        self.assertEqual(init_res["result"]["serverInfo"]["name"], "doji-desktop-bridge")

        list_res = mcp_server.handle_rpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        assert list_res is not None
        tool_names = {t["name"] for t in list_res["result"]["tools"]}
        self.assertIn("observe_desktop", tool_names)
        self.assertIn("click", tool_names)
        self.assertIn("highlight_window", tool_names)

        with patch.object(mcp_server, "call_doji_tool", return_value={"ok": True, "runningApps": []}) as mock_call:
            call_res = mcp_server.handle_rpc_message(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_apps", "arguments": {}}}
            )
            mock_call.assert_called_once_with("list_apps", {})
            assert call_res is not None
            self.assertFalse(call_res["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
