"""Design rules that can be checked by reading the code of the interface (docs/DESIGN.md)."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
QML = REPO / "qml"


def sources() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(QML.glob("*.qml"))}


def code(text: str) -> str:
    return re.sub(r"//[^\n]*", "", text)


class LookTests(unittest.TestCase):
    """Everything but Doji's own blue follows the user's Omarchy theme."""

    def offenders(self, pattern: str, allowed: set[str] = frozenset()) -> list[str]:
        found = []
        for name, text in sources().items():
            if name in allowed:
                continue
            found += [f"{name}: {m.group(0).strip()}" for m in re.finditer(pattern, code(text))]
        return found

    def test_colors_live_in_one_file(self) -> None:
        self.assertEqual(self.offenders(r'"#[0-9A-Fa-f]{3,8}"', {"DojiStyle.qml"}), [])
        self.assertEqual(self.offenders(r'color: "(?!transparent")[a-z]+"'), [])

    def test_fonts_come_from_the_theme(self) -> None:
        self.assertEqual(self.offenders(r'font\.family:\s*"[^"]*"'), [])
        self.assertEqual(self.offenders(r"font\.pixelSize:\s*\d+"), [])

    def test_corners_follow_the_theme_or_are_fully_round(self) -> None:
        # A fixed radius is only for the round shapes: the Stop square's 2 px and the click ring.
        self.assertEqual(
            self.offenders(r"\bradius:\s*\d+"), ["DojiCursorOverlay.qml: radius: 28", "DojiStopButton.qml: radius: 2"]
        )

    def test_words_on_glass_use_its_colors(self) -> None:
        # Glass swaps the theme's two colors over a light page. Taken straight from the theme they would not.
        self.assertEqual(self.offenders(r"Color\.popups\.\w+", {"DojiStyle.qml"}), [])

    def test_the_glass_plugin_sees_the_thinnest_tint(self) -> None:
        tint = float(re.search(r"rimTint: ([\d.]+)", sources()["DojiGlass.qml"]).group(1))
        lua = (REPO / "script/hyprglass.lua").read_text(encoding="utf-8")
        cut = sum(float(re.search(rf"{key} = ([\d.]+)", lua).group(1)) for key in ("mask_threshold", "mask_feather"))
        self.assertGreater(tint, cut)
        self.assertIn('hg.layer("doji-companion"', lua)
        self.assertIn('namespace: "doji-companion"', sources()["DojiCompanion.qml"])

    def test_animations_can_be_switched_off(self) -> None:
        self.assertEqual(self.offenders(r"duration:\s*\d+"), [])
        for name, text in sources().items():
            if "Animation.Infinite" in text:
                self.assertIn("reduceMotion", text, name)

    def test_text_is_never_read_as_markup(self) -> None:
        for name, text in sources().items():
            for block in re.split(r"\n\s*Text \{", text)[1:]:
                self.assertIn("textFormat: Text.PlainText", block[:400], name)


class WordsTests(unittest.TestCase):
    def test_every_phrase_exists_and_is_used(self) -> None:
        known = set(json.loads((QML / "i18n" / "en.json").read_text(encoding="utf-8")))
        # The panel in a browser uses the same phrases, and so does the list of settings.
        texts = [p.read_text(encoding="utf-8") for p in (QML / "panel.js", QML / "settings.json", REPO / "doji_linux/web/panel.js")]
        texts += sources().values()
        texts += [p.read_text(encoding="utf-8") for p in (REPO / "mac/Sources").glob("*.swift")]   # and Doji's Mac app
        quoted = [set(re.findall(r'"([a-z]+\.[a-zA-Z]+)"', text)) for text in texts]
        self.assertEqual(known - set().union(*quoted), set(), "phrases nobody uses")
        for text in texts:
            for key in re.findall(r'\btn?\("([^"]+)"', text):
                self.assertIn(key, known)
        for key in quoted[1]:   # everything with a dot in settings.json is a phrase
            self.assertIn(key, known)


if __name__ == "__main__":
    unittest.main()
