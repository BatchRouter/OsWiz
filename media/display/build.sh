#!/usr/bin/env bash
# Build the trusted guest helper into a fresh overlay. Never launch it here.
set -euo pipefail
umask 077
here=$(dirname "$(realpath "$0")")
dir=${1:?Pass a new overlay directory}
mkdir "$dir"
mkdir -p "$dir/usr/local/bin"
cc -O2 -Wall -Wextra -Werror -I "${OSWIZ_X11_HEADERS:-/usr/include}" "$here/link.c" \
    -l:libX11.so.6 -l:libXtst.so.6 -l:libXfixes.so.3 -l:libXdamage.so.1 -o "$dir/usr/local/bin/wiz-link"
cc -O2 -Wall -Wextra -Werror "$here/console.c" -o "$dir/usr/local/bin/wiz-console"
frame=()
if [[ -n ${OSWIZ_WIZ_HEADER:-} ]]; then
    mkdir -p "$dir/usr/local/lib"
    install -m 644 "$OSWIZ_WIZ_HEADER" "$dir/usr/local/lib/libwiz_header.so"
    frame=(-DOSWIZ_WIZ_HEADER -L"$dir/usr/local/lib" -lwiz_header '-Wl,-rpath,$ORIGIN/../lib')
fi
if [[ ${OSWIZ_MAC_WINDOWS:-0} == 1 ]]; then
    cc -std=c11 -O2 -Wall -Wextra -Werror -I "${OSWIZ_X11_HEADERS:-/usr/include}" \
        "$here/../integration/macwindows/viewer.c" "${frame[@]}" -l:libX11.so.6 -o "$dir/usr/local/bin/mac-viewer"
fi
if [[ ${OSWIZ_SURFACES:-0} == 1 ]]; then
    cc -std=c11 -O2 -Wall -Wextra -Werror -I "${OSWIZ_X11_HEADERS:-/usr/include}" \
        "$here/../integration/surfaces.c" "${frame[@]}" -l:libX11.so.6 -o "$dir/usr/local/bin/wiz-surfaces"
fi
