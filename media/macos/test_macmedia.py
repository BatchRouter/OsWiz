"""Run with python3 -m unittest discover -s media/macos on Linux."""
import hashlib
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

import macmedia


class RestoreMedia(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.image = Path(temp.name) / "Restore test.ipsw"

    def fixture(self, target="VirtualMac2,1", copies=1):
        content = plistlib.dumps(dict(ProductVersion="26.0", ProductBuildVersion="25A100",
                                      SupportedProductTypes=[target]))
        with zipfile.ZipFile(self.image, "w", zipfile.ZIP_DEFLATED) as archive:
            for _ in range(copies):
                archive.writestr("BuildManifest.plist", content)

    def test_digest_and_metadata(self):
        self.fixture()
        digest = hashlib.sha256(self.image.read_bytes()).hexdigest()
        report = macmedia.inspect(self.image, digest.upper())
        self.assertEqual(report["sha256"], digest)
        self.assertEqual(report["version"], "26.0")
        self.assertTrue(report["digest_checked"])
        self.assertFalse(report["local_boot"])
        self.assertNotIn(str(self.image), str(report))
        with self.assertRaisesRegex(ValueError, "mismatch"):
            macmedia.inspect(self.image, "0" * 64)

    def test_large_virtualmac_manifest(self):
        # A current UniversalMac manifest measured 36,513,175 bytes.
        content = plistlib.dumps(dict(ProductVersion="27.3.1", ProductBuildVersion="26C91",
                                     SupportedProductTypes=["VirtualMac2,1"]))
        with zipfile.ZipFile(self.image, "w", zipfile.ZIP_DEFLATED) as archive:
            with archive.open("BuildManifest.plist", "w") as entry:
                entry.write(content)
                for _ in range(34):
                    entry.write(b" " * (1 << 20))
        self.assertEqual(macmedia.inspect(self.image)["build"], "26C91")

    def test_not_a_restore_archive(self):
        self.image.write_bytes(b"QFI\xfb")
        with self.assertRaises(ValueError):
            macmedia.inspect(self.image)
        self.fixture("iPhone16,1")
        with self.assertRaisesRegex(ValueError, "VirtualMac"):
            macmedia.inspect(self.image)

    def test_ambiguous(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            self.fixture(copies=2)
        with self.assertRaisesRegex(ValueError, "one root"):
            macmedia.inspect(self.image)

    def test_link(self):
        self.fixture()
        link = self.image.with_suffix(".link")
        link.symlink_to(self.image)
        with self.assertRaises(ValueError):
            macmedia.inspect(link)


class Screen(unittest.TestCase):
    def test_addresses(self):
        for host, guest in [("-oProxyCommand@x", "10.0.1.2"), ("a@x", "127.0.0.1"),
                            ("a@x", "9.9.9.9"), ("a@x", "10.1.1.1:22")]:
            with self.assertRaises(ValueError):
                macmedia.commands(host, guest, "/tmp/test")

    @unittest.skipUnless(shutil.which("ssh"), "OpenSSH required")
    def test_openssh_parse_only(self):
        ssh, viewer = macmedia.commands("test@mac.example", "192.168.64.5", "/tmp/test")
        result = subprocess.check_output(["ssh", "-G", *ssh[1:]], text=True)
        self.assertIn("stricthostkeychecking true", result)
        self.assertIn("/tmp/test", result)
        self.assertIn("-SecurityTypes=VncAuth", viewer)

    def test_tunnel_lifetime(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            programs = {
                "ssh": """import socket, sys, time
server = socket.socket(socket.AF_UNIX)
server.bind(sys.argv[-2].split(':')[0])
server.listen()
server.accept()
time.sleep(10)""",
                "xtigervncviewer": """import socket, sys, pathlib
client = socket.socket(socket.AF_UNIX)
client.connect(sys.argv[-1])
pathlib.Path(__file__).with_name('socket').write_text(sys.argv[-1])
sys.exit(7)""",
            }
            for name, program in programs.items():
                target = root / name
                target.write_text("#!/usr/bin/env python3\n" + program)
                target.chmod(0o700)
            with patch.dict(os.environ, PATH=folder + os.pathsep + os.environ["PATH"]):
                self.assertEqual(macmedia.view("test@mac.example", "10.1.1.2"), 7)
            self.assertFalse(Path((root / "socket").read_text()).parent.exists())


if __name__ == "__main__":
    unittest.main()
