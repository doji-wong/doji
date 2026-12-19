"""A microphone and a speech model for tests: small scripts that act like pw-record and stt_worker.py."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from doji_linux.linux.stt import SpeechInput

_RECORDER = """
import sys, time
kind, out = sys.argv[1], sys.stdout.buffer
voice, room, nothing = b"\\x00\\x28" * 1024, b"\\x14\\x00" * 1024, bytes(2048)   # 64 ms each
if kind == "none":
    time.sleep(60)
if kind == "gone":
    sys.exit(1)
count, begun = 0, time.monotonic()
while True:
    speaks = time.monotonic() - begun > 0.3 if kind == "late" else kind == "talking" or 3 <= count < 13
    out.write(nothing if kind == "muted" else voice if speaks else room)
    out.flush()
    count += 1
    time.sleep(0.064 if kind == "late" else 0.002)
"""

_WORKER = """
import json, sys, time
kind, text, stdin, heard = sys.argv[1], sys.argv[2], sys.stdin.buffer, []
while line := stdin.readline():
    request = json.loads(line)
    sound = stdin.read(request.get("bytes", 0))
    if request["cmd"] == "hear":
        if kind == "crashes":
            sys.exit(1)
        if kind == "stuck":
            time.sleep(60)
        if kind == "slow":
            time.sleep(0.3)
    answer = {"id": request["id"], "ok": kind != "fails", "error": "out of memory"}
    if request["cmd"] == "hear":
        heard = heard + [request["recording"]]
        answer |= {"text": text.replace("{times}", str(len(heard))), "language": "+".join(request["languages"])}
    print(json.dumps(answer), flush=True)
"""


def recorder(kind: str) -> Callable[[], list[str]]:
    return lambda: [sys.executable, "-I", "-c", _RECORDER, kind]


def worker(kind: str = "works", text: str = "Open Firefox.") -> list[str]:
    return [sys.executable, "-I", "-c", _WORKER, kind, text]


class Heard:
    """Collects the voice events."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self._cond = threading.Condition()

    def __call__(self, kind: str, **fields: Any) -> None:
        with self._cond:
            self.events.append({"type": kind, **fields})
            self._cond.notify_all()

    def states(self) -> list[str]:
        """What happened, without the loudness."""
        with self._cond:
            return [str(event["state"]) for event in self.events if event.get("state") != "level"]

    def wait(self, *states: str, seconds: float = 5.0) -> dict[str, Any]:
        """The first event with one of these states."""
        until = time.monotonic() + seconds
        with self._cond:
            while True:
                for event in self.events:
                    if event.get("state") in states:
                        return event
                if not self._cond.wait(until - time.monotonic()):
                    raise AssertionError(f"none of {states} came, only {[e.get('state') for e in self.events][-5:]}")


def voice(heard: Heard, *, sound: str = "talking", model: str = "works", text: str = "Open Firefox.", runtime_dir: Path | None = None, **options: Any) -> SpeechInput:
    speech = SpeechInput(recorder=recorder(sound), worker_command=worker(model, text), runtime_dir=runtime_dir or Path("/nowhere"), **options)
    speech.connect(heard, languages=lambda: ["en", "tl"])
    return speech
