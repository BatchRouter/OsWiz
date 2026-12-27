"""Exercise file, profile and boot-order guards without external installers."""
import hashlib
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

    def test_link_and_digest(self):
        link = self.root / "bad"
        link.symlink_to(self.first)
        with self.assertRaises(ValueError):
            make.regular(link)
        with self.assertRaises(ValueError):
            make.attach(self.first, self.root / "companion", "a" * 64)
        self.assertEqual(make.digest(self.first), hashlib.sha256(self.first.read_bytes()).hexdigest())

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
