"""Inventory Windows x64 El Torito media without mounting, extracting or executing it.

Supports the single-catalog-sector, FAT12 optical profile used by the lab DVD.
Structural validation and a loader digest do not authenticate the publisher.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import sys
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from disc import Disc, Extent, SECTOR, both

MAX_FAT_BYTES = 8 << 20


def u16(data, at):
    return struct.unpack_from("<H", data, at)[0]


def u32(data, at):
    return struct.unpack_from("<I", data, at)[0]


def efi_entry(catalog):
    if (len(catalog) != SECTOR or catalog[0] != 1 or catalog[2:4] != b"\0\0"
            or catalog[30:32] != b"\x55\xaa" or sum(struct.unpack_from("<16H", catalog)) & 0xffff):
        raise ValueError("Invalid El Torito validation entry")
    candidates = []

    def entry(platform, item):
        if item[0] not in (0, 0x88):
            raise ValueError("Unsupported boot catalog record")
        if platform == 0xef and item[0] == 0x88:
            if item[1] or item[5] or any(item[12:]):
                raise ValueError("Expected plain EFI no-emulation boot image")
            candidates.append((u32(item, 8), u16(item, 6)))

    entry(catalog[1], catalog[32:64])
    pos = 64
    while any(catalog[pos:]):
        header = catalog[pos:pos + 32]
        count = u16(header, 2)
        pos += 32
        if header[0] not in (0x90, 0x91) or not count or pos + count * 32 > SECTOR:
            raise ValueError("Malformed boot catalog section")
        for _ in range(count):
            entry(header[1], catalog[pos:pos + 32])
            pos += 32
        if header[0] == 0x91:
            if any(catalog[pos:]):
                raise ValueError("Unexpected data after final section")
            break
        if not any(catalog[pos:]):
            raise ValueError("Missing final section")
    if len(candidates) != 1:
        raise ValueError("Expected exactly one bootable EFI entry")
    return candidates[0]


def fat_loader(image):
    if len(image) < 512 or image[510:512] != b"\x55\xaa" or u16(image, 11) != 512:
        raise ValueError("Invalid boot sector")
    spc, reserved, copies = image[13], u16(image, 14), image[16]
    entries, sectors, fat_size = u16(image, 17), u16(image, 19), u16(image, 22)
    if (not spc or spc & (spc - 1) or spc > 128 or not reserved or copies != 2
            or not entries or entries % 16 or not fat_size or sectors * 512 != len(image)
            or u32(image, 32) or len(image) > MAX_FAT_BYTES):
        raise ValueError("Unsupported FAT geometry")
    root = reserved + copies * fat_size
    data = root + entries // 16
    clusters = (sectors - data) // spc
    if not 1 <= clusters < 4085 or (clusters + 2) * 3 > fat_size * 1024:
        raise ValueError("Expected a bounded FAT12 image")
    fat = image[reserved * 512:(reserved + fat_size) * 512]
    if (fat[:3] != bytes([image[21], 255, 255])
            or fat != image[(reserved + fat_size) * 512:root * 512]):
        raise ValueError("Corrupt or inconsistent FAT copies")
    used = set()

    def chain(cluster):
        buf = bytearray()
        while True:
            if not 2 <= cluster < min(clusters + 2, 0xff0) or cluster in used:
                raise ValueError("Invalid, cyclic or overlapping FAT chain")
            used.add(cluster)
            offset = (data + (cluster - 2) * spc) * 512
            buf.extend(image[offset:offset + spc * 512])
            cluster = (u16(fat, cluster * 3 // 2) >> (4 * (cluster & 1))) & 0xfff
            if cluster >= 0xff8:
                return buf

    directory = image[root * 512:data * 512]
    for name in (b"EFI        ", b"BOOT       ", b"BOOTX64 EFI"):
        matches = []
        for pos in range(0, len(directory), 32):
            item = directory[pos:pos + 32]
            if not item[0]:
                break
            if item[0] != 0xe5 and item[11] != 15 and item[:11].upper() == name:
                matches.append(item)
        if len(matches) != 1:
            raise ValueError("Missing or ambiguous EFI loader path")
        item = matches[0]
        size = u32(item, 28)
        folder = name != b"BOOTX64 EFI"
        if (item[11] & 0xc8 or bool(item[11] & 16) != folder or u16(item, 20)
                or (folder and size)):
            raise ValueError("Wrong EFI directory entry type")
        directory = chain(u16(item, 26))
    if not 0 <= len(directory) - size < spc * 512 or not size:
        raise ValueError("Loader length does not match FAT chain")
    return directory[:size]


def check_pe(loader):
    if len(loader) < 64 or loader[:2] != b"MZ":
        raise ValueError("Missing DOS header")
    pe = u32(loader, 60)
    if pe < 64 or pe + 24 > len(loader) or loader[pe:pe + 4] != b"PE\0\0":
        raise ValueError("Missing PE header")
    count, optional = u16(loader, pe + 6), u16(loader, pe + 20)
    start = pe + 24
    table = start + optional
    if (u16(loader, pe + 4) != 0x8664 or not u16(loader, pe + 22) & 2 or not 1 <= count <= 96
            or optional < 112 or table + count * 40 > len(loader)
            or u16(loader, start) != 0x20b or u16(loader, start + 68) != 10):
        raise ValueError("Expected an AMD64 PE32+ EFI application")
    entry = u32(loader, start + 16)
    executable = False
    for pos in range(table, table + count * 40, 40):
        rva, size, offset = struct.unpack_from("<III", loader, pos + 12)
        if size and (offset < table + count * 40 or offset + size > len(loader)):
            raise ValueError("PE section exceeds loader bounds")
        if rva <= entry < rva + size and u32(loader, pos + 36) & 0x20000000:
            executable = True
    if not entry or not executable:
        raise ValueError("No file-backed executable EFI entry point")


def inventory(stream, region, *, require_bios=False):
    """Read only the descriptors, boot catalog and bounded FAT image."""
    if region.start < 0 or region.start % SECTOR or region.length % SECTOR:
        raise ValueError("Invalid DVD extent")

    def read(lba, length=SECTOR):
        at = lba * SECTOR
        if at < 0 or not 0 < length <= MAX_FAT_BYTES or at + length > region.length:
            raise ValueError("Read outside DVD extent")
        stream.seek(region.start + at)
        data = stream.read(length)
        if len(data) != length:
            raise ValueError("Truncated DVD")
        return data

    pvd, boot = read(16), read(17)
    if (pvd[:7] != b"\x01CD001\x01" or both(pvd, 128, 2) != SECTOR
            or both(pvd, 80) * SECTOR != region.length
            or boot[:7] != b"\x00CD001\x01" or boot[7:39].rstrip(b"\0 ") != b"EL TORITO SPECIFICATION"):
        raise ValueError("Expected Windows ISO 9660 / El Torito descriptors")
    catalog = u32(boot, 71)
    if catalog <= 17:
        raise ValueError("Invalid catalog location")
    records = read(catalog)
    lba, count = efi_entry(records)
    if lba <= 17 or lba == catalog:
        raise ValueError("Invalid EFI boot image location")
    length = u16(read(lba, 512), 19) * 512
    # UEFI optical boot: counts of 0 or 1 extend to the end of
    # the DVD. In either case bound reads further by the FAT12 BPB.
    if (count > 1 and (length > count * 512 or lba * SECTOR + count * 512 > region.length)
            or lba < catalog and lba * SECTOR + length > catalog * SECTOR):
        raise ValueError("EFI image exceeds catalog allocation")
    loader = fat_loader(read(lba, length))
    check_pe(loader)
    if require_bios:
        # Only the disposable installer boots the default PC BIOS entry.
        # A DVD that boots under UEFI alone cannot start that profile.
        entry = records[32:64]
        start, size = u32(entry, 8) * SECTOR, u16(entry, 6) * 512
        end = start + size
        if (records[1] != 0 or entry[:2] != b"\x88\x00" or entry[5]
                or not size or start < 18 * SECTOR or end > region.length
                or start <= catalog * SECTOR < end
                or (start < lba * SECTOR + length and end > lba * SECTOR)):
            raise ValueError("RAM installation requires a separate bootable x86 BIOS entry on the Tiny11 DVD")
        read(start // SECTOR, size)
    return {"catalog_lba": catalog, "efi_lba": lba, "fat_bytes": length,
            "path": r"\EFI\BOOT\BOOTX64.EFI", "machine": "AMD64", "bytes": len(loader),
            "crc32": f"{zlib.crc32(loader):08x}", "sha256": hashlib.sha256(loader).hexdigest()}


def inspect(path, combined=False):
    if combined:
        with Disc(path, allow_probe=True) as cd:
            region, _ = cd.section("windows/setup.iso")
            result = inventory(cd.stream, region)
            cd.unchanged()
            return result
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Expected a regular ISO file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Expected a regular ISO file")
        result = inventory(stream, Extent(0, info.st_size))
        now = path.lstat()
        if not os.path.samestat(info, now) or info.st_size != now.st_size or info.st_mtime_ns != now.st_mtime_ns:
            raise ValueError("DVD changed during inspection")
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--combined", action="store_true", help="read windows/setup.iso inside an OsWiz ISO")
    opts = parser.parse_args()
    try:
        print(json.dumps(inspect(opts.iso, opts.combined), indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
