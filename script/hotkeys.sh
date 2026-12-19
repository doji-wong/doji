# Adds Doji's hotkeys to ~/.config/hypr/bindings.lua. Sourced by the setup scripts.
# One that is there already stays as it is, and the file is copied before the first change.
BINDINGS_LUA="$HOME/.config/hypr/bindings.lua"
BINDINGS_SAVED=0

add_hotkey() { # <what its line contains> <keys> <comment> <lua>
  if grep -qF "$1" "$BINDINGS_LUA"; then
    echo "  [OK] $2 already there"
    return
  fi
  if [ "$BINDINGS_SAVED" -eq 0 ]; then
    cp "$BINDINGS_LUA" "${BINDINGS_LUA}.bak.$(date +%s)"
    BINDINGS_SAVED=1
  fi
  printf '\n-- %s\nhl.unbind("%s")\n%s\n' "$3" "$2" "$4" >>"$BINDINGS_LUA"
  echo "  [OK] Added $2"
}

reload_hotkeys() {
  if command -v hyprctl >/dev/null 2>&1 && [ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]; then
    hyprctl reload >/dev/null 2>&1 || true
    local errors
    errors="$(hyprctl configerrors 2>/dev/null | grep -v '^[[:space:]]*$' || true)"
    if [ -n "$errors" ]; then
      printf '  [!!] Hyprland found mistakes in its config:\n%s\n' "$errors"
    fi
  fi
}
