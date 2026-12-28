"""Pure generation and isolation tests. No installer or hypervisor is launched."""
import hashlib
import json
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
    def test_guest_app_port_only_on_explicit_installed_boot(self):
        baseline = guest.command(None, False, False)
        self.assertNotIn("org.oswiz.windows.0", " ".join(baseline))
        cmd = guest.command(None, False, False, app_port=True, tools_fd=14)
        self.assertIn("socket,id=wzf,path=windows-wzf.sock,server=on,wait=off", cmd)
        self.assertIn("virtserialport,bus=wzfbus.0,chardev=wzf,name=org.oswiz.windows.0", cmd)
        self.assertIn("if=ide,index=2,media=cdrom,format=raw,readonly=on,file=/proc/self/fd/14", cmd)
        self.assertIn("order=c", cmd)
        self.assertEqual(cmd[cmd.index("-nic") + 1], "none")
        for fd, probe, port in [(4, False, True), (None, True, True), (None, False, False)]:
            with self.assertRaises(ValueError):
                guest.command(fd, probe, False, app_port=port, tools_fd=14)

    def test_no_setup_usb_when_answer_is_on_dvd(self):
        cmd = " ".join(guest.command(5, True, False, dvd_answer=True))
        self.assertIn("ide-cd", cmd)
        self.assertNotIn("answer.img", cmd)
        self.assertNotIn("usb-storage", cmd)
        self.assertIn("tpm-crb", cmd)
        self.assertIn("answer.img", " ".join(guest.command(5, True, False)))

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
        self.assertEqual(len(drives), 4)
        self.assertEqual([d.split("file=")[1].split(",")[0] for d in drives
                          if "readonly=on" not in d], ["vars.fd", "fresh.raw"])
        self.assertTrue(all("format=raw" in d for d in drives))
        self.assertIn("tpm-crb,tpmdev=tpm0", args)
        self.assertNotIn("-virtfs", args)
        self.assertNotIn("-no-reboot", guest.command(11, None, True))
        restart = " ".join(guest.command(None, None, True))
        self.assertNotIn("answer.img", restart)
        self.assertNotIn("cdrom", restart)
        self.assertNotIn("-blockdev", restart)
        self.assertIn("order=c", restart)

    def test_pinned_read_only_extent(self):
        args = guest.command(11, True, False, iso_offset=4096, iso_length=8192)
        raw = json.loads(args[args.index("-blockdev") + 1])
        self.assertEqual(raw["file"], {"driver": "file", "filename": "/proc/self/fd/11",
                                       "read-only": True})
        self.assertTrue(raw["read-only"])
        self.assertEqual((raw["offset"], raw["size"], raw["driver"]), (4096, 8192, "raw"))
        self.assertIn("ide-cd,bus=ide.2,drive=dvd,id=setup", args)

    def test_hash_exact_sector_range(self):
        with tempfile.TemporaryFile() as f:
            dvd = b"w" * 2048
            data = b"p" * 2048 + dvd + b"s" * 2048
            f.write(data)
            f.flush()
            digest = hashlib.sha256(dvd).hexdigest()
            self.assertEqual(guest.verify_iso(f, 2048, 2048, digest), 2048)
            self.assertEqual(guest.verify_iso(f, 0, None, hashlib.sha256(data).hexdigest()), 6144)
            for offset, length in [(-2048, 2048), (0, 0), (1, 2048), (2048, 2049),
                                   (2048, -2048), (8192, None), (4096, 4096), (0, 2048)]:
                with self.subTest(offset=offset, length=length), self.assertRaises(ValueError):
                    guest.verify_iso(f, offset, length, digest)

    @unittest.skipUnless(sys.platform == "linux", "Linux guest runner")
    def test_packaged_answer_is_exact(self):
        with tempfile.TemporaryDirectory() as temp:
            img = Path(temp) / "answer.img"
            expected = volume(answer())
            img.write_bytes(expected)
            self.assertEqual(guest.verified_answer(img, expected), expected)
            for bad in (expected[:-1], expected + b"x", volume(answer(slim=False)),
                        expected[:-1] + b"x"):
                img.write_bytes(bad)
                with self.assertRaises(ValueError):
                    guest.verified_answer(img, expected)

    @unittest.skipUnless(sys.platform == "linux", "Linux guest runner")
    def test_setup_preview_passes_verified_media_without_timeout(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            source = path / "outer.iso"
            source.write_bytes(b"x" * 2048 + b"d" * 2048 + b"y" * 2048)
            image = path / "answer.img"
            image.write_bytes(volume(answer()))
            argv = ["guest.py", "--install", "--state", str(path / "new"), "--iso",
                    str(source), "--ovmf", str(path), "--sha256", hashlib.sha256(b"d" * 2048).hexdigest(),
                    "--iso-offset", "2048", "--iso-length", "2048", "--answer", str(image),
                    "--setup-preview", "--vnc-socket"]
            with (patch.object(sys, "argv", argv), patch.object(guest, "initialize") as init,
                  patch.object(guest, "process") as proc, patch.object(guest, "wait_socket"),
                  patch.object(guest, "check_state"), patch.object(guest, "pin_display", return_value=None),
                  patch.object(guest, "probe_boot") as probe, patch("sys.stdout")):
                guest.main()
            self.assertEqual(init.call_args.args[2], image.read_bytes())
            command = proc.call_args.args[0]
            self.assertIn("-no-reboot", command)
            self.assertIn("unix:screen.sock", command)
            raw = json.loads(command[command.index("-blockdev") + 1])
            self.assertEqual((raw["offset"], raw["size"]), (2048, 2048))
            self.assertEqual(raw["file"]["filename"], f"/proc/self/fd/{proc.call_args.kwargs['pass_fds'][0]}")
            self.assertIsNone(probe.call_args.args[2])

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
