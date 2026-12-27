"""Send absolute RFB packets to a fresh ShellWiz session and check its actual pointer."""
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import time


def wait_for(process, path, lines):
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if path.is_file():
            records = path.read_text().splitlines()
            if len(records) >= lines:
                return records[lines - 1]
        if process.poll() is not None:
            raise RuntimeError(f"Display exited before {path.name} line {lines}")
        time.sleep(0.05)
    raise TimeoutError(path.name)


def connect(sock):
    def read(count):
        data = sock.recv(count, socket.MSG_WAITALL)
        if len(data) != count:
            raise EOFError("Short RFB response")
        return data

    version = read(12)
    assert version == b"RFB 003.008\n"
    sock.sendall(version)
    assert 1 in read(read(1)[0])
    sock.sendall(b"\x01")
    assert read(4) == bytes(4)
    sock.sendall(b"\x01")
    width, height, size = struct.unpack("!HH16xI", read(24))
    assert (width, height) == (1440, 900) and size <= 4096
    read(size)


def main():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(dir=Path(os.environ["LAB"]) / "real") as run:
        folder = Path(run)
        with subprocess.Popen(
            ["bash", "scripts/real-display.sh", root / "scripts/real-session.sh", "pointer-check"],
            cwd=root, env=dict(os.environ, REAL_RUN=run),
        ) as process:
            try:
                wait_for(process, folder / "wanted", 1)
                with socket.socket(socket.AF_UNIX) as sock:
                    sock.settimeout(5)
                    sock.connect(str(folder / "display.sock"))
                    connect(sock)
                    for i in range(1, 8):
                        position = wait_for(process, folder / "wanted", i)
                        x, y = map(int, position.split(":"))
                        sock.sendall(struct.pack("!BBHH", 5, 0, x, y))
                        observed = wait_for(process, folder / "received", i)
                        assert observed == f"X={x} Y={y}", (position, observed)
                        print("RFB", position, "X11", observed)
                assert process.wait(timeout=10) == 0
            finally:
                if process.poll() is None:
                    process.terminate()


if __name__ == "__main__":
    main()
