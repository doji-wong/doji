#!/bin/sh
# Starts Doji, or starts it again: run it after changing the Python code. Stops what Doji is doing.
root=$(dirname "$(dirname "$(readlink -f "$0")")")
[ "$(uname)" = Darwin ] && TMPDIR=${TMPDIR:-$(getconf DARWIN_USER_TEMP_DIR)}
run="${TMPDIR:-/tmp}/doji"
log="$run/doji-daemon.log"
manifest="$run/runtime-manifest.json"
# Only Doji itself: "doji_linux.mcp_server" belongs to agents that are open.
doji='[p]ython[0-9.]* -m doji_linux( |$)'
# On a Mac, Doji brings its own Python: the one that comes with the system is too old.
python=${DOJI_PYTHON:-python3}
running() { pgrep -f "$doji" >/dev/null 2>&1; }

mkdir -p "$run"
pkill -f "$doji" 2>/dev/null
# A new Doji doesn't start next to a running one, so give the old one 3 seconds to go.
left=60
while running && [ "$left" -gt 0 ]; do sleep 0.05; left=$((left - 1)); done
rm -f "$manifest"

cd "$root" || exit 1
if command -v setsid >/dev/null; then
  setsid -f "$python" -m doji_linux </dev/null >"$log" 2>&1
else
  nohup "$python" -m doji_linux </dev/null >"$log" 2>&1 &
fi

# It writes down its address once it listens. That takes about a second.
left=200
while [ "$left" -gt 0 ]; do
  url=$(sed -n 's/.*"baseURL": *"\([^"]*\)".*/\1/p' "$manifest" 2>/dev/null | head -n 1)
  if [ -n "$url" ] && curl -fsS -m 2 "$url/health" >/dev/null 2>&1; then
    echo "Doji runs at $url"
    exit 0
  fi
  [ "$left" -lt 190 ] && ! running && break
  sleep 0.1
  left=$((left - 1))
done
echo "Doji didn't start. The last it said:" >&2
tail -n 1 "$log" >&2
echo "All of it: $log" >&2
exit 1
