"""Let a KernelWiz/ShellWiz session request a fixed live Windows VLC surface."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import preview
import tiny
import setup_host
import setup_state
import whpx
from video_wire import marker_row


def receive(sock, size):
    data = bytearray(size)
    view = memoryview(data)
    while view:
        count = sock.recv_into(view)
        if not count:
            raise EOFError("Live surface closed mid-record")
        view = view[count:]
    return data


def exchange(provider, viewer, ready=lambda: None):
    import struct
    if receive(provider, 4) != b"WVR1":
        raise ValueError("Unexpected video provider")
    ready()
    provider.sendall(b"PLAY")
    print("Windows accepted the ShellWiz request. Waiting for the first VLC frame.", flush=True)
    count = toggles = 0
    positions = set()
    first = None
    last_position = None
    advances = packed = 0
    while True:
        header = receive(provider, 12)
        kind, seq, w, h = struct.unpack("<4sIHH", header)
        if seq != count + 1:
            raise ValueError("Out-of-order frame")
        if kind == b"WZVE" and not (w or h):
            if count == 0:
                raise ValueError("Empty video")
            viewer.sendall(header)
            print(f"OW_VIDEO_MOTION changes={advances} bytes={packed}", flush=True)
            return count, len(positions), toggles, False
        if kind not in (b"WZV1", b"WZVR") or (w, h) != (960, 540) or seq > 10000:
            raise ValueError("Unexpected surface")
        if kind == b"WZVR":
            size = receive(provider, 4)
            n = int.from_bytes(size, "little")
            if not 4 <= n <= w * h * 4 or n % 4:
                raise ValueError("Invalid packed frame size")
            pixels = receive(provider, n)
            row = marker_row(pixels)
            header += size
        else:
            pixels = receive(provider, w * h * 4)
            row = pixels[24 * w * 4:25 * w * 4:4]
        # Exact white stripe positions in a single row are sufficient to
        # distinguish a moving test clip from repainting one frozen picture.
        packed += len(pixels)
        white = [i for i, y in enumerate(row) if y >= 210]
        if len(white) == 48 and white[-1] - white[0] == 47:
            if last_position is not None and last_position != white[0]:
                advances += 1
            last_position = white[0]
            positions.add(white[0])
        viewer.sendall(header)
        viewer.sendall(pixels)
        action = receive(viewer, 4)
        if action not in (b"NEXT", b"PAUS", b"STOP"):
            raise ValueError("Unexpected playback control")
        provider.sendall(action)
        count = seq
        if first is None:
            first = time.monotonic()
            print("OW_VIDEO_FORWARDED", flush=True)
        if action == b"PAUS":
            toggles += 1
            print("OW_VIDEO_PAUSE_REQUEST", toggles, flush=True)
        if action == b"STOP":
            return count, len(positions), toggles, True
        if count % 60 == 0:
            print("OW_VIDEO_SHOWN", count, "ms", round((time.monotonic() - first) * 1000), flush=True)


def watch(windows, provider, log, viewer):
    provider.settimeout(105)
    viewer.settimeout(10)

    def dismiss_start():
        # This temporary Audit Mode desktop opens Start after signing in.
        # Only the disposable lab receives Escape, before the launch request.
        time.sleep(17)
        windows.request("send-key", keys=[dict(type="qcode", data="esc")], **{"hold-time": 120})
        time.sleep(1)

    try:
        count, positions, toggles, closed = exchange(provider, viewer, dismiss_start)
        lines = []
        limit = time.monotonic() + 8
        final = "OW_VIDEO_CLOSED" if closed else f"OW_VIDEO_COMPLETE {count}"
        while time.monotonic() < limit and windows.vm.poll() is None:
            lines = tiny.measurements(log)
            if final in lines or "OW_VIDEO_FAILED" in lines:
                break
            time.sleep(.1)
        for line in lines:
            if not line.startswith("OW_VIDEO_WAIT"):
                print(line, flush=True)
        if final not in lines or "OW_VIDEO_FAILED" in lines:
            raise RuntimeError("Missing video completion receipt")
        if not closed and positions < 2:
            raise RuntimeError("No verified video movement")
        print(f"OW_VIDEO_LINK frames={count} positions={positions} toggles={toggles} closed={closed}", flush=True)
        return count
    finally:
        if windows.vm.poll() is None:
            windows.request("system_powerdown")
        reason = None
        for line in windows.vm.stdout:
            event = json.loads(line)
            if event.get("event") == "SHUTDOWN":
                reason = event.get("data", {}).get("reason")
        if windows.vm.wait(timeout=10) or reason != "guest-shutdown":
            raise RuntimeError("Windows did not confirm shutdown")
        print("OW_VIDEO_GUEST_STOPPED", flush=True)


def run(args):
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu or os.name != "nt":
        raise RuntimeError("Requires WHPX, SDL and Windows local sockets")
    with preview.preview_locks.locked_file(args.iso) as pinned, preview.direct.Disc(pinned) as cd, \
            tempfile.TemporaryDirectory(prefix="owv-") as tmp:
        folder = Path(tmp) / "vm"
        setup_state._mkdir(folder)
        if not setup_state._private(folder, True) or len(str(folder / "video.sock").encode()) >= 108:
            raise ValueError("Use a short private temp path")
        if (cd.verify_image() != args.iso_sha256 or cd.meta["profile"] != "ShellWiz"
                or cd.meta.get("desktop_mode") != preview.direct.MODE
                or set(cd.meta["files"]) != {preview.direct.KERNEL, preview.direct.GUEST, preview.direct.CONFIG}):
            raise ValueError("Unexpected link ISO")
        cmd = preview.command(qemu, cd) + [
            "-device", "virtio-serial-pci,id=wiz,addr=0xa",
            "-chardev", "socket,id=video,server=on,wait=off,path=video.sock",
            "-device", "virtserialport,bus=wiz.0,chardev=video,name=org.oswiz.video,nr=5",
        ]
        log = folder / "desktop.log"
        with whpx.process(cmd, folder, log, "ShellWiz video", interactive=True) as (desktop, timer), \
                setup_host.cable(folder / "video.sock") as viewer:
            devices = [d["inserted"] for d in desktop.request("query-block") if d.get("inserted")]
            if len(devices) != 1 or not devices[0]["ro"] or devices[0]["image"]["virtual-size"] != cd.identity.st_size:
                raise ValueError("Expected a single read-only desktop disc")
            desktop.request("cont")
            viewer.settimeout(100)
            if receive(viewer, 4) != b"PLAY":
                raise ValueError("Unexpected desktop request")
            lines = log.read_bytes().decode("ascii", "ignore").splitlines()
            if any(s not in lines for s in ("KWL_MAPPED ShellWiz Desktop", "OW_DIRECT_DISPLAY 1920x1080",
                                            "OW_DIRECT_READY", "OW_VIDEO_CLIENT_READY")):
                raise RuntimeError("Missing ShellWiz readiness receipt")
            print("ShellWiz requested Windows VLC. Starting the offline lab.", flush=True)
            count = tiny.run(args, relay=lambda vm, peer, path: watch(vm, peer, path, viewer))
            lines = log.read_bytes().decode("ascii", "ignore").splitlines()
            if ("OW_VIDEO_SURFACE_FIRST" not in lines or "OW_VIDEO_VIEW_EXIT" not in lines or
                    f"OW_VIDEO_SURFACE_END frames={count}" not in lines or
                    any(s in lines for s in ("OW_VIDEO_SURFACE_ERROR", "OW_VIDEO_VIEW_FAILED"))):
                raise RuntimeError("Missing or inconsistent Linux video receipts")
            print(f"ShellWiz viewer confirmed {count} video frames.", flush=True)
            timer.cancel()
            print("Session ended. Close the OsWiz window to exit.", flush=True)
            if desktop.vm.wait():
                raise RuntimeError("Unexpected desktop exit")
        cd.unchanged()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("library", "kit", "disc", "prepared", "video-tools", "iso"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("build", "sha256", "video-tools-sha256", "iso-sha256"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--temporary-audit-preview", action="store_true", required=True)
    run(parser.parse_args())
