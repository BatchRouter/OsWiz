"""Exercise the persistent setup handoff without an ISO, hypervisor or installer."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import install_from_disc as wrapper
from disc import Extent
from prepare import answer, volume


class SyntheticDisc(wrapper.Disc):
    """Keep the real Disc.windows checks, substituting only in-memory file data."""
    def __init__(self, path, slim):
        self.path = path.absolute()
        self.meta = {"windows": {"boot": "separate-guest", "index": 2, "locale": "fr-FR", "slim": slim}}
        self.image = bytes(volume(answer(2, "fr-FR", slim)))
        self.digest = "a" * 64
        self.changed = False

    def section(self, name):
        if name == "windows/setup.iso":
            return Extent(8192, 4096), self.digest
        if name == "windows/answer.img":
            return Extent(12288, len(self.image)), hashlib.sha256(self.image).hexdigest()
        raise AssertionError(name)

    def read(self, section, limit):
        if section.length != len(self.image) or limit < section.length:
            raise AssertionError("Unexpected extraction")
        return self.image

    def unchanged(self):
        if self.changed:
            raise ValueError("Changed source")

    def __exit__(self, *exc):
        pass


class PersistentInstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "private media.iso"
        self.state = self.root / "vm"
        self.args = ["--install", "--iso", str(self.path), "--ovmf", str(self.root),
                     "--state", str(self.state), "--sha256", "a" * 64]

    def test_tiny11_uses_the_dvd_without_a_second_answer(self):
        disc = SyntheticDisc(self.path, False)
        disc.meta["windows"].update(profile="tiny11", index=1)
        disc.meta["files"] = {"windows/setup.iso": {}}
        with patch.object(wrapper, "Disc", return_value=disc), patch.object(wrapper.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(wrapper.main(self.args), 0)
            args = run.call_args.args[0]
            self.assertIn("--dvd-answer", args)
            self.assertIn("--stock", args)
            self.assertNotIn("--answer", args)
        disc.meta["files"]["windows/answer.img"] = {}
        with self.assertRaises(ValueError):
            disc.windows(disc.digest)

    def test_persistent_handoff(self):
        for slim, flags in [(True, []), (False, ["--kvm", "--vnc-socket"]),
                            (True, ["--vnc-socket", "--wait-viewer"])]:
            disc = SyntheticDisc(self.path, slim)

            def run(args, check):
                self.assertFalse(check)
                self.assertEqual(Path(args[2]).name, "guest.py")
                self.assertIn("--install", args)
                for opt in ("--probe-seconds", "--setup-preview", "--boot"):
                    self.assertNotIn(opt, args)
                expected = {"--iso": str(self.path), "--state": str(self.state), "--ovmf": str(self.root),
                            "--sha256": disc.digest, "--iso-offset": "8192", "--iso-length": "4096",
                            "--locale": "fr-FR", "--image-index": "2"}
                for opt, value in expected.items():
                    self.assertEqual(args[args.index(opt) + 1], value)
                for opt in ("--kvm", "--vnc-socket", "--wait-viewer"):
                    self.assertEqual(opt in args, opt in flags)
                self.assertEqual("--stock" in args, not slim)
                staged = Path(args[args.index("--answer") + 1])
                self.assertEqual(staged.read_bytes(), disc.image)
                self.assertEqual(list(staged.parent.iterdir()), [staged])
                return wrapper.subprocess.CompletedProcess(args, 7)

            with patch.object(wrapper, "Disc", return_value=disc), patch.object(wrapper.subprocess, "run", run):
                self.assertEqual(wrapper.main(self.args + flags), 7)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_fail_closed(self):
        disc = SyntheticDisc(self.path, True)
        with patch.object(wrapper, "Disc", return_value=disc), patch.object(wrapper.subprocess, "run") as run:
            def reject(args):
                with self.assertRaises(SystemExit), patch("sys.stderr"):
                    wrapper.main(args)
                run.assert_not_called()

            reject(self.args[1:])
            reject(["--inst"] + self.args[1:])
            reject(self.args + ["--setup-preview"])
            reject(self.args + ["--wait-viewer"])
            reject(self.args[:-1] + ["b" * 64])
            disc.changed = True
            reject(self.args)
            disc.changed = False
            disc.image = disc.image[:-1] + b"x"
            reject(self.args)
            disc.image = bytes(volume(answer(2, "fr-FR", True)))
            self.state.mkdir()
            reject(self.args)
            self.assertEqual(list(self.state.iterdir()), [])
