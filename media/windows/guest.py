"""Launch Windows Setup in an isolated Linux QEMU guest with brand-new state."""
import argparse
from contextlib import contextmanager
import hashlib
import itertools
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import time

from prepare import answer, volume


@contextmanager
def regular(path):
    # Refuse special devices before opening and recheck the descriptor.
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"expected regular file: {path}")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("input changed")
        yield stream


def initialize(state, firmware, data):
    state.mkdir(mode=0o700)  # Deliberately never reuse even an empty directory.
    if state.stat().st_mode & 0o077:
        raise ValueError("use a private Linux filesystem with Unix permissions")
    for src, dst in (("OVMF_CODE_4M.secboot.fd", "code.fd"), ("OVMF_VARS_4M.ms.fd", "vars.fd")):
        with regular((firmware / src).resolve(strict=True)) as inp, (state / dst).open("xb") as out:
            shutil.copyfileobj(inp, out)
    with (state / "answer.img").open("xb") as out:
        out.write(data)
    with (state / "fresh.raw").open("xb") as disk:
        disk.truncate(80 * 1024**3)
    (state / "tpm").mkdir(mode=0o700)


def check_state(state):
    """Only reopen a user's own private VM and regular, nonlinked backing files."""
    for folder in (state, state / "tpm"):
        info = folder.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077):
            raise ValueError(f"unsafe VM directory: {folder}")
    files = [state / name for name in ("code.fd", "vars.fd", "fresh.raw")]
    for path in files + list((state / "tpm").iterdir()):
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1):
            raise ValueError(f"unsafe VM backing file: {path}")
    if (state / "fresh.raw").stat().st_size != 80 * 1024**3:
        raise ValueError("unexpected guest disk size")
    if (state / "tpm.sock").exists() or (state / "tpm.sock").is_symlink():
        raise ValueError("TPM socket already exists, check whether this guest is active")


def verify_iso(stream, offset, length, expected):
    """Hash only the sector-aligned DVD extent on the descriptor inherited by QEMU."""
    info = os.fstat(stream.fileno())
    if length is None:
        length = info.st_size - offset
    if (not stat.S_ISREG(info.st_mode) or offset < 0 or length <= 0
            or offset % 2048 or length % 2048 or offset + length > info.st_size):
        raise ValueError("invalid ISO byte range (must be in bounds and 2048-byte aligned)")
    stream.seek(offset)
    remaining = length
    digest = hashlib.sha256()
    while remaining:
        chunk = stream.read(min(remaining, 1024 * 1024))
        if not chunk:
            raise ValueError("truncated ISO")
        digest.update(chunk)
        remaining -= len(chunk)
    if digest.hexdigest() != expected.lower():
        raise ValueError("incorrect ISO SHA-256")
    return length


def verified_answer(path, expected):
    with regular(path) as stream:
        data = stream.read(len(expected) + 1)
    if data != expected:
        raise ValueError("answer image does not match the selected setup profile")
    return data


def command(iso_fd, probe, kvm, vnc_socket=False, iso_offset=0, iso_length=None):
    dvd = []
    if iso_fd is not None:
        raw = {"driver": "raw", "node-name": "dvd", "read-only": True, "offset": iso_offset,
               "file": {"driver": "file", "filename": f"/proc/self/fd/{iso_fd}", "read-only": True}}
        if iso_length is not None:
            raw["size"] = iso_length
        dvd = ["-blockdev", json.dumps(raw), "-device", "ide-cd,bus=ide.2,drive=dvd,id=setup"]
    return [
        os.environ.get("QEMU", "qemu-system-x86_64"),
        "-no-user-config", "-nodefaults", "-nic", "none", "-monitor", "none",
        "-machine", "q35,smm=on", "-accel", "kvm" if kvm else "tcg,thread=single",
        "-cpu", "host" if kvm else "Nehalem", "-m", "4096", "-smp", "2",
        "-global", "driver=cfi.pflash01,property=secure,value=on",
        "-drive", "if=pflash,unit=0,format=raw,readonly=on,file=code.fd",
        "-drive", "if=pflash,unit=1,format=raw,file=vars.fd",
        "-chardev", "socket,id=tpm,path=tpm.sock",
        "-tpmdev", "emulator,id=tpm0,chardev=tpm", "-device", "tpm-crb,tpmdev=tpm0",
        "-device", "VGA",
        "-drive", "if=ide,index=0,file=fresh.raw,format=raw,media=disk",
        *([
            *dvd,
            "-device", "qemu-xhci",
            "-drive", "if=none,id=answer,file=answer.img,format=raw,readonly=on",
            "-device", "usb-storage,drive=answer,removable=on",
            "-boot", "order=c,once=d",
        ] if iso_fd is not None else ["-boot", "order=c"]),
        "-display", "none" if probe or vnc_socket else "sdl",
        *(["-vnc", "unix:screen.sock"] if vnc_socket else []),
        *(["-no-reboot", "-qmp", "unix:control,server=on,wait=off"] if probe else []),
    ]


def wait_socket(proc, path):
    for _ in range(150):
        if proc.poll() is not None:
            raise RuntimeError(f"{proc.args[0]} exited during startup")
        if path.is_socket():
            return
        time.sleep(0.1)
    raise TimeoutError(path)


