"""Verify the compact preview against the normal ISO writer on disposable media."""
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import compact_disc as compact
from disc import Archive, Disc, Extent, SECTOR
from macos.intel_media import INTEL
from macos.test_intel_media import fixture
import test_pack_windows


class CompactTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).absolute()
        self.literal = self.root / "layout.bin"
        self.source = self.root / "source.iso"
        self.source.write_bytes(b"x" * SECTOR + b"Y" * SECTOR)

    def test_seek_rewrite_padding_and_straddling_reads(self):
        data = self.source.read_bytes()
        writer = compact.Writer(4 * SECTOR, [(SECTOR, self.source, 0, len(data))],
                                self.literal, {self.source: io.BytesIO(data)})
        writer.seek(2 * SECTOR)
        writer.write(data[SECTOR:] + b"tail")
        writer.seek(SECTOR - 1)
        writer.write(b"!" + data[:SECTOR])
        writer.seek(3)
        writer.write(b"first")
        writer.seek(-1, 1)
        writer.write(b"T")
        writer.seek(4 * SECTOR - 1)
        writer.write(b"\0")
        writer.seal()
        expected = (b"\0\0\0firsT".ljust(SECTOR - 1, b"\0") + b"!" + data
                    + b"tail".ljust(SECTOR, b"\0"))
        with compact.Reader(writer.runs) as reader:
            self.assertEqual(reader.read(), expected)
            for boundary in range(SECTOR, len(expected), SECTOR):
                reader.seek(boundary - 3)
                self.assertEqual(reader.read(18), expected[boundary - 3:boundary + 15])
            self.assertEqual(reader.seek(-4, 2), 4 * SECTOR - 4)
            self.assertEqual(reader.read(10), bytes(4))
            self.assertEqual(reader.read(1), b"")
            self.assertEqual(reader.read_at(2 * SECTOR, 1), b"Y")
            self.assertEqual(reader.tell(), len(expected))

    def test_reject_partial_substituted_and_oversized_sources(self):
        data = self.source.read_bytes()
        ref = (SECTOR, self.source, 0, len(data))
        writer = compact.Writer(3 * SECTOR, [ref], self.literal, {self.source: io.BytesIO(data)})
        writer.seek(SECTOR)
        with self.assertRaisesRegex(ValueError, "differs"):
            writer.write(b"!")
        writer.seek(2 * SECTOR)
        writer.write(data[SECTOR:])
        writer.seek(2 * SECTOR)
        writer.write(data[SECTOR:])
        with self.assertRaisesRegex(ValueError, "complete"):
            writer.seal()
        self.assertFalse(self.literal.exists())
        for refs in [[ref, ref], [(1, self.source, 0, SECTOR)],
                     [(0, self.source, 0, 3 * SECTOR)], [(0, self.source, 1, SECTOR)]]:
            with self.assertRaises(ValueError):
                compact._runs(4 * SECTOR, refs, self.literal)
        with self.assertRaisesRegex(ValueError, "budget"):
            compact._runs(2**32 + SECTOR, [ref], self.literal)

    def test_large_offsets_without_allocating_large_payloads(self):
        from types import SimpleNamespace
        size = 2**32 + 3 * SECTOR
        with patch.object(Path, "stat", return_value=SimpleNamespace(st_size=size)):
            runs, used = compact._runs(size, [(SECTOR, self.source, SECTOR, size - SECTOR)],
                                       self.literal)
        self.assertEqual(used, SECTOR)
        self.assertEqual(list(compact._parts(runs, 2**32 - 1, 2)), [(self.source, 2**32 - 1, 2)])

    def test_export_requires_a_new_file_and_space_for_the_complete_image(self):
        for path in (Path("relative.iso"), self.root / "missing" / "new.iso",
                     self.root / "bad.bin", self.source, self.root / ".." / "new.iso"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                compact.check_destination(path, SECTOR)
        out = self.root / "new.iso"
        with patch.object(compact.shutil, "disk_usage") as usage:
            usage.return_value.free = (64 << 20) + SECTOR - 1
            with self.assertRaisesRegex(ValueError, "free bytes"):
                compact.check_destination(out, SECTOR)
            usage.return_value.free += 1
            compact.check_destination(out, SECTOR)
            for size in (0, SECTOR + 1, compact.MAX_SIZE + SECTOR):
                with self.assertRaisesRegex(ValueError, "size"):
                    compact.check_destination(out, size)
        self.assertFalse(out.exists())

    def test_native_authoring_is_byte_identical(self):
        base = self.root / "base.iso"
        intel = self.root / "intel.iso"
        intel.write_bytes(fixture())
        meta = test_pack_windows.NativePackingTests().desktop(base)
        meta["windows"] = dict(boot="separate-guest", index=1, locale="en-US", slim=False, profile="tiny11")
        for name, path in [("windows/setup.iso", self.source), (INTEL, intel)]:
            meta["files"][name] = dict(bytes=path.stat().st_size,
                                       sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        meta["macos"] = dict(profile="intel-efi", **meta["files"][INTEL])
        original = compact.Writer
        physical = self.root / "reference.iso"

        class Tee(original):
            def write(self, data):
                mirror.seek(self.tell())
                mirror.write(data)
                return super().write(data)

        with Disc(base) as cd, self.source.open("rb") as dvd, intel.open("rb") as mac, \
                physical.open("xb") as mirror, patch.object(compact, "Writer", Tee):
            sources = {"windows/setup.iso": (self.source, 0), INTEL: (intel, 0),
                       "boot/guest.bin": (base, cd.locate("boot/guest.bin").start)}
            runs, digest = compact.author(cd, meta, dvd, mac, sources, self.literal, lambda _: None)
        # A diagnostic ISO has different EFI metadata. Reference only the
        # chosen payload inside a larger source and materialize the rest.
        original_mac = intel.read_bytes()
        old = self.root / "prior.iso"
        old.write_bytes(b"X" * SECTOR + original_mac[18 * SECTOR:19 * SECTOR] + b"Y" * SECTOR)
        sources[INTEL] = (old, SECTOR)
        with Disc(base) as cd, self.source.open("rb") as dvd, intel.open("rb") as mac:
            regions, new_digest = compact.author(
                cd, meta, dvd, mac, sources, self.root / "diagnostic.bin", lambda _: None,
                recovery_region=Extent(18 * SECTOR, SECTOR))
        self.assertIn((old, SECTOR, SECTOR), regions)
        with compact.LogicalDisc(regions) as rebuilt:
            self.assertEqual(rebuilt.verify_image(), new_digest)
            self.assertEqual(rebuilt.meta, meta)
            with Archive(rebuilt.stream, rebuilt.locate(INTEL)) as archive:
                self.assertEqual(archive.read(), original_mac)
        with Disc(physical) as raw, compact.LogicalDisc(runs) as view:
            self.assertEqual(raw.meta, view.meta)
            self.assertEqual(raw.verify_image(), digest)
            self.assertEqual(view.verify_image(), digest)
            self.assertEqual(view.stream.size, physical.stat().st_size)
            self.assertLess(self.literal.stat().st_size, physical.stat().st_size)
            view.stream.seek(0)
            self.assertEqual(view.stream.read(), physical.read_bytes())
            region = view.locate("windows/setup.iso")
            with Archive(view.stream, region) as archive:
                self.assertEqual(archive.read(), self.source.read_bytes())
            output = self.root / "saved.iso"
            with self.assertRaisesRegex(ValueError, "differs"), \
                    compact.staged_preview(view, "0" * 64, output):
                self.fail("unexpected hash accepted")
            with compact.staged_preview(view, digest, output):
                self.assertFalse(output.exists())
            self.assertFalse(output.exists())
            with compact.staged_preview(view, digest, output) as commit:
                pending, = self.root.glob(".oswiz-*/preview.iso")
                pending.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "changed"):
                    commit()
            with compact.staged_preview(view, digest, output) as commit:
                output.write_bytes(b"another writer")
                with self.assertRaises(FileExistsError):
                    commit()
            self.assertEqual(output.read_bytes(), b"another writer")
            saved = self.root / "verified.iso"
            with compact.staged_preview(view, digest, saved) as commit:
                self.assertFalse(saved.exists())
                commit()
            self.assertEqual(saved.read_bytes(), physical.read_bytes())
            self.assertEqual(list(self.root.glob(".oswiz-*")), [])
        self.source.write_bytes(b"?" * (2 * SECTOR))
        with compact.LogicalDisc(runs) as changed:
            with self.assertRaisesRegex(ValueError, "digest"):
                changed.verify_image()
        self.source.write_bytes(b"short")
        with self.assertRaisesRegex(ValueError, "truncated"):
            compact.LogicalDisc(runs)
