#!/usr/bin/env bash
# Sets Doji up on Omarchy: the packages it needs, its place in the shell and its hotkeys. Then it
# checks everything and says how to fix what is missing. Running it again changes nothing that is
# there already.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SHELL_JSON="$HOME/.config/omarchy/shell.json"
INSTALL_OPTIONAL=0

for arg in "$@"; do
  case "$arg" in
    --install-optional) INSTALL_OPTIONAL=1 ;;
    *)
      echo "Usage: $0 [--install-optional]" >&2
      exit 2
      ;;
  esac
done

echo "==> Packages"
MISSING=()
command -v curl >/dev/null 2>&1 || MISSING+=(curl)
command -v grim >/dev/null 2>&1 || MISSING+=(grim)
command -v wl-copy >/dev/null 2>&1 || MISSING+=(wl-clipboard)
python3 -c 'import PIL' >/dev/null 2>&1 || MISSING+=(python-pillow)
if [ "${#MISSING[@]}" -eq 0 ]; then
  echo "  [OK] Doji has what it needs"
else
  echo "  Installing ${MISSING[*]}. You may be asked for your password."
  omarchy pkg add "${MISSING[@]}" || echo "  [!!] That didn't work. The check below says what is missing."
fi

if [ "$INSTALL_OPTIONAL" -eq 1 ]; then
  if ! command -v ydotool >/dev/null 2>&1 && command -v omarchy >/dev/null 2>&1; then
    echo "==> Installing ydotool (a fallback for clicking; Hyprland doesn't need it)"
    omarchy pkg add ydotool || true
  fi
  # ydotool is useless without its daemon; Arch ships a user unit for it.
  if command -v ydotoold >/dev/null 2>&1 && ! pgrep -x ydotoold >/dev/null 2>&1; then
    echo "==> Starting ydotoold (user service)"
    systemctl --user enable --now ydotool.service || true
  fi
  if command -v gsettings >/dev/null 2>&1; then
    echo "==> Letting apps tell Doji what their buttons are called"
    gsettings set org.gnome.desktop.interface toolkit-accessibility true || true
  fi
  if command -v busctl >/dev/null 2>&1; then
    busctl --user set-property org.a11y.Bus /org/a11y/bus org.a11y.Status IsEnabled b true || true
  fi
fi

echo "==> Omarchy's shell"
if [ -f "$SHELL_JSON" ]; then
  python3 - "$SHELL_JSON" <<'PY'
import json, shutil, sys, time
path = sys.argv[1]
data = json.load(open(path, encoding="utf-8"))
plugins = data.setdefault("plugins", [])
if any((isinstance(p, dict) and p.get("id") == "doji") or p == "doji" for p in plugins):
    print("  [OK] Doji is in", path, "already")
else:
    shutil.copy(path, f"{path}.bak.{int(time.time())}")
    plugins.append({"id": "doji"})
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    print("  [OK] Added Doji to", path)
PY
fi
if command -v omarchy-shell >/dev/null 2>&1; then
  omarchy-shell shell rescanPlugins >/dev/null 2>&1 || true
fi
if command -v omarchy >/dev/null 2>&1; then
  omarchy bar put doji >/dev/null 2>&1 || true
fi

# shellcheck source=script/hotkeys.sh
. "$ROOT_DIR/script/hotkeys.sh"
if [ -f "$BINDINGS_LUA" ]; then
  echo "==> Hotkeys in $BINDINGS_LUA"
  add_hotkey "omarchy-shell doji toggleMini" "SUPER + SHIFT + A" "Ask Doji" \
    'o.bind("SUPER + SHIFT + A", "Ask Doji", "omarchy-shell doji toggleMini")'
  add_hotkey "omarchy-shell doji askAboutScreen" "SUPER + ALT + A" \
    "Ask Doji about what is on screen (focused window, its picture, selected text)" \
    'o.bind("SUPER + ALT + A", "Ask Doji about this", "omarchy-shell doji askAboutScreen")'
  add_hotkey "doji/script/stop.sh" "SUPER + SHIFT + Escape" "Stop whatever Doji is doing, from any app" \
    "o.bind(\"SUPER + SHIFT + Escape\", \"Stop Doji\", \"${ROOT_DIR/#$HOME/\~}/script/stop.sh\", { locked = true })"
  reload_hotkeys
fi

echo
cd "$ROOT_DIR"
python3 -m doji_linux --check --wait 20 || true

cat <<EOF

Ask Doji         Super + Shift + A
About the screen Super + Alt + A
Stop Doji        Super + Shift + Escape, or Escape twice
Talk to Doji     run ${ROOT_DIR/#$HOME/\~}/script/setup_speech.sh once, then hold Super + Alt + D
Settings         right-click Doji, or run: omarchy-shell doji openControl
Check again      ${ROOT_DIR/#$HOME/\~}/script/check_setup.sh
EOF
