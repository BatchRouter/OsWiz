"""Opt-in QEMU test with no OS, disk, host input, display window or network."""
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest

import guest


@unittest.skipUnless(sys.platform == "linux" and os.environ.get("TEST_QEMU"), "Set TEST_QEMU on Linux")
class HandoffTest(unittest.TestCase):
    def test_app_port_and_viewer_have_independent_private_sockets(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as directory:
            root = Path(directory)
            cmd = [os.environ["TEST_QEMU"], "-no-user-config", "-nodefaults", "-nic", "none",
                   "-smp", "1", "-accel", "tcg", "-S", "-m", "64", "-monitor", "none",
                   "-display", "none", "-device", "VGA", "-vnc", "unix:screen.sock",
                   *guest.app_devices()]
            with guest.virtual_machine(cmd, root, (), True, True):
                for name in ("windows-wzf.sock", "screen.sock"):
                    path = root / name
                    self.assertTrue(path.is_socket())
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                    with socket.socket(socket.AF_UNIX) as link:
                        link.settimeout(4)
                        link.connect(str(path))
                        if name == "screen.sock":
                            self.assertEqual(link.recv(12), b"RFB 003.008\n")
            for name in ("windows-wzf.sock", "screen.sock"):
                self.assertFalse((root / name).exists())

    def test_wait_for_viewer(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as directory:
            root = Path(directory)
            cmd = [os.environ["TEST_QEMU"], "-no-user-config", "-nodefaults", "-nic", "none",
                   "-smp", "1", "-accel", "tcg", "-S", "-m", "64", "-monitor", "none",
                   "-display", "none", "-device", "VGA", "-vnc", "unix:screen.sock",
                   "-qmp", "unix:control,server=on,wait=off"]
            with guest.virtual_machine(cmd, root, (), True) as vm, socket.socket(socket.AF_UNIX) as ctl:
                guest.wait_socket(vm, root / "control")
                ctl.settimeout(15)
                ctl.connect(str(root / "control"))
                with ctl.makefile("rwb") as stream, socket.socket(socket.AF_UNIX) as display:
                    self.assertIn("QMP", guest.qmp_message(stream))
                    guest.qmp_request(stream, "qmp_capabilities")
                    self.assertFalse(guest.qmp_request(stream, "query-status")["running"])
                    # A transport connection by itself must leave the CPU paused.
                    display.settimeout(15)
                    display.connect(str(root / "screen.sock"))
                    with display.makefile("rb") as link:
                        hello = link.read(12)
                        self.assertEqual(hello, b"RFB 003.008\n")
                        self.assertFalse(guest.qmp_request(stream, "query-status")["running"])
                        display.sendall(hello)
                        self.assertEqual(link.read(2), b"\x01\x01")
                        display.sendall(b"\x01")
                        self.assertEqual(link.read(4), bytes(4))
                        display.sendall(b"\x01")
                        guest.start_when_viewed(stream)
                        self.assertTrue(guest.qmp_request(stream, "query-status")["running"])
                        guest.qmp_request(stream, "quit")
                        self.assertEqual(vm.wait(timeout=10), 0)
            self.assertFalse((root / "screen.sock").exists())
