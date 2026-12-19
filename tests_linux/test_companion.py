"""Doji's pill and the mouse: pictures of one window, and clicks on what is under the pill."""

from __future__ import annotations

import io
import subprocess
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path
from typing import Any

from PIL import Image

from doji_linux.companion import CompanionSpot, look_behind
from doji_linux.config import SettingsStore
from doji_linux.linux.hyprland import HyprlandBackend
from doji_linux.linux.input_backend import LinuxInputBackend
from doji_linux.linux.screenshot import ScreenshotService

PILL = {"x": 830, "y": 40, "width": 260, "height": 76}


class MakeWayTests(unittest.TestCase):
    def test_a_click_under_the_pill_waits_until_it_stepped_aside(self) -> None:
        asked: list[dict[str, Any]] = []
        spot = CompanionSpot(lambda kind, **at: asked.append({"type": kind, **at}))
        spot.place([PILL], aside=False)
        self.assertFalse(spot.make_way(400, 400))
        self.assertEqual(asked, [])

        threading.Timer(0.05, spot.place, args=([PILL],), kwargs={"aside": True}).start()
        started = time.monotonic()
        self.assertTrue(spot.make_way(900, 60))
        self.assertLess(time.monotonic() - started, 0.25)
        self.assertEqual(asked, [{"type": "make_way", "x": 900, "y": 60}])

    def test_a_shell_that_does_not_answer_only_costs_a_moment(self) -> None:
        spot = CompanionSpot(lambda kind, **at: None)
        spot.place([PILL], aside=False)
        started = time.monotonic()
        spot.make_way(900, 60)
        self.assertLess(time.monotonic() - started, 0.6)
        spot.place([], aside=False)
        self.assertFalse(spot.make_way(900, 60))

    def test_bad_reports_are_ignored(self) -> None:
        spot = CompanionSpot()
        spot.place([{"x": 1}, "nonsense", None], aside=False)
        spot.place("nonsense", aside=False)
        self.assertFalse(spot.covers(1, 1))

    def test_the_mouse_asks_at_the_place_it_is_about_to_press(self) -> None:
        asked: list[tuple[str, float, float]] = []

        class Pointer:
            def available(self) -> bool:
                return True

            def move_to(self, x: float, y: float, *_: Any) -> None:
                asked.append(("move", x, y))

            def press(self, _button: str = "left") -> None:
                asked.append(("press", 0, 0))

            def release(self, _button: str = "left") -> None:
                pass

            def scroll(self, *_: Any) -> None:
                asked.append(("wheel", 0, 0))

        backend = LinuxInputBackend(runner=lambda args, **_: subprocess.CompletedProcess(args, 0, "", ""), pointer=Pointer(), sleep_fn=lambda _s: None)
        backend.set_layout_provider(lambda: (0, 0, 1920, 1080))
        in_the_way = True

        def make_way(x: float, y: float) -> bool:
            asked.append(("way", x, y))
            return in_the_way

        backend.make_way = make_way
        backend.click_at(900, 60)
        # The compositor only notices that the pill let go when the pointer moves again.
        self.assertEqual(
            asked[-5:],
            [("move", 900.0, 60.0), ("way", 900.0, 60.0), ("move", 901.0, 60.0), ("move", 900.0, 60.0), ("press", 0, 0)],
        )
        in_the_way = False
        backend.scroll_at(500, 500, "down")
        self.assertEqual(asked[-2:], [("way", 500.0, 500.0), ("wheel", 0, 0)])


def client(address: str, at: list[int], size: list[int], **extra: Any) -> dict[str, Any]:
    return {"address": address, "at": at, "size": size, "monitor": 0, "stableId": f"id{address}", "visible": True,
            "hidden": False, "floating": False, "workspace": {"id": 1, "name": "1"}, **extra}


class WindowPictureTests(unittest.TestCase):
    def handle(self, *clients: dict[str, Any]) -> Any:
        backend = HyprlandBackend(runner=lambda args, **_: subprocess.CompletedProcess(args, 0, "[]", ""))
        backend._all_clients = lambda: list(clients)  # type: ignore[method-assign]
        backend.monitors = lambda: [  # type: ignore[method-assign]
            {"id": 0, "x": 0, "y": 0, "width": 2560, "height": 1440, "scale": 1.6, "transform": 0}
        ]
        return backend.capture_handle({"address": "a"})

    def test_a_window_nothing_covers_is_pictured_alone(self) -> None:
        own = client("a", [0, 40], [800, 800])
        self.assertEqual(self.handle(own, client("b", [800, 40], [800, 800])), ("ida", 1.6))
        self.assertEqual(self.handle(own, client("b", [0, 40], [800, 800], visible=False, floating=True)), ("ida", 1.6))

    def test_covered_or_half_off_screen_shows_the_screen_as_it_is(self) -> None:
        own = client("a", [0, 40], [800, 800])
        self.assertIsNone(self.handle(own, client("b", [700, 700], [300, 300], floating=True)))
        self.assertIsNone(self.handle(client("a", [-50, 40], [800, 800])))
        self.assertIsNone(self.handle(client("b", [0, 0], [10, 10])))

    def test_grim_is_asked_for_the_window_and_falls_back_to_its_place(self) -> None:
        calls: list[list[str]] = []
        works = {"-T": True}

        def grim(args: list[str]) -> subprocess.CompletedProcess:
            calls.append(args)
            if "-T" in args and not works["-T"]:
                return subprocess.CompletedProcess(args, 1, "", "cannot find toplevel")
            Image.new("RGB", (800, 600)).save(args[-1])
            return subprocess.CompletedProcess(args, 0, "", "")

        with tempfile.TemporaryDirectory() as tmp:
            shots = ScreenshotService(out_dir=Path(tmp), runner=grim)
            with unittest.mock.patch("shutil.which", return_value="/usr/bin/grim"):
                got = shots.capture_area(10, 20, 800, 600, alone=("abc", 2.0))
                self.assertEqual(got["status"], "captured")
                self.assertEqual(calls[0][5:9], ["-T", "abc", "-s", "0.5000"])
                works["-T"] = False
                calls.clear()
                self.assertEqual(shots.capture_area(10, 20, 800, 600, alone=("abc", 2.0))["status"], "captured")
                self.assertEqual(calls[1][5:9], ["-g", "10,20 800x600", "-s", "1.0000"])


