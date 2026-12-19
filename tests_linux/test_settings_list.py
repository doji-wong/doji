"""qml/settings.json, the list both control panels show: every row changes a setting Doji really has."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from doji_linux.config import DojiSettings, SettingsStore

GROUPS = json.loads((Path(__file__).resolve().parents[1] / "qml/settings.json").read_text(encoding="utf-8"))
ROWS = [row for group in GROUPS for row in group["rows"]]
# Not settings themselves: two in one, and what the computer can do.
COMBINED = {"voice"}
ABILITIES = {"canTalk", "canSpeak"}


class SettingsListTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "settings.json"

    def saved(self, key: str, value: object) -> object:
        SettingsStore(self.path).update({key: value})
        return asdict(SettingsStore(self.path).get())[key]   # as after a restart

    def test_every_choice_can_be_saved(self) -> None:
        choices = [row for row in ROWS if row["kind"] == "choice" and isinstance(row["options"], list)]
        self.assertGreater(len(choices), 8)
        for row in choices:
            values = [value for value, _ in row["options"]]
            # The other way round too, so that each value has to replace another one.
            for value in values + values[::-1]:
                self.assertEqual(self.saved(row["key"], value), value, row["key"])
            self.assertIn(getattr(DojiSettings(), row["key"]), values, f"{row['key']} starts as something that can't be picked")

    def test_every_switch_and_text_can_be_saved(self) -> None:
        for row in ROWS:
            if row["kind"] == "switch":
                for on in (True, False, True):
                    self.assertIs(self.saved(row["key"], on), on, row["key"])
            elif row["kind"] == "text":
                self.assertEqual(self.saved(row["key"], "something"), "something", row["key"])
            else:
                self.assertIn(row["kind"], ("choice", "languages", "voice", "model"))

    def test_rows_depend_on_what_exists(self) -> None:
        settings = asdict(DojiSettings())
        choices = {row["key"]: [value for value, _ in row["options"]] for row in ROWS if row["kind"] == "choice" and isinstance(row["options"], list)}
        for row in ROWS:
            self.assertIn(row["key"], settings.keys() | COMBINED)
            for key, values in row.get("when", {}).items():
                self.assertIn(key, settings.keys() | ABILITIES, row["key"])
                if key in choices:
                    self.assertLessEqual(set(values), set(choices[key]), row["key"])


if __name__ == "__main__":
    unittest.main()
