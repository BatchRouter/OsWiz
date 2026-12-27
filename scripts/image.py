"""Build a deterministic uncompressed Linux newc initramfs without root."""
import argparse
from pathlib import Path
import shutil
import stat


class Archive:
    def __init__(self, stream):
        self.stream = stream
        self.names = set()

    def pad(self):
        self.stream.write(b"\0" * (-self.stream.tell() % 4))

    def add(self, name, data=b"", mode=stat.S_IFREG | 0o644, uid=0, device=(0, 0)):
        if name in self.names or name.startswith("/") or ".." in name.split("/"):
            raise ValueError(f"invalid or duplicate path {name}")
        self.names.add(name)
        size = data.stat().st_size if isinstance(data, Path) else len(data)
        path = name.encode() + b"\0"
        fields = [len(self.names), mode, uid, uid, 1, 0, size, 0, 0, *device, len(path), 0]
        self.stream.write(b"070701" + "".join(f"{n:08x}" for n in fields).encode() + path)
        self.pad()
        if isinstance(data, Path):
            with data.open("rb") as source:
                shutil.copyfileobj(source, self.stream)
        else:
            self.stream.write(data)
        self.pad()

    def directory(self, name, mode=0o755, uid=0):
        self.add(name, mode=stat.S_IFDIR | mode, uid=uid)


def base(a, init):
    for name in ("dev", "proc", "sys", "etc", "home"):
        a.directory(name)
    a.directory("home/lab", 0o700, 1000)
    a.directory("tmp", 0o1777)
    a.add("dev/console", mode=stat.S_IFCHR | 0o600, device=(5, 1))
    a.add("etc/oswiz-lab", b"0.0.1\n")
    a.add("etc/os-release", b'NAME="OsWiz"\nID=oswiz\nVERSION_ID=0.0.1\n')
    a.add("init", init, stat.S_IFREG | 0o755)


def windows(a, root, probe):
    # Trusted Ubuntu 24.04 amd64 Wine 9 packages only. Never copy a user prefix.
    lib = "usr/lib/x86_64-linux-gnu"
    for folder in ("usr", "usr/bin", "usr/lib", lib, "usr/lib/wine", "usr/share",
                   "lib", "lib/x86_64-linux-gnu", "lib64", "var", "var/tmp"):
        a.directory(folder)
    for folder in (f"{lib}/wine", "usr/share/wine"):
        a.directory(folder)
        for src in sorted((root / folder).rglob("*")):
            name = src.relative_to(root).as_posix()
            if src.is_symlink():
                continue
            if src.is_dir():
                a.directory(name)
            elif src.is_file() and src.name != "zlib1.dll":
                a.add(name, src)
    a.add(f"{lib}/wine/x86_64-windows/zlib1.dll", root / "usr/x86_64-w64-mingw32/lib/zlib1.dll")
    for name in ("wine64", "wineserver64"):
        path = f"usr/lib/wine/{name}"
        a.add(path, root / path, stat.S_IFREG | 0o755)
    a.add("usr/lib/wine/wineserver", b"wineserver64", stat.S_IFLNK | 0o777)
    for name in ("libc.so.6", "libm.so.6", "libunwind.so.8", "liblzma.so.5", "libgcc_s.so.1"):
        path = f"lib/x86_64-linux-gnu/{name}"
        a.add(path, Path("/") / path, stat.S_IFREG | 0o755)
    a.add("lib64/ld-linux-x86-64.so.2", Path("/lib64/ld-linux-x86-64.so.2"), stat.S_IFREG | 0o755)
    a.add("etc/passwd", b"root:x:0:0:root:/root:/bin/false\nlab:x:1000:1000:Lab:/home/lab:/bin/false\n")
    a.add("etc/group", b"root:x:0:\nlab:x:1000:\n")
    a.add("etc/hosts", b"127.0.0.1 localhost\n")
    a.add("event.exe", probe, stat.S_IFREG | 0o755)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("init", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--wine-root", type=Path)
    parser.add_argument("--probe", type=Path)
    args = parser.parse_args()
    if bool(args.wine_root) != bool(args.probe):
        parser.error("pass --wine-root and --probe together")
    with args.output.open("wb") as stream:
        archive = Archive(stream)
        base(archive, args.init)
        if args.probe:
            windows(archive, args.wine_root, args.probe)
        archive.add("TRAILER!!!", mode=0)
