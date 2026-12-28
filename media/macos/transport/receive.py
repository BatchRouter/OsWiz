"""Read one approved WZM1 session over a preconfigured SSH host alias."""
import argparse
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

if __package__:
    from .handoff import READY, endpoint
else:
    from handoff import READY, endpoint

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from integration.macwindows.bridge import HEADER, records
from macos import linked_viewer


def command(alias):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", alias):
        raise ValueError("Provide one trusted SSH host alias, without options or user names.")
    # Only this constant command reaches the remote shell. The session ID is
    # delivered as stdin data. No terminal, forwarding or interactive prompts.
    return ["ssh", "-T", "-x", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
            "-oVerifyHostKeyDNS=no", "-oUpdateHostKeys=no", "-oCheckHostIP=no",
            "-oClearAllForwardings=yes", "-oForwardAgent=no", "-oPermitLocalCommand=no",
            "-oControlPath=none", "-oControlMaster=no", "-oConnectTimeout=15",
            "-oServerAliveInterval=20", "-oServerAliveCountMax=3",
            alias, "python3 -IB .oswiz-window-feed.py read"]


def transfer(source, output):
    if source.read(len(READY)) != READY:
        raise ValueError("Missing Mac handshake. Check SSH login, helper, session ID and shell banners.")
    print("Mac feed connected. Wait for the OsWiz viewer before sharing.", file=sys.stderr, flush=True)
    active = set()
    for data, _ in records(source):
        header = HEADER.unpack_from(data)
        if header[-1] == 4:
            active.remove(header[2])
        else:
            active.add(header[2])
        remaining = memoryview(data)
        while remaining:
            n = os.write(output, remaining)
            if not n:
                raise ConnectionError("The OsWiz viewer stopped receiving data.")
            remaining = remaining[n:]
    if active:
        raise ConnectionError("Mac feed disconnected before all windows closed.")


def receive(alias, session, output):
    endpoint(session)
    if not stat.S_ISFIFO(os.fstat(output).st_mode):
        raise ValueError("Pipe stdout directly into the OsWiz launcher's binary stdin.")
    with subprocess.Popen(command(alias), stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        linked_viewer.forward(child, session, output, transfer)


def start_viewer(argv, alias, session):
    """Show only approved app windows from a Mac already running its guest."""
    endpoint(session)
    if "--mac-apps" not in argv or "--inside-oswiz" not in argv or "--mac-buttons" in argv:
        raise ValueError("Choose the ShellWiz app session to view Mac apps.")
    return linked_viewer.start(argv, command(alias), session, transfer)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("alias", help="Preconfigured Mac SSH alias with a verified host key")
    parser.add_argument("session", help="One-use session ID printed by offer")
    args = parser.parse_args()
    try:
        receive(args.alias, args.session, 1)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
