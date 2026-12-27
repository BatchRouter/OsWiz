#!/usr/bin/env bash
# Write only a machine-local, ignored bridge. No login or global WSL changes.
set -euo pipefail
umask 077
: "${LAB:?Set LAB to the private workspace containing real/desktop}"
[[ $LAB == /* && -O $LAB && -x $LAB/real/desktop/bin/shellwiz && -f scripts/real-viewer.py ]] || exit 1
mkdir -p out/gui
{
    echo '#!/usr/bin/env bash'
    echo 'set -euo pipefail'
    printf 'export LAB=%q OUT=%q QEMU=%q\n' "$LAB" "${OUT:-$PWD/out}" "${QEMU:-qemu-system-x86_64}"
    if [[ -n ${REAL_STAGE:-} ]]; then printf 'export REAL_STAGE=%q\n' "$REAL_STAGE"; fi
    cat <<'END'
export OSWIZ_ACCEL=tcg
case ${1:-shellwiz} in
    shellwiz-whp) OSWIZ_RENDERER=d3d12 OSWIZ_ACCEL=whp exec python3 scripts/real-viewer.py 2>> "$LAB/real/launch.log" ;;
    shellwiz) OSWIZ_RENDERER=software exec python3 scripts/real-viewer.py 2>> "$LAB/real/launch.log" ;;
    shellwiz-gpu) OSWIZ_RENDERER=d3d12 exec python3 scripts/real-viewer.py 2>> "$LAB/real/launch.log" ;;
    kernelwiz-session) exec python3 scripts/kernel_preview.py --session 2>> "$LAB/real/launch.log" ;;
    kernelwiz-shell) exec python3 scripts/kernel_preview.py 2>> "$LAB/real/launch.log" ;;
    kernelwiz) exec python3 scripts/viewer.py 2>> "$LAB/real/launch.log" ;;
    *) exit 2 ;;
esac
END
} >out/gui/bridge.sh.tmp
mv out/gui/bridge.sh.tmp out/gui/bridge.sh
