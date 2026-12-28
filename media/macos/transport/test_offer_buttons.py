"""Use only synthetic Python providers and a local stand-in for the offer."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import offer_buttons


@unittest.skipUnless(hasattr(os, "posix_spawn"), "POSIX pipe launcher")
class ButtonLauncherTests(unittest.TestCase):
    def setUp(self):
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.folder = Path(private.name)
        self.helper = self.folder / "buttons.py"
        self.provider = self.folder / "oswiz-windows"
        self.provider.touch(mode=0o700)

    def launch(self, script, helper, host=False):
        self.helper.write_text("import os, sys\nassert sys.argv[1:] == ['offer']\n" + helper)
        # A separate supervisor gives every EOF and lifetime assertion a timeout.
        code = ("import sys, pathlib; sys.path.insert(0,sys.argv[1]); import offer_buttons as o; "
                "o.HERE=pathlib.Path.cwd(); "
                "sys.exit(o.run([sys.executable,'-IB','-c',sys.argv[2]],sys.argv[3]=='host'))")
        return subprocess.run([sys.executable, "-IB", "-c", code, str(offer_buttons.HERE),
                               "import os, sys\n" + script, "host" if host else "direct"],
                              input=b"terminal", capture_output=True, timeout=10, cwd=self.folder)

    def test_commands(self):
        direct = ["direct", str(self.provider), "org.oswiz.WindowSample", "42", "1,3", "300"]
        vm = str(self.folder / "Mac ; $(false).vm")
        with patch.object(sys, "platform", "darwin"), patch.object(os, "geteuid", return_value=501), \
                patch.object(offer_buttons, "run") as run:
            offer_buttons.main(direct)
            run.assert_called_once_with([str(self.provider), "capture-buttons", *direct[2:]], False)
            offer_buttons.main(["host", vm])
            run.assert_called_with(["/bin/bash", str(offer_buttons.HERE.parent / "host" / "launch.sh"),
                                    "boot", vm, "--app-buttons"], True)
            run.reset_mock()
            with patch.object(sys, "stderr"):
                for i, bad in [(1, "oswiz-windows"), (2, "*"), (3, "0"), (4, "1,1"),
                               (4, "1;echo"), (4, "1,2,3,4,5"), (5, "301")]:
                    with self.assertRaises(SystemExit):
                        offer_buttons.main(direct[:i] + [bad] + direct[i+1:])
                with self.assertRaises(SystemExit):
                    offer_buttons.main(["host", "relative.vm"])
            run.assert_not_called()

    def test_duplex_and_eof(self):
        helper = """
assert os.read(0, 6) == b'WZM1\\x00\\xff'
os.write(3, b'WZB1')
assert os.read(0, 1) == b''
"""
        for host in (False, True):
            provider = """
os.write(OUT, b'WZM1\\x00\\xff')
assert os.read(IN, 4) == b'WZB1'
os.close(OUT)
assert os.read(IN, 1) == b''
""".replace("OUT", "4" if host else "1").replace("IN", "5" if host else "0")
            if host:
                provider += "os.write(1, os.read(0, 8))\n"
            result = self.launch(provider, helper, host)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, b"terminal" if host else b"")

    def test_failed_offer_leaves_host_running(self):
        result = self.launch("""
assert os.read(5, 1) == b''
import time
time.sleep(0.1)
print('normal guest shutdown')
""", "sys.exit(9)", host=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, b"normal guest shutdown\n")

    def test_provider_failure_reaches_offer(self):
        result = self.launch("sys.exit(7)", "assert os.read(0, 1) == b''; print('closed')")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, b"closed\n")
