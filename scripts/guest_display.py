"""Broker one WHP guest to a dedicated private X server, without a host display fallback."""
import contextlib
import errno
from pathlib import Path
import select
import socket
import struct
import subprocess
import sys
import tempfile
import threading

MAX = 65536


def request(streams, endpoint, src, dest):
    header = src.read(16)
    if not header:
        return None
    op, channel, size, flags = struct.unpack("<4I", header)
    if not 1 <= op <= 5 or channel >= 32 or size > MAX or (op not in (2, 3) and size):
        raise ValueError("Invalid request")
    data = b""
    outgoing = src.read(size) if op == 2 else b""
    if op == 2 and len(outgoing) != size:
        raise EOFError("Short write")
    try:
        if op == 1:
            if channel in streams:
                raise OSError(errno.EISCONN, "In use")
            stream = socket.socket(socket.AF_UNIX)
            stream.settimeout(1)
            try:
                stream.connect(str(endpoint))
            except Exception:
                stream.close()
                raise
            stream.setblocking(False)
            streams[channel] = stream
            n = 0
        elif channel not in streams:
            raise OSError(errno.ENOTCONN, "No display connection")
        elif op == 2:
            n = streams[channel].send(outgoing)
        elif op == 3:
            data = streams[channel].recv(size, flags & socket.MSG_PEEK)
            n = len(data)
        elif op == 4:
            poll = select.poll()
            poll.register(streams[channel], flags & 0x7fff)
            ready = poll.poll(min(flags >> 16, 1000))
            n = ready[0][1] if ready else 0
        else:
            streams.pop(channel).close()
            n = 0
    except OSError as error:
        n = -(error.errno or errno.EIO)
    dest.write(struct.pack("<i", n) + data)
    dest.flush()
    return op, n


APPS = {"xcalc": ["-geometry", "+534+230"], "xeyes": ["-geometry", "560x280+790+230"]}


def run(host, directory, args, done):
    """Own one child and close every stream when the viewer disconnects."""
    endpoint = directory / "x11/X71"
    if not endpoint.is_socket() or not (directory / "display.sock").is_socket():
        raise RuntimeError("The private guest display is unavailable")
    streams = {}
    totals = [0, 0]
    with tempfile.TemporaryFile() as log, subprocess.Popen(
            [host, "display", *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=log) as vm:
        try:
            while not done.is_set():
                result = request(streams, endpoint, vm.stdout, vm.stdin)
                if result is None:
                    break
                op, n = result
                if op in (2, 3):
                    totals[op - 2] += max(n, 0)
            if done.is_set():
                return None
            status = vm.wait(timeout=3)
            log.seek(0)
            data = log.read(20000)
            if (status != 33 or not data.endswith(b"\r\nMODULE_DONE 0x100\r\n") or not all(totals)
                    or b"\r\nKERNELWIZ_PASS\r\n" not in data or b" ring=3\r\n" not in data):
                raise RuntimeError(f"Display guest stopped with {status} and {totals} bytes. {data[-200:]!r}")
            return totals
        finally:
            for stream in streams.values():
                stream.close()
            if vm.poll() is None:
                vm.kill()
                vm.wait()


def serve(listener, done, folder, directory, app, accepted):
    while not done.is_set():
        try:
            client, _ = listener.accept()
        except TimeoutError:
            continue
        with client:
            client.settimeout(1)
            try:
                if client.recv(2) != b"\x01":
                    continue
                totals = run(folder / app / "whpwiz.exe", directory, APPS[app], done)
                if totals:
                    if accepted is not None:
                        accepted.append((app, *totals))
                    client.sendall(b"\x01")
            except (OSError, EOFError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                if not done.is_set():
                    print(f"{app} display error: {error}", file=sys.stderr)


@contextlib.contextmanager
def bridge(directory, folder, guest, accepted=None):
    """Only allow previously staged applications. Never take a path from the desktop."""
    threads = []
    done = threading.Event()
    with contextlib.ExitStack() as stack:
        try:
            for app in APPS:
                for file, source in [("kernelwiz.bin", guest / "kernelwiz.bin"),
                                     ("x11.tar", guest / (app + ".tar")),
                                     ("whpwiz.exe", folder / "whpwiz.exe")]:
                    if (folder / app / file).read_bytes() != source.read_bytes():
                        raise ValueError(f"{app} input mismatch for {file}")
                endpoint = directory / (app + ".sock")
                listener = stack.enter_context(socket.socket(socket.AF_UNIX))
                listener.bind(str(endpoint))
                stack.callback(endpoint.unlink, missing_ok=True)
                endpoint.chmod(0o600)
                listener.listen(1)
                listener.settimeout(.2)
                thread = threading.Thread(target=serve,
                                          args=(listener, done, folder, directory, app, accepted))
                thread.start()
                threads.append(thread)
            yield
        finally:
            done.set()
            for thread in threads:
                thread.join()
