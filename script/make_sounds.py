#!/usr/bin/env python3
"""Makes Doji's sounds from nothing but arithmetic, into assets/sounds/. Run it after changing one.

Each sound is short and quiet, because it is heard many times a day.
"""

from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path

RATE = 44100
TARGET = Path(__file__).resolve().parent.parent / "assets" / "sounds"


def tone(seconds: float, pitch, fade: float, overtone: float = 0.0) -> list[float]:
    """A soft note. `pitch(t)` is its frequency; `fade` is how fast it dies away."""
    out, phase = [], 0.0
    for i in range(int(seconds * RATE)):
        t = i / RATE
        phase += 2 * math.pi * pitch(t) / RATE
        out.append((math.sin(phase) + overtone * math.sin(2 * phase)) * min(1.0, t / 0.004) * math.exp(-t * fade))
    return out


def breath(seconds: float, dark: float, light: float, seed: int) -> list[float]:
    """Air that gets brighter and then fades, like a sleeve over a table."""
    noise, level, out = random.Random(seed), 0.0, []
    count = int(seconds * RATE)
    for i in range(count):
        at = i / count
        level += (dark + (light - dark) * at) * (noise.uniform(-1, 1) - level)
        out.append(level * math.sin(math.pi * at) ** 2)
    return out


def mix(*parts: tuple[float, float, list[float]]) -> list[float]:
    """(start in seconds, loudness, samples), added together."""
    out = [0.0] * max(int(start * RATE) + len(samples) for start, _, samples in parts)
    for start, loudness, samples in parts:
        for i, value in enumerate(samples, int(start * RATE)):
            out[i] += loudness * value
    return out


def save(name: str, samples: list[float], peak: float) -> None:
    tail = int(0.01 * RATE)   # to silence, so that it doesn't end with a click
    samples = [v * min(1.0, (len(samples) - i) / tail) for i, v in enumerate(samples)]
    scale = peak * 32767 / max(abs(v) for v in samples)
    with wave.open(str(TARGET / f"{name}.wav"), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(b"".join(struct.pack("<h", round(v * scale)) for v in samples))


def main() -> None:
    TARGET.mkdir(parents=True, exist_ok=True)
    # The arrow goes somewhere.
    save("move", mix((0, 1.0, breath(0.22, 0.02, 0.10, 1)), (0, 0.05, tone(0.22, lambda t: 300 + 900 * t, 14))), 0.3)
    # A button goes down and comes up.
    save("click", mix((0, 1.0, tone(0.05, lambda t: 1150, 130, 0.3)), (0.045, 0.45, tone(0.05, lambda t: 1500, 150, 0.2))), 0.35)
    # One key, lower and duller than the click.
    save("type", mix((0, 1.0, tone(0.05, lambda t: 420, 110, 0.4)), (0, 0.5, breath(0.02, 0.5, 0.2, 2))), 0.35)
    # Picked up, carried, put down.
    save("drag", mix((0, 1.0, tone(0.06, lambda t: 520, 70)), (0.04, 2.2, breath(0.30, 0.02, 0.05, 3)), (0.32, 1.0, tone(0.08, lambda t: 390, 60))), 0.35)
    # An answer: two notes, a fourth apart.
    save("chat", mix((0, 0.8, tone(0.40, lambda t: 587.33, 11, 0.15)), (0.11, 1.0, tone(0.50, lambda t: 783.99, 9, 0.15))), 0.45)


if __name__ == "__main__":
    main()
