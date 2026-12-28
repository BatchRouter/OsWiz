#!/usr/bin/env bash
set -euo pipefail
umask 077
out=${OUT:-out}/media
mkdir -p "$out"
export RUSTFLAGS="-C relocation-model=static"
if [[ -n ${KW_SYSROOT:-} ]]; then export RUSTFLAGS="$RUSTFLAGS --sysroot=$KW_SYSROOT"; fi
target=x86_64-unknown-none
if [[ -n ${EFI_LAB:-} && ${UEFI_PROBE:-} != 1 ]]; then
    echo "Use UEFI_PROBE=1 for the reader lab" >&2
    exit 2
fi
feature=svm-media
if [[ ${DIRECT_MEDIA:-0} == 1 ]]; then
    [[ ${UEFI_PROBE:-0} != 1 && -z ${EFI_LAB:-} ]] || exit 2
    feature=direct-media
    out="$out/direct"
    mkdir -p "$out"
fi
if [[ ${UEFI_PROBE:-0} == 1 ]]; then
    feature=svm-uefi
    out="$out/uefi-probe"
    mkdir -p "$out"
fi
case ${EFI_LAB:-} in
    "") ;;
    load) feature+=,svm-reader; out="$out/load" ;;
    start) feature+=,svm-handoff; out="$out/start" ;;
    *) echo "Use EFI_LAB=load or EFI_LAB=start" >&2; exit 2 ;;
esac
mkdir -p "$out"
cargo build --locked --release --bin kernelwiz --target "$target" --features "$feature"
objcopy -O binary "${CARGO_TARGET_DIR:-target}/$target/release/kernelwiz" "$out/kernelwiz.bin"
sha256sum "$out/kernelwiz.bin"
