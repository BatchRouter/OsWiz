#!/usr/bin/env bash
# Build the three bundled console applications with the LLVM cross toolchain.
set -euo pipefail
out=$(realpath -m "${1:?Usage: bash apps/build.sh OUTPUT_DIRECTORY}")
src=$(dirname "$(realpath "$0")")
mkdir -p "$out"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$src"

# Keep the binaries freestanding, including when the build host enables PIE
# or SIMD by default. The current kernel saves integer register state only.
cflags=(-std=c11 -Oz -Wall -Wextra -Werror -ffreestanding -fno-stack-protector
        -fno-asynchronous-unwind-tables -fno-unwind-tables -fno-ident
        -mgeneral-regs-only -mno-red-zone -nostdinc)
clang --target=x86_64-linux-gnu "${cflags[@]}" -fno-pie -c primes.c -o "$tmp/primes.o"
ld.lld -static -s --image-base=0x400000 -z separate-code -z noexecstack \
    -e _start -o "$out/linux.elf" "$tmp/primes.o"

clang --target=x86_64-pc-windows-msvc "${cflags[@]}" -c temperatures.c -o "$tmp/temperatures.obj"
lld-link /lib /def:kernel32.def /machine:x64 "/out:$tmp/kernel32.lib"
lld-link /nodefaultlib /subsystem:console /machine:x64 /entry:start /fixed /base:0x400000 \
    /timestamp:0 "/out:$out/windows.exe" "$tmp/temperatures.obj" "$tmp/kernel32.lib"

clang --target=x86_64-apple-macos11 "${cflags[@]}" -c calendar.c -o "$tmp/calendar.o"
ld64.lld -arch x86_64 -platform_version macos 11.0 11.0 -e _start -no_uuid \
    -needed_library libSystem.tbd -o "$out/macos.macho" "$tmp/calendar.o"

# Standalone path test. Never included as a desktop app.
clang --target=x86_64-pc-windows-msvc "${cflags[@]}" -c paths.c -o "$tmp/paths.obj"
lld-link /nodefaultlib /subsystem:console /machine:x64 /entry:start /fixed /base:0x400000 \
    /timestamp:0 "/out:$out/paths.exe" "$tmp/paths.obj" "$tmp/kernel32.lib"
