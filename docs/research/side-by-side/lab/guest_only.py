"""Reference arm. Same guest, menu coordinates, click timing and image checks as coexist.py."""
import argparse
import json
from pathlib import Path
import struct
import time

from coexist import click, connect, preview, rgb, wait_frame


def measure(folder):
    folder.mkdir(mode=0o700)
    points = []
    with preview(session=True) as (sock, guest, totals):
        sock.settimeout(10)
        connect(sock)
        sock.sendall(struct.pack("!BBHi", 2, 0, 1, 0))

        def home(p):
            return (rgb(p, 635, 870)[2] > 200 and rgb(p, 645, 878)[1] > 155
                    and rgb(p, 1050, 460)[2] > 160 and rgb(p, 810, 780)[2] > 70)

        def menu(p):
            return (rgb(p, 490, 400) == (25, 37, 50)
                    and rgb(p, 810, 780) == (25, 37, 50)
                    and rgb(p, 500, 800) == (17, 24, 33))

        wait_frame(sock, folder / "initial.bgra", home)
        # Allow the desktop to settle. Combined runs instead start the GLX and
        # D3D11 controls here, so absolute times between arms cannot be paired.
        time.sleep(2)
        start = time.monotonic()
        for i in range(2):
            for label, predicate in (("open", menu), ("closed", home)):
                time.sleep(.8)
                click(sock, 640, 875)
                wait_frame(sock, folder / f"{label}-{i}.bgra", predicate)
                if guest.poll() is not None or not all(totals):
                    raise RuntimeError("VM stopped or no X11 exchange")
                points.append(dict(phase=f"{label}-{i}", elapsed_s=round(time.monotonic()-start, 3),
                                   x11_bytes=list(totals)))
    return dict(guest="WHP / KernelWiz / ShellWiz / CPU Softpipe / external X11", samples=points)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    opt = parser.parse_args()
    response = measure(opt.out)
    (opt.out / "guest.json").write_text(json.dumps(response, indent=2) + "\n")
    print("GUEST PASS", response["samples"][-1])
