"""Hold to talk: records the microphone while the user talks to Doji, then turns it into words here.

press() and release() are the talk key: hold it while talking, or tap it and Doji listens until the
user pauses. The microphone is open only that long, a minute at most. The sound stays in memory and is
gone once it is words. stt_worker.py does the listening in its own process, so the speech model takes
no memory while nobody talks. On a Mac Doji's app holds the microphone (mac/microphone.py).

Whoever shows this gets `voice` events: listening, level (0 to 1), hearing, words, nothing, failed,
cancelled.
"""

from __future__ import annotations

import array
import contextlib
import itertools
import json
import math
import os
import select
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator, Protocol

from ..branding import IS_MAC, script_command, stt_runtime_dir

SAMPLE_RATE = 16000
_BYTES_PER_SECOND = SAMPLE_RATE * 2
# The glow follows the voice in steps of this long.
CHUNK_SECONDS = 0.064
MAX_SECONDS = 60.0
# People let go of the key while still on the last syllable, unless they were quiet already. When nothing
# was said so far, it may have been one short word that a Bluetooth microphone is still sending.
AFTER_RELEASE_SECONDS = 0.2
LATE_SOUND_SECONDS = 0.4
QUIET_SECONDS = 0.2
# After this much quiet the words so far are worked out already. Mostly that was all, and then they are
# there as soon as the recording ends.
EARLY_SECONDS = 0.45
# A shorter press is a tap.
TAP_SECONDS = 0.35
# Press and release come from two processes, and the second may arrive first.
OVERTAKEN_SECONDS = 0.1
# No sound at all for this long after the start: there is no microphone.
FIRST_SOUND_SECONDS = 2.5
# Loading the model the first time, then at most half a minute of speech on a slow computer.
ANSWER_SECONDS = 45.0

SET_UP = script_command("setup_speech.sh")
NOT_SET_UP = f"Talking isn't set up yet. Run this in a terminal, then try again: {SET_UP}"
ADD_RECORDER = "omarchy pkg add pipewire-audio"
NO_RECORDER = f"Doji can't record. Install PipeWire's tools: {ADD_RECORDER}"
NO_MICROPHONE = "Doji can't find a microphone. Plug one in, or choose it in Omarchy's sound menu."
MUTED = "The microphone is muted or silent. Turn it on and try again."
NOTHING_HEARD = "Doji didn't hear any words."
NO_WORDS = f"Doji couldn't turn that into words. Try again. If it keeps happening, run {SET_UP}"
if IS_MAC:  # its app runs the script
    SET_UP = ""
    NOT_SET_UP = "Talking isn't set up yet. Click the dog in the menu bar with the right button and choose Talk to Doji."
    NO_MICROPHONE = "Doji can't find a microphone. Plug one in, or choose it in System Settings, Sound."
    NO_WORDS = "Doji couldn't turn that into words. Try again."

_WORKER_SCRIPT = Path(__file__).resolve().with_name("stt_worker.py")

