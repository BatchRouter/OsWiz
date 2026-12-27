"""One parent filesystem, two brand-new image files. No device or mount arguments."""
import argparse
import shutil
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import tempfile


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").digest()


def build_guest(base, destination, init):
    """Package two read-only regular files and readers for an Ubuntu 24.04 guest."""
    import image

    source = Path(__file__).resolve().parents[1] / "linux/storage-init.rs"
    start = base / "storage-start"
    subprocess.run(["rustc", "--edition=2024", "-C", "target-feature=+crt-static", "-O",
                    str(source), "-o", str(start)], check=True)
    libdir = Path("/lib/x86_64-linux-gnu")
    loader = Path("/lib64/ld-linux-x86-64.so.2")
    ntfs_lib = Path(os.environ.get("NTFS_LIBDIR", libdir)) / "libntfs-3g.so.89"
    exe = stat.S_IFREG | 0o755
    if destination.exists():
        raise FileExistsError(destination)
    tmp = base / "storage.cpio"
    with tmp.open("xb") as f:
        archive = image.Archive(f)
        image.base(archive, init)
        archive.add("etc/mtab", b"/proc/mounts", mode=stat.S_IFLNK | 0o777)
        archive.add("dev/null", mode=stat.S_IFCHR | 0o666, device=(1, 3))
        for folder in ("bin", "lib", "lib/x86_64-linux-gnu", "lib64"):
            archive.directory(folder)
        # GNU mtools uses this OEM code page even for ASCII-only short names.
        for folder in ("usr","usr/lib","usr/lib/x86_64-linux-gnu","usr/lib/x86_64-linux-gnu/gconv"):
            archive.directory(folder)
        for file in ("IBM850.so","gconv-modules.cache"):
            path = "usr/lib/x86_64-linux-gnu/gconv/" + file
            archive.add(path, Path("/") / path, exe)
        archive.add("storage-start", start, exe)
        archive.add("lib64/ld-linux-x86-64.so.2", loader, exe)
        for name in ("debugfs", "ntfscat", "mtype"):
            archive.add("bin/" + name, Path(shutil.which(name)), exe)
        for lib in ("libc.so.6", "libext2fs.so.2", "libe2p.so.2", "libss.so.2",
                    "libcom_err.so.2", "libblkid.so.1", "libuuid.so.1", "libntfs-3g.so.89"):
            path = ntfs_lib if lib.startswith("libntfs") else libdir / lib
            archive.add("lib/x86_64-linux-gnu/" + lib, path, exe)
        for name in ("linux.raw", "windows.raw"):
            archive.add(name, base / name, stat.S_IFREG | 0o444)
        archive.directory("shared")
        archive.directory("shared/Projects")
        archive.add("shared/Projects/Notes.txt", b"One folder in OsWiz.\n")
        archive.add("shared/Projects/Pattern.bin", bytes(range(256)) * 6 + b"!")
        archive.add("project.fat", bytes(4 * 1024 * 1024), stat.S_IFREG | 0o444)
        archive.add("TRAILER!!!", mode=0)
    if tmp.stat().st_size > 32 << 20:
        raise RuntimeError("Storage lab archive exceeds the guest limit")
    with tmp.open("rb") as src, destination.open("xb") as dst:
        shutil.copyfileobj(src, dst)
    print("Built nested storage initramfs", tmp.stat().st_size, "bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="optionally package a new guest initramfs")
    parser.add_argument("--init", type=Path, help="trusted static OsWiz Linux init")
    opt = parser.parse_args()
    if bool(opt.out) != bool(opt.init) or (opt.init and not opt.init.is_file()):
        parser.error("Provide both a new --out path and a trusted --init file")
    size = 8 if opt.out else 64
    if os.geteuid() == 0:
        raise SystemExit("Run this scratch-file experiment as a regular user.")
    with tempfile.TemporaryDirectory(prefix="oswiz-files-") as dirname:
        base = Path(dirname)
        ext = base / "linux.raw"
        nt = base / "windows.raw"
        for path in (ext, nt):
            with path.open("xb") as f:
                f.truncate(size * 1024 * 1024)
            st = path.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_dev != base.stat().st_dev:
                raise RuntimeError("Not a private regular file on the same filesystem")

        def run(*cmd):
            result = subprocess.run(cmd, check=False, cwd=base, capture_output=True,
                                    stdin=subprocess.DEVNULL, timeout=30)
            if result.returncode:
                raise RuntimeError(f"{cmd[0]} failed: {result.stderr.decode(errors='replace')}")
            return result.stdout

        run("mkfs.ext4", "-q", "-L", "LabLinux", ext.name)
        run("mkntfs", "-F", "-Q", "-L", "LabWindows", nt.name)
        for path, kind in [(ext, b"ext4"), (nt, b"ntfs")]:
            actual = run("blkid", "-p", "-s", "TYPE", "-o", "value", path.name).strip()
            if kind != actual:
                raise RuntimeError("Unexpected filesystem")
            print(path.name, actual.decode(), size, "MiB logical size")

        ext_data = b"OsWiz Linux private marker\n"
        nt_data = b"OsWiz Windows private marker\n"
        first_nt = digest(nt)
        (base / "source").write_bytes(ext_data)
        run("debugfs", "-w", "-R", "write source /identity.txt", ext.name)
        if digest(nt) != first_nt:
            raise RuntimeError("Linux write changed NTFS image")
        first_ext = digest(ext)
        (base / "source").write_bytes(nt_data)
        run("ntfscp", nt.name, "source", "/identity.txt")
        if digest(ext) != first_ext or digest(nt) == first_nt:
            raise RuntimeError("Unexpected image changes")
        if run("debugfs", "-R", "cat /identity.txt", ext.name) != ext_data:
            raise RuntimeError("ext4 readback mismatch")
        if run("ntfscat", nt.name, "/identity.txt") != nt_data:
            raise RuntimeError("NTFS readback mismatch")
        run("e2fsck", "-fn", ext.name)
        print("PASS same parent filesystem, same internal path, distinct data")
        print("PASS writing either image left the other byte-for-byte unchanged")
        if opt.out:
            build_guest(base, opt.out, opt.init)
        print("No partitions, mounts or physical devices used. No APFS test.")


if __name__ == "__main__":
    main()
