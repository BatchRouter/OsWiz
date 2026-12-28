"""Run a disposable Windows setup preview from an OsWiz CD after Linux starts."""
import os
from pathlib import Path
import subprocess
import sys
import time

from disc import Disc

HERE = Path(__file__).resolve().parent


class WindowsPreview:
    def __init__(self, path, sha, firmware, scratch):
        self.iso = Path(path).absolute()
        self.state = scratch / "windows-state"
        self.socket = self.state / "screen.sock"
        self.process = None
        self.firmware = firmware.absolute()
        with Disc(self.iso) as cd:
            self.identity = cd.identity
            dvd, answer, opts = cd.windows(sha)
            for name in ("boot/kernel.bin", "boot/guest.bin", "boot/grub/grub.cfg"):
                cd.verify(name)
            image = scratch / "answer.img"
            if answer is not None:
                with image.open("xb") as target:
                    target.write(answer)
        self.command = [
            sys.executable, "-B", "-u", str(HERE / "windows/guest.py"), "--install",
            "--iso", str(self.iso), "--iso-offset", str(dvd.start), "--iso-length", str(dvd.length),
            "--sha256", sha, "--image-index", str(opts["index"]),
            *(["--dvd-answer"] if answer is None else ["--answer", str(image)]),
            "--locale", opts["locale"], "--ovmf", str(self.firmware), "--state", str(self.state),
            "--vnc-socket", "--setup-preview",
        ]
        if not opts["slim"]:
            self.command.append("--stock")
        size = len(answer) if answer is not None else "dvd"
        print(f"OSWIZ_DVD offset={dvd.start} bytes={dvd.length} answer={size}", flush=True)

    def start(self):
        if self.process is not None:
            raise RuntimeError("Duplicate setup request")
        current = self.iso.lstat()
        if (not os.path.samestat(self.identity, current) or current.st_size != self.identity.st_size
                or current.st_mtime_ns != self.identity.st_mtime_ns):
            raise ValueError("Optical media changed after validation")
        env = os.environ.copy()
        env["QEMU"] = env.get("WINDOWS_QEMU", env.get("QEMU", "qemu-system-x86_64"))
        print("OSWIZ_SETUP_START source=embedded-dvd mode=preview", flush=True)
        self.process = subprocess.Popen(self.command, env=env, stdin=subprocess.DEVNULL,
                                        start_new_session=True)

    def wait_ready(self):
        if self.process is None:
            raise RuntimeError("Desktop did not initiate Windows setup")
        deadline = time.monotonic() + 420
        while not self.socket.is_socket():
            if self.process.poll() is not None:
                raise RuntimeError("Windows helper exited during setup")
            if time.monotonic() > deadline:
                raise TimeoutError("Windows display did not start")
            time.sleep(.2)

    def close(self):
        if self.process is None:
            return
        if self.state.is_dir():
            (self.state / "stop").touch()
        try:
            self.process.wait(timeout=12 if self.state.is_dir() else 0)
        except subprocess.TimeoutExpired:
            # Only the disposable child process group created above is owned.
            import signal
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait()
        print("OSWIZ_SETUP_STOP", flush=True)
