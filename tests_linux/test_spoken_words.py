"""What people say to Doji: whole sentences, Filipino and English mixed, and a plain yes, no or stop."""

from __future__ import annotations

import unittest

from doji_linux.agent.classifier import classify_tier, wants_screen
from doji_linux.agent.filipino import in_english
from doji_linux.agent.heuristic_planner import command_to_replayable_action, parse_compound_commands, parse_single_command
from doji_linux.agent.yes_no import says_stop, yes_or_no


def instant(prompt: str) -> list[tuple[str, dict]]:
    """The built-in commands a sentence turns into; none when an agent has to do it."""
    single = parse_single_command(prompt)
    commands = [single] if single is not None else parse_compound_commands(prompt) or []
    actions = [command_to_replayable_action(command) for command in commands]
    return [(action["tool"], action["args"]) for action in actions if action]


class SpokenEnglishTests(unittest.TestCase):
    def test_a_sentence_works_like_a_typed_command(self) -> None:
        for spoken, typed in {
            "Open Firefox.": "open firefox",
            "Hey Doji, open the calculator, please.": "open calculator",
            "Doji, open Obsidian.": "open obsidian",
            "Open the Obsidian app.": "open obsidian",
            "Switch to Workspace 3.": "workspace 3",
            "Twitch to workspace three.": "workspace 3",
            "Go to workspace number four.": "workspace 4",
            "Go to the second workspace.": "workspace 2",
            "Close the calculator.": "close calculator",
            "Next song.": "next song",
            "Mute!": "mute",
        }.items():
            with self.subTest(spoken):
                said, wanted = instant(spoken), instant(typed)
                self.assertTrue(wanted)
                self.assertEqual([tool for tool, _ in said], [tool for tool, _ in wanted])
                self.assertEqual(str(said).lower(), str(wanted).lower())

    def test_the_volume_to_a_number(self) -> None:
        for spoken, level in {"Turn the volume down to 20%.": 20, "Set the volume to 30 percent.": 30, "Lower the volume to 15.": 15, "Volume 40": 40}.items():
            with self.subTest(spoken):
                self.assertEqual(instant(spoken), [("volume_control", {"action": "set", "amount": level})])
        self.assertEqual(instant("Volume up 10."), [("volume_control", {"action": "up", "amount": 10})])

    def test_the_window_stays_the_window(self) -> None:
        self.assertEqual(instant("Close the window.")[0][1]["window"], "the window")
        self.assertEqual(instant("Close this window.")[0][1]["window"], "this window")

    def test_a_request_to_reply_is_not_a_question(self) -> None:
        self.assertEqual(classify_tier("Reply to Ana that I'll be ten minutes late."), "quick")
        self.assertEqual(classify_tier("What does this error mean?"), "answer")


