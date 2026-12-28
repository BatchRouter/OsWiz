"""Exercise the Windows copy path without a private DVD or a running WSL host."""
from argparse import Namespace
import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from disc import Archive, Disc, Extent
from pack_windows import assemble, transfer, native_layout, MAC, WINDOWS


class NativePackingTests(unittest.TestCase):
    def desktop(self, path, boot_table=True):
        try:
            import pycdlib
        except ImportError:
            self.skipTest("Optional Tiny11 dependency pycdlib is unavailable")
        image = pycdlib.PyCdlib()
        image.new(interchange_level=3, rock_ridge="1.09", vol_ident="OSWIZ")
        image.add_directory(iso_path="/BOOT", rr_name="boot")
        image.add_directory(iso_path="/BOOT/GRUB", rr_name="grub")
        image.add_fp(BytesIO(bytes(8192)), 8192, iso_path="/BOOT/GRUB/BIOS.IMG;1", rr_name="bios.img")
        image.add_eltorito("/BOOT/GRUB/BIOS.IMG;1", boot_info_table=boot_table)
        meta = {"format": 1, "profile": "ShellWiz", "boot": ["GRUB BIOS", "KernelWiz", "Linux"], "files": {}}
        data = json.dumps(meta).encode()
        image.add_fp(BytesIO(data), len(data), iso_path="/MANIFEST.JSON;1", rr_name="manifest.json")
        image.write(str(path))
        image.close()
        return meta

    def test_native_bios_assembly_without_wsl(self):
        with tempfile.TemporaryDirectory() as folder, patch("pack_windows.subprocess.run") as wsl:
            path = Path(folder) / "base.iso"
            meta = self.desktop(path)
            for name, data in [(WINDOWS[0], b"dvd"), (MAC, b"ipsw")]:
                meta["files"][name] = dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
                out = Path(folder) / (name.split("/")[0] + ".iso")
                with Disc(path) as base, tempfile.TemporaryFile() as backing:
                    backing.write(b"prefixipswtail")
                    backing.flush()
                    restore = Archive(backing, Extent(6, 4)) if name == MAC else None
                    native_layout(base, meta, BytesIO(b"dvd"), restore, out)
                    base.unchanged()
                with Disc(out) as product:
                    self.assertEqual(product.meta, meta)
                    for part in meta["files"]:
                        product.verify(part)
            wsl.assert_not_called()

    def test_native_rejects_missing_grub_table(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "base.iso"
            meta = self.desktop(path, boot_table=False)
            out = Path(folder) / "output.iso"
            with Disc(path) as base, self.assertRaisesRegex(ValueError, "GRUB"):
                native_layout(base, meta, BytesIO(b"dvd"), None, out)
            self.assertFalse(out.exists())

    def test_exact_extents(self):
        target = BytesIO(b"header........tail")
        transfer(BytesIO(b"prefix12345678suffix"), 6, target, Namespace(start=6, length=8))
        self.assertEqual(target.getvalue(), b"header12345678tail")

    def test_short_input_fails(self):
        with self.assertRaisesRegex(ValueError, "Truncated"):
            transfer(BytesIO(b"clip"), 0, BytesIO(), Namespace(start=0, length=5))

    def test_refuses_overwrite_and_ambiguous_source(self):
        with tempfile.TemporaryDirectory() as folder, patch("pack_windows.Disc") as disc:
            path = Path(folder) / "existing.iso"
            path.write_bytes(b"untouched")
            args = Namespace(output=path)
            with self.assertRaisesRegex(ValueError, "new ISO"):
                assemble(args)
            self.assertEqual(path.read_bytes(), b"untouched")
            args.output = path.with_name("new.iso")
            args.source, args.source_sha256 = path, "a" * 64
            args.macos_image, args.macos_sha256 = path, "b" * 64
            with self.assertRaisesRegex(ValueError, "one optional IPSW"):
                assemble(args)
            self.assertFalse(args.output.exists())
            disc.assert_not_called()
