#!/bin/sh
# Runs only on the dedicated, diskless playback desktop. Use the same
# authored package and clip that passed the independent chroot check.
set -eu
[ -f /etc/kw-desktop ] && [ "$DISPLAY" = :71 ] || exit 2
[ "$(id -u)" = 0 ] && [ ! -e /dev/vda ] && [ ! -e /dev/sda ] || exit 2
echo OW_VLC_CHECK
root=/run/player
mkdir "$root"
mount -t tmpfs -o size=1G,nodev,nosuid,mode=0755 tmpfs "$root"
echo "$1  /player.tar.gz" | sha256sum -c - >/dev/null
echo OW_VLC_ARCHIVE_OK
tar -xzf /player.tar.gz -C "$root"
echo "$2  $root/OsWiz-1080p60.mp4" | sha256sum -c - >/dev/null
echo OW_VLC_CLIP_OK
# No guest disk or host share is mounted into the application root.
for path in null zero random urandom; do
    touch "$root/dev/$path"
    mount -o bind "/dev/$path" "$root/dev/$path"
done
mkdir -m 1777 "$root/dev/shm"
mount -t proc -o nosuid,nodev,noexec proc "$root/proc"
mount -o bind /tmp/.X11-unix "$root/tmp/.X11-unix"
chown -R 65534:65534 "$root/home/wiz"
echo OW_VLC_LAUNCH
chroot "$root" /launch --sample >"$root/tmp/stderr" 2>&1 &
job=$!
count=0
first=0
while kill -0 "$job" 2>/dev/null; do
    if [ "$first" = 0 ] && grep -q '^FIRST ' "$root/tmp/stats" 2>/dev/null; then
        echo OW_VLC_FIRST
        first=1
    fi
    count=$((count + 1))
    if [ "$count" -ge 1100 ]; then
        echo OW_VLC_TIMEOUT
        kill "$job" 2>/dev/null || true
        sleep 1
        kill -KILL "$job" 2>/dev/null || true
        break
    fi
    sleep .1
done
status=0
wait "$job" || status=$?
if [ -f "$root/tmp/stats" ]; then
    grep -E '^(DONE|FAIL reason=[a-z_]+) decoded=[0-9]+ displayed=[0-9]+ lost=[0-9]+ elapsed_ms=[0-9]+$' "$root/tmp/stats" || true
fi
log=$root/tmp/player.log
if [ "$status" = 0 ] && [ "$first" = 1 ] &&
        grep -Eq '^DONE decoded=[1-9][0-9]* displayed=[1-9][0-9]* lost=[0-9]+ elapsed_ms=[0-9]+$' "$root/tmp/stats" &&
        grep -Fq 'using video decoder module "avcodec"' "$log" &&
        grep -Fq 'using vout display module "xcb_x11"' "$log" &&
        grep -Fq 'EOF reached' "$log"; then
    echo OW_VLC_COMPLETE
    exit 0
fi
echo "OW_VLC_FAILURE status=$status"
if grep -qi 'connect to display\|unable to open.*display' "$root/tmp/stderr"; then echo OW_VLC_NO_DISPLAY; fi
if grep -qi 'error while loading shared libraries' "$root/tmp/stderr"; then echo OW_VLC_LIBRARY; fi
exit 1
