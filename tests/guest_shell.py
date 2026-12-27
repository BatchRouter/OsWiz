"""Trace display initialization of the packaged ShellWiz ELF in a disposable WHP VM."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from session_pointer import wait_for

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from guest_display import request


def main():
    host = ROOT / "out/gui/whp-graphics"
    with tempfile.TemporaryDirectory(dir=host.parent) as folder, tempfile.TemporaryDirectory() as work:
        guest, run = Path(folder), Path(work)
        for name in ("whpwiz.exe", "kernelwiz.bin"):
            shutil.copyfile(host / name, guest / name)
        subprocess.run(["python3", "scripts/display-module.py", "shellwiz", guest / "x11.tar"],
                       cwd=ROOT, check=True)
        setup = run / "test.sh"
        setup.write_text("echo READY >/output/ready\nexec sleep 60\n")
        with subprocess.Popen(["bash", "scripts/real-display.sh", setup], cwd=ROOT,
                              env=dict(os.environ, OSWIZ_GUEST_DISPLAY="1", REAL_RUN=work,
                                       OSWIZ_ACCEL="tcg", OSWIZ_RENDERER="software")) as session:
            streams = {}
            try:
                wait_for(session, run / "ready", 1)
                # The desktop bridge is disabled. Start only this dedicated WHP guest.
                with subprocess.Popen([guest / "whpwiz.exe", "display", "--preview"], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as vm:
                    try:
                        while True:
                            result = request(streams, run / "x11/X71", vm.stdout, vm.stdin)
                            if result is None:
                                break
                            if result[0] == 1:
                                print("X11 connect", result[1])
                        report = vm.stderr.read().decode("ascii", "replace")
                        print(report)
                        if vm.wait(timeout=5) != 33 or not report.endswith("MODULE_DONE 0x100\r\n"):
                            raise RuntimeError("The ShellWiz graphical guest did not finish successfully")
                    finally:
                        if vm.poll() is None:
                            vm.kill()
            finally:
                for stream in streams.values():
                    stream.close()
                if session.poll() is None:
                    session.terminate()


if __name__ == "__main__":
    main()
