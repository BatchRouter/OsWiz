import io
import stat
import unittest

from scripts.image import Archive, base


class ImageTest(unittest.TestCase):
    def test_base(self):
        buf = io.BytesIO()
        a = Archive(buf)
        base(a, b"example")
        a.add("TRAILER!!!", mode=0)
        data = buf.getvalue()
        entries = {}
        pos = 0
        while pos < len(data):
            self.assertEqual(data[pos:pos+6], b"070701")
            fields = [int(data[i:i+8], 16) for i in range(pos+6, pos+110, 8)]
            pos += 110
            name = data[pos:pos+fields[11]-1].decode()
            pos = (pos + fields[11] + 3) & ~3
            entries[name] = (fields, data[pos:pos+fields[6]])
            pos = (pos + fields[6] + 3) & ~3
        self.assertEqual(pos, len(data))
        self.assertEqual(name, "TRAILER!!!")
        self.assertEqual(entries["init"][1], b"example")
        self.assertEqual(entries["init"][0][1], stat.S_IFREG | 0o755)
        self.assertEqual(entries["dev/console"][0][9:11], [5, 1])
        self.assertEqual(entries["home/lab"][0][2:4], [1000, 1000])
        self.assertNotIn("event.exe", entries)

    def test_unsafe_or_duplicate_name(self):
        a = Archive(io.BytesIO())
        a.add("init")
        for path in ("init", "/etc/passwd", "../host"):
            with self.assertRaises(ValueError):
                a.add(path)
