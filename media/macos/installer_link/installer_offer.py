"""Offer the Mac host's descriptor 3 to one same-user SSH reader."""
import argparse
import os
from pathlib import Path
import re
import secrets
import select
import socket
import stat
import sys

READY = b"OSWIZ-RESTORE/1\n"


def endpoint(session):
    if not re.fullmatch("[0-9a-f]{32}", session):
        raise ValueError("Expected a one-use 32-character installer session ID.")
    return Path("/tmp") / ("oswiz-install-" + session) / "preview"


def check(path):
    for item, expected in ((path.parent, stat.S_ISDIR), (path, stat.S_ISSOCK)):
        info = item.lstat()
        if not expected(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Expected a private installer socket owned by this account.")


def offer(source):
    if not stat.S_ISFIFO(os.fstat(source).st_mode):
        raise ValueError("Pipe the launcher's descriptor 3 to offer.")
    session = secrets.token_hex(16)
    path = endpoint(session)
    path.parent.mkdir(mode=0o700)
    try:
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(path))
            path.chmod(0o600)
            check(path)
            server.listen(1)
            print(f"Installer session ID: {session}", file=sys.stderr, flush=True)
            # Connect before the operator confirms INSTALL. Avoid allowing an
            # unread screenshot to block the Mac's two-second feed deadline.
            ready, _, _ = select.select([server, source], [], [], 1200)
            if server not in ready:
                raise ValueError("Offer expired or launcher wrote/closed before reader attached.")
            peer, _ = server.accept()
        with peer:
            path.unlink()
            peer.settimeout(15)
            peer.sendall(READY)
            while True:
                ready, _, _ = select.select([peer, source], [], [])
                if peer in ready:
                    raise ConnectionError("Installer reader closed or sent unexpected input.")
                block = os.read(source, 65536)
                if not block:
                    return
                peer.sendall(block)
    finally:
        path.unlink(missing_ok=True)
        path.parent.rmdir()


def read_session(request, output):
    mode = os.fstat(output).st_mode
    if not (stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):
        raise ValueError("Expected an SSH output channel.")
    line = request.readline(34)
    if not line.endswith(b"\n"):
        raise ValueError("Expected one installer session ID.")
    path = endpoint(line[:-1].decode("ascii"))
    check(path)
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(10)
        peer.connect(str(path))
        # Import, signature checks and operator prompts can be silent for
        # minutes. Watch for SSH hangup even when no events are arriving.
        watch = select.poll()
        watch.register(output, 0)
        watch.register(peer, select.POLLIN)
        while True:
            if output in dict(watch.poll()):
                raise ConnectionError("SSH channel closed.")
            block = peer.recv(65536)
            if not block:
                return
            while block:
                count = os.write(output, block)
                if not count:
                    raise ConnectionError("SSH channel closed.")
                block = block[count:]


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("offer", "read"))
    args = parser.parse_args()
    if sys.platform != "darwin" or os.geteuid() == 0:
        parser.error("Use a regular account on the companion Mac.")
    os.umask(0o077)
    try:
        if args.action == "offer":
            offer(0)
        else:
            read_session(sys.stdin.buffer, 1)
    except FileNotFoundError:
        parser.error("Installer offer unavailable, expired or already claimed.")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
