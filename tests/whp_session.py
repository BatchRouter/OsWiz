"""Verify the GPU desktop starts WHP modules through the real TermWiz profiles."""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from whp import bridge


def main():
    run = Path(os.environ["REAL_RUN"])
    run.mkdir(mode=0o700, exist_ok=False)
    os.environ["OSWIZ_ACCEL"] = "whp"
    accepted = []
    with bridge(run, accepted):
        subprocess.run(["bash", "scripts/real-display.sh", ROOT / "scripts/real-session.sh", "modules"],
                       check=True, cwd=ROOT, timeout=220)
    if accepted != ["linux", "windows", "mac", "busybox", "busybox"]:
        raise RuntimeError(f"Unexpected WHP launch sequence {accepted}")
    print("WHP guest launches via TermWiz:", *accepted)


if __name__ == "__main__":
    main()
