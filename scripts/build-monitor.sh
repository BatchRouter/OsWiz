#!/usr/bin/env bash
# Build the isolated monitor without replacing the normal KernelWiz image.
set -euo pipefail
umask 077
out=${OUT:-out}/monitor
target=x86_64-unknown-none
mkdir -p "$out"
export RUSTFLAGS="-C relocation-model=static"
if [[ -n ${KW_SYSROOT:-} ]]; then export RUSTFLAGS="$RUSTFLAGS --sysroot=$KW_SYSROOT"; fi
cargo build --locked --release --bin kernelwiz --target "$target" --features svm-lab
objcopy -O binary "${CARGO_TARGET_DIR:-target}/$target/release/kernelwiz" "$out/kernelwiz-svm.bin"
sha256sum "$out/kernelwiz-svm.bin"
