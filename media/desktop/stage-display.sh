#!/bin/bash
# Extract a local QEMU VGA console. No installation, module loading or root required.
set -euo pipefail
umask 077
export LC_ALL=C
source_dir=${1:?Pass the directory of Ubuntu amd64 packages named PACKAGE.deb}
dest=${2:?Pass a new directory for the display files}
[[ $source_dir = /* && -d $source_dir && $dest = /* && ! -e $dest && ! -L $dest ]]
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
mkdir files
while read -r hash package; do
    cp -- "$source_dir/$package.deb" "$package.deb"
    echo "$hash  $package.deb" | sha256sum --check -
    case $package in
        linux-modules-*) ;;
        *) dpkg-deb -x "$package.deb" files ;;
    esac
done <<'PACKAGES'
7eda16f101366c8601cea9b60f33ae8c629c13bd6336830f5ecb2809c6bb22ad linux-modules-6.8.0-163-generic
d4bdc8ebb830ee67ac1406d760e52e4b81516be41d323a67bd6f7987fc50e0b6 linux-modules-extra-6.8.0-163-generic
75e1cfb00bdba255ddba089c9ef0f45e56a3665a483ed8fbcee80f29046c11ba xserver-xorg-core
a9c682a1dc1204c02fef50d5d3213d63f8c47d6f5748a513130bacda8eee5e93 xserver-xorg-input-evdev
a14b1ea7b3220a063458590734920879cec8431b4fc5160eb0f044dfb8d76515 libevdev2
fa86080d67defabc076ead97d86ccff14c906d21fe4cc1625ba73a8cf8022dfa libmtdev1t64
bab9dc308d71f6a5d7b91a50503ff3de70d49bcdad5e3aacfcbf951c88bb9260 libudev1
73215b31e1585e042aa2b9dc97cf4dfcfc6287fb0f6eca8bcab0b1f30a51c8e7 libxcvt0
PACKAGES
base=./lib/modules/6.8.0-163-generic/kernel/drivers
dpkg-deb --fsys-tarfile linux-modules-6.8.0-163-generic.deb |
    tar -xf - -- "$base/input/mouse/psmouse.ko.zst" "$base/gpu/drm/ttm/ttm.ko.zst" \
        "$base/gpu/drm/drm_ttm_helper.ko.zst" "$base/gpu/drm/drm_vram_helper.ko.zst"
dpkg-deb --fsys-tarfile linux-modules-extra-6.8.0-163-generic.deb |
    tar -xf - -- "$base/gpu/drm/tiny/bochs.ko.zst"
mkdir -m 700 -- "$dest"
find "$base" -name '*.ko.zst' -exec zstd -qd --output-dir-flat="$dest" -- {} +
cd files/usr/lib
cp -L -- xorg/Xorg xorg/modules/{drivers/modesetting_drv,input/evdev_drv,extensions/libglx,libshadow,libshadowfb}.so \
    x86_64-linux-gnu/{libevdev.so.2,libmtdev.so.1,libudev.so.1,libxcvt.so.0} "$dest/"