class FilipinoTests(unittest.TestCase):
    def test_filipino_and_mixed_commands_are_instant_too(self) -> None:
        for said, english in {
            "Buksan mo ang Firefox.": "open Firefox",
            "Pakibuksan nga ang calculator.": "open calculator",
            "I-open mo ang Obsidian": "open Obsidian",
            "Pwede mo bang buksan ang Firefox?": "open Firefox",
            "Hey Doji, pakibuksan ang terminal.": "open terminal",
            "Isara mo ang window na ito.": "close this window",
            "Isara mo itong window": "close this window",
            "Lumipat ka sa workspace tatlo.": "switch to workspace 3",
            "Punta ka sa pangalawang workspace": "go to workspace 2",
            "Ilipat mo ito sa workspace 2.": "move this to workspace 2",
            "I-search mo ang weather sa Manila.": "search for weather sa Manila",
            "I-search mo sa YouTube ang Taylor Swift.": "search YouTube for Taylor Swift",
            "Hanapin mo ang lo-fi beats sa YouTube.": "search YouTube for lo-fi beats",
            "Magpatugtog ka ng Ben&Ben sa YouTube": "play Ben&Ben on YouTube",
            "Magpatugtog ka ng music.": "play music",
            "I-pause mo ang music.": "pause music",
            "Ihinto mo ang kanta.": "stop music",
            "I-next mo.": "next song",
            "Lakasan mo ang volume.": "volume up",
            "Hinaan mo nga yung tunog.": "volume down",
            "Hinaan mo ang volume sa 20%.": "volume to 20",
            "I-mute mo.": "mute",
            "I-lock mo ang screen.": "lock screen",
            "Mag-scroll ka pababa.": "scroll down",
            "Buksan mo ang Firefox at i-search ang weather.": "open Firefox and search for weather",
            "Buksan mo ang Firefox tapos i-maximize mo.": "open Firefox and maximize",
        }.items():
            with self.subTest(said):
                self.assertEqual(in_english(said), english)
                self.assertTrue(instant(said))
                self.assertEqual(instant(said), instant(english))

    def test_english_and_names_are_left_alone(self) -> None:
        for said in (
            "Open Firefox and search for the weather in Manila.", "Look at the screen and tell me what's open.", "Meet me at the cafe at 5",
            "Play Ang Huling El Bimbo on YouTube", "Search for ang probinsyano", "What does magbukas mean?", "I play guitar",
            "Bukas may meeting ako", "Bumili ako ng sapatos", "Punta tayo sa mall", "",
        ):
            with self.subTest(said):
                self.assertEqual(in_english(said), said)

    def test_reading_it_twice_changes_nothing(self) -> None:
        once = in_english("Buksan mo ang Firefox at i-search mo ang weather sa Manila.")
        self.assertEqual(in_english(once), once)

    def test_the_rest_goes_to_the_right_engine(self) -> None:
        for said, (tier, screen) in {
            "Mag-send ka ng email kay Ana na male-late ako.": ("quick", True),
            "I-click mo ang Save button.": ("quick", True),
            "Pakibasa ang huling message ni Mark sa Messenger.": ("quick", True),
            "Ano ang nasa screen ko?": ("quick", True),
            "Ano ang capital ng Australia?": ("answer", True),
            "Gumawa ka ng folder na Resibo at ilagay mo doon ang mga PDF.": ("task", False),
            "Burahin mo ang mga lumang screenshot sa Downloads.": ("quick", False),
            "Hanapin mo ang file na budget.": ("quick", False),
            "Tandaan mo na ayoko ng dark mode.": ("quick", False),
        }.items():
            with self.subTest(said):
                self.assertFalse(instant(said))
                self.assertEqual((classify_tier(said), wants_screen(said, classify_tier(said))), (tier, screen))


class YesNoStopTests(unittest.TestCase):
    def test_plain_answers(self) -> None:
        for said, button, answer in (
            ("Yes.", "", True), ("Yes, send it.", "Send", True), ("Send it.", "Send", True), ("Okay, go ahead.", "Send", True), ("Yes please", "Yes", True),
            ("Oo.", "Send", True), ("Sige, ipadala mo na.", "Send", True), ("Oo, i-send mo na.", "Send", True), ("Sige po", "Delete", True),
            ("Burahin mo na", "Delete", True), ("Run it", "Run", True), ("Oo, itadala mo na.", "Send", True),  # one letter heard wrong
            ("No.", "Send", False), ("No, cancel.", "Send", False), ("Don't send it", "Send", False), ("Wait, not yet", "Send", False),
            ("Huwag muna.", "Send", False), ("Uwag, kanselahin mo.", "Send", False), ("Hindi.", "Send", False), ("Never mind", "Run", False),
        ):
            with self.subTest(said=said, button=button):
                self.assertIs(yes_or_no(said, button), answer)

    def test_anything_else_is_no_answer(self) -> None:
        for said, button in (
            ("Yes, but change the name to Anna", "Send"), ("Send it to Mark instead", "Send"), ("Delete it", "Send"), ("Itadala mo na.", "Send"),
            ("Oo, palitan mo muna", "Send"), ("Oo, burahin mo na", "Send"),
            ("Open Firefox", "Run"), ("Yesterday's report", "Send"), ("Okay, what does it cost?", "Buy"), ("", "Send"), ("please", "Send"),
        ):
            with self.subTest(said=said, button=button):
                self.assertIsNone(yes_or_no(said, button))

    def test_stop(self) -> None:
        for said in ("Stop.", "Top.", "Stop it!", "Doji, stop.", "Cancel that", "Itigil mo na.", "Tama na.", "Never mind."):
            with self.subTest(said):
                self.assertTrue(says_stop(said))
        for said in ("Stop the music", "Cancel my subscription", "No", "Don't stop"):
            with self.subTest(said):
                self.assertFalse(says_stop(said))


if __name__ == "__main__":
    unittest.main()
