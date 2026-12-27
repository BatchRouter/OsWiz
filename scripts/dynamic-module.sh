#!/usr/bin/env bash
# Private diskless lab. Use the same verified ELF bytes as the staged Linux desktop.
set -euo pipefail
umask 077
stage=${REAL_STAGE:?Set REAL_STAGE to the verified desktop}
dest=${1:?Pass a new directory}
app=${2:-hwz}
case "$app" in hwz|shellwiz|filewiz|keywiz) ;; *) exit 2 ;; esac
[[ ! -e $dest && ! -L $dest && $(id -u) != 0 ]] || exit 1
(cd "$stage" && sha256sum --quiet -c share/doc/oswiz-suite/SHA256SUMS)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
libs=(ld-linux-x86-64.so.2 libgcc_s.so.1 libm.so.6 libc.so.6)
install -m 755 "$stage/bin/$app" "$tmp/$app"
for lib in "${libs[@]}"; do
    install -m 755 "/lib/x86_64-linux-gnu/$lib" "$tmp/$lib"
done
printf 'Hello from KernelWiz\n' > "$tmp/message.txt"
: > "$tmp/empty.txt"
chmod 644 "$tmp/"*.txt
mkdir "$dest"
cp /usr/share/doc/libc6/copyright "$dest/libc6-copyright"
cp /usr/share/doc/libgcc-s1/copyright "$dest/libgcc-s1-copyright"
dpkg-query -W libc6 libgcc-s1 > "$dest/packages.tsv"
(cd "$tmp" && sha256sum "$app" "${libs[@]}") > "$dest/inputs.sha256"
tar --format=ustar --owner=0 --group=0 --mtime=@0 -cf "$dest/$app.tar" -C "$tmp" "$app" message.txt empty.txt "${libs[@]}"
[[ $(stat -c %s "$dest/$app.tar") -le 50331648 ]]
(cd "$dest" && sha256sum "$app.tar" inputs.sha256 packages.tsv *-copyright > SHA256SUMS)
cat "$dest/inputs.sha256"
