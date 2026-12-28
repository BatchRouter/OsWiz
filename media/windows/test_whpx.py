"""Static device checks for the diskless hardware-assisted DVD preview."""
from contextlib import contextmanager, nullcontext
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import whpx


class WhpxTests(unittest.TestCase):
    def test_viewer_close_never_falls_through_to_another_boot(self):
        import direct_desktop
        import setup_host
        import setup_state

        args = SimpleNamespace(iso=Path("test.iso"), setupwiz=True, evidence=None, dvd=None,
                               dvd_sha256="b"*64, ovmf=Path("firmware"), state=None,
                               check_profile=False, resume=False)
        cd, desktop = Mock(), Mock()
        cd.meta = {"desktop_mode": "kernelwiz-handoff-v1"}
        cd.windows.return_value = (SimpleNamespace(start=2048, length=4096), None, {"profile": "tiny11"})
        self.enterContext(patch.object(whpx.sys, "platform", "win32"))
        self.enterContext(patch.object(whpx.shutil, "which", return_value="qemu"))
        self.enterContext(patch.object(whpx, "Disc", return_value=nullcontext(cd)))
        self.enterContext(patch.object(whpx, "verified_desktop"))
        self.enterContext(patch.object(whpx.uefi, "firmware", return_value=b"fixture"))
        self.enterContext(patch.object(setup_state, "_mkdir", side_effect=lambda path: path.mkdir()))
        self.enterContext(patch.object(setup_state, "_private", return_value=True))

        @contextmanager
        def closed(*args, **kwargs):
            self.assertTrue(kwargs["installer"])
            with self.assertRaises(ConnectionResetError):
                yield desktop, None

        with patch.object(direct_desktop, "process", side_effect=closed), \
                patch.object(setup_host, "serve", side_effect=ConnectionResetError) as serve, \
                patch.object(whpx.boot, "machine", side_effect=AssertionError("unexpected legacy boot")):
            whpx.run(args)
        self.assertIs(serve.call_args.kwargs["panel"], desktop.panel)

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
