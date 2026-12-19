#!/bin/sh
# One-command installer and updater for Doji on macOS 14+ (Apple Silicon and Intel).
# Downloads the source, builds Doji.app on this Mac with its own Python, and signs it with a per-Mac
# Keychain identity so macOS doesn't warn about an app from elsewhere and permissions stay across updates.
#
#   curl -fsSL https://raw.githubusercontent.com/doji-wong/doji/main/script/install_mac.sh | sh
#
# Run the same command again to update. Options (when invoked directly):
#   --local            build from this local checkout instead of fetching from GitHub
#   --app-dir <dir>    install Doji.app into <dir> (default: /Applications, or ~/Applications if not writable)
#   --no-launch        do not open Doji.app after installing
set -eu

REPO_URL="${DOJI_REPO_URL:-https://github.com/doji-wong/doji.git}"
REPO_REF="${DOJI_REF:-main}"
INSTALL_HOME="${DOJI_INSTALL_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/doji/install}"

# Pinned standalone CPython 3.12 (astral-sh/python-build-standalone 20261215) + Pillow binary wheel.
PY_RELEASE="20261215"
PY_VERSION="3.12.16"
PY_ARM64_FILE="cpython-${PY_VERSION}+${PY_RELEASE}-aarch64-apple-darwin-install_only_stripped.tar.gz"
PY_ARM64_SHA256="608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255"
PY_X86_64_FILE="cpython-${PY_VERSION}+${PY_RELEASE}-x86_64-apple-darwin-install_only_stripped.tar.gz"
PY_X86_64_SHA256="c6383b7e07bfda82bde259e716b1a66b57e794601bc883c4a60a14d5685fa995"
PILLOW_VERSION="13.0.0"

LOCAL=0
APP_DIR="${DOJI_APP_DIR:-}"
LAUNCH=1

while [ "$#" -gt 0 ]; do
  case "$1" in
    --local) LOCAL=1 ;;
    --app-dir) shift; APP_DIR="${1:?--app-dir requires a directory}" ;;
    --app-dir=*) APP_DIR="${1#*=}" ;;
    --no-launch) LAUNCH=0 ;;
    -h|--help)
      sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

[ "$(uname)" = Darwin ] || { echo "This installer is for macOS. On Omarchy Linux, run script/setup_linux.sh." >&2; exit 1; }

major=$(sw_vers -productVersion | awk -F. '{print $1}')
if [ "${major:-0}" -lt 14 ]; then
  echo "Doji needs macOS 14 (Sonoma) or newer; this Mac runs $(sw_vers -productVersion)." >&2
  exit 1
fi

arch=$(uname -m)
case "$arch" in
  arm64)
    py_file="$PY_ARM64_FILE"
    py_sha="$PY_ARM64_SHA256"
    ;;
  x86_64)
    py_file="$PY_X86_64_FILE"
    py_sha="$PY_X86_64_SHA256"
    ;;
  *)
    echo "Unsupported Mac architecture: $arch" >&2
    exit 1
    ;;
esac

if ! command -v swiftc >/dev/null 2>&1 || ! xcode-select -p >/dev/null 2>&1; then
  echo "Doji needs Apple's Command Line Tools to build on this Mac."
  xcode-select --install >/dev/null 2>&1 || true
  echo "Finish the Command Line Tools install window, then run this command again."
  exit 1
fi

if [ -z "$APP_DIR" ]; then
  if [ -d /Applications ] && [ -w /Applications ]; then
    APP_DIR="/Applications"
  else
    APP_DIR="$HOME/Applications"
    mkdir -p "$APP_DIR"
  fi
else
  mkdir -p "$APP_DIR"
fi
APP_DIR=$(cd "$APP_DIR" && pwd)

mkdir -p "$INSTALL_HOME"

# Locate or fetch Doji's source.
SOURCE=""
if [ "$LOCAL" = 1 ]; then
  here=$(cd "$(dirname "$0")/.." && pwd)
  if [ -f "$here/mac/build.sh" ] && [ -d "$here/doji_linux" ]; then
    SOURCE="$here"
  else
    echo "--local was given, but $here is not a Doji source checkout." >&2
    exit 1
  fi
else
  SOURCE="$INSTALL_HOME/source"
  if [ -d "$SOURCE/.git" ]; then
    echo "==> Updating Doji source"
    git -C "$SOURCE" fetch --depth 1 origin "$REPO_REF"
    git -C "$SOURCE" checkout -f FETCH_HEAD >/dev/null 2>&1
  else
    echo "==> Downloading Doji source ($REPO_URL)"
    rm -rf "$SOURCE"
    git clone --depth 1 --branch "$REPO_REF" "$REPO_URL" "$SOURCE"
  fi
