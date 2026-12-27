#!/usr/bin/env bash
# Private userspace control only. Neither KVM nor a host X server is needed.
set -euo pipefail
umask 077
here=$(dirname "$(realpath "$0")")
lab=$(realpath "${LAB:?Set LAB to the Ubuntu staging directory}")
out=$(realpath -m "${1:?Pass a new PNG output path}")
[[ $(id -u) != 0 && ! -e $out && ! -L $out ]] || exit 2
work=$(mktemp -d /var/tmp/kw-desktop.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
export TMPDIR="$work"
unset OSWIZ_DISPLAY_OVERLAY OSWIZ_REMOTEAPP_OVERLAY
if [[ -n ${OSWIZ_VIEWER_ROOT:-} ]]; then
    # Substitute a local, synthetic second display. Never expose a host socket.
    export OSWIZ_DISPLAY_OVERLAY=$work/control
    tools=$work/control/usr/local/bin
    mkdir -p "$tools"
    printf '%s\n' '#!/bin/sh' 'exec sleep 90' >"$tools/wiz-link"
    cat >"$tools/wiz-console" <<'CONSOLE'
#!/bin/sh
exec Xtigervnc :72 -geometry 1280x800 -depth 24 -desktop TestConsole -retro \
    -rfbport -1 -rfbunixpath /run/wiz/windows.sock -rfbunixmode 0600 \
    -SecurityTypes None -nolisten tcp -localhost -noreset -noclipboard \
    -AcceptSetDesktopSize=0 -fp built-ins >/tmp/console.log 2>&1
CONSOLE
fi
bash "$here/build.sh" "$work/control.cpio.gz"
mkdir "$work/root"
cd "$work/root"
# BusyBox cannot create dev/console without privileges. The isolated /dev
# below supplies device nodes. Reject any other extraction error.
gzip -dc ../control.cpio.gz | "$lab/alpine/busybox" cpio -id 2>../extract.log
if grep '^cpio:' ../extract.log | grep -v 'create node dev/console:'; then exit 1; fi
timeout 90 "$lab/real/xruntime/root/usr/bin/bwrap" \
    --unshare-all --unshare-net --unshare-pid --die-with-parent --new-session \
    --uid 0 --gid 0 --hostname oswiz --clearenv --bind "$PWD" / --dev /dev \
    --symlink /dev/null /dev/console --proc /proc --setenv PATH /bin:/usr/bin -- /bin/sh -eu -c '
        /bin/busybox --install -s /bin
        /session >/tmp/session.log 2>&1 &
        pid=$!
        until grep -qx KWL_DESKTOP_DONE /tmp/session.log; do
            kill -0 "$pid" || { cat /tmp/session.log; exit 1; }
            sleep .2
        done
        if [ -x /usr/bin/xtigervncviewer ]; then
            export DISPLAY=:71
            until xwininfo -name "TestConsole - TigerVNC" 2>/dev/null | grep -q "Map State: IsViewable"; do
                if grep -q KWL_WINDOWS_VIEWER_UNAVAILABLE /tmp/session.log; then
                    cat /tmp/session.log /tmp/console.log
                    exit 1
                fi
                sleep .2
            done
            grep -F "Connected to socket /run/wiz/windows.sock" /tmp/viewer.log
            grep -F "Choosing security type None" /tmp/viewer.log
            xwininfo -root -tree | grep "TestConsole - TigerVNC" | grep "920x500.*+112+80"
            for table in /proc/net/tcp /proc/net/tcp6; do
                while read -r slot local_addr remote_addr state rest; do
                    [ "$state" != 0A ] || exit 1
                done < "$table"
            done
            sleep .5
            kw-frame >/tmp/console.ppm
        fi
        cat /tmp/session.log
        grep -qx "KWL_MAPPED ShellWiz Desktop" /tmp/session.log
        grep -qx "KWL_MAPPED ShellWiz Taskbar" /tmp/session.log
        grep -qx KWL_DESKTOP_READY /tmp/session.log
    '
frame=tmp/desktop.ppm
if [[ -n ${OSWIZ_VIEWER_ROOT:-} ]]; then frame=tmp/console.ppm; fi
python3 -B "$here/check_frame.py" "$frame" "$out"
sha256sum ../control.cpio.gz "$out"
