"""Unit tests for Doji Linux voice dictation, text normalization, interruption, and HTTP voice routes."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from doji_linux.config import DojiSettings, SettingsStore
from doji_linux.cursor_hub import CursorHub
from doji_linux.linux.tts import SpeechOutput, normalize_for_speech
from doji_linux.server import DojiRuntime


class _RecordingSpeech:
    """Fake SpeechOutput recording all speak() calls."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.stopped = 0

    def speak(
        self,
        text: str,
        *,
        engine: str = "auto",
        voice: str = "auto",
        speed: float = 1.0,
        is_action: bool = False,
    ) -> bool:
        self.calls.append(
            {
                "text": text,
                "engine": engine,
                "voice": voice,
                "speed": speed,
                "is_action": is_action,
            }
        )
        return True

    def stop(self) -> None:
        self.stopped += 1


class TestNormalizeForSpeech(unittest.TestCase):
    def test_action_normalization_strips_step_prefix_and_ellipses(self) -> None:
        self.assertEqual(normalize_for_speech("Step 1: Opening YouTube...", is_action=True), "Opening YouTube")
        self.assertEqual(normalize_for_speech("Step 12: Reading screen…", is_action=True), "Reading screen")
        self.assertEqual(normalize_for_speech("Clicking...", is_action=True), "Clicking")

    def test_action_normalization_skips_thinking_spinner(self) -> None:
        self.assertEqual(normalize_for_speech("Thinking...", is_action=True), "")
        self.assertEqual(normalize_for_speech("Thinking (agy warm)...", is_action=True), "")
        self.assertEqual(normalize_for_speech("Thinking (claude)...", is_action=True), "")

    def test_summary_normalization_strips_markdown_code_and_urls(self) -> None:
        raw = "Opened **YouTube** at [YouTube](https://youtube.com) — see https://example.com\n```bash\necho hi\n```\n- Ready!"
        cleaned = normalize_for_speech(raw, is_action=False)
        self.assertNotIn("```", cleaned)
        self.assertNotIn("https://", cleaned)
        self.assertNotIn("**", cleaned)
        self.assertIn("Opened YouTube at YouTube", cleaned)
        self.assertIn("Ready!", cleaned)

    def test_summary_normalization_caps_long_text_at_sentence(self) -> None:
        long_text = ("This is a complete sentence. " * 30).strip()
        cleaned = normalize_for_speech(long_text, is_action=False)
        self.assertLessEqual(len(cleaned), 600)
        self.assertTrue(cleaned.endswith("."))


class TestVoiceSettingsSync(unittest.TestCase):
    def test_voice_mode_and_legacy_toggle_stay_in_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(path=Path(tmp) / "settings.json")
            self.assertEqual(store.get().voiceMode, "off")
            self.assertFalse(store.get().voiceOutputEnabled)

            # Enabling legacy toggle promotes voiceMode to "actions"
            s = store.update({"voiceOutputEnabled": True})
            self.assertEqual(s.voiceMode, "actions")
            self.assertTrue(s.voiceOutputEnabled)

            # Switching to summaries keeps voiceOutputEnabled True
            s = store.update({"voiceMode": "summaries"})
            self.assertEqual(s.voiceMode, "summaries")
            self.assertTrue(s.voiceOutputEnabled)

            # Turning off via voiceMode clears voiceOutputEnabled
            s = store.update({"voiceMode": "off"})
            self.assertEqual(s.voiceMode, "off")
            self.assertFalse(s.voiceOutputEnabled)

            # Engine and speed validation
            s = store.update({"ttsEngine": "piper", "ttsSpeed": 1.3})
            self.assertEqual(s.ttsEngine, "piper")
            self.assertAlmostEqual(s.ttsSpeed, 1.3)
            s = store.update({"ttsEngine": "invalid_engine"})
            self.assertEqual(s.ttsEngine, "piper")


class TestCursorHubNarration(unittest.TestCase):
    def test_off_mode_speaks_nothing(self) -> None:
        speech = _RecordingSpeech()
        settings = DojiSettings(voiceMode="off", voiceOutputEnabled=False)
        hub = CursorHub(speech_output=speech, speech_settings_provider=lambda: settings)

        hub.status("doji", "Step 1: Opening YouTube...")
        hub.failure("doji", "Window not found")
        hub.finish_run("doji", ok=True, summary="Opened YouTube.")
        self.assertEqual(speech.calls, [])

    def test_summaries_mode_skips_actions_and_dedupes_failure_summary(self) -> None:
        speech = _RecordingSpeech()
        settings = DojiSettings(voiceMode="summaries", voiceOutputEnabled=True)
        hub = CursorHub(speech_output=speech, speech_settings_provider=lambda: settings)

        hub.status("doji", "Step 1: Opening YouTube...")
        self.assertEqual(speech.calls, [])

        hub.failure("doji", "Cancelled by user.")
        hub.finish_run("doji", ok=False, summary="Cancelled by user.")
        # Failure and identical finish_run summary should only speak once
        self.assertEqual(len(speech.calls), 1)
        self.assertEqual(speech.calls[0]["text"], "Cancelled by user.")
        self.assertFalse(speech.calls[0]["is_action"])

        hub.finish_run("doji", ok=True, summary="Opened YouTube.")
        self.assertEqual(len(speech.calls), 2)
        self.assertEqual(speech.calls[1]["text"], "Opened YouTube.")

    def test_actions_mode_speaks_every_step_and_summary(self) -> None:
        speech = _RecordingSpeech()
        settings = DojiSettings(voiceMode="actions", voiceOutputEnabled=True, ttsEngine="piper", ttsSpeed=1.15)
        hub = CursorHub(speech_output=speech, speech_settings_provider=lambda: settings)

        hub.status("doji", "Step 1: Opening YouTube...")
        hub.status("doji", "Step 2: Clicking...")
        hub.finish_run("doji", ok=True, summary="Done.")

        self.assertEqual([c["text"] for c in speech.calls], ["Step 1: Opening YouTube...", "Step 2: Clicking...", "Done."])
        self.assertEqual([c["is_action"] for c in speech.calls], [True, True, False])
        self.assertEqual(speech.calls[0]["engine"], "piper")
        self.assertAlmostEqual(speech.calls[0]["speed"], 1.15)


