"""Stage the optional RemoteApp overlay from trusted Ubuntu 24.04 amd64 inputs."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
LIB = Path("usr/lib/x86_64-linux-gnu")
CLIENT = Path("usr/bin/xfreerdp3")
# Ubuntu 3.33.1+dfsg-0ubuntu0.24.04.1
PINS = {
    CLIENT: "61590875d2617fe01293a08fc6d0ffe4959690d3c2db059755db8cb5a2b86ede",
    LIB / "libfreerdp-client3.so.3": "a16ce1bdfd2fa2852c923a9600c6a3fa9edfbc3f154f5229474cf7ef9d856851",
    LIB / "libfreerdp3.so.3": "7a8f8290ae42dd8ace1f820bceec37f6c10ed66da3ef3dd3de52209990ccd38a",
    LIB / "libwinpr3.so.3": "a942ecbd3a56bf15c0b5af74ab288820bb7c1a118e8885292fa3f1160b8ae709",
}


def desktop(app, name, icon, category):
    return f"""[Desktop Entry]
Type=Application
Name={name} (Windows)
Exec=/usr/bin/oswiz-winapp open {app}
TryExec=/usr/bin/xfreerdp3
Icon={icon}
Terminal=false
StartupWMClass=oswiz-win-{app}
Categories={category};
Actions=Check;

[Desktop Action Check]
Name=Check Windows app setup
Exec=/usr/bin/oswiz-winapp check {app}
"""


def launchers(root):
    launcher = root / "usr/bin/oswiz-winapp"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.write_text((HERE / launcher.name).read_text())
    launcher.chmod(0o755)
    apps = root / "usr/share/applications"
    apps.mkdir(parents=True, exist_ok=True)
    for app, name, icon, category in (
        ("notepad", "Notepad", "accessories-text-editor", "Utility"),
        ("mspaint", "Paint", "applications-graphics", "Graphics"),
    ):
        (apps / f"oswiz-win-{app}.desktop").write_text(desktop(app, name, icon, category))


def stage(source, root):
    runtime = Path(os.environ["LAB"]).resolve() / "real/xruntime/root"
    paths = [runtime / LIB, source / LIB, source / LIB / "pulseaudio"]
    env = dict(PATH="/usr/bin:/bin", LC_ALL="C", LD_LIBRARY_PATH=":".join(map(str, paths)))
    files = {CLIENT: source / CLIENT}
    if hashlib.sha256(files[CLIENT].read_bytes()).hexdigest() != PINS[CLIENT]:
        raise ValueError("Unexpected FreeRDP client")
    listing = subprocess.check_output(["ldd", files[CLIENT]], env=env, text=True)
    for line in listing.splitlines():
        if "not found" in line:
            raise RuntimeError(line)
        if match := re.search(r"=> (/\S+) ", line):
            path = Path(match.group(1))
            files[LIB / path.name] = path
    for target, digest in PINS.items():
        if hashlib.sha256(files[target].read_bytes()).hexdigest() != digest:
            raise ValueError(f"Unexpected digest for {target}")
    root.mkdir()
    launchers(root)
    for target, path in files.items():
        (root / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, root / target)
    (root / CLIENT).chmod(0o755)
    # Check that the copied client loads without contacting a server.
    env.update(HOME=str(root), LD_LIBRARY_PATH=str(root / LIB))
    subprocess.run([root / CLIENT, "/version"], env=env, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="trusted extracted package tree")
    parser.add_argument("overlay", type=Path, help="new directory for OSWIZ_REMOTEAPP_OVERLAY")
    args = parser.parse_args()
    stage(args.source.resolve(strict=True), args.overlay.absolute())
