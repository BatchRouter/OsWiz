"""Display the private Win32 control fixture as two windows inside KernelWiz.

Use Windows or WSL with Windows executable interop. Only the two test controls
created by host.rs are exposed. No external network or desktop capture.
"""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import boot
from relay import private

FRAME = re.compile(r"KWL_SURFACE_FRAME id=([12]) x=(-?\d+) y=(-?\d+) "
                   r"width=320 height=176 checksum=([a-f0-9]{8})")


def pinned(file, expected):
    if file.is_symlink() or not file.is_file() or not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
        raise ValueError(f"Expected a pinned regular file for {file.name}")
    with file.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected.lower():
            raise ValueError(f"SHA-256 mismatch for {file.name}")
    return file.absolute()


def pump(src, dst):
    # WSL interop needs ordinary pipes for the Windows process. Handle short
    # writes in both directions. EOF is also valid when both windows close.
    try:
        if isinstance(src, socket.socket):
            while chunk := src.recv(65536):
                data = memoryview(chunk)
                while data:
                    written = dst.write(data)
                    if not written:
                        return
                    data = data[written:]
        else:
            while chunk := src.read(65536):
                dst.sendall(chunk)
    except (OSError, ValueError):
        return
    finally:
        try:
            if isinstance(dst, socket.socket):
                dst.shutdown(socket.SHUT_WR)
            else:
                dst.close()
        except OSError:
            pass


