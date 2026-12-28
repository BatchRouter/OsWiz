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
    if data is not None:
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


def app_devices(tools_fd=None):
    devices = ["-device", "virtio-serial-pci,id=wzfbus",
               "-chardev", "socket,id=wzf,path=windows-wzf.sock,server=on,wait=off",
               "-device", "virtserialport,bus=wzfbus.0,chardev=wzf,name=org.oswiz.windows.0"]
    if tools_fd is not None:
        devices.extend(["-drive", f"if=ide,index=2,media=cdrom,format=raw,readonly=on,file=/proc/self/fd/{tools_fd}"])
    return devices


def command(iso_fd, probe, kvm, vnc_socket=False, iso_offset=0, iso_length=None, wait_viewer=False,
            *, dvd_answer=False, app_port=False, tools_fd=None):
    if (app_port and (iso_fd is not None or probe)) or (tools_fd is not None and not app_port):
        raise ValueError("Guest app devices require --boot and --app-port")
    if wait_viewer and (probe or not vnc_socket):
        raise ValueError("--wait-viewer requires a persistent --vnc-socket session")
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
        *(app_devices(tools_fd) if app_port else []),
        *([
            *dvd,
            *([] if dvd_answer else [
                "-device", "qemu-xhci",
                "-drive", "if=none,id=answer,file=answer.img,format=raw,readonly=on",
                "-device", "usb-storage,drive=answer,removable=on",
            ]),
            "-boot", "order=c,once=d",
        ] if iso_fd is not None else ["-boot", "order=c"]),
        "-display", "none" if probe or vnc_socket else "sdl",
        *(["-vnc", "unix:screen.sock"] if vnc_socket else []),
        *(["-no-reboot"] if probe else []),
        *(["-S"] if wait_viewer else []),
        *(["-qmp", "unix:control,server=on,wait=off"] if probe or wait_viewer else []),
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


