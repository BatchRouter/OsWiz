#!/bin/bash
# Build the diskless X11 fixture from Ubuntu packages on the hosted runner.
set -euo pipefail
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
unset LD_LIBRARY_PATH LD_PRELOAD
[[ ${GITHUB_ACTIONS:-} == true && ${ImageOS:-} == ubuntu24 &&
   ${RUNNER_ARCH:-} == X64 && ${RUNNER_TEMP:-} == /* &&
   ( $# == 1 || ( $# == 2 && $2 == --video ) ) &&
   $1 == "$RUNNER_TEMP/guest" && ! -e $1 && ! -L $1 ]] ||
    { echo "Expected ubuntu-24.04 x64 Actions and a new RUNNER_TEMP/guest" >&2; exit 1; }
src=$(cd -- "$(dirname -- "$0")" && pwd -P)
umask 077
work=$(mktemp -d "$RUNNER_TEMP/mac-live.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cd "$work"
export TMPDIR=$work
mkdir output
umask 022
root=$work/root
mkdir -p "$root"/{bin,dev,etc,proc,sys,run,usr/bin,usr/share/X11,var,tmp,modules}
chmod 1777 "$root/tmp"
ln -s /run "$root/var/run"
printf 'root:x:0:0:root:/root:/bin/sh\nnobody:x:65534:65534:nobody:/tmp:/bin/false\n' > "$root/etc/passwd"
printf 'root:x:0:\nnogroup:x:65534:\n' > "$root/etc/group"
install -m 755 "$src/init" "$root/init"
install -m 755 /bin/busybox "$root/bin/"
/bin/busybox --list | while read -r applet; do
    [[ $applet == busybox ]] || ln -s busybox "$root/bin/$applet"
done
for applet in sh insmod mount; do test -x "$root/bin/$applet"; done

flags=(-std=c11 -O2 -Wall -Wextra -Werror)
programs=("$root/bin/mac-viewer" "$root/bin/relay")
if [[ ${2:-} == --video ]]; then
    flags+=(-DOW_VIDEO_MAC)
    media=$src/../../..
    mkdir -p "$root/lib"
    install -m 755 "$media/setupwiz/target/debug/libwiz_header.so" "$root/lib/"
    gcc "${flags[@]}" "$media/playback/surface.c" -o "$root/bin/mac-viewer" \
        -L"$root/lib" '-Wl,-rpath,$ORIGIN/../lib' -lwiz_header -lX11
else
    gcc "${flags[@]}" "$src/../viewer.c" -o "$root/bin/mac-viewer" -lX11
    gcc "${flags[@]}" "$src/observe.c" -o "$root/bin/observe" -lX11 -lXtst
    programs+=("$root/bin/observe")
fi
gcc "${flags[@]}" "$src/relay.c" -o "$root/bin/relay" -lX11
install -m 755 /usr/bin/{Xvfb,xkbcomp} "$root/usr/bin/"
cp -a /usr/share/X11/xkb "$root/usr/share/X11/"
mkdir -p "$root/var/lib/xkb"
chmod 1777 "$root/var/lib/xkb"
ldd "${programs[@]}" "$root"/usr/bin/* > libraries
awk '/=> not found/ {exit 1} $2 == "=>" {print $3} $1 ~ /^\// && NF == 2 {print $1}' libraries |
    sort -u | while read -r lib; do
        [[ $lib != "$root/bin/../lib/libwiz_header.so" && $lib != "$root/lib/libwiz_header.so" ]] || continue
        [[ $lib == /lib*/* || $lib == /usr/lib*/* ]]
        install -D -m 755 "$lib" "$root$lib"
    done
test -x "$root/lib64/ld-linux-x86-64.so.2"

# Resolve the archive ABI, independent of the runner's Azure kernel.
image=$(apt-cache depends linux-image-virtual |
    awk '$1 == "Depends:" && $2 ~ /^linux-image-[0-9].*-generic$/ {print $2}')
abi=${image#linux-image-}
[[ $abi =~ ^[0-9.]+-[0-9]+-generic$ ]]
apt-get download "$image" "linux-modules-$abi"
for deb in *.deb; do dpkg-deb -x "$deb" kernel; done
install -m 600 "kernel/boot/vmlinuz-$abi" output/vmlinuz
base=$work/kernel
if [[ -d kernel/usr/lib/modules/$abi ]]; then base=$base/usr; fi
depmod -b "$base" "$abi"
mkdir empty-config
printf '#!/bin/sh\nset -e\n' > "$root/modules.sh"
for driver in virtio_pci virtio_console; do
    modprobe -C "$work/empty-config" -d "$base" -S "$abi" --show-depends "$driver"
done > drivers
awk '$1 == "insmod" && !seen[$2]++ {print $2}' drivers |
    while read -r path; do
        name=${path##*/}
        name=${name%.zst}
        [[ $name =~ ^[a-zA-Z0-9_-]+\.ko$ ]]
        if [[ $path == *.zst ]]; then
            zstd -dc "$path" > "$root/modules/$name"
        else
            cp "$path" "$root/modules/$name"
        fi
        printf 'insmod /modules/%s\n' "$name" >> "$root/modules.sh"
    done
chmod 755 "$root/modules.sh"
(cd "$root" && find . -print0 | cpio --null -o -H newc --owner=0:0 | gzip -1n) > output/initrd.gz
mv -T output "$1"
