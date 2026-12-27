"""Private X server for an unchanged ShellWiz preview or session executing inside KernelWiz."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

from guest_display import request
from viewer import relay

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "out/gui/gl-lab"
# This is the entire Linux-side session script. It never launches a Wiz application.
SERVER = """set -eu
touch /output/ready
while ! xdotool search --onlyvisible --name '^ShellWiz$' >/dev/null 2>&1; do sleep .15; done
touch /output/mapped
exec sleep infinity
"""


SESSION_SERVER = """set -eu
touch /output/ready
for title in 'ShellWiz Taskbar' 'ShellWiz Desktop'; do
    while ! xdotool search --onlyvisible --name "^$title$" >/dev/null 2>&1; do sleep .15; done
done
touch /output/mapped
exec sleep infinity
"""


def verify(archive_path=HOST / "x11.tar"):
    stage = Path(os.environ["REAL_STAGE"])
    subprocess.run(["sha256sum", "--quiet", "-c", "share/doc/oswiz-suite/SHA256SUMS"],
                   cwd=stage, check=True, stdout=sys.stderr)
    with tarfile.open(archive_path, "r:") as archive:
        program = archive.next()
        if not program or program.name != "shellwiz" or not program.isfile():
            raise ValueError("Unexpected boot program")
        # Avoid a single multi-megabyte read across WSL's Windows mount.
        binary = stage / "bin/shellwiz"
        if program.size != binary.stat().st_size:
            raise ValueError("Unexpected ShellWiz size")
        digest = hashlib.sha256()
        with binary.open("rb") as original, archive.extractfile(program) as guest:
            while chunk := original.read(65536):
                if guest.read(len(chunk)) != chunk:
                    raise ValueError("Guest executable differs from the verified Linux package")
                digest.update(chunk)
        return digest.hexdigest()


def wait_for(process, path, vm=None):
    for _ in range(300):
        if process.poll() is not None or (vm is not None and vm.poll() is not None):
            raise RuntimeError(f"Guest display ended before {path.name}")
        if path.is_file():
            return
        time.sleep(.1)
    raise TimeoutError(path.name)


def pump(vm, endpoint, totals):
    streams = {}
    try:
        while True:
            result = request(streams, endpoint, vm.stdout, vm.stdin)
            if result is None:
                break
            op, n = result
            if op in (2, 3):
                totals[op - 2] += max(n, 0)
    finally:
        for stream in streams.values():
            stream.close()
        vm.stdin.close()


@contextmanager
def preview(session=False):
    host = ROOT / "out/gui/session-lab" if session else HOST
    archive = host / ("session.tar" if session else "x11.tar")
    args = ["session", "--session"] if session else ["display", "--preview"]
    print("ShellWiz package SHA256", verify(archive), file=sys.stderr)
    parent = Path(os.environ["LAB"]) / "real"
    with tempfile.TemporaryDirectory(prefix="preview-", dir=parent) as work:
        run = Path(work)
        setup = run / "server.sh"
        setup.write_text(SESSION_SERVER if session else SERVER)
        # Expose an empty stage to the display server. Only the WHP guest gets ShellWiz.
        stage = run / "empty"
        stage.mkdir()
        env = dict(os.environ, OSWIZ_GUEST_DISPLAY="1", REAL_RUN=work, REAL_STAGE=str(stage),
                   OSWIZ_ACCEL="tcg", OSWIZ_RENDERER="software")
        with subprocess.Popen(["bash", "scripts/real-display.sh", setup], cwd=ROOT, env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL) as server:
            try:
                wait_for(server, run / "ready")
                with tempfile.TemporaryFile() as log, subprocess.Popen(
                        [host / "whpwiz.exe", *args], cwd=host,
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log) as vm:
                    totals = [0, 0]
                    worker = threading.Thread(target=pump, args=(vm, run / "x11/X71", totals))
                    worker.start()
                    try:
                        wait_for(server, run / "mapped", vm)
                        with socket.socket(socket.AF_UNIX) as sock:
                            sock.connect(str(run / "display.sock"))
                            yield sock, vm, totals
                    finally:
                        if vm.poll() is None:
                            vm.kill()
                        vm.wait(timeout=5)
                        worker.join(timeout=3)
                        log.seek(0)
                        report = log.read(20000)
                        print(report.decode("ascii", "replace"), file=sys.stderr)
                    if vm.returncode == 33 and not (b"\r\nKERNELWIZ_PASS\r\n" in report
                            and b"MODULE_START Linux " in report and b" ring=3\r\n" in report
                            and report.endswith(b"\r\nMODULE_DONE 0x100\r\n") and all(totals)):
                        raise RuntimeError("Missing KernelWiz or graphical exit evidence")
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        server.kill()


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--session"]):
        raise SystemExit("usage: kernel_preview.py [--session]")
    with preview(session=bool(sys.argv[1:])) as (display, guest, _):
        relay(display, guest)
