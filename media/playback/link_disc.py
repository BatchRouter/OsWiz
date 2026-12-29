"""Build the standalone ShellWiz side of a Windows video preview."""
import argparse
from pathlib import Path
import stat
import struct
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import author
import direct


class Viewer(author.Overlay):
    def __init__(self, viewer, header):
        self.viewer = self.elf(viewer, 2)
        self.header = self.elf(header, 48)
        if b"OW_VIDEO_SURFACE_FIRST" not in self.viewer or b"wiz_header_draw" not in self.header:
            raise ValueError("Expected the dedicated viewer and shared Wiz header library")

    @staticmethod
    def elf(path, mib):
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or not 64 <= info.st_size <= mib << 20:
            raise ValueError("Expected a bounded local ELF build")
        with path.open("rb") as f:
            data = f.read(info.st_size + 1)
        if (len(data) != info.st_size or data[:7] != b"\x7fELF\x02\x01\x01" or
                struct.unpack_from("<HH", data, 16) not in ((2, 62), (3, 62))):
            raise ValueError("Expected an x64 Linux build")
        return data

    def files(self, layer):
        layer.add("usr/local/bin/wiz-video", self.viewer, mode=stat.S_IFREG | 0o755)
        layer.add("usr/local/lib/libwiz_header.so", self.header)

    def session(self, script):
        marker = b"    echo OW_DIRECT_READY\n"
        if script.count(marker) != 1:
            raise ValueError("Expected one desktop startup hook")
        return script.replace(marker, marker + b"""\
    [ "$vga" = 1 ] && [ -c /dev/vport0p5 ] && [ ! -e /dev/vda ] || exit 1
    /usr/local/bin/wiz-ports video >/dev/console 2>&1 &
    video_port=$!
    for i in $(seq 1 100); do
        [ ! -S /run/wiz/video.sock ] || break
        kill -0 "$video_port"
        sleep .05
    done
    [ -S /run/wiz/video.sock ] || exit 1
    echo OW_VIDEO_CLIENT_READY
    LD_LIBRARY_PATH=/usr/local/lib /usr/local/bin/wiz-video || echo OW_VIDEO_VIEW_FAILED
    echo OW_VIDEO_VIEW_EXIT
""")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("base", "kernelwiz", "ports", "linux-display", "viewer", "header", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--base-sha256", required=True)
    args = parser.parse_args()
    digest = direct.assemble(args.base, args.base_sha256, args.kernelwiz.read_bytes(),
                             args.ports.read_bytes(), args.output,
                             linux_display=args.linux_display, playback=Viewer(args.viewer, args.header))
    print("OSWIZ_LINK_ISO", digest)
