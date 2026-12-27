#!/usr/bin/env bash
# Ubuntu 24.04 amd64, using configured signed APT indices. No package installation.
set -euo pipefail
umask 077
path=${1:?Pass a new private directory under /var/tmp}
[[ $(id -u) != 0 && $(realpath -m "$path") == /var/tmp/* ]] || exit 2
mkdir -m 700 -- "$path"
cd "$path"
export LC_ALL=C TMPDIR=$PWD
package=tigervnc-viewer=1.13.1+dfsg-2build2
apt-get -s --no-install-recommends install "$package" > dependencies.log
mapfile -t missing < <(awk '/^Inst / && $2 != "tigervnc-viewer" {print $2}' dependencies.log)
apt-get download "$package" "${missing[@]}"
printf '%s  %s\n' 0330422f825d4f3962937120801c7be1b8dcc3f25225bdbe8754f782db1e4802 \
    tigervnc-viewer_1.13.1+dfsg-2build2_amd64.deb | sha256sum -c -
mkdir root
for package in ./*.deb; do dpkg-deb -x "$package" root; done
printf 'export OSWIZ_VIEWER_ROOT=%q\n' "$PWD/root"
