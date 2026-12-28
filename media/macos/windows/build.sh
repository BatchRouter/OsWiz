#!/bin/bash
set -euo pipefail
umask 077
if [[ $(uname -s) != Darwin || $(uname -m) != arm64 || $EUID == 0 ]]; then
    echo 'Build as a regular user on an Apple silicon Mac.' >&2
    exit 2
fi
if [[ $# != 1 || $1 != /* ]]; then
    echo 'Usage: bash build.sh /absolute/path/to/new-output-directory' >&2
    exit 2
fi
cd "$(dirname "$0")"
output=$1
mkdir -m 700 "$output"
compiler=(xcrun --sdk macosx swiftc -swift-version 5 -parse-as-library -O -target arm64-apple-macosx14.2)
"${compiler[@]}" -framework ScreenCaptureKit -framework AppKit -framework CoreMedia -framework CoreVideo -framework ApplicationServices \
    WindowLink.swift Windows.swift Capture.swift -o "$output/oswiz-windows"
codesign --force --sign - --identifier org.oswiz.windows "$output/oswiz-windows"
codesign --verify --strict "$output/oswiz-windows"

sample="$output/WindowSample.app"
mkdir -p "$sample/Contents/MacOS"
"${compiler[@]}" -framework AppKit Sample.swift -o "$sample/Contents/MacOS/WindowSample"
cat > "$sample/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key><string>WindowSample</string>
  <key>CFBundleIdentifier</key><string>org.oswiz.WindowSample</string>
  <key>CFBundleName</key><string>WindowSample</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>14.2</string>
</dict>
</plist>
PLIST
codesign --force --sign - "$sample"
codesign --verify --strict "$sample"
printf 'Built %s and %s\n' "$output/oswiz-windows" "$sample"
