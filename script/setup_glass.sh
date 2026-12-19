#!/usr/bin/env bash
# Optional: makes Doji's pill and cards liquid glass. Builds hyprglass (https://github.com/hyprnux/hyprglass),
# a plugin for Hyprland, for the Hyprland that runs now. Run it again after an update of Hyprland.
# It changes no settings: at the end it prints the lines for hyprland.lua.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOME_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/hyprglass"
SOURCE="$HOME_DIR/source"
PLUGIN="$HOME_DIR/hyprglass.so"

for tool in git make g++ pkg-config hyprctl; do
  command -v "$tool" >/dev/null || { echo "Needs $tool. Install it with: omarchy pkg add base-devel git"; exit 1; }
done

VERSION="$(hyprctl version | sed -n 's/^Hyprland \([0-9]*\.[0-9]*\).*/\1/p')"
[ -n "$VERSION" ] || { echo "Hyprland doesn't answer. Run this inside your desktop."; exit 1; }

mkdir -p "$HOME_DIR"
if [ -d "$SOURCE/.git" ]; then
  git -C "$SOURCE" fetch --quiet --tags origin
else
  git clone --quiet https://github.com/hyprnux/hyprglass "$SOURCE"
fi
git -C "$SOURCE" rev-parse --verify --quiet "origin/hyprland-$VERSION" >/dev/null \
  || { echo "There is no hyprglass for Hyprland $VERSION yet. Doji stays frosted glass until then."; exit 1; }
RELEASE="$(git -C "$SOURCE" describe --tags --abbrev=0 "origin/hyprland-$VERSION")"
git -C "$SOURCE" checkout --quiet --force "$RELEASE"

echo "Building hyprglass $RELEASE for Hyprland $VERSION. This takes about a minute."
make -C "$SOURCE" clean >/dev/null 2>&1 || true
nice make -C "$SOURCE" -j"$(( ($(nproc) + 1) / 2 ))" > "$HOME_DIR/build.log" 2>&1 \
  || { echo "The build failed. See $HOME_DIR/build.log"; exit 1; }
# A new file, never written over the old one: Hyprland may have that one open.
cp "$SOURCE/hyprglass.so" "$PLUGIN.new"
mv "$PLUGIN.new" "$PLUGIN"

cat <<LINES
Ready: $PLUGIN

Add these lines at the end of ~/.config/hypr/hyprland.lua, then log out and in again:

-- Liquid glass, only for Doji. Without the second line your windows get it too.
hl.plugin.load("$PLUGIN")
if hl.plugin.hyprglass then hl.plugin.hyprglass.config({ enabled = false }) end
dofile("$REPO/script/hyprglass.lua")
LINES
