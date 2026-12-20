#!/usr/bin/env bash
# Gives Doji a voice, to read answers aloud on this computer.
#
#   ./script/setup_tts.sh                   the Piper voice
#   ./script/setup_tts.sh --voice=<name>    another Piper voice, like en_GB-alba-medium
#   ./script/setup_tts.sh --kokoro          also Kokoro: a better voice, 310 MB more
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

on_a_mac() { [ "$(uname)" = Darwin ]; }

pick_python() {
  local bundled="$ROOT_DIR/../python/bin/python3"
  local cached="${DOJI_INSTALL_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/doji/install}/python/bin/python3"
  local cand resolved
  for cand in "${DOJI_TTS_PYTHON:-}" "${DOJI_PYTHON:-}" "$bundled" "$cached" python3.12 python3.13 python3.11 python3.10 python3; do
    [ -n "$cand" ] || continue
    if [ -x "$cand" ]; then
      resolved="$cand"
    elif command -v "$cand" >/dev/null 2>&1; then
      resolved="$(command -v "$cand")"
    else
      continue
    fi
    if "$resolved" -c 'import sys; raise SystemExit(0 if (3, 10) <= sys.version_info < (3, 14) else 1)' >/dev/null 2>&1; then
      printf '%s/%s\n' "$(cd "$(dirname "$resolved")" && pwd)" "$(basename "$resolved")"
      return 0
    fi
  done
  return 1
}

main() {
  local INSTALL_KOKORO=0
  local PIPER_VOICE="${DOJI_PIPER_VOICE:-en_US-lessac-medium}"
  local arg
  for arg in "$@"; do
    case "$arg" in
      --kokoro) INSTALL_KOKORO=1 ;;
      --voice=*) PIPER_VOICE="${arg#--voice=}" ;;
    esac
  done

  local RUNTIME_DIR="${DOJI_TTS_RUNTIME_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/doji/tts}"
  local VENV_DIR="$RUNTIME_DIR/venv"
  local PIPER_DIR="$RUNTIME_DIR/voices/piper"
  local KOKORO_DIR="$RUNTIME_DIR/voices/kokoro"

  mkdir -p "$RUNTIME_DIR" "$PIPER_DIR"

  echo "==> Setting up Doji local neural voice runtime"
  echo "    Runtime: $RUNTIME_DIR"

  local USE_UV=0
  if command -v uv >/dev/null 2>&1; then
    USE_UV=1
    if [ ! -x "$VENV_DIR/bin/python3" ]; then
      echo "==> Creating Python 3.12 virtualenv via uv..."
      uv venv --python 3.12 "$VENV_DIR"
    fi
  else
    local PY=""
    if ! PY="$(pick_python)"; then
      echo "ERROR: No compatible Python (3.10-3.13) or uv found." >&2
      exit 1
    fi
    if [ ! -x "$VENV_DIR/bin/python3" ] || ! "$VENV_DIR/bin/python3" -c 'import sys; raise SystemExit(0 if (3, 10) <= sys.version_info < (3, 14) else 1)' >/dev/null 2>&1; then
      echo "==> Creating virtualenv with $PY..."
      "$PY" -m venv --clear "$VENV_DIR"
    fi
  fi

  local VENV_PYTHON="$VENV_DIR/bin/python3"
  echo "==> Installing piper-tts..."
  if [ "$USE_UV" -eq 1 ]; then
    uv pip install --python "$VENV_PYTHON" --upgrade piper-tts
  else
    "$VENV_PYTHON" -m pip install --upgrade pip setuptools wheel
    "$VENV_PYTHON" -m pip install --upgrade piper-tts
  fi

  # Download Piper voice ONNX + config if missing
  # Format: en_US-lessac-medium -> en/en_US/lessac/medium/en_US-lessac-medium.onnx
  local ONNX_PATH="$PIPER_DIR/${PIPER_VOICE}.onnx"
  local JSON_PATH="$PIPER_DIR/${PIPER_VOICE}.onnx.json"
  if [ ! -f "$ONNX_PATH" ] || [ ! -f "$JSON_PATH" ]; then
    local LOCALE="${PIPER_VOICE%%-*}"
    local LANGUAGE_CODE="${LOCALE%%_*}"
    local REST="${PIPER_VOICE#*-}"
    local SPEAKER="${REST%-*}"
    local QUALITY="${REST##*-}"
    local BASE_URL="https://huggingface.co/rhasspy/piper-voices/resolve/main/${LANGUAGE_CODE}/${LOCALE}/${SPEAKER}/${QUALITY}/${PIPER_VOICE}"
    echo "==> Downloading Piper voice '${PIPER_VOICE}'..."
    curl -fL --progress-bar "${BASE_URL}.onnx" -o "${ONNX_PATH}.tmp" && mv "${ONNX_PATH}.tmp" "$ONNX_PATH"
    curl -fL --progress-bar "${BASE_URL}.onnx.json" -o "${JSON_PATH}.tmp" && mv "${JSON_PATH}.tmp" "$JSON_PATH"
  else
    echo "  [OK] Piper voice already present: $ONNX_PATH"
  fi

  if [ "$INSTALL_KOKORO" -eq 1 ]; then
    mkdir -p "$KOKORO_DIR"
    echo "==> Installing kokoro-onnx + soundfile..."
    if [ "$USE_UV" -eq 1 ]; then
      uv pip install --python "$VENV_PYTHON" --upgrade kokoro-onnx soundfile
    else
      "$VENV_PYTHON" -m pip install --upgrade kokoro-onnx soundfile
    fi
    local K_MODEL="$KOKORO_DIR/kokoro-v1.0.onnx"
    local K_VOICES="$KOKORO_DIR/voices-v1.0.bin"
    if [ ! -f "$K_MODEL" ]; then
      echo "==> Downloading Kokoro v1.0 ONNX model (~310 MB)..."
      curl -fL --progress-bar "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx" -o "${K_MODEL}.tmp" && mv "${K_MODEL}.tmp" "$K_MODEL"
    fi
    if [ ! -f "$K_VOICES" ]; then
      echo "==> Downloading Kokoro v1.0 voices..."
      curl -fL --progress-bar "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin" -o "${K_VOICES}.tmp" && mv "${K_VOICES}.tmp" "$K_VOICES"
    fi
  fi

  echo "==> Verifying Piper voice load..."
  "$VENV_PYTHON" - "$ONNX_PATH" <<'PY'
import sys
from piper import PiperVoice
v = PiperVoice.load(sys.argv[1])
print(f"  [OK] Loaded Piper voice ({v.config.sample_rate} Hz)")
PY

  echo
  echo "Doji local voice runtime is ready!"
  echo "  - Primary engine: Piper ($PIPER_VOICE)"
  if [ "$INSTALL_KOKORO" -eq 1 ]; then
    echo "  - Optional engine: Kokoro ONNX (installed)"
  else
    echo "  - Optional Kokoro engine: re-run with './script/setup_tts.sh --kokoro'"
  fi
  if on_a_mac; then
    echo "  - Fallback engine: macOS built-in voice (say)"
  elif command -v espeak-ng >/dev/null 2>&1; then
    echo "  - Fallback engine: espeak-ng (installed)"
  else
    echo "  - Fallback engine: espeak-ng (not installed; optional: sudo pacman -S espeak-ng)"
  fi
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  main "$@"
fi
