"""The control panel in a browser: which files it gets, and that nothing Doji says can become code there."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from doji_linux.web_panel import HEADERS, page_file

REPO = Path(__file__).resolve().parents[1]


def file(path: str) -> str:
    found = page_file(path)
    assert found is not None, path
    return found[0].decode("utf-8")


class FilesTests(unittest.TestCase):
    def test_both_addresses_show_the_page(self) -> None:
        self.assertEqual(page_file("/"), page_file("/control"))
        self.assertEqual(page_file("/")[1], "text/html; charset=utf-8")

    def test_everything_the_page_asks_for_is_there(self) -> None:
        wanted = set(re.findall(r'(?:href|src)="(/[^"]+)"', file("/")))
        wanted |= {f"/assets/{name}.json" for name in ("words", "settings")}
        self.assertEqual(len(wanted), 6)
        types = {".css": "text/css", ".js": "text/javascript", ".json": "application/json", ".png": "image/png"}
        for path in wanted:
            found = page_file(path)
            self.assertIsNotNone(found, path)
            self.assertGreater(len(found[0]), 100, path)
            self.assertEqual(found[1].split(";")[0], types[Path(path).suffix], path)

    def test_nothing_else_is_served(self) -> None:
        for path in ("/assets/", "/assets/en.json", "/assets/../server.py", "/qml/panel.js", "/panel.html", "/etc/passwd", ""):
            self.assertIsNone(page_file(path), path)

    def test_it_shares_the_words_the_settings_and_the_logic_with_the_shell(self) -> None:
        self.assertEqual(json.loads(file("/assets/words.json")), json.loads((REPO / "qml/i18n/en.json").read_text(encoding="utf-8")))
        self.assertEqual(json.loads(file("/assets/settings.json")), json.loads((REPO / "qml/settings.json").read_text(encoding="utf-8")))
        shared = file("/assets/shared.js")
        self.assertNotIn(".pragma library", shared)   # only QML knows that line
        offered = set(re.search(r"return \{ (.*) \}\n\}\)\(\)\n$", shared).group(1).split(", "))
        wanted = set(re.findall(r"\bPanel\.(\w+)", file("/assets/panel.js")))
        self.assertGreater(len(wanted), 10)
        self.assertEqual(wanted - offered, set())

    def test_the_page_has_every_section(self) -> None:
        names = re.findall(r"(\w+): \"panel\.\w+\"", file("/assets/shared.js").split("SECTIONS = ")[1].split("\n")[0])
        self.assertEqual(re.findall(r'<section id="section-(\w+)">', file("/")), names)

    def test_the_dog_is_the_one_in_the_shell(self) -> None:
        dog = (REPO / "qml/DojiDog.qml").read_text(encoding="utf-8")
        logo = (REPO / "assets/doji.svg").read_text(encoding="utf-8")
        shapes = re.findall(r' d="([^"]+)"', file("/"))
        self.assertEqual(len(shapes), 8)   # three for the head, two eyes, the nose, the light in the eyes
        for shape in shapes:
            self.assertIn(shape, dog)
            self.assertIn(shape, logo)


@unittest.skipUnless(shutil.which("node"), "needs Node to run the panels' shared code")
class PlanTests(unittest.TestCase):
    """The line and the bar for each plan: how much is used, and how much of that by Doji."""

    def plan(self, **window: float) -> dict:
        words = json.loads(file("/assets/words.json"))
        data = {"agents": [{"id": "claude", "label": "Claude"}], "limits": {"claude": {"windows": {"five_hour": window}}}}
        code = file("/assets/shared.js") + f"""
            const words = {json.dumps(words)}, t = (key) => words[key]
            console.log(JSON.stringify(Panel.plans({json.dumps(data)}, {{ t, tn: (key, n) => words[key][n === 1 ? "one" : "other"] }})))"""
        done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=20, check=True)
        return json.loads(done.stdout)[0]

    def test_doji_s_part_is_named(self) -> None:
        plan = self.plan(utilization=0.77, dojiUtilization=0.27)
        self.assertEqual((plan["part"], plan["doji"], plan["used"]), (0.77, 0.27, "77% used, 27% by Doji"))

    def test_next_to_nothing_is_not_called_zero(self) -> None:
        self.assertEqual(self.plan(utilization=0.77, dojiUtilization=0.0)["used"], "77% used, less than 1% by Doji")
        self.assertEqual(self.plan(utilization=0.77)["doji"], 0)

    def test_a_new_window_starts_at_zero_for_both(self) -> None:
        plan = self.plan(utilization=0.77, dojiUtilization=0.27, resetsAt=1000)
        self.assertEqual((plan["part"], plan["doji"], plan["used"]), (0, 0, "0% used"))


@unittest.skipUnless(shutil.which("node"), "needs Node to run the panels' shared code")
class PrivateModeTests(unittest.TestCase):
    def test_the_apps_to_pick_from_and_the_one_that_is_shared(self) -> None:
        words = json.loads(file("/assets/words.json"))
        settings = {"privateApp": "firefox", "openApps": [{"value": "firefox", "label": "Firefox"}, {"value": "foot", "label": "Foot"}]}
        code = file("/assets/shared.js") + f"""
            const words = {json.dumps(words)}, settings = {json.dumps(settings)}
            console.log(JSON.stringify([
              Panel.optionsFor({{ kind: "choice", options: "apps" }}, settings, {{ t: (key) => words[key] }}),
              Panel.onlyApp(settings), Panel.onlyApp({{ privateApp: "gone" }}), Panel.onlyApp({{}})]))"""
        done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=20, check=True)
        options, *names = json.loads(done.stdout)
        self.assertEqual(options, [{"value": "", "label": "Every window"}, {"value": "firefox", "label": "Only Firefox"}, {"value": "foot", "label": "Only Foot"}])
        self.assertEqual(names, ["Firefox", "gone", ""])


class SafetyTests(unittest.TestCase):
    """Names of files, mails and web pages end up in this page, so it must show them and never run them."""

    def test_text_never_becomes_html_or_code(self) -> None:
        code = file("/assets/panel.js")
        for way in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "createContextualFragment", "DOMParser", "srcdoc", "eval(", "new Function"):
            self.assertNotIn(way, code)

    def test_the_browser_runs_and_frames_only_what_is_dojis(self) -> None:
        policy = HEADERS["Content-Security-Policy"]
        for rule in ("default-src 'none'", "script-src 'self'", "connect-src 'self'", "frame-ancestors 'none'"):
            self.assertIn(rule, policy)
        self.assertNotIn("unsafe", policy)
        page = file("/")
        self.assertEqual(re.findall(r"<script(?![^>]* src=)", page), [])   # the rules would stop these
        self.assertEqual(re.findall(r"\son\w+=|<style|\sstyle=", page), [])
        self.assertNotIn("http", re.sub(r"<!--.*?-->", "", page, flags=re.DOTALL))


if __name__ == "__main__":
    unittest.main()