class LookSettingsTests(unittest.TestCase):
    def test_position_and_next_moves(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            store = SettingsStore(path)
            self.assertEqual((store.get().companionPosition, store.get().nextMoves), ("center", False))
            store.update({"companionPosition": "right", "nextMoves": 1})
            store.update({"companionPosition": "bottom"})
            again = SettingsStore(path).get()
            self.assertEqual((again.companionPosition, again.nextMoves), ("right", True))
            path.write_text('{"companionPosition": "middle", "nextMoves": 0}')
            again = SettingsStore(path).get()
            self.assertEqual((again.companionPosition, again.nextMoves), ("center", False))


class GlassTests(unittest.TestCase):
    """Light or dark glass, by what is around the pill."""

    AREA = {"x": 0, "y": 26, "width": 1920, "height": 680}

    def screen(self, paint: Any) -> tuple[Any, list[str]]:
        """A fake screen of 1920x1080, one pixel for six, as grim gives it."""
        asked: list[str] = []

        def grab(geometry: str) -> bytes:
            asked.append(geometry)
            place, size = geometry.split()
            (x, y), (width, height) = (map(int, place.split(",")), map(int, size.split("x")))
            picture = Image.new("RGB", (width // 6, height // 6))
            picture.putdata([paint(x + c * 6 + 3, y + r * 6 + 3) for r in range(height // 6) for c in range(width // 6)])
            out = io.BytesIO()
            picture.save(out, "PPM")
            return out.getvalue()

        return grab, asked

    def test_light_over_a_white_page_and_dark_over_a_dark_window(self) -> None:
        for color, light in ((255, 255, 255), True), ((27, 37, 48), False):
            grab, _ = self.screen(lambda x, y: color)
            seen = look_behind([PILL], self.AREA, grab)
            self.assertEqual(seen["light"], light)
            self.assertEqual(seen["darkest"], seen["lightest"])

    def test_the_pill_itself_does_not_count(self) -> None:
        inside = lambda x, y: PILL["x"] <= x < PILL["x"] + PILL["width"] and PILL["y"] <= y < PILL["y"] + PILL["height"]
        grab, _ = self.screen(lambda x, y: (0, 0, 0) if inside(x, y) else (255, 255, 255))
        self.assertEqual(look_behind([PILL], self.AREA, grab), {"light": True, "darkest": 1.0, "lightest": 1.0})

    def test_the_tint_knows_both_halves(self) -> None:
        grab, _ = self.screen(lambda x, y: (0, 0, 0) if x < 960 else (255, 255, 255))
        seen = look_behind([PILL], self.AREA, grab)
        self.assertEqual((seen["darkest"], seen["lightest"]), (0.0, 1.0))

    def test_a_background_in_between_does_not_flip_the_glass(self) -> None:
        grab, _ = self.screen(lambda x, y: (150, 150, 150))
        for was in (True, False):
            self.assertEqual(look_behind([PILL], {**self.AREA, "light": was}, grab)["light"], was)
        for color, was in ((255, 255, 255), False), ((27, 37, 48), True):
            grab, _ = self.screen(lambda x, y: color)
            self.assertEqual(look_behind([PILL], {**self.AREA, "light": was}, grab)["light"], not was)

    def test_it_looks_neither_at_the_bar_nor_at_the_next_screen(self) -> None:
        grab, asked = self.screen(lambda x, y: (0, 0, 0))
        look_behind([{"x": 8, "y": 34, "width": 280, "height": 76}], self.AREA, grab)
        self.assertEqual(asked, ["0,26 318x114"])

    def test_without_a_picture_the_glass_stays_as_it_is(self) -> None:
        def fails(geometry: str) -> bytes:
            raise subprocess.CalledProcessError(1, "grim")

        self.assertIsNone(look_behind([PILL], self.AREA, fails))
        self.assertIsNone(look_behind([PILL], self.AREA, lambda geometry: b"nothing"))
        self.assertIsNone(look_behind([], self.AREA, fails))
        self.assertIsNone(look_behind("nonsense", None, fails))


if __name__ == "__main__":
    unittest.main()
