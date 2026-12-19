#!/usr/bin/env bash
# Sets up talking to Doji: hold Super+Alt+D, say it, let go. What you say becomes words on this
# computer; nothing is sent anywhere.
#
#   ./script/setup_speech.sh                      pick the speech model that suits this computer
#   ./script/setup_speech.sh --languages=en,tl    the languages you speak to Doji (default: the system's)
#   ./script/setup_speech.sh --large | --small    choose the model: 620 MB for a graphics card, or 270 MB
#   ./script/setup_speech.sh --no-hotkey          leave ~/.config/hypr/bindings.lua alone
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNTIME_DIR="${DOJI_STT_RUNTIME_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/doji/speech}"
MODELS="$RUNTIME_DIR/models"
PY="$RUNTIME_DIR/venv/bin/python3"
HF="https://huggingface.co/handy-computer"
# A sentence should become words faster than this. Otherwise the smaller model is the better one.
MAX_SECONDS=3.5

SIZE="" LANGUAGES="" HOTKEY=1
for arg in "$@"; do
  case "$arg" in
    --large) SIZE=large ;;
    --small) SIZE=small ;;
    --languages=*) LANGUAGES="${arg#--languages=}" ;;
    --no-hotkey) HOTKEY=0 ;;
    *) sed -n '2,9s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; exit 2 ;;
  esac
done

cd "$ROOT_DIR"
LANGUAGES="$(python3 - "$LANGUAGES" "${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}" <<'PY'
import sys
from doji_linux.linux.stt import language_codes
wanted, system = sys.argv[1:]
codes = language_codes(wanted)
if wanted and not codes:
    sys.exit("Doji doesn't know these languages: " + wanted)
print(",".join(codes or language_codes(system) or ["en"]))
PY
)"

fetch() { # <file> <url> <bytes> <sha256>
  local to="$MODELS/$1"
  if [ -f "$to" ] && echo "$4  $to" | sha256sum --check --status; then
    echo "  [OK] $1 already there"
    return
  fi
  echo "==> Downloading $1 ($(($3 / 1000000)) MB)"
  curl -fL --retry 3 --continue-at - --progress-bar "$2" -o "$to.part"
  if ! echo "$4  $to.part" | sha256sum --check --status; then
    rm -f "$to.part"
    echo "The download of $1 was damaged. Run this again." >&2
    exit 1
  fi
  mv "$to.part" "$to"
}

get_model() { # large | small; sets MODEL
  if [ "$1" = large ]; then
    MODEL=whisper-large-v3-turbo-Q5_K_M.gguf
    fetch "$MODEL" "$HF/whisper-large-v3-turbo-gguf/resolve/main/$MODEL" 619628096 06fc9923c09fb3ae878ea12c34d1be3ed18fad039ab14b4b045c7b6c40af56b2
  else
    MODEL=whisper-small-Q8_0.gguf
    fetch "$MODEL" "$HF/whisper-small-gguf/resolve/main/$MODEL" 269751136 9b9c8811bbcc82a7766f0fb0925614bdacb0923b2cc630daeac17108b655b860
  fi
}

