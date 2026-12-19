"""Reads aloud on this computer: with Piper or Kokoro when they are set up, else with the Mac's own voice or eSpeak. What comes
last interrupts what came before."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..branding import IS_MAC, script_command, tts_runtime_dir

DEFAULT_PIPER_VOICE = "en_US-lessac-medium"
DEFAULT_KOKORO_VOICE = "am_michael"
DEFAULT_ESPEAK_VOICE = "en-us"
DEFAULT_KOKORO_VOICES = [
    "am_michael",
    "af_heart",
    "af_bella",
    "af_nova",
    "am_adam",
    "bm_george",
    "bf_emma",
]

_STEP_PREFIX_RE = re.compile(r"(?i)^step\s+\d+\s*[:.-]\s*")
_THINKING_NOISE_RE = re.compile(r"(?i)^thinking(?:\s*\([^)]*\))?[.…]*$")
_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_URL_RE = re.compile(r"https?://\S+")
_MD_FORMAT_RE = re.compile(r"[`*_~#]+")
_BULLET_RE = re.compile(r"(?m)^\s*[-*•]\s+")

_WORKER_SCRIPT = Path(__file__).resolve().with_name("tts_worker.py")

# The voice every Mac has.
SAY = "/usr/bin/say"
_SAY_WORDS_PER_MINUTE = 185
_SAY_VOICE_RE = re.compile(r"^(\S.*?)\s+([a-z]{2,3})[_-]\S+\s+#")
# Voices that sing, whisper or sound like a machine.
_JOKE_VOICES = {
    "Albert", "Bad News", "Bahh", "Bells", "Boing", "Bubbles", "Cellos", "Deranged", "Eddy", "Flo", "Fred", "Good News", "Grandma", "Grandpa", "Hysterical", "Jester",
    "Junior", "Kathy", "Organ", "Pipe Organ", "Ralph", "Reed", "Rocko", "Sandy", "Shelley", "Superstar", "Trinoids", "Whisper", "Wobble", "Zarvox",
}


def mac_voices(listed: str) -> list[tuple[str, str]]:
    """(name, language) of the voices in what `say -v ?` prints, without the jokes."""
    found = [(m[1], m[2]) for line in listed.splitlines() if (m := _SAY_VOICE_RE.match(line))]
    return [(name, language) for name, language in found if name.split(" (")[0] not in _JOKE_VOICES]


def normalize_for_speech(text: str, *, is_action: bool = False) -> str:
    """Clean cursor action labels or agent summaries into natural spoken text."""
    raw = str(text or "").strip()
    if not raw:
        return ""

    if is_action:
        cleaned = _STEP_PREFIX_RE.sub("", raw).strip()
        if _THINKING_NOISE_RE.match(cleaned):
            return ""
        cleaned = cleaned.rstrip(".…").strip()
        cleaned = " ".join(cleaned.split())
        if len(cleaned) > 160:
            cleaned = cleaned[:160].rsplit(" ", 1)[0].strip()
        return cleaned

    cleaned = _FENCED_CODE_RE.sub(" ", raw)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_RE.sub("", cleaned)
    cleaned = _BULLET_RE.sub("", cleaned)
    cleaned = _MD_FORMAT_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    if not cleaned:
        return ""
    if len(cleaned) > 600:
        clipped = cleaned[:600]
        for sep in (". ", "! ", "? "):
            idx = clipped.rfind(sep)
            if idx >= 200:
                return clipped[: idx + 1].strip()
        return clipped.rsplit(" ", 1)[0].strip()
    return cleaned


class SpeechOutput:
    """Never makes who calls it wait, and keeps the neural voice's process ready."""

    def __init__(self, runtime_dir: Path | None = None, dedupe_window_seconds: float = 1.5, system_voice: bool = IS_MAC) -> None:
        self._runtime_dir = runtime_dir
        self._system_voice = system_voice and os.access(SAY, os.X_OK)
        self._system_voices: list[tuple[str, str]] | None = None  # None until somebody asked
        # The languages the user speaks: the settings offer the Mac's voices for those and for English.
        self.languages: Callable[[], list[str]] = list
        self._dedupe_window = dedupe_window_seconds
        self._lock = threading.Lock()
        self._worker_lock = threading.Lock()
        self._play_proc: subprocess.Popen[Any] | None = None
        self._worker_proc: subprocess.Popen[str] | None = None
        self._generation = 0
        self._last_action_text = ""
        self._last_action_ts = 0.0

    def _root(self) -> Path:
        return self._runtime_dir or tts_runtime_dir()

    def _venv_python(self) -> Path | None:
        candidate = self._root() / "venv" / "bin" / "python3"
        return candidate if candidate.is_file() and os.access(candidate, os.X_OK) else None

    def _piper_models(self) -> dict[str, Path]:
        models: dict[str, Path] = {}
        voices_dir = self._root() / "voices" / "piper"
        if voices_dir.is_dir():
            for onnx in sorted(voices_dir.glob("*.onnx")):
                models[onnx.stem] = onnx
        return models

    def _kokoro_files(self) -> tuple[Path, Path] | None:
        kdir = self._root() / "voices" / "kokoro"
        model = kdir / "kokoro-v1.0.onnx"
        voices = kdir / "voices-v1.0.bin"
        if model.is_file() and voices.is_file():
            return model, voices
        return None

    @staticmethod
    def _detect_audio_player() -> list[str] | None:
        if shutil.which("pw-play"):
            return ["pw-play"]
        if IS_MAC and shutil.which("afplay"):
            return ["afplay"]
        if shutil.which("paplay"):
            return ["paplay"]
        if shutil.which("aplay"):
            return ["aplay", "-q"]
        if shutil.which("ffplay"):
            return ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"]
        if shutil.which("mpv"):
            return ["mpv", "--no-video", "--really-quiet"]
        return None

    def _venv_has_module(self, module_name: str) -> bool:
        py = self._venv_python()
        if not py:
            return False
        site_roots = list((self._root() / "venv" / "lib").glob("python*/site-packages"))
        for root in site_roots:
            if (root / module_name).exists() or (root / f"{module_name}.py").exists():
                return True
        return False

    def _voices_of_the_mac(self) -> list[str]:
        """Asking takes a moment, and forever when macOS's sound service is stuck. So the settings show them the next time."""
        if not self._system_voice:
            return []
        if self._system_voices is None:
            self._system_voices = []
            threading.Thread(target=self._ask_for_voices, name="doji-voices", daemon=True).start()
        wanted = {"en", *self.languages()}
        return [name for name, language in self._system_voices if language in wanted]

    def _ask_for_voices(self) -> None:
        try:
            said = subprocess.run([SAY, "-v", "?"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=20, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            said = ""
        self._system_voices = mac_voices(said)

    def status(self) -> dict[str, Any]:
        piper_models = self._piper_models()
        piper_ready = bool(
            ((self._venv_has_module("piper_tts") or self._venv_has_module("piper")) and piper_models)
            or (shutil.which("piper") is not None and piper_models)
        )
        kokoro_ready = bool(self._venv_has_module("kokoro_onnx") and self._kokoro_files() is not None)
        espeak_ready = shutil.which("espeak-ng") is not None
        player = self._detect_audio_player()

        active_engine: str | None = None
        if piper_ready and player:
            active_engine = "piper"
        elif kokoro_ready and player:
            active_engine = "kokoro"
        elif self._system_voice:
            active_engine = "system"
        elif espeak_ready:
            active_engine = "espeak-ng"

        ready = active_engine is not None
        return {
            "ready": ready,
            "activeEngine": active_engine,
            "piper": piper_ready,
            "kokoro": kokoro_ready,
            "system": self._system_voice,
            "espeakNg": espeak_ready,
            "audioPlayer": player[0] if player else None,
            "piperVoices": sorted(piper_models.keys()),
            "kokoroVoices": list(DEFAULT_KOKORO_VOICES) if kokoro_ready else [],
            "systemVoices": self._voices_of_the_mac(),
            "runtimeDir": str(self._root()),
            "setupHint": None
            if ready
            else f"Doji has no voice yet. Run this in a terminal: {script_command('setup_tts.sh')}",
        }

    def _resolve_engine(self, requested: str) -> str | None:
        st = self.status()
        req = (requested or "auto").strip().lower()
        if req == "piper":
            return "piper" if (st["piper"] and st["audioPlayer"]) else None
        if req == "kokoro":
            return "kokoro" if (st["kokoro"] and st["audioPlayer"]) else None
        if req == "system":
            return "system" if st["system"] else None
        if req == "espeak-ng":
            return "espeak-ng" if st["espeakNg"] else None
        # Auto fallback chain: Piper -> Kokoro -> the Mac's own -> espeak-ng
        return st["activeEngine"]

    def _terminate_playback_locked(self) -> None:
        proc = self._play_proc
        self._play_proc = None
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    def stop(self) -> None:
        with self._lock:
            self._generation += 1
            self._terminate_playback_locked()

    def close(self) -> None:
        self.stop()
        with self._worker_lock:
            proc = self._worker_proc
            self._worker_proc = None
            if proc and proc.poll() is None:
                try:
                    if proc.stdin:
                        proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                        proc.stdin.flush()
                    proc.terminate()
                except Exception:
                    pass

    def _ensure_worker_locked(self) -> subprocess.Popen[str] | None:
        if self._worker_proc and self._worker_proc.poll() is None:
            return self._worker_proc
        py = self._venv_python()
        if not py or not _WORKER_SCRIPT.is_file():
            return None
        try:
            self._worker_proc = subprocess.Popen(
                [str(py), str(_WORKER_SCRIPT)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
            return self._worker_proc
        except Exception:
            self._worker_proc = None
            return None

    def _synthesize_via_worker(self, payload: dict[str, Any]) -> bool:
        with self._worker_lock:
            proc = self._ensure_worker_locked()
            if not proc or not proc.stdin or not proc.stdout:
                return False
            try:
                proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
                if not line:
                    self._worker_proc = None
                    return False
                resp = json.loads(line)
                return bool(resp.get("ok"))
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
                self._worker_proc = None
                return False

    def _synthesize_piper_cli(self, model_path: Path, text: str, speed: float, out_path: str) -> bool:
        piper_bin = shutil.which("piper")
        if not piper_bin:
            return False
        length_scale = max(0.4, min(2.5, 1.0 / max(0.5, float(speed))))
        try:
            res = subprocess.run(
                [
                    piper_bin,
                    "--model",
                    str(model_path),
                    "--length_scale",
                    f"{length_scale:.2f}",
                    "--output_file",
                    out_path,
                ],
                input=text,
                text=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
                check=False,
            )
            return res.returncode == 0 and Path(out_path).is_file()
        except Exception:
            return False

    def _play_wav(self, wav_path: str, generation: int) -> None:
        player = self._detect_audio_player()
        if not player:
            return
        proc: subprocess.Popen[Any] | None = None
        try:
            with self._lock:
                if generation != self._generation:
                    return
                proc = subprocess.Popen(
                    [*player, wav_path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                self._play_proc = proc
            proc.wait()
        except Exception:
            pass
        finally:
            with self._lock:
                if self._play_proc is proc:
                    self._play_proc = None
            try:
                os.unlink(wav_path)
            except OSError:
                pass

    def _run_espeak(self, text: str, voice: str, speed: float, generation: int) -> None:
        espeak = shutil.which("espeak-ng")
        if not espeak:
            return
        wpm = int(max(90, min(320, round(175 * speed))))
        v = voice if voice and voice != "auto" else DEFAULT_ESPEAK_VOICE
        self._say_with([espeak, "-v", v, "-s", str(wpm), text], "", generation)

    def _run_system(self, text: str, voice: str, speed: float, generation: int) -> None:
        # Without a voice and a speed it uses the ones the user chose for the Mac.
        how = [SAY, *(["-v", voice] if voice and voice != "auto" else []), *(["-r", str(round(_SAY_WORDS_PER_MINUTE * speed))] if speed != 1.0 else [])]
        # "[[…]]" would be a command to the voice, such as one to change its volume.
        self._say_with(how, text.replace("[[", "[ ["), generation)

    def _say_with(self, command: list[str], text: str, generation: int) -> None:
        """A program that speaks by itself. `text`: what it reads from its input."""
        proc: subprocess.Popen[Any] | None = None
        try:
            with self._lock:
                if generation != self._generation:
                    return
                proc = subprocess.Popen(
                    command,
                    stdin=subprocess.PIPE if text else subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                self._play_proc = proc
            if text and proc.stdin is not None:
                with proc.stdin:
                    proc.stdin.write(text.encode())
            proc.wait()
        except Exception:
            pass
        finally:
            with self._lock:
                if self._play_proc is proc:
                    self._play_proc = None

    def _run_neural(self, engine: str, text: str, voice: str, speed: float, generation: int) -> None:
        fd, wav_path = tempfile.mkstemp(prefix="doji-tts-", suffix=".wav")
        os.close(fd)
        ok = False
        try:
            if engine == "piper":
                models = self._piper_models()
                if not models:
                    return
                chosen_key = voice if voice in models else (DEFAULT_PIPER_VOICE if DEFAULT_PIPER_VOICE in models else next(iter(models)))
                model_path = models[chosen_key]
                if self._venv_has_module("piper_tts") or self._venv_has_module("piper"):
                    ok = self._synthesize_via_worker(
                        {
                            "engine": "piper",
                            "modelPath": str(model_path),
                            "text": text,
                            "speed": speed,
                            "out": wav_path,
                        }
                    )
                else:
                    ok = self._synthesize_piper_cli(model_path, text, speed, wav_path)
            elif engine == "kokoro":
                files = self._kokoro_files()
                if not files:
                    return
                model_path, voices_path = files
                chosen_voice = voice if voice and voice != "auto" else DEFAULT_KOKORO_VOICE
                ok = self._synthesize_via_worker(
                    {
                        "engine": "kokoro",
                        "modelPath": str(model_path),
                        "voicesPath": str(voices_path),
                        "voice": chosen_voice,
                        "text": text,
                        "speed": speed,
                        "out": wav_path,
                    }
                )

            if not ok:
                return
            self._play_wav(wav_path, generation)
            wav_path = ""  # ownership transferred to _play_wav
        finally:
            if wav_path:
                try:
                    os.unlink(wav_path)
                except OSError:
                    pass

    def speak(
        self,
        text: str,
        *,
        engine: str = "auto",
        voice: str = "auto",
        speed: float = 1.0,
        is_action: bool = False,
    ) -> bool:
        cleaned = normalize_for_speech(text, is_action=is_action)
        if not cleaned:
            return False

        resolved = self._resolve_engine(engine)
        if not resolved:
            return False

        now = time.monotonic()
        with self._lock:
            if is_action and cleaned == self._last_action_text and (now - self._last_action_ts) < self._dedupe_window:
                return False
            if is_action:
                self._last_action_text = cleaned
                self._last_action_ts = now
            else:
                self._last_action_text = ""
            self._generation += 1
            gen = self._generation
            self._terminate_playback_locked()

        safe_speed = max(0.5, min(2.0, float(speed or 1.0)))
        if resolved in ("espeak-ng", "system"):
            target = self._run_espeak if resolved == "espeak-ng" else self._run_system
            args: tuple[Any, ...] = (cleaned, voice, safe_speed, gen)
        else:
            target = self._run_neural
            args = (resolved, cleaned, voice, safe_speed, gen)

        threading.Thread(target=target, args=args, daemon=True).start()
        return True
