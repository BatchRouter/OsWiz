"""Offer one view-only WZM1 pipe to a reader in the same Mac account."""
import argparse
import os
from pathlib import Path
import re
import secrets
import select
import socket
import stat
import sys
import time

READY = b"OSWIZ-WZM1/1\n"
WAIT = 1200
IDLE = 180


def endpoint(session):
    if not re.fullmatch(r"[a-f0-9]{32}", session):
        raise ValueError("Expected the 32-character session ID from the Mac.")
    return Path("/tmp") / ("oswiz-wzm-" + session) / "view"


def private(path):
    folder, node = path.parent.lstat(), path.lstat()
    if (not stat.S_ISDIR(folder.st_mode) or not stat.S_ISSOCK(node.st_mode)
            or folder.st_uid != os.getuid() or node.st_uid != os.getuid()
            or folder.st_mode & 0o077 or node.st_mode & 0o077):
        raise ValueError("Expected this user's private window socket.")


def send_frames(source, peer, prefix=b""):
    """Keep feedback out of the VM. Even a single reverse byte ends the offer."""
    peer.settimeout(30)
    started = False
    deadline = time.monotonic() + WAIT
    while True:
        ready, _, _ = select.select([source, peer], [], [], max(0, deadline - time.monotonic()))
        if not ready:
            raise TimeoutError("Timed out waiting for the Mac window provider.")
        if peer in ready:
            raise ConnectionError("Window reader disconnected or sent unexpected input.")
        data = os.read(source, 65536)
        if not data:
            if not started:
                raise ValueError("The Mac host ended without publishing a window.")
            return
        if not started:
            prefix += data
            if len(prefix) < 4:
                continue
            if not prefix.startswith(b"WZM1"):
                raise ValueError("Expected view-only WZM1 on descriptor 4.")
            data, prefix, started = prefix, b"", True
        peer.sendall(data)
        deadline = time.monotonic() + IDLE


def offer(source):
    if not stat.S_ISFIFO(os.fstat(source).st_mode):
        raise ValueError("Pipe the Mac launcher's window output into offer.")
    session = secrets.token_hex(16)
    path = endpoint(session)
    path.parent.mkdir(mode=0o700)
    try:
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(path))
            path.chmod(0o600)
            private(path)
            server.listen(1)
            print(f"Window session ID: {session}", file=sys.stderr, flush=True)
            deadline = time.monotonic() + WAIT
            # Notice a failed launcher even when no reader has connected.
            prefix = b""
            while True:
                watched = [server] if prefix else [server, source]
                ready, _, _ = select.select(watched, [], [], max(0, deadline - time.monotonic()))
                if not ready:
                    raise TimeoutError("No window reader connected within 20 minutes.")
                if server in ready:
                    peer, _ = server.accept()
                    break
                prefix = os.read(source, 1)
                if not prefix:
                    raise ValueError("The Mac launcher closed its window pipe.")
        with peer:
            path.unlink()
            print("Reader attached. Wait for the desktop viewer before sharing.", file=sys.stderr, flush=True)
            send_frames(source, peer, prefix)
    finally:
        path.unlink(missing_ok=True)
        path.parent.rmdir()


def read_session(session, output):
    mode = os.fstat(output).st_mode
    if not (stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):
        raise ValueError("Read requires a binary pipe or SSH channel.")
    path = endpoint(session)
    try:
        private(path)
    except FileNotFoundError as exc:
        raise ValueError("Window offer expired, already claimed or unavailable in this account.") from exc
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(10)
        peer.connect(str(path))
        poll = select.poll()
        poll.register(output, 0)  # Report hangup or error even while the provider is idle.
        poll.register(peer, select.POLLIN)
        pending = READY
        received = False
        while True:
            while pending:
                n = os.write(output, pending)
                if not n:
                    raise ConnectionError("Window reader closed.")
                pending = pending[n:]
            ready = dict(poll.poll((IDLE if received else WAIT) * 1000))
            if not ready:
                raise TimeoutError("Window source timed out.")
            if output in ready:
                raise ConnectionError("Window reader closed.")
            pending = peer.recv(65536)
            if not pending:
                if not received:
                    raise ValueError("Window offer ended without frames.")
                return
            received = True


def read_request(source, output):
    line = source.readline(34)
    if not line.endswith(b"\n"):
        raise ValueError("Incomplete session ID.")
    read_session(line[:-1].decode("ascii"), output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("offer", "read"))
    args = parser.parse_args()
    if sys.platform != "darwin" or os.geteuid() == 0:
        parser.error("Use a regular account on the companion Mac.")
    os.umask(0o077)
    try:
        if args.action == "offer":
            offer(0)
        else:
            read_request(sys.stdin.buffer, 1)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
