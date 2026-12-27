#!/usr/bin/env bash
set -euo pipefail
umask 077
here=$(dirname "$(realpath "$0")")
out=$(realpath "${1:?Pass an existing private output directory}")
[[ -d $out && -O $out && ! -e $out/BOOTX64.EFI ]] || exit 2
export TMPDIR="$out"
flags=()
case ${2:-read} in
    read) ;;
    load) flags=(-DREADER_LOAD) ;;
    start) flags=(-DREADER_LOAD -DREADER_START) ;;
    board) flags=(-DREADER_LOAD -DREADER_START -DREADER_BOARD -I"$OUT_DIR") ;;
    *) exit 2 ;;
esac
gcc "${flags[@]}" -m64 -std=c11 -Wall -Wextra -Werror -Os -ffreestanding -fshort-wchar \
    -fno-ident -fpie -fno-stack-protector -fno-asynchronous-unwind-tables -fno-unwind-tables \
    -mno-red-zone -maccumulate-outgoing-args -fcf-protection=none \
    -c "$here/reader.c" -o "$out/reader.o"
ld -mi386pep --subsystem 10 --entry efi_main --image-base 0x100000 \
    --no-insert-timestamp --enable-reloc-section -s -o "$out/BOOTX64.EFI" "$out/reader.o"
