#!/usr/bin/env bash
# Build the isolated monitor without replacing the normal KernelWiz image.
set -euo pipefail
umask 077
out=${OUT:-out}/monitor
feature=svm-lab
target=x86_64-unknown-none
mkdir -p "$out"
export RUSTFLAGS="-C relocation-model=static"
if [[ -n ${KW_SYSROOT:-} ]]; then export RUSTFLAGS="$RUSTFLAGS --sysroot=$KW_SYSROOT"; fi
case ${EFI_LAB:-} in
    "") ;;
    load) feature+=,svm-reader; out="$out/load" ;;
    start) feature+=,svm-handoff; out="$out/start" ;;
    manager) feature+=,svm-manager; out="$out/manager" ;;
    wim) feature+=,svm-wim; out="$out/wim" ;;
    nt) feature+=,svm-nt; out="$out/nt" ;;
    hpet) feature+=,svm-hpet; out="$out/hpet" ;;
    board) feature+=,svm-board; out="$out/board" ;;
    *) echo "Use EFI_LAB=load, start, manager, wim, board, nt or hpet" >&2; exit 2 ;;
esac
mkdir -p "$out"
cargo build --locked --release --bin kernelwiz --target "$target" --features "$feature"
objcopy -O binary "${CARGO_TARGET_DIR:-target}/$target/release/kernelwiz" "$out/kernelwiz-svm.bin"
sha256sum "$out/kernelwiz-svm.bin"
