#!/usr/bin/env bash
# Add the private diskless execution lab to a fresh copy of the Linux desktop.
set -euo pipefail
umask 077
src=${REAL_STAGE:?Set REAL_STAGE to the verified upstream desktop}
dest=${1:?Pass a new Linux staging directory}
q=${QEMU_BUNDLE:?Set QEMU_BUNDLE to an extracted QEMU directory}
out=${OUT:-out}
[[ -d $src && -x $q/qemu && ! -e $dest && ! -L $dest ]] || exit 1
(cd "$src" && sha256sum --quiet -c share/doc/oswiz-suite/SHA256SUMS)
bash scripts/build.sh
bash apps/build.sh "$out/modules"
cargo build --locked --release --manifest-path native/runwiz/Cargo.toml
temp=$(mktemp -d "$(dirname "$dest")/runwiz.XXXXXXXX")
trap 'rm -rf -- "$temp"' EXIT
cp -a "$src" "$temp/desktop"
tree=$temp/desktop
guest=$tree/lib/kernelwiz
mkdir "$guest"
install -m 755 "${CARGO_TARGET_DIR:-native/runwiz/target}/release/runwiz" "$tree/bin/"
install -m 755 "$q/qemu" "$guest/qemu"
cp -a "$q/lib" "$q/firmware" "$guest/"
install -m 644 "$out/kernelwiz.bin" "$out/modules"/{linux.elf,windows.exe,macos.macho} "$guest/"
cat > "$guest/profiles.json" <<'JSON'
{
  "custom": [
    {"name":"Linux-ELF","exe":"/opt/wiz/bin/runwiz","args":["linux"]},
    {"name":"Windows-PE","exe":"/opt/wiz/bin/runwiz","args":["windows"]},
    {"name":"Mac-MachO","exe":"/opt/wiz/bin/runwiz","args":["mac"]}
  ]
}
JSON
if [[ -n ${BUSYBOX_STATIC:-} ]]; then
    # Alpine v3.22 main x86_64 busybox-static 1.37.0-r24. Local test only.
    printf '%s  %s\n' 5493562116f854d59f948e56c16f747a57dd9c8f6382e02015dfb79b0f5f86a9 "$BUSYBOX_STATIC" | sha256sum -c -
    install -m 644 "$BUSYBOX_STATIC" "$guest/busybox"
    printf 'BusyBox\t1.37.0-r24\te5808491252be4fa64843c0390813fd8d33edb40\tbin/busybox.static\t%s\n' \
      "$(sha256sum "$guest/busybox" | cut -d' ' -f1)" >> "$tree/share/doc/oswiz-suite/sources.tsv"
    python3 - "$guest/profiles.json" <<'PYTHON'
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
settings = json.loads(path.read_text())
settings["custom"].append(dict(name="BusyBox", exe="/opt/wiz/bin/runwiz", args=["busybox"]))
path.write_text(json.dumps(settings))
PYTHON
fi
terminal_icon=termwiz
if [[ -f $tree/share/applications/com.batchrouter.TermWiz.desktop ]]; then terminal_icon=com.batchrouter.TermWiz; fi
if [[ -n ${HASHWIZ_DYNAMIC:-} ]]; then
    [[ -z ${HASHWIZ_MODULE:-} ]] || { echo "Select only one HashWiz profile" >&2; exit 1; }
    REAL_STAGE="$src" bash scripts/dynamic-module.sh "$temp/packaged" hwz
    install -m 644 "$temp/packaged/hwz.tar" "$guest/hwz.tar"
    mkdir "$tree/share/doc/hashwiz/kernelwiz"
    cp "$temp/packaged"/{inputs.sha256,packages.tsv,*-copyright} "$tree/share/doc/hashwiz/kernelwiz/"
    printf 'HashWiz CLI\tglibc\t%s\thwz.tar\t%s\n' \
        "$(awk -F '\t' '$1=="HashWiz" {print $3}' "$tree/share/doc/oswiz-suite/sources.tsv")" \
        "$(sha256sum "$guest/hwz.tar" | cut -d' ' -f1)" >> "$tree/share/doc/oswiz-suite/sources.tsv"
elif [[ -n ${HASHWIZ_MODULE:-} ]]; then
    (cd "$HASHWIZ_MODULE" && sha256sum --quiet -c SHA256SUMS)
    install -m 644 "$HASHWIZ_MODULE/hwz.tar" "$guest/hwz.tar"
    mkdir "$tree/share/doc/hashwiz/kernelwiz"
    cp "$HASHWIZ_MODULE"/{LICENSE,NOTICE,Cargo.lock,README.md} "$tree/share/doc/hashwiz/kernelwiz/"
    printf 'HashWiz CLI\tmusl\t796f4455235f6dfd1c77b053464cecbb31c08632\thwz.tar\t%s\n' \
        "$(sha256sum "$guest/hwz.tar" | cut -d' ' -f1)" >> "$tree/share/doc/oswiz-suite/sources.tsv"
fi
if [[ -f $guest/hwz.tar ]]; then
    python3 - "$guest/profiles.json" <<'PYTHON'
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
settings = json.loads(path.read_text())
settings["custom"].append(dict(name="HashWiz-CLI", exe="/opt/wiz/bin/runwiz", args=["hwz"]))
path.write_text(json.dumps(settings))
PYTHON
fi
if [[ ${KERNELWIZ_X11:-0} == 1 ]]; then
    [[ -n ${HASHWIZ_DYNAMIC:-} && -f $guest/busybox ]] || exit 1
    for app in xeyes xcalc; do
        python3 scripts/display-module.py "$app" "$guest/$app.tar"
        printf '%s\t7.7+11build3\tubuntu-24.04\t%s.tar\t%s\n' "$app" "$app" \
            "$(sha256sum "$guest/$app.tar" | cut -d' ' -f1)" >> "$tree/share/doc/oswiz-suite/sources.tsv"
    done
    install -m 644 "$LAB/real/xruntime/root/usr/share/doc/x11-apps/copyright" "$tree/share/doc/oswiz-suite/x11-apps-copyright"
fi
# These sort after the real Wiz package entries, preserving their positions.
while read -r order profile label; do
    if [[ $profile == BusyBox && ! -f $guest/busybox ]]; then continue; fi
    if [[ $profile == HashWiz-CLI && ! -f $guest/hwz.tar ]]; then continue; fi
    icon=$terminal_icon
    if [[ $profile == HashWiz-CLI ]]; then icon=com.batchrouter.HashWiz; fi
    cat > "$tree/share/applications/zz-$order.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$label
Comment=Run the $profile console example in a diskless KernelWiz guest
Exec=termwiz --profile $profile
TryExec=termwiz
Icon=$icon
Terminal=false
Categories=Utility;
EOF
done <<'APPS'
1 Linux-ELF Linux Primes
2 Windows-PE Win Temperatures
3 Mac-MachO Mac Calendar
4 BusyBox BusyBox
5 HashWiz-CLI HashWiz CLI
APPS
(cd "$tree" && find bin lib share -type f ! -path share/doc/oswiz-suite/SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > share/doc/oswiz-suite/SHA256SUMS)
mv -T "$tree" "$dest"
