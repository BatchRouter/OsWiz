#!/bin/bash
# Stage Ubuntu 24.04 amd64 VLC for local, silent H.264 playback under X11.
# The caller supplies mounts, a writable UID 65534 home and the verified clip.
set -euo pipefail
export LC_ALL=C PATH=/usr/bin:/bin
unset LD_LIBRARY_PATH LD_PRELOAD
umask 022
[[ $# == 1 && -n $1 && ! -L $1 ]] || { echo "Expected a new empty directory" >&2; exit 1; }
if [[ ! -e $1 ]]; then mkdir -- "$1"; fi
root=$(realpath -e -- "$1")
entry=$(find "$root" -mindepth 1 -maxdepth 1 -printf x -quit)
[[ -d $root && $root != / && -z $entry ]] ||
    { echo "Refusing a nonempty or invalid destination" >&2; exit 1; }
chmod 755 "$root"
mkdir -p "$root"/{dev,proc,sys,run,tmp/.X11-unix,etc/fonts,home/wiz,usr/{lib,share/X11}}
chmod 1777 "$root/tmp" "$root/tmp/.X11-unix"
ln -s usr/lib "$root/lib"
printf 'root:x:0:0:root:/root:/bin/false\nwiz:x:65534:65534:Wiz:/home/wiz:/bin/false\n' > "$root/etc/passwd"
printf 'root:x:0:\nwiz:x:65534:\n' > "$root/etc/group"
install -Dm644 "$(dirname -- "$0")/owprobe.lua" "$root/home/wiz/.local/share/vlc/lua/intf/owprobe.lua"

# Enumerate dynamically loaded plugins explicitly. Do not copy the host's
# plugins.dat, graphics drivers, font cache or desktop configuration.
lib=/usr/lib/x86_64-linux-gnu
p=$lib/vlc/plugins
files=(
    /usr/bin/vlc "$lib/qt5/plugins/platforms/libqxcb.so"
    "$p"/gui/libqt_plugin.so "$p"/lua/liblua_plugin.so
    "$p"/access/libfilesystem_plugin.so "$p"/demux/libmp4_plugin.so
    "$p"/codec/libavcodec_plugin.so "$p"/packetizer/libpacketizer_h264_plugin.so
    "$p"/stream_filter/lib{cache_read,cache_block,prefetch,skiptags}_plugin.so
    "$p"/video_output/libxcb_{window,x11,xv}_plugin.so
    "$p"/video_chroma/lib*_plugin.so "$p"/video_filter/libblend_plugin.so
    "$p"/text_renderer/libfreetype_plugin.so "$p"/audio_output/libadummy_plugin.so
    "$p"/control/lib{hotkeys,xcb_hotkeys}_plugin.so
    "$p"/logger/lib{console,file}_logger_plugin.so "$p"/misc/liblogger_plugin.so
    "$p"/keystore/libmemory_keystore_plugin.so
)
for file in "${files[@]}"; do install -Dm755 "$file" "$root$file"; done

# Preserve loader-visible SONAMEs, including paths relative to VLC plugins.
ldd "${files[@]}" |
    awk '/=> not found/ {print > "/dev/stderr"; exit 1}
         $2 == "=>" {print $3}
         $1 ~ /^\// && NF == 2 {print $1}' |
    sort -u | while read -r dep; do
        path=$(realpath -ms -- "$dep")
        [[ $path == /lib/* || $path == /lib64/* || $path == /usr/lib/* ]]
        install -Dm755 "$dep" "$root$path"
    done
test -x "$root/lib64/ld-linux-x86-64.so.2"

cp -a "$lib/vlc/lua" "$root$lib/vlc/"
cp -a /usr/share/vlc "$root/usr/share/"
cp -a /usr/share/X11/{xkb,locale} "$root/usr/share/X11/"
for font in /usr/share/fonts/truetype/dejavu/DejaVuSans{,-Bold}.ttf; do
    install -Dm644 "$font" "$root$font"
done
cat > "$root/etc/fonts/fonts.conf" <<'EOF'
<?xml version="1.0"?>
<fontconfig>
  <dir>/usr/share/fonts</dir>
  <cachedir prefix="xdg">fontconfig</cachedir>
  <alias><family>sans-serif</family><prefer><family>DejaVu Sans</family></prefer></alias>
</fontconfig>
EOF
