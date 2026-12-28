#!/bin/bash
set -euo pipefail
umask 077
if [[ $(uname -s) != Darwin || $(uname -m) != arm64 ]]; then
    echo 'Build on an Apple silicon Mac from a native arm64 shell.' >&2
    exit 2
fi
if [[ $# != 1 || $1 != /* || $EUID == 0 ]]; then
    echo 'Usage as a regular user: bash build.sh /absolute/path/to/new-output-directory' >&2
    exit 2
fi
cd "$(dirname "$0")"
output=$1
mkdir -m 700 "$output"
bin="$output/oswiz-mac"
video=()
sdk=$(xcrun --sdk macosx --show-sdk-version)
if [[ $sdk =~ ^([0-9]+)\.([0-9]+) ]] &&
   (( BASH_REMATCH[1] > 14 || (BASH_REMATCH[1] == 14 && BASH_REMATCH[2] >= 4) )); then
    video=(-D MAC_INSTALLER_VIDEO -framework ScreenCaptureKit)
fi
xcrun --sdk macosx swiftc -swift-version 5 -parse-as-library -target arm64-apple-macosx14.0 \
    -framework AppKit -framework Virtualization ${video[@]+"${video[@]}"} \
    Portable.swift Bundle.swift Feed.swift InstallerVideo.swift Host.swift \
    ../windows/WindowLink.swift ../windows/Windows.swift AppRelay.swift -o "$bin"
codesign --force --sign - --entitlements Virtualization.entitlements "$bin"
codesign --verify --strict "$bin"
guest="$output/oswiz-guest-ip"
xcrun --sdk macosx swiftc -swift-version 5 -parse-as-library -target arm64-apple-macosx14.0 \
    -framework SystemConfiguration GuestAddress.swift -o "$guest"
codesign --force --sign - "$guest"
codesign --verify --strict "$guest"
printf 'Built %s and %s\n' "$bin" "$guest"
