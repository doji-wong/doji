#!/bin/sh
# Builds Doji.app on a Mac:
#
#   mac/build.sh --bundle <folder for the app> <folder with Python>
#     Self-contained Doji.app with Doji's core and Python bundled inside Contents/Resources/.
#     Uses the user's real ~/.config/doji and ~/.local/share/doji.
#
#   mac/build.sh <folder for the app> <folder with Python> <folder for its data>
#     Development build: runs directly against this source tree and keeps its settings in <folder for its data>.
#
# Signs with mac/sign.sh (per-Mac Keychain identity or DOJI_SIGN_IDENTITY) so permissions stay across updates
# and another program can't copy the signature. Set DOJI_ADHOC_DEV=1 only for headless SSH dev testing when the
# login keychain is locked.
set -eu

bundle=0
if [ "${1:-}" = "--bundle" ]; then
  bundle=1
  shift
fi

to=$(cd "${1:?where should Doji.app go?}" && pwd)
python=$(cd "${2:?where is the Python?}" && pwd)
data=""
if [ "$bundle" = 0 ]; then
  mkdir -p "${3:?where should its data go?}"
  data=$(cd "$3" && pwd)
fi

root=$(cd "$(dirname "$0")/.." && pwd)
version=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$root/manifest.json" | head -n 1)
app="$to/Doji.app"
rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"

icons_tmp=$(mktemp -d)
trap 'rm -rf "$icons_tmp"' EXIT
icons="$icons_tmp/Doji.iconset"
mkdir "$icons"
for size in 16 32 128 256 512; do
  sips -z $size $size "$root/assets/doji.png" --out "$icons/icon_${size}x${size}.png" >/dev/null
  sips -z $((size * 2)) $((size * 2)) "$root/assets/doji.png" --out "$icons/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$icons" -o "$app/Contents/Resources/Doji.icns"

dev_keys=""
if [ "$bundle" = 0 ]; then
  dev_keys="  <key>DojiCore</key><string>$root</string>
  <key>DojiPython</key><string>$python</string>
  <key>DojiData</key><string>$data</string>"
else
  core="$app/Contents/Resources/core"
  mkdir -p "$core/qml/i18n"
  cp -R "$root/doji_linux" "$core/doji_linux"
  cp -R "$root/assets" "$core/assets"
  cp -R "$root/script" "$core/script"
  cp "$root/manifest.json" "$core/manifest.json"
  cp "$root/qml/i18n/en.json" "$core/qml/i18n/en.json"
  cp "$root/qml/settings.json" "$core/qml/settings.json"
  cp "$root/qml/panel.js" "$core/qml/panel.js"
  find "$core" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true
  find "$core" -name '*.pyc' -delete 2>/dev/null || true
  cp -R "$python" "$app/Contents/Resources/python"
fi

cat >"$app/Contents/Info.plist" <<X
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>io.github.doji-wong.doji</string>
  <key>CFBundleName</key><string>Doji</string>
  <key>CFBundleExecutable</key><string>Doji</string>
  <key>CFBundleIconFile</key><string>Doji</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$version</string>
  <key>CFBundleVersion</key><string>$version</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>NSMicrophoneUsageDescription</key><string>Doji listens while you hold Control, Option and S. The sound stays on this Mac; your agent gets only the words.</string>
  <key>NSDesktopFolderUsageDescription</key><string>Doji sorts and changes files here when you ask it to, and copies them first so you can undo it.</string>
  <key>NSDocumentsFolderUsageDescription</key><string>Doji sorts and changes files here when you ask it to, and copies them first so you can undo it.</string>
  <key>NSDownloadsFolderUsageDescription</key><string>Doji sorts and changes files here when you ask it to, and copies them first so you can undo it.</string>
$dev_keys
</dict></plist>
X

swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos14.0" -o "$app/Contents/MacOS/Doji" "$root"/mac/Sources/*.swift

if [ "${DOJI_ADHOC_DEV:-0}" = "1" ] && [ "$bundle" = 0 ]; then
  codesign --force --sign - --requirements '=designated => identifier "io.github.doji-wong.doji"' "$app" 2>&1 | grep -v "replacing existing" || true
  codesign --verify "$app"
else
  "$root/mac/sign.sh" "$app"
fi
echo "Built $app"
