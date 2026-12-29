"""No mounting, Windows utilities or real installation media needed."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import preflight
import stage_udf


def wim(count=1, arch=9):
    entries = "".join(
        f'<IMAGE INDEX="{i}"><NAME>Windows 11 Pro</NAME><WINDOWS><ARCH>{arch}</ARCH>'
        '<INSTALLATIONTYPE>Client</INSTALLATIONTYPE><LANGUAGES><LANGUAGE>fr-FR</LANGUAGE>'
        '<DEFAULT>fr-FR</DEFAULT></LANGUAGES><VERSION><BUILD>26100</BUILD></VERSION>'
        '</WINDOWS></IMAGE>' for i in range(1, count + 1))
    xml = b"\xff\xfe" + f"<WIM>{entries}</WIM>".encode("utf-16le")
    header = bytearray(208)
    struct.pack_into("<8sI", header, 0, b"MSWIM\0\0\0", 208)
    struct.pack_into("<HHI", header, 40, 1, 1, count)
    struct.pack_into("<QQQ", header, 72, len(xml) | 2 << 56, 208, len(xml))
    return header + xml


class Image(BytesIO):
    def length(self):
        return len(self.getvalue())


class Disc:
    def __init__(self):
        self.data = wim()
        self.names = ["Install.WIM", "boot.wim"]
        self.eltorito_boot_catalog = SimpleNamespace(
            validation_entry=SimpleNamespace(platform_id=0xef),
            initial_entry=SimpleNamespace(boot_indicator=0x88, boot_media_type=0), sections=[])

    def has_udf(self):
        return True

    def walk(self, udf_path):
        yield "/", [], ["setup.exe"]
        yield "/boot", [], ["etfsboot.com"]
        yield "/efi/boot", [], ["bootx64.efi"]
        yield "/efi/microsoft/boot", [], ["efisys.bin"]
        yield "/Sources", [], self.names

    def open_file_from_iso(self, udf_path):
        if udf_path != "/Sources/Install.WIM":
            raise ValueError("Unexpected filename")
        return Image(self.data)

    def open_fp(self, stream):
        if stream.writable() or stream.tell() != 0:
            raise ValueError("Expected read-only DVD positioned at start")

    def close(self):
        pass


class PreflightTests(unittest.TestCase):
    def test_synthetic_udf_round_trip(self):
        try:
            import pycdlib
        except ImportError:
            self.skipTest("optional pycdlib not installed")
        # A genuine UDF filesystem, with synthetic headers and no boot code.
        source = pycdlib.PyCdlib()
        source.new(interchange_level=3, udf="2.60")
        for path in ("/boot", "/efi", "/efi/microsoft", "/efi/microsoft/boot", "/efi/boot", "/sources"):
            source.add_directory(iso_path=path.upper(), udf_path=path)
        payload = bytes(wim())
        for path in ("/setup.exe", "/boot/etfsboot.com", "/efi/microsoft/boot/efisys.bin",
                     "/efi/boot/bootx64.efi", "/sources/boot.wim", "/sources/install.wim", "/empty"):
            content = payload if path.endswith("install.wim") else bytes(0 if path == "/empty" else 2048)
            source.add_fp(BytesIO(content), len(content), iso_path=path.upper() + ";1", udf_path=path)
        source.add_eltorito("/EFI/MICROSOFT/BOOT/EFISYS.BIN;1", platform_id=0xef, efi=True)
        # Match Windows media, where the optical catalog isn't a setup file.
        source.rm_hard_link(udf_path="/boot.cat")
        encoded = BytesIO()
        source.write_fp(encoded)
        source.close()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.iso"
            path.write_bytes(encoded.getvalue())
            expected = sha256(encoded.getvalue()).hexdigest()
            result = preflight.inspect(path, expected, 1, sha256(payload).hexdigest())
            self.assertEqual(result["builder_args"][-3:], ["--locale", "fr-FR", "--stock"])
            destination = Path(tmp) / "new private tree"
            with self.assertRaisesRegex(ValueError, "DVD SHA-256"):
                preflight.inspect(path, "0" * 64, 1, extract=destination)
            self.assertFalse(destination.exists())
            with patch.object(stage_udf.shutil, "disk_usage", return_value=SimpleNamespace(free=0)):
                with self.assertRaisesRegex(ValueError, "Insufficient space"):
                    preflight.inspect(path, expected, 1, extract=destination)
            self.assertFalse(destination.exists())
            with patch.object(stage_udf.shutil, "disk_usage", return_value=SimpleNamespace(free=1 << 30)):
                result = preflight.inspect(path, expected, 1, extract=destination)
            tree = Path(result["source_dir"])
            self.assertEqual(tree, destination / "media")
            self.assertEqual(result["install_sha256"], sha256(payload).hexdigest())
            self.assertEqual(result["staged_files"], 7)
            self.assertEqual(result["staged_bytes"], len(payload) + 5 * 2048)
            self.assertEqual((tree / "empty").read_bytes(), b"")
            with self.assertRaises(FileExistsError):
                preflight.inspect(path, expected, 1, extract=destination)
            self.assertEqual((tree / "sources/install.wim").read_bytes(), payload)
            self.assertEqual(path.read_bytes(), encoded.getvalue())

    def test_select_edition_and_reject_multi_image_output(self):
        disc = Disc()
        disc.data = wim(2)
        result = preflight.inspect_dvd(disc, 2)
        self.assertEqual((result["image_count"], result["index"], result["locale"]), (2, 2, "fr-FR"))
        with self.assertRaisesRegex(ValueError, "single exported"):
            preflight.inspect_dvd(disc, 1, sha256(disc.data).hexdigest())
        with self.assertRaises(ValueError):
            preflight.inspect_dvd(disc, 3)

    def test_malformed_image(self):
        for pos, value in [(0, 0), (40, 2), (42, 2), (44, 2), (79, 4), (80, 0), (95, 1), (208, 0)]:
            data = wim()
            data[pos] = value
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                preflight.edition(Image(data), len(data), 1)
        data = wim(arch=12)
        with self.assertRaisesRegex(ValueError, "x64"):
            preflight.edition(Image(data), len(data), 1)

    def test_reject_ambiguous_or_customized_media(self):
        for name in ("INSTALL.WIM", "Install.esd", "install2.swm", "PID.TXT", "AutoUnattend.xml", "$OEM$"):
            disc = Disc()
            disc.names.append(name)
            with self.subTest(name=name), self.assertRaises(ValueError):
                preflight.inspect_dvd(disc, 1)
        disc = Disc()
        disc.eltorito_boot_catalog.initial_entry.boot_media_type = 1
        with self.assertRaisesRegex(ValueError, "EFI"):
            preflight.inspect_dvd(disc, 1)

    def test_verified_export_and_builder_handoff(self):
        disc = Disc()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"pycdlib": SimpleNamespace(PyCdlib=lambda: disc)}):
            path = Path(tmp) / "private media.iso"
            path.write_bytes(b"synthetic ISO")
            expected = sha256(path.read_bytes()).hexdigest()
            image = sha256(disc.data).hexdigest()
            result = preflight.inspect(path, expected.upper(), 1, image.upper())
            self.assertEqual(result["builder_args"], ["--windows", str(path.absolute()),
                             "--windows-sha256", expected, "--image-index", "1", "--locale", "fr-FR", "--stock"])
            self.assertNotIn("builder_args", preflight.inspect(path, expected, 1))
            with self.assertRaisesRegex(ValueError, "DVD SHA-256"):
                preflight.inspect(path, "0" * 64, 1)
            with self.assertRaisesRegex(ValueError, "Packaged WIM"):
                preflight.inspect(path, expected, 1, "0" * 64)
            self.assertEqual(path.read_bytes(), b"synthetic ISO")


if __name__ == "__main__":
    unittest.main()