@contextmanager
def process(args, state, **kwargs):
    proc = subprocess.Popen(args, cwd=state, stdin=subprocess.DEVNULL, **kwargs)
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def probe_boot(vm, state, seconds):
    wait_socket(vm, state / "control")
    with socket.socket(socket.AF_UNIX) as ctl:
        ctl.settimeout(45)
        ctl.connect(str(state / "control"))
        with ctl.makefile("rwb") as stream:
            def request(cmd, **args):
                stream.write(json.dumps({"execute": cmd, "arguments": args}).encode() + b"\n")
                stream.flush()
                while True:
                    reply = json.loads(stream.readline())
                    if "error" in reply:
                        raise RuntimeError(reply["error"])
                    if "return" in reply:
                        return reply["return"]

            print(json.loads(stream.readline())["QMP"]["version"], flush=True)
            request("qmp_capabilities")
            start = time.monotonic()
            for i in itertools.count(1):
                time.sleep(max(0, start + i - time.monotonic()))
                # Only a function key for the UEFI "press any key" prompt.
                if i <= 25 and time.monotonic() - start <= 25:
                    request("send-key", keys=[{"type": "qcode", "data": "f9"}])
                if i in (5, 12, 24, 45, seconds) or i % 60 == 0:
                    name = f"boot-{i:04}.ppm" if seconds is not None else "preview.ppm"
                    request("screendump", filename=name)
                    reads = {(d.get("device") or d.get("node-name") or d.get("qdev")):
                             d["stats"]["rd_bytes"] for d in request("query-blockstats")}
                    print(name, request("query-status")["status"], "read bytes", reads, flush=True)
                if i == seconds or (state / "stop").exists():
                    break
            request("quit")
            vm.wait(timeout=15)


def launch(state, opts, fd=None):
    check_state(state)
    if opts.vnc_socket and os.path.lexists(state / "screen.sock"):
        raise ValueError("display socket already exists")
    with process(["swtpm", "socket", "--tpm2", "--tpmstate", "dir=tpm",
                  "--ctrl", "type=unixio,path=tpm.sock,mode=0600", "--terminate"], state) as tpm:
        wait_socket(tpm, state / "tpm.sock")
        fds = () if fd is None else (fd,)
        probe = opts.probe_seconds or opts.setup_preview
        args = command(fd, probe, opts.kvm, opts.vnc_socket, opts.iso_offset, opts.iso_length)
        with process(args, state, pass_fds=fds) as vm:
            if opts.vnc_socket:
                wait_socket(vm, state / "screen.sock")
                (state / "screen.sock").chmod(0o600)
                print("Private VNC socket", state / "screen.sock", flush=True)
            if probe:
                probe_boot(vm, state, opts.probe_seconds)
            else:
                raise SystemExit(vm.wait())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--install", action="store_true")
    mode.add_argument("--boot", action="store_true")
    parser.add_argument("--iso", type=Path)
    parser.add_argument("--iso-offset", type=int, default=0, help="first byte of the embedded DVD")
    parser.add_argument("--iso-length", type=int, help="DVD size in bytes (default to end of file)")
    parser.add_argument("--answer", type=Path, help="exact packaged FAT12 image for this profile")
    parser.add_argument("--sha256")
    parser.add_argument("--ovmf", type=Path)
    parser.add_argument("--state", type=Path, required=True)
    probe = parser.add_mutually_exclusive_group()
    probe.add_argument("--probe-seconds", type=int)
    probe.add_argument("--setup-preview", action="store_true", help="probe until the state/stop file appears")
    parser.add_argument("--vnc-socket", action="store_true", help="use a private Unix VNC socket instead of SDL")
    parser.add_argument("--kvm", action="store_true")
    parser.add_argument("--image-index", type=int, default=1)
    parser.add_argument("--locale", default="en-US")
    parser.add_argument("--stock", action="store_true")
    opts = parser.parse_args()
    if opts.probe_seconds is not None and not 30 <= opts.probe_seconds <= 2400:
        parser.error("probe duration must be 30 to 2400 seconds")
    state = opts.state.absolute()
    if opts.boot:
        if (opts.iso or opts.sha256 or opts.ovmf or opts.probe_seconds or opts.setup_preview
                or opts.iso_offset or opts.iso_length is not None or opts.answer):
            parser.error("--boot accepts --state, --kvm and --vnc-socket")
        return launch(state, opts)
    if not (opts.iso and opts.iso.suffix.lower() == ".iso" and opts.sha256 and opts.ovmf):
        parser.error("--install requires --iso file.iso, --sha256 and --ovmf")
    data = volume(answer(opts.image_index, opts.locale, not opts.stock))
    with regular(opts.iso) as iso:
        try:
            if opts.answer:
                data = verified_answer(opts.answer, data)
            opts.iso_length = verify_iso(iso, opts.iso_offset, opts.iso_length, opts.sha256)
        except ValueError as exc:
            parser.error(str(exc))
        print("ISO SHA-256", opts.sha256.lower(), "accelerator", "KVM" if opts.kvm else "TCG", flush=True)
        initialize(state, opts.ovmf, data)
        launch(state, opts, iso.fileno())


if __name__ == "__main__":
    main()
