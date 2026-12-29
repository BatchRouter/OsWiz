#!/bin/bash
set -euo pipefail
umask 077
ulimit -c 0
if [[ $# != 1 || $1 != --owned-panels || $EUID == 0 ]]; then
    echo 'Usage as a regular user: bash test-live-capture.sh --owned-panels' >&2
    exit 2
fi
supported_version() {
    [[ $1 =~ ^([0-9]+)\.([0-9]+) ]] &&
        (( BASH_REMATCH[1] > 14 || (BASH_REMATCH[1] == 14 && BASH_REMATCH[2] >= 4) ))
}
if [[ $(uname -s) != Darwin ]] || ! supported_version "$(sw_vers -productVersion)"; then
    echo 'OSWIZ_LIVE_CAPTURE=unverified'
    exit 0
fi
sdk=$(xcrun --sdk macosx --show-sdk-version)
if ! supported_version "$sdk"; then
    echo 'OSWIZ_LIVE_CAPTURE=unverified'
    exit 0
fi
cd "$(dirname "$0")"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
xcrun --sdk macosx swiftc -swift-version 5 -parse-as-library -O \
    -target "$(uname -m)-apple-macosx14.4" -D OSWIZ_APPKIT_TEST \
    -framework ScreenCaptureKit -framework AppKit -framework CoreMedia \
    -framework CoreVideo -framework ApplicationServices \
    WindowLink.swift Windows.swift Capture.swift LiveCaptureTest.swift -o "$scratch/live-test"
xcrun --sdk macosx clang -std=c11 -O2 -Wall -Wextra -Werror -dynamiclib \
    ../../integration/macwindows/renderer_fixture.c -o "$scratch/renderer.dylib"
python3 -B check_live_capture.py "$scratch/live-test" "$scratch/renderer.dylib"
