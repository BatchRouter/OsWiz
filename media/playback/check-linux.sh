#!/bin/bash
# Test the immutable archive contents in a throwaway Linux root on Actions.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_OS:-} == Linux && ${RUNNER_TEMP:-} == /* &&
   ${RUNNER_ARCH:-} == X64 && $EUID -ne 0 ]] || exit 2
cd "$(dirname "$0")"
root=$RUNNER_TEMP/player-root
[[ ! -e $root && ! -L $root ]]
bash stage-linux.sh "$root"
gcc -static -O2 -Wall -Wextra -Werror -std=c11 launch.c -o "$root/launch"
mkdir -m 700 "$root/home/wiz/run"
# Re-encoding on another CPU can change the bytes even with one encoder thread.
[[ ${CLIP_SHA256:-} =~ ^[a-f0-9]{64}$ ]]
install -m 644 "$RUNNER_TEMP/reference/OsWiz-1080p60.mp4" "$root/"
echo "$CLIP_SHA256  $root/OsWiz-1080p60.mp4" | sha256sum -c -
python3 -B -c 'from pathlib import Path; import clip, sys; clip.verify(Path(sys.argv[1]))' "$root/OsWiz-1080p60.mp4"
du -sh "$root"
archive=$RUNNER_TEMP/player.tar.gz
# Package before adding mounts, writable state or logs.
tar --sort=name --mtime=@0 --owner=0 --group=0 -cf - -C "$root" . | gzip -n -5 > "$archive"
truncate -s %512 "$archive"
sha256sum "$archive"
stat -c 'PLAYER_BYTES=%s' "$archive"
sudo chown -R 65534:65534 "$root/home/wiz"
Xvfb :71 -ac -noreset -nolisten tcp -screen 0 1920x1080x24 >"$RUNNER_TEMP/x-server" 2>&1 &
server=$!
mounts=()
cleanup() {
    for ((i=${#mounts[@]}-1;i>=0;i--)); do sudo umount "${mounts[i]}"; done
    kill "$server" 2>/dev/null || true
}
trap cleanup EXIT
mkdir -m 1777 "$root/dev/shm"
for node in null zero random urandom; do
    touch "$root/dev/$node"
    sudo mount --bind "/dev/$node" "$root/dev/$node"
    mounts+=("$root/dev/$node")
done
for node in /proc /tmp/.X11-unix; do
    sudo mount --bind "$node" "$root$node"
    mounts+=("$root$node")
done
kill -0 "$server"
test -S /tmp/.X11-unix/X71
status=0
sudo timeout -k 5s 110s chroot --userspec=65534:65534 "$root" /launch --sample >"$RUNNER_TEMP/vlc.out" 2>&1 || status=$?
if [[ -f $root/tmp/stats ]]; then cat "$root/tmp/stats"; fi
if [[ $status != 0 ]] || ! grep -Eq '^DONE decoded=[1-9][0-9]* displayed=[1-9][0-9]* ' "$root/tmp/stats"; then
    tail -25 "$RUNNER_TEMP/vlc.out"
    if [[ -f $root/tmp/player.log ]]; then grep -Ei 'error|failed' "$root/tmp/player.log" | tail -15; fi
    exit 1
fi
grep -F 'using video decoder module "avcodec"' "$root/tmp/player.log"
grep -F 'using vout display module "xcb_x11"' "$root/tmp/player.log"
grep -F 'EOF reached' "$root/tmp/player.log"
echo OSWIZ_VLC_ROOT=verified
