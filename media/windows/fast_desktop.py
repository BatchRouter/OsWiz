"""Opt-in WSL2/D3D12 desktop for the disposable, offline Windows app preview."""
from contextlib import contextmanager, ExitStack, suppress
import os
from pathlib import Path
import re
import socket
import subprocess
import threading
import time

from fast_pipe import Bridge
from integration.native_windows import pinned, pump


def linux_path(path):
    resolved = path.resolve(strict=True)
    if not re.fullmatch("[a-zA-Z]:", resolved.drive):
        raise ValueError("Use a local drive for the OsWiz performance preview")
    return "/mnt/" + resolved.drive[0].lower() + resolved.as_posix()[2:]


def command(digest, *, mac_apps=False):
    distro = os.environ.get("OSWIZ_FAST_DISTRO", "")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}", distro):
        raise ValueError("Choose an existing Ubuntu WSL2 distribution in OSWIZ_FAST_DISTRO")
    pin = os.environ.get("OSWIZ_CACHE_SHA256", "").lower()
    if any(not re.fullmatch(r"[0-9a-f]{64}", value) for value in (digest, pin)):
        raise ValueError("Expected a pinned standalone desktop and matching cache")
    return [str(Path(os.environ["SystemRoot"]) / "System32/wsl.exe"), "-d", distro, "-u", "root",
            "--exec", "/usr/bin/env", "-i", "PATH=/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL=C.UTF-8",
            "/usr/bin/unshare", "--mount", "--propagation", "private", "--pid", "--fork",
            "--kill-child", "--ipc", "--net", "--uts", "/bin/bash",
            linux_path(Path(__file__).with_name("fast_root.sh")), pin, digest,
            *(["mac-apps"] if mac_apps else [])]


def send_cache(path, pipe):
    # Read once on Windows. Sequential child pipes avoid thousands of 9P
    # requests under load. No bridge traffic precedes the final byte.
    with path.open("rb") as cache:
        size = os.fstat(cache.fileno()).st_size
        if not 40 < size <= 160 << 20:
            raise ValueError("Unexpected desktop cache size")
        data = memoryview(size.to_bytes(4, "big"))
        while data or size:
            if not data:
                data = memoryview(cache.read(min(1 << 20, size)))
                if not data:
                    raise EOFError("Desktop cache truncated")
                size -= len(data)
            written = pipe.write(data)
            if not written:
                raise BrokenPipeError("The Linux desktop disconnected")
            data = data[written:]


class Desktop:
    ready_marker = "OW_FAST_READY"
    viewer_option = "--fast-stdio"

    def __init__(self, vm, peers):
        self.vm = vm
        self.display, self.panel, self.surfaces = peers[:3]
        self.mac = peers[3] if len(peers) == 4 else None
        self.ready = threading.Event()
        self.closed = threading.Event()
        self.error = None
        self._log = ""
        self._lock = threading.Condition()
        self._mac_ack = ""
        self._mac_ended = False

    def read_log(self, source=None):
        source = self.vm.stderr if source is None else source
        for raw in iter(source.readline, b""):
            line = raw.decode("utf-8", "replace")
            if line.startswith(("OpenGL renderer string:", "OW_FAST_", "OW_DIRECT_", "OW_LINUX_", "KW_HANDOFF_")):
                print(line.strip(), flush=True)
            if line.startswith("KWL_MAC_WINDOW "):
                # The sender waits for one receipt before sending another
                # frame. Keep the latest one separate from the Windows log.
                with self._lock:
                    self._mac_ack = line
                    self._lock.notify_all()
            elif line.startswith(("KWL_", "OW_FAST_", "OW_DIRECT_", "OW_LINUX_")) or not self.ready.is_set():
                with self._lock:
                    if len(self._log) < (1 << 20):
                        self._log += line
                    if line.strip() in ("OW_FAST_MAC_FAILED", "OW_FAST_MAC_CLOSED", "OW_DIRECT_CLOSED macos"):
                        self._mac_ended = True
                        self._lock.notify_all()
            if line.strip() == self.ready_marker:
                self.ready.set()

    def transcript(self):
        with self._lock:
            return self._log

    def wait(self, ready, seconds):
        """Acknowledge a single WZM1 frame from the private Linux renderer."""
        end = time.monotonic() + seconds
        with self._lock:
            while not ready(self._mac_ack):
                if self._mac_ended or self.closed.is_set() or self.vm.poll() is not None:
                    raise EOFError("Mac viewer disconnected")
                remaining = end - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("No matching Mac window receipt")
                self._lock.wait(min(.25, remaining))
            return self._mac_ack

    def stop(self):
        if not self.closed.is_set():
            self.closed.set()
            with suppress(OSError):
                self.vm.stdin.close()

    def launch_viewer(self, exe):
        with subprocess.Popen([exe, self.viewer_option], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              bufsize=0, creationflags=subprocess.ABOVE_NORMAL_PRIORITY_CLASS) as viewer:
            for pair in ((self.display, viewer.stdin), (viewer.stdout, self.display)):
                threading.Thread(target=pump, args=pair, daemon=True).start()
            while viewer.poll() is None:
                if self.closed.wait(.1) or self.vm.poll() is not None:
                    viewer.terminate()
                    return
            if viewer.returncode:
                raise RuntimeError("VMWiz could not display the ShellWiz session")

    def view(self, exe):
        try:
            self.launch_viewer(exe)
        except Exception as exc:
            self.error = exc
        finally:
            self.stop()


