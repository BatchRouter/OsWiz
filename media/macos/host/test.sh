#!/bin/bash
# No downloads, restore operations, VM starts, or privileged commands.
set -euo pipefail
cd "$(dirname "$0")"
bash -n build.sh
python3 - <<'PY'
import plistlib
from pathlib import Path
assert plistlib.loads(Path("Virtualization.entitlements").read_bytes()) == {
    "com.apple.security.virtualization": True,
}
PY

if [[ $(uname -s) != Darwin || $(uname -m) != arm64 ]]; then
    if bash build.sh /unavailable 2>&1; then
        echo 'Unexpectedly accepted a non-Mac host.' >&2
        exit 1
    else
        [[ $? == 2 ]]
    fi
    echo 'Host guard and entitlement passed. Skipping native Mac checks.'
    exit 0
fi

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
bash build.sh "$scratch/bin"
bin="$scratch/bin/oswiz-mac"
expect_failure() {
    local phrase=$1
    shift
    if "$bin" "$@" >"$scratch/log" 2>&1; then
        echo 'Unexpected success.' >&2
        exit 1
    fi
    grep -F "$phrase" "$scratch/log"
}
expect_failure 'Usage:' install
expect_failure 'nonempty regular file' inspect "$scratch/missing.ipsw"
printf 'synthetic data' > "$scratch/fixture.ipsw"
ln -s "$scratch/fixture.ipsw" "$scratch/link.ipsw"
expect_failure 'nonempty regular file' inspect "$scratch/link.ipsw"
if "$bin" inspect "$scratch/fixture.ipsw"; then
    echo 'Unexpectedly accepted invalid media.' >&2
    exit 1
fi
mkdir -m 700 "$scratch/incomplete"
touch "$scratch/incomplete/.lock"
expect_failure 'Installed.plist' boot "$scratch/incomplete"
[[ ! -e "$scratch/incomplete/Disk.img" ]]
echo 'Native negative cases passed.'
