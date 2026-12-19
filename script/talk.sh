#!/bin/sh
# The talk key: `talk.sh press` when it goes down, `talk.sh release` when it comes up.
# Goes straight to the daemon, which is quicker than through the shell: no first word is lost.
run="${TMPDIR:-/tmp}/doji"
auth="$run/curl-auth"
url="http://127.0.0.1:${DOJI_PORT:-4747}"
body="{\"action\": \"${1:-press}\"}"
if [ -f "$auth" ]; then
  curl -fsS -m 2 -K "$auth" -H 'Content-Type: application/json' -d "$body" "$url/v1/voice/listen" >/dev/null 2>&1 && exit 0
fi

# The port was taken when Doji started: look up the one it uses.
manifest="$run/runtime-manifest.json"
url=$(sed -n 's/.*"baseURL": *"\([^"]*\)".*/\1/p' "$manifest" 2>/dev/null | head -n 1)
[ -n "$url" ] && [ -f "$auth" ] && exec curl -fsS -m 2 -K "$auth" -H 'Content-Type: application/json' -d "$body" "$url/v1/voice/listen" >/dev/null
