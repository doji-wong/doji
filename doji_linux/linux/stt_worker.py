"""Turns recorded speech into words. Runs as its own process inside Doji's speech venv.

stdin: a line of JSON, then `bytes` bytes of 16 kHz mono 16-bit audio when there are any.
stdout: one line of JSON per request, with the request's `id`.

    {"id": 1, "cmd": "load"}
    {"id": 2, "cmd": "hear", "recording": "a1", "languages": ["en", "tl"], "bytes": 96000}

The same recording may be sent twice: once when the user pauses, and once when it is over. If nothing
was said in between, the second answer is ready at once.

It uses the graphics card when there is one (Vulkan) and the processor otherwise, and ends by itself
after ten quiet minutes, which gives the memory back. What it hears is never written anywhere.
"""

from __future__ import annotations

import array
import json
import os
import select
import sys
import time
from typing import Any, BinaryIO

IDLE_TIMEOUT_SECONDS = 600.0
SAMPLE_RATE = 16000
# Less speech than this is a cough or a key press.
MIN_SPEECH_SECONDS = 0.12
# Silence kept around the speech.
MARGIN_SECONDS = 0.3
# Speech that starts and ends within this much of the last time is the same speech.
SAME_SECONDS = 0.05

# Whisper set to Tagalog writes down English and mixed sentences as they were said: 5% of the words
# wrong on English recordings, the same as with English set. Other languages haven't been measured,
# so there it detects the language first.
_MIXES_WITH_ENGLISH = ("tl",)
# A sentence in the style of what is said to Doji, so mixed sentences aren't taken for a third language.
_EXAMPLES = {
    "tl": "Hey Doji, buksan mo ang Firefox at i-search ang weather. Open the next tab, then i-play mo ang playlist ko sa Spotify.",
}


def to_floats(pcm: bytes) -> array.array:
    samples = array.array("h", pcm[: len(pcm) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return array.array("f", (value / 32768.0 for value in samples))


class Ears:
    """The speech model, and a tiny one that tells speech from noise."""

    def __init__(self, model_path: str, vad_path: str = "") -> None:
        import transcribe_cpp  # type: ignore[import-not-found]

        self._vad = transcribe_cpp.Model(vad_path, backend="cpu").vad_session() if vad_path else None
        self._known: tuple[Any, int, int, dict[str, Any]] | None = None  # recording, start, end, answer
        try:
            self._open(transcribe_cpp, model_path, "auto")
        except Exception:  # noqa: BLE001 - its memory is full, or its driver doesn't work: the processor does
            self._open(transcribe_cpp, model_path, "cpu")
        self.device = str(getattr(self._model.device, "description", "") or self._model.backend)

    def _open(self, library: Any, path: str, backend: str) -> None:
        self._model = library.Model(path, backend=backend)
        self._session = self._model.session(n_threads=max(1, min(8, os.cpu_count() or 4)))
        # The first run prepares the graphics card, which takes a second or two.
        self._session.run(array.array("f", bytes(4 * SAMPLE_RATE)), language="en", timestamps="none")

    def hear(self, pcm: bytes, languages: list[str], recording: Any = None) -> dict[str, Any]:
        samples = to_floats(pcm)
        if self._vad is None:
            return self._write_down(samples, languages)
        spoken = self._vad.run(samples).segments if len(samples) >= 512 else ()
        if sum(part.end_sample - part.start_sample for part in spoken) < MIN_SPEECH_SECONDS * SAMPLE_RATE:
            return {"text": ""}
        start, end, same = spoken[0].start_sample, spoken[-1].end_sample, SAME_SECONDS * SAMPLE_RATE
        if recording is not None and self._known is not None:
            before, its_start, its_end, answer = self._known
            if before == recording and abs(its_start - start) <= same and abs(its_end - end) <= same:
                return answer
        margin = int(MARGIN_SECONDS * SAMPLE_RATE)
        answer = self._write_down(samples[max(0, start - margin) : end + margin], languages)
        self._known = (recording, start, end, answer)
        return answer

    def _write_down(self, samples: array.array, languages: list[str]) -> dict[str, Any]:
        language = next((one for one in _MIXES_WITH_ENGLISH if one in languages), languages[0] if len(languages) == 1 else None)
        result = self._run(samples, language)
        if language is None and languages and result.language not in languages:
            # It took a short sentence for a language the user doesn't speak.
            result = self._run(samples, next((one for one in languages if one != "en"), languages[0]))
        return {"text": " ".join(str(result.text or "").split()), "language": str(result.language or language or "")}

    def _run(self, samples: array.array, language: str | None) -> Any:
        return self._session.run(samples, language=language, timestamps="none", prompt=_EXAMPLES.get(language or ""))


def read_request(stdin: BinaryIO) -> tuple[dict[str, Any], bytes] | None:
    """The next request and its audio, or None when Doji has gone."""
    line = stdin.readline()
    if not line:
        return None
    request = json.loads(line)
    missing, parts = int(request.get("bytes") or 0), []
    while missing > 0:
        part = stdin.read(missing)
        if not part:
            return None
        parts.append(part)
        missing -= len(part)
    return request, b"".join(parts)


def main(model_path: str, vad_path: str = "") -> int:
    # The speech library prints to stdout; keep that apart from the answers.
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    ears: Ears | None = None
    with open(0, "rb", buffering=0, closefd=False) as stdin:
        while select.select([stdin], [], [], IDLE_TIMEOUT_SECONDS)[0]:
            got = read_request(stdin)
            if got is None:
                return 0
            request, pcm = got
            started = time.monotonic()
            try:
                if ears is None:
                    ears = Ears(model_path, vad_path)
                answer = {"ok": True, "device": ears.device}
                if request.get("cmd") == "hear":
                    answer |= ears.hear(pcm, [str(one) for one in request.get("languages") or []], request.get("recording"))
            except Exception as exc:  # noqa: BLE001 - Doji shows it, and the next request may work
                answer = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
            answer |= {"id": request.get("id"), "seconds": round(time.monotonic() - started, 3)}
            answers.write(json.dumps(answer, ensure_ascii=False) + "\n")
            answers.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:3]))
