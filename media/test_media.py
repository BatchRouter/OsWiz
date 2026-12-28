"""Exercise file, profile and boot-order guards without external installers."""
import hashlib
import json
from argparse import Namespace
from unittest.mock import patch
from pathlib import Path
import tempfile
import unittest

import boot
import make


class MediaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.first = self.root / "kernel"
        self.first.write_bytes(bytes.fromhex("02b0ad1b03000100") + b"KW_MEDIA KW_DISPLAY_FRAME")
        self.bz = self.root / "bz"
        self.bz.write_bytes(bytes(510) + bytes.fromhex("55aa0000") + b"HdrS" + bytes(3800))
        self.initrd = self.root / "rd"
        self.initrd.write_bytes(b"\x1f\x8b\x08" + bytes(140))

    def test_base_profile_and_firmware_must_match(self):
        import uefi
        first, data = make.module(self.first, self.bz, self.initrd, False)
        path = self.root / "guest"
        path.write_bytes(data)
        self.assertFalse(make.base_probe(self.first, path))
        self.first.write_bytes(first + b"KW_DESKTOP_UEFI_START")
        with self.assertRaises(ValueError):
            make.base_probe(self.first, path)
        probe = data[:7] + bytes([7]) + data[8:] + b"test"
        with patch.object(uefi, "FIRMWARE", [("firmware", 4, hashlib.sha256(b"test").hexdigest())]):
            path.write_bytes(probe)
            self.assertTrue(make.base_probe(self.first, path))
            for invalid in [probe[:-1], probe + b"x", probe[:-1] + b"q", probe[:10]]:
                path.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    make.base_probe(self.first, path)

    def test_module(self):
        first, data = make.module(self.first, self.bz, self.initrd, False)
        self.assertEqual(first, self.first.read_bytes())
        self.assertEqual(data[:8], b"OSWIZL2\x04")
        self.assertEqual(data[16:], self.bz.read_bytes() + self.initrd.read_bytes())
        with self.assertRaises(ValueError):
            make.module(self.first, self.bz, self.initrd, True)

    def test_wrong_boot_order(self):
        with self.assertRaises(ValueError):
            make.module(self.bz, self.first, self.initrd, False)
        with self.assertRaises(RuntimeError):
            boot.verify(boot.MARKERS[::-1] + ["KW_DISPLAY_FRAME bytes=3317760"])

    def test_symlink(self):
        link = self.root / "bad"
        try:
            link.symlink_to(self.first)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows user cannot create a test symlink")
            raise
        with self.assertRaises(ValueError):
            make.regular(link)

    def test_digest(self):
        with self.assertRaises(ValueError):
            make.attach(self.first, self.root / "companion", "a" * 64)
        self.assertEqual(make.digest(self.first), hashlib.sha256(self.first.read_bytes()).hexdigest())

    def tiny11_inputs(self):
        dvd = self.root / "Tiny 11.iso"
        dvd.write_bytes(b"fixture")
        report = self.root / "report.json"
        report.write_text("{}")
        return Namespace(kernelwiz=self.first, linux=self.bz, initrd=self.initrd, smoke=False,
                         base_iso=None, base_sha256=None, output=self.root / "new.iso", grub_dir=None,
                         tiny11_iso=dvd, tiny11_report=report, windows_iso=None, windows_sha256=None,
                         macos_image=None, macos_sha256=None, locale="en-US", image_index=1,
                         stock=False, require_all=False)

    def test_tiny11_uses_verified_dvd_without_extra_answer_or_report(self):
        args = self.tiny11_inputs()
        args.macos_image = self.root / "restore.ipsw"
        args.macos_image.write_bytes(b"restore")
        args.macos_sha256 = make.digest(args.macos_image)
        args.require_all = True
        digest = make.digest(args.tiny11_iso)

        def pack(cmd, check):
            root = cmd[-1]
            meta = json.loads((root / "manifest.json").read_text())
            self.assertEqual(meta["windows"], dict(boot="separate-guest", index=1, locale="fr-FR",
                                                   slim=False, profile="tiny11"))
            self.assertEqual(meta["files"]["windows/setup.iso"]["sha256"], digest)
            self.assertEqual(meta["files"]["macos/restore.ipsw"]["sha256"], args.macos_sha256)
            self.assertEqual(list((root / "windows").iterdir()), [root / "windows/setup.iso"])
            self.assertFalse(list(root.rglob("report.json")))
            cmd[-2].write_bytes(b"synthetic disc")

        with patch("make.bootloader"), patch("make.inspect", return_value={}), \
                patch("windows.slim.tiny11.verify", return_value=dict(iso_sha256=digest, locale="fr-FR",
                                                                      warnings=[])) as verify, \
                patch("make.subprocess.run", side_effect=pack):
            make.build(args)
        verify.assert_called_once()
        self.assertEqual(verify.call_args.args[0].name, "setup.iso")
        self.assertEqual(verify.call_args.args[1], args.tiny11_report)
        self.assertEqual(args.output.read_bytes(), b"synthetic disc")

    def test_tiny11_no_fallback_on_missing_or_invalid_report(self):
        args = self.tiny11_inputs()
        for key, value in (("tiny11_report", None), ("tiny11_iso", None), ("windows_iso", args.tiny11_iso),
                           ("stock", True), ("locale", "fr-FR"), ("require_all", True)):
            with self.subTest(key), patch.object(args, key, value), self.assertRaises(ValueError):
                make.build(args)
        with patch("make.bootloader"), patch("make.subprocess.run") as pack:
            with self.assertRaisesRegex(ValueError, "report.json"):
                make.build(args)
            pack.assert_not_called()
        self.assertFalse(args.output.exists())

    def test_optical_only(self):
        cmd = boot.machine("qemu", self.bz)
        self.assertNotIn("-kernel", cmd)
        self.assertNotIn("-initrd", cmd)
        self.assertEqual(cmd.count("-drive"), 1)
        self.assertIn("media=cdrom,format=raw,readonly=on", cmd[cmd.index("-drive") + 1])
        self.assertEqual(cmd[cmd.index("-nic") + 1], "none")
        self.assertNotIn("-chardev", cmd)

    def test_requires_frame_and_desktop(self):
        lines = list(boot.MARKERS)
        with self.assertRaises(RuntimeError):
            boot.verify(lines)
        lines.insert(9, "KW_DISPLAY_FRAME bytes=3317760")
        boot.verify(lines)
        lines.remove("KWL_DESKTOP_READY")
        with self.assertRaises(RuntimeError):
            boot.verify(lines)
