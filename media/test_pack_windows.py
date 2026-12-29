"""Exercise the Windows copy path without a private DVD or a running WSL host."""
from argparse import Namespace
from contextlib import nullcontext
import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from disc import Archive, Disc, Extent
from macos.intel_media import INTEL
from macos.test_intel_media import fixture
from pack_windows import assemble, transfer, native_layout, publish, MAC, WINDOWS
from refresh import BOOT


class NativePackingTests(unittest.TestCase):
    def test_publication_never_replaces_a_file_created_during_assembly(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, out = root / "temporary.iso", root / "destination.iso"
            source.write_bytes(b"new")
            out.write_bytes(b"other")
            with self.assertRaises(FileExistsError):
                publish(source, out)
            self.assertEqual(source.read_bytes(), b"new")
            self.assertEqual(out.read_bytes(), b"other")
            publish(source, root / "available.iso")
            self.assertEqual((root / "available.iso").read_bytes(), b"new")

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
        for key in BOOT:
            data = key.encode()
            image.add_fp(BytesIO(data), len(data), iso_path="/" + key.upper() + ";1", rr_name=Path(key).name)
            meta["files"][key] = dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        data = json.dumps(meta).encode()
        image.add_fp(BytesIO(data), len(data), iso_path="/MANIFEST.JSON;1", rr_name="manifest.json")
        image.write(str(path))
        image.close()
        return meta

    def test_native_intel_install_and_reuse(self):
        with (tempfile.TemporaryDirectory() as folder, patch("pack_windows.subprocess.run") as wsl,
              patch.dict("os.environ", OSWIZ_OPTICAL_LAYOUT="python"), patch("pack_windows.verify") as verify):
            root = Path(folder)
            base, dvd, intel = root / "base.iso", root / "tiny.iso", root / "intel.iso"
            self.desktop(base)
            dvd.write_bytes(b"d" * 2048)
            verify.return_value = dict(bytes=2048, iso_sha256=hashlib.sha256(dvd.read_bytes()).hexdigest(),
                                       locale="en-US", warnings=[])
            payload = fixture()
            intel.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()
            args = Namespace(base_iso=base, base_sha256=hashlib.sha256(base.read_bytes()).hexdigest(),
                             tiny11_iso=dvd, tiny11_report=root / "report.json", source=None, source_sha256=None,
                             macos_image=None, macos_sha256=None, output=root / "new.iso", require_all=True)
            with self.assertRaisesRegex(ValueError, "required"):
                assemble(args)
            args.intel_iso, args.intel_sha256 = intel, "0" * 64
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                assemble(args)
            self.assertFalse(args.output.exists())
            args.intel_sha256 = digest.upper()
            first = assemble(args)
            args.source, args.source_sha256 = args.output, first
            args.intel_iso, args.intel_sha256 = None, None
            args.output = root / "reused.iso"
            with patch.dict("os.environ", OSWIZ_OPTICAL_LAYOUT="wsl"), self.assertRaisesRegex(ValueError, "python"):
                assemble(args)
            second = assemble(args)
            for path, sha in ((args.source, first), (args.output, second)):
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), sha)
                with Disc(path) as product:
                    self.assertEqual(product.meta["macos"], dict(profile="intel-efi", bytes=len(payload), sha256=digest))
                    self.assertNotIn(MAC, product.meta["files"])
                    self.assertEqual(product.read(product.verify(INTEL), len(payload)), payload)
                    self.assertEqual(product.intel(digest).length, len(payload))
                    with self.assertRaises(ValueError):
                        product.intel("0" * 64)
                    product.meta["files"][MAC] = product.meta["files"][INTEL]
                    with self.assertRaises(ValueError):
                        product.intel(digest)
            wsl.assert_not_called()

    def test_refresh_keeps_both_embedded_images_without_source_dvds(self):
        with (tempfile.TemporaryDirectory() as folder, patch("pack_windows.subprocess.run") as wsl,
              patch.dict("os.environ", OSWIZ_OPTICAL_LAYOUT="python"), patch("pack_windows.verify") as verify):
            root = Path(folder)
            base, original = root / "base.iso", root / "combined.iso"
            meta = self.desktop(base)
            dvd, intel = b"w"*2048, fixture()
            meta["windows"] = dict(boot="separate-guest", index=1, locale="en-US", slim=False, profile="tiny11")
            for name, data in ((WINDOWS[0], dvd), (INTEL, intel)):
                meta["files"][name] = dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
            meta["macos"] = dict(profile="intel-efi", **meta["files"][INTEL])
            with Disc(base) as desktop:
                native_layout(desktop, meta, BytesIO(dvd), BytesIO(intel), original)
            args = Namespace(base_iso=base, base_sha256=hashlib.sha256(base.read_bytes()).hexdigest(),
                             source=original, source_sha256=hashlib.sha256(original.read_bytes()).hexdigest(),
                             tiny11_iso=None, tiny11_report=None, macos_image=None, macos_sha256=None,
                             output=root / "updated.iso", reuse_tiny11=True, require_all=True)
            for option, value in (("tiny11_iso", base), ("tiny11_report", base), ("source_sha256", "0"*64),
                                  ("reuse_tiny11", False), ("base_sha256", "1"*64)):
                with patch.object(args, option, value), self.assertRaises(ValueError):
                    assemble(args)
                self.assertFalse(args.output.exists())
            digest = assemble(args)
            with Disc(args.output) as cd:
                self.assertEqual(cd.verify_image(), digest)
                self.assertEqual(cd.meta, meta)
                self.assertEqual(cd.read(cd.verify(WINDOWS[0]), len(dvd)), dvd)
                self.assertEqual(cd.read(cd.verify(INTEL), len(intel)), intel)
            self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), args.source_sha256)
            with Disc(original) as cd:
                start = cd.section(WINDOWS[0])[0].start
            with original.open("r+b") as output:
                output.seek(start)
                output.write(b"!")
            args.source_sha256 = hashlib.sha256(original.read_bytes()).hexdigest()
            args.output = root / "damaged.iso"
            with self.assertRaises(ValueError):
                assemble(args)
            self.assertFalse(args.output.exists())
            wsl.assert_not_called()
            verify.assert_not_called()

    def test_sierra_embeds_only_the_prepared_intel_disc(self):
        with (tempfile.TemporaryDirectory() as folder, patch("pack_windows.subprocess.run") as wsl,
              patch.dict("os.environ", OSWIZ_OPTICAL_LAYOUT="python"), patch("pack_windows.verify") as verify,
              patch("pack_windows.sierra.prepare") as prepare):
            root = Path(folder)
            base, dvd, dmg = root / "base.iso", root / "tiny.iso", root / "InstallOS.dmg"
            self.desktop(base)
            dvd.write_bytes(b"d" * 2048)
            dmg.write_bytes(b"private-input-only")
            verify.return_value = dict(bytes=2048, iso_sha256=hashlib.sha256(dvd.read_bytes()).hexdigest(),
                                       locale="en-US", warnings=[])
            converted = root / "recovery.iso"
            converted.write_bytes(fixture())
            expected = hashlib.sha256(fixture()).hexdigest()
            prepare.return_value = nullcontext((converted, expected))
            args = Namespace(base_iso=base, base_sha256=hashlib.sha256(base.read_bytes()).hexdigest(),
                             tiny11_iso=dvd, tiny11_report=root / "report.json", source=None, source_sha256=None,
                             macos_image=None, macos_sha256=None, output=root / "new.iso", require_all=True,
                             sierra_dmg=dmg, sierra_sha256="b" * 64)
            with patch.object(args, "macos_image", dmg), self.assertRaisesRegex(ValueError, "one optional"):
                assemble(args)
            with patch.dict("os.environ", OSWIZ_OPTICAL_LAYOUT="wsl"), self.assertRaisesRegex(ValueError, "python"):
                assemble(args)
            prepare.assert_not_called()
            pin = assemble(args)
            prepare.assert_called_once_with(dmg, "b" * 64, root)
            with Disc(args.output) as cd:
                self.assertEqual(cd.verify_image(), pin)
                self.assertEqual(cd.read(cd.intel(expected), len(fixture())), fixture())
                self.assertNotIn(MAC, cd.meta["files"])
            self.assertNotIn(dmg.read_bytes(), args.output.read_bytes())
            wsl.assert_not_called()

    def test_intel_requires_one_pinned_source_and_native_layout(self):
        with (tempfile.TemporaryDirectory() as folder, patch("pack_windows.Disc") as disc,
              patch.dict("os.environ", OSWIZ_OPTICAL_LAYOUT="wsl")):
            iso, sha = Path(folder) / "input.iso", "c" * 64
            for source, ipsw, intel, pin in [(iso, None, iso, sha), (None, iso, iso, sha),
                                            (None, None, iso, None), (None, None, None, sha)]:
                args = Namespace(output=iso.with_name("new.iso"), source=source, source_sha256=source and sha,
                                 macos_image=ipsw, macos_sha256=ipsw and sha, intel_iso=intel, intel_sha256=pin)
                with self.assertRaisesRegex(ValueError, "one optional"):
                    assemble(args)
            with self.assertRaisesRegex(ValueError, "python"):
                assemble(Namespace(output=iso.with_name("new.iso"), source=None, source_sha256=None,
                                   macos_image=None, macos_sha256=None, intel_iso=iso, intel_sha256=sha))
            disc.assert_not_called()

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
