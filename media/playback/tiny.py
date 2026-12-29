"""Compare the VLC CD on an enrolled offline Tiny11 lab under WHPX."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

MEDIA = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(MEDIA), str(MEDIA / "windows")]
import installed_apps
from preview_locks import locked_file
import setup_host
import setup_state
import vm_library
import whpx


def command(qemu, state, tools, disc, folder, *, live=False):
    cmd = installed_apps.windows_command(qemu, state, tools, display="none" if live else "sdl",
                                         temporary_folder=folder)
    cmd[cmd.index("VGA")] = "VGA,xres=1920,yres=1080,vgamem_mb=32"
    cmd[cmd.index("-serial") + 1] = "file:bench.log"
    cmd[cmd.index("-name") + 1] = "Tiny11 - separate VLC comparison"
    cmd.extend(["-drive", "media=cdrom,format=raw,if=ide,index=3,readonly=on,file="
                + str(disc).replace(",", ",,")])
    if (cmd[cmd.index("-nic") + 1] != "none" or state.drive("disk") + ",snapshot=on" not in cmd
            or state.drive("disk") in cmd or str(state.variables) in str(cmd)):
        raise ValueError("Unexpected preview devices")
    return cmd


def measurements(path):
    with path.open("rb") as stream:
        raw = stream.read(16384).decode("ascii", "ignore")
    return [s for s in raw.splitlines() if re.fullmatch(
        r"(?:OW_VLC_[A-Z_]+(?: [a-z0-9]+)?|OW_VIDEO_[A-Z_]+(?: [0-9]+)?|READY|(?:FIRST|DONE|FAIL reason=[a-z_]+) "
        r"decoded=\d+ displayed=\d+ lost=\d+(?: elapsed_ms=\d+)?)", s)]


def run(args, *, relay=None):
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu or os.name != "nt":
        raise RuntimeError("Requires Windows with WHPX and SDL")
    build = vm_library.read(args.library, args.build)
    pin = vm_library.kit_pin("TOOLS")
    ready = args.library / f"Ready-Preview-{build.iso}-{pin}"
    if relay is not None:
        ready = args.prepared
        if args.video_tools_sha256 == pin or args.library in ready.parents:
            raise ValueError("Use a separate video preview and its own tools")
        pin = args.video_tools_sha256
    flash = whpx.uefi.firmware(args.kit / "firmware", reader="preview")
    split = whpx.uefi.READER_FIRMWARE[0][1]
    tools_path = args.kit / "Advanced/OsWiz-Tools.iso" if relay is None else args.video_tools
    with locked_file(tools_path) as path, locked_file(args.disc) as cd, \
            tempfile.TemporaryDirectory(prefix="ov-") as tmp:
        if shutil.disk_usage(tmp).free < 6 << 30:
            raise RuntimeError("Use a temporary volume with at least 6 GiB free")
        tools = installed_apps.tools_image(path, pin)
        with cd.open("rb") as source:
            source.seek(16 * 2048 + 40)
            if source.read(32).rstrip() != (b"OWVLC" if relay is None else b"OWVIDEO"):
                raise ValueError("Expected a VLC comparison disc")
            source.seek(0)
            if hashlib.file_digest(source, "sha256").hexdigest() != args.sha256:
                raise ValueError("Unexpected sample disc checksum")
        folder = Path(tmp) / "vm"
        setup_state._mkdir(folder)
        if not setup_state._private(folder, True) or len(str(folder / "provider.sock").encode()) >= 108:
            raise ValueError("Choose a shorter private temp directory")
        log = folder / "bench.log"
        (folder / "code.fd").write_bytes(flash[split:])
        with setup_state.session(ready, resume=True, read_only_preview=True,
                                 iso_sha256=build.iso, dvd_sha256=build.dvd,
                                 variables=bytes(flash[:split]), code_sha256=hashlib.sha256(flash[split:]).hexdigest(),
                                 preview_tools_sha256=pin) as state:
            cmd = command(qemu, state, tools, cd, folder, live=relay is not None)
            print("Separate offline Tiny11 lab. Temporary Administrator session. Changes are discarded.")
            with whpx.process(cmd, folder, log, "VLC comparison", interactive=True) as (session, _), \
                    setup_host.cable(folder / "provider.sock") as peer:
                devices = [d["inserted"] for d in session.request("query-block") if d.get("inserted")]
                sizes = sorted(d["image"]["virtual-size"] for d in devices if d["ro"])
                expected = sorted([len(flash) - split, tools.stat().st_size, cd.stat().st_size])
                if (len(devices) != 5 or sizes != expected
                        or not any(not d["ro"] and d["drv"] == "qcow2"
                                   and d["image"]["virtual-size"] == setup_state.DISK_BYTES for d in devices)):
                    raise ValueError("Missing temporary Windows overlay or read-only media")
                session.request("cont")
                if relay is not None:
                    return relay(session, peer, log)
                print(r"Inside Tiny11, press Win+R and run E:\run.cmd once. Leave Sysprep alone.", flush=True)
                count = 0
                done = None
                start = time.monotonic()
                while session.vm.poll() is None:
                    now = time.monotonic()
                    if log.is_file():
                        lines = measurements(log)
                        for line in lines[count:]:
                            print(line, flush=True)
                            if line in ("OW_VLC_COMPLETE", "OW_VLC_FAILURE"):
                                done = now
                        count = len(lines)
                    if ((done and now - done > 4) or now - start > 480
                            or shutil.disk_usage(tmp).free < 3 << 30):
                        print("Requesting shutdown of the disposable guest.", flush=True)
                        session.request("system_powerdown")
                        break
                    time.sleep(.25)
                shutdown = None
                for message in session.vm.stdout:
                    event = json.loads(message)
                    if event.get("event") == "SHUTDOWN":
                        shutdown = event.get("data", {}).get("reason")
                if session.vm.wait(timeout=10) or not log.exists() or shutdown != "guest-shutdown":
                    raise RuntimeError("Preview exited without a confirmed guest shutdown")
                lines = measurements(log)
                if not ("OW_VLC_COMPLETE" in lines and "OW_VLC_EXIT 0" in lines and
                        any(s.startswith("DONE ") for s in lines)):
                    raise RuntimeError("No complete playback record")
                print("Verified playback and clean guest shutdown.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("library", "kit", "disc"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--build", required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--temporary-audit-preview", action="store_true", required=True)
    run(parser.parse_args())