# Prints "<seconds for one sentence> <where it runs>". The first time also prepares the graphics card.
try_model() {
  "$PY" -I - "$ROOT_DIR/doji_linux/linux/stt_worker.py" "$MODELS/$1" <<'PY'
import json, random, struct, subprocess, sys
worker = subprocess.Popen([sys.executable, "-I", *sys.argv[1:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
noise = b"".join(struct.pack("<h", random.randint(-900, 900)) for _ in range(4 * 16000))
answer = {}
for number in range(3):
    worker.stdin.write(json.dumps({"id": number, "cmd": "hear", "languages": ["en"], "bytes": len(noise)}).encode() + b"\n" + noise)
    worker.stdin.flush()
    answer = json.loads(worker.stdout.readline() or "{}")
    if not answer.get("ok"):
        sys.exit("The speech model doesn't work here: " + str(answer.get("error") or "it stopped"))
worker.kill()
print(answer["seconds"], answer["device"])
PY
}

echo "==> Setting up talking to Doji in $RUNTIME_DIR"
mkdir -p "$MODELS"
if [ ! -x "$PY" ] || ! "$PY" -I -c "" 2>/dev/null; then
  if command -v uv >/dev/null 2>&1; then
    uv venv --quiet --clear --python 3.12 "$RUNTIME_DIR/venv"
  else
    python3 -m venv --clear "$RUNTIME_DIR/venv"
  fi
fi
PACKAGES="transcribe-cpp==0.6.0 transcribe-cpp-native==0.6.0"
if command -v uv >/dev/null 2>&1; then
  uv pip install --quiet --python "$PY" $PACKAGES
else
  "$PY" -m pip install --quiet --disable-pip-version-check $PACKAGES
fi
echo "  [OK] Speech library"

PICKED=0
if [ -z "$SIZE" ]; then
  PICKED=1
  SIZE="$("$PY" -I -c 'import transcribe_cpp as t; print("large" if any(d.device_type == "gpu" for d in t.backends()) else "small")' 2>/dev/null || echo small)"
fi
VAD=silero-vad-v6.2-F32.gguf
fetch "$VAD" "$HF/silero-vad-v6.2-gguf/resolve/main/$VAD" 1241056 0d871a800c420fdd5d1b17a3aea4296d1c39608f0ff4a9295eb76457eb1c88e6
get_model "$SIZE"
echo "==> Trying it out"
read -r SECONDS_PER_SENTENCE DEVICE <<<"$(try_model "$MODEL")"
if [ "$PICKED" = 1 ] && [ "$SIZE" = large ] && awk "BEGIN { exit !($SECONDS_PER_SENTENCE > $MAX_SECONDS) }"; then
  echo "  The large model takes $SECONDS_PER_SENTENCE s for a sentence here, so Doji uses the small one."
  get_model small
  read -r SECONDS_PER_SENTENCE DEVICE <<<"$(try_model "$MODEL")"
fi
echo "  [OK] About $SECONDS_PER_SENTENCE s for a sentence, on $DEVICE"

python3 - "$RUNTIME_DIR/speech.json" "$MODEL" "$VAD" "$LANGUAGES" <<'PY'
import json, os, sys
path, model, vad, languages = sys.argv[1:]
with open(path + ".tmp", "w", encoding="utf-8") as out:
    json.dump({"model": model, "vad": vad, "languages": languages.split(",")}, out, indent=2)
    out.write("\n")
os.replace(path + ".tmp", path)
PY

# shellcheck source=script/hotkeys.sh
. "$ROOT_DIR/script/hotkeys.sh"
if [ "$HOTKEY" = 1 ] && [ -f "$BINDINGS_LUA" ]; then
  echo "==> Hotkey in $BINDINGS_LUA"
  TALK="${ROOT_DIR/#$HOME/\~}/script/talk.sh"
  add_hotkey "doji/script/talk.sh" "SUPER + ALT + D" "Hold to talk to Doji" \
    "o.bind_hold(\"SUPER + ALT + D\", \"Talk to Doji\", \"$TALK press\", \"Stop talking to Doji\", \"$TALK release\")"
  reload_hotkeys
fi

if ! command -v pw-record >/dev/null 2>&1 && ! command -v parecord >/dev/null 2>&1 && ! command -v arecord >/dev/null 2>&1; then
  echo "  [MISSING] a recorder. Run: omarchy pkg add pipewire-audio"
fi
echo
echo "Done. Hold Super + Alt + D, say what Doji should do, and let go."
echo "  - Languages: $LANGUAGES (change them in Doji's settings, or run this with --languages=...)"
echo "  - Or tap the hotkey and talk: Doji listens until you pause. Esc cancels."
