"""Talking to Doji on a Mac, what it reads aloud and the sounds it makes there: the core's side, with a pretend app at the
other end of the line."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from doji_linux.config import SettingsStore
from doji_linux.linux import sounds, stt, tts
from doji_linux.linux.sounds import SoundPlayer
from doji_linux.linux.stt import SpeechInput
from doji_linux.linux.tts import SpeechOutput, mac_voices
from doji_linux.mac import microphone
from doji_linux.mac.app_line import AppLine
from doji_linux.mac.microphone import MacMicrophone

from .fake_mac_app import FakeMacApp
from .fake_voice import Heard, worker

LOUD = b"\x00\x28" * 512  # 32 ms


def read(microphone: MacMicrophone, many: int) -> bytes:
    sound = b""
    while len(sound) < many:
        sound += os.read(microphone.fileno(), many - len(sound))
    return sound


def wait_for(what, seconds: float = 8.0):
    until = time.monotonic() + seconds
    while not (found := what()):
        if time.monotonic() > until:
            raise AssertionError("it didn't happen")
        time.sleep(0.005)
    return found


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.app = FakeMacApp()
        self.addCleanup(self.app.close)


class MicrophoneTests(Base):
    def opened(self) -> MacMicrophone:
        made = MacMicrophone(self.app.line)
        self.addCleanup(made.close)
        wait_for(lambda: self.app.did("listen"))
        return made

    def test_what_the_app_hears_comes_out(self) -> None:
        one = self.opened()
        self.app.hear(LOUD)
        self.app.hear(b"\x01\x02")
        self.assertEqual(read(one, 1026), LOUD + b"\x01\x02")

    def test_closing_tells_the_app_to_stop(self) -> None:
        one = self.opened()
        one.close()
        asked = wait_for(lambda: self.app.did("listen")[1:])
        self.assertEqual([(a["on"], "id" in a) for a in self.app.did("listen")], [(True, True), (False, False)])
        self.assertEqual(asked[0]["of"], self.app.did("listen")[0]["of"])
        one.close()  # twice is fine

    def test_late_sound_is_not_in_the_next_recording(self) -> None:
        first = self.opened()
        number = self.app.did("listen")[0]["of"]
        first.close()
        second = MacMicrophone(self.app.line)
        self.addCleanup(second.close)
        wait_for(lambda: len(self.app.did("listen")) == 3)
        self.app.hear(b"old!", recording=number)
        self.app.hear(b"new!")
        self.assertEqual(read(second, 4), b"new!")

    def test_sound_that_nobody_reads_doesn_t_hold_up_the_line(self) -> None:
        one = self.opened()
        for _ in range(600):  # 19 seconds of it
            self.app.hear(LOUD)
        self.assertTrue(self.app.line.ask("allowed", timeout=2)["control"])
        sound = b""
        while len(sound) < 300_000:
            sound += os.read(one.fileno(), 65536)
            self.app.hear(LOUD)
        self.assertEqual(sound.strip(LOUD[:2]), b"")  # no half samples in it

    def test_the_app_says_why_there_is_no_sound(self) -> None:
        self.app.no_microphone = "Doji may not use the microphone yet."
        one = self.opened()
        self.assertEqual(os.read(one.fileno(), 10), b"")
        self.assertEqual(one.trouble, "Doji may not use the microphone yet.")

    def test_a_sound_service_that_hangs(self) -> None:
        self.app._answer = lambda a: (time.sleep(0.3), {})[1]  # type: ignore[method-assign]
        with patch.object(microphone, "OPEN_SECONDS", 0.05):
            one = self.opened()
            self.assertEqual(os.read(one.fileno(), 10), b"")
        self.assertEqual(one.trouble, microphone.STUCK)

    def test_nonsense_on_the_line(self) -> None:
        one = self.opened()
        for line in (b'{"event":"sound"}\n', b'{"event":"sound","of":"x","pcm":"QQ=="}\n', b'{"event":"sound","of":1,"pcm":5}\n'):
            self.app._end.sendall(line)
        self.app.hear(b"fine")
        self.assertEqual(read(one, 4), b"fine")


class TalkingTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.heard = Heard()
        self.speech = SpeechInput(microphone=lambda: MacMicrophone(self.app.line), worker_command=worker(text="Open Safari."), runtime_dir=Path("/nowhere"))
        self.speech.connect(self.heard, languages=lambda: ["en", "tl"])
        self.addCleanup(self.speech.close)

    def test_hold_talk_release(self) -> None:
        self.assertTrue(self.speech.status()["ready"])
        self.assertEqual(self.speech.press(), (True, "Doji is listening."))
        wait_for(lambda: self.app.did("listen"))
        for _ in range(20):
            self.app.hear(LOUD)
        self.assertGreater(self.heard.wait("level")["level"], 0.8)
        self.speech.finish()
        self.assertEqual(self.heard.wait("words")["text"], "Open Safari.")
        self.assertEqual(self.heard.states(), ["listening", "hearing", "words"])
        self.assertFalse(wait_for(lambda: self.app.did("listen")[1:])[0]["on"])

    def test_without_permission_the_user_reads_why(self) -> None:
        self.app.no_microphone = "Allow the microphone first."
        self.speech.press()
        self.assertEqual(self.heard.wait("failed", "words")["text"], "Allow the microphone first.")
        self.assertFalse(self.speech.listening)

    def test_a_microphone_that_stays_silent(self) -> None:
        with patch.object(stt, "FIRST_SOUND_SECONDS", 0.1):
            self.speech.press()
            self.assertEqual(self.heard.wait("failed", "words")["text"], stt.NO_MICROPHONE)

    def test_escape_closes_the_microphone(self) -> None:
        self.speech.press()
        wait_for(lambda: self.app.did("listen"))
        self.assertTrue(self.speech.cancel())
        self.assertFalse(wait_for(lambda: self.app.did("listen")[1:])[0]["on"])


class OwnVoiceTests(unittest.TestCase):
    """The voice every Mac has, with a script in its place that writes down what it was asked."""

    LISTED = """Albert              en_US    # Hello! My name is Albert.