@contextmanager
def connected(link, host):
    """Start the two controls only after the Linux guest has opened its channel."""
    with subprocess.Popen([str(host)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          bufsize=0) as helper:
        workers = [threading.Thread(target=pump, args=pair, daemon=True)
                   for pair in ((link, helper.stdin), (helper.stdout, link))]
        for worker in workers:
            worker.start()
        try:
            yield helper
        finally:
            try:
                link.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                helper.wait(timeout=5)
            except subprocess.TimeoutExpired:
                helper.terminate()
                try:
                    helper.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    helper.kill()
            for worker in workers:
                worker.join(timeout=2)


def windows_listener(args):
    # QEMU connects as the client before boot. Bind only the IPv4 loopback
    # address and close this exclusive, ephemeral listener after one peer.
    listener = socket.socket(socket.AF_INET)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(45)
        port = listener.getsockname()[1]
        args[args.index("-chardev") + 1] = f"socket,id=windows,host=127.0.0.1,port={port}"
        return listener
    except BaseException:
        listener.close()
        raise


def local_qemu_owner(table, client_port, server_port, pid):
    """Match one established client-side IPv4 row from MIB_TCPTABLE_OWNER_PID."""
    row = struct.Struct("<I4sH2x4sH2xI")
    if len(table) < 4:
        return False
    count, = struct.unpack_from("<I", table)
    if count > (len(table) - 4) // row.size:
        return False
    loopback = socket.inet_aton("127.0.0.1")
    owners = []
    for i in range(count):
        state, source, src, dest, dst, owner = row.unpack_from(table, 4 + row.size * i)
        if (state == 5 and source == dest == loopback and
                socket.ntohs(src) == client_port and socket.ntohs(dst) == server_port):
            owners.append(owner)
    return owners == [pid]


def owns_loopback(client_port, server_port, pid):
    # IP Helper is local and synchronous. Restrict results to the one
    # expected QEMU connection. Never log the host's network table.
    import ctypes as c
    query = c.WinDLL("iphlpapi.dll", winmode=0x800).GetExtendedTcpTable
    query.argtypes = [c.c_void_p, c.POINTER(c.c_uint32), c.c_int, c.c_uint32, c.c_int, c.c_uint32]
    query.restype = c.c_uint32
    size = c.c_uint32(16384)
    for _ in range(5):
        if not 4 <= size.value <= 16 << 20:
            break
        table = c.create_string_buffer(size.value)
        # TCP_TABLE_OWNER_PID_CONNECTIONS = 4. Retry if the table grows.
        rc = query(table, c.byref(size), 0, socket.AF_INET, 4, 0)
        if rc == 0:
            return local_qemu_owner(table, client_port, server_port, pid)
        if rc != 122:  # ERROR_INSUFFICIENT_BUFFER
            break
    return False


def windows_connect(listener, vm):
    peer, address = listener.accept()
    listener.close()
    try:
        if address[0] != "127.0.0.1" or vm.poll() is not None:
            raise RuntimeError("Unexpected local peer")
        # Confirm both endpoints and the exact child PID before passing data.
        port = peer.getsockname()[1]
        if not owns_loopback(address[1], port, vm.pid) or vm.poll() is not None:
            raise RuntimeError("Could not verify the local QEMU connection")
        return peer
    except BaseException:
        peer.close()
        raise


def frames(text):
    return {int(i): (int(x), int(y), digest) for i, x, y, digest in FRAME.findall(text)}


class Session:
    def __init__(self, process, serial):
        self.vm = process
        self.serial = serial
        self.last = 0

    def transcript(self):
        if not self.serial.exists():
            return ""
        if self.serial.stat().st_size > 4 << 20:
            raise RuntimeError("Unexpected serial log size")
        data = self.serial.read_text(errors="replace")
        for line in data[self.last:].splitlines():
            if line.startswith(("KWL_", "SVM_REJECT", "KERNELWIZ_PANIC")):
                print(line, flush=True)
        self.last = len(data)
        return data

    def wait(self, ready, seconds=100):
        end = time.monotonic() + seconds
        while self.vm.poll() is None:
            data = self.transcript()
            if any(key in data for key in ("KWL_SURFACE_ERROR", "KWL_DESKTOP_FAIL",
                                            "KERNELWIZ_PANIC", "Kernel panic", "SVM_REJECT")):
                raise RuntimeError("Check the guest serial log")
            if ready(data):
                return data
            if time.monotonic() >= end:
                raise TimeoutError("Timed out waiting for the guest")
            time.sleep(.25)
        raise RuntimeError("VM stopped before the expected event")

    def request(self, name, **args):
        self.vm.stdin.write(json.dumps({"execute": name, "arguments": args}).encode() + b"\n")
        self.vm.stdin.flush()
        while True:
            msg = json.loads(self.vm.stdout.readline())
            if "error" in msg:
                raise RuntimeError(str(msg["error"]))
            if "return" in msg:
                return msg["return"]


def run(iso, host, check=False, evidence=None):
    windows = sys.platform == "win32"
    if not windows and sys.platform != "linux":
        raise ValueError("Use Windows or Ubuntu in WSL with Windows interop enabled")
    if evidence is not None:
        if not check:
            raise ValueError("Guest frame capture requires --check")
        evidence.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix="oswiz-window-", dir=None if windows else "/tmp") as tmp:
        folder = Path(tmp)
        port = folder / "windows"
        serial = folder / "serial"
        args = boot.machine(os.environ.get("QEMU", "qemu-system-x86_64"), iso, port, check,
                            windows_apps=True)
        link = None
        args[args.index("-serial") + 1] = "file:" + str(serial)
        args.extend(["-qmp", "stdio"])
        with ExitStack() as stack:
            if windows:
                listener = stack.enter_context(windows_listener(args))
            vm = stack.enter_context(subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE))
            session = Session(vm, serial)
            # Bound QMP initialization and automation. A visible session can
            # stay open as long as needed after the desktop is ready.
            timeout = threading.Timer(1500 if check else 1200, vm.kill)
            timeout.start()
            try:
                if windows:
                    link = stack.enter_context(windows_connect(listener, vm))
                hello = json.loads(vm.stdout.readline())
                print("QEMU", hello["QMP"]["version"]["qemu"], "TCG", flush=True)
                session.request("qmp_capabilities")
                text = session.wait(lambda s: "KWL_CONSOLE_OPEN windows" in s, 1000)
                boot.verify(text.splitlines())
                if "KWL_SURFACE_STARTED" not in text:
                    session.wait(lambda s: "KWL_SURFACE_STARTED" in s, 15)
                if not windows:
                    private(port)
                    link = stack.enter_context(socket.socket(socket.AF_UNIX))
                    link.connect(str(port))
                with connected(link, host) as helper:
                    session.wait(lambda s: len(frames(s)) == 2, 100)
                    if check:
                        from surface_check import exercise
                        exercise(session, frames, evidence)
                        if helper.wait(timeout=10) != 0:
                            raise RuntimeError("Windows helper failed")
                        session.request("quit")
                        if vm.wait(timeout=20) != 0:
                            raise RuntimeError("Unexpected QEMU exit")
                        print("Verified independent updates and closure of two Win32 controls.")
                    else:
                        timeout.cancel()
                        print("Both controls are ready. Close the VM window to finish.", flush=True)
                        while vm.poll() is None:
                            session.transcript()
                            if helper.poll() not in (0, None):
                                raise RuntimeError("Windows helper failed")
                            time.sleep(.5)
                        if vm.returncode:
                            raise RuntimeError(f"VM exited with status {vm.returncode}")
            finally:
                timeout.cancel()
                if vm.poll() is None:
                    vm.terminate()
                    try:
                        vm.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        vm.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--iso-sha256", required=True)
    parser.add_argument("--host", type=Path, required=True, help="Local Windows control fixture")
    parser.add_argument("--host-sha256", required=True)
    parser.add_argument("--check", action="store_true", help="Exercise both controls in a diskless VM, then quit")
    parser.add_argument("--evidence", type=Path, help="New directory for --check guest screenshots")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        run(pinned(args.iso, args.iso_sha256), pinned(args.host, args.host_sha256),
            args.check, args.evidence)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
