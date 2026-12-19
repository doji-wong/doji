#!/usr/bin/env bash
# Register Doji's desktop MCP server (python3 -m doji_linux.mcp_server) with the
# coding agents installed here, so any session can see and control the desktop.
# Safe to run again: it replaces an existing "doji" entry. --remove takes it out.
# The Doji daemon must be running for the tools to work (they reach it over HTTP).
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUNDLED_PYTHON="$ROOT_DIR/../python/bin/python3"
if [ -n "${DOJI_PYTHON:-}" ]; then
  PYTHON="$DOJI_PYTHON"
elif [ -x "$BUNDLED_PYTHON" ]; then
  PYTHON="$(cd "$(dirname "$BUNDLED_PYTHON")" && pwd)/$(basename "$BUNDLED_PYTHON")"
else
  PYTHON="$(command -v python3)"
fi
NAME="doji"
REMOVE=0
[ "${1:-}" = "--remove" ] && REMOVE=1

say() { printf '  %-12s %s\n' "$1" "$2"; }

# JSON-config agents: edit the file in place, keeping a backup and every other entry.
edit_json() { # file, key path ("mcpServers" or "mcp"), entry json
  "$PYTHON" - "$1" "$2" "$3" "$REMOVE" "$NAME" <<'PY'
import json, os, shutil, sys
path, key, entry, remove, name = sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), sys.argv[4] == "1", sys.argv[5]
data = {}
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    shutil.copy2(path, path + ".bak-doji")
servers = data.setdefault(key, {})
if remove:
    servers.pop(name, None)
else:
    servers[name] = entry
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2)
    f.write("\n")
PY
}

echo "Doji MCP server: $PYTHON -m doji_linux.mcp_server (PYTHONPATH=$ROOT_DIR)"

if command -v claude >/dev/null 2>&1; then
  claude mcp remove --scope user "$NAME" >/dev/null 2>&1 || true
  if [ "$REMOVE" = 0 ]; then
    claude mcp add --scope user "$NAME" -e "PYTHONPATH=$ROOT_DIR" -- "$PYTHON" -m doji_linux.mcp_server >/dev/null
    say "Claude Code" "registered (user scope)"
  else
    say "Claude Code" "removed"
  fi
fi

if command -v codex >/dev/null 2>&1; then
  codex mcp remove "$NAME" >/dev/null 2>&1 || true
  if [ "$REMOVE" = 0 ]; then
    codex mcp add "$NAME" --env "PYTHONPATH=$ROOT_DIR" -- "$PYTHON" -m doji_linux.mcp_server >/dev/null
    say "Codex" "registered"
  else
    say "Codex" "removed"
  fi
fi

if command -v opencode >/dev/null 2>&1; then
  edit_json "${XDG_CONFIG_HOME:-$HOME/.config}/opencode/opencode.json" mcp \
    "{\"type\": \"local\", \"command\": [\"$PYTHON\", \"-m\", \"doji_linux.mcp_server\"], \"environment\": {\"PYTHONPATH\": \"$ROOT_DIR\"}, \"enabled\": true}"
  say "opencode" "$([ "$REMOVE" = 0 ] && echo registered || echo removed)"
fi

if command -v agy >/dev/null 2>&1; then
  edit_json "$HOME/.gemini/config/mcp_config.json" mcpServers \
    "{\"command\": \"$PYTHON\", \"args\": [\"-m\", \"doji_linux.mcp_server\"], \"env\": {\"PYTHONPATH\": \"$ROOT_DIR\"}}"
  say "Antigravity" "$([ "$REMOVE" = 0 ] && echo registered || echo removed)"
fi
