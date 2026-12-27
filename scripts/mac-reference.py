"""Prepare Apple's sample VM project from an explicitly supplied local archive.

No VM creation, installer invocation, download or change to a user's Mac.
"""
import argparse
import hashlib
import io
from pathlib import Path
import platform
import shutil
import subprocess
import zipfile

EXPECTED = "6f59fe7e8e6d8eef98832f4e7b82556707f9a17e1d4c78c0d0b1c3daa8783a15"
PROJECT = "macOSVirtualMachineSampleApp.xcodeproj"
SCHEMES = ("InstallationTool-Swift", "macOSVirtualMachineSampleApp-Swift")


def prepare(archive, directory):
    # Check and consume the same bytes. This digest identifies the reviewed
    # sample version. It is not a vendor signature or an OS media digest.
    if not archive.is_file() or archive.stat().st_size > 2 << 20:
        raise ValueError("Supply the small Apple sample source ZIP, not an IPSW")
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != EXPECTED:
        raise ValueError("Unreviewed Apple project version")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        for scheme in SCHEMES:
            if f"{PROJECT}/xcshareddata/xcschemes/{scheme}.xcscheme" not in names:
                raise ValueError(f"No {scheme} scheme")
        directory.mkdir(mode=0o700)
        z.extractall(directory)
    print("Verified sample source, including both Swift schemes")
    return directory / PROJECT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    project = prepare(args.archive, args.out)
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        print("SKIP macOS boot requires a compatible Apple silicon Mac.")
        return
    if not shutil.which("xcodebuild"):
        raise SystemExit("Install compatible Xcode to examine the Apple project")
    if (Path.home() / "VM.bundle").exists():
        raise SystemExit("Existing VM.bundle detected. Leave it untouched.")
    subprocess.run(["xcodebuild", "-list", "-project", project], check=True)
    print("Project inspected. No download, installation or VM boot performed.")


if __name__ == "__main__":
    main()
