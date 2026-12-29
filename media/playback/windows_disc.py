"""Build a read-only test CD from the verified Windows VLC zip and MP4."""
import argparse
import hashlib
import io
from pathlib import Path
import re
import zipfile

import pycdlib

VLC_SHA = "fcf30850371ad10c9373cc4f0f4501e7dee49e3e9ae9f20c72fb2661a1ca6323"
PREFIX = "vlc-3.0.24/"
SCRIPT = r"""@echo off
setlocal
set "OWDIR=%TEMP%\OsWizVideo"
mkdir "%OWDIR%" || exit /b 2
set "OSWIZ_VLC_RESULT=%OWDIR%\stats"
set "LOG=%OWDIR%\player.log"
>COM1 echo OW_VLC_START
if exist "%~dp0mode.exe" (
    "%~dp0mode.exe" --temporary-1080p
    if errorlevel 1 (>COM1 echo OW_VLC_ORIGINAL_SIZE) else (>COM1 echo OW_VLC_MODE_OK)
)
start "" /wait "%~dp0vlc.exe" --ignore-config --no-qt-privacy-ask --no-one-instance --stats --extraintf=luaintf --lua-intf=owprobe --no-play-and-exit --no-play-and-pause --no-repeat --no-loop --no-video-title-show --no-audio --no-metadata-network-access --avcodec-hw=none --codec=avcodec --file-logging --logfile="%LOG%" -vvv "%~dp0video.mp4"
set "VLC_STATUS=%ERRORLEVEL%"
>COM1 echo OW_VLC_EXIT %VLC_STATUS%
if exist "%OSWIZ_VLC_RESULT%" type "%OSWIZ_VLC_RESULT%">COM1
if not "%VLC_STATUS%"=="0" goto fail
findstr /b /c:"DONE " "%OSWIZ_VLC_RESULT%" >nul || goto fail
findstr /c:"EOF reached" "%LOG%" >nul || goto fail
findstr /c:"using video decoder module" "%LOG%" | findstr /c:"avcodec" >nul || goto fail
for %%M in (direct3d11 direct3d9 glwin32 wingdi) do (
    findstr /c:"using vout display module" "%LOG%" | findstr /c:"%%M" >nul && echo OW_VLC_OUTPUT %%M>COM1
)
echo OW_VLC_COMPLETE>COM1
exit /b 0
:fail
echo OW_VLC_FAILURE>COM1
exit /b 1
"""


def build(archive, video, sha, target, *, fullscreen=False, mode=None, gdi=False, provider=None):
    if target.suffix.lower() != ".iso" or not re.fullmatch("[a-f0-9]{64}", sha):
        raise ValueError("Expected a new ISO path and SHA-256")
    raw = archive.read_bytes()
    clip = video.read_bytes()
    if hashlib.sha256(raw).hexdigest() != VLC_SHA or hashlib.sha256(clip).hexdigest() != sha:
        raise ValueError("Unexpected VLC archive or clip")
    files = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as zipped:
        for record in zipped.infolist():
            if not record.is_dir():
                name = record.filename
                if not name.startswith(PREFIX):
                    raise ValueError("Unexpected VLC layout")
                files[name[len(PREFIX):]] = zipped.read(record)
    files["video.mp4"] = clip
    script = SCRIPT
    if fullscreen:
        script = script.replace("--ignore-config", "--ignore-config --fullscreen --no-qt-fs-controller")
    if gdi:
        script = script.replace("--ignore-config", "--ignore-config --vout=wingdi")
    if mode is not None:
        helper = mode.read_bytes()
        if not fullscreen or not 1 <= len(helper) <= 512 << 10 or not helper.startswith(b"MZ"):
            raise ValueError("Expected the local 1080p helper in fullscreen mode")
        files["mode.exe"] = helper
    files["run.cmd"] = script.replace("\n", "\r\n").encode("ascii")
    if provider is not None:
        if fullscreen or gdi or mode is not None:
            raise ValueError("The live video provider controls its own output")
        exe = provider.read_bytes()
        if not 1024 <= len(exe) <= 4 << 20 or not exe.startswith(b"MZ") or b"OW_VIDEO_" not in exe:
            raise ValueError("Expected the dedicated sample provider")
        del files["run.cmd"]
        files["OWVIDEO.EXE"] = exe
    files["lua/intf/owprobe.lua"] = Path(__file__).with_name("owprobe.lua").read_bytes()
    cd = pycdlib.PyCdlib()
    cd.new(interchange_level=3, joliet=3, vol_ident="OWVIDEO" if provider else "OWVLC")
    try:
        # Windows reads the original VLC filenames from Joliet. Give every
        # primary ISO entry a unique short name independently of those names.
        dirs = {"": ""}
        for i, (name, data) in enumerate(sorted(files.items())):
            parent = ""
            for piece in name.split("/")[:-1]:
                path = parent + "/" + piece
                if path not in dirs:
                    dirs[path] = dirs[parent] + f"/D{len(dirs):05}"
                    cd.add_directory(dirs[path], joliet_path=path)
                parent = path
            cd.add_fp(io.BytesIO(data), len(data), iso_path=dirs[parent] + f"/F{i:05}.BIN;1",
                      joliet_path="/" + name)
        with target.open("xb") as out:
            cd.write_fp(out, blocksize=4 << 20)
    finally:
        cd.close()
    with target.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("video", type=Path)
    parser.add_argument("sha256")
    parser.add_argument("output", type=Path)
    parser.add_argument("--fullscreen", action="store_true")
    parser.add_argument("--gdi", action="store_true", help="Request VLC's Windows GDI output")
    parser.add_argument("--provider", type=Path, help="Local live player build for the separate video lab")
    parser.add_argument("--mode", type=Path, help="Local build of mode.c for the disposable lab only")
    args = parser.parse_args()
    print("OSWIZ_WINDOWS_VLC_DISC", build(args.archive, args.video, args.sha256, args.output,
                                         fullscreen=args.fullscreen, mode=args.mode, gdi=args.gdi,
                                         provider=args.provider))
