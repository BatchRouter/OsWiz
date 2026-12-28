"""Opt-in Mac button sessions. The Windows launcher owns the SSH child and VM."""
from contextlib import contextmanager
import os
import stat
import subprocess
import sys
import threading

from . import buttons, receive
from .. import linked_viewer

PREFIX = b"OSWIZ-BUTTON-OFFER-1\n"
MAX_REQUEST = len(PREFIX) + 128 + 1 + 32 + 1
HANDSHAKE_TIMEOUT = 35


def command(alias):
    # Reuse the one-alias policy and fixed, noninteractive SSH options.
    return [*receive.command(alias)[:-1], "python3 -IB .oswiz-window-buttons.py read"]


def check_runtime():
    if os.name == "nt" and sys.version_info < (3, 12):
        raise ValueError("Mac buttons require Python 3.12 or later on Windows. Viewing remains available.")


def start_viewer(argv, alias, session):
    """Send only a fixed-size-limited launch request down a new private stdin pipe."""
    check_runtime()
    if (argv.count("--mac-apps") != 1 or argv.count("--inside-oswiz") != 1
            or any(flag in argv for flag in ("--mac-console", "--mac-buttons", "--mac-feed"))):
        raise ValueError("Select an app session inside ShellWiz to enable Mac buttons.")
    command(alias)
    buttons.endpoint(session)
    request = PREFIX + alias.encode("ascii") + b"\n" + session.encode("ascii") + b"\n"
    child = subprocess.Popen([*argv, "--mac-buttons"], stdin=subprocess.PIPE)
    # The viewer waits for the entire request and EOF before attempting SSH.
    with child.stdin:
        child.stdin.write(request)
    return child


def read_request(source):
    check_runtime()
    if not stat.S_ISFIFO(os.fstat(source.fileno()).st_mode):
        raise ValueError("Mac button setup requires a private launcher pipe.")
    packet = source.read(MAX_REQUEST + 1)
    if not packet.startswith(PREFIX) or len(packet) > MAX_REQUEST:
        raise ValueError("Expected the one-use Mac button offer from the launcher.")
    fields = packet[len(PREFIX):].split(b"\n")
    if len(fields) != 3 or fields[-1]:
        raise ValueError("Incomplete Mac button offer.")
    try:
        alias, session = [item.decode("ascii") for item in fields[:2]]
    except UnicodeError:
        raise ValueError("Invalid Mac button offer.") from None
    buttons.endpoint(session)
    return command(alias), session


def handshake(child, session):
    child.stdin.write(session.encode("ascii") + b"\n")
    child.stdin.flush()
    result = []

    def read():
        try:
            result.append(child.stdout.read(len(buttons.READY)))
        except OSError:
            pass

    # A remote shell banner, old view-only helper or silent SSH process
    # must never receive guest input. Keep any buffered frame bytes intact.
    worker = threading.Thread(target=read, name="Mac button handshake", daemon=True)
    worker.start()
    worker.join(HANDSHAKE_TIMEOUT)
    if worker.is_alive():
        linked_viewer.stop(child)
        worker.join(2)
        raise TimeoutError("Timed out connecting to the Mac button offer.")
    if result != [buttons.READY]:
        raise ValueError("Check the verified Mac alias, button helper and fresh button session ID.")


@contextmanager
def attach(source):
    sender, session = read_request(source)
    with subprocess.Popen(sender, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as ssh:
        try:
            handshake(ssh, session)
            print("Mac button feed connected. Wait for the ShellWiz viewer before approving.", flush=True)
            yield ssh.stdout, ssh.stdin
        finally:
            # Close the remote session even if no frames were approved, or the
            # desktop closed while the viewer was blocked in a pipe read.
            linked_viewer.stop(ssh)
