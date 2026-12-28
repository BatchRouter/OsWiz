"""Synthetic data only. Do not fetch a driver or operating system for CI."""
import hashlib
import importlib.util
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
from zlib import crc32

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from disc import Archive, Extent, SECTOR
from macos import recovery_iso as lab


def sha(data):
    return hashlib.sha256(data).hexdigest()


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.payload = b"fixture!" * 512
        self.size = 2 * lab.MARGIN + len(self.payload)
        self.enterContext(patch.multiple(lab, BASE_SIZE=len(self.payload),
                                         BASE_SHA=sha(self.payload), DISC_SIZE=self.size))
        self.wrapped = io.BytesIO()
        lab.partition(io.BytesIO(self.payload), self.wrapped)
        self.enterContext(patch.object(lab, "DISC_SHA", sha(self.wrapped.getvalue())))

    def test_primary_and_backup_gpt_use_optical_sectors(self):
        data = self.wrapped.getvalue()
        self.assertEqual(len(data), self.size)
        self.assertEqual(data[lab.MARGIN:-lab.MARGIN], self.payload)
        self.assertEqual(data[510:512], b"\x55\xaa")
        last = self.size // SECTOR - 1
        for current, other in [(1, last), (last, 1)]:
            h = bytearray(data[current*SECTOR:current*SECTOR+92])
            self.assertEqual(h[:8], b"EFI PART")
            self.assertEqual(struct.unpack_from("<QQ", h, 24), (current, other))
            checksum = struct.unpack_from("<I", h, 16)[0]
            struct.pack_into("<I", h, 16, 0)
            self.assertEqual(crc32(h), checksum)
            table, count, width, checksum = struct.unpack_from("<QIII", h, 72)
            entries = data[table*SECTOR:table*SECTOR+count*width]
            self.assertEqual(crc32(entries), checksum)
            first, final = struct.unpack_from("<QQ", entries, 32)
            self.assertEqual(data[first*SECTOR:(final+1)*SECTOR], self.payload)
        with self.assertRaises(ValueError):
            lab.partition(io.BytesIO(self.payload[:-1]), io.BytesIO())

    def test_fat_chain_and_size_limits(self):
        fat = lab.boot_image(b"x"*513, b"driver")
        self.assertEqual(len(fat), 4 << 20)
        self.assertEqual(fat[512:33*512], fat[33*512:65*512])
        self.assertEqual(struct.unpack_from("<3H", fat, 520), (5, 0xffff, 0xffff))
        self.assertEqual(fat[99*512:99*512+513], b"x"*513)
        self.assertEqual(fat[101*512:101*512+6], b"driver")
        for payload in (b"", b"x"*(4 << 20)):
            with self.assertRaises(ValueError):
                lab.boot_image(payload, b"x")

    def test_generic_and_corrupt_volumes(self):
        size = 20 * SECTOR
        stream = io.BytesIO(bytes(size))
        self.assertIsNone(lab.volume(stream, size))
        stream.seek(16*SECTOR + 40)
        stream.write(lab.LABEL.encode().ljust(32))
        with self.assertRaisesRegex(ValueError, "size"):
            lab.volume(stream, size)
        with self.assertRaisesRegex(ValueError, "Truncated"):
            lab.digest(io.BytesIO(b"x"), 2)

    @unittest.skipUnless(importlib.util.find_spec("pycdlib"), "optional local builder")
    def test_build_reopen_nested_volume_and_reject_tampering(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        exe, driver, vol, out = [root / n for n in ("ldr", "driver", "base", "out.iso")]
        fake = bytearray(256)
        fake[:2] = b"MZ"
        struct.pack_into("<I", fake, 60, 80)
        fake[80:86] = b"PE\0\0\x64\x86"
        struct.pack_into("<H", fake, 172, 10)
        exe.write_bytes(fake)
        driver.write_bytes(b"fixture")
        vol.write_bytes(self.payload)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            lab.build(vol, exe, sha(fake), driver, out)
        self.assertFalse(out.exists())
        with patch.object(lab, "HFS_SHA", sha(b"fixture")):
            pin = lab.build(vol, exe, sha(fake), driver, out)
            with self.assertRaisesRegex(ValueError, "unused"):
                lab.build(vol, exe, sha(fake), driver, out)
        data = out.read_bytes()
        self.assertEqual(sha(data), pin)
        with tempfile.TemporaryFile() as combined:
            combined.write(bytes(SECTOR) + data + bytes(SECTOR))
            combined.flush()
            with Archive(combined, Extent(SECTOR, len(data))) as stream:
                part = lab.volume(stream, len(data))
                self.assertEqual(part.length, self.size)
                self.assertEqual(data[part.start:part.start+part.length], self.wrapped.getvalue())
                combined.seek(SECTOR + part.start + lab.MARGIN)
                combined.write(b"!")
                combined.flush()
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    lab.volume(stream, len(data))
