"""Build the RAM-only ShellWiz session. Resolve ELF dependencies from trusted local inputs."""
import gzip
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "scripts"))
from image import Archive

LAB = Path(os.environ["LAB"]).resolve()
X = LAB / "real/xruntime/root"
STAGE = Path(os.environ.get("REAL_STAGE", LAB / "real/graphics-desktop"))
LIB = Path("usr/lib/x86_64-linux-gnu")
BUSYBOX = LAB / "alpine/busybox"


def pinned(path, digest):
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Unexpected digest for {path.name}")
    return path


def source(relative):
    for base in (X, Path("/")):
        path = base / relative
        if path.is_file():
            return path
    raise FileNotFoundError(relative)


def libraries(programs, extra=()):
    # ldd includes transitive dependencies, but cannot see winit's dlopen calls.
    env = dict(PATH="/usr/bin:/bin", LC_ALL="C", LD_LIBRARY_PATH=os.pathsep.join(map(str, (X / LIB, *extra))))
    deps = {}
    for program in programs:
        listing = subprocess.check_output(["ldd", program], env=env, text=True)
        for line in listing.splitlines():
            if "not found" in line:
                raise RuntimeError(line)
            match = re.search(r"=> (/\S+) ", line)
            if match:
                file = Path(match.group(1))
                deps[str(LIB / file.name)] = file
    return deps


def payload():
    files = {"init": HERE / "init", "session": HERE / "session",
             "bin/busybox": pinned(BUSYBOX, "5493562116f854d59f948e56c16f747a57dd9c8f6382e02015dfb79b0f5f86a9"),
             "lib64/ld-linux-x86-64.so.2": Path("/lib64/ld-linux-x86-64.so.2")}
    for name in ("Xtigervnc", "xkbcomp", "xwininfo", "xprop", "xmessage", "openbox",
                 "xcompmgr", "dbus-run-session", "dbus-daemon", "dbus-uuidgen", "gsettings"):
        files[f"usr/bin/{name}"] = source(f"usr/bin/{name}")
    # Linux x64 releases v0.1.19 to v0.1.17, PR 123 and the earlier preview.
    # Pin the executable itself. A package digest alone does not bind
    # a previously extracted staging tree to that package.
    shell = STAGE / "bin/shellwiz"
    if hashlib.sha256(shell.read_bytes()).hexdigest() not in {
        "16bd1fdab05b9d227b77afc56468179b1c97b33de67b77aa107c5b840d3fcb17",
        "8bbb02ff34d635be1b5db766cbfcd6f8163d4f020ed00f83ceae8db635ccc0aa",
        "1435e9e87bf890e828924716f7006ad499b806489526b8dec47e895725c3d7cb",
        "c0d060c148ab162329099c09c3cd0468fb278231aac205b5bb4724fff850343c",
        "ccc5d00d5471ab94d64cf3b7554260500435ba74734fd1ec9d1589f0e11f4ab6",
    }:
        raise ValueError("Unexpected ShellWiz build")
    files["usr/bin/shellwiz"] = shell
    filewiz = STAGE / "bin/filewiz"
    if hashlib.sha256(filewiz.read_bytes()).hexdigest() not in {
        "d4965dce2cc2a283985832c6f7ee8af8006a92c0c7b045300db67d3a9b94f66a",
        "385635addcdfa58ce7414b6d10980276bf0df091615be78e080e10c33b9a66d5",
        "da7cea0ad34e9d772adcd136ba50f3ae2ecc75997206013b7f44aacbef23c8e5",
    }:
        raise ValueError("Unexpected FileWiz build")
    files["usr/bin/filewiz"] = filewiz
    for relative in ("applications/com.batchrouter.FileWiz.desktop", "applications/filewiz-view.desktop",
                     "icons/hicolor/scalable/apps/com.batchrouter.FileWiz.svg"):
        files["usr/share/" + relative] = STAGE / "share" / relative
    for notice in (STAGE / "share/doc/filewiz").rglob("*"):
        if notice.is_file():
            files["usr/" + str(notice.relative_to(STAGE))] = notice
    gallium, = Path("/usr/lib/x86_64-linux-gnu").glob("libgallium-*.so")
    files[str(LIB / gallium.name)] = gallium
    for name in ("libGL.so.1", "libGLX_mesa.so.0", "libEGL.so.1", "libEGL_mesa.so.0",
                 "dri/swrast_dri.so"):
        files[str(LIB / name)] = source(LIB / name)
    for name in ("libX11-xcb.so.1", "libXcursor.so.1", "libXi.so.6", "libXtst.so.6", "libXdamage.so.1",
                 "libXrandr.so.2", "libxkbcommon-x11.so.0", "libXinerama.so.1"):
        files[str(LIB / name)] = source(LIB / name)
    files.update(libraries([v for k, v in files.items() if k.startswith(("usr/bin/", "usr/lib/"))]))
    if viewer := os.environ.get("OSWIZ_VIEWER_ROOT"):
        root = Path(viewer).resolve(strict=True)
        executable = "usr/bin/xtigervncviewer"
        files[executable] = pinned(
            root / executable, "29d382f98f5014a0e78da942701abc579f3830407e1789ee6401195d9befd2aa")
        files.update(libraries([files[executable]], [root / LIB]))
        notice = "usr/share/doc/tigervnc-viewer/copyright"
        files[notice] = root / notice
        icon = "usr/share/icons/hicolor/scalable/apps/tigervnc.svg"
        files[icon] = root / icon
        files["usr/bin/wiz-companion"] = (HERE / "wiz-companion").read_text().encode()
        for system in ("Windows", "macOS"):
            key = system.lower()
            files[f"usr/share/applications/oswiz-{key}.desktop"] = f"""[Desktop Entry]
Type=Application
Name={system}
Comment=Open the {system} companion in a window
Exec=/usr/bin/wiz-companion {key}
TryExec=/usr/bin/wiz-companion
Icon=/{icon}
Terminal=false
Categories=System;
""".encode()
    for folder in ("usr/lib/locale/C.utf8", "usr/share/X11/xkb", "usr/share/X11/locale", "usr/share/fonts/truetype/dejavu",
                   "usr/share/fonts/opentype/inter", "etc/xdg/openbox", "usr/share/themes/Clearlooks"):
        base = X if (X / folder).is_dir() else Path("/")
        for file in (base / folder).rglob("*"):
            if file.is_file():
                files[str(file.relative_to(base))] = file
    for file in (STAGE / "share/doc/shellwiz").rglob("*"):
        if file.is_file():
            files["usr/" + str(file.relative_to(STAGE))] = file
    for file in ("usr/share/glvnd/egl_vendor.d/50_mesa.json", "usr/share/dbus-1/session.conf", "usr/share/glib-2.0/schemas/gschemas.compiled",
                 "usr/share/X11/rgb.txt"):
        files[file] = source(file)
    files["etc/fonts/fonts.conf"] = b"<fontconfig><dir>/usr/share/fonts</dir><cachedir>/tmp/fonts</cachedir></fontconfig>"
    files["etc/passwd"] = b"root:x:0:0:root:/root:/bin/sh\nwiz:x:1000:1000:Wiz:/home/wiz:/bin/sh\n"
    files["etc/group"] = b"root:x:0:\nwiz:x:1000:\n"
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR", "/var/tmp")) as scratch:
        frame = Path(scratch) / "frame"
        include = os.environ.get("OSWIZ_X11_HEADERS", LAB / "mesa/root/usr/include")
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-I", include,
                        HERE / "frame.c", "-l:libX11.so.6", "-o", frame], check=True,
                       env={**os.environ, "TMPDIR": scratch})
        files["usr/bin/kw-frame"] = frame.read_bytes()
    files["etc/kw-desktop"] = b"RAM-only desktop\n"
    files["etc/hosts"] = b"127.0.0.1 localhost oswiz\n"
    if setup := os.environ.get("OSWIZ_SETUPWIZ"):
        binary = Path(setup).resolve(strict=True)
        with binary.open("rb") as stream:
            header = stream.read(20)
        if header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\x3e\x00":
            raise ValueError("SetupWiz must be an x86-64 Linux executable")
        files["usr/local/bin/setupwiz"] = binary
    for variable in ("OSWIZ_DISPLAY_OVERLAY", "OSWIZ_REMOTEAPP_OVERLAY"):
        overlay = os.environ.get(variable)
        if not overlay:
            continue
        root = Path(overlay).resolve(strict=True)
        if variable == "OSWIZ_DISPLAY_OVERLAY" and not (root / "usr/local/bin/wiz-link").is_file():
            raise ValueError("Overlay must supply usr/local/bin/wiz-link")
        for file in root.rglob("*"):
            name = str(file.relative_to(root))
            if file.is_symlink() or file.relative_to(root).parts[0] != "usr":
                raise ValueError(f"Invalid overlay path {name}")
            if name in files and file.read_bytes() != files[name].read_bytes():
                raise ValueError(f"Conflicting overlay file {name}")
            if file.is_file():
                files[name] = file
    return files


