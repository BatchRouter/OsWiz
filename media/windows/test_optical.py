"""Small synthetic optical fixtures. No OS image or executable is required."""
import hashlib
from io import BytesIO
import struct
import unittest
import zlib

from optical import Extent, SECTOR, inventory

CAT = 19 * SECTOR
FAT = 20 * SECTOR
DATA = FAT + 4 * 512
LOADER = DATA + 2 * 512


def example():
    dvd = bytearray(22 * SECTOR)
    pvd = 16 * SECTOR
    dvd[pvd:pvd+7] = b"\x01CD001\x01"
    struct.pack_into("<I", dvd, pvd + 80, 22)
    struct.pack_into(">I", dvd, pvd + 84, 22)
    struct.pack_into("<H", dvd, pvd + 128, SECTOR)
    struct.pack_into(">H", dvd, pvd + 130, SECTOR)
    boot = 17 * SECTOR
    descriptor = b"\x00CD001\x01EL TORITO SPECIFICATION"
    dvd[boot:boot+len(descriptor)] = descriptor
    struct.pack_into("<I", dvd, boot + 71, 19)
    dvd[CAT] = 1
    dvd[CAT+30:CAT+32] = b"\x55\xaa"
    struct.pack_into("<H", dvd, CAT + 28, -(1 + 0xaa55) & 0xffff)
    struct.pack_into("<BBH", dvd, CAT + 64, 0x91, 0xef, 1)
    struct.pack_into("<B5xHI", dvd, CAT + 96, 0x88, 1, 20)

    struct.pack_into("<HBHBHHBH", dvd, FAT + 11, 512, 1, 1, 2, 16, 8, 0xf0, 1)
    dvd[FAT+510:FAT+512] = b"\x55\xaa"
    for start in [FAT + 512, FAT + 1024]:
        # Directory clusters 2 and 3, then file chain 4 -> 5 -> EOC.
        dvd[start:start+9] = bytes.fromhex("f0 ff ff ff ff ff 05 f0 ff")
    for pos, name, kind, cluster, length in [
            (DATA - 512, b"EFI        ", 16, 2, 0), (DATA, b"BOOT       ", 16, 3, 0),
            (DATA + 512, b"BOOTX64 EFI", 32, 4, 800)]:
        struct.pack_into("<11sB14xHI", dvd, pos, name, kind, cluster, length)
    dvd[LOADER:LOADER+2] = b"MZ"
    struct.pack_into("<I", dvd, LOADER + 60, 64)
    struct.pack_into("<4sHH12xHH", dvd, LOADER + 64, b"PE\0\0", 0x8664, 1, 240, 2)
    optional = LOADER + 88
    struct.pack_into("<H", dvd, optional, 0x20b)
    struct.pack_into("<I", dvd, optional + 16, 4096)
    struct.pack_into("<H", dvd, optional + 68, 10)
    struct.pack_into("<III", dvd, optional + 240 + 12, 4096, 288, 512)
    struct.pack_into("<I", dvd, optional + 240 + 36, 0x60000020)
    dvd[LOADER+799] = 76
    dvd[LOADER+800] = 99  # FAT slack must not be hashed.
    return dvd


class OpticalInventory(unittest.TestCase):
    def test_only_ram_setup_requires_a_distinct_bios_image(self):
        dvd = example()
        region = Extent(SECTOR, len(dvd))

        def verify(data):
            return inventory(BytesIO(bytes(SECTOR) + data + bytes(SECTOR)), region, require_bios=True)

        with self.assertRaisesRegex(ValueError, "BIOS"):
            verify(dvd)
        struct.pack_into("<B5xHI", dvd, CAT + 32, 0x88, 4, 18)
        self.assertEqual(verify(dvd)["machine"], "AMD64")
        for offset, value in [(32, 0), (33, 1), (38, 0), (38, 5), (40, 17), (40, 19),
                              (40, 20), (40, 21), (40, 22)]:
            bad = dvd.copy()
            bad[CAT + offset] = value
            with self.subTest(offset=offset, value=value), self.assertRaisesRegex(ValueError, "BIOS"):
                verify(bad)

    def test_standalone_and_embedded(self):
        dvd = example()
        for start in (0, 4096):
            with self.subTest(start=start):
                stream = BytesIO(b"x" * start + dvd + b"extra")
                result = inventory(stream, Extent(start, len(dvd)))
                self.assertEqual(result["path"], r"\EFI\BOOT\BOOTX64.EFI")
                self.assertEqual(result["bytes"], 800)
                self.assertEqual(result["machine"], "AMD64")
                self.assertEqual(result["crc32"], f"{zlib.crc32(dvd[LOADER:LOADER+800]):08x}")
                self.assertEqual(result["sha256"], hashlib.sha256(dvd[LOADER:LOADER+800]).hexdigest())
                self.assertEqual((result["catalog_lba"], result["efi_lba"]), (19, 20))

    def test_corruption(self):
        for desc, at, value in [
            ("PVD size disagreement", 16 * SECTOR + 80, 21),
            ("bad boot ID", 17 * SECTOR + 7, 0),
            ("catalog out of range", 17 * SECTOR + 71, 22),
            ("checksum", CAT + 28, 0),
            ("missing final entry", CAT + 64, 0x90),
            ("wrong platform", CAT + 65, 0),
            ("oversized section", CAT + 66, 64),
            ("nonbootable entry", CAT + 96, 0),
            ("emulation mode", CAT + 97, 1),
            ("short allocation", CAT + 102, 2),
            ("EFI out of range", CAT + 104, 22),
            ("bad BPB", FAT + 13, 3),
            ("volume past end", FAT + 19, 9),
            ("damaged mirror", FAT + 1024 + 3, 0),
            ("wrong folder", DATA, ord("C")),
            ("directory as file", DATA + 512 + 11, 16),
            ("overlap", DATA + 512 + 26, 2),
            ("oversized length", DATA + 512 + 30, 1),
            ("DOS header", LOADER, 0),
            ("PE offset", LOADER + 63, 1),
            ("wrong CPU", LOADER + 68, 1),
            ("wrong subsystem", LOADER + 88 + 68, 3),
            ("section past file", LOADER + 88 + 240 + 23, 1),
            ("non-executable entry", LOADER + 88 + 240 + 39, 0),
        ]:
            with self.subTest(desc=desc):
                dvd = example()
                dvd[at] = value
                with self.assertRaises(ValueError):
                    inventory(BytesIO(dvd), Extent(0, len(dvd)))

    def test_bad_chain(self):
        for target in (0, 1, 4, 6, 0xff7, 0xfff):
            dvd = example()
            for copy in (512, 1024):
                struct.pack_into("<H", dvd, FAT + copy + 6, 0xf000 | target)
            with self.subTest(target=target), self.assertRaises(ValueError):
                inventory(BytesIO(dvd), Extent(0, len(dvd)))

    def test_duplicate_catalog_or_path(self):
        for at in (CAT + 96, DATA + 512):
            dvd = example()
            dvd[at+32:at+64] = dvd[at:at+32]
            if at == CAT + 96:
                dvd[CAT + 66] = 2
            with self.assertRaises(ValueError):
                inventory(BytesIO(dvd), Extent(0, len(dvd)))

    def test_truncation(self):
        dvd = example()
        for end in (0, 17 * SECTOR, FAT + 500, len(dvd) - 1):
            with self.subTest(end=end), self.assertRaises(ValueError):
                inventory(BytesIO(dvd[:end]), Extent(0, len(dvd)))


if __name__ == "__main__":
    unittest.main()
