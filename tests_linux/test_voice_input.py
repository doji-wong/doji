"""Hold to talk: recording, the pause that ends hands-free talking, the speech process and the web route."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from doji_linux.branding import IS_MAC
from doji_linux.config import SettingsStore
from doji_linux.linux import stt
from doji_linux.linux.stt import PauseFinder, SpeechInput, decibels, language_codes, recorder_command
from doji_linux.server import DojiRuntime
from tests_linux.fake_voice import Heard, recorder, voice, worker
from tests_linux.test_action_log import QuietDesktop

LOUD, QUIET = b"\x00\x28" * 1024, b"\x14\x00" * 1024


class ListeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.heard = Heard()

    def speech(self, **options) -> SpeechInput:
        made = voice(self.heard, **options)
        self.addCleanup(made.close)
        return made

    def test_hold_talk_release(self) -> None:
        speech = self.speech()
        self.assertEqual(speech.start(), (True, "Doji is listening."))
        self.assertGreater(self.heard.wait("level")["level"], 0.8)
        self.assertTrue(speech.listening)
        self.assertTrue(speech.finish())
        words = self.heard.wait("words")
        self.assertEqual((words["text"], words["language"]), ("Open Firefox.", "en+tl"))
        self.assertEqual(self.heard.states(), ["listening", "hearing", "words"])
        self.assertFalse(speech.listening)

    def test_a_tap_listens_until_the_pause(self) -> None:
        speech = self.speech(sound="one sentence")
        speech.press()
        self.assertTrue(speech.release())
        self.assertEqual(self.heard.wait("words")["text"], "Open Firefox.")

    def test_the_next_press_ends_what_a_tap_started(self) -> None:
        speech = self.speech()
        speech.press()
        speech.release()
        self.heard.wait("level")
        speech.press()
        self.assertFalse(speech.release())
        self.heard.wait("words")

    def test_holding_the_key(self) -> None:
        with patch.object(stt, "TAP_SECONDS", 0.05):
            speech = self.speech()
            speech.press()
            self.heard.wait("level")
            time.sleep(0.06)
            speech.release()
            self.assertEqual(self.heard.wait("words", seconds=1.5)["text"], "Open Firefox.")

    def test_a_short_word_that_arrives_late(self) -> None:
        speech = self.speech(sound="late")  # a Bluetooth microphone: nothing yet when the key is let go
        speech.start()
        self.heard.wait("level")
        speech.finish()
        self.heard.wait("words")
        self.assertTrue(any(event.get("level", 0) > 0.8 for event in self.heard.events))

    def test_a_release_that_overtakes_its_press(self) -> None:
        speech = self.speech(sound="one sentence")
        self.assertFalse(speech.release())
        speech.press()  # nobody will let this key go, so the pause has to end it
        self.heard.wait("words")

    def test_holding_the_key_through_a_pause_keeps_listening(self) -> None:
        speech = self.speech(sound="one sentence")
        speech.start()
        with self.assertRaises(AssertionError):
            self.heard.wait("hearing", seconds=0.5)  # four seconds of sound in this recording
        speech.finish()
        self.heard.wait("words")

    def test_the_words_are_worked_out_during_the_pause(self) -> None:
        speech = self.speech(sound="one sentence", text="{times} times")
        speech.start(hands_free=True)
        self.assertEqual(self.heard.wait("words")["text"], "2 times")  # in the pause and at the end
        self.assertEqual(self.heard.states(), ["listening", "hearing", "words"])

    def test_escape_throws_the_recording_away(self) -> None:
        speech = self.speech()
        speech.start()
        self.heard.wait("level")
        self.assertTrue(speech.cancel())
        self.assertFalse(speech.cancel())
        self.assertEqual(self.heard.states(), ["listening", "cancelled"])

    def test_escape_while_the_words_are_worked_out(self) -> None:
        speech = self.speech(model="slow")
        speech.start()
        self.heard.wait("level")
        speech.finish()
        self.heard.wait("hearing")
        speech.cancel()
        with self.assertRaises(AssertionError):
            self.heard.wait("words", "nothing", "failed", seconds=0.6)

    def test_pressing_twice_records_once(self) -> None:
        speech = self.speech()
        speech.start()
        self.assertEqual(speech.start(), (True, "Doji is listening already."))
        self.heard.wait("level")
        speech.cancel()
        self.assertEqual(self.heard.states().count("listening"), 1)

    def test_it_ends_after_a_minute(self) -> None:
        speech = self.speech(max_seconds=0.5)
        speech.start()
        self.heard.wait("words")

    def test_doji_stops_talking_first(self) -> None:
        speech, said = self.speech(), []
        speech.connect(self.heard, before=lambda: said.append(list(self.heard.events)))
        speech.start()
        self.heard.wait("level")
        self.assertEqual(said, [[]])  # before anything was recorded

    def test_what_went_wrong_is_said_plainly(self) -> None:
        with patch.object(stt, "FIRST_SOUND_SECONDS", 0.2):
            for sound, text, words in (("muted", "ignored", stt.MUTED), ("none", "ignored", stt.NO_MICROPHONE), ("gone", "ignored", stt.NO_MICROPHONE)):
                with self.subTest(sound):
                    heard = self.heard = Heard()
                    speech = self.speech(sound=sound, text=text)
                    speech.start()
                    if sound == "muted":
                        heard.wait("level")
                        speech.finish()
                    self.assertEqual(heard.wait("failed", "words")["text"], words)
                    self.assertFalse(speech.listening)

    def test_no_words_is_no_error(self) -> None:
        speech = self.speech(text="")
        speech.start()
        self.heard.wait("level")
        speech.finish()
        self.assertEqual(self.heard.wait("nothing", "failed")["text"], stt.NOTHING_HEARD)

    def test_a_broken_speech_process(self) -> None:
        for model in ("crashes", "fails", "stuck"):
            with self.subTest(model):
                heard = self.heard = Heard()
                speech = self.speech(model=model, answer_seconds=0.5)
                speech.start()
                heard.wait("level")
                speech.finish()
                self.assertEqual(heard.wait("failed", "words")["text"], stt.NO_WORDS)
                speech._worker_command = worker()  # the next press starts a new one
                heard.events.clear()
                speech._worker.close()
                speech.start()
                heard.wait("level")
                speech.finish()
                self.assertEqual(heard.wait("failed", "words")["text"], "Open Firefox.")


class SetupTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def install(self) -> None:
        python = self.dir / "venv" / "bin" / "python3"
        python.parent.mkdir(parents=True)
        python.write_text("#!/bin/sh\n")
        python.chmod(0o755)
        (self.dir / "models").mkdir()
        for name in ("model.gguf", "vad.gguf"):
            (self.dir / "models" / name).write_bytes(b"x")
        (self.dir / "speech.json").write_text(json.dumps({"model": "model.gguf", "vad": "vad.gguf", "languages": ["en", "fil"]}))

    def test_before_the_setup_it_says_what_to_run(self) -> None:
        speech = SpeechInput(runtime_dir=self.dir, recorder=recorder("talking"))
        self.assertEqual(speech.start(), (False, stt.NOT_SET_UP))
        if not IS_MAC:  # there its app does it
            self.assertTrue(stt.NOT_SET_UP.endswith("/script/setup_speech.sh"))
        self.assertFalse(speech.status()["ready"])

    def test_after_the_setup(self) -> None:
        self.install()
        speech = SpeechInput(runtime_dir=self.dir, recorder=recorder("talking"))
        status = speech.status()
        self.assertTrue(status["ready"])
        self.assertIsNone(status["setupHint"])
        self.assertEqual((status["model"], status["languages"]), ("model.gguf", ["en", "tl"]))
        self.assertEqual(speech._command()[1:2] + speech._command()[3:], ["-I", str(self.dir / "models" / "model.gguf"), str(self.dir / "models" / "vad.gguf")])
        speech.connect(Heard(), languages=lambda: ["ja"])  # the user's own setting goes first
        self.assertEqual(speech.languages(), ["ja"])

    def test_without_a_recorder(self) -> None:
        self.install()
        speech = SpeechInput(runtime_dir=self.dir, recorder=lambda: None)
        self.assertEqual(speech.start(), (False, stt.NO_RECORDER))

    def test_recorders_in_order(self) -> None:
        for present, first in (({"pw-record", "arecord"}, "pw-record"), ({"pw-record", "stdbuf"}, "stdbuf"), ({"parecord"}, "parecord"), ({"arecord"}, "arecord"), (set(), None)):
            with self.subTest(first), patch.object(stt.shutil, "which", lambda name: name if name in present else None):
                command = recorder_command()
                self.assertEqual(command[0] if command else None, first)

    def test_languages(self) -> None:
        self.assertEqual(language_codes("en, fil-PH"), ["en", "tl"])
        self.assertEqual(language_codes(["en_US.UTF-8", "xx", "en", 5]), ["en"])
        self.assertEqual(language_codes(None), [])
        self.assertEqual(len(language_codes("en tl ja ko fr de")), stt.MAX_LANGUAGES)

    def test_the_setting(self) -> None:
        path = self.dir / "settings.json"
        store = SettingsStore(path=path)
        self.assertEqual(store.get().voiceLanguages, [])
        self.assertEqual(store.update({"voiceLanguages": ["fil", "nonsense", "en"]}).voiceLanguages, ["tl", "en"])
        self.assertEqual(SettingsStore(path=path).get().voiceLanguages, ["tl", "en"])
        path.write_text(json.dumps({"voiceLanguages": "xx"}))
        self.assertEqual(SettingsStore(path=path).get().voiceLanguages, [])


class PauseTests(unittest.TestCase):
    STEP = stt.CHUNK_SECONDS

    def ends_at(self, *parts: tuple[float, float]) -> float | None:
        """Feed (level, seconds) parts; the second at which listening ended, or None."""
        finder, at = PauseFinder(), 0.0
        for level, seconds in parts:
            for _ in range(round(seconds / self.STEP)):
                at += self.STEP
                if finder.ended(level, self.STEP):
                    return at
        return None

    def test_a_sentence_then_a_pause(self) -> None:
        self.assertAlmostEqual(self.ends_at((-60, 0.5), (-25, 2.0), (-60, 5.0)) or 0, 4.0, delta=0.15)

    def test_a_breath_is_no_end(self) -> None:
        self.assertIsNone(self.ends_at((-60, 0.5), (-25, 1.0), (-60, 1.0), (-25, 1.0), (-60, 1.0)))

    def test_a_noisy_room(self) -> None:
        self.assertAlmostEqual(self.ends_at((-35, 0.5), (-18, 2.0), (-35, 5.0)) or 0, 4.0, delta=0.15)

    def test_nobody_talks(self) -> None:
        self.assertAlmostEqual(self.ends_at((-60, 20.0)) or 0, PauseFinder.NOBODY_SECONDS, delta=0.1)

    def test_a_click_of_the_key_is_no_speech(self) -> None:
        self.assertAlmostEqual(self.ends_at((-20, 0.1), (-60, 20.0)) or 0, PauseFinder.NOBODY_SECONDS, delta=0.1)

    def test_loudness(self) -> None:
        self.assertEqual(decibels(bytes(2048)), -100.0)
        self.assertGreater(decibels(LOUD), -12)
        self.assertLess(decibels(QUIET), -60)


# Stands in for the speech library, so the worker's own decisions can be tested.
_LIBRARY = '''
import os
class Part:
    def __init__(self, a, b): self.start_sample, self.end_sample = a, b
class Got:
    def __init__(self, **kw): self.__dict__.update(kw)
class Session:
    runs = 0
    def run(self, samples, language=None, timestamps=None, prompt=None):
        Session.runs += 1
        return Got(text=f"{language} {len(samples)} {'hint' if prompt else 'plain'}", language=f"run {Session.runs}" if language == "en" else language or os.environ.get("DETECTS", "kk"))
class Vad:
    def run(self, samples):
        loud = [i for i, value in enumerate(samples) if abs(value) > 0.1]
        return Got(segments=[Part(loud[0], loud[-1] + 1)] if loud else [])
class Model:
    def __init__(self, path, backend="auto"):
        if backend == "auto" and os.environ.get("NO_CARD"): raise RuntimeError("out of memory")
        self.backend, self.device = backend, None
    def session(self, n_threads=1): return Session()
    def vad_session(self): return Vad()
'''


class WorkerTests(unittest.TestCase):
    """stt_worker.py with a stand-in for the speech library."""

    def test_the_same_speech_is_written_down_once(self) -> None:
        talk, more = bytes(32000) + LOUD * 10, bytes(16000) + LOUD * 5
        heard = lambda number, sound: ({"cmd": "hear", "recording": number, "languages": ["en"]}, sound)
        answers = self.ask([heard(1, talk + bytes(14400)), heard(1, talk + bytes(48000)), heard(1, talk + more), heard(2, talk + more), heard(2, talk + bytes(48000))])
        runs = [answer["language"] for answer in answers]
        self.assertEqual(runs, ["run 2", "run 2", "run 3", "run 4", "run 5"])  # the first run only warms up

    def ask(self, requests: list[tuple[dict, bytes]], **env: str) -> list[dict]:
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "transcribe_cpp.py").write_text(_LIBRARY)
            sent = b"".join(json.dumps({"id": i, **request, "bytes": len(sound)}).encode() + b"\n" + sound for i, (request, sound) in enumerate(requests))
            done = subprocess.run(
                [sys.executable, str(stt._WORKER_SCRIPT), "model", "vad"], input=sent, capture_output=True, timeout=10,
                env={**os.environ, "PYTHONPATH": folder, "PYTHONDONTWRITEBYTECODE": "1", **env},
            )
        self.assertEqual(done.returncode, 0, done.stderr.decode())
        return [json.loads(line) for line in done.stdout.splitlines()]

    def hear(self, languages: list[str], sound: bytes = LOUD * 20, **env: str) -> dict:
        return self.ask([({"cmd": "hear", "languages": languages}, sound)], **env)[0]

    def test_filipino_and_english_together(self) -> None:
        self.assertEqual(self.hear(["en", "tl"])["text"], "tl 20480 hint")

    def test_one_language_is_not_guessed(self) -> None:
        self.assertEqual(self.hear(["de"])["text"], "de 20480 plain")

    def test_a_language_the_user_does_not_speak_is_heard_again(self) -> None:
        self.assertEqual(self.hear(["en", "fr"], DETECTS="kk")["text"], "fr 20480 plain")
        self.assertEqual(self.hear(["en", "fr"], DETECTS="en")["text"], "None 20480 plain")
        self.assertEqual(self.hear([], DETECTS="kk")["text"], "None 20480 plain")

    def test_only_the_speech_is_looked_at(self) -> None:
        # a second of quiet, 0.64 s of speech, a second of quiet: 0.3 s are kept on both sides
        sound = bytes(32000) + LOUD * 10 + bytes(32000)
        self.assertEqual(self.hear(["en"], sound)["text"], f"en {10240 + 2 * 4800} plain")

    def test_silence_is_no_words(self) -> None:
        answer = self.hear(["en"], bytes(64000))
        self.assertEqual((answer["ok"], answer["text"]), (True, ""))

    def test_without_a_working_graphics_card(self) -> None:
        answer = self.ask([({"cmd": "load"}, b"")], NO_CARD="1")[0]
        self.assertEqual((answer["ok"], answer["device"]), (True, "cpu"))


class RouteTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.heard = Heard()
        self.runtime = DojiRuntime(
            settings_store=SettingsStore(path=folder / "settings.json"), desktop_service=QuietDesktop(), manifest_path=folder / "manifest.json",
            speech_input=SpeechInput(recorder=recorder("talking"), worker_command=worker(text="Yes, send it."), runtime_dir=folder),
        )
        self.base = self.runtime.start(write_manifest=False)
        self.addCleanup(self.runtime.stop)
        emit = self.runtime.cursor_hub.emit
        self.runtime.cursor_hub.emit = lambda kind, cursor_id="doji", **fields: (self.heard(kind, **fields), emit(kind, cursor_id, **fields))[1]
        self.shell = self.runtime.cursor_hub.subscribe(shell_loaded=1.0)

    def post(self, path: str, body: dict) -> dict:
        request = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **self.runtime.auth_headers})
        with urllib.request.urlopen(request, timeout=5) as reply:
            return json.load(reply)

    def say(self) -> dict:
        self.heard.events.clear()
        self.assertTrue(self.post("/v1/voice/listen", {"action": "press"})["listening"])
        self.heard.wait("level")
        self.assertTrue(self.post("/v1/voice/listen", {"action": "finish"})["ok"])
        return self.heard.wait("words")

    def test_words_without_a_question_are_a_request(self) -> None:
        words = self.say()
        self.assertEqual((words["text"], words["means"]), ("Yes, send it.", ""))

    def test_a_spoken_yes_answers_the_open_question(self) -> None:
        gate, answers = self.runtime.agent.gate, []
        asking = threading.Thread(target=lambda: answers.append(gate.ask("Send this to Ana?", yes="Send")))
        asking.start()
        self.addCleanup(asking.join, 5)
        self.addCleanup(gate.stop)
        for _ in range(200):
            if gate.question is not None:
                break
            threading.Event().wait(0.01)
        self.assertEqual(self.say()["means"], "yes")
        self.assertEqual(answers, [])  # the shell sends the answer, so the card goes with it

    def test_stop_and_go_on(self) -> None:
        agent = self.runtime.agent
        with agent.gate.run("Book a table", can_look=True):  # an agent, which pauses at once
            self.assertEqual(agent.meaning_of("Stop."), "stop")
            self.assertEqual(agent.meaning_of("Stop the music."), "")
            agent.pause()
            self.assertEqual(agent.meaning_of("Okay, ituloy mo na."), "")
            self.assertEqual(agent.meaning_of("Ituloy mo na."), "resume")
            self.assertEqual(agent.run({"prompt": "continue"})["summary"], "Carrying on.")
            self.assertFalse(agent.gate.paused)
            self.assertEqual(agent.run({"prompt": "stop"})["status"], "stopped")
        self.assertEqual(agent.meaning_of("Stop."), "")

    def test_actions(self) -> None:
        self.assertFalse(self.post("/v1/voice/listen", {"action": "finish"})["ok"])
        with self.assertRaises(urllib.error.HTTPError):
            self.post("/v1/voice/listen", {"action": "record forever"})
        self.assertTrue(self.post("/v1/voice/listen", {"action": "handsFree"})["ok"])
        self.assertTrue(self.post("/v1/voice/listen", {"action": "cancel"})["ok"])

    def test_the_stop_hotkey_also_ends_listening(self) -> None:
        self.post("/v1/voice/listen", {"action": "press"})
        stopped = self.post("/v1/agent/cancel", {})
        self.assertEqual((stopped["cancelled"], stopped["summary"]), (True, "Stopped."))
        self.assertIn("cancelled", self.heard.states())

    def test_never_records_unseen(self) -> None:
        self.runtime.cursor_hub.unsubscribe(self.shell)
        answer = self.post("/v1/voice/listen", {"action": "press"})
        self.assertFalse(answer["ok"])
        self.assertFalse(answer["listening"])
        self.assertIn("can't show that it is listening", answer["summary"])

    def test_settings_show_whether_talking_is_ready(self) -> None:
        payload = self.post("/v1/agent/settings", {"voiceLanguages": ["en", "fil"]})
        self.assertEqual(payload["voiceLanguages"], ["en", "tl"])
        self.assertTrue(payload["sttStatus"]["ready"])
        self.assertEqual(payload["sttStatus"]["languages"], ["en", "tl"])


if __name__ == "__main__":
    unittest.main()
