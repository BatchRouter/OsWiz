"""Exercise the Windows copy path without a private DVD or a running WSL host."""
from argparse import Namespace
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pack_windows import assemble, transfer


class NativePackingTests(unittest.TestCase):
    def test_exact_extents(self):
        target = BytesIO(b"header........tail")
        transfer(BytesIO(b"prefix12345678suffix"), 6, target, Namespace(start=6, length=8))
        self.assertEqual(target.getvalue(), b"header12345678tail")

    def test_short_input_fails(self):
        with self.assertRaisesRegex(ValueError, "Truncated"):
            transfer(BytesIO(b"clip"), 0, BytesIO(), Namespace(start=0, length=5))

    def test_refuses_overwrite_and_ambiguous_source(self):
        with tempfile.TemporaryDirectory() as folder, patch("pack_windows.Disc") as disc:
            path = Path(folder) / "existing.iso"
            path.write_bytes(b"untouched")
            args = Namespace(output=path)
            with self.assertRaisesRegex(ValueError, "new ISO"):
                assemble(args)
            self.assertEqual(path.read_bytes(), b"untouched")
            args.output = path.with_name("new.iso")
            args.source, args.source_sha256 = path, "a" * 64
            args.macos_image, args.macos_sha256 = path, "b" * 64
            with self.assertRaisesRegex(ValueError, "one optional IPSW"):
                assemble(args)
            self.assertFalse(args.output.exists())
            disc.assert_not_called()
