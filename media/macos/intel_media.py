"""Inspect a user-selected Intel ISO profile without mounting or running it.

El Torito identifies EFI media. It cannot confirm x64 code, macOS, provenance
or whether the image will boot. The profile is the caller's selection.
"""
import hashlib
import os
from pathlib import Path
import re
import stat
import struct

INTEL = "macos/intel.iso"
SECTOR = 2048


def check(meta, length, sha):
    if (not isinstance(meta, dict) or type(meta.get("bytes")) is not int
            or type(length) is not int or length < 22 * SECTOR or length % SECTOR
            or not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha)
            or meta != {"profile": "intel-efi", "bytes": length, "sha256": sha}):
        raise ValueError("Invalid Intel ISO metadata or digest")


def _both(data, offset, width=4):
    value = int.from_bytes(data[offset:offset + width], "little")
    if value != int.from_bytes(data[offset + width:offset + 2 * width], "big"):
        raise ValueError("Inconsistent ISO volume metadata")
    return value


def _entries(catalog):
    # Limit this profile to a single 2048-byte boot catalog sector.
    header = catalog[:32]
    if (header[0] != 1 or header[2:4] != b"\0\0" or header[30:] != b"\x55\xaa"
            or sum(struct.unpack("<16H", header)) & 0xffff):
        raise ValueError("Invalid El Torito validation entry")
    yield header[1], catalog[32:64]
    pos = 64
    if not any(catalog[pos:]):
        return
    while pos < SECTOR:
        kind, platform, count = struct.unpack_from("<BBH", catalog, pos)
        pos += 32
        if kind not in (0x90, 0x91) or not count or pos + count * 32 > SECTOR:
            raise ValueError("Invalid or oversized El Torito section")
        for _ in range(count):
            yield platform, catalog[pos:pos + 32]
            pos += 32
        if kind == 0x91:
            if any(catalog[pos:]):
                raise ValueError("Unexpected data after final El Torito section")
            return
    raise ValueError("Missing final El Torito section")


def probe(stream, size):
    """Check bounded ISO 9660 and EFI catalog metadata in a file or disc.Archive."""
    if type(size) is not int or size % SECTOR or stream.seek(0, os.SEEK_END) != size:
        raise ValueError("Expected a complete, sector-aligned optical ISO")

    def sector(lba):
        if not 16 <= lba < size // SECTOR:
            raise ValueError("ISO sector outside image")
        stream.seek(lba * SECTOR)
        block = stream.read(SECTOR)
        if len(block) != SECTOR:
            raise ValueError("Truncated ISO sector")
        return block

    pvd = sector(16)
    blocks = _both(pvd, 80)
    if (pvd[:7] != b"\x01CD001\x01" or _both(pvd, 128, 2) != SECTOR
            or blocks > size // SECTOR):
        raise ValueError("Expected an ISO 9660 primary volume")
    boot = sector(17)
    if boot[:39] != b"\x00CD001\x01" + b"EL TORITO SPECIFICATION".ljust(32, b"\0"):
        raise ValueError("Missing El Torito boot record")
    catalog = struct.unpack_from("<I", boot, 71)[0]
    for end in range(18, min(blocks, 80)):
        descriptor = sector(end)
        if descriptor[1:7] != b"CD001\x01" or descriptor[0] not in (2, 3, 255):
            raise ValueError("Unsupported ISO volume descriptor")
        if descriptor[0] == 255:
            break
    else:
        raise ValueError("Missing ISO volume descriptor terminator")

    root = _both(pvd, 158)
    root_size = _both(pvd, 166)
    if (pvd[156:158] != b"\x22\0" or pvd[181] != 2 or pvd[188:190] != b"\x01\0"
            or root <= end or not root_size or root_size % SECTOR
            or root + root_size // SECTOR > blocks or not end < catalog < blocks
            or root <= catalog < root + root_size // SECTOR):
        raise ValueError("Invalid ISO root directory or boot catalog location")

    found = False
    for platform, entry in _entries(sector(catalog)):
        if entry[0] not in (0, 0x88):
            raise ValueError("Invalid El Torito boot indicator")
        if platform != 0xef or entry[0] != 0x88:
            continue
        count, start = struct.unpack_from("<HI", entry, 6)
        # Load counts use 512-byte units, while addresses use ISO sectors.
        stop = start + (count + 3) // 4
        if (entry[1] or not count or start <= end or stop > blocks
                or start <= catalog < stop or (start < root + root_size // SECTOR and root < stop)):
            raise ValueError("Invalid EFI no-emulation image range")
        found = True
    if not found:
        raise ValueError("Expected an EFI no-emulation boot entry")


def inspect(path, expected):
    path = Path(path)
    if not isinstance(expected, str) or not re.fullmatch("[0-9a-fA-F]{64}", expected):
        raise ValueError("Supply the expected Intel ISO SHA-256")
    source = path.lstat()
    if path.suffix.lower() != ".iso" or not stat.S_ISREG(source.st_mode) or source.st_nlink != 1:
        raise ValueError("Supply a regular .iso file without links")

    def unchanged(current):
        if (not os.path.samestat(source, current) or current.st_size != source.st_size
                or current.st_mtime_ns != source.st_mtime_ns or current.st_nlink != 1
                or not stat.S_ISREG(current.st_mode)):
            raise ValueError("Intel ISO changed during inspection")

    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
             | getattr(os, "O_BINARY", 0))
    with os.fdopen(os.open(path, flags), "rb") as stream:
        unchanged(os.fstat(stream.fileno()))
        probe(stream, source.st_size)
        stream.seek(0)
        sha = hashlib.sha256()
        left = source.st_size
        while left:
            chunk = stream.read(min(left, 1 << 20))
            if not chunk:
                raise ValueError("Truncated Intel ISO")
            sha.update(chunk)
            left -= len(chunk)
        unchanged(os.fstat(stream.fileno()))
        unchanged(path.lstat())
    if sha.hexdigest() != expected.lower():
        raise ValueError("Intel ISO SHA-256 mismatch")
    return {"profile": "intel-efi", "bytes": source.st_size, "sha256": sha.hexdigest()}