@contextmanager
def process(iso, digest, *, mac_apps=False):
    exe = pinned(Path(__file__).resolve().parents[2] / "Advanced/vmwiz.exe",
                 os.environ.get("OSWIZ_VIEWER_SHA256", ""))
    cmd = command(digest.lower(), mac_apps=mac_apps)
    print("Performance preview. ShellWiz on WSL2 with GPU rendering, Windows on WHPX. "
          "This skips the KernelWiz boot.", flush=True)
    with ExitStack() as stack:
        pipes = [socket.socketpair() for _ in range(4 if mac_apps else 3)]
        for pair in pipes:
            for peer in pair:
                stack.enter_context(peer)
        vm = stack.enter_context(subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            bufsize=0, creationflags=subprocess.CREATE_NO_WINDOW))
        desktop = Desktop(vm, [pair[0] for pair in pipes])
        logs = threading.Thread(target=desktop.read_log, daemon=True)
        logs.start()
        bridge = Bridge(vm.stdout.fileno(), vm.stdin.fileno(),
                        {i: pair[1] for i, pair in enumerate(pipes, 1)})

        def boot():
            try:
                send_cache(iso.parent / "Advanced/desktop.pack", vm.stdin)
                bridge.start()
            except Exception as exc:
                desktop.error = exc
                bridge.stop()

        loader = threading.Thread(target=boot, daemon=True)
        view = threading.Thread(target=desktop.view, args=(exe,), daemon=True)
        try:
            loader.start()
            end = time.monotonic() + 90
            while not desktop.ready.wait(.1):
                if vm.poll() is not None or time.monotonic() >= end or bridge.done.is_set():
                    if desktop.error:
                        raise desktop.error
                    logs.join(.5)
                    raise RuntimeError("WSL2 desktop did not start. " + desktop.transcript()[-1200:])
            if "OW_FAST_SHELLWIZ_D3D12\n" not in desktop.transcript():
                raise RuntimeError("Could not verify Direct3D 12 in ShellWiz")
            if mac_apps and "OW_FAST_MAC_READY" not in desktop.transcript().splitlines():
                raise RuntimeError("Mac application viewer could not start")
            view.start()
            yield desktop, None
            if desktop.error:
                raise desktop.error
            if vm.poll() and not desktop.closed.is_set():
                raise RuntimeError("WSL2 desktop stopped unexpectedly")
        finally:
            desktop.stop()
            bridge.stop()
            try:
                vm.wait(8)
            except subprocess.TimeoutExpired:
                vm.terminate()
            if view.ident is not None:
                view.join(3)
            if loader.ident is not None:
                loader.join(1)
            logs.join(1)
