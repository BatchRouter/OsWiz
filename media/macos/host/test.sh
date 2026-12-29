#!/bin/bash
# No downloads, restore operations, VM starts, or privileged commands.
set -euo pipefail
cd "$(dirname "$0")"
if [[ ${1:-} == --feed-fixture ]]; then
    scratch=$(mktemp -d)
    trap 'rm -rf -- "$scratch"' EXIT
    swiftc -swift-version 5 -parse-as-library -module-cache-path "$scratch/modules" \
        Portable.swift Feed.swift PortableTests.swift -o "$scratch/portable-tests"
    OSWIZ_MAC_FEED=1 "$scratch/portable-tests" --feed-fixture 3>&1 | cat
    exit 0
fi
bash -n build.sh
bash -n launch.sh
python3 -B test_launch.py
python3 -B test_signature.py
python3 - <<'PY'
import plistlib
from pathlib import Path
assert plistlib.loads(Path("Virtualization.entitlements").read_bytes()) == {
    "com.apple.security.virtualization": True,
}
PY

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
if command -v swiftc >/dev/null; then
    swiftc -frontend -parse -swift-version 5 -parse-as-library -target arm64-apple-macosx14.0 \
        -D MAC_INSTALLER_VIDEO Portable.swift Bundle.swift Feed.swift InstallerVideo.swift Host.swift \
        ../windows/Windows.swift ../windows/WindowLink.swift AppRelay.swift
    swiftc -frontend -parse -swift-version 5 -parse-as-library -target arm64-apple-macosx14.0 Import.swift
    swiftc -frontend -parse -swift-version 5 -parse-as-library -target arm64-apple-macosx14.0 GuestAddress.swift
    swiftc -swift-version 5 -parse-as-library -module-cache-path "$scratch/modules" \
        Portable.swift Feed.swift PortableTests.swift -o "$scratch/portable-tests"
    "$scratch/portable-tests"
    python3 -B test_feed.py "$scratch/portable-tests"
    swiftc -swift-version 5 -parse-as-library -module-cache-path "$scratch/modules" \
        ../windows/Windows.swift ../windows/WindowLink.swift AppRelay.swift RelayTests.swift -o "$scratch/relay-tests"
    swiftc -swift-version 5 -parse-as-library -module-cache-path "$scratch/modules" \
        ../windows/Windows.swift ../windows/WindowLink.swift ../windows/Tests.swift -o "$scratch/provider-tests"
    "$scratch/provider-tests" --fixture "$scratch/provider.wzm"
    python3 -B test_relay.py "$scratch/relay-tests" "$scratch/provider.wzm"
    swiftc -swift-version 5 -parse-as-library -module-cache-path "$scratch/modules" \
        -D GUEST_ADDRESS_TESTS Portable.swift GuestAddress.swift GuestAddressTests.swift -o "$scratch/guest-ip-tests"
    "$scratch/guest-ip-tests"
    if [[ $(uname -s) == Linux ]]; then
        # Expose only the installed OpenSSL EVP interface to the Linux test target.
        if [[ ! -r /usr/include/openssl/evp.h ]]; then
            echo 'Linux import tests require OpenSSL development headers (libssl-dev on Ubuntu).' >&2
            exit 1
        fi
        cat > "$scratch/module.modulemap" <<'EOF'
module TestOpenSSL [system] {
    header "/usr/include/openssl/evp.h"
    link "crypto"
    export *
}
EOF
        swiftc -swift-version 5 -parse-as-library -module-cache-path "$scratch/modules" \
            -D IMPORT_TESTS -I "$scratch" Import.swift ImportTests.swift -o "$scratch/import-tests"
        "$scratch/import-tests"
    fi
elif [[ ${REQUIRE_SWIFT:-0} == 1 || $(uname -s) == Darwin ]]; then
    echo 'Swift compiler required for native checks.' >&2
    exit 1
else
    echo 'Swift compiler absent. Skipping portable Swift tests.'
fi

if [[ $(uname -s) != Darwin || $(uname -m) != arm64 ]]; then
    if bash build.sh "$scratch/unavailable" 2>&1; then
        echo 'Unexpectedly accepted a non-Mac host.' >&2
        exit 1
    else
        [[ $? == 2 ]]
    fi
    echo 'Host guard and entitlement passed. Skipping native Mac checks.'
    exit 0
fi

xcrun --sdk macosx swiftc -swift-version 5 -parse-as-library Import.swift -o "$scratch/oswiz-import"
xcrun --sdk macosx swiftc -swift-version 5 -parse-as-library -D IMPORT_TESTS \
    Import.swift ImportTests.swift -o "$scratch/import-tests"
"$scratch/import-tests"
bash build.sh "$scratch/bin"
python3 -B test_signature.py --built "$scratch/bin"
if "$scratch/bin/oswiz-guest-ip" --invalid >"$scratch/address" 2>&1; then
    echo 'Unexpectedly accepted a guest address option.' >&2
    exit 1
fi
grep -F 'Usage: oswiz-guest-ip' "$scratch/address"
bin="$scratch/bin/oswiz-mac"
expect_failure() {
    local phrase=$1
    shift
    if "$bin" "$@" >"$scratch/log" 2>&1; then
        echo 'Unexpected success.' >&2
        exit 1
    else
        [[ $? == 1 ]]
    fi
    grep -F "$phrase" "$scratch/log"
}
expect_failure 'Usage:' install
python3 - "$scratch/log" <<'PY'
import json
from pathlib import Path
import sys
prefix = "OSWIZ_MAC_EVENT "
events = [json.loads(line[len(prefix):]) for line in Path(sys.argv[1]).read_text().splitlines()
          if line.startswith(prefix)]
assert len(events) == 1 and events[0]["stage"] == "failed" and events[0]["progress"] == 0
PY
expect_failure 'Usage:' boot --recovery
expect_failure 'Usage:' boot "$scratch/missing" --unknown
expect_failure 'Usage:' check "$scratch/missing" --recovery
expect_failure 'nonempty regular file' inspect "$scratch/missing.ipsw"
printf 'synthetic data' > "$scratch/fixture.ipsw"
ln -s "$scratch/fixture.ipsw" "$scratch/link.ipsw"
expect_failure 'nonempty regular file' inspect "$scratch/link.ipsw"
if "$bin" capabilities >"$scratch/capabilities"; then
    grep -Fx 'virtualization=supported' "$scratch/capabilities"
else
    [[ $? == 3 ]]
    grep -Fx 'virtualization=unavailable' "$scratch/capabilities"
    echo 'Mac CLI checks passed. Skipping framework tests on this host.'
    exit 0
fi
expect_failure 'oswiz-mac:' inspect "$scratch/fixture.ipsw"
mkdir -m 700 "$scratch/incomplete"
touch "$scratch/incomplete/.lock"
expect_failure 'Installed.plist' check "$scratch/incomplete"
expect_failure 'Installed.plist' boot "$scratch/incomplete"
expect_failure 'Installed.plist' boot "$scratch/incomplete" --recovery
[[ ! -e "$scratch/incomplete/Disk.img" ]]
echo 'Native negative cases passed.'
