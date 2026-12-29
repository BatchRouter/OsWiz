"""Build a private Intel recovery test disc from already extracted, pinned files.

Run with python -m macos.recovery_iso from media/. No downloads or mounts.
"""
import argparse
from contextlib import contextmanager
import hashlib
import io
import os
from pathlib import Path
import shutil
import stat
from struct import pack_into, unpack_from
import sys
import tempfile
from uuid import UUID
from zlib import crc32

from disc import SECTOR, both, record

LABEL = "OSWIZ_RECOVERY"
BASE_SIZE = 2_009_862_144
BASE_SHA = "0de493d02f7d3310deb5f6f414aca96f4ae03f7004fad1c7f8e1c1abc946cbf7"
HFS_SHA = "ebc5d139ecfae078dcd618e72e7b2e229de5d60cca3d5edfef995e2f43b7ed31"
BOOT_SECTORS = 8192
MARGIN = 1 << 20
DISC_SIZE = BASE_SIZE + 2 * MARGIN
DISC_SHA = "777b370ac88401396f50c9ded6c2d17ef7d45e7531868a603659c7aeecfa00eb"


def digest(stream, length):
    sha = hashlib.sha256()
    while length:
        data = stream.read(min(length, 1 << 20))
        if not data:
            raise ValueError("Truncated recovery media")
        sha.update(data)
        length -= len(data)
    return sha.hexdigest()


def volume(stream, size):
    """Recognize only this private profile after normal Intel ISO verification.

    Parse a single-sector root and require the precise tested HFS payload.
    Offsets are relative to the inner ISO. No guest-supplied filenames,
    machine options or device parameters are ever passed to the launcher.
    """
    stream.seek(16 * SECTOR)
    pvd = stream.read(SECTOR)
    if pvd[40:72].rstrip(b" ") != LABEL.encode("ascii"):
        return None
    if (len(pvd) != SECTOR or pvd[:7] != b"\x01CD001\x01"
            or both(pvd, 80) * SECTOR != size or both(pvd, 128, 2) != SECTOR):
        raise ValueError("Invalid recovery disc size")
    _, root = record(pvd[156:156 + pvd[156]], size)
    if root.flags != 2 or root.length != SECTOR:
        raise ValueError("Invalid recovery directory")
    stream.seek(root.start)
    data = stream.read(SECTOR)
    if len(data) != SECTOR:
        raise ValueError("Short recovery directory")
    entries = {}
    pos = 0
    while pos < len(data) and data[pos]:
        length = data[pos]
        name, part = record(data[pos:pos + length], size)
        if name in entries:
            raise ValueError("Duplicate recovery entry")
        entries[name] = part
        pos += length
    base = entries.get("base.gpt")
    if (any(data[pos:]) or not base or base.flags or base.length != DISC_SIZE
            or base.start < root.start + root.length):
        raise ValueError("Invalid recovery extent")
    stream.seek(base.start)
    if digest(stream, base.length) != DISC_SHA:
        raise ValueError("Recovery volume SHA-256 mismatch")
    return base


def partition(stream, output):
    """Wrap one HFS volume in a GPT with 2048-byte optical logical sectors.

    The firmware alone can read bare HFS+. XNU needs the partition scheme to
    discover its boot volume via the emulated AHCI DVD after ExitBootServices.
    All identifiers are fixed fixture values shared across test discs.
    """
    start = MARGIN // SECTOR
    blocks = DISC_SIZE // SECTOR
    entries = bytearray(128 * 128)
    span = len(entries) // SECTOR
    pack_into("<16s16sQQQ72s", entries, 0,
              UUID("48465300-0000-11aa-aa11-00306543ecac").bytes_le,
              UUID("f6e5d50b-3ef9-4bf1-93b1-65a31bcde707").bytes_le,
              start, blocks-start-1, 0, "Recovery".encode("utf-16le"))

    def header(backup):
        data = bytearray(SECTOR)
        current, other = (blocks-1, 1) if backup else (1, blocks-1)
        pack_into("<8sII8xQQQQ16sQIII", data, 0, b"EFI PART", 0x10000, 92,
                  current, other, 2+span, blocks-2-span,
                  UUID("edd24f0d-eedd-44ca-bb6f-0c1db64dae70").bytes_le,
                  blocks-1-span if backup else 2, 128, 128, crc32(entries))
        pack_into("<I", data, 16, crc32(data[:92]))
        return data

    mbr = bytearray(SECTOR)
    pack_into("<4B4BII", mbr, 446, 0, 0, 2, 0, 0xee, 255, 255, 255, 1, blocks-1)
    mbr[510:512] = b"\x55\xaa"
    output.write(mbr)
    output.write(header(False))
    output.write(entries)
    output.seek(MARGIN)
    shutil.copyfileobj(stream, output, 1 << 20)
    if output.tell() != MARGIN + BASE_SIZE:
        raise ValueError("Invalid HFS volume length")
    output.seek((blocks-1-span) * SECTOR)
    output.write(entries)
    output.write(header(True))
    output.seek(0)


