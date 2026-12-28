"""Send one trusted WZM1 stdin stream to a dedicated diskless ShellWiz CD on Linux."""
import argparse
import hashlib
import io
import json
import os
import select
import stat
import threading
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import boot
from desktop.check_frame import check_frame
from integration.native_windows import Session, pinned
from relay import private

HEADER = struct.Struct("<4sIIIiiHHHHHHI")
BUTTON = struct.Struct("<4sIIIHH")
FIXTURE = "22b7a99a8b88fcb0ea13aedd53c3fe894806b1674bc3bf2fec397b6125f77fa3"


def fixture(source):
    data = source.read(609561)
    if hashlib.sha256(data).hexdigest() != FIXTURE:
        raise ValueError("--check requires the two-window Swift Tests.swift fixture on stdin")
    return io.BytesIO(data)


def records(source):
    """Use a buffered file or pipe. Forward only complete, bounded WZM1 records."""
    sizes = {}
    owner = None
    seq = 0
    while raw := source.read(HEADER.size):
        if len(raw) != HEADER.size:
            raise ValueError("Incomplete WZM1 header")
        magic, pid, wid, n, x, y, w, h, dx, dy, dw, dh, op = HEADER.unpack(raw)
        if magic != b"WZM1" or not pid or not wid or n != seq + 1 or owner not in (None, pid):
            raise ValueError("Invalid WZM1 stream identity or sequence")
        owner, seq = pid, n
        if wid not in sizes and (len(sizes) >= 4 or op != 1):
            raise ValueError("Expected a keyframe for one of up to four windows")
        if wid in sizes and sizes[wid] is None:
            raise ValueError("Retired WZM1 window")
        if op == 4:
            if any((x, y, w, h, dx, dy, dw, dh)):
                raise ValueError("Invalid WZM1 close")
            sizes[wid] = None
        else:
            if not (1 <= w <= 2048 and 1 <= h <= 1536):
                raise ValueError("Invalid WZM1 dimensions")
            if op == 1:
                sizes[wid] = (w, h)
            if sizes[wid] != (w, h) or op not in (1, 2, 3):
                raise ValueError("Invalid WZM1 operation or resize")
            if op == 3:
                if any((dx, dy, dw, dh)):
                    raise ValueError("Move cannot contain pixels")
            elif (not dw or not dh or dx + dw > w or dy + dh > h or
                  (op == 1 and (w, h) != (dw, dh))):
                raise ValueError("Invalid WZM1 damage")
        count = dw * dh * 4
        body = source.read(count)
        if len(body) != count:
            raise ValueError("Truncated WZM1 pixels")
        marker = (f"KWL_MAC_WINDOW pid={pid} id={wid} seq={n} op={op} "
                  f"x={x} y={y} width={w} height={h}")
        yield raw + body, marker
    if not seq:
        raise ValueError("Empty WZM1 stream")


# The only evidence source allowed is the pinned Swift fixture. Inspect the
# displayed pixels, independently of the viewer's serial acknowledgements.
STAGES = {
    2: ("opened", (True, True, False, False)),
    3: ("patched", (True, True, True, False)),
    5: ("resized", (True, False, True, True)),
    6: ("remaining", (False, False, False, True)),
    7: ("closed", (False, False, False, False)),
}


def colors(data):
    header = b"P6\n1152 720\n255\n"
    if not data.startswith(header) or len(data) != len(header) + 1152 * 720 * 3:
        raise ValueError("Expected a complete 1152x720 QEMU screendump")
    # Runs avoid matching individual wallpaper pixels or channel misalignment.
    return tuple(data.count(bytes.fromhex(rgb) * 10) > 80
                 for rgb in ("2869af", "179677", "ffce38", "8a508e"))


def settle(session, stage, evidence):
    label, expected = STAGES[stage]
    path = session.serial.with_name("guest.ppm")
    end = time.monotonic() + 60
    while True:
        time.sleep(2)
        session.request("screendump", filename=str(path))
        data = path.read_bytes()
        observed = colors(data)
        if observed == expected:
            if evidence:
                with (evidence / (label + ".png")).open("xb") as target:
                    target.write(check_frame(data))
            print(f"Verified guest frame: {label}", flush=True)
            return
        if time.monotonic() >= end:
            raise TimeoutError(f"Guest frame {label} did not settle, detected colors {observed}")


def wait_for(session, marker, seconds, *, cancel=None):
    def ready(text):
        if cancel is not None and cancel.is_set():
            raise EOFError("Window stream stopped")
        if "KWL_MAC_VIEWER_FAILED" in text or "KWL_MAC_VIEWER_UNAVAILABLE" in text:
            raise RuntimeError("The guest WZM1 viewer is unavailable or stopped")
        return marker in text.splitlines()
    return session.wait(ready, seconds)


