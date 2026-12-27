"""Run a private Linux desktop with the upstream shell over VMWiz stdio."""
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

from viewer import relay
from whp import bridge

root = Path(os.environ["LAB"]) / "real"
with tempfile.TemporaryDirectory(prefix="viewer-", dir=root) as run, bridge(run):
    endpoint = Path(run) / "display.sock"
    with subprocess.Popen(
        ["bash", "scripts/real-display.sh", str(Path("scripts/real-session.sh").resolve()), "live"],
        env=dict(os.environ, REAL_RUN=run),
        stdout=subprocess.DEVNULL, stdin=subprocess.DEVNULL
    ) as session:
        try:
            for _ in range(600):
                if session.poll() is not None:
                    raise RuntimeError("The ShellWiz session ended before initialization")
                if endpoint.exists() and (Path(run) / "windows.txt").exists():
                    break
                time.sleep(.1)
            with socket.socket(socket.AF_UNIX) as connection:
                connection.connect(str(endpoint))
                relay(connection, session)
        finally:
            if session.poll() is None:
                session.terminate()
                try:
                    session.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    session.kill()