def pin_display(path):
    """Keep the original inode alive until QEMU stops, even if its path changes."""
    fd = os.open(path, os.O_PATH | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("unexpected display socket")
        os.chmod(f"/proc/self/fd/{fd}", 0o600)
        return fd
    except BaseException:
        os.close(fd)
        raise


@contextmanager
def virtual_machine(args, state, fds, vnc, app_port=False):
    paths = []
    if vnc:
        paths.append(state / "screen.sock")
    if app_port:
        paths.append(state / "windows-wzf.sock")
    if any(os.path.lexists(path) for path in paths):
        raise ValueError("display socket already exists")
    pins = {}
    try:
        with process(args, state, pass_fds=fds) as vm:
            for path in paths:
                wait_socket(vm, path)
                pins[path] = pin_display(path)
            if app_port:
                print("Private Windows app socket", paths[-1], flush=True)
            yield vm
    finally:
        for path, pinned in pins.items():
            if pinned is None:
                continue
            # QEMU 8.2 can leave its Unix VNC socket behind on a clean exit.
            # Only unlink our own socket in the checked private directory.
            try:
                if vm.poll() is not None and os.path.samestat(os.fstat(pinned), path.lstat()):
                    path.unlink()
            except FileNotFoundError:
                pass
            finally:
                os.close(pinned)


def qmp_message(stream):
    data = stream.readline()
    if not data:
        raise RuntimeError("QEMU closed its control connection")
    reply = json.loads(data)
    if "error" in reply:
        raise RuntimeError(reply["error"])
    return reply


def qmp_request(stream, cmd, **args):
    stream.write(json.dumps({"execute": cmd, "arguments": args}).encode() + b"\n")
    stream.flush()
    while True:
        reply = qmp_message(stream)
        if "return" in reply:
            return reply["return"]


def start_when_viewed(stream):
    # Announce readiness only after event delivery is enabled. A bare socket
    # connection is not a viewer: wait for the full RFB initialization.
    print("OSWIZ_WINDOWS_WAITING", flush=True)
    while qmp_message(stream).get("event") != "VNC_INITIALIZED":
        pass
    qmp_request(stream, "cont")
    print("OSWIZ_WINDOWS_CONNECTED", flush=True)


def control_boot(vm, state, seconds, wait_viewer):
    wait_socket(vm, state / "control")
    with socket.socket(socket.AF_UNIX) as ctl:
        ctl.settimeout(45)
        ctl.connect(str(state / "control"))
        with ctl.makefile("rwb") as stream:
            print(qmp_message(stream)["QMP"]["version"], flush=True)
            qmp_request(stream, "qmp_capabilities")
            if wait_viewer:
                ctl.settimeout(None)
                print("Private VNC socket", state / "screen.sock", flush=True)
                start_when_viewed(stream)
                return
            start = time.monotonic()
            for i in itertools.count(1):
                time.sleep(max(0, start + i - time.monotonic()))
                # Only a function key for the UEFI "press any key" prompt.
                if i <= 25 and time.monotonic() - start <= 25:
                    qmp_request(stream, "send-key", keys=[{"type": "qcode", "data": "f9"}])
                if i in (5, 12, 24, 45, seconds) or i % 60 == 0:
                    name = f"boot-{i:04}.ppm" if seconds is not None else "preview.ppm"
                    qmp_request(stream, "screendump", filename=name)
                    reads = {(d.get("device") or d.get("node-name") or d.get("qdev")):
                             d["stats"]["rd_bytes"] for d in qmp_request(stream, "query-blockstats")}
                    print(name, qmp_request(stream, "query-status")["status"], "read bytes", reads, flush=True)
                if i == seconds or (state / "stop").exists():
                    break
            qmp_request(stream, "quit")
            vm.wait(timeout=15)


def probe_boot(vm, state, seconds):
    control_boot(vm, state, seconds, False)


def launch(state, opts, fd=None, tools_fd=None):
    check_state(state)
    if opts.vnc_socket and os.path.lexists(state / "screen.sock"):
        raise ValueError("display socket already exists")
    if opts.wait_viewer and os.path.lexists(state / "control"):
        raise ValueError("control socket already exists")
    with process(["swtpm", "socket", "--tpm2", "--tpmstate", "dir=tpm",
                  "--ctrl", "type=unixio,path=tpm.sock,mode=0600", "--terminate"], state) as tpm:
        wait_socket(tpm, state / "tpm.sock")
        fds = tuple(f for f in (fd, tools_fd) if f is not None)
        probe = opts.probe_seconds or opts.setup_preview
        args = command(fd, probe, opts.kvm, opts.vnc_socket, opts.iso_offset, opts.iso_length,
                       opts.wait_viewer, dvd_answer=opts.dvd_answer, app_port=opts.app_port, tools_fd=tools_fd)
        with virtual_machine(args, state, fds, opts.vnc_socket, opts.app_port) as vm:
            if opts.vnc_socket and not opts.wait_viewer:
                print("Private VNC socket", state / "screen.sock", flush=True)
            if probe:
                probe_boot(vm, state, opts.probe_seconds)
            else:
                if opts.wait_viewer:
                    control_boot(vm, state, None, True)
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
    parser.add_argument("--dvd-answer", action="store_true", help="use only the answer on the Tiny11 DVD")
    parser.add_argument("--sha256")
    parser.add_argument("--ovmf", type=Path)
    parser.add_argument("--state", type=Path, required=True)
    probe = parser.add_mutually_exclusive_group()
    probe.add_argument("--probe-seconds", type=int)
    probe.add_argument("--setup-preview", action="store_true", help="probe until the state/stop file appears")
    parser.add_argument("--vnc-socket", action="store_true", help="use a private Unix VNC socket instead of SDL")
    parser.add_argument("--wait-viewer", action="store_true",
                        help="hold a persistent --vnc-socket VM at reset until a viewer initializes")
    parser.add_argument("--kvm", action="store_true")
    parser.add_argument("--app-port", action="store_true", help="expose a private WZF1/WZN1 socket for an installed guest")
    parser.add_argument("--app-tools", type=Path, help="read-only guest tool CD on --boot with --app-port")
    parser.add_argument("--app-tools-sha256", help="expected SHA-256 of the entire tool CD")
    parser.add_argument("--image-index", type=int, default=1)
    parser.add_argument("--locale", default="en-US")
    parser.add_argument("--stock", action="store_true")
    opts = parser.parse_args()
    if opts.wait_viewer and (not opts.vnc_socket or opts.setup_preview or opts.probe_seconds is not None):
        parser.error("--wait-viewer requires --vnc-socket and cannot be used with a probe or preview")
    if opts.probe_seconds is not None and not 30 <= opts.probe_seconds <= 2400:
        parser.error("probe duration must be 30 to 2400 seconds")
    state = opts.state.absolute()
    if (opts.app_port and not opts.boot) or (
            (opts.app_tools or opts.app_tools_sha256) and not (opts.app_port and opts.app_tools
                                                              and opts.app_tools_sha256)):
        parser.error("Use --boot --app-port and pair optional --app-tools with --app-tools-sha256")
    if opts.boot:
        if (opts.iso or opts.sha256 or opts.ovmf or opts.probe_seconds or opts.setup_preview
                or opts.iso_offset or opts.iso_length is not None or opts.answer or opts.dvd_answer):
            parser.error("Installation and probe options are not valid for --boot")
        if opts.app_tools:
            if opts.app_tools.suffix.lower() != ".iso":
                parser.error("Expected a guest tools ISO")
            with regular(opts.app_tools) as tools:
                verify_iso(tools, 0, None, opts.app_tools_sha256)
                return launch(state, opts, tools_fd=tools.fileno())
        return launch(state, opts)
    if not (opts.iso and opts.iso.suffix.lower() == ".iso" and opts.sha256 and opts.ovmf):
        parser.error("--install requires --iso file.iso, --sha256 and --ovmf")
    if opts.dvd_answer and (opts.answer or not opts.stock or opts.image_index != 1):
        parser.error("--dvd-answer requires --stock, index 1 and no USB answer")
    data = None if opts.dvd_answer else volume(answer(opts.image_index, opts.locale, not opts.stock))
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
