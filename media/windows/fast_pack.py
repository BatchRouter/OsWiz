"""Build the WSL2 desktop cache from the exact standalone ShellWiz ISO."""
import argparse
import gzip
import hashlib
from pathlib import Path
import stat
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from disc import Disc
from fast_guest import BINARIES, LIBS, MAC_VIEWER, members


def selected(name, mode):
    if name == "TRAILER!!!":
        return True
    if not stat.S_ISREG(mode):
        return False
    if name.startswith(LIBS):
        # Mesa and its driver stack must come from the WSL2 distribution.
        return not name[len(LIBS):].startswith(("libLLVM", "libgallium", "libicudata", "dri/"))
    return (name in BINARIES or name == MAC_VIEWER or
            name.startswith(("etc/xdg/", "etc/fonts/", "usr/share/", "usr/local/lib/")))


def pack(iso, digest, output):
    with Disc(iso) as disc:
        if disc.verify_image() != digest or set(disc.meta["files"]) != {
                "boot/kernel.bin", "boot/guest.bin", "boot/grub/grub.cfg"}:
            raise ValueError("Expected a pinned standalone OsWiz desktop")
        data = disc.read(disc.section("boot/guest.bin")[0], 320 << 20)
        disc.unchanged()
    kernel, compressed = struct.unpack_from("<II", data, 8)
    if data[:8] != b"OSWIZL2\x04" or 16+kernel+compressed != len(data):
        raise ValueError("Unsupported OsWiz desktop")
    archive = gzip.decompress(data[16+kernel:])
    found = set()
    with output.open("xb") as target:
        target.write(b"OWCACHE1" + bytes.fromhex(digest))
        with gzip.GzipFile(filename="", mode="wb", fileobj=target, compresslevel=2, mtime=0) as cache:
            for name, mode, _, _, start, end in members(archive):
                if selected(name, mode):
                    cache.write(memoryview(archive)[start:end])
                    if name in BINARIES:
                        found.add(name)
    if found != BINARIES:
        raise ValueError("Missing desktop applications")
    with output.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("iso", type=Path)
    parser.add_argument("digest")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(pack(args.iso, args.digest.lower(), args.output))
