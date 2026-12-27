#!/usr/bin/env bash
# Private offline copy for the same Ubuntu 24.04 WSL environment.
# Include only staged programs and display dependencies. Exclude all run directories.
set -euo pipefail
umask 077
stage=${REAL_STAGE:-${LAB:?}/real/desktop}
runtime=$LAB/real/xruntime/root
dest=${1:?Pass a new directory for the viewer and offline payload}
viewer=${2:?Pass the Windows VMWiz executable}
[[ -d $stage && -d $runtime && -f $viewer && ! -e $dest && ! -L $dest ]] || exit 1
(cd "$stage" && sha256sum --quiet -c share/doc/oswiz-suite/SHA256SUMS)
mkdir "$dest"
mkdir -p "$dest/scripts" "$dest/out/gui"
cp scripts/{real-display.sh,real-session.sh,real-viewer.py,viewer.py,whp.py,guest_display.py} "$dest/scripts/"
cp "$viewer" "$dest/VMWiz.exe"
if [[ -n ${WHPWIZ:-} ]]; then
    host=out/gui/whp
    if [[ -f $stage/lib/kernelwiz/hwz.tar ]]; then
        host=out/gui/whp-files
        if [[ $(stat -c %s "$stage/lib/kernelwiz/hwz.tar") -gt 2097152 ]]; then host=out/gui/whp-dynamic; fi
    fi
    if [[ -f $stage/lib/kernelwiz/xeyes.tar ]]; then host=out/gui/whp-graphics; fi
    mkdir "$dest/$host"
    if [[ -f $stage/lib/kernelwiz/hwz.tar ]]; then cp "$stage/lib/kernelwiz/hwz.tar" "$dest/$host/"; fi
    install -m 755 "$WHPWIZ" "$dest/$host/whpwiz.exe"
    cp "$stage/lib/kernelwiz"/{kernelwiz.bin,linux.elf,windows.exe,macos.macho,busybox} "$dest/$host/"
    if [[ -f $stage/lib/kernelwiz/xeyes.tar ]]; then
        for app in xeyes xcalc; do
            mkdir "$dest/$host/$app"
            cp "$dest/$host"/{whpwiz.exe,kernelwiz.bin} "$dest/$host/$app/"
            cp "$stage/lib/kernelwiz/$app.tar" "$dest/$host/$app/x11.tar"
        done
    fi
    (cd "$dest" && find "$host" -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum >WHP-SHA256SUMS)
fi
tar -cf - --owner=0 --group=0 --numeric-owner \
    --transform='flags=r;s,^\./,desktop/,' -C "$stage" . \
    -C "$LAB/real" xruntime/root | gzip -1 > "$dest/desktop.tar.gz"
hash=$(sha256sum "$dest/desktop.tar.gz" | cut -d' ' -f1)
{
    printf '#!/usr/bin/env bash\nset -euo pipefail\numask 077\nexpected=%q\n' "$hash"
    cat <<'END'
[[ $(id -u) != 0 ]] || exit 2
export OSWIZ_ACCEL=tcg
case ${1:-} in
    shellwiz-whp)
        sha256sum --quiet -c WHP-SHA256SUMS
        export OSWIZ_RENDERER=d3d12 OSWIZ_ACCEL=whp ;;
    shellwiz) export OSWIZ_RENDERER=software ;;
    shellwiz-gpu) export OSWIZ_RENDERER=d3d12 ;;
    *) exit 2 ;;
esac
printf '%s  desktop.tar.gz\n' "$expected" | sha256sum --quiet -c -
LAB=$(mktemp -d /var/tmp/oswiz.XXXXXXXX)
export LAB
trap 'rm -rf -- "$LAB"' EXIT
mkdir "$LAB/real"
tar --no-same-owner -xzf desktop.tar.gz -C "$LAB/real"
(cd "$LAB/real/desktop" && sha256sum --quiet -c share/doc/oswiz-suite/SHA256SUMS)
python3 -B scripts/real-viewer.py
END
} > "$dest/out/gui/bridge.sh"
echo "$hash  desktop.tar.gz" > "$dest/SHA256SUMS"
