"""Double-click the packaged X clients from a fresh ShellWiz session and verify guest input."""
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time

from session_pointer import connect, wait_for

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from whp import bridge


def click(sock, x, y, count=1):
    sock.sendall(struct.pack("!BBHH", 5, 0, x, y))
    time.sleep(.25)
    for _ in range(count):
        for state in (1, 0):
            sock.sendall(struct.pack("!BBHH", 5, state, x, y))
            time.sleep(.065)


def snapshot(sock, path):
    def read(n):
        data = bytearray()
        while len(data) < n:
            chunk = sock.recv(n - len(data))
            if not chunk:
                raise EOFError("Short RFB update")
            data.extend(chunk)
        return data

    time.sleep(.45)
    sock.sendall(struct.pack("!BBHHHH", 3, 0, 0, 0, 1440, 900))
    kind, count = struct.unpack("!BxH", read(4))
    assert kind == 0
    pixels = bytearray(1440 * 900 * 4)
    seen = 0
    for _ in range(count):
        x, y, w, h, encoding = struct.unpack("!HHHHi", read(12))
        assert not encoding and x + w <= 1440 and y + h <= 900
        raw = read(w*h*4)
        for row in range(h):
            start = ((y+row)*1440+x)*4
            pixels[start:start+w*4] = raw[row*w*4:(row+1)*w*4]
        seen += w*h
    assert seen == 1440*900
    path.write_bytes(pixels)
    return pixels


def pupil(frame):
    # The right iris is entirely visible, even with both windows open.
    points = []
    for y in range(294, 486, 2):
        for x in range(1122, 1314, 2):
            if (x - 1218) ** 2 + (y - 390) ** 2 > 96 ** 2:
                continue
            k = (y*1440+x)*4
            if max(frame[k:k+3]) < 24:
                points.append((x, y))
    if not 320 < len(points) < 490:
        raise RuntimeError(f"Unexpected pupil area {len(points)}")
    return tuple(round(sum(coords)/len(points)) for coords in zip(*points))


def window(run, expected):
    for _ in range(50):
        flag = run / "report"
        flag.touch()
        for _ in range(50):
            if not flag.exists():
                break
            time.sleep(.04)
        if expected in (run / "tree").read_text():
            return
        time.sleep(.1)
    raise RuntimeError(f"Missing X window {expected}")


def main():
    run = Path(os.environ["REAL_RUN"])
    run.mkdir(mode=0o700, exist_ok=False)
    os.environ["OSWIZ_ACCEL"] = "whp"
    accepted = []
    with bridge(run, accepted), subprocess.Popen(
            ["bash", "scripts/real-display.sh", ROOT / "scripts/real-session.sh", "guest-windows"],
            cwd=ROOT) as session:
        try:
            wait_for(session, run / "ready", 1)
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(8)
                sock.connect(str(run / "display.sock"))
                connect(sock)
                sock.sendall(struct.pack("!BBHi", 2, 0, 1, 0))
                click(sock, 489, 255, 2)
                window(run, '"xeyes" "XEyes"')
                click(sock, 489, 359, 2)
                window(run, '"xcalc" "XCalc"')
                window(run, '"xeyes" "XEyes"')
                # 7 + 3 = on the original XCalc TI keyboard.
                for xy in [(602, 536), (738, 596), (692, 595), (737, 625)]:
                    click(sock, *xy)
                coords = []
                for name, x, y in (("left", 60, 390), ("right", 1420, 390),
                                   ("up", 1210, 20), ("down", 1210, 850)):
                    click(sock, x, y, 0)
                    center = pupil(snapshot(sock, run / (name + ".bgra")))
                    print(name, "pointer", x, y, "pupil", *center)
                    coords.append(center)
                assert coords[1][0] > coords[0][0]+60 and coords[3][1] > coords[2][1]+60
                click(sock, 751, 239)
                click(sock, 1340, 239)
                for _ in range(100):
                    if len(accepted) == 2:
                        break
                    time.sleep(.1)
            if sorted(entry[0] for entry in accepted) != ["xcalc", "xeyes"]:
                raise RuntimeError(f"Missing successful guest exit {accepted}")
            print("WHP exits verified. Application, sent and received bytes", accepted)
            (run / "stop").touch()
            if session.wait(timeout=10) != 0:
                raise RuntimeError("Display did not exit cleanly")
        finally:
            if session.poll() is None:
                session.terminate()


if __name__ == "__main__":
    main()
