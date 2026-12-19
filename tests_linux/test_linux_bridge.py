"""Unit tests for Arch Linux / Hyprland window discovery, resolution, and Wayland input parsing."""

from __future__ import annotations

import json
import subprocess
import unittest

from doji_linux.linux.hyprland import HyprlandBackend
from doji_linux.linux.input_backend import parse_key_chord

SAMPLE_CLIENTS = [
    {
        "address": "0x55a100",
        "mapped": True,
        "hidden": False,
        "visible": True,
        "at": [12, 331],
        "size": [1896, 944],
        "workspace": {"id": 1, "name": "1"},
        "floating": False,
        "monitor": 0,
        "class": "microsoft-edge",
        "initialClass": "microsoft-edge",
        "title": "GitHub - Doji",
        "pid": 5263,
        "focusHistoryID": 0,
        "stableId": "edge-1",
    },
    {
        "address": "0x55a200",
        "mapped": True,
        "hidden": False,
        "visible": True,
        "at": [2260, 1073],
        "size": [685, 710],
        "workspace": {"id": 2, "name": "2"},
        "floating": True,
        "monitor": 1,
        "class": "foot",
        "initialClass": "foot",
        "title": "doji@arch:~",
        "pid": 179182,
        "focusHistoryID": 1,
        "stableId": "foot-1",
    },
]


class MockHyprRunner:
    def __init__(self) -> None:
        self.dispatched: list[list[str]] = []

    def __call__(self, args: list[str], timeout: float = 2.5) -> subprocess.CompletedProcess:
        if args[:2] == ["hyprctl", "clients"]:
            return subprocess.CompletedProcess(args, 0, json.dumps(SAMPLE_CLIENTS), "")
        if args[:2] == ["hyprctl", "activewindow"]:
            return subprocess.CompletedProcess(args, 0, json.dumps(SAMPLE_CLIENTS[0]), "")
        if args[:2] == ["hyprctl", "cursorpos"]:
            return subprocess.CompletedProcess(args, 0, json.dumps({"x": 420, "y": 512}), "")
        if args[:2] == ["hyprctl", "dispatch"]:
            self.dispatched.append(args[2:])
            return subprocess.CompletedProcess(args, 0, "ok", "")
        return subprocess.CompletedProcess(args, 0, "[]", "")


class TestLinuxBridge(unittest.TestCase):
    def test_list_apps_and_windows_aliases(self) -> None:
        runner = MockHyprRunner()
        hypr = HyprlandBackend(runner=runner)

        apps = hypr.list_apps()
        self.assertEqual(apps["frontmostApp"]["bundleID"], "microsoft-edge")
        self.assertEqual(len(apps["runningApps"]), 2)

        # Alias 'terminal' resolves 'foot'; 'browser' resolves 'microsoft-edge'
        term_windows = hypr.list_windows("terminal")["windows"]
        self.assertEqual(len(term_windows), 1)
        self.assertEqual(term_windows[0]["bundleID"], "foot")
        self.assertEqual(term_windows[0]["windowID"], "hypr:foot:179182:foot-1")

        browser_windows = hypr.list_windows("browser")["windows"]
        self.assertEqual(len(browser_windows), 1)
        self.assertEqual(browser_windows[0]["bundleID"], "microsoft-edge")

    def test_an_open_menu_and_a_locked_screen_are_noticed(self) -> None:
        shown = {"layers": '{"HDMI-A-1": {"levels": {"2": [{"namespace": "omarchy-bar"}], "3": [{"namespace": "doji-companion"}]}}}', "monitors": "[]"}

        def answer(args: list[str], timeout: float = 2.5) -> subprocess.CompletedProcess:
            return subprocess.CompletedProcess(args, 0, shown.get(next((a for a in args if a in shown), ""), "[]"), "")

        self.assertEqual(HyprlandBackend(runner=answer).open_menu(), "")
        self.assertFalse(HyprlandBackend(runner=answer).session_locked())
        shown["layers"] = '{"HDMI-A-1": {"levels": {"3": [{"namespace": "omarchy-menu"}]}}}'
        shown["monitors"] = '[{"name": "HDMI-A-1", "solitaryBlockedBy": ["LOCK", "WINDOWED"]}]'
        self.assertEqual(HyprlandBackend(runner=answer).open_menu(), "omarchy-menu")
        self.assertTrue(HyprlandBackend(runner=answer).session_locked())

    def test_move_tiled_window_toggles_floating_first(self) -> None:
        runner = MockHyprRunner()
        hypr = HyprlandBackend(runner=runner)

        hypr.move_window("hypr:microsoft-edge:5263:edge-1", 100, 200)
        self.assertTrue(any("window.float" in " ".join(c) and "0x55a100" in " ".join(c) for c in runner.dispatched))
        self.assertTrue(any("window.move" in " ".join(c) and "100" in " ".join(c) and "200" in " ".join(c) for c in runner.dispatched))

    def test_parse_key_chord_normalizes_macos_and_linux_keys(self) -> None:
        self.assertEqual(parse_key_chord("command+l"), (["ctrl"], "l"))
        self.assertEqual(parse_key_chord("ctrl+shift+p"), (["ctrl", "shift"], "p"))
        self.assertEqual(parse_key_chord("return"), ([], "Return"))
        self.assertEqual(parse_key_chord("+"), ([], "plus"))
        self.assertEqual(parse_key_chord("ctrl++"), (["ctrl"], "plus"))
        self.assertEqual(parse_key_chord("super+shift+a"), (["logo", "shift"], "a"))
        with self.assertRaises(ValueError):
            parse_key_chord("   ")

    def test_cursor_hub_begin_run_seeds_from_cursor_position_provider(self) -> None:
        from doji_linux.cursor_hub import CursorHub

        hub = CursorHub()
        hub.set_cursor_position_provider(lambda: {"x": 2400.0, "y": 1500.0})
        q = hub.subscribe()
        _snapshot = q.get_nowait()

        hub.begin_run()
        ev = q.get_nowait()
        self.assertEqual(ev["type"], "begin_run")
        self.assertEqual(ev["x"], 2400.0)
        self.assertEqual(ev["y"], 1500.0)


if __name__ == "__main__":
    unittest.main()
