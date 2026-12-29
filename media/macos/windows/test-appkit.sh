#!/bin/bash
set -euo pipefail
umask 077
if [[ $# != 0 || $(uname -s) != Darwin || $EUID == 0 ]]; then
    echo 'Run the offscreen AppKit test as a regular macOS user.' >&2
    exit 2
fi
cd "$(dirname "$0")"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
xcrun --sdk macosx swiftc -swift-version 5 -parse-as-library -O \
    -target "$(uname -m)-apple-macosx14.2" -D OSWIZ_APPKIT_TEST \
    -framework ScreenCaptureKit -framework AppKit -framework CoreMedia \
    -framework CoreVideo -framework ApplicationServices \
    WindowLink.swift Windows.swift Capture.swift Sample.swift AppKitTest.swift \
    -o "$scratch/appkit-test"
xcrun --sdk macosx clang -std=c11 -O2 -Wall -Wextra -Werror -dynamiclib \
    ../../integration/macwindows/renderer_fixture.c -o "$scratch/renderer.dylib"
python3 -B check_appkit.py "$scratch/appkit-test" "$scratch/renderer.dylib"
