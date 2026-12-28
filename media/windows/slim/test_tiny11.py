"""Synthetic fixtures only. No Microsoft or Tiny11 artifacts are required."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import preflight
import tiny11
from test_preflight import wim


class Tiny11Test(unittest.TestCase):
    def setUp(self):
        self.report = dict(SchemaVersion=1, Sha256="A" * 64, OutputBytes=2048, Flavor="Regular",
                           ExpertActions=[], LegacyInstallerEnabled=False, ShrinkBootImage=False,
                           Compression="Recovery", SelectedOptions=["test-b", "test-a"],
                           Image=dict(Name="Windows 11 Pro", Architecture="x64", Version="10.0.26100.1",
                                      Installation="Client"))
        options = patch.object(tiny11, "OPTIONS", sha256(b"test-a test-b").hexdigest())
        options.start()
        self.addCleanup(options.stop)

    def test_require_complete_regular_report(self):
        self.assertEqual(tiny11.report_info(self.report, 2048)[0], "a" * 64)
        for key, value in (("Flavor", "Core"), ("OutputBytes", 1), ("Sha256", None),
                           ("ExpertActions", [{}]), ("SelectedOptions", ["test-a test-b"]),
                           ("SelectedOptions", ["test-a"]), ("Image", {}), ("Compression", "Fast"),
                           ("LegacyInstallerEnabled", True), ("ShrinkBootImage", True)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                tiny11.report_info({**self.report, key: value}, 2048)

    def test_dism_display_name_requires_the_same_edition_id(self):
        image = self.report["Image"]
        image.update(Name="Windows 11 Enterprise LTSC Evaluation", Edition="EnterpriseSEval")
        result = dict(edition="Windows 11 Enterprise LTSC 2024 Evaluation", display_name=image["Name"],
                      edition_id="EnterpriseSEval", build=26100, image_count=1, install_file="/sources/install.esd")
        with tempfile.TemporaryDirectory() as tmp, patch.object(preflight, "inspect", return_value=result):
            iso, report = Path(tmp) / "disc.iso", Path(tmp) / "report.json"
            iso.write_bytes(bytes(2048))
            report.write_text(json.dumps(self.report))
            try:
                import pycdlib
            except ImportError:
                self.skipTest("optional pycdlib not installed")
            self.assertEqual(tiny11.verify(iso, report)["edition_id"], image["Edition"])
            image["Edition"] = "EnterpriseSNEval"
            report.write_text(json.dumps(self.report))
            with self.assertRaisesRegex(ValueError, "disagree"):
                tiny11.verify(iso, report)

    def test_udf_answer_and_image_identity(self):
        try:
            import pycdlib
        except ImportError:
            self.skipTest("optional pycdlib not installed")
        udf = pycdlib.PyCdlib()
        udf.new(interchange_level=3, udf="2.60")
        for path in ("/boot", "/efi", "/efi/microsoft", "/efi/microsoft/boot", "/efi/boot", "/sources"):
            udf.add_directory(iso_path=path.upper(), udf_path=path)
        paths = {p: bytes(2048) for p in ("/setup.exe", "/boot/etfsboot.com",
                 "/efi/microsoft/boot/efisys.bin", "/efi/boot/bootx64.efi", "/sources/boot.wim")}
        paths["/sources/install.esd"] = bytes(wim())
        paths["/autounattend.xml"] = b"\xef\xbb\xbf<test>\r\n</test>\r\n"
        for path, data in paths.items():
            udf.add_fp(BytesIO(data), len(data), iso_path=path.upper() + ";1", udf_path=path)
        udf.add_eltorito("/EFI/MICROSOFT/BOOT/EFISYS.BIN;1", platform_id=0xef, efi=True)
        target = BytesIO()
        udf.write_fp(target)
        udf.close()
        with tempfile.TemporaryDirectory() as tmp:
            iso, report = Path(tmp) / "test.iso", Path(tmp) / "report.json"
            iso.write_bytes(target.getvalue())
            digest = sha256(target.getvalue()).hexdigest()
            self.report.update(OutputBytes=iso.stat().st_size, Sha256=digest.upper())
            report.write_text(json.dumps(self.report))
            with self.assertRaisesRegex(ValueError, "customization"):
                preflight.inspect(iso, digest, 1)
            with self.assertRaisesRegex(ValueError, "answer content"):
                tiny11.verify(iso, report)
            with patch.object(tiny11, "ANSWER", sha256(b"<test>\n</test>").hexdigest()):
                result = tiny11.verify(iso, report)
                self.assertEqual((result["profile"], result["locale"]), ("tiny11", "fr-FR"))
                self.report["Image"]["Version"] = "10.0.26200.1"
                report.write_text(json.dumps(self.report))
                with self.assertRaisesRegex(ValueError, "disagree"):
                    tiny11.verify(iso, report)
            self.report["Sha256"] = "f" * 64
            report.write_text(json.dumps(self.report))
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                tiny11.verify(iso, report)
