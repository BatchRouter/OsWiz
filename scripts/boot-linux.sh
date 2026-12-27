#!/usr/bin/env bash
set -euo pipefail
mode=${1:-smoke}
out=${OUT:-out}
image="$out/oswiz.cpio"
ram=256
case "$mode" in
  smoke|console) ;;
  windows) image="$out/windows.cpio"; ram=3072 ;;
  *) echo "Use smoke, console or windows" >&2; exit 2 ;;
esac
accel=${ACCEL:-tcg}
case "$accel" in
  tcg) cpu=Nehalem ;;
  kvm) cpu=host ;;
  *) echo "ACCEL must be kvm or tcg" >&2; exit 2 ;;
esac
cmd=("${QEMU:-qemu-system-x86_64}" -accel "$accel" -cpu "$cpu" -m "$ram" -smp 2
     -no-user-config -nodefaults -display none -serial stdio -monitor none -no-reboot
     -nic none -kernel "${KERNEL:?Set KERNEL to a readable kernel image}" -initrd "$image"
     -append "console=ttyS0,115200 quiet panic=-1 rdinit=/init oswiz.mode=$mode")
if [[ "$mode" == console ]]; then exec "${cmd[@]}"; fi
log="$out/$mode.log"
timeout "${TIMEOUT:-480}s" "${cmd[@]}" </dev/null | stdbuf -o0 tr -d '\r' | tee "$log"
grep -Fxq 'OSWIZ_ELF_OK uid=1000 exit=0' "$log"
grep -Fxq OSWIZ_READY "$log"
if [[ "$mode" == windows ]]; then grep -Fxq 'OSWIZ_PE_EVENT_OK exit=37' "$log"; fi
grep -Fxq OSWIZ_DONE "$log"
if grep -Eq 'OSWIZ_FAIL|Kernel panic|BUG:|Oops:' "$log"; then exit 1; fi
