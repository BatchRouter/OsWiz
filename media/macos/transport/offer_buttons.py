"""Offer selected Mac windows and opt-in button presses over fresh private pipes."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent


def command(args):
    if not args.path.is_absolute():
        raise ValueError("Supply an absolute path.")
    if args.mode == "host":
        return ["/bin/bash", str(HERE.parent / "host" / "launch.sh"), "boot",
                str(args.path), "--app-buttons"]
    if args.path.name != "oswiz-windows" or not args.path.is_file() or not os.access(args.path, os.X_OK):
        raise ValueError("Select the executable oswiz-windows provider.")
    ids = args.ids.split(",")

    def number(value, limit):
        return re.fullmatch(r"[1-9][0-9]{0,9}", value) and int(value) <= limit

    if (len(args.bundle) > 255 or not re.fullmatch(r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+", args.bundle)
            or not number(args.pid, 2**31 - 1) or not number(args.samples, 300)
            or not 1 <= len(ids) <= 4 or len(set(ids)) != len(ids)
            or not all(number(value, 2**32 - 1) for value in ids)):
        raise ValueError("Expected a bundle ID, positive PID, 1–4 distinct window IDs and 1–300 samples.")
    return [str(args.path), "capture-buttons", args.bundle, args.pid, args.ids, args.samples]


def start(argv, inputs):
    # Each child inherits only its two pipe ends. Remap in the child so the
    # parent's standard streams and any existing descriptors remain untouched.
    actions = [(os.POSIX_SPAWN_DUP2, src, dst) for src, dst in inputs]
    return os.posix_spawn(argv[0], argv, os.environ, file_actions=actions)


def wait(pid):
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


def run(provider, host):
    helper = HERE / "buttons.py"
    if not helper.is_file():
        raise ValueError("Missing the adjacent buttons.py helper.")
    offer = [sys.executable, "-IB", str(helper), "offer"]
    with ExitStack() as cleanup:
        def pipe():
            ends = os.pipe()
            for fd in ends:
                cleanup.callback(os.close, fd)
            result = []
            # Keep source fds above all dup2 targets, even if stdin was closed.
            # Both pipe and dup create non-inheritable fds.
            for fd in ends:
                while fd <= 5:
                    fd = os.dup(fd)
                    cleanup.callback(os.close, fd)
                result.append(fd)
            return result

        frames, write_frames = pipe()
        read_buttons, buttons = pipe()
        transport = start(offer, [(frames, 0), (buttons, 3)])
        try:
            app = start(provider, [(write_frames, 4), (read_buttons, 5)] if host else
                        [(read_buttons, 0), (write_frames, 1)])
        except OSError:
            cleanup.close()
            wait(transport)
            raise
    # The offer detects EOF on provider failure, including before a reader joins.
    # Its lifetime never controls the VM. Leave launch.sh to supervise shutdown.
    status = wait(transport)
    if host:
        print("Button offer ended. Shut down the Mac guest normally if still running.", file=sys.stderr)
    elif status:
        print("Button offer failed. Cancel any pending sharing prompt.", file=sys.stderr)
    provider_status = wait(app)
    return int(bool(status or provider_status))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(dest="mode", required=True)
    direct = modes.add_parser("direct", help="Run the provider in this graphical Mac session")
    direct.add_argument("path", type=Path, metavar="PROVIDER")
    for name in ("bundle", "pid", "ids", "samples"):
        direct.add_argument(name)
    modes.add_parser("host", help="Boot an existing Apple silicon VM").add_argument(
        "path", type=Path, metavar="VM")
    args = parser.parse_args(argv)
    if sys.platform != "darwin" or os.geteuid() == 0:
        parser.error("Use a regular macOS account.")
    try:
        return run(command(args), args.mode == "host")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
