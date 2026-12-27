"""Offline checks. Only the synthetic client in a temporary directory can run."""
import configparser
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import stage


@unittest.skipUnless(os.name == "posix", "Guest launcher requires /bin/sh and Unix paths")
class RemoteApp(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        stage.launchers(self.root)
        self.approval = self.root / "approval"
        self.launcher = self.root / "usr/bin/oswiz-winapp"
        self.client = self.root / "usr/bin/xfreerdp3"
        self.client.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/called"\nexit 42\n')
        self.client.chmod(0o755)
        self.called = self.root / "called"
        # Redirect only this private copy. Exercise BusyBox when supplied.
        busybox = os.environ.get("TEST_BUSYBOX")
        self.shell = [busybox, "sh"] if busybox else ["/bin/sh"]
        script = self.launcher.read_text().replace("/usr/bin/xfreerdp3", str(self.client))
        script = script.replace("/run/oswiz/remoteapp", str(self.approval))
        script = script.replace("/usr/bin/xmessage", str(self.root / "no-xmessage"))
        script = script.replace("/bin/busybox cmp", f"{busybox} cmp" if busybox else "cmp")
        self.launcher.write_text(script)

    def invoke(self, *args, display=":71"):
        return subprocess.run([*self.shell, self.launcher, *args], capture_output=True,
                              text=True, env=dict(HOME=str(self.root), DISPLAY=display,
                                                  PATH="/usr/bin:/bin"))

    def test_closed_catalog(self):
        self.approval.write_bytes(b"127.0.0.1:13389\n")
        for args in ((), ("open",), ("open", "cmd"), ("open", "notepad", "/p:bad"),
                     ("plan", "notepad,cmd:bad"), ("other", "mspaint")):
            self.assertEqual(self.invoke(*args).returncode, 64)
        self.assertFalse(self.called.exists())

    def test_disabled(self):
        self.assertEqual(self.invoke("open", "notepad", display="").returncode, 69)
        for value in (None, b"", b"localhost\n", b"127.0.0.1:13389\nextra",
                      b"127.0.0.1:13389\n\x00"):
            if value is not None:
                self.approval.write_bytes(value)
            self.assertEqual(self.invoke("open", "notepad").returncode, 77)
        self.approval.unlink()
        self.approval.symlink_to(self.client)
        self.assertEqual(self.invoke("open", "notepad").returncode, 77)
        self.assertFalse(self.called.exists())

    def test_desktop_actions_and_launch(self):
        self.approval.write_bytes(b"127.0.0.1:13389\n")
        apps = self.root / "usr/share/applications"
        for app in ("notepad", "mspaint"):
            entry = apps / f"oswiz-win-{app}.desktop"
            if shutil.which("desktop-file-validate"):
                subprocess.run(["desktop-file-validate", entry], check=True)
            data = configparser.ConfigParser(interpolation=None)
            data.read(entry)
            main = data["Desktop Entry"]
            self.assertEqual(main["Exec"], f"/usr/bin/oswiz-winapp open {app}")
            self.assertEqual(main["StartupWMClass"], entry.stem)
            self.assertEqual(main["Actions"], "Check;")
            self.assertEqual(data["Desktop Action Check"]["Exec"],
                             f"/usr/bin/oswiz-winapp check {app}")
            self.assertEqual(self.invoke("check", app).returncode, 0)
            plan = self.invoke("plan", app).stdout.splitlines()
            self.assertFalse(self.called.exists())
            self.assertEqual(self.invoke("open", app).returncode, 42)
            self.assertEqual(plan, [str(self.client), *self.called.read_text().splitlines()])
            self.assertEqual(plan[1:], ["/v:127.0.0.1:13389", f"/app:program:||{app}",
                                        f"/wm-class:{entry.stem}", "/sec:nla", "/cert:deny",
                                        "/proxy:ignore", "-clipboard", "-grab-keyboard",
                                        "/audio-mode:none", "/timeout:5000"])
            self.called.unlink()


if __name__ == "__main__":
    unittest.main()