class TestSpeechOutputInterruption(unittest.TestCase):
    def test_interrupt_terminates_previous_process_and_dedupes_rapid_identical_actions(self) -> None:
        started_event = threading.Event()
        terminated: list[int] = []

        class FakeProc:
            def __init__(self, idx: int) -> None:
                self.idx = idx
                self._done = threading.Event()

            def poll(self):
                return 0 if self._done.is_set() else None

            def terminate(self) -> None:
                terminated.append(self.idx)
                self._done.set()

            def wait(self) -> int:
                self._done.wait(timeout=2.0)
                return 0

        procs: list[FakeProc] = []

        def fake_popen(cmd, **kwargs):
            p = FakeProc(len(procs))
            procs.append(p)
            started_event.set()
            return p

        with tempfile.TemporaryDirectory() as tmp:
            speech = SpeechOutput(runtime_dir=Path(tmp), dedupe_window_seconds=2.0, system_voice=False)
            with mock.patch("shutil.which", side_effect=lambda name: "/usr/bin/espeak-ng" if name == "espeak-ng" else None), \
                 mock.patch("subprocess.Popen", side_effect=fake_popen):
                # First action starts playback
                self.assertTrue(speech.speak("Step 1: Opening YouTube...", engine="espeak-ng", is_action=True))
                self.assertTrue(started_event.wait(timeout=1.0))

                # Identical action within dedupe window is skipped
                self.assertFalse(speech.speak("Step 2: Opening YouTube...", engine="espeak-ng", is_action=True))

                # Different action interrupts the first process immediately
                started_event.clear()
                self.assertTrue(speech.speak("Step 3: Clicking...", engine="espeak-ng", is_action=True))
                self.assertIn(0, terminated)
                self.assertTrue(started_event.wait(timeout=1.0))

                speech.stop()
                self.assertIn(1, terminated)


class TestVoiceHTTPRoutes(unittest.TestCase):
    def test_voice_status_test_and_stop_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_store = SettingsStore(path=Path(tmp) / "settings.json")
            runtime = DojiRuntime(
                host="127.0.0.1",
                port=0,
                settings_store=settings_store,
                manifest_path=Path(tmp) / "runtime-manifest.json",
            )
            base_url = runtime.start(write_manifest=False)
            try:
                # GET /v1/voice/status
                with urllib.request.urlopen(urllib.request.Request(f"{base_url}/v1/voice/status", headers=runtime.auth_headers), timeout=5) as resp:
                    status_data = json.loads(resp.read().decode("utf-8"))
                self.assertIn("ready", status_data)
                self.assertIn("piper", status_data)
                self.assertIn("kokoro", status_data)
                self.assertIn("espeakNg", status_data)

                # GET /v1/agent/settings includes ttsStatus
                with urllib.request.urlopen(urllib.request.Request(f"{base_url}/v1/agent/settings", headers=runtime.auth_headers), timeout=5) as resp:
                    settings_data = json.loads(resp.read().decode("utf-8"))
                self.assertIn("ttsStatus", settings_data)
                self.assertIn("voiceMode", settings_data)

                # POST /v1/voice/test (mocked speak so no audio plays in CI)
                with mock.patch.object(runtime.speech_output, "speak", return_value=True) as mock_speak:
                    req = urllib.request.Request(
                        f"{base_url}/v1/voice/test",
                        data=json.dumps({"text": "Hello Doji"}).encode("utf-8"),
                        headers={"Content-Type": "application/json", **runtime.auth_headers},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        test_data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(test_data["ok"])
                self.assertEqual(test_data["spoken"], "Hello Doji")
                mock_speak.assert_called_once()

                # POST /v1/voice/stop
                req = urllib.request.Request(
                    f"{base_url}/v1/voice/stop",
                    data=b"{}",
                    headers={"Content-Type": "application/json", **runtime.auth_headers},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    stop_data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(stop_data["ok"])
            finally:
                runtime.stop()


if __name__ == "__main__":
    unittest.main()
