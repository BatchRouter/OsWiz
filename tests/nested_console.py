"""Verify bidirectional serial input into actual Linux below KernelWiz."""
import os
import signal
import subprocess
import sys
import time
import select


def check(command):
    with subprocess.Popen(command, start_new_session=True, bufsize=0,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as guest:
        deadline = time.monotonic() + 120
        since = bytearray()

        def expect(marker):
            while not since.endswith(marker):
                left = deadline - time.monotonic()
                if left <= 0 or not select.select([guest.stdout], [], [], left)[0]:
                    raise TimeoutError(f"Waiting for {marker!r}")
                ch = guest.stdout.read(1)
                if not ch or len(since) > 65536:
                    raise RuntimeError(f"No response ending with {marker!r}")
                since.extend(ch)
                sys.stdout.buffer.write(ch)
            sys.stdout.flush()
            block = bytes(since)
            since.clear()
            return block

        try:
            boot = expect(b"oswiz> ")
            for item in (b"SVM_IO_OK", b"SVM_GUARD_OK", b"SVM_LINUX_ENTER", b"OSWIZ_READY"):
                if item not in boot:
                    raise RuntimeError(f"No {item!r} in boot transcript")
            for cmd, result in [(b"status", b"MemAvailable:"), (b"native", b"uid=1000 exit=0"),
                                (b"unknown", b"Commands:")]:
                guest.stdin.write(cmd + b"\n")
                if result not in expect(b"oswiz> "):
                    raise RuntimeError(f"Unexpected reply to {cmd!r}")
            guest.stdin.write(b"poweroff\n")
            if b"OSWIZ_DONE" not in expect(b"SVM_LINUX_OK io_exits="):
                raise RuntimeError("Missing completion marker")
            expect(b"\n")
            if guest.wait(timeout=10) != 0:
                raise RuntimeError("Unexpected monitor exit")
        finally:
            if guest.poll() is None:
                os.killpg(guest.pid, signal.SIGKILL)
                guest.wait(timeout=10)


if __name__ == "__main__":
    check([sys.executable, "scripts/nested.py", "console"])
