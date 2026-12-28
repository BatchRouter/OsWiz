"""Guest profile validation and private frame transport for the setup CD."""
import ctypes
import json
import struct

import setup_profile


def sparse_disk(path):
    """Exclusive creation, only inside this session's private temporary directory."""
    import msvcrt
    from ctypes import wintypes
    with path.open("xb") as drive:
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(drive.fileno()))
        count = wintypes.DWORD()
        # FSCTL_SET_SPARSE. Never allocate a full 64 GiB fallback.
        if not ctypes.windll.kernel32.DeviceIoControl(handle, 0x900C4, None, 0, None, 0,
                                                       ctypes.byref(count), None):
            raise OSError("Temporary storage must support sparse files")
        # Windows CRT truncate may explicitly write tens of GiB of zeroes
        # even to a sparse file. Set the logical EOF directly instead.
        kernel = ctypes.windll.kernel32
        if not kernel.SetFilePointerEx(handle, ctypes.c_longlong(64 << 30), None, 0):
            raise ctypes.WinError()
        if not kernel.SetEndOfFile(handle) or path.stat().st_size != 64 << 30:
            raise OSError("Could not create the sparse test disk")


def read_profile(line, *, save=False, resume=False):
    data = json.loads(line)
    if resume:
        if not save or data != {"mode": "resume"}:
            raise ValueError("A resumed VM must not have a setup profile")
        return None
    if data == {"mode": "preview"}:
        return None
    if (not isinstance(data, dict) or set(data) != {"mode", "name", "locale", "keyboard", "timezone"}
            or data.pop("mode") != ("persistent" if save else "disposable")):
        raise ValueError("Invalid request")
    setup_profile.validate_profile(**data, fresh_blank_vm=True, media_locale="en-US", tiny11=True)
    return data


class Monitor:
    def __init__(self, profile, stream):
        self.profile = profile
        self.stream = stream
        self.stage = "media"

    def send(self, kind, payload):
        if len(payload) > 8 << 20:
            raise ValueError("Frame too large")
        self.stream.sendall(struct.pack("<cI", kind, len(payload)) + payload)

    def report(self, step, message, *, install=None):
        self.stage = message
        data = {"step": step, "message": message}
        if install is not None:
            current, total = install
            if step != 3 or not 1 <= current <= total <= 64:
                raise ValueError("Invalid deployment checkpoint")
            data["install"] = [current, total]
        self.send(b"S", json.dumps(data).encode())

    def configure(self, command, folder, opts, *, state=None, resume=False):
        if opts.get("profile") != "tiny11" or (not self.profile and not resume):
            raise ValueError("Expected reviewed Tiny11 media")
        if resume and (state is None or self.profile):
            raise ValueError("Resume requires an existing disk without setup answers")
        if state is not None and state.resumed is not resume:
            raise ValueError("The VM disk and setup mode do not match")
        # Refuse stale setup answers before editing a launch command. The new
        # volume is also created exclusively, so a later collision is safe.
        if (folder / "answer.img").exists() or (folder / "answer.img").is_symlink():
            raise FileExistsError("Refusing to reuse a previous settings volume")
        if state is None:
            sparse_disk(folder / "test.raw")
            disk = "if=none,id=test,file=test.raw,format=raw"
        else:
            disk = state.drive("disk")
            command[command.index("if=pflash,unit=1,format=raw,file=vars.fd")] = state.drive("variables")
        command.remove("-no-reboot")
        command[command.index("-boot") + 1] = "order=cd" if resume else "order=c,once=d"
        command.extend(["-drive", disk, "-device", "ide-hd,bus=ide.0,drive=test", "-device", "qemu-xhci"])
        if resume:
            self.report(2, "Reopened the saved Windows disk and firmware")
            return
        answer = setup_profile.profile_volume(**self.profile, fresh_blank_vm=True, tiny11=True,
                                              media_locale=opts["locale"], index=opts["index"],
                                              slim=opts["slim"])
        with (folder / "answer.img").open("xb") as f:
            f.write(answer)
        command.extend(["-drive", "if=none,id=profile,file=answer.img,format=raw",
                        "-device", "usb-storage,drive=profile,removable=on"])
        self.report(2, "Attached temporary settings USB and a new " +
                    ("saved" if state else "temporary") + " virtual disk")
