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
xcrun --sdk macosx swiftc -swift-version 5 -parse-as-library -target arm64-apple-macosx14.0 \
    -framework AppKit -framework Virtualization Portable.swift Bundle.swift Host.swift -o "$bin"
codesign --force --sign - --entitlements Virtualization.entitlements "$bin"
codesign --verify --strict "$bin"
printf 'Built %s\n' "$bin"
