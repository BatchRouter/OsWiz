#!/bin/bash
set -euo pipefail
umask 077
if [[ $# != 0 && ( $# != 2 || $1 != --fixture || $2 != /* ) ]]; then
    echo 'Usage: bash test.sh [--fixture /absolute/path/to/new.wzm]' >&2
    exit 2
fi
cd "$(dirname "$0")"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
for arch in arm64 x86_64; do
    swiftc -frontend -parse -swift-version 5 -parse-as-library -target "$arch-apple-macosx14.2" WindowLink.swift Windows.swift Capture.swift
    swiftc -frontend -parse -swift-version 5 -parse-as-library -target "$arch-apple-macosx14.2" Sample.swift
done
swiftc -swift-version 5 -parse-as-library -module-cache-path "$scratch/modules" \
    -O WindowLink.swift Windows.swift Tests.swift -o "$scratch/tests"
"$scratch/tests" "$@"
if [[ $(uname -s) == Darwin ]]; then
    bash build.sh "$scratch/bin"
fi
