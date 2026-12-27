"""Offline checks for upstream application pins, with synthetic archive data."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "real-apps.py"
spec = importlib.util.spec_from_file_location("real_apps", SCRIPT)
suite = importlib.util.module_from_spec(spec)
spec.loader.exec_module(suite)


class Packages(unittest.TestCase):
    def test_pins_match_known_apps(self):
        pins = json.loads(SCRIPT.with_name("wiz-dev.json").read_text())
        self.assertTrue(pins and pins.keys() <= suite.RELEASES.keys() | {"FileWiz", "KeyWiz"})
        for project, pin in pins.items():
            self.assertRegex(pin["sha"], r"^[a-f0-9]{40}$")
            for key in ("archive_sha256", "digest"):
                self.assertRegex(pin[key], r"^[a-f0-9]{64}$")
            self.assertGreater(pin["run"], 0)
            self.assertGreater(pin["artifact"], 0)
            self.assertEqual(Path(pin["deb"]).name, pin["deb"])
            self.assertTrue(pin["deb"].endswith(".deb"), project)

    def test_both_digests_are_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            project = "DemoWiz"
            archive = root / project / "art.zip"
            archive.parent.mkdir()
            data = root / "demo.deb"
            data.write_bytes(b"fixture bytes")
            with ZipFile(archive, "w") as z:
                z.write(data, data.name)
                z.writestr("../ignore", "never extracted")
            pin = dict(archive_sha256=suite.digest(archive), deb=data.name, digest=suite.digest(data))
            for key in ("archive_sha256", "digest"):
                with self.assertRaises(ValueError):
                    suite.development_package(root / key, root, project, {**pin, key: "0" * 64}, False)
            dest = suite.development_package(root / "verified", root, project, pin, False)
            self.assertEqual(dest.read_bytes(), data.read_bytes())
            self.assertFalse((root / "ignore").exists())