def build(stream, files):
    archive = Archive(stream)
    directories = {"proc", "sys", "dev", "tmp", "run", "home", "var", "root"}
    for key in files:
        directories.update(str(p) for p in Path(key).parents if p != Path("."))
    for name in sorted(directories):
        archive.directory(name, 0o1777 if name == "tmp" else 0o755)
    archive.add("dev/console", mode=stat.S_IFCHR | 0o600, device=(5, 1))
    archive.add("bin/sh", b"busybox", stat.S_IFLNK | 0o777)
    archive.add("lib", b"usr/lib", stat.S_IFLNK | 0o777)
    for name, file in sorted(files.items()):
        executable = name in ("init", "session", "bin/busybox") or name.startswith(
            ("usr/bin/", "usr/local/bin/", "lib64/"))
        if name in ("init", "session"):
            file = file.read_bytes().replace(b"\r\n", b"\n")
        archive.add(name, file, stat.S_IFREG | (0o755 if executable else 0o644))
    archive.add("TRAILER!!!", mode=0)
    print(f"newc: {stream.tell()} bytes")


if __name__ == "__main__":
    entries = payload()
    output = Path(sys.argv[1])
    with output.open("xb") as target, gzip.GzipFile("", "wb", 3, target, 0) as compressed:
        build(compressed, entries)
    print(f"gzip: {output.stat().st_size} bytes")
