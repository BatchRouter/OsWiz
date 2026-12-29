"""View a trusted QEMU Mac display as one read-only window in diskless ShellWiz."""
import argparse
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import threading

import whpx
from integration.macwindows import bridge
from setup_host import cable


def frames(source, *, width_limit=960, height_limit=576):
    """Read concatenated binary QEMU screendumps. No filename or input channel."""
    if (type(width_limit) is not int or not 1 <= width_limit <= 960
            or type(height_limit) is not int or not 1 <= height_limit <= 576):
        raise ValueError("Invalid framebuffer limits")
    while True:
        magic = source.read(3)
        if not magic:
            return
        if magic != b"P6\n":
            raise ValueError("Expected a QEMU P6 framebuffer")
        size = re.fullmatch(rb"([1-9]\d{0,3}) ([1-9]\d{0,3})\n", source.readline(12))
        if not size or source.read(4) != b"255\n":
            raise ValueError("Invalid framebuffer header")
        w, h = map(int, size.groups())
        if w > 4096 or h > 3072:
            raise ValueError("Framebuffer too large")
        # Integer subsampling keeps the whole screen visible below the panel.
        stride = max((w + width_limit - 1) // width_limit, (h + height_limit - 1) // height_limit)
        width, height = (w + stride - 1) // stride, (h + stride - 1) // stride
        pixels = bytearray(b"\0\0\0\xff" * (width * height))
        for y in range(h):
            row = source.read(3*w)
            if len(row) != 3*w:
                raise ValueError("Truncated framebuffer")
            if y % stride:
                continue
            p = (y // stride) * width * 4
            for channel in range(3):
                pixels[p+channel:p+width*4:4] = row[2-channel::stride*3]
        yield width, height, pixels


def records(source):
    """One local producer, one window. Suppress duplicate frames, resize via keyframe."""
    last = None
    sequence = 0
    for frame in frames(source):
        if frame == last:
            continue
        w, h, pixels = frame
        sequence += 1
        if sequence > 0xffffffff:
            raise ValueError("End of console sequence")
        last = frame
        yield bridge.HEADER.pack(b"WZM1", os.getpid(), 1, sequence,
                                 (1152-w)//2, (720-h)//2, w, h, 0, 0, w, h, 1) + pixels
    if not sequence:
        raise ValueError("No console frames")


def display(desktop, channel, source):
    import io
    # The bridge validates the full sequence and waits for each guest acknowledgement.
    class Reader:
        def __init__(self):
            self.iterator = records(source)
            self.buffer = io.BytesIO()

        def read(self, length):
            chunk = self.buffer.read(length)
            if chunk:
                return chunk
            self.buffer = io.BytesIO(next(self.iterator, b""))
            return self.buffer.read(length)

    bridge.stream(desktop, channel, Reader(), False, None)


def watch(desktop, channel, source):
    """A silent pipe must not hold the launcher open after the display closes."""
    errors = []
    private = os.fdopen(os.dup(source.fileno()), "rb")

    def forward():
        try:
            with private:
                display(desktop, channel, private)
        except Exception as error:
            errors.append(error)

    worker = threading.Thread(target=forward, name="QEMU console", daemon=True)
    worker.start()
    while worker.is_alive():
        if desktop.vm.poll() is not None:
            return
        worker.join(.25)
    if errors and desktop.vm.poll() is None:
        raise errors[0]


def run(iso, digest, source):
    if sys.platform != "win32" or not stat.S_ISFIFO(os.fstat(source.fileno()).st_mode):
        raise ValueError("Use a dedicated local binary pipe on Windows")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu:
        raise ValueError("Set QEMU to the Windows executable")
    with whpx.Disc(iso) as cd, tempfile.TemporaryDirectory(prefix="ow-mac-") as tmp:
        if cd.verify_image() != digest.lower() or cd.meta["profile"] != "ShellWiz":
            raise ValueError("Expected the pinned ShellWiz desktop image")
        folder = Path(tmp)
        port = Path("macos.sock")
        cmd = whpx.boot.machine(qemu, cd.path, mac_link=port, mac_apps=True)
        cmd[cmd.index("-serial") + 1] = "file:desktop.log"
        with whpx.process(cmd, folder, folder / "desktop.log", "desktop") as (desktop, timer):
            text = bridge.wait_for(desktop, "KWL_MAC_VIEWER_WZM1", 450)
            whpx.boot.verify(text.splitlines())
            bridge.wait_for(desktop, "KWL_CONSOLE_OPEN macos", 60)
            cd.unchanged()
            timer.cancel()
            with cable(folder / port) as channel:
                channel.settimeout(120)
                print("Select Use ShellWiz if SetupWiz is open. Mac console is view-only.", flush=True)
                watch(desktop, channel, source)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--iso-sha256", required=True)
    args = parser.parse_args()
    try:
        run(args.iso, args.iso_sha256, sys.stdin.buffer)
    except (OSError, EOFError, ValueError, RuntimeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