# What the speech model can write down, by its own codes.
LANGUAGES = {
    "en": "English", "tl": "Filipino", "af": "Afrikaans", "sq": "Albanian", "am": "Amharic", "ar": "Arabic", "hy": "Armenian", "as": "Assamese",
    "az": "Azerbaijani", "ba": "Bashkir", "eu": "Basque", "be": "Belarusian", "bn": "Bengali", "bs": "Bosnian", "br": "Breton", "bg": "Bulgarian",
    "my": "Burmese", "yue": "Cantonese", "ca": "Catalan", "zh": "Chinese", "hr": "Croatian", "cs": "Czech", "da": "Danish", "nl": "Dutch",
    "et": "Estonian", "fo": "Faroese", "fi": "Finnish", "fr": "French", "gl": "Galician", "ka": "Georgian", "de": "German", "el": "Greek",
    "gu": "Gujarati", "ht": "Haitian Creole", "ha": "Hausa", "haw": "Hawaiian", "he": "Hebrew", "hi": "Hindi", "hu": "Hungarian", "is": "Icelandic",
    "id": "Indonesian", "it": "Italian", "ja": "Japanese", "jw": "Javanese", "kn": "Kannada", "kk": "Kazakh", "km": "Khmer", "ko": "Korean",
    "lo": "Lao", "la": "Latin", "lv": "Latvian", "ln": "Lingala", "lt": "Lithuanian", "lb": "Luxembourgish", "mk": "Macedonian", "mg": "Malagasy",
    "ms": "Malay", "ml": "Malayalam", "mt": "Maltese", "mi": "Maori", "mr": "Marathi", "mn": "Mongolian", "ne": "Nepali", "no": "Norwegian",
    "nn": "Nynorsk", "oc": "Occitan", "ps": "Pashto", "fa": "Persian", "pl": "Polish", "pt": "Portuguese", "pa": "Punjabi", "ro": "Romanian",
    "ru": "Russian", "sa": "Sanskrit", "sr": "Serbian", "sn": "Shona", "sd": "Sindhi", "si": "Sinhala", "sk": "Slovak", "sl": "Slovenian",
    "so": "Somali", "es": "Spanish", "su": "Sundanese", "sw": "Swahili", "sv": "Swedish", "tg": "Tajik", "ta": "Tamil", "tt": "Tatar",
    "te": "Telugu", "th": "Thai", "bo": "Tibetan", "tr": "Turkish", "tk": "Turkmen", "uk": "Ukrainian", "ur": "Urdu", "uz": "Uzbek",
    "vi": "Vietnamese", "cy": "Welsh", "yi": "Yiddish", "yo": "Yoruba",
}
_OTHER_CODES = {"fil": "tl", "nb": "no", "iw": "he", "in": "id", "jv": "jw", "cmn": "zh"}
MAX_LANGUAGES = 4


def language_codes(wanted: Any) -> list[str]:
    """Known languages from a list or from "en, fil-PH", in the same order and each one once."""
    asked = wanted if isinstance(wanted, (list, tuple)) else str(wanted or "").replace(",", " ").split()
    codes = []
    for one in asked:
        code = str(one).strip().lower().replace("_", "-").split("-")[0].split(".")[0]
        code = _OTHER_CODES.get(code, code)
        if code in LANGUAGES and code not in codes:
            codes.append(code)
    return codes[:MAX_LANGUAGES]


def recorder_command() -> list[str] | None:
    """Records the default microphone to stdout, or None when nothing here can."""
    if shutil.which("pw-record"):
        # Into a pipe it writes 128 ms at a time; without its buffer the sound comes as it is heard.
        at_once = ["stdbuf", "-o0"] if shutil.which("stdbuf") else []
        return [*at_once, "pw-record", "--raw", "--rate", str(SAMPLE_RATE), "--channels", "1", "--format", "s16", "--latency", "32ms",
                "--media-category", "Capture", "--media-role", "Communication", "-P", '{ application.name = "Doji", node.name = "doji-microphone" }', "-"]
    if shutil.which("parecord"):
        return ["parecord", "--raw", f"--rate={SAMPLE_RATE}", "--channels=1", "--format=s16le", "--latency-msec=32", "--client-name=Doji"]
    if shutil.which("arecord"):
        return ["arecord", "-q", "-t", "raw", "-r", str(SAMPLE_RATE), "-c", "1", "-f", "S16_LE"]
    return None


class Microphone(Protocol):
    """What a recording is read from, until it is closed."""

    trouble: str  # why there is no sound, once that is known

    def fileno(self) -> int: ...

    def close(self) -> None: ...


class Recorder:
    """A program that writes what it hears to its output."""

    trouble = ""

    def __init__(self, command: list[str]) -> None:
        self._process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)

    def fileno(self) -> int:
        assert self._process.stdout is not None
        return self._process.stdout.fileno()

    def close(self) -> None:
        self._process.kill()
        self._process.wait()
        if self._process.stdout is not None:
            self._process.stdout.close()


