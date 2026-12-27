#!/usr/bin/env bash
set -euo pipefail
umask 077
out=${OUT:-out}/media
mkdir -p "$out"
export RUSTFLAGS="-C relocation-model=static"
if [[ -n ${KW_SYSROOT:-} ]]; then export RUSTFLAGS="$RUSTFLAGS --sysroot=$KW_SYSROOT"; fi
target=x86_64-unknown-none
feature=svm-media
if [[ ${UEFI_PROBE:-0} == 1 ]]; then
    feature=svm-uefi
    out="$out/uefi-probe"
    mkdir -p "$out"
fi
cargo build --locked --release --bin kernelwiz --target "$target" --features "$feature"
objcopy -O binary "${CARGO_TARGET_DIR:-target}/$target/release/kernelwiz" "$out/kernelwiz.bin"
sha256sum "$out/kernelwiz.bin"
