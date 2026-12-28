#!/bin/bash
# Called only by fast_desktop.py in a new private mount/PID/IPC/network namespace.
set -euo pipefail
[[ $$ = 1 && $1 =~ ^[0-9a-f]{64}$ && $2 =~ ^[0-9a-f]{64}$ ]]
[[ $# = 2 || ( $# = 3 && $3 = mac-apps ) ]]
here=$(dirname -- "$0")
mount -t tmpfs -o size=2G,mode=0700,nosuid,nodev tmpfs /tmp
root=/tmp/guest
mkdir -p "$root"/{usr,home/wiz,app,run/wiz,etc,proc,sys,dev/shm,var/lib/xkb,tmp/.X11-unix,runtime}
readonly_bind() {
    mount --bind "$1" "$root$2"
    mount -o remount,bind,ro,nosuid "$root$2"
}
readonly_bind /usr /usr
for name in drivers lib; do
    readonly_bind "/usr/lib/wsl/$name" "/usr/lib/wsl/$name"
done
for name in bin sbin lib lib64; do ln -s "usr/$name" "$root/$name"; done
for name in null zero random urandom dxg; do
    touch "$root/dev/$name"
    readonly_bind "/dev/$name" "/dev/$name"
done
mount -t proc -o nosuid,noexec,nodev proc "$root/proc"
cp /etc/ld.so.cache "$root/etc"
printf 'wiz:x:65534:65534:Wiz:/home/wiz:/bin/false\n' > "$root/etc/passwd"
printf 'wiz:x:65534:\n' > "$root/etc/group"
cp -- "$here/fast_guest.py" "$here/fast_pipe.py" "$root/runtime/"
chmod 644 "$root"/runtime/*.py
chmod 1777 "$root"/{dev/shm,tmp,tmp/.X11-unix}
chmod 700 "$root/run/wiz"
chown 65534:65534 "$root"/{home/wiz,app,run/wiz,etc,var/lib/xkb}
# No desktop code, dependency or media parser runs as root.
exec chroot --userspec=65534:65534 --groups=65534 "$root" /usr/bin/setpriv \
    --no-new-privs /usr/bin/python3 -I -B -u /runtime/fast_guest.py "$@"
