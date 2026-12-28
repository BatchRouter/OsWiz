"""Start a new persistent Windows VM from a private OsWiz ISO on Linux."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from prepare import answer, volume

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from disc import Disc


def install(opts):
    state = opts.state.absolute()
    if os.path.lexists(state) or not state.parent.is_dir():
        raise ValueError("Choose a new state directory in an existing private parent")
    if opts.iso.suffix.lower() != ".iso":
        raise ValueError("Expected an OsWiz .iso file")
    with Disc(opts.iso) as cd:
        dvd, packed, profile = cd.windows(opts.sha256)
        index, locale, slim = profile["index"], profile["locale"], profile["slim"]
        if packed is not None and packed != volume(answer(index, locale, slim)):
            raise ValueError("Packaged answer image differs from the supported profile")
        # Only the small guest USB image is staged. guest.py verifies the inner
        # DVD digest against the inherited QEMU descriptor before creating state.
        with tempfile.TemporaryDirectory(prefix="oswiz-answer-", dir=state.parent) as tmp:
            image = Path(tmp) / "answer.img"
            if packed is not None:
                with image.open("xb") as target:
                    target.write(packed)
            args = [
                sys.executable, "-B", str(HERE / "guest.py"), "--install",
                "--state", str(state), "--ovmf", str(opts.ovmf.absolute()),
                "--iso", str(cd.path), "--iso-offset", str(dvd.start),
                "--iso-length", str(dvd.length), "--sha256", opts.sha256,
                *(["--dvd-answer"] if packed is None else ["--answer", str(image)]),
                "--image-index", str(index), "--locale", locale,
            ]
            if not slim:
                args.append("--stock")
            if opts.kvm:
                args.append("--kvm")
            if opts.vnc_socket:
                args.append("--vnc-socket")
            if opts.wait_viewer:
                args.append("--wait-viewer")
            cd.unchanged()
            return subprocess.run(args, check=False).returncode


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--install", action="store_true", required=True)
    parser.add_argument("--iso", required=True, type=Path, help="trusted private OsWiz ISO")
    parser.add_argument("--sha256", required=True, help="trusted SHA-256 of the embedded Windows DVD")
    parser.add_argument("--ovmf", required=True, type=Path)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--kvm", action="store_true")
    parser.add_argument("--vnc-socket", action="store_true")
    parser.add_argument("--wait-viewer", action="store_true",
                        help="wait for a viewer on --vnc-socket before the DVD boot prompt")
    opts = parser.parse_args(argv)
    if opts.wait_viewer and not opts.vnc_socket:
        parser.error("--wait-viewer requires --vnc-socket")
    try:
        return install(opts)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
