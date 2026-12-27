"""Exercise the actual ShellWiz supervisor, desktop and taskbar in one WHP VM."""
import argparse
from pathlib import Path
import struct
import time

from guest_shell import click, connect, preview, rgb, wait_frame


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    folder = parser.parse_args().out
    folder.mkdir(mode=0o700)

    def home(p):
        return (rgb(p, 635, 870)[2] > 200 and rgb(p, 645, 878)[1] > 155
                and rgb(p, 1050, 460)[2] > 160 and rgb(p, 810, 780)[2] > 70)

    with preview(session=True) as (sock, vm, totals):
        sock.settimeout(10)
        connect(sock)
        sock.sendall(struct.pack("!BBHi", 2, 0, 1, 0))
        wait_frame(sock, folder/"session.bgra", home)
        time.sleep(1)
        click(sock, 640, 875)
        wait_frame(sock, folder/"menu.bgra", lambda p: (
            rgb(p, 490, 400) == (25, 37, 50) and rgb(p, 810, 780) == (25, 37, 50)
            and rgb(p, 500, 800) == (17, 24, 33)))
        time.sleep(1)
        click(sock, 640, 875)
        wait_frame(sock, folder/"returned.bgra", home)
        if vm.poll() is not None or not all(totals):
            raise RuntimeError(f"VM stopped or no X11 traffic {vm.returncode}, {totals}")
        print("Session and Start open/close verified", totals)
    # This profile is a disposable desktop. Viewer disconnect ends the VM.


if __name__ == "__main__":
    main()
