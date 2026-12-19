#!/bin/sh
# Stop everything Doji is doing. Bound to Super+Shift+Escape.
# Talks to the daemon directly, so it also works while the shell is busy or reloading.
url="http://127.0.0.1:${DOJI_PORT:-4747}"
curl -fsS -m 1 -X POST "$url/v1/agent/cancel" >/dev/null 2>&1 && exit 0

# The port was taken when Doji started: look up the one it uses.
manifest="${TMPDIR:-/tmp}/doji/runtime-manifest.json"
url=$(sed -n 's/.*"baseURL": *"\([^"]*\)".*/\1/p' "$manifest" 2>/dev/null | head -n 1)
[ -n "$url" ] && exec curl -fsS -m 2 -X POST "$url/v1/agent/cancel" >/dev/null
