"""Send a limited number of display frames from a private Linux QEMU lab to a pipe."""
import argparse
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import sys
import tempfile
import time


def message(reader):
    raw = reader.readline(65537)
    if not raw or len(raw) > 65536 or not raw.endswith(b"\n"):
        raise ValueError("Invalid or disconnected QEMU monitor")
    packet = json.loads(raw)
    if not isinstance(packet, dict):
        raise ValueError("Invalid monitor reply")
    return packet


def exchange(stream, reader, request):
    stream.sendall(json.dumps(request).encode("ascii") + b"\r\n")
    for _ in range(128):
        packet = message(reader)
        if "event" in packet:
            continue
        if packet.get("id") != request["id"] or packet.get("return") != {} or "error" in packet:
            raise ValueError("Monitor refused or mismatched " + request["execute"])
        return
    raise ValueError("No matching monitor reply")


def ppm(path):
    # QEMU writes this file in a new private directory on the same host.
    with open(path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as src:
        info = os.fstat(src.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError("Unexpected screenshot file")
        header = src.read(3) + src.readline(12) + src.read(4)
        match = re.fullmatch(rb"P6\n([1-9]\d{0,3}) ([1-9]\d{0,3})\n255\n", header)
        if not match:
            raise ValueError("QEMU did not supply a P6 display")
        w, h = map(int, match.groups())
        size = 3 * w * h
        if w > 4096 or h > 3072 or info.st_size != len(header) + size:
            raise ValueError("Unsupported screenshot size")
        pixels = src.read(size)
        if len(pixels) != size:
            raise ValueError("Truncated screenshot")
    return header + pixels


def send(path, output, frames, interval):
    if sys.platform != "linux" or os.getuid() == 0:
        raise ValueError("Run as the regular Linux user who owns the test VM")
    if not stat.S_ISFIFO(os.fstat(output.fileno()).st_mode):
        raise ValueError("Use a private binary output pipe")
    if not 1 <= frames <= 1200 or not 1 <= interval <= 30:
        raise ValueError("Use 1 to 1200 frames and 1 to 30 seconds between captures")
    parent = path.parent.stat()
    endpoint = path.lstat()
    if (parent.st_uid != os.getuid() or parent.st_mode & 0o077
            or not stat.S_ISSOCK(endpoint.st_mode) or endpoint.st_uid != os.getuid()):
        raise ValueError("Use a dedicated monitor socket in your private directory")
    with socket.socket(socket.AF_UNIX) as stream:
        stream.settimeout(10)
        stream.connect(str(path))
        _, uid, _ = struct.unpack("3i", stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid():
            raise ValueError("Unexpected monitor owner")
        with stream.makefile("rb") as reader, tempfile.TemporaryDirectory(dir="/dev/shm") as folder:
            if not isinstance(message(reader).get("QMP"), dict):
                raise ValueError("Expected QEMU greeting")
            exchange(stream, reader, {"execute": "qmp_capabilities", "id": 0})
            image = Path(folder) / "screen.ppm"
            for seq in range(1, frames + 1):
                if seq > 1:
                    time.sleep(interval)
                exchange(stream, reader, {"execute": "screendump", "id": seq,
                                          "arguments": {"filename": str(image)}})
                data = ppm(image)
                image.unlink()
                output.write(data)
                output.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--socket", type=Path, required=True, help="Local dedicated QMP Unix socket")
    parser.add_argument("--frames", type=int, default=60)
    parser.add_argument("--interval", type=int, default=2, help="Seconds between completed captures")
    parser.add_argument("--share-display", required=True, action="store_true",
                        help="Allow the entire lab console to appear in the receiving window")
    args = parser.parse_args()
    try:
        send(args.socket, sys.stdout.buffer, args.frames, args.interval)
    except BrokenPipeError:
        # A closed viewer is normal. Do not retry a partial binary write on interpreter exit.
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
