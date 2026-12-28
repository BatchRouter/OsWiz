"""View selected Mac windows in a diskless ShellWiz desktop on Windows."""
import argparse
from contextlib import contextmanager, nullcontext
import io
import os
from pathlib import Path
import select
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading

import whpx
import setup_state
from integration.macwindows import bridge
from setup_host import cable

PORT = Path("macos.sock")


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--iso-sha256", required=True)
    parser.add_argument("--inside-oswiz", action="store_true", required=True)
    parser.add_argument("--mac-apps", action="store_true", required=True)
    parser.add_argument("--mac-buttons", action="store_true",
                        help="Use a separately approved button session (Windows Python 3.12+)")
    return parser.parse_args(argv)


def desktop_command(qemu, iso, display="gtk"):
    cmd = whpx.boot.machine(qemu, iso, mac_link=PORT, mac_apps=True)
    cmd[cmd.index("-serial") + 1] = "file:desktop.log"
    return [*cmd, "-display", display]


@contextmanager
def button_session(channel, buttons, *, desktop=None):
    """Keep the caller's dedicated pipe open. Never wait for a slow reader."""
    if buttons is None:
        yield None
        return
    if (isinstance(buttons, io.TextIOBase) or not buttons.writable() or buttons.readable()
            or not stat.S_ISFIFO(os.fstat(buttons.fileno()).st_mode)):
        raise ValueError("Buttons require a dedicated write-only binary pipe")
    if os.name == "nt" and sys.version_info < (3, 12):
        raise ValueError("Nonblocking Windows button pipes require Python 3.12 or later")
    fd = buttons.fileno()
    blocking = os.get_blocking(fd)
    stop = threading.Event()
    lock = threading.Lock()
    revisions = {}

    def update(header, sent=False):
        with lock:
            if header is None:
                stop.set()
                revisions.clear()
                return
            if stop.is_set():
                raise ConnectionError("Mac button session has ended")
            _, pid, wid, seq, _, _, width, height, *_, op = header
            if not sent or op == 4:
                revisions.pop((pid, wid), None)
            else:
                revisions[pid, wid] = (seq, width, height)

    def receive():
        pending = bytearray()
        try:
            while not stop.is_set():
                # The frame sender shares this socket. Leave its timeout and
                # write half alone, including when a partial packet stalls.
                if not select.select([channel], [], [], .1)[0]:
                    continue
                chunk = channel.recv(bridge.BUTTON.size - len(pending))
                if not chunk:
                    return
                pending.extend(chunk)
                if len(pending) < bridge.BUTTON.size:
                    continue
                magic, pid, wid, seq, x, y = bridge.BUTTON.unpack(pending)
                if magic != b"WZB1":
                    return
                with lock:
                    if stop.is_set() or (desktop is not None and desktop.vm.poll() is not None):
                        return
                    current = revisions.get((pid, wid))
                    if current and current[0] == seq and x < current[1] and y < current[2]:
                        del revisions[pid, wid]
                        # A short write or a broken/full pipe disables input.
                        # Never append another packet to a truncated one.
                        if os.write(fd, pending) != bridge.BUTTON.size:
                            return
                pending.clear()
        except (OSError, ValueError):
            return

    worker = threading.Thread(target=receive, name="Mac window buttons")
    if blocking:
        os.set_blocking(fd, False)
    try:
        worker.start()
        try:
            yield update
        finally:
            update(None)
            worker.join(.3)
            if worker.is_alive():
                try:
                    channel.shutdown(socket.SHUT_RD)
                except OSError:
                    pass
                worker.join(1)
                if worker.is_alive():
                    raise RuntimeError("Mac button reader did not stop")
    finally:
        if blocking:
            os.set_blocking(fd, True)


def display(desktop, channel, source, buttons=None):
    with button_session(channel, buttons, desktop=desktop) as update:
        forward_frames(desktop, channel, source, update)


def forward_frames(desktop, channel, source, update=None):
    """Run inside button_session when a supervisor owns the frame worker."""
    try:
        _display(desktop, channel, source, update)
    finally:
        if update is not None:
            update(None)


