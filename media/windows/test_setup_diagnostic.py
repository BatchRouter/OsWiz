"""Synthetic checks of deployment-only media, virtual hardware and display evidence."""
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import setup_diagnostic as probe


class SetupDiagnosticTests(unittest.TestCase):
    def test_panel_diagnostic_rejects_saved_or_interactive_guests(self):
        for saved, resume, control in ((True, False, False), (False, True, False), (False, False, True)):
            args = SimpleNamespace(resume=resume, control=control)
            with self.assertRaisesRegex(ValueError, "diskless"):
                probe.setup_host.watch(args, None, None, None, None, None, saved, check_app_panel=True)

    def test_only_diagnostic_commands(self):
        image = probe.answer_usb()
        root = ET.fromstring(image[33 * 512:].rstrip(b"\0"))
        self.assertEqual([x.get("pass") for x in root], ["windowsPE"])
        paths = root.findall(".//{*}Path")
        self.assertEqual(len(paths), 1)
        self.assertIn(r"drvload %d:\VIOSER.INF && %d:\OSWIZ.EXE --guest-pe-notepad", paths[0].text)
        for field in ("DiskConfiguration", "ImageInstall", "AcceptEula", "UserData",
                      "AutoLogon", "UserAccounts", "ProductKey"):
            self.assertIsNone(root.find(".//{*}" + field))

    def test_multi_only_changes_the_guest_publisher(self):
        def answer(multi):
            return probe.answer_usb(multi=multi)[33 * 512:].rstrip(b"\0")
        self.assertIn(b"--guest-pe-windows", answer(True))
        self.assertEqual(answer(False), answer(True).replace(
            b"--guest-pe-windows", b"--guest-pe-notepad"))

    def test_no_disk_no_external_display_no_nic(self):
        cmd = probe.setup_command("qemu", Path("combined.iso"), 2048, 4096, Path("tools,lab.iso"))
        self.assertIn("whpx", cmd)
        self.assertEqual(cmd[cmd.index("-display")+1], "none")
        self.assertEqual(cmd[cmd.index("-nic")+1], "none")
        self.assertNotIn("-vnc", cmd)
        self.assertFalse(any("ide-hd" in value or "test.raw" in value for value in cmd))
        self.assertIn("tools,,lab.iso", " ".join(cmd))
        self.assertEqual(sum("virtserialport," in value for value in cmd), 1)
        self.assertIn("if=none,id=settings,file=diagnostic.img,format=raw,snapshot=on", cmd)

    def test_match_requires_aligned_and_visible_rows(self):
        def display(left, top, rows=8, shift=0):
            pixels = bytearray(b"\xff" * 400 * 200 * 3)
            for i in range(rows):
                start = ((top+i)*400 + left + (shift if i == 6 else 0)) * 3
                pixels[start:start+36] = bytes([i] * 36)
            return 400, 200, bytes(pixels)
        dst = display(12, 12)
        self.assertTrue(probe.matches(dst, display(34, 20), 8, 8))
        self.assertTrue(probe.matches(dst, display(34, 20), 8, 8, target=1))
        self.assertFalse(probe.matches(dst, display(34, 20), 8, 8, target=2))
        self.assertFalse(probe.matches(dst, display(34, 20, shift=2), 8, 8))
        self.assertFalse(probe.matches(dst, display(34, 20, rows=0), 8, 8))
        self.assertFalse(probe.matches(dst, dst, -1, 0))
        self.assertFalse(probe.matches(dst, dst, 100, 0))
        blank = display(0, 0, rows=0)
        self.assertFalse(probe.matches(blank, blank, 0, 0))

    def test_incomplete_capture_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "incomplete.ppm"
            p.write_bytes(b"P6\n10 20\n255\nX")
            with self.assertRaises(ValueError):
                probe.ppm(p)
