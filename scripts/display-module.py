"""Build diskless graphical app images from verified local Ubuntu and Wiz files."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tarfile

HASHES = {"xcalc": "c68bb551883fc47942acb7360bfcba31c84eb1a1fd2832b6388a0ad6947dcc8c",
          "xeyes": "5252e695c1bce93e01dd0a90079fab99b8df38f18896c4123c7c1a8d00dbe790"}
LIBS = "libX11.so.6 libXcursor.so.1 libX11-xcb.so.1 libXi.so.6 libxkbcommon-x11.so.0 libXrandr.so.2 libGL.so.1"
LIBDIR = Path("usr/lib/x86_64-linux-gnu")


def pack(runtime, stage, app, dest, mesa=None):
    files = {}

    def add(path):
        old = files.setdefault(path.name, path)
        if old.resolve(strict=True) != path.resolve(strict=True):
            raise ValueError(f"Conflicting libraries for {path.name}")

    if app in HASHES:
        executable = runtime / "usr/bin" / app
        if hashlib.sha256(executable.read_bytes()).hexdigest() != HASHES[app]:
            raise ValueError(f"Unexpected Ubuntu x11-apps executable for {app}")
    else:
        executable = stage / "bin/shellwiz"
        subprocess.run(["sha256sum", "--quiet", "-c", "share/doc/oswiz-suite/SHA256SUMS"],
                       cwd=stage, check=True)
    add(executable)
    add(Path("/lib64/ld-linux-x86-64.so.2"))
    if app == "shellwiz":
        for name in LIBS.split():
            if name == "libGL.so.1" and mesa:
                add(mesa / name)
                continue
            path = runtime / LIBDIR / name
            add(path if path.is_file() else Path("/") / LIBDIR / name)
    # ldd is only used on the pinned trusted executables and distro libraries.
    for path in list(files.values()):
        if path.name.startswith("ld-linux-"):
            continue
        lines = subprocess.check_output(["/usr/bin/ldd", path], text=True,
                                        env={"PATH": "/usr/bin:/bin", "LD_LIBRARY_PATH": str(runtime / LIBDIR)})
        if "not found" in lines:
            raise RuntimeError(lines)
        for lib in re.findall(r"=> (/[^ ]+)", lines):
            add(Path(lib))
    if app == "xcalc":
        for name in ("XCalc", "XCalc-color"):
            add(runtime / "etc/X11/app-defaults" / name)
    if app == "shellwiz":
        for name in ("xkb/rules/evdev", "locale/locale.alias", "locale/compose.dir", "locale/en_US.UTF-8/Compose"):
            add(Path("/usr/share/X11") / name)
    if len(files) > 48:
        raise ValueError("Too many files")
    with tarfile.open(dest, "x", format=tarfile.USTAR_FORMAT, dereference=True) as tar:
        for name, path in files.items():
            meta = tar.gettarinfo(str(path), arcname=name)
            meta.uid = meta.gid = meta.mtime = 0
            meta.uname = meta.gname = ""
            if not meta.isfile():
                raise ValueError(name)
            with path.open("rb") as stream:
                tar.addfile(meta, stream)
    limit = 80 if mesa else 48
    if not 2097152 < dest.stat().st_size <= limit * 1024 * 1024:
        raise ValueError("Display archive outside large profile")
    print(app, len(files), hashlib.sha256(dest.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", choices=[*HASHES, "shellwiz"])
    parser.add_argument("dest", type=Path)
    parser.add_argument("--mesa", type=Path, help="directory with the trusted Xlib Softpipe libGL.so.1")
    args = parser.parse_args()
    if args.mesa and args.app != "shellwiz":
        parser.error("--mesa requires shellwiz")
    pack(Path(os.environ["LAB"]) / "real/xruntime/root", Path(os.environ["REAL_STAGE"]),
         args.app, args.dest, args.mesa)
