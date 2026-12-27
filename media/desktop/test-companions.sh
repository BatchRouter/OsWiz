#!/bin/sh
# Run only under test.sh's isolated control with its two synthetic X servers.
set -eu
[ -f /etc/kw-desktop ] && [ -f /tmp/session.log ] || exit 2
export DISPLAY=:71 HOME=/home/wiz
visible() {
    xwininfo -name "$1" 2>/dev/null | grep -q 'Map State: IsViewable'
}
wait_window() {
    attempt=0
    until visible "$1"; do
        attempt=$((attempt + 1))
        if [ "$attempt" -ge 60 ]; then
            cat /tmp/session.log /tmp/*viewer.log
            xwininfo -root -tree
            exit 1
        fi
        sleep .2
    done
    echo "Mapped $1"
}
close_windows() {
    xdotool search --onlyvisible --name '^TestConsole - TigerVNC$' windowactivate --sync
    xdotool key alt+F4
    attempt=0
    while visible 'TestConsole - TigerVNC'; do
        attempt=$((attempt + 1))
        [ "$attempt" -lt 60 ] || exit 1
        sleep .2
    done
    sleep 1
}
for system in windows macos; do
    test -x "$HOME/Desktop/oswiz-$system.desktop"
    cmp "$HOME/Desktop/oswiz-$system.desktop" "/usr/share/applications/oswiz-$system.desktop"
done
wait_window 'TestConsole - TigerVNC'
grep -F 'Connected to socket /run/wiz/windows.sock' /tmp/viewer.log
grep -F 'Choosing security type None' /tmp/viewer.log
xwininfo -root -tree | grep 'TestConsole - TigerVNC' | grep '1030x580.*+104+55'
# First wallpaper paint can precede the asynchronous icon scan. Wait for
# bright pixels in the launcher row, outside the viewer's left edge.
attempt=0
while :; do
    kw-frame >/tmp/console.ppm
    offset=$((16 + (358 * 1152 + 45) * 3))
    if od -An -tu1 -j "$offset" -N 120 /tmp/console.ppm | grep -qw 255; then break; fi
    attempt=$((attempt + 1))
    [ "$attempt" -lt 45 ] || { echo "Desktop icons did not appear"; exit 1; }
    sleep .5
done
# Double-click the real ShellWiz icons on the seeded 1152x720 desktop.
close_windows
xdotool mousemove 65 359 sleep .5 click --repeat 2 --delay 160 1
wait_window 'TestConsole - TigerVNC'
xdotool mousemove 65 255 sleep .5 click --repeat 2 --delay 160 1
wait_window 'VNC authentication'
grep -F 'Connected to socket /run/wiz/macos.sock' /tmp/macos-viewer.log
grep -F 'Choosing security type VncAuth' /tmp/macos-viewer.log
visible 'TestConsole - TigerVNC'
# No credentials are entered. Remove only the synthetic socket in this test.
close_windows
unlink /run/wiz/windows.sock
xdotool mousemove 65 359 sleep .5 click --repeat 2 --delay 160 1
wait_window 'Windows companion'
for table in /proc/net/tcp /proc/net/tcp6; do
    while read -r slot local_addr remote_addr state rest; do
        [ "$state" != 0A ] || exit 1
    done < "$table"
done
