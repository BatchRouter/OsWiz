"""Run the pinned ISO's desktop in an ephemeral, unprivileged WSL2 root."""
import gzip
import hashlib
import io
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, "/runtime")
from fast_pipe import Bridge

BINARIES = {
    "usr/bin/" + name for name in (
        "Xtigervnc", "shellwiz", "filewiz", "openbox", "xcompmgr", "xprop", "xwininfo",
    )
} | {"usr/local/bin/setupwiz", "usr/local/bin/wiz-surfaces"}
MAC_VIEWER = "usr/local/bin/mac-viewer"
LIBS = "usr/lib/x86_64-linux-gnu/"


def log(*args):
    print(*args, file=sys.stderr, flush=True)


def members(archive):
    """Bound each newc record before exposing its name or data."""
    cursor = 0
    while cursor < len(archive):
        begin = cursor
        if archive[cursor:cursor + 6] != b"070701":
            raise ValueError("Invalid initramfs")
        fields = [int(archive[cursor+i:cursor+i+8], 16) for i in range(6, 110, 8)]
        mode, size, length = fields[1], fields[6], fields[11]
        cursor += 110
        start = (cursor + length + 3) & ~3
        name = archive[cursor:cursor + length - 1].decode()
        if (length < 2 or length > 4096 or start + size > len(archive)
                or archive[cursor+length-1] or set(name.split("/")) & {"", ".", ".."}):
            raise ValueError("Invalid desktop file")
        cursor = (start + size + 3) & ~3
        yield name, mode, start, size, begin, cursor
        if name == "TRAILER!!!":
            if cursor != len(archive):
                raise ValueError("Trailing desktop data")
            return
    raise ValueError("Missing end of initramfs")


def extract(archive, *, mac_apps=False):
    """Select regular files only. No cpio ownership, special files, links or scripts."""
    found = set()
    binaries = BINARIES | {MAC_VIEWER} if mac_apps else BINARIES
    for name, mode, start, size, _, _ in members(archive):
        if not stat.S_ISREG(mode):
            continue
        if name.startswith(LIBS):
            if Path("/usr/lib/x86_64-linux-gnu", name[len(LIBS):]).exists():
                continue
        elif name not in binaries and not name.startswith(("etc/xdg/", "etc/fonts/", "usr/share/", "usr/local/lib/")):
            continue
        if name.startswith("usr/share/applications/oswiz-"):
            continue
        path = (Path("/") if name.startswith("etc/") else Path("/app")) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as output:
            output.write(memoryview(archive)[start:start+size])
        if name in binaries:
            path.chmod(0o755)
            found.add(name)
    if found != binaries:
        raise ValueError("Missing or incomplete OsWiz application set")


def read_exact(reader, count):
    data = bytearray()
    while len(data) < count:
        chunk = reader(min(1 << 20, count - len(data)))
        if not chunk:
            raise EOFError("Incomplete desktop cache")
        data.extend(chunk)
    return data


def unpack(reader, expected, iso, *, mac_apps=False):
    length = int.from_bytes(read_exact(reader, 4), "big")
    if not 40 < length <= 160 << 20:
        raise ValueError("Invalid desktop cache size")
    data = read_exact(reader, length)
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Invalid desktop cache")
    if data[:40] != b"OWCACHE1" + bytes.fromhex(iso):
        raise ValueError("Cache does not match the desktop ISO")
    with gzip.GzipFile(fileobj=io.BytesIO(data[40:])) as stream:
        extract(stream.read(384 << 20), mac_apps=mac_apps)


def configure():
    os.environ.update(
        HOME="/home/wiz", LOGNAME="wiz", USER="wiz", DISPLAY=":71", LANG="C.UTF-8",
        PATH="/app/usr/local/bin:/app/usr/bin:/usr/bin:/bin",
        LD_LIBRARY_PATH="/usr/lib/wsl/lib:/usr/lib/x86_64-linux-gnu:/app/" + LIBS + ":/app/usr/local/lib",
        XDG_RUNTIME_DIR="/run/wiz", XDG_SESSION_TYPE="x11", XDG_CURRENT_DESKTOP="Wiz:GNOME",
        XDG_CONFIG_HOME="/home/wiz/.config", XDG_DATA_HOME="/home/wiz/.local/share",
        XDG_CACHE_HOME="/home/wiz/.cache", XDG_DATA_DIRS="/app/usr/share:/usr/share",
        GSETTINGS_BACKEND="keyfile", WINIT_UNIX_BACKEND="x11", GDK_BACKEND="x11",
        GALLIUM_DRIVER="d3d12", MESA_D3D12_DEFAULT_ADAPTER_NAME="NVIDIA",
        MESA_SHADER_CACHE_DISABLE="true",
    )
    os.chdir("/home/wiz")
    for folder in ("Desktop", ".local/state", ".local/share/applications", ".cache", ".config/ShellWiz"):
        Path(folder).mkdir(parents=True)
    Path(".config/ShellWiz/wallpaper.json").write_text('{"mode":"ours"}\n')
    Path("/run/wiz/surfaces.apps").touch()
    Path("/etc/machine-id").write_text(os.urandom(16).hex() + "\n")
    for alias, title, icon in (("notepad", "Notepad", "accessories-text-editor"),
                               ("charmap", "Character Map", "accessories-character-map")):
        Path(f".local/share/applications/oswiz-win-{alias}.desktop").write_text(
            f"[Desktop Entry]\nType=Application\nName={title} (Windows)\n"
            f"Exec=/app/usr/local/bin/setupwiz --open {alias}\n"
            f"Icon={icon}\nTerminal=false\nCategories=Utility;\n")