def decibels(pcm: bytes) -> float:
    """How loud this bit is; silence is -100 and the loudest possible 0."""
    samples = array.array("h", pcm[: len(pcm) // 2 * 2])[::4]
    power = sum(value * value for value in samples) / max(1, len(samples))
    return max(-100.0, 10 * math.log10(power / 32768**2)) if power else -100.0


class PauseFinder:
    """For talking without holding a key: notices when the user has finished.

    Speech is what stands out from the room's own noise, whatever the microphone's volume is.
    """

    ABOVE_ROOM_DB = 9.0
    LOWEST_SPEECH_DB = -55.0
    PAUSE_SECONDS = 1.5
    MIN_SPEECH_SECONDS = 0.25
    NOBODY_SECONDS = 7.0

    def __init__(self) -> None:
        self._recent: list[float] = []
        self._at = self._spoken = self._last_speech = 0.0

    def ended(self, level: float, seconds: float) -> bool:
        """Feed every bit of sound in turn. True when the user has stopped talking, or never started."""
        self._at += seconds
        self._recent = [*self._recent[-60:], level]
        room = sorted(self._recent)[len(self._recent) // 5]
        if level > max(self.LOWEST_SPEECH_DB, room + self.ABOVE_ROOM_DB):
            self._spoken += seconds
            self._last_speech = self._at
        if self.spoke:
            return self.quiet >= self.PAUSE_SECONDS
        return self._at >= self.NOBODY_SECONDS

    @property
    def spoke(self) -> bool:
        return self._spoken >= self.MIN_SPEECH_SECONDS

    @property
    def quiet(self) -> float:
        """Seconds since the last speech."""
        return self._at - self._last_speech


class WorkerGone(RuntimeError):
    """The speech process ended or took too long."""


class SpeechWorker:
    """stt_worker.py, started when it is needed."""

    def __init__(self, command: Callable[[], list[str]], answer_seconds: float = ANSWER_SECONDS) -> None:
        self._command = command
        self._answer_seconds = answer_seconds
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._ids = itertools.count(1)

    def load(self) -> None:
        """Get the model ready while the user is still talking."""
        with self._lock, contextlib.suppress(OSError):
            self._send({"cmd": "load"})

    def hear(self, pcm: bytes, languages: list[str], recording: int = 0) -> dict[str, Any]:
        request = {"cmd": "hear", "recording": recording, "languages": languages, "bytes": len(pcm)}
        with self._lock:
            for attempt in range(2):
                process = self._running()
                # Ends a stuck process, whether it doesn't read or doesn't answer.
                watchdog = threading.Timer(self._answer_seconds, process.kill)
                watchdog.daemon = True
                watchdog.start()
                try:
                    number = self._send(request, pcm)
                    for line in self._lines(process):
                        answer = json.loads(line)
                        if answer.get("id") == number:
                            return answer
                    break
                except OSError:  # it ended by itself a moment ago: start another
                    self._end()
                finally:
                    watchdog.cancel()
            self._end()
            raise WorkerGone("no answer")

    def close(self) -> None:
        process = self._process
        if process is not None:
            process.kill()  # hear() on another thread then sees the end of it
            process.wait()

    def _running(self) -> subprocess.Popen[bytes]:
        if self._process is None or self._process.poll() is not None:
            self._end()
            self._process = subprocess.Popen(
                self._command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0, start_new_session=True
            )
        return self._process

    def _send(self, request: dict[str, Any], pcm: bytes = b"") -> int:
        pipe, number = self._running().stdin, next(self._ids)
        assert pipe is not None
        data = memoryview(json.dumps({"id": number, **request}).encode() + b"\n" + pcm)
        while data:
            data = data[pipe.write(data) or 0 :]
        return number

    @staticmethod
    def _lines(process: subprocess.Popen[bytes]) -> Iterator[bytes]:
        assert process.stdout is not None
        waiting = b""
        while got := os.read(process.stdout.fileno(), 65536):
            *lines, waiting = (waiting + got).split(b"\n")
            yield from lines

    def _end(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        process.kill()
        process.wait()
        for pipe in (process.stdin, process.stdout):
            if pipe is not None:
                with contextlib.suppress(OSError):
                    pipe.close()


class Recording:
    """One press of the key."""

    _numbers = itertools.count(1)

    def __init__(self, hands_free: bool) -> None:
        self.number = next(self._numbers)
        self.sound = bytearray()
        self.hands_free = hands_free  # ends at a pause rather than with the key
        self.started = time.monotonic()
        self.finish = threading.Event()
        self.cancelled = threading.Event()


class SpeechInput:
    """The whole way from a pressed key to words."""

    def __init__(
        self,
        *,
        runtime_dir: Path | None = None,
        recorder: Callable[[], list[str] | None] = recorder_command,
        microphone: Callable[[], Microphone] | None = None,  # opened in another way than with a program
        worker_command: list[str] | None = None,
        max_seconds: float = MAX_SECONDS,
        answer_seconds: float = ANSWER_SECONDS,
    ) -> None:
        self._runtime_dir = runtime_dir
        self.connect(lambda kind, **fields: None)
        self._recorder = recorder
        self._microphone = microphone
        self._worker_command = worker_command
        self._max_seconds = max_seconds
        self._worker = SpeechWorker(self._command, answer_seconds)
        self._lock = threading.Lock()
        self._now: Recording | None = None
        self._released_at = float("-inf")

    def connect(self, emit: Callable[..., Any], *, languages: Callable[[], list[str]] = list, before: Callable[[], None] = lambda: None) -> None:
        """Who hears the events, which languages the user set, and what to do first: Doji stops talking when the user starts."""
        self._emit, self._languages, self._before = emit, languages, before

    # -- what is installed ------------------------------------------------------------

    def _root(self) -> Path:
        return self._runtime_dir or stt_runtime_dir()

    def _setup(self) -> dict[str, Any]:
        """What script/setup_speech.sh wrote down: the model, and the languages chosen there."""
        try:
            found = json.loads((self._root() / "speech.json").read_text(encoding="utf-8"))
            return found if isinstance(found, dict) else {}
        except (OSError, ValueError):
            return {}

    def _command(self) -> list[str]:
        if self._worker_command is not None:
            return self._worker_command
        root, setup = self._root(), self._setup()
        vad = root / "models" / str(setup.get("vad") or "")
        return [str(root / "venv" / "bin" / "python3"), "-I", str(_WORKER_SCRIPT), str(root / "models" / str(setup.get("model") or "")),
                *([str(vad)] if vad.is_file() else [])]

    def languages(self) -> list[str]:
        """The languages the user speaks to Doji; none means any."""
        return language_codes(self._languages()) or language_codes(self._setup().get("languages"))

    def installed(self) -> bool:
        if self._worker_command is not None:
            return True
        command = self._command()
        return os.access(command[0], os.X_OK) and Path(command[3]).is_file()

    def transcribe_pcm(self, pcm: bytes) -> str:
        """Transcribe 16 kHz mono s16le PCM through the existing local Whisper worker."""
        if not pcm or not self.installed():
            return ""
        try:
            answer = self._worker.hear(pcm, self.languages())
            return str(answer.get("text") or "").strip()
        except WorkerGone:
            return ""

    def _opens(self) -> tuple[str, Callable[[], Microphone]] | None:
        """What records here, by name, and how to start it."""
        if self._microphone is not None:
            return "Doji", self._microphone
        command = self._recorder()
        return (command[0], lambda: Recorder(command)) if command else None

    def status(self) -> dict[str, Any]:
        installed, records = self.installed(), self._opens()
        return {
            "ready": installed and records is not None,
            "model": str(self._setup().get("model") or "") if installed else "",
            "languages": self.languages(),
            "recorder": records[0] if records else None,
            "setupHint": None if installed and records else (NO_RECORDER if installed else NOT_SET_UP),
            "fix": None if installed and records else (ADD_RECORDER if installed else SET_UP),
        }

    # -- listening --------------------------------------------------------------------

    @property
    def listening(self) -> bool:
        with self._lock:
            return self._now is not None

    def start(self, hands_free: bool = False) -> tuple[bool, str]:
        status, records = self.status(), self._opens()
        if not status["ready"] or records is None:
            return False, str(status["setupHint"])
        with self._lock:
            if self._now is not None:
                return True, "Doji is listening already."
            current = self._now = Recording(hands_free)
        self._before()
        threading.Thread(target=self._listen, args=(current, records[1]), name="doji-listen", daemon=True).start()
        threading.Thread(target=self._worker.load, name="doji-speech-load", daemon=True).start()
        return True, "Doji is listening."

    def press(self) -> tuple[bool, str]:
        """The talk key went down. The next press ends what a tap started."""
        with self._lock:
            current = self._now
            if current is not None and current.hands_free:
                current.finish.set()
                return True, "Doji stops listening."
            tapped = time.monotonic() - self._released_at < OVERTAKEN_SECONDS
        return self.start(hands_free=tapped)

    def release(self) -> bool:
        """The talk key came up: that was all, or only a tap."""
        with self._lock:
            current, self._released_at = self._now, time.monotonic()
            if current is None or current.hands_free:
                return False
            if self._released_at - current.started < TAP_SECONDS:
                current.hands_free = True
            else:
                current.finish.set()
            return True

    def finish(self) -> bool:
        with self._lock:
            if self._now is not None:
                self._now.finish.set()
            return self._now is not None

    def cancel(self) -> bool:
        with self._lock:
            current, self._now = self._now, None
        if current is None:
            return False
        current.cancelled.set()
        self._tell("cancelled")
        return True

    def close(self) -> None:
        self.cancel()
        self._worker.close()

    def _tell(self, state: str, **more: Any) -> None:
        self._emit("voice", state=state, **more)

    def _listen(self, current: Recording, open_it: Callable[[], Microphone]) -> None:
        try:
            trouble = self._record(current, open_it)
            if current.cancelled.is_set():
                return
            if trouble:
                self._end(current, "failed", text=trouble)
                return
            self._tell("hearing")
            answer = self._worker.hear(bytes(current.sound), self.languages(), current.number)
            words = str(answer.get("text") or "")
            if not answer.get("ok"):
                self._end(current, "failed", text=NO_WORDS)
            elif words:
                self._end(current, "words", text=words, language=str(answer.get("language") or ""))
            else:
                self._end(current, "nothing", text=NOTHING_HEARD)
        except (WorkerGone, OSError, ValueError):
            self._end(current, "failed", text=NO_WORDS)
        finally:
            current.sound.clear()

    def _hear_early(self, current: Recording, sound: bytes) -> None:
        with contextlib.suppress(WorkerGone, OSError, ValueError):  # the last try will tell
            self._worker.hear(sound, self.languages(), current.number)

    def _end(self, current: Recording, state: str, **more: Any) -> None:
        with self._lock:
            if self._now is not current:
                return  # cancelled meanwhile
            self._now = None
        self._tell(state, **more)

    def _record(self, current: Recording, open_it: Callable[[], Microphone]) -> str:
        """Record until the key is let go. Returns what went wrong, if anything."""
        chunk = int(_BYTES_PER_SECOND * CHUNK_SECONDS)
        pauses, started, loudest = PauseFinder(), time.monotonic(), -100.0
        microphone = open_it()
        let_go: float | None = None
        done = 0  # how much of the sound has been looked at
        early = False  # the words so far are being worked out
        self._tell("listening")
        try:
            while not current.cancelled.is_set():
                now = time.monotonic()
                if current.finish.is_set() and let_go is None:
                    let_go = now
                if let_go is not None:
                    enough = pauses.quiet >= QUIET_SECONDS or now - let_go >= AFTER_RELEASE_SECONDS
                    if enough and (pauses.spoke or now - let_go >= LATE_SOUND_SECONDS):
                        break
                if len(current.sound) >= self._max_seconds * _BYTES_PER_SECOND:
                    break
                if not select.select([microphone], [], [], 0.05)[0]:
                    if not current.sound and now - started > FIRST_SOUND_SECONDS:
                        return NO_MICROPHONE
                    continue
                got = os.read(microphone.fileno(), chunk)
                if not got:
                    if not current.sound:
                        return microphone.trouble or NO_MICROPHONE
                    break
                current.sound += got
                while len(current.sound) - done >= chunk:
                    level = decibels(bytes(current.sound[done : done + chunk]))
                    done += chunk
                    loudest = max(loudest, level)
                    self._tell("level", level=round(min(1.0, max(0.0, (level + 55) / 40)), 2))
                    if pauses.ended(level, CHUNK_SECONDS) and current.hands_free:
                        current.finish.set()
                    if pauses.spoke and pauses.quiet >= EARLY_SECONDS:
                        if not early:
                            early = True
                            threading.Thread(target=self._hear_early, args=(current, bytes(current.sound)), name="doji-hear-early", daemon=True).start()
                    elif pauses.quiet == 0:
                        early = False
            return MUTED if current.sound and loudest <= -99 else ""
        finally:
            microphone.close()
