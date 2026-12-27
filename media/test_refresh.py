"""Run the refresh path with synthetic optical data. Never start a VM."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import refresh
import test_disc
from windows.prepare import answer, volume


class RefreshTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.basic = {"files": {p: {} for p in refresh.BOOT}}
        self.combined = {"files": {p: {} for p in refresh.BOOT + refresh.WINDOWS}, "windows": {}}

    def test_require_accurate_sets(self):
        refresh.layout(self.combined, False)
        refresh.layout(self.basic, True)
        for meta, only in [(self.basic, False), (self.combined, True),
                           ({**self.combined, "macos": {}}, False),
                           ({"files": {**self.basic["files"], "extra": {}}}, True)]:
            with self.assertRaises(ValueError):
                refresh.layout(meta, only)

    def test_source_pins_and_preserve_existing_output(self):
        with patch("refresh.Disc") as disc:
            path = self.root / "already.iso"
            path.write_bytes(b"keep")
            with self.assertRaises(ValueError):
                refresh.refresh(path, None, path, None, path)
            disc.assert_not_called()
            self.assertEqual(path.read_bytes(), b"keep")

    def test_installer_options_are_verified(self):
        cd = SimpleNamespace(meta=self.combined, section=lambda key: (None, "1" * 64))
        opts = dict(index=2, locale="en-US", slim=True)
        for actual in [True, False]:
            cd.windows = lambda sha: (None, volume(answer(2, "en-US", actual)), opts)
            if actual:
                refresh.settings(cd)
            else:
                with self.assertRaisesRegex(ValueError, "answer volume"):
                    refresh.settings(cd)

    def test_refuse_wrong_pin_and_wrong_product(self):
        source = test_disc.DiscTest()
        source.setUp()
        self.addCleanup(source.doCleanups)
        with refresh.Disc(source.iso) as cd:
            refresh.pin(cd, hashlib.sha256(source.iso.read_bytes()).hexdigest().upper())
            for wrong in ("", "b" * 64):
                with self.assertRaises(ValueError):
                    refresh.pin(cd, wrong)
        with self.assertRaisesRegex(ValueError, "manifest"):
            refresh.inspect_product(source.iso, self.combined)
