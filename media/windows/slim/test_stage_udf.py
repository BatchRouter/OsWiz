"""Small synthetic UDF inventories and private staging failures."""
from io import BytesIO
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import stage_udf as stage


def descriptor(block, length):
    return SimpleNamespace(extent_type=0, offset=0, log_block_num=block, extent_length=length)


class DVD:
    logical_block_size = 2048

    def __init__(self, names=None, content=b"test"):
        self.names = names or ["install.esd"]
        self.content = content
        self.record = SimpleNamespace(is_symlink=lambda: False, is_file=lambda: True,
                                      get_data_length=lambda: 4, alloc_descs=[descriptor(1, 4)])

    def walk(self, udf_path):
        yield "/", [], self.names

    def get_record(self, udf_path):
        return self.record

    def open_file_from_iso(self, udf_path):
        return BytesIO(self.content)


class StagingTests(unittest.TestCase):
    def test_refuse_unsafe_or_ambiguous_names(self):
        for name in (".", "..", "F:escape", r"..\escape", "/absolute", "x/y", "a\x00b", "LPT¹.txt",
                     "con .txt", "foo.", "foo ", "foo:bar", "COM2", "X" * 256, "ABC", "A\u0301"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                stage.inventory(DVD(["abc", "Á", name]))

    def test_refuse_links_and_excessive_sizes(self):
        disc = DVD()
        disc.record.is_symlink = lambda: True
        with self.assertRaisesRegex(ValueError, "ordinary"):
            stage.inventory(disc)
        with patch.object(stage, "MAX_ENTRIES", 1), self.assertRaisesRegex(ValueError, "Too many"):
            stage.inventory(DVD(["x", "y"]))
        with patch.object(stage, "MAX_BYTES", 7), self.assertRaisesRegex(ValueError, "size"):
            stage.inventory(DVD(["x", "y"]))

    def test_multi_extent_alignment(self):
        record = SimpleNamespace(alloc_descs=[descriptor(9, 2048), descriptor(10, 4)])
        stage.check_extents(record, 2052)
        with self.assertRaisesRegex(ValueError, "lengths"):
            stage.check_extents(record, 2053)
        record.alloc_descs[1].log_block_num += 1
        with self.assertRaisesRegex(ValueError, "Fragmented"):
            stage.check_extents(record, 2052)

    def test_reserve_includes_file_contents_and_allocation(self):
        required = (512 << 20) + 4096 + 4
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "new"
            with patch.object(stage.shutil, "disk_usage", return_value=SimpleNamespace(free=required - 1)):
                with self.assertRaisesRegex(ValueError, "Insufficient space"), stage.staging(dest) as root:
                    stage.extract(DVD(), root, "/install.esd")
            self.assertFalse(dest.exists())
            with patch.object(stage.shutil, "disk_usage", return_value=SimpleNamespace(free=required)):
                with stage.staging(dest) as root:
                    result = stage.extract(DVD(), root, "/install.esd")
                    self.assertEqual(result["staged_bytes"], 4)

    @patch.object(stage.shutil, "disk_usage", new=lambda _: SimpleNamespace(free=1 << 30))
    def test_cleanup_on_short_extra_or_altered_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "new"
            for data in (b"abc", b"abcde"):
                with self.assertRaisesRegex(ValueError, "Short|Extra"), stage.staging(dest) as root:
                    stage.extract(DVD(content=data), root, "/install.esd")
                self.assertFalse(dest.exists())
            original = Path.open
            def changed(path, mode="r", **kw):
                if mode == "rb" and path.name == "install.esd":
                    return BytesIO(b"oops")
                return original(path, mode, **kw)
            with patch.object(Path, "open", changed), self.assertRaisesRegex(ValueError, "differs"):
                with stage.staging(dest) as root:
                    stage.extract(DVD(), root, "/install.esd")
            self.assertFalse(dest.exists())

    @patch.object(stage.shutil, "disk_usage", new=lambda _: SimpleNamespace(free=1 << 30))
    def test_unrelated_data_survives_interruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "new"
            with self.assertRaises(KeyboardInterrupt), stage.staging(dest) as root:
                stage.extract(DVD(), root, "/install.esd")
                (dest / "unrelated").write_bytes(b"keep")
                raise KeyboardInterrupt
            self.assertEqual(list(dest.iterdir()), [dest / "unrelated"])
            self.assertEqual((dest / "unrelated").read_bytes(), b"keep")


if __name__ == "__main__":
    unittest.main()
