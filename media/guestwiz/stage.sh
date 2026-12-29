#!/bin/bash
# Stage a trusted local Ubuntu Noble x86-64 QEMU runtime. No installation or downloads.
set -euo pipefail
umask 077
prefix=${1:?Pass the package root containing usr/bin and usr/share}
dest=${2:?Pass a new directory for the runtime}
[[ $prefix = /* && $dest = /* && ! -e $dest && ! -L $dest ]]
usr=$prefix/usr
binary=$usr/bin/qemu-system-x86_64
export LC_ALL=C
export LD_LIBRARY_PATH=$usr/lib/x86_64-linux-gnu
"$binary" --version | grep '^QEMU emulator version 8.2.2 '
mkdir -m 700 -- "$dest"
mkdir "$dest/lib" "$dest/share"
cp -L "$binary" "$dest/qemu"
cp -L /lib64/ld-linux-x86-64.so.2 "$dest/loader"
cp -L "$usr/lib/x86_64-linux-gnu/qemu/accel-tcg-x86_64.so" "$dest/lib/"
deps=$(ldd "$binary")
if grep -q 'not found' <<< "$deps"; then
    echo "$deps" >&2
    exit 1
fi
while read -r name path; do
    [[ $name =~ ^lib[A-Za-z0-9._+-]+$ && $path = /* ]]
    cp -L -- "$path" "$dest/lib/$name"
done < <(awk '$2 == "=>" {print $1, $3}' <<< "$deps")
for name in kvmvapic.bin linuxboot_dma.bin; do
    cp -L "$usr/share/qemu/$name" "$dest/share/$name"
done
cp -L "$usr/share/seabios/vgabios-stdvga.bin" "$dest/share/"
env -i "$dest/loader" --inhibit-cache --library-path "$dest/lib" "$dest/qemu" --version
