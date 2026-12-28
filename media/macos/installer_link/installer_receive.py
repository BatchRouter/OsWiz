"""Pipe a companion Mac's approved installer preview to SetupWiz."""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys

if __package__:
    from .installer_offer import READY, endpoint
else:
    from installer_offer import READY, endpoint

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "windows"))
from setup_mac import PREFIX, read_record
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from macos import linked_viewer


def command(alias):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", alias):
        raise ValueError("Supply one trusted SSH host alias.")
    return ["ssh", "-T", "-x", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
            "-oVerifyHostKeyDNS=no", "-oUpdateHostKeys=no", "-oCheckHostIP=no",
            "-oClearAllForwardings=yes", "-oForwardAgent=no", "-oPermitLocalCommand=no",
            "-oControlPath=none", "-oControlMaster=no", "-oConnectTimeout=15",
            "-oServerAliveInterval=20", "-oServerAliveCountMax=3",
            alias, "python3 -IB .oswiz-installer-feed.py read"]


def transfer(source, output):
    if source.read(len(READY)) != READY:
        raise ValueError("Missing installer handshake. Check SSH, helper, session ID and shell banners.")
    print("Mac installer connected. Wait for SetupWiz before confirming INSTALL.", file=sys.stderr, flush=True)
    stage = None
    while item := read_record(source):
        kind, data = item
        if kind == b"M":
            stage = data["stage"]
            data = PREFIX + json.dumps(data).encode("ascii") + b"\n"
        elif stage != "installing":
            continue
        pending = memoryview(struct.pack("<cI", kind, len(data)) + data)
        while pending:
            count = os.write(output, pending)
            if not count:
                raise ConnectionError("SetupWiz pipe closed.")
            pending = pending[count:]
    if stage is None or stage == "installing":
        raise ConnectionError("Mac feed ended before a restore result.")


def receive(alias, session, output):
    endpoint(session)
    if not stat.S_ISFIFO(os.fstat(output).st_mode):
        raise ValueError("Pipe stdout directly to the launcher's --mac-feed.")
    with subprocess.Popen(command(alias), stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        linked_viewer.forward(child, session, output, transfer)


def start_viewer(argv, alias, session):
    """Bridge a reviewed Mac offer into one explicitly launched SetupWiz VM."""
    endpoint(session)
    if "--mac-feed" not in argv:
        raise ValueError("This launcher does not accept a Mac installer preview.")
    return linked_viewer.start(argv, command(alias), session, transfer)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("alias")
    parser.add_argument("session")
    args = parser.parse_args()
    try:
        receive(args.alias, args.session, 1)
    except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
