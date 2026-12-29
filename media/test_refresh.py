"""Run the refresh path with synthetic optical data. Never start a VM."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import refresh
import test_disc
from disc import Extent
from macos.intel_media import INTEL
from macos.test_intel_media import fixture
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

    def test_exact_intel_layout(self):
        files = self.basic["files"]
        mac = {"profile": "intel-efi"}
        intel = {**files, INTEL: {}}
        refresh.layout({"files": intel, "macos": mac}, False)
        for entries, profile in [(intel, None), (intel, {}), (intel, {"profile": "unknown"}),
                                 ({**files, refresh.MAC: {}}, mac), ({**intel, refresh.MAC: {}}, mac)]:
            with self.assertRaises(ValueError):
                refresh.layout({"files": entries, "macos": profile}, False)

    def test_verify_embedded_intel_metadata_and_catalog(self):
        payload = fixture()
        digest = hashlib.sha256(payload).hexdigest()
        region = Extent(6, len(payload))
        mac = dict(profile="intel-efi", bytes=len(payload), sha256=digest)
        with tempfile.TemporaryFile() as backing:
            backing.write(b"prefix" + payload + b"tail")
            backing.flush()
            cd = SimpleNamespace(meta={"macos": mac}, stream=backing, section=lambda key: (region, digest))
            refresh.settings(cd)
            for change in (dict(sha256="0" * 64), dict(bytes=1), dict(extra=True)):
                cd.meta["macos"] = {**mac, **change}
                with self.assertRaisesRegex(ValueError, "metadata"):
                    refresh.settings(cd)
            cd.meta["macos"] = mac
            backing.seek(region.start + 17 * 2048)
            backing.write(b"damaged")
            backing.flush()
            with self.assertRaisesRegex(ValueError, "El Torito"):
                refresh.settings(cd)

    def test_source_pins_and_preserve_existing_output(self):
        with patch("refresh.Disc") as disc:
            path = self.root / "already.iso"
            path.write_bytes(b"keep")
            with self.assertRaises(ValueError):
                refresh.refresh(path, None, path, None, path)
            disc.assert_not_called()
            self.assertEqual(path.read_bytes(), b"keep")

    def test_only_the_replacement_desktop_can_advertise_dvd_capabilities(self):
        source = SimpleNamespace(meta={**self.combined, "app_media": "legacy", "fresh_media": "old"},
                                 path=self.root / "source.iso", unchanged=lambda: None)
        base = SimpleNamespace(meta={**self.basic, "desktop_mode": "kernelwiz-handoff-v1",
                                     "guest_media": "ahci-v1", "intel_media": "efi-dvd-v1"},
                               section=lambda _: (Extent(0, 100), "a" * 64),
                               verify=lambda _, out: out.write(b"test"), unchanged=lambda: None)
        with patch("refresh.settings"), patch("refresh.base_probe", return_value=False), \
                patch("refresh.subprocess.run"):
            result = refresh.compose(source, base, self.root, self.root / "new.iso")
        for field in ("intel_media", "guest_media", "desktop_mode"):
            self.assertEqual(result[field], base.meta[field])
        self.assertNotIn("app_media", result)
        self.assertNotIn("fresh_media", result)
        self.assertEqual(source.meta["fresh_media"], "old")
        self.assertNotIn("intel_media", source.meta)

    def test_tiny11_replacement_preserves_apple_and_removes_old_usb(self):
        meta = self.combined
        meta["macos"] = {"status": "candidate"}
        meta["files"][refresh.MAC] = {"sha256": "a" * 64}
        cmd = []
        with self.assertRaisesRegex(ValueError, "both"):
            refresh.refresh(None, None, None, None, self.root / "out.iso", tiny11_iso=self.root / "new.iso")
        refresh.replace_windows(meta, cmd, self.root / "new.iso",
                                {"iso_sha256": "b" * 64, "bytes": 4096, "locale": "fr-FR"})
        refresh.layout(meta, False)
        self.assertEqual(meta["windows"], dict(boot="separate-guest", index=1, locale="fr-FR",
                                               slim=False, profile="tiny11"))
        self.assertEqual(meta["files"][refresh.MAC]["sha256"], "a" * 64)
        self.assertNotIn("windows/answer.img", meta["files"])
        self.assertIn("/windows/answer.img", cmd)
        self.assertIn("/windows/setup.iso", cmd)
        self.assertNotIn("/macos/restore.ipsw", cmd)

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
