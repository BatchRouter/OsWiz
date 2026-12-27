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
# These sort after the real Wiz package entries, preserving their positions.
while read -r order profile label; do
    cat > "$tree/share/applications/zz-$order.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$label
Comment=Run the $profile console example in a diskless KernelWiz guest
Exec=termwiz --profile $profile
TryExec=termwiz
Icon=termwiz
Terminal=false
Categories=Utility;
EOF
done <<'APPS'
1 Linux-ELF Linux Primes
2 Windows-PE Win Temperatures
3 Mac-MachO Mac Calendar
APPS
(cd "$tree" && find bin lib share -type f ! -path share/doc/oswiz-suite/SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > share/doc/oswiz-suite/SHA256SUMS)
mv -T "$tree" "$dest"
