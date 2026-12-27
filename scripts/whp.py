"""Narrow, per-session bridge between Linux RunWiz and the local Windows WHP runner."""
from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
import socket
import subprocess
import threading

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "out/gui/whp"
FILES = ("kernelwiz.bin", "linux.elf", "windows.exe", "macos.macho", "busybox")


def command(data):
    """Only fixed guest commands and bounded numeric applet arguments."""
    if len(data) > 112 or not data.endswith(b"\n"):
        return None
    if data in (b"linux\n", b"windows\n", b"mac\n"):
        return [data[:-1].decode("ascii")]
    if data in (b"hwz hash --jobs 1 message.txt empty.txt\n",
                b"hwz hash --jobs 1 --algorithm sha256 message.txt empty.txt\n",
                b"hwz hash --jobs 1 --algorithm sha256 hwz\n"):
        return data.decode("ascii").split()
    fields = data[:-1].split(b" ")
    if len(fields) < 3 or fields[0] != b"busybox":
        return None
    args = fields[2:]
    if not all(n.isdigit() and len(n) <= 9 for n in args):
        return None
    values = list(map(int, args))
    if not all(values):
        return None
    if ((fields[1] == b"cal" and len(args) == 2 and values[0] <= 12 and values[1] <= 9999)
            or (fields[1] == b"seq" and len(args) == 1 and values[0] <= 200)
            or (fields[1] == b"factor" and len(args) <= 8)):
        return ["busybox", fields[1].decode("ascii"), *map(str, values)]
    return None


def launch(args, host):
    # No shell, guest-controlled paths, environment or stdin. Windows reads
    # only its own adjacent kernel and the local module files.
    proc = subprocess.run([host / "whpwiz.exe", *args], cwd=host,
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=12)
    if proc.returncode != 33 or b"\r\nKERNELWIZ_PASS\r\n" not in proc.stdout:
        raise RuntimeError(f"KernelWiz WHP exited with {proc.returncode}")
    return proc.stdout


def serve(listener, done, accepted, host=HOST):
    while not done.is_set():
        try:
            client, _ = listener.accept()
        except TimeoutError:
            continue
        with client:
            client.settimeout(2)
            try:
                with client.makefile("rb") as request:
                    args = command(request.read(113))
                if args is None or (args[0] == "hwz" and host == HOST):
                    continue
                reply = launch(args, host)
                if reply.endswith(b"\r\nMODULE_DONE 0x100\r\n"):
                    client.sendall(reply)
                    if accepted is not None:
                        accepted.append(args[0])
            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                # EOF is a failure for the client. Never retry under a different CPU.
                continue


@contextmanager
def bridge(run, accepted=None):
    if os.environ.get("OSWIZ_ACCEL", "tcg") == "tcg":
        yield
        return
    if os.environ["OSWIZ_ACCEL"] != "whp":
        raise ValueError("Unknown guest CPU")
    staged = Path(os.environ.get("REAL_STAGE", Path(os.environ["LAB"]) / "real/desktop"))
    extra = (staged / "lib/kernelwiz/hwz.tar").is_file()
    host = HOST.with_name("whp-files") if extra else HOST
    if extra and (staged / "lib/kernelwiz/hwz.tar").stat().st_size > 2097152:
        host = HOST.with_name("whp-dynamic")
    guest = staged / "lib/kernelwiz"
    graphics = (guest / "xeyes.tar").is_file()
    if graphics:
        from guest_display import bridge as display_bridge
        host = HOST.with_name("whp-graphics")
    for name in FILES + (("hwz.tar",) if extra else ()):
        if (host / name).read_bytes() != (staged / "lib/kernelwiz" / name).read_bytes():
            raise ValueError(f"WHP inputs disagree with the staged image for {name}")
    if not launch(["selftest"], host).endswith(b"\r\nOSWIZ_DONE\r\n"):
        raise RuntimeError("WHP boot self-test failed")
    endpoint = Path(run) / "whp.sock"
    done = threading.Event()
    displays = display_bridge(Path(run), host, guest, accepted) if graphics else nullcontext()
    with displays, socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(endpoint))
        endpoint.chmod(0o600)
        listener.listen(4)
        listener.settimeout(.2)
        worker = threading.Thread(target=serve, args=(listener, done, accepted, host))
        worker.start()
        try:
            yield
        finally:
            done.set()
            worker.join()
            endpoint.unlink(missing_ok=True)