fi

# Standalone Python 3.12 + Pillow (cached across updates so rebuilds are quick).
PY_DIR="$INSTALL_HOME/python"
PY_STAMP="$PY_DIR/.doji-python-${PY_VERSION}-${PY_RELEASE}-${arch}-pillow-${PILLOW_VERSION}"
if [ ! -f "$PY_STAMP" ] || [ ! -x "$PY_DIR/bin/python3" ]; then
  echo "==> Installing Doji's Python ${PY_VERSION} (${arch})"
  py_tmp=$(mktemp -d "$INSTALL_HOME/python.XXXXXX")
  trap 'rm -rf "$py_tmp"' EXIT
  py_url="https://github.com/astral-sh/python-build-standalone/releases/download/${PY_RELEASE}/$(printf '%s' "$py_file" | sed 's/+/%2B/g')"
  curl -fL --retry 3 --progress-bar "$py_url" -o "$py_tmp/python.tar.gz"
  if ! printf '%s  %s\n' "$py_sha" "$py_tmp/python.tar.gz" | shasum -a 256 --check --status; then
    echo "Downloaded Python archive failed its SHA-256 check. Stopping." >&2
    exit 1
  fi
  tar -xzf "$py_tmp/python.tar.gz" -C "$py_tmp"
  "$py_tmp/python/bin/python3" -m pip install --quiet --disable-pip-version-check --only-binary=:all: "pillow==${PILLOW_VERSION}"
  "$py_tmp/python/bin/python3" -c "import PIL"
  touch "$py_tmp/python/.doji-python-${PY_VERSION}-${PY_RELEASE}-${arch}-pillow-${PILLOW_VERSION}"
  rm -rf "$PY_DIR"
  mv "$py_tmp/python" "$PY_DIR"
  rm -rf "$py_tmp"
  trap - EXIT
else
  echo "  [OK] Python ${PY_VERSION} already cached"
fi

# Build and sign into a staging folder first so a failed build never breaks an existing Doji.app.
STAGE=$(mktemp -d "$INSTALL_HOME/stage.XXXXXX")
trap 'rm -rf "$STAGE"' EXIT

echo "==> Building and signing Doji.app"
"$SOURCE/mac/build.sh" --bundle "$STAGE" "$PY_DIR"

# Sanity check the self-contained bundle before touching the installed app.
PYTHONPATH="$STAGE/Doji.app/Contents/Resources/core" \
  "$STAGE/Doji.app/Contents/Resources/python/bin/python3" -c "import doji_linux, PIL"

TARGET="$APP_DIR/Doji.app"
BACKUP="$APP_DIR/.Doji.app.previous.$$"

if pgrep -x Doji >/dev/null 2>&1; then
  echo "==> Stopping running Doji"
  pkill -TERM -x Doji 2>/dev/null || true
  left=50
  while pgrep -x Doji >/dev/null 2>&1 && [ "$left" -gt 0 ]; do
    sleep 0.1
    left=$((left - 1))
  done
fi

echo "==> Installing $TARGET"
if [ -d "$TARGET" ]; then
  mv "$TARGET" "$BACKUP"
fi
if ! mv "$STAGE/Doji.app" "$TARGET"; then
  [ -d "$BACKUP" ] && mv "$BACKUP" "$TARGET"
  echo "Could not install $TARGET." >&2
  exit 1
fi
rm -rf "$BACKUP" "$STAGE"
trap - EXIT

if [ "$LAUNCH" = 1 ]; then
  open -a "$TARGET"
  left=80
  while [ "$left" -gt 0 ]; do
    if curl -fsS -m 1 http://127.0.0.1:4747/health >/dev/null 2>&1; then
      break
    fi
    sleep 0.1
    left=$((left - 1))
  done
fi

echo
echo "Doji is installed at $TARGET."
echo "  Control + Option + A       Ask Doji"
echo "  Control + Option + D       Ask about this screen"
echo "  Control + Option + S       Hold to talk"
echo "  Control + Option + Escape  Stop Doji"
echo
echo "To update later (keeping your permissions), run this installer again."
echo "To add Doji's desktop tools to Claude Code, Codex, Antigravity or OpenCode:"
echo "  \"$TARGET/Contents/Resources/core/script/register_mcp.sh\""
