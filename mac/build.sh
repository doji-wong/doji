#!/bin/sh
# Builds Doji.app for trying it on this Mac: mac/build.sh <folder for the app> <folder with Python> <folder for its data>
# It uses this copy of Doji's source and keeps its settings in the data folder, apart from the user's own.
set -e
to=$(cd "${1:?where should Doji.app go?}" && pwd)
python=$(cd "${2:?where is the Python?}" && pwd)
mkdir -p "${3:?where should its data go?}"
data=$(cd "$3" && pwd)
root=$(cd "$(dirname "$0")/.." && pwd)
version=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$root/manifest.json" | head -n 1)
app="$to/Doji.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"

icons=$(mktemp -d)/Doji.iconset
mkdir "$icons"
for size in 16 32 128 256 512; do
  sips -z $size $size "$root/assets/doji.png" --out "$icons/icon_${size}x${size}.png" >/dev/null
  sips -z $((size * 2)) $((size * 2)) "$root/assets/doji.png" --out "$icons/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$icons" -o "$app/Contents/Resources/Doji.icns"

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
  <key>DojiCore</key><string>$root</string>
  <key>DojiPython</key><string>$python</string>
  <key>DojiData</key><string>$data</string>
</dict></plist>
X
swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos14.0" -o "$app/Contents/MacOS/Doji" "$root"/mac/Sources/*.swift
# macOS ties permissions to the signature. This one names only the app, so they stay when it is built again. For trying it
# out only: an app for others is signed with a developer account.
codesign --force --sign - --requirements '=designated => identifier "io.github.doji-wong.doji"' "$app" 2>&1 | grep -v "replacing existing" || true
codesign --verify "$app" && echo "Built $app"
