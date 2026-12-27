"""Pure generation and isolation tests. No installer or hypervisor is launched."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

import guest
from prepare import answer, volume


class MediaTests(unittest.TestCase):
    def test_setup(self):
        tree = ET.fromstring(answer(2, "fr-FR"))
        self.assertEqual(tree.tag, "{urn:schemas-microsoft-com:unattend}unattend")
        for el in tree.iter():
            el.tag = el.tag.split("}")[-1]
        self.assertEqual([x.get("pass") for x in tree], ["windowsPE", "specialize"])
        self.assertEqual(tree.findtext(".//UILanguage"), "fr-FR")
        self.assertEqual(tree.findtext(".//MetaData/Value"), "2")
        self.assertEqual(tree.findtext(".//WillWipeDisk"), "false")
        self.assertEqual([e.text for e in tree.iter("DiskID")], ["0", "0"])
        self.assertEqual(tree.findtext(".//InstallTo/PartitionID"), "4")
        self.assertEqual([p.findtext("Type") for p in tree.iter("CreatePartition")],
                         ["Primary", "EFI", "MSR", "Primary"])
        for name in ("AcceptEula", "ProductKey", "AutoLogon", "UserAccounts", "OOBE"):
            self.assertIsNone(tree.find(".//" + name))
        cmd = tree.findtext(".//Path")
        self.assertIn("Remove-AppxProvisionedPackage", cmd)
        self.assertIn("-contains $_.DisplayName", cmd)
        self.assertLess(len(cmd), 1024)
        self.assertNotIn(b"RunSynchronous", answer(slim=False))
        with self.assertRaises(ValueError):
            answer(locale="<bogus>")
        with self.assertRaises(ValueError):
            answer(index=0)

    def test_fat12_round_trip(self):
        xml = answer()
        disk = volume(xml)
        self.assertEqual(len(disk), 1474560)
        self.assertEqual(disk[510:512], b"\x55\xaa")
        fat = disk[512:5120]
        self.assertEqual(fat, disk[5120:9728])
        root = disk[9728:9824]
        name = b"".join(root[i+1:i+11] + root[i+14:i+26] + root[i+28:i+32]
                        for i in (32, 0))
        self.assertEqual(name.decode("utf-16le").split("\0")[0], "Autounattend.xml")
        cluster, length = struct.unpack_from("<HI", root, 90)
        data = bytearray()
        while cluster < 0xff8:
            self.assertGreaterEqual(cluster, 2)
            self.assertLess(len(data), length)
            start = (31 + cluster) * 512
            data.extend(disk[start:start + 512])
            entry = int.from_bytes(fat[cluster // 2 * 3:cluster // 2 * 3 + 3], "little")
            cluster = (entry >> (12 * (cluster % 2))) & 0xfff
        self.assertEqual(data[:length], xml)

    def test_qemu_devices(self):
        args = guest.command(11, 120, False)
        self.assertEqual(args[args.index("-nic") + 1], "none")
        drives = [args[i+1] for i, opt in enumerate(args) if opt == "-drive"]
        self.assertEqual(len(drives), 5)
        self.assertEqual([d.split("file=")[1].split(",")[0] for d in drives
                          if "readonly=on" not in d], ["vars.fd", "fresh.raw"])
        self.assertTrue(all("format=raw" in d for d in drives))
        self.assertIn("tpm-crb,tpmdev=tpm0", args)
        self.assertNotIn("-virtfs", args)
        self.assertNotIn("-no-reboot", guest.command(11, None, True))
        restart = " ".join(guest.command(None, None, True))
        self.assertNotIn("answer.img", restart)
        self.assertNotIn("cdrom", restart)
        self.assertIn("order=c", restart)

    def test_private_vnc_display(self):
        for fd, probe in [(11, 1800), (11, None), (None, None)]:
            args = guest.command(fd, probe, False, vnc_socket=True)
            self.assertEqual(args[args.index("-vnc") + 1], "unix:screen.sock")
            self.assertEqual(args[args.index("-display") + 1], "none")
            self.assertEqual(args[args.index("-nic") + 1], "none")
            self.assertNotIn("tcp:", " ".join(args))
            self.assertEqual("-qmp" in args, bool(probe))
            self.assertEqual("-no-reboot" in args, bool(probe))
        self.assertNotIn("-vnc", guest.command(None, None, False))

    @unittest.skipUnless(sys.platform == "linux", "Linux guest runner")
    def test_existing_guest_requires_private_regular_files(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for name in ("OVMF_CODE_4M.secboot.fd", "OVMF_VARS_4M.ms.fd"):
                (path / name).write_bytes(b"fixture")
            state = path / "guest"
            guest.initialize(state, path, b"fixture")
            guest.check_state(state)
            (state / "fresh.raw").rename(state / "original")
            (state / "fresh.raw").symlink_to(os.devnull)
            with self.assertRaises(ValueError):
                guest.check_state(state)

    @unittest.skipUnless(sys.platform == "linux", "Linux guest runner")
    def test_reject_unsafe_inputs_and_existing_state(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            iso = path / "test.iso"
            iso.symlink_to(os.devnull)
            for bad in (iso, Path(os.devnull), path):
                with self.assertRaises(ValueError), guest.regular(bad):
                    self.fail("opened a special file")
            prev = path / "fresh.raw"
            prev.write_bytes(b"untouched")
            with self.assertRaises(FileExistsError):
                guest.initialize(path, path, b"")
            self.assertEqual(prev.read_bytes(), b"untouched")
            source = path / "real.iso"
            source.write_bytes(b"fixture")
            argv = ["guest.py", "--install", "--state", str(path / "new"), "--iso",
                    str(source), "--ovmf", str(path), "--sha256", "0" * 64]
            with patch.object(sys, "argv", argv), patch.object(subprocess, "Popen") as launch:
                with self.assertRaises(SystemExit), patch("sys.stderr"):
                    guest.main()
                launch.assert_not_called()
            self.assertFalse((path / "new").exists())


if __name__ == "__main__":
    unittest.main()
