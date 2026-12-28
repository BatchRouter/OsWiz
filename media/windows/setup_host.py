"""Host transports for the in-guest SetupWiz app. No host GUI or network listeners."""
import ctypes
import os
import select
import shutil
import socket
import time

from setup_monitor import Monitor, read_profile


def cable(path):
    # CPython Windows does not currently expose the sockaddr_un constructor.
    # QEMU uses the same local-only Winsock family, with a short UTF-8 path.
    if os.name != "nt":
        raise RuntimeError("Expected a Windows WHPX host")
    raw = str(path.absolute()).encode("utf-8")
    if len(raw) >= 108 or b"\0" in raw:
        raise ValueError("Choose a shorter local temporary directory")
    address = b"\x01\x00" + raw.ljust(108, b"\0")
    pipe = socket.socket(1, socket.SOCK_STREAM, 0)
    ws = ctypes.windll.ws2_32
    if ws.connect(ctypes.c_size_t(pipe.fileno()), address, len(address)):
        error = ws.WSAGetLastError()
        pipe.close()
        raise OSError(error, "Unable to open the private OsWiz console")
    return pipe


def request(pipe, desktop):
    line = bytearray()
    while desktop.vm.poll() is None:
        if not select.select([pipe], [], [], 1)[0]:
            if "KWL_SETUP_EXIT" in desktop.transcript():
                return None
            continue
        chunk = pipe.recv(4096)
        if not chunk:
            return None
        line.extend(chunk)
        if len(line) > 4096:
            raise ValueError("Profile too large")
        if b"\n" in line:
            if line.index(10) != len(line) - 1:
                raise ValueError("Unexpected setup data")
            return bytes(line)
    return None


def serve(args, desktop, desktop_timer, folder, serial, qemu, dvd, offset, length, opts):
    import whpx
    if not args.evidence:
        desktop_timer.cancel()
    with cable(folder / "windows.sock") as pipe:
        allow_disk = opts is not None and not args.evidence
        pipe.sendall(b"OWS1" + bytes([int(allow_disk) | (2 if args.evidence else 0)]))
        print("SetupWiz connected inside OsWiz.", flush=True)
        line = request(pipe, desktop)
        if line is None:
            return wait_shell(desktop)
        monitor = Monitor(None, pipe)
        try:
            monitor.profile = read_profile(line)
            if monitor.profile and not allow_disk:
                raise ValueError("Read-only media")
            monitor.report(1, "Verified OsWiz image and Windows DVD")
            monitor.report(2, "KernelWiz and ShellWiz running")
            command = whpx.setup(qemu, dvd, offset, length)
            # OWS1 sends screenshots over the existing console. Never start a VNC viewer.
            del command[command.index("-vnc"):]
            if monitor.profile:
                monitor.configure(command, folder, opts)
            with whpx.process(command, folder, serial, "Windows") as (windows, timer):
                if not args.evidence:
                    timer.cancel()
                monitor.report(3, "Hardware-accelerated Windows VM running")
                watch(args, monitor, desktop, windows, folder)
        except Exception as exc:
            try:
                monitor.report(-1, f"{type(exc).__name__} during {monitor.stage}")
            except OSError:
                pass
            raise
        finally:
            for name in ("answer.img", "test.raw", "frame.png"):
                (folder / name).unlink(missing_ok=True)
        if args.evidence:
            shutil.copyfile(serial, args.evidence / "desktop.log")
            if "KWL_SETUP_VIDEO" not in desktop.transcript():
                raise RuntimeError("SetupWiz did not decode Windows video")
            print("Guest SetupWiz decoded the private Windows display.", flush=True)
            return
        return wait_shell(desktop)


def wait_shell(desktop):
    # Closing the installer returns to the real ShellWiz desktop.
    while desktop.vm.poll() is None:
        time.sleep(0.5)


def watch(args, monitor, desktop, windows, folder):
    pipe = monitor.stream
    frame = folder / "frame.png"
    start = time.monotonic()
    waiting = False
    confirmed = False
    last = None
    samples = [15, 45, 90, 130]
    while desktop.vm.poll() is None and windows.vm.poll() is None:
        if "KWL_SETUP_EXIT" in desktop.transcript():
            return
        if select.select([pipe], [], [], 1)[0]:
            response = pipe.recv(1)
            if response != b"F":
                return
            waiting = False
            if not confirmed:
                monitor.report(4, "Windows display connected. This preview is read-only.")
                confirmed = True
        elapsed = time.monotonic() - start
        if elapsed <= 15:
            windows.request("send-key", keys=[{"type": "qcode", "data": "f9"}])
        if not waiting:
            windows.request("screendump", filename=str(frame), format="png")
            with frame.open("rb") as f:
                data = f.read((8 << 20) + 1)
            frame.unlink()
            if data != last:
                monitor.send(b"P", data)
                waiting = True
                last = data
        if args.evidence and elapsed >= samples[0]:
            second = samples.pop(0)
            for name, guest in (("windows", windows), ("desktop", desktop)):
                path = args.evidence / f"{name}-{second}.png"
                guest.request("screendump", filename=str(path), format="png")
            print(f"Captured both displays after {second}s", flush=True)
            if not samples:
                return
    if windows.vm.poll() is not None and desktop.vm.poll() is None:
        raise RuntimeError("Windows VM stopped")
