"""Observe Windows hardware readback and WSL GLX while operating a diskless WHP guest."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import select
import struct
import subprocess
import sys
import tempfile
import time

# Run from the OsWiz checkout. Keep the hardware control outside the guest.
ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / "tests"))
from guest_shell import click, connect, preview, rgb, wait_frame

GEARS = """set -eu
exec timeout 75 script -qefc 'glxgears -info -geometry 128x128' /dev/null > /output/gears.log 2>&1
"""


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def read_line(probe):
    if not select.select([probe.stdout], [], [], 10)[0]:
        raise TimeoutError("No reply from Windows probe")
    line = probe.stdout.readline().decode().strip()
    if not line:
        raise RuntimeError("Windows probe closed early")
    return line


def verify_adapter(renderer, device):
    if not renderer.startswith("D3D12 (") or not renderer.endswith(")"):
        raise ValueError(f"No D3D12 renderer reported {renderer}")
    if not device.startswith("HARDWARE " + renderer[7:-1] + " feature=0x"):
        raise ValueError(f"Different reported adapter names {renderer} / {device}")


@contextmanager
def linux_control(run):
    stage = run / "empty"
    stage.mkdir()
    setup = run / "gears.sh"
    setup.write_text(GEARS)
    env = dict(os.environ, OSWIZ_RENDERER="d3d12", REAL_RUN=str(run),
               REAL_STAGE=str(stage), OSWIZ_ACCEL="tcg", OSWIZ_GUEST_DISPLAY="0")
    log = run / "gears.log"
    proc = subprocess.Popen(["bash", "scripts/real-display.sh", setup], env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    try:
        for _ in range(250):
            if proc.poll() is not None:
                raise RuntimeError(f"GLX control exited {proc.returncode}")
            if log.is_file():
                match = re.search(r"^GL_RENDERER\s*=\s*(.+)$", log.read_text(), re.M)
                if match:
                    renderer = match[1].strip()
                    report = (run / "renderer.txt").read_text()
                    if "Accelerated: yes" not in report or "OpenGL renderer string: " + renderer not in report:
                        raise ValueError("glxinfo and glxgears disagree")
                    yield proc, log, renderer
                    return
            time.sleep(.1)
        raise TimeoutError("No active GLX renderer")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


def run_once(exe, folder):
    folder.mkdir(mode=0o700)
    points = []
    with preview(session=True) as (sock, guest, totals):
        sock.settimeout(10)
        connect(sock)
        sock.sendall(struct.pack("!BBHi", 2, 0, 1, 0))

        def home(p):
            return (rgb(p, 635, 870)[2] > 200 and rgb(p, 645, 878)[1] > 155
                    and rgb(p, 1050, 460)[2] > 160 and rgb(p, 810, 780)[2] > 70)

        def menu(p):
            return (rgb(p, 490, 400) == (25, 37, 50)
                    and rgb(p, 810, 780) == (25, 37, 50)
                    and rgb(p, 500, 800) == (17, 24, 33))

        wait_frame(sock, folder / "initial.bgra", home)
        with tempfile.TemporaryDirectory(dir=os.environ["LAB"]) as temp:
            with linux_control(Path(temp)) as (gl, log, renderer):
                probe = subprocess.Popen([exe], cwd=exe.parent, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, bufsize=0)
                try:
                    device = read_line(probe)
                    verify_adapter(renderer, device)
                    start = time.monotonic()

                    def check(phase):
                        if any(p.poll() is not None for p in (gl, guest, probe)):
                            raise RuntimeError(f"An endpoint stopped at {phase}")
                        probe.stdin.write(b"p")
                        reply = read_line(probe)
                        n = 32 * (len(points) + 1)
                        if reply != f"VERIFIED {n}":
                            raise RuntimeError(f"Readback mismatch {reply}")
                        intervals = len(re.findall(r"^\s*[1-9]\d* frames in ", log.read_text(), re.M))
                        points.append(dict(phase=phase, elapsed_s=round(time.monotonic()-start, 3),
                                           d3d11_readbacks=n, glx_intervals=intervals,
                                           x11_bytes=list(totals)))

                    check("before")
                    for i in range(2):
                        for label, predicate in (("open", menu), ("closed", home)):
                            time.sleep(.8)
                            click(sock, 640, 875)
                            wait_frame(sock, folder / f"{label}-{i}.bgra", predicate)
                            check(f"{label}-{i}")
                    # glxgears reports approximately every five seconds. Require
                    # two more reports so one entire interval is inside this run.
                    while time.monotonic()-start < 23 and points[-1]["glx_intervals"] < points[0]["glx_intervals"] + 2:
                        time.sleep(.8)
                        check("overlap")
                    if points[-1]["glx_intervals"] < points[0]["glx_intervals"] + 2:
                        raise RuntimeError("Insufficient independent GLX progress")
                    if not all(b > a for a, b in zip(points[0]["x11_bytes"], points[-1]["x11_bytes"])):
                        raise RuntimeError("Insufficient guest X11 traffic")
                    probe.stdin.close()
                    if probe.wait(timeout=5) != 0:
                        raise RuntimeError("Windows control failed to exit cleanly")
                    if gl.poll() is not None or guest.poll() is not None:
                        raise RuntimeError("Endpoint exited during measurement")
                finally:
                    if probe.poll() is None:
                        probe.kill()
                        probe.wait(timeout=5)
                    probe.stdout.close()
                    probe.stdin.close()
    return dict(windows=device, linux=renderer, samples=points,
                guest="WHP / KernelWiz / ShellWiz / CPU Softpipe / external X11")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--probe", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--runs", type=int, default=1, choices=range(1, 6))
    args = p.parse_args()
    args.out.mkdir(mode=0o700)
    inputs = [ROOT / "out/gui/session-lab" / name
              for name in ("kernelwiz.bin", "whpwiz.exe", "session.tar")]
    inputs.extend([args.probe, Path(os.environ["REAL_STAGE"]) / "bin/shellwiz"])
    hashes = {x.name: digest(x) for x in inputs}
    for i in range(args.runs):
        result = run_once(args.probe.resolve(strict=True), args.out / f"capture-{i+1}")
        result["sha256"] = hashes
        (args.out / f"run-{i+1}.json").write_text(json.dumps(result, indent=2) + "\n")
        print("PASS", i+1, result["windows"], result["linux"], result["samples"][-1], flush=True)
