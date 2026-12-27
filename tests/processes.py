"""Run the same glibc process probe in Linux and the KernelWiz WHP session profile."""
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

from bootfs import pack

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "out/gui/session-lab"


def main():
    with tempfile.TemporaryDirectory() as work, tempfile.TemporaryDirectory(dir=HOST.parent) as temp:
        probe = Path(work) / "processes"
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread", "-fPIE", "-pie",
                        ROOT / "tests/session.c", "-o", probe], check=True)
        reference = subprocess.check_output([probe], timeout=10)
        assert reference.startswith(b"SESSION_PASS")
        guest = Path(temp)
        for name in ("whpwiz.exe", "kernelwiz.bin"):
            shutil.copyfile(HOST / name, guest / name)
        with tarfile.open(HOST / "session.tar", "r:") as archive:
            files = {name: archive.extractfile(name).read()
                     for name in ("ld-linux-x86-64.so.2", "libc.so.6")}
        (guest / "session.tar").write_bytes(pack(probe, files))
        for _ in range(3):
            run = subprocess.run([guest / "whpwiz.exe", "session", "--session"], input=b"",
                                 capture_output=True, timeout=30)
            if (run.returncode != 33 or run.stdout or b"KERNELWIZ_PASS" not in run.stderr
                    or not run.stderr.endswith(reference + b"\r\nMODULE_DONE 0x100\r\n")):
                raise RuntimeError((run.returncode, run.stderr[-512:]))
        print(reference.decode().strip(), "matched Linux three times on WHP")


if __name__ == "__main__":
    main()
