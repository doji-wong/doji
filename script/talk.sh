#!/bin/sh
# The talk key: `talk.sh press` when it goes down, `talk.sh release` when it comes up.
# Goes straight to the daemon, which is quicker than through the shell: no first word is lost.
url="http://127.0.0.1:${DOJI_PORT:-4747}"
body="{\"action\": \"${1:-press}\"}"
curl -fsS -m 2 -H 'Content-Type: application/json' -d "$body" "$url/v1/voice/listen" >/dev/null 2>&1 && exit 0

# The port was taken when Doji started: look up the one it uses.
manifest="${TMPDIR:-/tmp}/doji/runtime-manifest.json"
url=$(sed -n 's/.*"baseURL": *"\([^"]*\)".*/\1/p' "$manifest" 2>/dev/null | head -n 1)
[ -n "$url" ] && exec curl -fsS -m 2 -H 'Content-Type: application/json' -d "$body" "$url/v1/voice/listen" >/dev/null
