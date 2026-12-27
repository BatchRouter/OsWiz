#!/usr/bin/env bash
set -euo pipefail
out=${OUT:-out}
target=x86_64-unknown-linux-gnu
mkdir -p "$out"
RUSTFLAGS="-C target-feature=+crt-static" cargo build --manifest-path linux/Cargo.toml --release --locked --target "$target"
init="${CARGO_TARGET_DIR:-linux/target}/$target/release/oswiz-init"
if readelf -l "$init" | grep -q INTERP; then echo 'init must be static' >&2; exit 1; fi
python3 scripts/image.py "$init" "$out/oswiz.cpio"
sha256sum "$out/oswiz.cpio"
