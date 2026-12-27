#!/usr/bin/env bash
# The Linux reference is only run when explicitly requested.
set -euo pipefail
mode=${1:-smoke}
case "$mode" in
  linux-console|linux-smoke|windows) exec bash scripts/boot-linux.sh "${mode#linux-}" ;;
  console|smoke) ;;
  *) echo "Use console, smoke, linux-console, linux-smoke or windows" >&2; exit 2 ;;
esac
image="${OUT:-out}/kernelwiz.bin"
[[ -s $image ]] || { echo "Build KernelWiz with bash scripts/build.sh" >&2; exit 1; }
case "${ACCEL:-tcg}" in
  tcg) cpu=Nehalem ;;
  kvm) cpu=host ;;
  *) echo 'Use ACCEL=tcg or ACCEL=kvm' >&2; exit 2 ;;
esac
vm=("${QEMU:-qemu-system-x86_64}" -no-user-config -nodefaults -no-reboot
    -display none -serial stdio -monitor none -nic none -m 64 -smp 1
    -accel "${ACCEL:-tcg}" -cpu "$cpu" -device isa-debug-exit,iobase=0xf4,iosize=4
    -kernel "$image")
if [[ $mode == smoke ]]; then
    exec timeout "${TIMEOUT:-45}s" python3 -u tests/console.py "${vm[@]}"
fi
rc=0
"${vm[@]}" || rc=$?
if [[ $rc != 33 ]]; then echo "Unexpected QEMU exit $rc" >&2; exit 1; fi