def _display(desktop, channel, source, update):
    # Validate even a direct pipe without receive.py. An EOF between complete
    # records is only a clean shutdown if every window was retired.
    active = set()
    for data, marker in bridge.records(source):
        header = bridge.HEADER.unpack_from(data)
        if header[-1] == 4:
            active.remove(header[2])
        else:
            active.add(header[2])
        if update is not None:
            update(header)
            if header[3] == 1:
                data = b"WZB1" + data[4:]
        channel.sendall(data)
        if update is not None and header[-1] != 4:
            update(header, sent=True)
        bridge.wait_for(desktop, marker, 120)
    if active:
        raise EOFError("Mac feed ended before all windows closed")


def watch(desktop, channel, source, buttons=None):
    # Own the socket reader here so even an idle frame pipe cannot keep it
    # alive after the user closes the desktop.
    with button_session(channel, buttons, desktop=desktop) as update:
        _watch(desktop, channel, source, update)


def _watch(desktop, channel, source, update):
    # A quiet provider must not keep the process alive after the user closes
    # the desktop. Keep the blocking read off the interpreter's stdin buffer.
    # The button handshake may already have buffered the initial frame.
    # Its owner stops SSH before closing stdout, releasing any blocked read.
    reader = (nullcontext(source) if update is not None
              else os.fdopen(os.dup(source.fileno()), "rb"))
    errors = []

    def forward():
        try:
            with reader as stream:
                forward_frames(desktop, channel, stream, update)
        except Exception as error:
            errors.append(error)

    worker = threading.Thread(target=forward, name="Mac app windows", daemon=True)
    worker.start()
    while worker.is_alive() and desktop.vm.poll() is None:
        worker.join(.25)
    status = desktop.vm.poll()
    if status:
        raise RuntimeError(f"ShellWiz desktop exited with status {status}")
    if status is None and errors:
        raise errors[0]


def run(args, source, buttons=None):
    if sys.platform != "win32" or not stat.S_ISFIFO(os.fstat(source.fileno()).st_mode):
        raise ValueError("Use a dedicated WZM1 binary pipe on Windows")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu:
        raise ValueError("Set QEMU to the Windows executable")
    with whpx.Disc(args.iso) as cd, tempfile.TemporaryDirectory(prefix="ow-mac-") as tmp:
        whpx.verified_desktop(cd, args)
        files = {"boot/kernel.bin", "boot/guest.bin", "boot/grub/grub.cfg"}
        if (cd.meta["profile"] != "ShellWiz" or set(cd.meta["files"]) != files
                or cd.meta.get("windows") is not None or cd.meta.get("macos") is not None):
            raise ValueError("Expected the standalone ShellWiz desktop CD")
        folder = Path(tmp) / "vm"
        setup_state._mkdir(folder)
        if not setup_state._private(folder, True):
            raise ValueError("Expected a private socket directory")
        if len(str(folder / PORT).encode("utf-8")) >= 108:
            raise ValueError("Choose a shorter local temporary directory")
        cmd = desktop_command(str(Path(qemu).absolute()), cd.path)
        with whpx.process(cmd, folder, folder / "desktop.log", "desktop") as (desktop, timer):
            text = bridge.wait_for(desktop, "KWL_MAC_VIEWER_WZM1", 450)
            whpx.boot.verify(text.splitlines())
            bridge.wait_for(desktop, "KWL_CONSOLE_OPEN macos", 60)
            cd.unchanged()
            timer.cancel()
            with cable(folder / PORT) as channel:
                channel.settimeout(120)
                print("WZM1 viewer ready. Close the ShellWiz desktop to stop viewing.", flush=True)
                watch(desktop, channel, source, buttons=buttons)


def main():
    args = arguments()
    if args.mac_buttons:
        from macos.transport import control
        with control.attach(sys.stdin.buffer) as (source, buttons):
            run(args, source, buttons=buttons)
    else:
        run(args, sys.stdin.buffer)


if __name__ == "__main__":
    try:
        main()
    except (OSError, EOFError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f"Mac app viewer stopped. {exc}")