Alice               it_IT    # Ciao! Mi chiamo Alice.
Ava (Premium)       en_US    # Hello! My name is Ava.
Eddy (English (US)) en_US    # Hello! My name is Eddy.
Majed               ar_001   # مرحبا
Samantha            en_US    # Hello! My name is Samantha.
"""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        (self.dir / "listed").write_text(self.LISTED)
        voice = self.dir / "voice"
        voice.write_text(f"""#!/bin/sh
cd {self.dir}
[ "$2" = "?" ] && exec cat listed
printf '%s|' "$@" >> asked; cat >> asked; echo >> asked
[ -e slow ] && exec sleep 30
exit 0
""")
        voice.chmod(0o755)
        replaced = patch.object(tts, "SAY", str(voice))
        replaced.start()
        self.addCleanup(replaced.stop)
        none = patch.object(tts.shutil, "which", return_value=None)  # no other voice and no player here
        none.start()
        self.addCleanup(none.stop)
        self.speech = SpeechOutput(runtime_dir=self.dir, system_voice=True)
        self.addCleanup(self.speech.close)

    def asked(self, many: int) -> list[str]:
        there = self.dir / "asked"
        return wait_for(lambda: there.exists() and (said := there.read_text()).count("\n") >= many and said.splitlines())  # whole lines only

    def test_reading_aloud_works_without_a_setup(self) -> None:
        status = self.speech.status()
        self.assertEqual((status["ready"], status["activeEngine"], status["setupHint"]), (True, "system", None))
        self.assertTrue(self.speech.speak("**Done.** The file is in `Downloads`."))
        self.assertEqual(self.asked(1), ["|Done. The file is in Downloads."])  # the user's own voice and speed

    def test_a_voice_and_a_speed_the_user_picked(self) -> None:
        self.assertTrue(self.speech.speak("Done.", engine="system", voice="Ava (Premium)", speed=1.3))
        self.assertEqual(self.asked(1), ["-v|Ava (Premium)|-r|240|Done."])

    def test_words_are_no_commands_to_the_voice(self) -> None:
        self.assertTrue(self.speech.speak("-o /tmp/x [[volm 1]] [[[slnc 9000]]"))
        self.assertEqual(self.asked(1), ["|-o /tmp/x [ [volm 1]] [ [[slnc 9000]]"])

    def test_what_comes_last_interrupts(self) -> None:
        (self.dir / "slow").touch()
        self.assertTrue(self.speech.speak("A long story."))
        self.asked(1)
        first = self.speech._play_proc
        assert first is not None
        self.assertTrue(self.speech.speak("Something else."))
        self.assertNotEqual(first.wait(5), 0)
        self.asked(2)
        second = self.speech._play_proc
        assert second is not None
        self.speech.stop()
        self.assertNotEqual(second.wait(5), 0)

    def test_the_voices_to_pick_from(self) -> None:
        self.assertEqual(mac_voices(self.LISTED), [("Alice", "it"), ("Ava (Premium)", "en"), ("Majed", "ar"), ("Samantha", "en")])
        self.assertEqual(mac_voices("say: something went wrong\n"), [])
        self.speech.languages = lambda: ["it", "tl"]
        self.speech.status()  # asking takes a moment, so this answers without them
        self.assertEqual(wait_for(lambda: self.speech.status()["systemVoices"]), ["Alice", "Ava (Premium)", "Samantha"])

    def test_it_can_be_saved(self) -> None:
        store = SettingsStore(path=self.dir / "settings.json")
        store.update({"ttsEngine": "system", "ttsVoice": "Ava (Premium)"})
        saved = SettingsStore(path=self.dir / "settings.json").get()
        self.assertEqual((saved.ttsEngine, saved.ttsVoice), ("system", "Ava (Premium)"))

    def test_there_is_none_elsewhere(self) -> None:
        other = SpeechOutput(runtime_dir=self.dir, system_voice=False)
        self.assertFalse(other.status()["ready"])
        self.assertFalse(other.speak("Done.", engine="system"))

    def test_piper_neural_voice_takes_priority_over_system_say_on_mac(self) -> None:
        py = self.dir / "venv" / "bin" / "python3"
        py.parent.mkdir(parents=True)
        py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        py.chmod(0o755)
        (self.dir / "venv" / "lib" / "python3.12" / "site-packages" / "piper").mkdir(parents=True)
        model = self.dir / "voices" / "piper" / "en_US-lessac-medium.onnx"
        model.parent.mkdir(parents=True)
        model.write_bytes(b"fake-onnx")
        with patch.object(tts, "IS_MAC", True), patch.object(
            tts.shutil, "which", side_effect=lambda name: "/usr/bin/afplay" if name == "afplay" else None
        ):
            status = self.speech.status()
        self.assertTrue(status["ready"])
        self.assertEqual(status["activeEngine"], "piper")
        self.assertEqual(status["audioPlayer"], "afplay")
        self.assertTrue(status["system"])
        self.assertEqual(status["piperVoices"], ["en_US-lessac-medium"])

    def test_setup_tts_script_discovers_macos_python_312_and_skips_incompatible(self) -> None:
        import shutil
        import subprocess
        import sys

        src_script = Path(__file__).resolve().parents[1] / "script" / "setup_tts.sh"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            script = tmp_path / "app" / "core" / "script" / "setup_tts.sh"
            script.parent.mkdir(parents=True)
            shutil.copy2(src_script, script)

            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            # Helper script: runs real python3 with a spoofed sys.version_info when checking version bounds.
            def make_fake_python(path: Path, major: int, minor: int) -> None:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    "#!/bin/sh\n"
                    f"exec \"{sys.executable}\" -c "
                    f"'import sys; sys.version_info = ({major}, {minor}, 0); exec(sys.argv[1])' \"$2\"\n",
                    encoding="utf-8",
                )
                path.chmod(0o755)

            make_fake_python(bin_dir / "python3", 3, 9)  # stock macOS Python 3.9: too old
            bundled_py = tmp_path / "app" / "python" / "bin" / "python3"
            make_fake_python(bundled_py, 3, 14)  # Python 3.14: no onnxruntime macOS x86_64 wheels

            xdg_data = tmp_path / "share"
            cached_py = xdg_data / "doji" / "install" / "python" / "bin" / "python3"
            make_fake_python(cached_py, 3, 12)  # install_mac.sh standalone Python 3.12

            env = {
                "PATH": f"{bin_dir}:/usr/bin:/bin",
                "HOME": str(tmp_path),
                "XDG_DATA_HOME": str(xdg_data),
            }
            # 1) Skips bundled 3.14 and picks cached 3.12.
            res_cached = subprocess.run(
                ["/bin/bash", "-c", f'source "{script}" && pick_python'],
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(res_cached.returncode, 0, res_cached.stderr)
            self.assertEqual(res_cached.stdout.strip(), str(cached_py))

            # 2) Bundled 3.12 takes priority over cached 3.12.
            make_fake_python(bundled_py, 3, 12)
            res_bundled = subprocess.run(
                ["/bin/bash", "-c", f'source "{script}" && pick_python'],
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(res_bundled.returncode, 0, res_bundled.stderr)
            self.assertEqual(res_bundled.stdout.strip(), str(bundled_py))

            # 3) Without compatible 3.10-3.13 Python, both 3.9 and 3.14 are rejected.
            make_fake_python(bundled_py, 3, 14)
            cached_py.unlink()
            res_old = subprocess.run(
                ["/bin/bash", "-c", f'source "{script}" && PATH="{bin_dir}" pick_python'],
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertNotEqual(res_old.returncode, 0)


class SoundTests(Base):
    def test_the_app_plays_them(self) -> None:
        player = SoundPlayer(through=lambda path: self.app.line.tell("sound", path=str(path)))
        with patch.object(sounds.subprocess, "Popen", side_effect=AssertionError("no program for a sound")):
            self.assertTrue(player.available())
            self.assertTrue(player.play("click"))
            self.assertFalse(player.play("../../etc/passwd"))
        self.assertTrue(wait_for(lambda: self.app.did("sound"))[0]["path"].endswith("/assets/sounds/click.wav"))

    def test_switched_off(self) -> None:
        told = []
        self.assertFalse(SoundPlayer(enabled_provider=lambda: False, through=lambda path: bool(told.append(path))).play("click"))
        self.assertEqual(told, [])

    def test_on_a_mac_no_program_is_started_for_a_sound(self) -> None:
        with patch.object(sounds, "IS_MAC", True), patch.object(sounds.shutil, "which", lambda name: f"/usr/bin/{name}"):
            self.assertFalse(SoundPlayer().available())

    def test_without_an_app_nothing_is_said(self) -> None:
        self.assertFalse(AppLine(None).tell("sound", path="x"))

    def test_after_the_app_has_gone(self) -> None:
        self.app.close()
        wait_for(lambda: not self.app.line.open)
        self.assertFalse(self.app.line.tell("sound", path="x"))


class SilentTests(unittest.TestCase):
    """Hundreds of real sounds in one test run left a Mac's sound service stuck, twice."""

    def test_no_test_can_make_a_sound(self) -> None:
        import subprocess

        for program in (["afplay", "x.wav"], ["/usr/bin/say", "hi"], ["pw-play", "x.wav"], "mpv x.wav"):
            with self.subTest(program), self.assertRaises(FileNotFoundError):
                subprocess.Popen(program)


if __name__ == "__main__":
    unittest.main()
