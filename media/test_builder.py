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

    def test_compact_preview_ignores_output_and_never_registers(self):
        args = self.args
        args.refresh = False
        args.tiny11_iso, args.tiny11_report = args.windows, args.output.with_suffix(".json")
        args.tiny11_report.touch()
        args.windows = args.windows_sha256 = None
        args.vm_library = args.output.parent
        with patch.object(builder, "os", wraps=os) as platform:
            platform.name = "nt"
            with self.assertRaisesRegex(ValueError, "Intel EFI"):
                builder.preview_command(args)
            args.intel_iso, args.intel_sha256 = args.macos, args.macos_sha256
            args.macos = args.macos_sha256 = None
            with self.assertRaisesRegex(ValueError, "Intel EFI"):
                builder.preview_command(args)
            args.intel_iso = args.intel_iso.with_suffix(".iso")
            args.intel_iso.touch()
            argv = builder.preview_command(args)
            self.assertIn("--boot", argv)
            self.assertIn("--intel-iso", argv)
            self.assertIn("--tiny11-report", argv)
            self.assertNotIn("--output", argv)
            self.assertNotIn("--vm-library", argv)
            args.refresh, args.source, args.source_sha256 = True, args.tiny11_iso, "d" * 64
            with self.assertRaisesRegex(ValueError, "replacement"):
                builder.preview_command(args)
            args.intel_iso = args.intel_sha256 = args.tiny11_iso = args.tiny11_report = None
            argv = builder.preview_command(args)
            self.assertEqual(argv[-4:], ["--source", str(args.source), "--source-sha256", "d" * 64])
            self.assertNotIn("--tiny11-iso", argv)
            self.assertFalse(args.output.exists())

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

    def test_native_refresh_reuses_only_an_existing_tiny11_profile(self):
        args = self.args
        args.refresh, args.require_all = True, False
        args.source, args.source_sha256 = args.windows, "1"*64
        args.windows = args.windows_sha256 = args.macos = args.macos_sha256 = None
        with patch.object(builder, "os", wraps=os) as platform, patch.object(builder, "Disc") as disc, \
                patch.object(builder, "translate", side_effect=str) as translate:
            platform.name = "nt"
            platform.environ = {"OSWIZ_NATIVE_PACK": "1", "OSWIZ_OPTICAL_LAYOUT": "python"}
            media = disc.return_value.__enter__.return_value
            media.meta = {"windows": {"profile": "tiny11"}}
            cmd = builder.command(args)
            self.assertIn(str(builder.HERE / "pack_windows.py"), cmd)
            self.assertIn("--reuse-tiny11", cmd)
            self.assertIn(args.source_sha256, cmd)
            self.assertNotIn("--tiny11-iso", cmd)
            self.assertNotIn("--tiny11-report", cmd)
            translate.assert_not_called()
            media.meta = {"windows": {"index": 1}}
            self.assertIn(str(builder.HERE / "refresh.py"), builder.command(args))

    def select_tiny11(self):
        args = self.args
        args.tiny11_iso = args.windows
        args.tiny11_report = args.windows.with_name("job report.json")
        args.tiny11_report.touch()
        args.windows = args.windows_sha256 = None
        return args

    def test_tiny11_create_and_refresh(self):
        args = self.select_tiny11()
        for refresh in (False, True):
            args.refresh = refresh
            if refresh:
                args.source = args.output.with_name("Old CD.iso")
                args.source.touch()
                args.source_sha256 = "f" * 64
                args.macos = args.macos_sha256 = None
                args.require_all = False
            with self.subTest(refresh=refresh), patch.object(builder, "translate", side_effect=str):
                argv = builder.command(args)
                self.assertIn(str(builder.HERE / ("refresh.py" if refresh else "make.py")), argv)
                self.assertEqual("--require-all" in argv, not refresh)
                for flag in ("--windows-iso", "--windows-sha256", "--image-index", "--locale", "--stock"):
                    self.assertNotIn(flag, argv)
                for flag, path in (("--tiny11-iso", args.tiny11_iso), ("--tiny11-report", args.tiny11_report)):
                    self.assertEqual(argv[argv.index(flag) + 1], str(path))

    def test_native_tiny11_avoids_translating_private_payloads(self):
        args = self.select_tiny11()
        with patch.object(builder, "os", wraps=os) as platform, patch.object(builder, "translate") as convert:
            platform.name = "nt"
            platform.environ = {"OSWIZ_NATIVE_PACK": "1"}
            for refresh in (False, True):
                args.refresh = refresh
                args.require_all = not refresh
                if refresh:
                    args.source, args.source_sha256 = args.macos, args.macos_sha256
                    args.macos = args.macos_sha256 = None
                argv = builder.command(args)
                self.assertIn(str(builder.HERE / "pack_windows.py"), argv)
                self.assertEqual("--require-all" in argv, not refresh)
                self.assertEqual("--source" in argv, refresh)
                self.assertEqual("--macos-image" in argv, not refresh)
                self.assertEqual(argv[argv.index("--tiny11-report") + 1], str(args.tiny11_report))
            convert.assert_not_called()

    def test_intel_disc_requires_a_pin_and_native_tiny11_layout(self):
        args = self.select_tiny11()
        args.intel_iso = args.output.with_name("Intel disc.iso")
        args.intel_iso.touch()
        args.intel_sha256 = "e" * 64
        with patch.object(builder, "os", wraps=os) as platform, patch.object(builder, "translate") as convert:
            platform.name = "nt"
            platform.environ = {"OSWIZ_NATIVE_PACK": "1", "OSWIZ_OPTICAL_LAYOUT": "python"}
            with self.assertRaisesRegex(ValueError, "either"):
                builder.command(args)
            args.macos = args.macos_sha256 = None
            argv = builder.command(args)
            self.assertIn("--require-all", argv)
            self.assertNotIn("--macos-image", argv)
            self.assertEqual(argv[argv.index("--intel-iso") + 1], str(args.intel_iso))
            self.assertEqual(argv[argv.index("--intel-sha256") + 1], args.intel_sha256)
            for key in ("intel_iso", "intel_sha256"):
                with patch.object(args, key, None), self.assertRaises(ValueError):
                    builder.command(args)
            platform.environ.pop("OSWIZ_OPTICAL_LAYOUT")
            with self.assertRaisesRegex(ValueError, "native"):
                builder.command(args)
            convert.assert_not_called()

    def test_original_sierra_dmg_uses_fixed_pin_and_native_packer(self):
        args = self.select_tiny11()
        args.macos = args.macos.rename(args.macos.with_suffix(".DMG"))
        args.macos_sha256 = None
        with (patch.object(builder, "os", wraps=os) as platform,
              patch.object(builder, "translate") as convert,
              patch.object(builder.sierra, "configuration") as tools):
            platform.name = "nt"
            platform.environ = {"OSWIZ_NATIVE_PACK": "1", "OSWIZ_OPTICAL_LAYOUT": "python"}
            argv = builder.command(args)
            self.assertEqual(argv[argv.index("--sierra-dmg") + 1], str(args.macos))
            self.assertEqual(argv[argv.index("--sierra-sha256") + 1], builder.sierra.INSTALLER)
            self.assertNotIn("--macos-image", argv)
            self.assertNotIn("--intel-iso", argv)
            tools.assert_called_once()
            with patch.object(args, "macos_sha256", "0" * 64), self.assertRaisesRegex(ValueError, "digest"):
                builder.command(args)
            with patch.object(args, "intel_iso", args.macos, create=True), self.assertRaisesRegex(ValueError, "either"):
                builder.command(args)
            platform.environ.pop("OSWIZ_OPTICAL_LAYOUT")
            with self.assertRaisesRegex(ValueError, "native"):
                builder.command(args)
            convert.assert_not_called()

    def test_tiny11_private_dependencies(self):
        args = self.select_tiny11()
        with patch.dict(os.environ, OSWIZ_BUILD_MODULES="/private/python modules", OSWIZ_BUILD_TOOLS="/tools"), \
                patch.object(builder, "translate", side_effect=str):
            argv = builder.command(args)
        self.assertEqual(argv.count("env"), 1)
        self.assertIn("PYTHONPATH=/private/python modules", argv)

    def test_native_library_is_opt_in_and_does_not_start_a_vm(self):
        args = self.select_tiny11()
        with patch.object(builder, "os", wraps=os) as platform:
            platform.name = "nt"
            platform.environ = {"OSWIZ_NATIVE_PACK": "1"}
            self.assertNotIn("--vm-library", builder.command(args))
            args.vm_library = args.output.parent / "private VMs"
            argv = builder.command(args)
            self.assertEqual(argv[argv.index("--vm-library")+1], str(args.vm_library))
            self.assertNotIn("--deploy-new", argv)
            self.assertFalse(args.vm_library.exists())

    def test_tiny11_rejects_mixed_incomplete_or_missing_inputs(self):
        args = self.select_tiny11()
        for key, value in (("tiny11_iso", None), ("tiny11_report", None), ("tiny11_report", args.output),
                           ("tiny11_iso", args.output.parent), ("windows", args.base_iso),
                           ("windows_sha256", "d" * 64), ("stock", True), ("image_index", 2),
                           ("locale", "sv-SE")):
            with self.subTest(key), patch.object(args, key, value), self.assertRaisesRegex(ValueError, "[Tt]iny11"):
                builder.command(args)
        args.macos = args.macos_sha256 = None
        with self.assertRaisesRegex(ValueError, "both"):
            builder.command(args)
        args.require_all = False
        with patch.object(builder, "translate", side_effect=str):
            self.assertIn("--tiny11-iso", builder.command(args))

    def test_guardrails(self):
        for key, value in (("base_sha256", None), ("windows_sha256", "wrong"),
                           ("macos", None), ("output", self.args.windows),
                           ("image_index", "0"), ("locale", "auto")):
            with self.subTest(key), patch.object(self.args, key, value), self.assertRaises(ValueError):
                builder.command(self.args)
