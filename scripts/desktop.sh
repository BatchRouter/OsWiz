#!/usr/bin/env bash
set -euo pipefail
out=${OUT:-out}
image="$out/oswiz.bin"
[[ -s $image ]] || { echo "Build the desktop with bash scripts/build-desktop.sh" >&2; exit 1; }
case "${ACCEL:-tcg}" in
  tcg) cpu=Nehalem ;;
  kvm) cpu=host ;;
  *) echo 'Use ACCEL=tcg or ACCEL=kvm' >&2; exit 2 ;;
esac
rc=0
"${QEMU:-qemu-system-x86_64}" -no-user-config -nodefaults -no-reboot \
    -name "OsWiz - KernelWiz - Native apps" -display sdl,gl=off,show-cursor=off \
    -serial "file:$out/desktop-$$.log" -monitor none -nic none -m 64 -smp 1 \
    -accel "${ACCEL:-tcg}" -cpu "$cpu" -device VGA -device virtio-tablet-pci,disable-legacy=on \
    -device isa-debug-exit,iobase=0xf4,iosize=4 -kernel "$image" || rc=$?
# Closing SDL's window returns 0. KernelWiz's orderly shutdown returns 33.
if [[ $rc != 33 && $rc != 0 ]]; then echo "Unexpected QEMU exit $rc" >&2; exit 1; fi
