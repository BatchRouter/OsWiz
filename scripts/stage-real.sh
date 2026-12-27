#!/usr/bin/env bash
# Assemble the upstream apps without installing packages in the build environment.
set -euo pipefail
umask 077
real=${LAB:?Set LAB to a private Linux workspace}/real
suite=${WIZ_SUITE:-$real/suite}
deb=${1:?Pass shellwiz-linux-x64.deb from the pinned dev run}
dest=${REAL_STAGE:-$real/desktop}
case ${SHELLWIZ_PROFILE:-candidate} in
    candidate)
        digest=1505827f72a198d477c8e7d3a3863f58fec83dfc26c51d6e7c152d3869a80582
        revision=b97247a40f7323b2931dca0e81c58c2194926925
        build=pr123-52108819329 ;;
    dev)
        digest=b4286ad2e67fdd10aea6e1cc40e600ac452a126b5201fcc9565f6bff27b8624d
        revision=c88f689e0044bc3d4fb2923adde9485d4c9463e2
        build=dev-52103830508 ;;
    *) exit 2 ;;
esac
[[ $(id -u) != 0 && ! -e $dest && ! -L $dest ]] || { echo 'Use a new private destination as a regular user' >&2; exit 1; }
printf '%s  %s\n' "$digest" "$deb" | sha256sum -c -
(cd "$suite" && sha256sum --quiet -c usr/share/doc/oswiz-suite/SHA256SUMS)
temp=$(mktemp -d "$real/assemble.XXXXXXXX")
trap 'rm -rf -- "$temp"' EXIT
dpkg-deb -x "$deb" "$temp/pkg"
pkg="$temp/pkg/usr"
app="$temp/desktop"
cp -a "$suite/usr" "$app"
# Only the X11 application is needed here. Never register sessions, unlock
# services, greeters, or package hooks with the host.
install -m 755 "$pkg/bin/shellwiz" "$app/bin/"
for f in shellwiz shellwiz-files shellwiz-view; do
    install -m 644 "$pkg/share/applications/$f.desktop" "$app/share/applications/"
done
cp -a "$pkg/share/icons/." "$app/share/icons/"
cp -a "$pkg/share/doc/shellwiz" "$app/share/doc/"
sed -i 's|^Exec=/usr/lib/exewiz/|Exec=/opt/wiz/lib/exewiz/|' "$app/share/applications/com.batchrouter.ExeWiz.desktop"
# Record the exact executable inventory after relocating the desktop entry.
report=share/doc/oswiz-suite
printf 'ShellWiz\t%s\t%s\tshellwiz-linux-x64.deb\t%s\n' "$build" "$revision" "$digest" >> "$app/$report/sources.tsv"
(cd "$app" && find bin lib share -type f ! -path "$report/SHA256SUMS" -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > "$report/SHA256SUMS")
mv -T "$app" "$dest"
echo "Staged the Linux desktop at $dest"