def spawn(*argv):
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=sys.stderr)


def probe(*argv):
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=10).stdout


def wait_for(child, marker, *argv):
    deadline = time.monotonic() + 15
    while marker not in probe(*argv):
        if child.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError(f"Unable to start {child.args[0]}")
        time.sleep(.05)


def link(name, *argv):
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(f"/run/wiz/{name}.sock")
        server.listen(1)
        server.settimeout(15)
        child = spawn(*argv)
        return child, server.accept()[0]


def run():
    if os.getuid() != 65534 or os.getpid() != 1:
        raise RuntimeError("Run via the private OsWiz launcher")
    if sys.argv[3:] not in ([], ["mac-apps"]):
        raise ValueError("Invalid desktop mode")
    mac_apps = bool(sys.argv[3:])
    log("OW_FAST_UNPACKING")
    unpack(lambda size: os.read(0, size), sys.argv[1], sys.argv[2], mac_apps=mac_apps)
    configure()
    log("OW_FAST_UNPACKED")
    server = spawn("Xtigervnc", ":71", "-geometry", "1920x1080", "-depth", "24", "-dpi", "96",
                   "-desktop", "ShellWiz", "-rfbport", "-1", "-rfbunixpath", "/run/wiz/display.sock",
                   "-rfbunixmode", "0600", "-SecurityTypes", "None", "-nolisten", "tcp", "-localhost",
                   "-noreset", "-noclipboard", "-AcceptSetDesktopSize=0", "-FrameRate=60", "-fp", "built-ins")
    wait_for(server, "Map State: IsViewable", "xwininfo", "-root")
    renderer = probe("glxinfo", "-B")
    if "Accelerated: yes" not in renderer or "OpenGL renderer string: D3D12 (" not in renderer:
        raise RuntimeError("WSL2 hardware GL unavailable. " + renderer)
    log(next(line for line in renderer.splitlines() if "OpenGL renderer string:" in line))
    wm = spawn("openbox", "--sm-disable")
    wait_for(wm, "window id", "xprop", "-root", "_NET_SUPPORTING_WM_CHECK")
    compositor = spawn("xcompmgr", "-n")
    shell = spawn("dbus-run-session", "--", "shellwiz", "--session")
    for name in ("ShellWiz Desktop", "ShellWiz Taskbar"):
        wait_for(shell, "Map State: IsViewable", "xwininfo", "-name", name)
    for path in Path("/proc").glob("[0-9]*/comm"):
        try:
            if path.read_text().strip() == "shellwiz" and "libd3d12" in path.with_name("maps").read_text():
                log("OW_FAST_SHELLWIZ_D3D12")
                break
        except OSError:
            pass
    display = socket.socket(socket.AF_UNIX)
    display.connect("/run/wiz/display.sock")
    surface, windows = link("surfaces", "wiz-surfaces", "/run/wiz/surfaces.sock")
    peers = {1: display, 3: windows}
    mac = None
    if mac_apps:
        mac, peers[4] = link("macos", "mac-viewer", "/run/wiz/macos.sock")
        log("OW_FAST_MAC_READY")
    panel, control = link("windows", "setupwiz")
    peers[2] = control
    bridge = Bridge(0, 1, peers).start()
    log("OW_FAST_READY")
    while not bridge.done.wait(.2):
        if any(app.poll() is not None for app in (server, wm, compositor, shell)):
            raise RuntimeError("The ShellWiz session ended early")
        panel.poll()
        surface.poll()
        if mac is not None and mac.poll() is not None:
            log("OW_FAST_MAC_FAILED" if mac.returncode else "OW_FAST_MAC_CLOSED")
            mac = None
    if bridge.error:
        raise bridge.error


if __name__ == "__main__":
    run()
