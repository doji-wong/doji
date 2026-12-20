"""Hermetic tests for live cursor responsiveness across pointer glides, drags, window moves, web/media, and ScreenHands."""

from __future__ import annotations

import unittest
from typing import Any
from unittest.mock import patch

from doji_linux.agent.screen_hands import ACT_TOOL, ScreenHands, View
from doji_linux.cursor_hub import CursorHub
from doji_linux.desktop_service import DesktopService
from doji_linux.linux.input_backend import LinuxInputBackend


class _FakePointer:
    def __init__(self, *, native_motion: bool = False) -> None:
        self.native_motion = native_motion
        self.moves: list[tuple[float, float]] = []
        self.pressed: list[str] = []
        self.released: list[str] = []
        self.scrolls: list[tuple[int, int]] = []

    def available(self) -> bool:
        return True

    def move_to(self, x: float, y: float, width: int, height: int) -> None:
        self.moves.append((x, y))

    def press(self, button: str = "left") -> None:
        self.pressed.append(button)

    def release(self, button: str = "left") -> None:
        self.released.append(button)

    def scroll(self, nx: int, ny: int) -> None:
        self.scrolls.append((nx, ny))


class _FakeHyprland:
    def __init__(self) -> None:
        self.cursor = {"x": 100.0, "y": 100.0}
        self.window = {
            "windowID": "hypr:microsoft-edge:1:0x1",
            "bundleID": "microsoft-edge",
            "title": "Article - Microsoft Edge",
            "frameAppKit": {"x": 200.0, "y": 150.0, "width": 1000.0, "height": 700.0},
            "isFocused": True,
            "isOnScreen": True,
        }
        self.moved_to: list[tuple[float, float]] = []

    def cursor_position(self) -> dict[str, float]:
        return dict(self.cursor)

    def layout_bounds(self) -> tuple[int, int, int, int]:
        return (0, 0, 1920, 1080)

    def resolve_window(self, ref: str) -> dict[str, Any]:
        return dict(self.window)

    def focus_window(self, wid: str) -> dict[str, Any]:
        return dict(self.window)

    def active_window(self) -> dict[str, Any]:
        return {"class": "microsoft-edge", "address": "0x1", "title": self.window["title"]}

    def list_windows(self, app_query: str = "") -> dict[str, Any]:
        return {"windows": [dict(self.window)]}

    def move_window(self, wid: str, x: float, y: float) -> dict[str, Any]:
        self.moved_to.append((float(x), float(y)))
        self.window["frameAppKit"]["x"] = float(x)
        self.window["frameAppKit"]["y"] = float(y)
        return dict(self.window)

    def session_locked(self) -> bool:
        return False

    def open_or_activate(self, query: str) -> dict[str, Any]:
        return {"ok": True, "appName": "Microsoft Edge", "windows": [dict(self.window)]}


def _make_desktop(*, mode: str = "end_user", native_motion: bool = False) -> tuple[DesktopService, _FakePointer, _FakeHyprland, list[dict[str, Any]]]:
    pointer = _FakePointer(native_motion=native_motion)
    hypr = _FakeHyprland()
    hub = CursorHub()
    q = hub.subscribe()
    # Drain initial snapshot
    q.get_nowait()

    inp = LinuxInputBackend(
        pointer=pointer,  # type: ignore[arg-type]
        cursor_position_provider=hypr.cursor_position,
        interaction_mode_provider=lambda: mode,
        sleep_fn=lambda _s: None,
    )
    inp._layout_provider = hypr.layout_bounds
    desktop = DesktopService(
        hyprland=hypr,  # type: ignore[arg-type]
        input_backend=inp,
        cursor_hub=hub,
        interaction_mode_provider=lambda: mode,
    )
    events: list[dict[str, Any]] = []

    orig_emit = hub.emit

    def capture_emit(event_type: str, cursor_id: str = "doji", **fields: Any) -> dict[str, Any]:
        ev = orig_emit(event_type, cursor_id=cursor_id, **fields)
        events.append(ev)
        return ev

    hub.emit = capture_emit  # type: ignore[method-assign]
    return desktop, pointer, hypr, events


