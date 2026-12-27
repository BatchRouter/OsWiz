#!/usr/bin/env bash
set -euo pipefail
out=${OUT:-out}
target=x86_64-unknown-none
mkdir -p "$out"
export RUSTFLAGS="-C relocation-model=static"
if [[ -n ${KW_SYSROOT:-} ]]; then export RUSTFLAGS="$RUSTFLAGS --sysroot=$KW_SYSROOT"; fi
cargo build --locked --release --bin kernelwiz --target "$target"
elf="${CARGO_TARGET_DIR:-target}/$target/release/kernelwiz"
objcopy -O binary "$elf" "$out/kernelwiz.bin"
sha256sum "$out/kernelwiz.bin"
