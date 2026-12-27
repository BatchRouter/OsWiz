"""Local Windows menu for the test images kept by tests/packaged.py."""
import hashlib
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
VERSIONS = ("shellwiz keywiz filewiz termwiz sortwiz startwiz storewiz bootwiz "
            "awz bwiz cwz dwz gwz hwz mwz srw swz twz wwz zwz").split()
CASES = [
    ("ShellWiz commands and settings help", "shellwiz --help"),
    ("KeyWiz self-check", "keywiz --self-check"),
    ("GrepWiz search", "gwz --threads 1 KernelWiz message.txt"),
    ("GrepWiz case-insensitive search", "gwz --threads 1 -i hello message.txt"),
    ("HashWiz BLAKE3", "hwz hash --jobs 1 message.txt empty.txt"),
    ("HashWiz SHA-256 of its own executable", "hwz hash --jobs 1 --algorithm sha256 hwz"),
]


def run(command, hashes):
    app, *args = command.split()
    folder = ROOT / app
    for name in ("kernelwiz.bin", "whpwiz.exe", "program.tar"):
        path = folder / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != hashes[app + "/" + name]:
            raise RuntimeError(f"Local checksum mismatch for {app}/{name}")
    result = subprocess.run([folder / "whpwiz.exe", "package", *args], cwd=folder,
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=14)
    out = result.stdout
    report = re.search(rb"\r\nMODULE_OUTPUT (\d+)\r\n(.*)\r\nMODULE_DONE 0x100\r\n\Z", out, re.S)
    if (result.returncode != 33 or not report or b"\r\nKERNELWIZ_PASS\r\n" not in out
            or b" ring=3\r\n" not in out or int(report[1]) != len(report[2])):
        raise RuntimeError(f"{command} failed on WHP. {out[-220:]!r} {result.stderr[-160:]!r}")
    print(report[2].decode("ascii").rstrip() or "Completed successfully with exit code 0.")


def main():
    hashes = {name: sha for sha, name in (line.split("  ", 1) for line in
              (ROOT / "SHA256SUMS").read_text().splitlines())}
    print("KernelWiz  /  x86-64 on Windows Hypervisor Platform")
    print("Each command boots a fresh diskless VM with the original Linux executable.")
    print("These are console tests. Use Start-OsWiz for the graphical desktop.")
    check = sys.argv[1:] == ["--check"]
    while True:
        if not check:
            print("\n  0  Check all 20 executable versions")
            for number, (label, _) in enumerate(CASES, 1):
                print(f"  {number}  {label}")
            print("  Q  Quit")
        choice = "all" if check else input("\nChoose a test > ").strip().lower()
        if choice == "q":
            return
        if choice in ("0", "all"):
            for name in VERSIONS:
                run(name + " --version", hashes)
        for i, (_, command) in enumerate(CASES, 1):
            if choice in (str(i), "all"):
                print("\n$ " + command)
                run(command, hashes)
        if check:
            return


if __name__ == "__main__":
    main()