class TestCursorResponsiveness(unittest.TestCase):
    def test_click_streams_pointer_steps_then_fires_click_on_arrival(self) -> None:
        desktop, pointer, _hypr, events = _make_desktop(mode="end_user")
        res = desktop.click("", x=600.0, y=500.0, coordinate_space="screen")
        self.assertTrue(res["ok"])
        types = [e["type"] for e in events]
        step_indices = [i for i, t in enumerate(types) if t == "pointer_step"]
        click_indices = [i for i, t in enumerate(types) if t == "click"]
        self.assertGreaterEqual(len(step_indices), 10)
        self.assertEqual(len(click_indices), 1)
        # Click event must fire AFTER the pointer finished gliding to target, not before.
        self.assertGreater(click_indices[0], step_indices[-1])
        self.assertAlmostEqual(events[click_indices[0]]["x"], 600.0, delta=1.0)
        self.assertAlmostEqual(events[click_indices[0]]["y"], 500.0, delta=1.0)
        self.assertEqual(pointer.pressed, ["left"])
        self.assertEqual(pointer.released, ["left"])

    def test_pointer_drag_streams_glide_then_drag_grip_then_release(self) -> None:
        desktop, pointer, _hypr, events = _make_desktop(mode="end_user")
        res = desktop.pointer_drag("", from_x=300.0, from_y=320.0, to_x=780.0, to_y=320.0)
        self.assertTrue(res["ok"])

        drag_idx = next(i for i, e in enumerate(events) if e["type"] == "drag")
        # Drag event starts at (300, 320), NOT teleported prematurely to (780, 320).
        self.assertAlmostEqual(events[drag_idx]["x"], 300.0, delta=1.0)
        before_drag_steps = [e for e in events[:drag_idx] if e["type"] == "pointer_step" and not e.get("dragging")]
        during_drag_steps = [e for e in events[drag_idx + 1 :] if e["type"] == "pointer_step" and e.get("dragging")]
        self.assertGreaterEqual(len(before_drag_steps), 10)
        self.assertGreaterEqual(len(during_drag_steps), 14)
        # Final event clears dragging flag at endpoint.
        self.assertEqual(events[-1]["type"], "pointer_step")
        self.assertFalse(events[-1]["dragging"])
        self.assertAlmostEqual(events[-1]["x"], 780.0, delta=1.0)
        self.assertEqual(pointer.pressed, ["left"])
        self.assertEqual(pointer.released, ["left"])

    def test_drag_window_carries_window_and_pointer_together(self) -> None:
        desktop, pointer, hypr, events = _make_desktop(mode="end_user")
        res = desktop.drag_window("hypr:microsoft-edge:1:0x1", 650.0, 260.0)
        self.assertTrue(res["ok"])
        # Window moved smoothly in multiple steps, landing at exact target.
        self.assertGreaterEqual(len(hypr.moved_to), 5)
        self.assertEqual(hypr.moved_to[-1], (650.0, 260.0))
        self.assertGreater(len(pointer.moves), 15)
        self.assertTrue(any(e["type"] == "drag" for e in events))
        self.assertTrue(any(e["type"] == "pointer_step" and e.get("dragging") for e in events))
        self.assertFalse(events[-1].get("dragging"))

    def test_keyboard_actions_stay_anchored_to_real_cursor(self) -> None:
        desktop, _pointer, hypr, events = _make_desktop(mode="end_user")
        hypr.cursor = {"x": 312.0, "y": 418.0}
        with patch.object(desktop.input, "press_key", return_value=(True, "virtual_keyboard", "ok")):
            desktop.press_key("hypr:microsoft-edge:1:0x1", "ctrl+c")
        key_ev = next(e for e in events if e["type"] == "keycap")
        self.assertEqual((key_ev["x"], key_ev["y"]), (312.0, 418.0))

    def test_open_url_and_play_youtube_visibly_glide_pointer_in_end_user_mode(self) -> None:
        desktop, pointer, _hypr, events = _make_desktop(mode="end_user")
        with patch.object(desktop, "resolve_youtube_video", return_value=("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "Test Song")), \
             patch.object(desktop.input, "press_key", return_value=(True, "vk", "ok")), \
             patch.object(desktop.input, "type_text", return_value=(True, "vk", "ok")), \
             patch("doji_linux.desktop_service.time.sleep"):
            res = desktop.play_youtube("test song", new_tab=True)
        self.assertTrue(res["ok"])
        self.assertGreater(len(pointer.moves), 10)
        self.assertTrue(any(e["type"] == "pointer_step" for e in events))

    def test_native_motion_mac_pointer_skips_python_step_cb(self) -> None:
        desktop, _pointer, _hypr, _events = _make_desktop(mode="end_user", native_motion=True)
        self.assertIsNone(desktop._step_cb("doji"))

    def test_screen_hands_supports_drag_window_step(self) -> None:
        self.assertIn("drag_window", ACT_TOOL["inputSchema"]["properties"]["steps"]["items"]["properties"]["do"]["enum"])
        desktop, _pointer, hypr, _events = _make_desktop(mode="end_user")
        hands = ScreenHands(desktop, "doji", sleep=lambda _s: None)
        hands.view = View(x=0.0, y=0.0, scale_x=1.0, scale_y=1.0, width=1920, height=1080, path="/tmp/fake.jpg")
        hands._handles["hypr:microsoft-edge:1:0x1"] = "w1"
        summary = hands._do("drag_window", {"do": "drag_window", "window": "w1", "to_x": 500, "to_y": 240})
        self.assertEqual(hypr.moved_to[-1], (500.0, 240.0))
        self.assertTrue(summary)


if __name__ == "__main__":
    unittest.main()
