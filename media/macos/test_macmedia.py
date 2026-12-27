"""Run with python3 -m unittest discover -s media/macos on Linux."""
import hashlib
import os
from pathlib import Path
import plistlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import warnings
import zipfile

import macmedia


UNIX = os.name == "posix" and hasattr(socket, "AF_UNIX")


@unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "IPSW inspection requires POSIX file flags")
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

    @unittest.skipUnless(UNIX and shutil.which("ssh"), "POSIX OpenSSH required")
    def test_openssh_parse_only(self):
        ssh, viewer = macmedia.commands("test@mac.example", "192.168.64.5", "/tmp/test")
        result = subprocess.check_output(["ssh", "-G", *ssh[1:]], text=True)
        self.assertIn("stricthostkeychecking true", result)
        self.assertIn("/tmp/test", result)
        self.assertIn("-SecurityTypes=VncAuth", viewer)

    def test_fragmented_greeting(self):
        peer = Mock()
        peer.recv.side_effect = [b"R", b"FB 003.", b"889\n"]
        macmedia.read_greeting(peer, time.monotonic() + 5)
        self.assertEqual([call.args[0] for call in peer.recv.call_args_list], [12, 11, 4])
        peer.send.assert_not_called()
        peer.sendall.assert_not_called()

    def test_greeting_deadline_does_not_restart(self):
        peer = Mock()
        peer.recv.side_effect = [b"R", b"F"]
        with patch("macmedia.time.monotonic", side_effect=[2, 4, 6]):
            with self.assertRaises(TimeoutError):
                macmedia.read_greeting(peer, 5)
        self.assertEqual([call.args[0] for call in peer.settimeout.call_args_list], [3, 1])

    def test_bad_greeting_or_eof(self):
        for data in (b"", b"RFB 003", b"RFB 003.008!", b"RFB 004.008\n", b"RFB 003.0x8\n"):
            with self.subTest(data=data):
                peer = Mock()
                peer.recv.side_effect = [data, b""]
                with self.assertRaises(ValueError):
                    macmedia.read_greeting(peer, time.monotonic() + 5)

    @unittest.skipUnless(UNIX, "Unix sockets required")
    def test_socket_failures(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            sock = Path(folder) / "screen"
            with self.assertRaisesRegex(ValueError, "Cannot reach"):
                macmedia.check_screen(sock)
            with socket.socket(socket.AF_UNIX) as server:
                server.bind(str(sock))
                server.listen()
                with self.assertRaisesRegex(ValueError, "Timed out"):
                    macmedia.check_screen(sock, timeout=0.1)

    @unittest.skipUnless(UNIX, "Unix sockets required")
    def test_tunnel_lifetime(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            programs = {
                "ssh": r"""import socket, sys, time
server = socket.socket(socket.AF_UNIX)
server.bind(sys.argv[-2].split(':')[0])
server.listen()
with server.accept()[0] as probe:
    probe.settimeout(2)
    probe.sendall(b'RFB 003.889\n')
    assert probe.recv(1) == b''
with server.accept()[0] as viewer:
    viewer.sendall(b'RFB 003.008\n')
time.sleep(10)""",
                "xtigervncviewer": r"""import socket, sys, pathlib
client = socket.socket(socket.AF_UNIX)
client.connect(sys.argv[-1])
client.settimeout(2)
assert client.makefile('rb').readline() == b'RFB 003.008\n'
pathlib.Path(__file__).with_name('socket').write_text(sys.argv[-1])
sys.exit(7)""",
            }
            for name, program in programs.items():
                target = root / name
                target.write_text(f"#!{sys.executable}\n" + program)
                target.chmod(0o700)
            with patch.dict(os.environ, PATH=folder):
                self.assertEqual(macmedia.view("test@mac.example", "10.1.1.2"), 7)
            self.assertFalse(Path((root / "socket").read_text()).parent.exists())

    @unittest.skipUnless(UNIX, "Unix sockets required")
    def test_check_command_and_rejected_forward(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ssh = root / "ssh"
            ssh.write_text(f"#!{sys.executable}\n" + """
import os, pathlib, socket, sys, time
path, ip, port = sys.argv[-2].split(':')
assert (ip, port) == ('10.1.1.2', '5900')
server = socket.socket(socket.AF_UNIX)
server.bind(path)
server.listen()
pathlib.Path(__file__).with_name('socket').write_text(path)
with server.accept()[0] as probe:
    probe.sendall(os.environ['GREETING'].encode())
time.sleep(10)
""")
            ssh.chmod(0o700)
            with patch.dict(os.environ, PATH=folder, GREETING="RFB 003.008\n"):
                with patch("builtins.print") as output:
                    self.assertEqual(macmedia.main(["check", "test@mac.example", "10.1.1.2"]), 0)
                    self.assertIn("RFB greeting", output.call_args.args[0])
                self.assertFalse(Path((root / "socket").read_text()).parent.exists())
                for greeting, reason in [("", "closed"), ("RFB 003.", "closed"),
                                         ("HTTP/1.1 200", "Expected"), ("RFB 003.abc\n", "Expected")]:
                    with self.subTest(greeting=greeting):
                        os.environ["GREETING"] = greeting
                        with self.assertRaisesRegex(ValueError, reason):
                            with macmedia.forward_screen("test@mac.example", "10.1.1.2"):
                                self.fail("Forward published before greeting validation")
                        self.assertFalse(Path((root / "socket").read_text()).parent.exists())


if __name__ == "__main__":
    unittest.main()
