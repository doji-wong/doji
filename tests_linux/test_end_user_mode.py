"""Tests for Doji End-User Mode: smooth pointer gliding, real drag-and-drop, human typing, prompts, and routes."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from doji_linux.agent.prompt_library import PromptLibrary
from doji_linux.config import SettingsStore
from doji_linux.desktop_service import DesktopService
from doji_linux.linux.input_backend import LinuxInputBackend
from doji_linux.mcp_server import TOOL_TO_PATH, TOOLS
from doji_linux.route_catalog import ROUTE_SPECS
from doji_linux.server import DojiRuntime


def _ok_proc(stdout: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")


class TestHumanInputBackend(unittest.TestCase):
    def test_glide_to_interpolates_in_end_user_mode_and_warps_in_fast_mode(self) -> None:
        moves: list[tuple[float, float]] = []
        mode = {"value": "end_user"}
        backend = LinuxInputBackend(
            runner=lambda args, **kw: _ok_proc(),
            cursor_mover=lambda x, y: (moves.append((x, y)) or True),
            cursor_position_provider=lambda: {"x": 100.0, "y": 100.0},
            interaction_mode_provider=lambda: mode["value"],
            sleep_fn=lambda _s: None,
        )

        ok, err = backend.glide_to(500.0, 300.0)
        self.assertTrue(ok, err)
        self.assertGreaterEqual(len(moves), 12)
        self.assertAlmostEqual(moves[-1][0], 500.0, places=2)
        self.assertAlmostEqual(moves[-1][1], 300.0, places=2)

        moves.clear()
        mode["value"] = "fast"
        ok, err = backend.glide_to(500.0, 300.0)
        self.assertTrue(ok, err)
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0], (500.0, 300.0))

    def test_drag_pointer_presses_glides_and_releases(self) -> None:
        calls: list[list[str]] = []
        moves: list[tuple[float, float]] = []

        def fake_runner(args: list[str], **kw):
            calls.append(list(args))
            return _ok_proc()

        backend = LinuxInputBackend(
            runner=fake_runner,
            cursor_mover=lambda x, y: (moves.append((x, y)) or True),
            cursor_position_provider=lambda: {"x": 50.0, "y": 50.0},
            interaction_mode_provider=lambda: "end_user",
            sleep_fn=lambda _s: None,
        )

        ok, prim, detail = backend.drag_pointer(100.0, 200.0, 400.0, 250.0, mouse_button="left", duration_ms=200)
        self.assertTrue(ok, detail)
        self.assertEqual(prim, "ydotool_drag")
        self.assertEqual(calls, [["ydotool", "click", "0x40"], ["ydotool", "click", "0x80"]])
        self.assertGreaterEqual(len(moves), 15)
        self.assertAlmostEqual(moves[-1][0], 400.0, places=2)
        self.assertAlmostEqual(moves[-1][1], 250.0, places=2)

    def test_drag_pointer_always_releases_mouse_button_on_failure(self) -> None:
        calls: list[list[str]] = []
        step_count = {"n": 0}

        def failing_mover(x: float, y: float) -> bool:
            step_count["n"] += 1
            # Succeed on initial glide to start, then fail mid-drag
            return step_count["n"] <= 2

        def fake_runner(args: list[str], **kw):
            calls.append(list(args))
            if args[:2] == ["ydotool", "mousemove"]:
                return subprocess.CompletedProcess(args=args, returncode=1, stdout="", stderr="move failed")
            return _ok_proc()

        backend = LinuxInputBackend(
            runner=fake_runner,
            cursor_mover=failing_mover,
            cursor_position_provider=lambda: {"x": 100.0, "y": 200.0},
            interaction_mode_provider=lambda: "end_user",
            sleep_fn=lambda _s: None,
        )

        ok, prim, _detail = backend.drag_pointer(100.0, 200.0, 400.0, 250.0, mouse_button="right")
        self.assertFalse(ok)
        self.assertEqual(prim, "ydotool_drag_failed")
        # Must still release right button (0x81) after pressing (0x41)
        self.assertIn(["ydotool", "click", "0x41"], calls)
        self.assertEqual(calls[-1], ["ydotool", "click", "0x81"])

    def test_type_text_human_cadence_vs_fast_mode(self) -> None:
        calls: list[list[str]] = []
        mode = {"value": "end_user"}

        def fake_runner(args: list[str], input_text=None, timeout=5.0):
            calls.append(list(args))
            return _ok_proc()

        backend = LinuxInputBackend(
            runner=fake_runner,
            interaction_mode_provider=lambda: mode["value"],
            sleep_fn=lambda _s: None,
        )

        with patch("shutil.which", return_value="/usr/bin/wtype"):
            ok, prim, _ = backend.type_text("hello\nworld")
            self.assertTrue(ok)
            self.assertEqual(prim, "wtype_human")
            self.assertEqual(
                calls,
                [
                    ["wtype", "-d", "30", "--", "hello"],
                    ["wtype", "-k", "Return"],
                    ["wtype", "-d", "30", "--", "world"],
                ],
            )

            calls.clear()
            mode["value"] = "fast"
            ok, prim, _ = backend.type_text("hello")
            self.assertTrue(ok)
            self.assertEqual(prim, "wtype")
            self.assertEqual(calls, [["wtype", "--", "hello"]])

    def test_mouse_down_up_and_scroll_chunking(self) -> None:
        calls: list[list[str]] = []
        backend = LinuxInputBackend(
            runner=lambda args, **kw: (calls.append(list(args)) or _ok_proc()),
            cursor_mover=lambda _x, _y: True,
            cursor_position_provider=lambda: {"x": 200.0, "y": 200.0},
            interaction_mode_provider=lambda: "end_user",
            sleep_fn=lambda _s: None,
        )

        ok, _, _ = backend.mouse_down(200.0, 200.0, mouse_button="left")
        self.assertTrue(ok)
        ok, _, _ = backend.mouse_up(250.0, 200.0, mouse_button="left")
        self.assertTrue(ok)
        self.assertEqual(calls, [["ydotool", "click", "0x40"], ["ydotool", "click", "0x80"]])

        calls.clear()
        ok, prim, _ = backend.scroll_at(200.0, 200.0, "down", pages=2)
        self.assertTrue(ok)
        self.assertEqual(prim, "ydotool_wheel")
        # 2 pages = 8 steps -> 4 chunks of 2 in end_user mode
        self.assertEqual(len(calls), 4)
        self.assertTrue(all(c == ["ydotool", "mousemove", "-w", "-x", "0", "-y", "-2"] for c in calls))


class _FakeHyprland:
    def __init__(self) -> None:
        self.focused: list[str] = []
        self.launched: list[str] = []
        self.pos = {"x": 100.0, "y": 100.0}
        self.window = {
            "windowID": "hypr:firefox:123:0x1",
            "title": "Firefox",
            "bundleID": "firefox",
            "frameAppKit": {"x": 100.0, "y": 100.0, "width": 1000.0, "height": 700.0},
            "workspace": "1",
            "isFocused": True,
            "floating": False,
        }

    def session_locked(self) -> bool:
        return False

    def open_menu(self) -> str:
        return ""

    def resolve_window(self, _ref: str) -> dict:
        return dict(self.window)

    def focus_window(self, ref: str) -> dict:
        self.focused.append(ref)
        return dict(self.window)

    def move_cursor(self, x: float, y: float) -> bool:
        self.pos = {"x": float(x), "y": float(y)}
        return True

    def cursor_position(self) -> dict[str, float]:
        return dict(self.pos)

    def open_or_activate(self, _query: str) -> dict:
        return {"ok": True, "appName": "Firefox", "windows": [dict(self.window)]}

    def launch_command(self, cmd: str) -> None:
        self.launched.append(cmd)


class _FakeAtspi:
    def __init__(self) -> None:
        self.performed: list[int] = []
        self._node = SimpleNamespace(
            accessible=None,
            dto={
                "index": 5,
                "role": "push button",
                "name": "Submit",
                "frameAppKit": {"x": 200.0, "y": 300.0, "width": 100.0, "height": 40.0},
            },
        )

    def get_cached_node(self, _wid: str, idx: int):
        return self._node if idx == 5 else None

    def perform_action(self, _wid: str, idx: int, action_name: str | None = None) -> tuple[bool, str]:
        self.performed.append(idx)
        return True, "Invoked AT-SPI2 action."


class TestDesktopServiceEndUserMode(unittest.TestCase):
    def test_click_prefers_physical_pointer_in_end_user_mode_and_atspi_in_fast_mode(self) -> None:
        mode = {"value": "end_user"}
        hypr = _FakeHyprland()
        atspi = _FakeAtspi()
        inp = LinuxInputBackend(
            runner=lambda args, **kw: _ok_proc(),
            sleep_fn=lambda _s: None,
        )
        svc = DesktopService(
            hyprland=hypr,  # type: ignore[arg-type]
            atspi=atspi,  # type: ignore[arg-type]
            input_backend=inp,
            interaction_mode_provider=lambda: mode["value"],
        )

        with patch.object(inp, "pointer_available", return_value=True):
            res_eu = svc.click("hypr:firefox:123:0x1", element_index=5)
            self.assertTrue(res_eu["ok"])
            self.assertEqual(res_eu["finalRoute"], "coordinate_xy")
            self.assertEqual(atspi.performed, [])
            # Center of frame (200+50, 300+20)
            self.assertAlmostEqual(hypr.pos["x"], 250.0, places=1)
            self.assertAlmostEqual(hypr.pos["y"], 320.0, places=1)

            mode["value"] = "fast"
            res_fast = svc.click("hypr:firefox:123:0x1", element_index=5)
            self.assertTrue(res_fast["ok"])
            self.assertEqual(res_fast["finalRoute"], "semantic_ax")
            self.assertEqual(atspi.performed, [5])

    def test_open_url_new_tab_types_in_end_user_mode_and_spawns_cli_in_fast_mode(self) -> None:
        mode = {"value": "end_user"}
        hypr = _FakeHyprland()
        typed: list[str] = []
        keys: list[str] = []
        inp = LinuxInputBackend(runner=lambda args, **kw: _ok_proc(), sleep_fn=lambda _s: None)
        svc = DesktopService(
            hyprland=hypr,  # type: ignore[arg-type]
            input_backend=inp,
            interaction_mode_provider=lambda: mode["value"],
        )

        with (
            patch.object(inp, "type_text", side_effect=lambda t: (typed.append(t) or (True, "wtype_human", "ok"))),
            patch.object(inp, "press_key", side_effect=lambda k: (keys.append(k) or (True, "wtype_key", "ok"))),
            patch("shutil.which", return_value="/usr/bin/firefox"),
        ):
            res_eu = svc.open_url("youtube", new_tab=True)
            self.assertTrue(res_eu["ok"])
            self.assertEqual(hypr.launched, [])
            self.assertEqual(keys, ["ctrl+t", "delete", "return"])
            self.assertEqual(typed, ["https://youtube.com"])

            mode["value"] = "fast"
            typed.clear()
            keys.clear()
            res_fast = svc.open_url("youtube", new_tab=True)
            self.assertTrue(res_fast["ok"])
            self.assertEqual(len(hypr.launched), 1)
            self.assertIn("--new-tab", hypr.launched[0])
            self.assertEqual(typed, [])

    def test_pointer_drag_rescales_screenshot_coordinates(self) -> None:
        hypr = _FakeHyprland()
        inp = LinuxInputBackend(runner=lambda args, **kw: _ok_proc(), sleep_fn=lambda _s: None)
        svc = DesktopService(hyprland=hypr, input_backend=inp)  # type: ignore[arg-type]
        # Simulate a 2x downscaled screenshot scale factor
        svc._shot_scale["hypr:firefox:123:0x1"] = (2.0, 2.0)

        res = svc.pointer_drag("hypr:firefox:123:0x1", from_x=50, from_y=60, to_x=150, to_y=80)
        self.assertTrue(res["ok"])
        # Window origin is (100, 100); 50*2+100 = 200, 60*2+100 = 220
        self.assertEqual(res["fromPoint"], {"x": 200.0, "y": 220.0})
        self.assertEqual(res["toPoint"], {"x": 400.0, "y": 260.0})


class TestSettingsPromptsAndRoutes(unittest.TestCase):
    def test_settings_store_defaults_and_persists_interaction_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(Path(tmp) / "settings.json")
            self.assertEqual(store.get().interactionMode, "end_user")
            store.update({"interactionMode": "fast"})
            self.assertEqual(store.get().interactionMode, "fast")
            # Invalid values are ignored
            store.update({"interactionMode": "invalid_mode"})
            self.assertEqual(store.get().interactionMode, "fast")
            # Reload from disk
            reloaded = SettingsStore(Path(tmp) / "settings.json")
            self.assertEqual(reloaded.get().interactionMode, "fast")

    def test_prompt_library_switches_end_user_vs_fast_sections(self) -> None:
        lib = PromptLibrary()
        eu_prompt = lib.compose_system_prompt(
            "task",
            safety_mode="auto_with_guardrails",
            interaction_mode="end_user",
            workspace_dir="/tmp",
            base_url="http://127.0.0.1:9999",
            include_memory=False,
        )
        fast_prompt = lib.compose_system_prompt(
            "task",
            safety_mode="auto_with_guardrails",
            interaction_mode="fast",
            workspace_dir="/tmp",
            base_url="http://127.0.0.1:9999",
            include_memory=False,
        )
        self.assertIn("Operating like a real end-user", eu_prompt)
        self.assertIn("pointer_drag", eu_prompt)
        self.assertNotIn("Pick the highest-level tool (Fast Mode)", eu_prompt)
        self.assertIn("Pick the highest-level tool (Fast Mode)", fast_prompt)
        self.assertNotIn("Operating like a real end-user", fast_prompt)

    def test_mcp_and_route_catalog_expose_new_pointer_tools(self) -> None:
        expected = {"move_mouse", "pointer_drag", "mouse_down", "mouse_up", "wait"}
        mcp_names = {t["name"] for t in TOOLS}
        route_ids = {r["id"] for r in ROUTE_SPECS}
        self.assertTrue(expected.issubset(mcp_names))
        self.assertTrue(expected.issubset(set(TOOL_TO_PATH.keys())))
        self.assertTrue(expected.issubset(route_ids))

    def test_every_mcp_tool_route_is_in_the_catalog(self) -> None:
        self.assertEqual({t["name"] for t in TOOLS}, set(TOOL_TO_PATH))
        self.assertEqual(set(TOOL_TO_PATH.values()) - {r["path"] for r in ROUTE_SPECS}, set())

    def test_http_routes_for_pointer_actions_and_wait(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hypr = _FakeHyprland()
            inp = LinuxInputBackend(runner=lambda args, **kw: _ok_proc(), sleep_fn=lambda _s: None)
            store = SettingsStore(Path(tmp) / "settings.json")
            desktop = DesktopService(
                hyprland=hypr,  # type: ignore[arg-type]
                input_backend=inp,
                interaction_mode_provider=lambda: store.get().interactionMode,
            )
            rt = DojiRuntime(
                port=0,
                settings_store=store,
                desktop_service=desktop,
                manifest_path=Path(tmp) / "manifest.json",
            )
            base_url = rt.start(write_manifest=False)
            try:
                def post(path: str, payload: dict) -> dict:
                    req = urllib.request.Request(
                        f"{base_url}{path}",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json", **rt.auth_headers},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5.0) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                r_move = post("/v1/move_mouse", {"x": 320, "y": 240})
                self.assertTrue(r_move["ok"])
                self.assertEqual(r_move["point"], {"x": 320.0, "y": 240.0})

                r_drag = post("/v1/pointer_drag", {"fromX": 100, "fromY": 100, "toX": 300, "toY": 200})
                self.assertTrue(r_drag["ok"])
                self.assertEqual(r_drag["toPoint"], {"x": 300.0, "y": 200.0})

                r_down = post("/v1/mouse_down", {"x": 150, "y": 150})
                self.assertTrue(r_down["ok"])
                r_up = post("/v1/mouse_up", {"x": 180, "y": 150})
                self.assertTrue(r_up["ok"])

                r_wait = post("/v1/wait", {"seconds": 0.05})
                self.assertTrue(r_wait["ok"])
                self.assertEqual(r_wait["seconds"], 0.05)

                r_set = post("/v1/agent/settings", {"interactionMode": "fast"})
                self.assertEqual(r_set["interactionMode"], "fast")
            finally:
                rt.stop()


if __name__ == "__main__":
    unittest.main()
