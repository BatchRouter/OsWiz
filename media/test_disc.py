"""Synthetic ISO level 3 coverage. No real firmware or OS images required."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import boot
from companion import WindowsPreview
from disc import Archive, Disc, Extent, SECTOR, combine, record, unique


def dual(number, width=4):
    return number.to_bytes(width, "little") + number.to_bytes(width, "big")


def entry(name, sector, length=SECTOR, flags=0):
    data = bytearray(33 + len(name) + (1 - len(name) % 2))
    data[0] = len(data)
    data[2:10] = dual(sector)
    data[10:18] = dual(length)
    data[25] = flags
    data[28:32] = dual(1, 2)
    data[32] = len(name)
    data[33:33 + len(name)] = name
    return data


class DiscTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.iso = self.root / "Test.iso"
        sectors = 750
        image = bytearray(SECTOR * sectors)

        def put(n, buf):
            image[n * SECTOR:n * SECTOR + len(buf)] = buf

        pvd = bytearray(SECTOR)
        pvd[:7] = b"\x01CD001\x01"
        pvd[40:72] = b"OSWIZ".ljust(32)
        pvd[80:88] = dual(sectors)
        pvd[128:132] = dual(SECTOR, 2)
        pvd[156:190] = entry(b"\x00", 17, flags=2)
        put(16, pvd)
        files = {}

        def payload(name, sector, data):
            put(sector, data)
            files[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            return entry(name.split("/")[-1].upper().encode() + b";1", sector, len(data))

        put(18, payload("boot/kernel.bin", 22, b"kernel") +
            payload("boot/guest.bin", 23, b"guest") + entry(b"GRUB", 19, flags=2))
        put(19, payload("boot/grub/grub.cfg", 24, b"config"))
        payload("windows/setup.iso", 25, b"a" * SECTOR + b"b" * SECTOR)
        self.sha = files["windows/setup.iso"]["sha256"]
        put(20, entry(b"SETUP.ISO;1", 25, flags=128) + entry(b"SETUP.ISO;1", 26) +
            payload("windows/answer.img", 27, b"x" * 1474560))
        meta = dict(format=1, boot=["GRUB BIOS", "KernelWiz", "Linux"], profile="ShellWiz",
                    windows=dict(boot="separate-guest", index=2, locale="en-US", slim=False),
                    files=files)
        buf = json.dumps(meta).encode()
        put(21, buf)
        put(17, entry(b"BOOT", 18, flags=2) + entry(b"WINDOWS", 20, flags=2) +
            entry(b"MANIFEST.JSON;1", 21, len(buf)))
        self.iso.write_bytes(image)

    def test_two_channels_and_read_only_media(self):
        cmd = boot.machine("qemu", self.iso, self.root / "windows", False, self.root / "macos")
        self.assertEqual(cmd.count("-chardev"), 2)
        self.assertEqual(cmd.count("-drive"), 1)
        self.assertIn("addr=0xa,", " ".join(cmd))
        self.assertIn("addr=0xb,", " ".join(cmd))
        self.assertIn("readonly=on", " ".join(cmd))
        with self.assertRaises(ValueError):
            boot.run(self.iso, check=True, mac=self.root / "macos")

    def test_setup_command_and_collision(self):
        (self.root / "windows").touch()
        setup = WindowsPreview(self.iso, self.sha, self.root, self.root)
        self.assertFalse(setup.state.exists())
        self.assertEqual(setup.socket.parent, setup.state)
        self.assertEqual((self.root / "answer.img").stat().st_size, 1474560)
        cmd = setup.command
        self.assertEqual(cmd[cmd.index("--iso-offset") + 1], str(25 * SECTOR))
        self.assertEqual(cmd[cmd.index("--iso-length") + 1], str(2 * SECTOR))
        self.assertIn("--stock", cmd)
        self.assertIn("--setup-preview", cmd)
        self.iso.rename(self.root / "old")
        self.iso.touch()
        with patch("companion.subprocess.Popen") as popen, self.assertRaises(ValueError):
            setup.start()
        popen.assert_not_called()

    def test_tampering(self):
        with Disc(self.iso) as cd:
            self.assertEqual(cd.verify("windows/setup.iso"), Extent(25 * SECTOR, 2 * SECTOR))
            with self.assertRaises(ValueError):
                cd.windows("0" * 64)
        with self.iso.open("r+b") as f:
            f.seek(25 * SECTOR)
            f.write(b"x")
            f.seek(27 * SECTOR)
            f.write(b"y")
        with Disc(self.iso) as cd:
            with self.assertRaises(ValueError):
                cd.windows(self.sha)
            with self.assertRaises(ValueError):
                cd.verify("windows/setup.iso")

    def test_archive_cannot_cross_the_dvd_boundary(self):
        with Disc(self.iso) as cd, Archive(cd.stream, cd.locate("windows/setup.iso")) as archive:
            self.assertEqual(archive.read(1), b"a")
            self.assertEqual(archive.seek(-3, 2), 4093)
            self.assertEqual(archive.read(200), b"bbb")
            self.assertEqual(archive.read(), b"")
            with self.assertRaises(OSError):
                archive.seek(-1)
            self.assertEqual(archive.seek(2, 1), 4098)
            self.assertEqual(archive.read(), b"")

    def test_bad_sections(self):
        for parts in ([], [Extent(0, SECTOR, 128)], [Extent(0, 2, 128), Extent(2, 2)],
                      [Extent(0, SECTOR, 128), Extent(2 * SECTOR, SECTOR)],
                      [Extent(0, SECTOR), Extent(SECTOR, SECTOR)]):
            with self.assertRaises(ValueError):
                combine(parts)
        with self.assertRaises(ValueError):
            unique([("boot", 1), ("boot", 2)])
        bad = entry(b"TEST", 16)
        with self.assertRaises(ValueError):
            record(bad, 16 * SECTOR)
        bad[6] ^= 1
        with self.assertRaises(ValueError):
            record(bad, 18 * SECTOR)

    def test_truncation_and_symlink(self):
        link = self.root / "link"
        link.symlink_to(self.iso)
        with self.assertRaises(ValueError):
            Disc(link)
        with self.iso.open("r+b") as stream:
            stream.truncate(21 * SECTOR)
        with self.assertRaises(ValueError):
            Disc(self.iso)
