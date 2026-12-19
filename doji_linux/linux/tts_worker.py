"""Persistent JSON-lines TTS synthesis worker executed inside Doji's local TTS venv.

Keeps Piper or Kokoro ONNX models warm in memory so each spoken action synthesizes
in ~50-150 ms instead of cold-loading the ONNX graph on every step.
"""

from __future__ import annotations

import json
import select
import sys
import wave
from pathlib import Path
from typing import Any

IDLE_TIMEOUT_SECONDS = 300.0


def _synthesize_piper(
    cache: dict[str, Any],
    model_path: str,
    text: str,
    speed: float,
    out_path: str,
) -> None:
    try:
        from piper_tts import PiperVoice  # type: ignore[import-not-found]
    except ImportError:
        from piper import PiperVoice  # type: ignore[import-not-found]

    voice = cache.get(f"piper:{model_path}")
    if voice is None:
        voice = PiperVoice.load(model_path)
        cache[f"piper:{model_path}"] = voice

    length_scale = max(0.4, min(2.5, 1.0 / max(0.5, float(speed))))

    with wave.open(out_path, "wb") as wav_file:
        if hasattr(voice, "synthesize_wav"):
            try:
                try:
                    from piper_tts.config import SynthesisConfig  # type: ignore[import-not-found]
                except ImportError:
                    from piper.config import SynthesisConfig  # type: ignore[import-not-found]

                syn_cfg = SynthesisConfig(length_scale=length_scale)
                voice.synthesize_wav(text, wav_file, syn_config=syn_cfg)
            except Exception:
                voice.synthesize_wav(text, wav_file)
        else:
            voice.synthesize(text, wav_file, length_scale=length_scale)


def _synthesize_kokoro(
    cache: dict[str, Any],
    model_path: str,
    voices_path: str,
    voice_name: str,
    text: str,
    speed: float,
    out_path: str,
) -> None:
    import soundfile as sf  # type: ignore[import-not-found]
    from kokoro_onnx import Kokoro  # type: ignore[import-not-found]

    key = f"kokoro:{model_path}:{voices_path}"
    kokoro = cache.get(key)
    if kokoro is None:
        kokoro = Kokoro(model_path, voices_path)
        cache[key] = kokoro

    samples, sample_rate = kokoro.create(
        text,
        voice=voice_name or "am_michael",
        speed=max(0.5, min(2.0, float(speed))),
        lang="en-us",
    )
    sf.write(out_path, samples, sample_rate)


def main() -> int:
    cache: dict[str, Any] = {}
    stdin = sys.stdin
    stdout = sys.stdout

    while True:
        ready, _, _ = select.select([stdin], [], [], IDLE_TIMEOUT_SECONDS)
        if not ready:
            # Idle timeout: exit cleanly so RAM is reclaimed when Doji is quiet.
            return 0
        line = stdin.readline()
        if not line:
            return 0
        line = line.strip()
        if not line:
            continue

        try:
            req = json.loads(line)
            if req.get("cmd") == "quit":
                return 0
            engine = str(req.get("engine") or "piper")
            text = str(req.get("text") or "").strip()
            speed = float(req.get("speed") or 1.0)
            out_path = str(req.get("out") or "")
            if not text or not out_path:
                raise ValueError("Missing text or out path.")
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)

            if engine == "piper":
                model_path = str(req.get("modelPath") or "")
                if not model_path or not Path(model_path).exists():
                    raise FileNotFoundError(f"Piper voice model not found: {model_path}")
                _synthesize_piper(cache, model_path, text, speed, out_path)
            elif engine == "kokoro":
                model_path = str(req.get("modelPath") or "")
                voices_path = str(req.get("voicesPath") or "")
                voice_name = str(req.get("voice") or "am_michael")
                if not model_path or not Path(model_path).exists():
                    raise FileNotFoundError(f"Kokoro model not found: {model_path}")
                if not voices_path or not Path(voices_path).exists():
                    raise FileNotFoundError(f"Kokoro voices file not found: {voices_path}")
                _synthesize_kokoro(cache, model_path, voices_path, voice_name, text, speed, out_path)
            else:
                raise ValueError(f"Unsupported worker engine: {engine}")

            stdout.write(json.dumps({"ok": True, "path": out_path}) + "\n")
            stdout.flush()
        except Exception as exc:
            stdout.write(json.dumps({"ok": False, "error": str(exc)}) + "\n")
            stdout.flush()


if __name__ == "__main__":
    raise SystemExit(main())
