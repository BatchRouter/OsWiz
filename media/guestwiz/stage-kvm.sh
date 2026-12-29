#!/bin/bash
# Extract signed Ubuntu modules into a new private build directory.
# Never install or load a module on this machine.
set -euo pipefail
umask 077
export LC_ALL=C
deb=${1:?Pass linux-modules-6.8.0-163-generic_6.8.0-163.163_amd64.deb}
dest=${2:?Pass a new directory for the modules}
[[ $deb = /* && -f $deb && ! -L $deb && $dest = /* && ! -e $dest && ! -L $dest ]]
expected=7eda16f101366c8601cea9b60f33ae8c629c13bd6336830f5ecb2809c6bb22ad
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cp -- "$deb" "$work/modules.deb"
cd "$work"
echo "$expected  modules.deb" | sha256sum --check -
base=./lib/modules/6.8.0-163-generic/kernel
case ${3-kvm} in
    kvm) paths=(virt/lib/irqbypass arch/x86/kvm/kvm drivers/crypto/ccp/ccp
                arch/x86/kvm/kvm-amd arch/x86/kvm/kvm-intel) ;;
    ata) paths=(drivers/ata/libahci drivers/ata/ahci) ;;
    *) echo "Choose kvm or ata" >&2; exit 2 ;;
esac
files=()
for path in "${paths[@]}"; do
    files+=("$base/$path.ko.zst")
done
dpkg-deb --fsys-tarfile modules.deb | tar -xf - -- "${files[@]}"
mkdir -m 700 -- "$dest"
for path in "${files[@]}"; do
    name=${path##*/}
    zstd -qd --output-dir-flat="$dest" -- "$path"
    test -s "$dest/${name%.zst}"
done