def validate_buttons(fd):
    if os.name != "posix":
        raise ValueError("The optional local button pipe requires a POSIX host")
    import fcntl
    if not stat.S_ISFIFO(os.fstat(fd).st_mode) or fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_WRONLY:
        raise ValueError("Buttons require a dedicated write-only pipe on fd 3")


def forward_buttons(link, fd, revisions):
    # One 20-byte atomic pipe write per click. Never block the frame path
    # waiting for a click when the app has nothing new to draw.
    pending = bytearray()
    while True:
        try:
            data = link.recv(BUTTON.size - len(pending))
            if not data:
                return
            pending.extend(data)
            if len(pending) < BUTTON.size:
                continue
            magic, pid, wid, revision, x, y = BUTTON.unpack(pending)
            pending.clear()
            if magic != b"WZB1":
                return
            current = revisions.get((pid, wid))
            if current and current[0] == revision and x < current[1] and y < current[2]:
                if select.select([], [fd], [], 0)[1]:
                    os.write(fd, BUTTON.pack(magic, pid, wid, revision, x, y))
        except socket.timeout:
            continue
        except OSError:
            return


def stream(session, link, source, check, evidence, buttons=None):
    revisions = {}
    if buttons is not None:
        if check:
            raise ValueError("The synthetic replay cannot send input")
        validate_buttons(buttons)
        worker = threading.Thread(target=forward_buttons, args=(link, buttons, revisions), daemon=True)
        worker.start()
    try:
        for n, (data, marker) in enumerate(records(source), 1):
            if buttons is not None:
                _, pid, wid, seq, _, _, w, h, *_, op = HEADER.unpack_from(data)
                if op == 4:
                    revisions.pop((pid, wid), None)
                else:
                    revisions[pid, wid] = (seq, w, h)
                if n == 1:
                    data = b"WZB1" + data[4:]
            link.sendall(data)
            wait_for(session, marker, 120)
            if check and n in STAGES:
                settle(session, n, evidence)
    finally:
        if buttons is not None:
            link.shutdown(socket.SHUT_RD)
            worker.join(timeout=1)


def run(iso, source, check=False, evidence=None, buttons=None):
    if buttons is not None:
        if check:
            raise ValueError("Use buttons only for live sessions")
        validate_buttons(buttons)
    if evidence is not None:
        if not check:
            raise ValueError("Screenshots require the synthetic --check fixture")
        evidence.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix="oswiz-mac-", dir="/tmp") as tmp:
        serial, port = Path(tmp) / "serial", Path(tmp) / "macos"
        args = boot.machine(os.environ.get("QEMU", "qemu-system-x86_64"), iso,
                            headless=check, mac_link=port, mac_apps=True)
        args[args.index("-serial") + 1] = "file:" + str(serial)
        args.extend(["-qmp", "stdio"])
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as vm:
            try:
                session = Session(vm, serial)
                if "QMP" not in json.loads(vm.stdout.readline()):
                    raise RuntimeError("Missing QEMU monitor greeting")
                session.request("qmp_capabilities")
                text = wait_for(session, "KWL_MAC_VIEWER_WZM1", 1000)
                boot.verify(text.splitlines())
                wait_for(session, "KWL_CONSOLE_OPEN macos", 60)
                private(port)
                with socket.socket(socket.AF_UNIX) as link:
                    link.settimeout(120)
                    link.connect(str(port))
                    print("WZM1 viewer ready. Reading stdin.", flush=True)
                    stream(session, link, source, check, evidence, buttons)
                session.request("quit")
                if vm.wait(timeout=20):
                    raise RuntimeError("Unexpected QEMU exit")
            finally:
                if vm.poll() is None:
                    vm.terminate()
                    try:
                        vm.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        vm.kill()


def expired(*_):
    raise TimeoutError("WZM1 session exceeded its deadline")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--iso-sha256", required=True)
    parser.add_argument("--check", action="store_true", help="Verify the Swift fixture headlessly")
    parser.add_argument("--buttons", action="store_true", help="Return local button presses on private pipe fd 3")
    parser.add_argument("--evidence", type=Path, help="New folder for synthetic guest PNGs")
    args = parser.parse_args()
    if sys.platform != "linux" or sys.stdin.isatty():
        parser.error("Use Linux with a WZM1 file or pipe as stdin")
    os.umask(0o077)
    signal.signal(signal.SIGALRM, expired)
    try:
        signal.alarm(30 if args.check else 1800)
        source = fixture(sys.stdin.buffer) if args.check else sys.stdin.buffer
        signal.alarm(1800)
        if args.buttons and not stat.S_ISFIFO(os.fstat(0).st_mode):
            raise ValueError("Use an explicit live input pipe for --buttons")
        run(pinned(args.iso, args.iso_sha256), source, args.check, args.evidence, 3 if args.buttons else None)
        if args.check:
            print("Verified two WZM1 windows in the diskless guest.")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    main()
