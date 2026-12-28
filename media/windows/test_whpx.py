"""Static device checks for the diskless hardware-assisted DVD preview."""
import json
from pathlib import Path
import unittest

import whpx


class WhpxTests(unittest.TestCase):
    def test_isolated_whpx_dvd_slice(self):
        dvd = Path("test,media.iso")
        cmd = whpx.setup("qemu", dvd, 16384, 2048)
        self.assertEqual(cmd[cmd.index("-accel") + 1], "whpx")
        self.assertEqual(cmd[cmd.index("-nic") + 1], "none")
        self.assertEqual(cmd[cmd.index("-vnc") + 1], "unix:windows.sock,reverse=on")
        self.assertEqual(cmd[cmd.index("-display") + 1], "none")
        raw = json.loads(cmd[cmd.index("-blockdev")+1])
        self.assertEqual(raw["file"]["filename"], str(dvd.absolute()))
        self.assertTrue(raw["file"]["read-only"])
        self.assertTrue(raw["read-only"])
        self.assertEqual((raw["offset"], raw["size"]), (16384, 2048))
        drives = [cmd[i+1] for i, v in enumerate(cmd) if v == "-drive"]
        self.assertEqual(len(drives), 2)
        self.assertTrue(all(d.startswith("if=pflash,") for d in drives))
        self.assertIn("-no-reboot", cmd)
        self.assertNotIn("-virtfs", cmd)
        self.assertNotIn("answer.img", " ".join(cmd))
        self.assertIn("ide-cd,bus=ide.2,drive=dvd,id=setup", cmd)
