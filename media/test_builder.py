"""Check the local GUI's command construction without running a VM or installer."""
from argparse import Namespace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import builder


class BuilderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.args = Namespace(base_iso=root / "Base.iso", base_sha256="b" * 64,
                              windows=root / "DVD 11.iso", windows_sha256="c" * 64,
                              macos=root / "mac.ipsw", macos_sha256="d" * 64,
                              output=root / "New.iso", locale="en-US", image_index=1,
                              stock=False, require_all=True)
        for path in (self.args.base_iso, self.args.windows, self.args.macos):
            path.touch()

    def test_selected(self):
        with patch.object(builder, "translate", side_effect=str):
            argv = builder.command(self.args)
        self.assertIn(str(self.args.windows), argv)
        self.assertIn("--require-all", argv)
        self.assertIn(str(self.args.macos), argv)
        self.assertNotIn("--stock", argv)
        self.assertFalse(self.args.output.exists())

    def test_partial(self):
        self.args.macos = self.args.macos_sha256 = None
        with self.assertRaises(ValueError):
            builder.command(self.args)
        self.args.require_all = False
        self.args.stock = True
        with patch.dict(os.environ, OSWIZ_BUILD_TOOLS="/private/bin tree"):
            with patch.object(builder, "translate", side_effect=str):
                argv = builder.command(self.args)
        self.assertIn("--stock", argv)
        self.assertNotIn("--macos-image", argv)
        self.assertIn("GRUB_DIR=/private/bin tree/usr/lib/grub/i386-pc", argv)

    def test_refresh_needs_only_a_pinned_combined_image(self):
        args = self.args
        args.refresh = True
        args.source, args.source_sha256 = args.windows, "1" * 64
        with self.assertRaises(ValueError):
            builder.command(args)
        args.require_all = False
        args.windows = args.windows_sha256 = args.macos = args.macos_sha256 = None
        with patch.object(builder, "translate", side_effect=str):
            argv = builder.command(args)
        self.assertIn(str(builder.HERE / "refresh.py"), argv)
        self.assertEqual(argv[argv.index("--source") + 1], str(args.source))
        self.assertNotIn("--locale", argv)
        for key, value in [("refresh", False), ("source_sha256", None), ("source", None),
                           ("stock", True), ("output", args.source), ("locale", "sv-SE")]:
            with self.subTest(key), patch.object(args, key, value), self.assertRaises(ValueError):
                builder.command(args)

    def test_guardrails(self):
        for key, value in (("base_sha256", None), ("windows_sha256", "wrong"),
                           ("macos", None), ("output", self.args.windows),
                           ("image_index", "0"), ("locale", "auto")):
            with self.subTest(key), patch.object(self.args, key, value), self.assertRaises(ValueError):
                builder.command(self.args)