def boot_image(loader, driver):
    """4 MiB FAT16 with EFI/BOOT/BOOTX64.EFI and HFS.EFI, both short names."""
    fat = bytearray(BOOT_SECTORS * 512)
    pack_into("<3s8sHBHBHHBHHHIIBBBI11s8s", fat, 0,
              b"\xeb\x3c\x90", b"OSWIZ   ", 512, 1, 1, 2, 512, BOOT_SECTORS, 0xf8,
              32, 32, 64, 0, 0, 0x80, 0, 0x29, 1, b"OSWIZTEST  ", b"FAT16   ")
    fat[510:512] = b"\x55\xaa"

    def entry(sector, index, name, cluster, size=0):
        pack_into("<11sB10xHHHI", fat, sector*512 + index*32, name,
                  32 if size else 16, 0, 33, cluster, size)

    # Reserved sector, two 32-sector FATs, 32-sector root, then cluster 2.
    chain = [0xfff8, 0xffff, 0xffff, 0xffff]
    entry(65, 0, b"EFI        ", 2)
    for sector, parent, cluster in [(97, 0, 2), (98, 2, 3)]:
        entry(sector, 0, b".          ", cluster)
        entry(sector, 1, b"..         ", parent)
    entry(97, 2, b"BOOT       ", 3)

    for sector, index, name, payload in [(98, 2, b"BOOTX64 EFI", loader),
                                         (65, 1, b"HFS     EFI", driver)]:
        start = len(chain)
        count = (len(payload) + 511) // 512
        if not count or start + count > BOOT_SECTORS - 95:
            raise ValueError("Invalid EFI file size")
        entry(sector, index, name, start, len(payload))
        chain.extend(range(start+1, start+count))
        chain.append(0xffff)
        pos = (95+start)*512
        fat[pos:pos+len(payload)] = payload
    for offset in (512, 33*512):
        pack_into(f"<{len(chain)}H", fat, offset, *chain)
    return fat


@contextmanager
def source(path, expected, limit, *, cargo=False):
    before = path.lstat()
    # Cargo hardlinks the release executable into its deps directory.
    if (not stat.S_ISREG(before.st_mode) or (not cargo and before.st_nlink != 1)
            or not 0 < before.st_size <= limit):
        raise ValueError("Expected a regular recovery file within bounds")
    with path.open("rb") as stream:
        if (not os.path.samestat(before, os.fstat(stream.fileno()))
                or digest(stream, before.st_size) != expected or stream.read(1)):
            raise ValueError("Recovery input SHA-256 mismatch")
        stream.seek(0)
        yield stream
        for now in (path.lstat(), os.fstat(stream.fileno())):
            if (not os.path.samestat(now, before) or now.st_size != before.st_size
                    or now.st_mtime_ns != before.st_mtime_ns or now.st_nlink != before.st_nlink):
                raise ValueError("Recovery source changed during assembly")


def trusted_boot_image(loader, loader_sha, driver):
    with (source(loader, loader_sha.lower(), 1 << 20, cargo=True) as exe,
          source(driver, HFS_SHA, 1 << 20) as hfs):
        binary = exe.read()
        if len(binary) < 64 or binary[:2] != b"MZ":
            raise ValueError("Expected an EFI application")
        pe = unpack_from("<I", binary, 60)[0]
        if (pe + 94 > len(binary) or binary[pe:pe+6] != b"PE\0\0\x64\x86"
                or unpack_from("<H", binary, pe+92)[0] != 10):
            raise ValueError("Expected an x64 EFI application")
        return boot_image(binary, hfs.read())


@contextmanager
def recovery_layout(fat, wrapped):
    import pycdlib

    cd = pycdlib.PyCdlib()
    cd.new(vol_ident=LABEL)
    try:
        cd.add_fp(io.BytesIO(fat), len(fat), iso_path="/EFI.IMG;1")
        cd.add_eltorito("/EFI.IMG;1", boot_load_size=BOOT_SECTORS,
                        platform_id=0xef, efi=True, media_name="noemul")
        cd.add_fp(wrapped, DISC_SIZE, iso_path="/BASE.GPT;1")
        yield cd
    finally:
        cd.close()


def build(base, loader, loader_sha, driver, output):
    from macos import intel_media

    if output.suffix.lower() != ".iso" or output.exists() or output.is_symlink():
        raise ValueError("Select an unused private .iso output")
    fat = trusted_boot_image(loader, loader_sha, driver)

    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".oswiz-") as tmp:
        pending = Path(tmp) / "disc.iso"
        with (source(base, BASE_SHA, BASE_SIZE) as stream, pending.open("x+b") as result,
              tempfile.TemporaryFile(dir=tmp) as wrapped):
            partition(stream, wrapped)
            with recovery_layout(fat, wrapped) as cd:
                cd.write_fp(result)
            size = result.seek(0, os.SEEK_END)
            intel_media.probe(result, size)
            if volume(result, size) is None:
                raise ValueError("Missing recovery volume")
            result.seek(0)
            pin = digest(result, size)
        # Exclusive publication on a local filesystem, including on POSIX.
        if os.name == "nt":
            pending.rename(output)
        else:
            os.link(pending, output)
    return pin


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("base", "loader", "driver", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--loader-sha256", required=True)
    args = parser.parse_args()
    print("Private Intel ISO SHA-256", build(args.base, args.loader, args.loader_sha256,
                                            args.driver, args.output))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, ImportError) as error:
        sys.exit(f"Recovery disc build stopped. {error}")
