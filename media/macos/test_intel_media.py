"""Offline fixtures for the optical profile. The EFI payload is inert."""
import hashlib
import io
import os
from pathlib import Path
import struct
import tempfile
import unittest

if __package__:
    from . import intel_media
else:
    import intel_media

S = 2048
CAT = 20 * S


def fixture(section=False):
    data = bytearray(24 * S)

    def both(offset, value, width=4):
        data[offset:offset + 2 * width] = value.to_bytes(width, "little") + value.to_bytes(width, "big")

    pvd = 16 * S
    data[pvd:pvd + 7] = b"\x01CD001\x01"
    both(pvd + 80, 24)
    both(pvd + 128, S, 2)
    root = pvd + 156
    data[root] = 34
    both(root + 2, 19)
    both(root + 10, S)
    data[root + 25] = 2
    both(root + 28, 1, 2)
    data[root + 32] = 1
    boot = 17 * S
    data[boot:boot + 30] = b"\x00CD001\x01EL TORITO SPECIFICATION"
    struct.pack_into("<I", data, boot + 71, 20)
    data[18 * S:18 * S + 7] = b"\xffCD001\x01"
    struct.pack_into("<BB28x2s", data, CAT, 1, 0 if section else 0xef, b"\x55\xaa")
    checksum = -sum(struct.unpack_from("<16H", data, CAT)) & 0xffff
    struct.pack_into("<H", data, CAT + 28, checksum)
    struct.pack_into("<B5xHI", data, CAT + 32, 0x88, 4, 21)
    if section:
        struct.pack_into("<BBH", data, CAT + 64, 0x91, 0xef, 1)
        struct.pack_into("<B5xHI", data, CAT + 96, 0x88, 8, 22)
    return bytes(data)


class IntelMedia(unittest.TestCase):
    def test_digest_and_metadata(self):
        data = fixture()
        sha = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Test.ISO"
            path.write_bytes(data)
            meta = intel_media.inspect(path, sha.upper())
            self.assertEqual(meta, {"profile": "intel-efi", "bytes": len(data), "sha256": sha})
            for bad in (None, sha[:-1], "0" * 64, "z" * 64):
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    intel_media.inspect(path, bad)
            other = path.rename(path.with_suffix(".ipsw"))
            with self.assertRaises(ValueError):
                intel_media.inspect(other, sha)
            os.link(other, path)
            with self.assertRaises(ValueError):
                intel_media.inspect(path, sha)
        intel_media.check(meta, len(data), sha)
        for bad in (None, dict(meta, profile="other"), dict(meta, bytes=float(len(data))),
                    dict(meta, extra=True), dict(meta, bytes=len(data) + S), dict(meta, sha256=sha.upper())):
            with self.assertRaises(ValueError):
                intel_media.check(bad, len(data), sha)

    def test_initial_and_section(self):
        for data in (fixture(), fixture(True)):
            intel_media.probe(io.BytesIO(data), len(data))

    def test_multiple_sections_and_bounded_reads(self):
        class BoundedStream(io.BytesIO):
            reads = 0

            def read(self, size=-1):
                self.reads += 1
                if size != S or self.reads > 4:
                    raise AssertionError("Unexpected ISO metadata read")
                return super().read(size)

        data = bytearray(fixture(True))
        data[CAT + 128:CAT + 192] = data[CAT + 64:CAT + 128]
        data[CAT + 64:CAT + 66] = b"\x90\x00"
        intel_media.probe(BoundedStream(data), len(data))
        # An earlier match cannot hide a malformed final section.
        data[CAT + 65] = 0xef
        data[CAT + 130] = 255
        with self.assertRaises(ValueError):
            intel_media.probe(BoundedStream(data), len(data))

    def test_bad_layouts(self):
        for offset, value in (
            (16 * S + 1, 0), (16 * S + 80, 23), (16 * S + 129, 0),
            (16 * S + 181, 0), (17 * S + 7, 0), (17 * S + 71, 24),
            (17 * S + 71, 19), (18 * S, 2), (CAT + 28, 0), (CAT + 30, 0),
            (CAT + 64, 0x90), (CAT + 65, 0), (CAT + 66, 0), (CAT + 67, 1),
            (CAT + 96, 0), (CAT + 97, 1), (CAT + 102, 0), (CAT + 102, 9),
            (CAT + 104, 0), (CAT + 104, 19), (CAT + 104, 20), (CAT + 104, 24),
        ):
            data = bytearray(fixture(True))
            data[offset] = value
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                intel_media.probe(io.BytesIO(data), len(data))
        data = fixture()
        for size in (len(data) - 1, len(data) - S, len(data) + S):
            with self.assertRaises(ValueError):
                intel_media.probe(io.BytesIO(data[:size]), size)

    def test_generated_discs(self):
        try:
            import pycdlib
        except ImportError:
            self.skipTest("Optional pycdlib unavailable")
        for hybrid in (False, True):
            image = pycdlib.PyCdlib()
            image.new()
            try:
                if hybrid:
                    image.add_fp(io.BytesIO(bytes(S)), S, iso_path="/BIOS.IMG;1")
                    image.add_eltorito("/BIOS.IMG;1")
                image.add_fp(io.BytesIO(bytes(2 * S)), 2 * S, iso_path="/EFI.IMG;1")
                image.add_eltorito("/EFI.IMG;1", platform_id=0xef, efi=True)
                output = io.BytesIO()
                image.write_fp(output)
                intel_media.probe(output, len(output.getvalue()))
            finally:
                image.close()
