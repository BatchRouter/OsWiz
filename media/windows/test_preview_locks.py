"""Use only disposable local fixtures. No guest, drive image or elevation."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from preview_locks import locked_file


@unittest.skipUnless(os.name == "nt", "Windows sharing semantics")
class PreviewLocks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # A Windows runner can export a DOS short name in TEMP.
        self.root = Path(temp.name).resolve(strict=True)
        self.folder = self.root / "parent" / "source"
        self.folder.mkdir(parents=True)
        self.path = self.folder / "Input.bin"
        self.path.write_bytes(b"fixture")

    def test_readers_and_release(self):
        with locked_file(self.path) as path:
            self.assertIsInstance(path, Path)
            with locked_file(path) as second:
                self.assertEqual(second.read_bytes(), b"fixture")
            for item in (path, self.folder, self.folder.parent):
                with self.assertRaises(PermissionError):
                    item.rename(item.with_name(item.name + "-moved"))
            with self.assertRaises(PermissionError):
                path.write_bytes(b"blocked")
            with self.assertRaises(PermissionError):
                path.unlink()
            self.assertEqual(path.read_bytes(), b"fixture")
        self.path.write_bytes(b"released")
        self.folder.rename(self.root / "moved")

    def test_existing_writer_and_exception_cleanup(self):
        with self.path.open("r+b"), self.assertRaises(PermissionError):
            with locked_file(self.path):
                self.fail("Existing writer was allowed")
        with self.assertRaisesRegex(RuntimeError, "consumer failed"):
            with locked_file(self.path):
                raise RuntimeError("consumer failed")
        self.path.unlink()
        self.folder.rmdir()

    def test_junction_and_hard_link(self):
        import _winapi
        junction = self.root / "alias"
        _winapi.CreateJunction(str(self.folder), str(junction))
        with self.assertRaises(ValueError):
            with locked_file(junction / self.path.name):
                self.fail("Junction was followed")
        junction.rmdir()
        os.link(self.path, self.root / "other")
        with self.assertRaises(ValueError):
            with locked_file(self.path):
                self.fail("Multiple links accepted")

    def test_identity_rechecked_before_unlock(self):
        from preview_locks import _identity

        def changed(handle, directory):
            identity = _identity(handle, directory)
            return identity if directory else (0, 0, 0)

        with self.assertRaisesRegex(ValueError, "identity changed"):
            with locked_file(self.path):
                replacement = patch("preview_locks._identity", changed)
                replacement.start()
                self.addCleanup(replacement.stop)
        self.path.unlink()

    def test_reject_unsafe_names_before_open(self):
        for name in (r"relative", r"C:relative", r"\\host\share\input",
                     r"\\?\C:\input", r"\\.\PhysicalDrive0", r"C:\input:stream",
                     r"C:\..\input", r"C:\nul.txt", r"C:\COM¹", r"C:\dir.\input",
                     r"C:\dir \input", "C:\\" + "a\\" * 64 + "input"):
            with self.subTest(name=name), patch("preview_locks._pin") as pin:
                with self.assertRaises(ValueError):
                    with locked_file(name):
                        self.fail("Unsafe name accepted")
                pin.assert_not_called()


if __name__ == "__main__":
    unittest.main()
