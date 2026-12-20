"""What Doji learns by itself: only steps that are right the next time too, whatever is on the screen then."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from doji_linux.agent.skill_memory import SkillMemory, right_every_time


def step(tool: str, **args: Any) -> dict[str, Any]:
    return {"tool": tool, "ok": True, "args": args}


LOOK = step("get_window_state", window="hypr:foot:1:a")


class LearningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "skills.json"
        self.memory = SkillMemory(path=self.path)

    def learn(self, request: str, *steps: dict[str, Any], said: str = "Done.") -> Any:
        return self.memory.learn(request, list(steps), summary=said)

    def test_what_the_request_says_itself_is_learned(self) -> None:
        for request, one in (
            ("find me a website for UI components", step("open_url", url="https://ui.shadcn.com")),
            ("play some lofi on youtube", step("play_youtube", query="lofi")),
            ("bring the orca here", step("fetch_window", window="hypr:orca-ide:82240:1800000d")),
            ("put edge on workspace 4", step("move_to_workspace", window="hypr:microsoft-edge:18121:18000007", workspace=4)),
            ("get rid of the terminal", step("close_window", window="foot")),
            ("isara ang terminal na yan", step("close_window", window="com.mitchellh.ghostty")),
            ("take the whole screen", step("toggle_fullscreen", window="")),
            ("increase the volume a bit enough", step("volume_control", action="up", amount=15)),
        ):
            with self.subTest(request):
                self.assertIsNotNone(self.learn(request, LOOK, one))
                self.assertIsNotNone(self.memory.match(request))

    def test_a_window_is_remembered_by_its_app(self) -> None:
        skill = self.learn("bring the orca here", step("fetch_window", window="hypr:orca-ide:82240:1800000d"))
        self.assertEqual(skill.actions, [{"tool": "fetch_window", "args": {"window": "orca-ide"}}])

    def test_keys_typing_and_scrolling_are_not(self) -> None:
        """They go to the window in front, which may be another one the next time."""
        for request, *steps in (
            ("add buy milk to the end of my note and save it", step("press_key", window="", key="ctrl+End"),
             step("type_text", window="", text="buy milk"), step("press_key", window="", key="ctrl+s")),
            ("open the calculator and work on 128 x 46", step("open_app", app="Calculator"), step("type_text", window="", text="128*46", submit=True)),
            ("close the youtube tab", step("press_key", window="", key="ctrl+w")),
            ("go down to the prices", step("scroll", window="", direction="down", pages=3)),
            ("save my work in the terminal", step("type_in_terminal", text="git commit -am 'Fix a typo'", submit=True)),
        ):
            with self.subTest(request):
                self.assertIsNone(self.learn(request, *steps))
                self.assertIsNone(self.memory.match(request))

    def test_a_window_or_workspace_that_was_only_meant_that_time_is_not(self) -> None:
        self.assertIsNone(self.learn("close file", step("close_window", window="hypr:folio:294642:18000016")))
        self.assertIsNone(self.learn("drag the edge here", step("move_to_workspace", window="hypr:microsoft-edge:1:a", workspace=12)))
        self.assertIsNone(self.learn("go to my mail", step("switch_workspace", workspace="5")))

    def test_a_request_for_an_answer_is_not(self) -> None:
        """Repeating the steps would open the page and say nothing."""
        page = step("open_url", url="https://example.com")
        for request in (
            "can you scrape google maps? list me a dental clinic near quezon city",
            "what is the weather in Manila",
            "magkano ang dolyar ngayon",
            "look up the library and tell me when it opens",
        ):
            with self.subTest(request):
                self.assertIsNone(self.learn(request, page))
        self.assertIsNone(self.learn("find the cheapest flight to Cebu", page, said="Northern Star is the cheapest at ₱2,460."))
        self.assertIsNotNone(self.learn("find flights to Cebu on 14 January", page, said="Opened the flights to Cebu on 14 January."))

    def test_two_blanks_need_a_word_between_them(self) -> None:
        self.learn("find in youtube pbb collab", step("search_site", site="youtube", query="pbb collab"))
        self.learn("search the shop shopee for shoes", step("search_site", site="shopee", query="shoes"))
        self.assertIsNotNone(self.memory.match("find in youtube pbb collab"))
        self.assertIsNone(self.memory.match("find in my documents the invoice"))
        self.assertEqual(self.memory.match("search the shop lazada for a lamp").actions[0]["args"], {"site": "lazada", "query": "a lamp"})

    def test_numbers_about_sound_are_no_answer(self) -> None:
        self.assertIsNotNone(self.learn("increase the volume a bit enough", step("volume_control", action="up", amount=15), said="The volume is at 60% now."))

    def test_a_step_that_needed_a_yes_is_not(self) -> None:
        self.assertIsNone(self.learn("close the spotify window", {**step("close_window", window="spotify"), "asked": True}))
        self.assertIsNotNone(self.learn("close the spotify window", step("close_window", window="spotify")))

    def test_transient_wait_does_not_block_learning_but_bare_wait_is_not_learned(self) -> None:
        skill = self.learn(
            "open spotify and play music",
            step("open_app", app="Spotify"),
            step("wait", seconds=1.0),
            step("music_control", action="play"),
        )
        self.assertIsNotNone(skill)
        assert skill is not None
        self.assertEqual(
            skill.actions,
            [{"tool": "open_app", "args": {"app": "Spotify"}}, {"tool": "music_control", "args": {"action": "play"}}],
        )
        self.assertIsNotNone(self.memory.match("open spotify and play music"))
        self.assertIsNone(self.learn("wait 3 seconds", step("wait", seconds=3.0)))

    def test_multi_clause_back_reference_pronoun_is_learned_when_app_is_named(self) -> None:
        skill = self.learn(
            "open calendar and maximize it",
            step("open_app", app="Calendar"),
            step("toggle_fullscreen", window="Calendar"),
        )
        self.assertIsNotNone(skill)
        assert skill is not None
        matched = self.memory.match("open calendar and maximize it")
        self.assertIsNotNone(matched)
        # Generalized template also replays for another app with zero LLM calls.
        tpl = self.memory.match("open slack and maximize it")
        self.assertIsNotNone(tpl)
        assert tpl is not None
        self.assertEqual(
            tpl.actions,
            [{"tool": "open_app", "args": {"app": "slack"}}, {"tool": "toggle_fullscreen", "args": {"window": "slack"}}],
        )
        # Bare pronoun prompts without an explicit app name stay blocked.
        self.assertIsNone(self.learn("open it", step("open_app", app="Calendar")))
        self.assertIsNone(self.learn("open it and maximize it", step("open_app", app="Calendar"), step("toggle_fullscreen", window="Calendar")))
        self.assertIsNone(self.learn("maximize it", step("toggle_fullscreen", window="Calendar")))
        self.assertIsNone(self.learn("close it", step("close_window", window="Calendar")))


class OlderSkillsTests(unittest.TestCase):
    """Skills from before these rules stay in the list, but only run when the user wants them to."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "skills.json"

    def stored(self, request: str, *steps: dict[str, Any], pinned: bool = False) -> SkillMemory:
        old = {"id": "s1", "promptKey": request, "examplePrompt": request, "pinned": pinned, "actions": [{"tool": s["tool"], "args": s["args"]} for s in steps]}
        self.path.write_text(json.dumps([old]), encoding="utf-8")
        return SkillMemory(path=self.path)

    def test_kept_but_not_used_until_pinned(self) -> None:
        memory = self.stored("close file", step("close_window", window="hypr:folio:294642:18000016"))
        self.assertEqual(len(memory.list_skills()), 1)
        self.assertIsNone(memory.match("close file"))
        memory.update("s1", pinned=True)
        self.assertEqual(memory.match("close file").actions, [{"tool": "close_window", "args": {"window": "folio"}}])

    def test_a_good_one_works_again_after_its_window_was_closed(self) -> None:
        memory = self.stored("bring the orca here", step("fetch_window", window="hypr:orca-ide:82240:1800000d"))
        self.assertEqual(memory.match("bring the orca here").actions[0]["args"]["window"], "orca-ide")

    def test_the_users_own_may_press_keys(self) -> None:
        self.assertIsNotNone(self.stored("new note", step("press_key", window="obsidian", key="ctrl+n"), pinned=True).match("new note"))

    def test_changing_the_steps_makes_it_the_users(self) -> None:
        memory = self.stored("open the docs", step("open_url", url="https://docs.example.com"))
        self.assertFalse(memory.update("s1", trigger="open the manual").pinned)
        changed = memory.update("s1", actions=[{"tool": "open_app", "args": {"app": "firefox"}}, {"tool": "press_key", "args": {"window": "firefox", "key": "ctrl+t"}}])
        self.assertTrue(changed.pinned)
        self.assertIsNotNone(memory.match("open the manual"))

    def test_an_imported_one_with_keys_is_used(self) -> None:
        memory = SkillMemory(path=self.path)
        memory.add_imported("new note", [{"tool": "press_key", "args": {"window": "obsidian", "key": "ctrl+n"}}], pinned=False, replace=False)
        memory.add_imported("my mail", [{"tool": "open_url", "args": {"url": "https://mail.example.com"}}], pinned=False, replace=False)
        self.assertIsNotNone(memory.match("new note"))
        self.assertEqual([s["pinned"] for s in memory.list_skills()], [False, True])


class RightEveryTimeTests(unittest.TestCase):
    def test_numbers_said_as_words(self) -> None:
        self.assertTrue(right_every_time("put spotify on workspace two", [{"tool": "move_to_workspace", "args": {"window": "spotify", "workspace": 2}}]))

    def test_an_app_by_any_of_its_names(self) -> None:
        for said, window in (("the file manager files", "org.gnome.Nautilus"), ("my browser", "firefox"), ("google chrome", "google-chrome"), ("visual studio code", "code")):
            with self.subTest(said):
                self.assertTrue(right_every_time(f"bring {said} here", [{"tool": "fetch_window", "args": {"window": window}}]))
        self.assertFalse(right_every_time("bring the org chart here", [{"tool": "fetch_window", "args": {"window": "org.gnome.Nautilus"}}]))
