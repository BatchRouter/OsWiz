"""Synthetic tests for the standalone VLC proof discs. No VM or download."""
import gzip
import hashlib
import io
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from playback import author, player


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.package = gzip.compress(b"tiny fixture")
        self.pin = sha(self.package)
        self.path = self.root / "player.tar.gz"
        self.path.write_bytes(self.package)

    def test_checked_overlay_and_alignment(self):
        sample = author.Sample(self.path, self.pin, "b" * 64)
        self.path.write_bytes(b"changed")
        session = sample.session(b"begin\n    echo OW_DIRECT_READY\nend\n")
        self.assertIn(b"/player.sh " + self.pin.encode() + b" " + b"b" * 64, session)
        for r in range(110, 114):
            source = b"OSWIZL2\x08" + struct.pack("<II", 4097, r) + b"x" * (4097 + r)
            data = sample.append_to(source)
            self.assertEqual(struct.unpack_from("<II", data, 8), (4097, len(data) - 4113))
            self.assertEqual(data[16:len(source)], source[16:])
            self.assertEqual(data[len(source) + (-r % 4):][:6], b"070701")
            self.assertIn(b"player.tar.gz\0", data)
            self.assertIn(self.package, data)
            self.assertEqual(data.count(b"TRAILER!!!\0"), 1)

    def test_viewer_overlay_needs_both_linux_builds_and_single_hook(self):
        from playback import link_disc
        elf = bytearray(64)
        elf[:7] = b"\x7fELF\x02\x01\x01"
        struct.pack_into("<HH", elf, 16, 3, 62)
        lib = self.root / "lib.so"
        app = self.root / "viewer"
        lib.write_bytes(elf + b"wiz_header_draw")
        app.write_bytes(elf + b"OW_VIDEO_SURFACE_FIRST")
        view = link_disc.Viewer(app, lib)
        entry = b"    echo OW_DIRECT_READY\n"
        self.assertIn(b"wiz-ports video", view.session(entry))
        with self.assertRaises(ValueError):
            view.session(entry * 2)
        source = b"OSWIZL2\x08" + struct.pack("<II", 4096, 8) + b"x" * 4104
        self.assertIn(b"usr/local/bin/wiz-video\0", view.append_to(source))
        lib.write_bytes(elf)
        with self.assertRaises(ValueError):
            link_disc.Viewer(app, lib)

    def test_fragmented_motion_next_pause_close_and_eof(self):
        from playback import link

        class Peer:
            def __init__(self, source):
                self.data = io.BytesIO(source)
                self.out = bytearray()

            def recv_into(self, dst):
                return self.data.readinto(dst[:19])

            def sendall(self, data):
                self.out.extend(data)

        def segment(n, c):
            full, extra = divmod(n, 256)
            return (bytes([c] * 3 + [255]) * full +
                    (bytes([c] * 3 + [extra - 1]) if extra else b""))

        def frame(seq, x):
            black = 24 * 960 + x
            data = segment(black, 0) + segment(48, 255) + segment(960 * 540 - black - 48, 0)
            return struct.pack("<4sIHHI", b"WZVR", seq, 960, 540, len(data)) + data

        frames = frame(1, 0) + frame(2, 912)
        end = struct.pack("<4sIHH", b"WZVE", 3, 0, 0)
        provider, viewer = Peer(b"WVR1" + frames + end), Peer(b"NEXTPAUS")
        with patch("builtins.print"):
            self.assertEqual(link.exchange(provider, viewer), (2, 2, 1, False))
        self.assertEqual(provider.out, b"PLAYNEXTPAUS")
        self.assertEqual(viewer.out, frames + end)
        with patch("builtins.print"):
            self.assertEqual(link.exchange(Peer(b"WVR1" + frames), Peer(b"STOP")), (1, 1, 0, True))
            for bad, reply in ((end, b""), (frame(2, 0), b""), (frame(1, 0), b"EXEC"),
                               (struct.pack("<4sIHHI", b"WZVR", 1, 960, 540, 0xffffffff), b""),
                               (frame(1, 0)[:-1] + b"\0", b""), (frames[:8], b"")):
                with self.assertRaises((ValueError, EOFError)):
                    link.exchange(Peer(b"WVR1" + bad), Peer(reply))

    def test_reject_stale_pins_invalid_sessions_and_truncated_handoffs(self):
        for digest, clip in ((self.pin, "a" * 63 + ";"), ("0" * 64, self.pin)):
            with self.assertRaises(ValueError):
                author.Sample(self.path, digest, clip)
        sample = author.Sample(self.path, self.pin, self.pin)
        for script in (b"", b"    echo OW_DIRECT_READY\n" * 2):
            with self.assertRaises(ValueError):
                sample.session(script)
        with self.assertRaises(ValueError):
            sample.append_to(b"OSWIZL2\x08" + struct.pack("<II", 4096, 123))

    def test_restore_compositor_after_the_sample_even_with_a_failed_launch(self):
        sample = author.Sample(self.path, self.pin, self.pin, direct_video=True)
        marker = b"    echo OW_DIRECT_READY\n"
        with self.assertRaises(ValueError):
            sample.session(marker)
        script = sample.session(b"xcompmgr -n &\ncompositor=$!\n" + marker + b"    wait \"$shell\"\n")
        self.assertLess(script.index(b'kill "$compositor"'), script.index(b"/player.sh"))
        self.assertLess(script.index(b"OW_VLC_ABORT"), script.rindex(b"xcompmgr -n &"))
        self.assertLess(script.rindex(b"xcompmgr -n &"), script.index(b'wait "$shell"'))

    def test_only_module_names_and_known_signals_escape_logs(self):
        info = player.extract('private/path using video decoder module "avcodec"\n'
                              'using vout display module "xcb_x11"\nEOF reached')
        self.assertEqual(info["video_decoder"], ["avcodec"])
        self.assertEqual(info["vout_display"], ["xcb_x11"])
        self.assertNotIn("private", str(info))
        self.assertTrue(info["eof"])

    def test_only_playback_markers_reach_the_preview_console(self):
        from playback import preview, tiny
        path = self.root / "serial"
        line = "DONE decoded=3601 displayed=1767 lost=3 elapsed_ms=30565"
        path.write_text("firmware path\nOW_VLC_START\n" + line + "\nOW_VLC_OUTPUT wingdi\n"
                        "OW_VLC_MODE_OK\nOW_VLC_COMPLETE\nOW_VLC_BAD /path\n", encoding="ascii")
        self.assertEqual(preview.events(path), ["OW_VLC_START", line, "OW_VLC_MODE_OK", "OW_VLC_COMPLETE"])
        self.assertEqual(tiny.measurements(path), ["OW_VLC_START", line, "OW_VLC_OUTPUT wingdi",
                                                   "OW_VLC_MODE_OK", "OW_VLC_COMPLETE"])

    def test_linux_hardware_profile_has_only_a_read_only_optical_device(self):
        from playback import preview
        import json
        from types import SimpleNamespace
        cd = SimpleNamespace(path=self.root / "lab.iso", identity=SimpleNamespace(st_size=2048))
        cmd = preview.command("qemu", cd)
        self.assertNotIn("-drive", cmd)
        self.assertEqual(cmd[cmd.index("-nic") + 1], "none")
        self.assertEqual(cmd.count("-blockdev"), 1)
        node = json.loads(cmd[cmd.index("-blockdev") + 1])
        self.assertTrue(node["read-only"] and node["file"]["read-only"])
        self.assertEqual(node["size"], 2048)

    def test_windows_joliet_paths_and_exclusive_output(self):
        try:
            import pycdlib
        except ImportError:
            self.skipTest("pycdlib is needed to author a CD")
        from playback import windows_disc
        vlc, video, dest = (self.root / n for n in ("test.zip", "clip.mp4", "out.iso"))
        with zipfile.ZipFile(vlc, "w") as archive:
            archive.writestr(windows_disc.PREFIX + "vlc.exe", b"fixture")
            archive.writestr(windows_disc.PREFIX + "plugins/demo/name_with_case.dll", b"plugin")
        video.write_bytes(b"video")
        with patch.object(windows_disc, "VLC_SHA", sha(vlc.read_bytes())):
            with self.assertRaises(ValueError):
                windows_disc.build(vlc, video, "0" * 64, dest)
            digest = windows_disc.build(vlc, video, sha(b"video"), dest, fullscreen=True)
            with self.assertRaises(FileExistsError):
                windows_disc.build(vlc, video, sha(b"video"), dest)
        self.assertEqual(digest, sha(dest.read_bytes()))
        cd = pycdlib.PyCdlib()
        cd.open(str(dest))
        try:
            for path, data in [("plugins/demo/name_with_case.dll", b"plugin"), ("video.mp4", b"video"),
                               ("lua/intf/owprobe.lua", b"OSWIZ_VLC_RESULT"), ("run.cmd", b"--fullscreen")]:
                stream = io.BytesIO()
                cd.get_file_from_iso_fp(stream, joliet_path="/" + path)
                self.assertIn(data, stream.getvalue())
        finally:
            cd.close()
