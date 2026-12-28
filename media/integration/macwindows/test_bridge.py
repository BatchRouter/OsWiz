"""Private WZM1 bridge checks. No guest, provider, desktop or network required."""
import io
import os
import select
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch

import bridge


def key(pid=41, wid=1, seq=1, w=2, h=1):
    return bridge.HEADER.pack(b"WZM1", pid, wid, seq, -2, 1, w, h, 0, 0, w, h, 1) + b"bgra" * (w*h)


def close(seq=2):
    return bridge.HEADER.pack(b"WZM1", 41, 1, seq, 0, 0, 0, 0, 0, 0, 0, 0, 4)


class BridgeTests(unittest.TestCase):
    def test_windows_viewer_rejects_button_pipe(self):
        with patch.object(bridge.os, "name", "nt"), self.assertRaisesRegex(ValueError, "POSIX"):
            bridge.validate_buttons(3)

    @unittest.skipUnless(os.name == "posix", "Local write-only button pipe requires POSIX")
    def test_scoped_buttons(self):
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        self.addCleanup(os.close, write)
        with tempfile.TemporaryFile() as output:
            with self.assertRaises(ValueError):
                bridge.validate_buttons(output.fileno())
        with self.assertRaises(ValueError):
            bridge.validate_buttons(read)
        with self.assertRaises(ValueError):
            bridge.run(Path("unused.iso"), io.BytesIO(), check=True, buttons=write)
        link, peer = socket.socketpair()
        with link, peer:
            peer.settimeout(2)
            session = Mock()

            def wait(ready, timeout):
                data = peer.recv(len(key()))
                self.assertEqual(data, b"WZB1" + key()[4:])
                for fields in [(0, 1, 1, 1, 0), (41, 2, 1, 1, 0), (41, 1, 2, 1, 0),
                               (41, 1, 1, 2, 0), (41, 1, 1, 1, 1)]:
                    peer.sendall(bridge.BUTTON.pack(b"WZB1", *fields))
                packet = bridge.BUTTON.pack(b"WZB1", 41, 1, 1, 1, 0)
                peer.sendall(packet[:3])
                peer.sendall(packet[3:])
                self.assertTrue(select.select([read], [], [], 2)[0])
                self.assertEqual(os.read(read, 100), packet)

            session.wait.side_effect = wait
            bridge.stream(session, link, io.BytesIO(key()), False, None, buttons=write)

    def test_bad_streams(self):
        first = key()
        for data in (b"", b"RFB 003.889\n" + bytes(40), first[:34], first[:-1], key(pid=0),
                     key(wid=0), key(seq=2), key(w=2049), first + key(pid=42, seq=2),
                     first + close() + key(seq=3), close(1), first + close(3),
                     b"".join(key(wid=i, seq=i) for i in range(1, 6))):
            with self.subTest(length=len(data)):
                with self.assertRaises(ValueError):
                    list(bridge.records(io.BytesIO(data)))

    def test_check_is_fixture_only(self):
        with self.assertRaisesRegex(ValueError, "fixture"):
            bridge.fixture(io.BytesIO(key() + close()))
        with self.assertRaisesRegex(ValueError, "Screenshots"):
            bridge.run(Path("unused.iso"), io.BytesIO(), evidence=Path("unused"))

    def test_fixture(self):
        parts = []

        def append(wid, op, box=(0,)*4, damage=(0,)*4, bgra=""):
            if op == 1:
                damage = (0, 0, *box[2:])
            parts.append(bridge.HEADER.pack(b"WZM1", 2145, wid, len(parts)+1, *box, *damage, op)
                         + bytes.fromhex(bgra) * damage[2] * damage[3])

        a = (50, 80, 320, 176)
        append(101, 1, a, bgra="af6928ff")
        append(202, 1, (430, 100, 240, 160), bgra="779617ff")
        append(101, 2, a, (20, 40, 90, 40), "38ceffff")
        append(202, 3, (422, 340, 240, 160))
        append(202, 1, (422, 340, 300, 180), bgra="8e508aff")
        append(101, 4)
        append(202, 4)
        source = bridge.fixture(io.BytesIO(b"".join(parts)))
        link = Mock()
        session = Mock()
        session.wait.side_effect = lambda ready, timeout: self.assertTrue(
            ready(list(bridge.records(io.BytesIO(b"".join(parts))))[link.sendall.call_count-1][1] + "\n"))
        with patch.object(bridge, "settle") as settle:
            bridge.stream(session, link, source, True, None)
            self.assertEqual([call.args[1] for call in settle.call_args_list], [2, 3, 5, 6, 7])
        self.assertEqual([call.args[0] for call in link.sendall.call_args_list], parts)

    def test_display_colors(self):
        header = b"P6\n1152 720\n255\n"
        pixels = bytes.fromhex("2869af") * 3000 + bytes.fromhex("ffce38") * 3000
        frame = header + pixels.ljust(1152*720*3, b"\x00")
        self.assertEqual(bridge.colors(frame), (True, False, True, False))
        with self.assertRaises(ValueError):
            bridge.colors(frame[:-1])

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Private Unix sockets required")
    def test_private_transfer_and_ack(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp, socket.socket(socket.AF_UNIX) as server:
            port = Path(tmp) / "macos"
            server.bind(str(port))
            bridge.private(port)
            server.listen()
            with socket.socket(socket.AF_UNIX) as link:
                link.connect(str(port))
                with server.accept()[0] as peer:
                    peer.settimeout(1)
                    session = Mock()
                    acks = iter([
                        "KWL_MAC_WINDOW pid=41 id=1 seq=1 op=1 x=-2 y=1 width=2 height=1",
                        "KWL_MAC_WINDOW pid=41 id=1 seq=2 op=4 x=0 y=0 width=0 height=0",
                    ])

                    def wait(ready, timeout):
                        marker = next(acks)
                        self.assertFalse(ready(marker + "0\n"))
                        self.assertTrue(ready(marker + "\r\n"))

                    session.wait.side_effect = wait
                    data = key() + close()
                    bridge.stream(session, link, io.BytesIO(data), False, None)
                    self.assertEqual(session.wait.call_count, 2)
                    link.shutdown(socket.SHUT_WR)
                    with peer.makefile("rb") as reader:
                        self.assertEqual(reader.read(), data)

    def test_viewer_failure(self):
        session = Mock()
        session.wait.side_effect = lambda ready, timeout: ready("KWL_MAC_VIEWER_FAILED\n")
        with self.assertRaisesRegex(RuntimeError, "viewer"):
            bridge.wait_for(session, "KWL_MAC_VIEWER_WZM1", 1)


if __name__ == "__main__":
    unittest.main()
