#!/usr/bin/env bash
# Private Ubuntu 24.04 X11 session for Linux Wiz binaries, with RFB over a Unix socket.
set -euo pipefail
umask 077
real=${LAB:?Set LAB to a private Linux workspace}/real
runtime=$real/xruntime
root=$runtime/root
if [[ ${1:-} == --prepare ]]; then
    # Use signed apt indexes and extract packages without installing on the host.
    mkdir -p "$runtime"
    cd "$runtime"
    packages=(bubblewrap tigervnc-standalone-server openbox xcompmgr x11-apps
              x11-utils xdotool x11-xkb-utils x11-xserver-utils xfonts-base
              xauth xdg-utils xterm mesa-utils dbus-x11 fonts-inter
              gsettings-desktop-schemas)
    LC_ALL=C apt-get -s --no-install-recommends install "${packages[@]}" >dependencies.log
    mapfile -t missing < <(awk '/^Inst / {print $2}' dependencies.log)
    if ((${#missing[@]})); then
        apt-get download "${missing[@]}"
    fi
    # Always stage the display server, utilities and wrapper even if installed.
    apt-get download "${packages[@]}"
    mkdir -p root
    for package in ./*.deb; do dpkg-deb -x "$package" root; done
    glib-compile-schemas root/usr/share/glib-2.0/schemas
    exit 0
fi
launcher=${1:?Pass a Bash session script and optional arguments}
shift
graphics=()
case ${OSWIZ_RENDERER:-software} in
    software) ;;
    d3d12)
        [[ -c /dev/dxg && -r /usr/lib/wsl/lib/libd3d12.so ]] || {
            echo 'WSL GPU support unavailable. Use the software profile.' >&2
            exit 1
        }
        graphics=(--dev-bind /dev/dxg /dev/dxg --setenv OSWIZ_RENDERER d3d12)
        ;;
    *) echo 'Unknown renderer' >&2; exit 2 ;;
esac
run=${REAL_RUN:-$real/run}
stage=${REAL_STAGE:-$real/desktop}
[[ -f $launcher && -d $stage ]] || { echo "Missing desktop session script or staged Wiz apps" >&2; exit 1; }
[[ -x $root/usr/bin/bwrap ]] || { echo "Run bash scripts/real-display.sh --prepare first" >&2; exit 1; }
mkdir -p "$run"
[[ -O $run && ! -L $run ]] || { echo "Private run directory required" >&2; exit 1; }
chmod 700 "$run"
case ${OSWIZ_ACCEL:-tcg} in
    tcg) ;;
    whp) [[ -S $run/whp.sock ]] || { echo 'Missing WHP bridge' >&2; exit 1; } ;;
    *) exit 2 ;;
esac
# Only the kernel display test exports this one nested X server socket.
if [[ ${OSWIZ_GUEST_DISPLAY:-} == 1 || ( ${OSWIZ_ACCEL:-} == whp && -S $run/xeyes.sock ) ]]; then
    mkdir -m 700 "$run/x11"
    graphics+=(--bind "$run/x11" /tmp/.X11-unix)
fi
exec 9>"$run/.session.lock"
flock -n 9 || { echo "Session already running at $run" >&2; exit 1; }
if [[ -S $run/display.sock ]]; then unlink "$run/display.sock"; fi

desktop() {
    set -euo pipefail
    Xtigervnc "$DISPLAY" -geometry 1440x900 -depth 24 -dpi 96 -desktop "OsWiz - ShellWiz" \
        -rfbport -1 -rfbunixpath /output/display.sock -rfbunixmode 0600 \
        -SecurityTypes None -nolisten tcp -localhost -noreset -noclipboard \
        -AcceptCutText=0 -SendCutText=0 -SendPrimary=0 -SetPrimary=0 \
        -AcceptSetDesktopSize=0 -FrameRate=60 -AlwaysShared -fp built-ins \
        > /output/display.log 2>&1 &
    server=$!
    for _ in {1..120}; do
        if xdpyinfo >/dev/null 2>&1; then break; fi
        kill -0 "$server" 2>/dev/null || { tail -30 /output/display.log >&2; exit 1; }
        sleep .05
    done
    xdpyinfo >/dev/null
    # Reject TCP listeners even on the guest loopback interface.
    for table in /proc/net/tcp /proc/net/tcp6; do
        [[ -r $table ]] || exit 1
        while read -r slot local_addr remote_addr state rest; do
            if [[ $state == 0A ]]; then
                echo 'Unexpected TCP listener inside desktop' >&2
                exit 1
            fi
        done < "$table"
    done
    openbox --sm-disable > /output/openbox.log 2>&1 &
    wm=$!
    for _ in {1..100}; do
        if xprop -root _NET_SUPPORTING_WM_CHECK | grep -q 'window id'; then break; fi
        kill -0 "$wm" 2>/dev/null || { tail -30 /output/openbox.log >&2; exit 1; }
        sleep .05
    done
    xprop -root _NET_SUPPORTING_WM_CHECK | grep -q 'window id'
    xcompmgr -n > /output/compositor.log 2>&1 &
    compositor=$!
    sleep .15
    kill -0 "$compositor" || { tail -30 /output/compositor.log >&2; exit 1; }
    if [[ ${OSWIZ_RENDERER:-} == d3d12 ]]; then
        # Keep Xvnc on its regular backend. Only clients use the WSL GPU.
        unset LIBGL_ALWAYS_SOFTWARE
        export LD_LIBRARY_PATH="$LD_LIBRARY_PATH:/usr/lib/wsl/lib" GALLIUM_DRIVER=d3d12
        timeout 15 glxinfo -B > /output/renderer.txt 2>&1
        grep -q 'Accelerated: yes' /output/renderer.txt
        grep -q '^OpenGL renderer string: D3D12 ' /output/renderer.txt
    fi
    echo SHELLWIZ_DISPLAY_READY
    exec bash /session.sh "$@"
}

setup() {
    set -euo pipefail
    # X builds call /usr/bin/xkbcomp by absolute path. Assemble /usr/bin
    # as a private symlink tree, preserving the host system files read-only.
    /system-bin/ln -s /system-bin/* /usr/bin/
    /system-bin/ln -sf /runtime/usr/bin/* /usr/bin/
    # Debian's awk symlink normally resolves through the host's /etc/alternatives.
    /system-bin/ln -sf /system-bin/mawk /usr/bin/awk
    printf 'wiz:x:1000:1000:OsWiz:/home/wiz:/bin/bash\n' > /etc/passwd
    printf 'wiz:x:1000:\n' > /etc/group
    printf '127.0.0.1 localhost oswiz\n' > /etc/hosts
    printf 'hosts: files\npasswd: files\ngroup: files\n' > /etc/nsswitch.conf
    dbus-uuidgen > /etc/machine-id
    mkdir -p /home/wiz/{Desktop,Documents,Downloads,Music,Pictures,Videos,.config,.cache,.local/share}
    mkdir -p /tmp/.X11-unix /var/lib/xkb /var/cache/fontconfig
    chmod 1777 /tmp/.X11-unix
    exec dbus-run-session -- bash -c "$(declare -f desktop); desktop \"\$@\"" desktop "$@"
}

exec "$root/usr/bin/bwrap" \
    --unshare-all --unshare-net --unshare-pid --die-with-parent --new-session \
    --uid 1000 --gid 1000 --hostname oswiz --clearenv \
    --ro-bind /usr/bin /system-bin --dir /usr/bin \
    --ro-bind /usr/lib /usr/lib --ro-bind /usr/lib64 /usr/lib64 \
    --ro-bind-try /usr/libexec/at-spi-bus-launcher /usr/libexec/at-spi-bus-launcher \
    --ro-bind-try /usr/libexec/at-spi2-registryd /usr/libexec/at-spi2-registryd \
    --ro-bind-try /usr/libexec/dconf-service /usr/libexec/dconf-service \
    --ro-bind /usr/share /usr/share --ro-bind /etc/fonts /etc/fonts \
    --ro-bind /etc/os-release /etc/os-release \
    --ro-bind "$root" /runtime --ro-bind "$root/etc/xdg/openbox" /etc/xdg/openbox \
    --ro-bind "$root/etc/X11" /etc/X11 --ro-bind "$stage" /opt/wiz \
    --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --proc /proc --dev /dev --tmpfs /tmp --tmpfs /run --tmpfs /home \
    --perms 0700 --dir /run/user/1000 --perms 0700 --dir /home/wiz \
    --ro-bind "$launcher" /session.sh --bind "$run" /output \
    --setenv HOME /home/wiz --setenv USER wiz --setenv LOGNAME wiz \
    --setenv XDG_RUNTIME_DIR /run/user/1000 --setenv XDG_SESSION_TYPE x11 \
    --setenv XDG_CURRENT_DESKTOP Wiz:GNOME --setenv LANG C.UTF-8 \
    --setenv OSWIZ_ACCEL "${OSWIZ_ACCEL:-tcg}" \
    --setenv DISPLAY :71 --setenv XCURSOR_THEME Adwaita \
    --setenv PATH /opt/wiz/bin:/usr/bin:/bin \
    --setenv XDG_DATA_DIRS /opt/wiz/share:/runtime/usr/share:/usr/share \
    --setenv XDG_CONFIG_DIRS /etc/xdg --setenv LIBGL_ALWAYS_SOFTWARE 1 \
    --setenv LD_LIBRARY_PATH /opt/wiz/lib:/runtime/usr/lib/x86_64-linux-gnu \
    --setenv WINIT_UNIX_BACKEND x11 --setenv GDK_BACKEND x11 \
    "${graphics[@]}" --chdir /home/wiz -- /system-bin/bash -c "$(declare -f setup desktop); setup \"\$@\"" setup "$@" </dev/null
