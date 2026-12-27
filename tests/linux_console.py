"""Wait for the guest prompt before sending data over the serial line."""
import subprocess
import sys

with subprocess.Popen(["bash", "scripts/boot-linux.sh", "console"], stdin=subprocess.PIPE,
                      stdout=subprocess.PIPE) as guest:
    def expect(marker):
        data = bytearray()
        while not data.endswith(marker):
            ch = guest.stdout.read(1)
            if not ch:
                raise RuntimeError(f"console ended before {marker!r}")
            sys.stdout.buffer.write(ch)
            sys.stdout.buffer.flush()
            data.extend(ch)
        return data

    try:
        expect(b"oswiz> ")
        for command, result in [(b"status", b"MemAvailable:"), (b"native", b"uid=1000 exit=0"),
                                (b"unknown", b"Commands:")]:
            guest.stdin.write(command + b"\n")
            guest.stdin.flush()
            if result not in expect(b"oswiz> "):
                raise RuntimeError(f"unexpected response to {command!r}")
        guest.stdin.write(b"poweroff\n")
        guest.stdin.flush()
        expect(b"OSWIZ_DONE")
        if guest.wait(timeout=10) != 0:
            raise RuntimeError("guest failed")
    finally:
        if guest.poll() is None:
            guest.kill()
