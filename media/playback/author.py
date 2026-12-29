"""Author a private diskless ShellWiz ISO for a measured Linux VLC session."""
import argparse
import hashlib
import io
from pathlib import Path
import re
import stat
import struct
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import direct


class Overlay:
    def append_to(self, guest):
        # Linux accepts concatenated archives. Keep the compressed application
        # bytes intact so the guest can verify the exact build before unpacking.
        n, r = struct.unpack_from("<II", guest, 8)
        if guest[:8] != b"OSWIZL2\x08" or n + r + 16 != len(guest):
            raise ValueError("Expected a KernelWiz handoff payload")
        stream = io.BytesIO()
        layer = direct.Archive(stream)
        self.files(layer)
        layer.add("TRAILER!!!", mode=0)
        pad = -r % 4
        size = pad + stream.tell()
        if len(guest) + size > 320 << 20:
            raise ValueError("Playback would exceed the KernelWiz handoff limit")
        return b"".join((guest[:12], struct.pack("<I", r + size), memoryview(guest)[16:],
                         bytes(pad), stream.getbuffer()))


class Sample(Overlay):
    def __init__(self, path, digest, clip, *, direct_video=False):
        if not all(re.fullmatch(r"[a-f0-9]{64}", s) for s in (digest, clip)):
            raise ValueError("Both input checksums are required")
        if not stat.S_ISREG(path.lstat().st_mode) or not 1 <= path.stat().st_size <= 120 << 20:
            raise ValueError("Expected a bounded local player package")
        with path.open("rb") as src:
            data = src.read((120 << 20) + 1)
        if not data.startswith(b"\x1f\x8b\x08") or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Unexpected Linux player package")
        self.package = data
        self.direct_video = direct_video
        self.digests = f"{digest} {clip}".encode("ascii")

    def session(self, script):
        marker = b"    echo OW_DIRECT_READY\n"
        if script.count(marker) != 1:
            raise ValueError("Missing or ambiguous desktop startup hook")
        launch = b"    /bin/sh /player.sh " + self.digests + b" || echo OW_VLC_ABORT\n"
        if self.direct_video:
            if script.count(b"xcompmgr -n &\ncompositor=$!\n") != 1:
                raise ValueError("Expected the dedicated desktop compositor")
            # Only the compositor started by this session is suspended for the
            # duration of this sample. Restore compositing even on player error.
            launch = (b'    kill "$compositor"\n    wait "$compositor" || true\n'
                      + launch + b"    xcompmgr -n &\n    compositor=$!\n")
        return script.replace(marker, marker + launch)

    def files(self, layer):
        layer.add("player.sh", (HERE / "guest.sh").read_bytes().replace(b"\r\n", b"\n"))
        layer.add("player.tar.gz", self.package)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("base", "kernelwiz", "ports", "linux-display", "player", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("base", "player", "clip"):
        parser.add_argument("--" + name + "-sha256", required=True)
    parser.add_argument("--direct-video", action="store_true",
                        help="Stop X compositing for the sample and restore it afterwards")
    args = parser.parse_args()
    sample = Sample(args.player, args.player_sha256, args.clip_sha256, direct_video=args.direct_video)
    digest = direct.assemble(args.base, args.base_sha256, args.kernelwiz.read_bytes(),
                             args.ports.read_bytes(), args.output,
                             linux_display=args.linux_display, playback=sample)
    print("OSWIZ_PLAYBACK_ISO", digest)


if __name__ == "__main__":
    main()
