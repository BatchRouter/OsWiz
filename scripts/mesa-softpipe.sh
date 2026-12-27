#!/usr/bin/env bash
# Build the pinned upstream Mesa Xlib driver without LLVM in a fresh private directory.
set -euo pipefail
umask 077
source_tar=$(realpath "${1:?Pass the local mesa-25.2.8.tar.xz file}")
build=${2:?Pass a new private build directory}
printf '%s  %s\n' 097842f3e49d996868b38688db87b006f7d4541e93ce86d2f341d8b3e7be7c93 "$source_tar" | sha256sum -c -
mkdir "$build"
cd "$build"
tar --no-same-owner -xf "$source_tar"
meson setup build mesa-25.2.8 --buildtype=release -Doptimization=2 \
    -Dplatforms=x11 -Dglx=xlib -Degl=disabled -Dgbm=disabled \
    -Dgallium-drivers=softpipe -Dllvm=disabled -Dvulkan-drivers= \
    -Dgles1=disabled -Dgles2=disabled -Dshared-glapi=disabled -Dglvnd=disabled \
    -Dglx-direct=false -Dglx-read-only-text=false -Dvideo-codecs= \
    -Dgallium-va=disabled -Dshader-cache=disabled --wrap-mode=nodownload
ninja -C build -j "${JOBS:-4}"
strip --strip-unneeded -o libGL.so.1 build/src/gallium/targets/libgl-xlib/libGL.so.1
cp mesa-25.2.8/docs/license.rst MESA-LICENSE.rst
sha256sum libGL.so.1
