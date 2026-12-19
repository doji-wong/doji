#!/bin/sh
# Stop everything Doji is doing. Bound to Super+Shift+Escape.
# Talks to the daemon directly, so it also works while the shell is busy or reloading.
run="${TMPDIR:-/tmp}/doji"
auth="$run/curl-auth"
url="http://127.0.0.1:${DOJI_PORT:-4747}"
if [ -f "$auth" ]; then
  curl -fsS -m 1 -K "$auth" -X POST "$url/v1/agent/cancel" >/dev/null 2>&1 && exit 0
fi

# The port was taken when Doji started: look up the one it uses.
manifest="$run/runtime-manifest.json"
url=$(sed -n 's/.*"baseURL": *"\([^"]*\)".*/\1/p' "$manifest" 2>/dev/null | head -n 1)
[ -n "$url" ] && [ -f "$auth" ] && exec curl -fsS -m 2 -K "$auth" -X POST "$url/v1/agent/cancel" >/dev/null
