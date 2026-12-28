"""Exercise the handoff transport without running a VM or viewer."""
import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import direct_desktop as direct


class HandoffTest(unittest.TestCase):
    def setUp(self):
        self.cd = SimpleNamespace(
            path=Path("with,comma.iso"), meta={"desktop_mode": "kernelwiz-handoff-v1"},
            section=lambda name: (SimpleNamespace(start=2, length=16), None),
            stream=io.BytesIO(b"--OSWIZL2\x08" + bytes(8)))
        self.events = [
            "Entering KernelWiz", "OsWiz  /  KernelWiz 0.1.0", "KW_MEDIA bytes=123",
            "KW_HANDOFF_LINUX entry=0x18000200", "KWL_DESKTOP_INIT", "OW_DIRECT_CPUS 4",
            "KWL_X11_READY", "KWL_MAPPED ShellWiz Desktop", "KWL_MAPPED ShellWiz Taskbar",
            "KWL_DESKTOP_READY", "KWL_SURFACE_STARTED", "OW_DIRECT_MAC_READY", "OW_DIRECT_PANEL_READY",
            "OW_DIRECT_READY"]

    def test_diskless_optical_drive_and_local_ports(self):
        for mac in (False, True):
            cmd, names = direct.command("qemu", self.cd, mac_apps=mac)
            self.assertEqual(len(names), 4 if mac else 3)
            self.assertEqual(cmd[cmd.index("-nic")+1], "none")
            self.assertEqual(cmd[cmd.index("-accel")+1], "whpx")
            self.assertIn("-S", cmd)
            self.assertEqual(cmd.count("-drive"), 1)
            drive = cmd[cmd.index("-drive")+1]
            self.assertIn("readonly=on", drive)
            self.assertIn("with,,comma.iso", drive)
            self.assertEqual(cmd.count("-chardev"), len(names)+1)
            self.assertEqual("macos.sock" in " ".join(cmd), mac)
            for i, name in enumerate(names, 1):
                self.assertIn(f"name=org.oswiz.{name},nr={i}", " ".join(cmd))
                self.assertIn(f"path={name}.sock", " ".join(cmd))

    def test_installer_does_not_expose_app_ports(self):
        for mac, channel, number in ((False, "windows", 2), (True, "macos", 4)):
            cmd, names = direct.command("qemu", self.cd, installer=True, mac_apps=mac)
            self.assertEqual(names, ["display", channel])
            self.assertIn(f"name=org.oswiz.{channel},nr={number}", " ".join(cmd))
            self.assertNotIn("surfaces.sock", " ".join(cmd))
            events = self.events[:self.events.index("KWL_SURFACE_STARTED")]
            events += ["OW_DIRECT_MAC_READY" if mac else "OW_DIRECT_PANEL_READY", "OW_DIRECT_READY"]
            direct.verify("\n".join(events), mac, installer=True)

    def test_wrong_boot_mode(self):
        self.cd.stream = io.BytesIO(b"--OSWIZL2\x04")
        with self.assertRaisesRegex(ValueError, "payload"):
            direct.command("qemu", self.cd)
        self.cd.meta.clear()
        with self.assertRaisesRegex(ValueError, "handoff CD"):
            direct.command("qemu", self.cd)

    def test_ordered_boot_evidence_and_per_frame_receipts(self):
        desktop = direct.Desktop(Mock(), [None]*4)
        lines = [*self.events, "KWL_MAC_WINDOW seq=5", "OW_DIRECT_CLOSED macos"]
        desktop.read_log(io.BytesIO(("\r\n".join(lines)+"\r\n").encode()))
        self.assertTrue(desktop.ready.is_set())
        direct.verify(desktop.transcript(), True)
        self.assertNotIn("seq=5", desktop.transcript())
        self.assertIn("seq=5", desktop.wait(lambda s: "seq=5" in s, 1))
        with self.assertRaises(EOFError):
            desktop.wait(lambda s: False, 1)
        for marker in ("KW_MEDIA bytes=123", "KW_HANDOFF_LINUX entry=0x18000200", "OW_DIRECT_MAC_READY"):
            with self.assertRaises(RuntimeError):
                direct.verify(desktop.transcript().replace(marker, "") + marker, True)

    def test_closed_viewer_reset_and_unexpected_failure(self):
        for closed in (False, True):
            desktop = direct.Desktop(Mock(), [None]*3)
            desktop.vm.poll.return_value = None
            if closed:
                desktop.stop()
            source = Mock()
            source.readline.side_effect = ConnectionResetError
            desktop.read_log(source)
            self.assertEqual(desktop.error is None, closed)
            self.assertTrue(desktop.closed.is_set())
            desktop.vm.terminate.assert_called_once()
