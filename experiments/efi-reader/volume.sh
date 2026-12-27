#!/usr/bin/env bash
# Build inside Cargo's private output directory. Never mount or modify a disk.
set -euo pipefail
umask 077
here=$(dirname "$(realpath "$0")")
dir=$(mktemp -d "$(dirname "$1")/efi.XXXXXXXX")
trap 'rm -rf -- "$dir"' EXIT
bash "$here/build.sh" "$dir" "$2"
python3 -B - "$here" "$dir/BOOTX64.EFI" "$1" <<'PY'
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from control import fat
image = fat(Path(sys.argv[2]).read_bytes(), 1)
assert len(image) == 1_474_560
Path(sys.argv[3]).write_bytes(image)
PY
