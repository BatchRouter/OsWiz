"""Round-trip synthetic inputs through a nonbootable guest tool CD."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import app_tools


class ToolTests(unittest.TestCase):
    def test_roundtrip_reject_changes_and_collisions(self):
        try:
            import pycdlib
        except ImportError:
            self.skipTest("optional pycdlib not installed")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            provider = root / "fake.exe"
            provider.write_bytes(b"synthetic provider")
            digest = hashlib.sha256(provider.read_bytes()).hexdigest()
            for name in app_tools.DRIVER:
                (root / name).write_bytes(name.encode())
            fake = {name: hashlib.sha256(name.encode()).hexdigest() for name in app_tools.DRIVER}
            iso = root / "tools.iso"
            with patch.object(app_tools, "DRIVER", fake):
                with self.assertRaises(ValueError):
                    app_tools.build(provider, "0"*64, root, iso)
                self.assertFalse(iso.exists())
                result = app_tools.build(provider, digest, root, iso)
                self.assertEqual(hashlib.sha256(iso.read_bytes()).hexdigest(), result)
                with self.assertRaises(ValueError):
                    app_tools.build(provider, digest, root, iso)
                (root / "vioser.sys").write_bytes(b"unexpected")
                with self.assertRaises(ValueError):
                    app_tools.build(provider, digest, root, root / "bad.iso")
            cd = pycdlib.PyCdlib()
            cd.open(str(iso))
            try:
                self.assertIsNone(cd.eltorito_boot_catalog)
                names = {p for _, _, files in cd.walk(iso_path="/") for p in files}
                self.assertEqual(names, {n+";1" for n in ("OSWIZ.EXE", "README.TXT", "VIOSER.CAT",
                                                         "VIOSER.SYS", "VIOSER.INF", "SHOWAPPS.CMD")})
                self.assertIn(b'--guest-selected notepad charmap', app_tools.MENU)
                self.assertIn(b'/C 123LQ', app_tools.MENU)
                self.assertIn(b'if errorlevel 4 goto link', app_tools.MENU)
                self.assertEqual(app_tools.MENU.count(b'"%~dp0OSWIZ.EXE" --guest-launcher'), 1)
                self.assertNotIn(b'--guest-pe', app_tools.MENU)
                self.assertNotIn(b'%1', app_tools.MENU)
            finally:
                cd.close()
