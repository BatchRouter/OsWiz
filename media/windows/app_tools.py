"""Package the optional Windows app provider and a private copy of vioserial. No installation."""
import argparse
import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
import stat
import tempfile

# Fedora virtio-win 0.1.302-1, vioserial/w11/amd64. Both files checked
# against this catalog with Windows SDK signtool verify /kp /c.
DRIVER = {
    "vioser.cat": "5ef0e1163ec107405daca1c1703c84c886b114905d086c93cd4eddecd73a4e19",
    "vioser.inf": "a7bb3cc2482e0e4df281b506efb85ad4c76dd8d5a1522e480e9da354568006c0",
    "vioser.sys": "a58268785ae06015e70299d75ee1da1a8032c3cf6acbd1fb7bf8a3ff93edc221",
}
README = b"""OsWiz guest tools for the isolated Windows 11 LTSC x64 lab VM only.\r
There is no autorun. Do not install this driver on your host computer.\r
In guest Device Manager select the VirtIO serial controller, then Update driver.\r
Use Browse my computer and select this CD. Verify the signed Red Hat driver.\r
After the Linux bridge says WZF1_BRIDGE_READY run from this CD in the VM\r
Run SHOWAPPS.CMD and choose L for the ShellWiz launcher. Keep it open.\r
The other choices open a fixed set of apps for older desktop kits.\r
For the original single-editor mode use this command.\r
\r
    OSWIZ.EXE --guest-notepad\r
\r
This launches a temporary classic Notepad. Use test input only.\r
Closing it or losing the connection discards edits. No clipboard or file transfer.\r
The alternate --guest-port flag opens only the two native test controls.\r
"""

# Only literal aliases reach the provider. No autorun or driver installation.
MENU = b"""@echo off
setlocal
title OsWiz guest applications
echo Open temporary Windows applications in ShellWiz
echo.
echo L   Link to ShellWiz and open apps from Linux
echo.
echo 1   Notepad
echo 2   Character Map
echo 3   Notepad and Character Map
echo Q   Exit
echo.
echo Edits are discarded on close. Use test data only.
"%SystemRoot%\\System32\\choice.exe" /C 123LQ /N /M "Select an option  "
if errorlevel 5 exit /b 0
if errorlevel 4 goto link
if errorlevel 3 goto both
if errorlevel 2 goto characters
if not errorlevel 1 exit /b 0
"%~dp0OSWIZ.EXE" --guest-selected notepad
goto done
:characters
"%~dp0OSWIZ.EXE" --guest-selected charmap
goto done
:both
"%~dp0OSWIZ.EXE" --guest-selected notepad charmap
goto done
:link
echo Keep this window open. Press F12 in OsWiz, then choose a Windows app.
"%~dp0OSWIZ.EXE" --guest-launcher
:done
if errorlevel 1 pause
""".replace(b"\n", b"\r\n")


def read_pin(path, digest):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= 16 << 20:
        raise ValueError(f"Expected a small regular guest file {path.name}")
    contents = path.read_bytes()
    if not re.fullmatch("[a-fA-F0-9]{64}", digest) or hashlib.sha256(contents).hexdigest() != digest.lower():
        raise ValueError(f"Unexpected digest for {path.name}")
    return contents


def build(provider, provider_sha256, driver, output):
    import pycdlib
    if output.suffix.lower() != ".iso" or os.path.lexists(output):
        raise ValueError("Choose a new ISO destination")
    files = {name.upper(): read_pin(driver / name, digest) for name, digest in DRIVER.items()}
    files["OSWIZ.EXE"] = read_pin(provider, provider_sha256)
    files["README.TXT"] = README
    files["SHOWAPPS.CMD"] = MENU
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "tools.iso"
        image = pycdlib.PyCdlib()
        image.new(vol_ident="OSWIZTOOLS")
        for name, data in files.items():
            image.add_fp(BytesIO(data), len(data), iso_path="/" + name + ";1")
        image.write(str(stage))
        image.close()
        check = pycdlib.PyCdlib()
        check.open(str(stage))
        try:
            for name, data in files.items():
                target = BytesIO()
                check.get_file_from_iso_fp(target, iso_path="/" + name + ";1")
                if target.getvalue() != data:
                    raise ValueError(f"Tool CD readback failed for {name}")
        finally:
            check.close()
        digest = hashlib.sha256(stage.read_bytes()).hexdigest()
        os.link(stage, output)
    return digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--provider", type=Path, required=True)
    parser.add_argument("--provider-sha256", required=True)
    parser.add_argument("--driver", type=Path, required=True, help="Local virtio-win vioserial/w11/amd64 directory")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(build(args.provider, args.provider_sha256, args.driver, args.output), args.output.name)
    except (ImportError, ValueError, OSError) as exc:
        parser.error(str(exc))
