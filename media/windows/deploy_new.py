"""Deploy a Tiny11 image into a brand-new private OsWiz virtual disk, offline."""
import argparse
import hashlib
from io import BytesIO
import os
from pathlib import Path
import secrets
import select
import shutil
import socket
import sys
import tempfile
import time
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import app_tools
import prepare
import setup_diagnostic
import setup_host
import setup_profile
import setup_state
import whpx

# Disk 0 exists only in the isolated deployment guest. No clean, erase, or
# fallback to another disk. Leave room for WinRE and servicing updates.
LAYOUT = b"""select disk 0
convert gpt
create partition efi size=260
format quick fs=fat32 label=System
assign letter=S
create partition msr size=16
create partition primary size=63100
format quick fs=ntfs label=Windows
assign letter=W
create partition primary
format quick fs=ntfs label=Recovery
assign letter=R
set id=de94bba4-06d1-4d40-a16a-bfd50179d6ac
gpt attributes=0x8000000000000001
exit
""".replace(b"\n", b"\r\n")

STEPS = ("CHECK", "PARTITION", "APPLY", "DRIVER", "PROFILE", "BOOT", "RECOVERY", "READY")

# A separate first-boot template only for app_preview.py. The installed
# Windows guest sees one private system disk and one verified read-only CD.
# No login information, user-supplied command or shell expansion.
PREVIEW_PROFILE = br"""<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend"
          xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
  <settings pass="oobeSystem">
    <component name="Microsoft-Windows-Deployment" processorArchitecture="amd64"
               publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <Reseal><ForceShutdownNow>false</ForceShutdownNow><Mode>Audit</Mode></Reseal>
    </component>
  </settings>
  <settings pass="auditUser">
    <component name="Microsoft-Windows-Deployment" processorArchitecture="amd64"
               publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <RunAsynchronous>
        <RunAsynchronousCommand wcm:action="add">
          <Order>1</Order>
          <Path>D:\OSWIZ.EXE --guest-launcher</Path>
        </RunAsynchronousCommand>
      </RunAsynchronous>
    </component>
  </settings>
</unattend>"""


def answers(name, locale, keyboard, timezone):
    ns = "{" + setup_profile.NS + "}"
    xml = setup_profile.profile_volume(name=name, locale=locale, keyboard=keyboard,
                                       timezone=timezone, media_locale="en-US", index=1,
                                       fresh_blank_vm=True, tiny11=True)
    profile = ET.fromstring(xml[33*512:].rstrip(b"\0"))
    profile.remove(profile.find(ns + "settings[@pass='windowsPE']"))
    screens = profile.find(".//" + ns + "OOBE")
    ET.SubElement(screens, ns + "HideEULAPage").text = "false"
    ET.register_namespace("", setup_profile.NS)
    ET.register_namespace("wcm", "http://schemas.microsoft.com/WMIConfig/2002/State")
    first = ET.fromstring(setup_diagnostic.answer_usb()[33*512:].rstrip(b"\0"))
    path = first.find(".//" + ns + "Path")
    path.text = (r"cmd.exe /d /c for %d in (D E F G H) do if exist %d:\STAGE.EXE "
                 r"if exist %d:\ONCE.ID (drvload %d:\VIOSER.INF && %d:\STAGE.EXE)")
    return (prepare.volume(ET.tostring(first, encoding="utf-8", xml_declaration=True)),
            ET.tostring(profile, encoding="utf-8", xml_declaration=True))


def tools(path, guest, digest, driver, token, profile):
    import pycdlib
    files = {f.upper(): app_tools.read_pin(driver / f, sha) for f, sha in app_tools.DRIVER.items()}
    files.update({"STAGE.EXE": app_tools.read_pin(guest, digest), "ONCE.ID": token,
                  "LAYOUT.TXT": LAYOUT, "PROFILE.XML": profile})
    cd = pycdlib.PyCdlib()
    cd.new(vol_ident="OSWIZSTAGE")
    try:
        for name, data in files.items():
            cd.add_fp(BytesIO(data), len(data), iso_path="/" + name + ";1")
        with path.open("xb") as output:
            cd.write_fp(output)
    finally:
        cd.close()
    check = pycdlib.PyCdlib()
    check.open(str(path))
    try:
        for name, data in files.items():
            target = BytesIO()
            check.get_file_from_iso_fp(target, iso_path="/" + name + ";1")
            if target.getvalue() != data:
                raise ValueError("Invalid helper CD")
    finally:
        check.close()


def mark_new(state, token):
    if (state.resumed or len(token) != 32 or state.disk.stat().st_size != setup_state.DISK_BYTES
            or state.disk.name != "test.raw"):
        raise ValueError("Deployment needs a fresh OsWiz VM")
    with state.disk.open("r+b") as output:
        if output.read(4096) != bytes(4096):
            raise ValueError("Existing disk contents")
        output.seek(0)
        output.write(token)
        output.flush()
        os.fsync(output.fileno())


def command(qemu, dvd, region, state, helper):
    if state.resumed:
        raise ValueError("No second deployment into a saved VM")
    cmd = setup_diagnostic.setup_command(qemu, dvd, region.start, region.length, helper)
    cmd[cmd.index("if=pflash,unit=1,format=raw,file=vars.fd")] = state.drive("variables")
    port = cmd.index("virtserialport,bus=wzfbus.0,chardev=wzf,name=org.oswiz.windows.0")
    cmd[port] = "virtserialport,bus=wzfbus.0,chardev=wzf,name=org.oswiz.deploy.0"
    cmd.extend(["-drive", state.drive("disk"), "-device", "ide-hd,bus=ide.0,drive=test"])
    return cmd


def accept(events, line):
    if len(events) >= len(STEPS) or line != STEPS[len(events)].encode():
        raise RuntimeError("Unexpected deployment status following " + (events[-1] if events else "startup"))
    events.append(STEPS[len(events)])


class Preview:
    """Show deployment progress in SetupWiz. No user input goes to WinPE."""
    labels = {
        "START": "Starting the Windows deployment environment",
        "CHECK": "Checking the new virtual disk",
        "PARTITION": "Preparing the Windows and recovery partitions",
        "APPLY": "Installing the compact Windows image",
        "DRIVER": "Adding the signed Windows guest driver",
        "PROFILE": "Applying regional settings for first boot",
        "BOOT": "Creating the EFI boot files",
        "RECOVERY": "Preparing Windows Recovery",
        "READY": "Windows is installed. Waiting for the deployment VM to shut down",
    }

    def __init__(self, desktop, video, folder, feed):
        self.desktop, self.video, self.feed = desktop, video, feed
        self.frame = folder / "progress.png"
        self.controls = setup_host.Controls(allowed=True)
        self.closed = self.waiting = False
        self.last = self.stage = None
        self.sample = 0

    def tick(self, vm, now, step):
        if self.closed:
            return
        try:
            if self.desktop.vm.poll() is not None or "KWL_SETUP_EXIT" in self.desktop.transcript():
                self.closed = True
                return
            pipe = self.video.stream
            if self.feed:
                self.feed.flush(self.video)
            if select.select([pipe], [], [], 0)[0]:
                data = pipe.recv(1024)
                if not data:
                    self.closed = True
                    return
                for event in self.controls.parse(data):
                    if event in (b"X", b"H"):
                        self.closed = True
                        return
                    if event == b"F":
                        self.waiting = False
                    if event == b"a" and self.feed:
                        self.feed.waiting = False
            if self.stage != step:
                self.stage = step
                # The last checkpoint is the first display from the installed disk.
                self.video.report(3, self.labels[step],
                                  install=(list(self.labels).index(step) + 1, len(self.labels) + 1))
            if now >= self.sample and not self.waiting and step != "READY":
                self.sample = now + 2
                setup_diagnostic.screenshot(vm, self.frame)
                with self.frame.open("rb") as file:
                    image = file.read((8 << 20) + 1)
                self.frame.unlink()
                if image != self.last:
                    self.video.send(b"P", image)
                    self.last = image
                    self.waiting = True
        except (ValueError, RuntimeError, EOFError, OSError):
            # A closed preview must not interrupt disk writes. Finish the
            # one-shot deployment, then release the lock without booting.
            self.closed = True
            print("Preview stopped. Finishing the virtual disk before exiting.", flush=True)


def monitor(vm, port, proof, preview=None):
    port.settimeout(0.5)
    start = time.monotonic()
    key_at, sample_at, pending, events = 1, 45, b"", []
    deadline = start + 300
    while vm.vm.poll() is None:
        now = time.monotonic()
        elapsed = int(now - start)
        if preview is not None:
            preview.tick(vm, now, events[-1] if events else "START")
        if now > deadline:
            raise TimeoutError("No deployment progress before deadline")
        if not events and key_at <= elapsed <= 12:
            vm.request("send-key", keys=[{"type": "qcode", "data": "f9"}])
            key_at += 1
        if elapsed >= sample_at:
            print("Deployment elapsed", elapsed, events[-1:] or ["starting"], flush=True)
            if proof is not None:
                setup_diagnostic.screenshot(vm, proof / f"stage-{elapsed}.png")
            sample_at = elapsed + 60
        if len(events) == len(STEPS):
            time.sleep(.5)
            continue
        try:
            packet = port.recv(128)
        except socket.timeout:
            continue
        if not packet:
            raise EOFError("Guest stopped before READY")
        pending += packet
        while b"\n" in pending:
            line, pending = pending.split(b"\n", 1)
            accept(events, line)
            print(f"{elapsed}s {events[-1]}", flush=True)
            deadline = now + (2400 if events[-1] == "APPLY" else 450)
            if proof is not None and events[-1] != "READY":
                setup_diagnostic.screenshot(vm, proof / (events[-1] + ".png"))
        if len(pending) > 16:
            raise ValueError("Invalid status")
    if vm.vm.returncode or tuple(events) != STEPS or pending:
        raise RuntimeError("Deployment guest did not shut down after completing every stage")


def disk_command(qemu, state, *, overlay):
    """Boot only the deployed disk. A test must explicitly request a write overlay."""
    cmd = whpx.machine(qemu)
    cmd.remove("-no-reboot")
    if not overlay:
        cmd[cmd.index("if=pflash,unit=1,format=raw,file=vars.fd")] = state.drive("variables")
    cmd.extend(["-display", "none", "-boot", "order=c,strict=on",
                "-drive", state.drive("disk") + (",snapshot=on" if overlay else ""),
                "-device", "ide-hd,bus=ide.0,drive=test", "-device", "qemu-xhci",
                "-device", "virtio-serial-pci,id=wzfbus"])
    return cmd


def check_new_boot(cd, qemu, state, folder, proof):
    """No personal VM input. Only called for the brand-new lab deployment."""
    evidence = proof / "first-boot"
    evidence.mkdir()
    before = state.disk.stat()
    shutil.copyfile(state.variables, folder / "vars.fd")
    serial = folder / "desktop.log"
    cmd = whpx.boot.machine(qemu, cd.path, Path("windows.sock"), headless=True)
    cmd[cmd.index("-serial") + 1] = "file:desktop.log"
    args = SimpleNamespace(control=False, check_profile=False, resume=True, evidence=evidence)
    with whpx.process(cmd, folder, serial, "desktop") as (desktop, timer):
        text = desktop.wait(lambda s: "KWL_CONSOLE_OPEN windows" in s, 450)
        whpx.boot.verify(text.splitlines())
        cd.unchanged()
        timer.cancel()
        with setup_host.cable(folder / "windows.sock") as pipe:
            pipe.sendall(b"OWS1" + bytes([1 | 2 | 4 | 8]))
            line = setup_host.request(pipe, desktop)
            if not line:
                raise ValueError("Missing resume request")
            setup_host.read_profile(line, save=True, resume=True)
            video = setup_host.Monitor(None, pipe)
            video.report(1, "Verified OsWiz boot media")
            video.report(2, "Started KernelWiz and ShellWiz")
            with whpx.process(disk_command(qemu, state, overlay=True), folder, serial, "disk boot") as (vm, _):
                video.report(3, "Testing first boot on a temporary disk overlay")
                setup_host.watch(args, video, desktop, vm, folder, None, False, first_boot=True)
            if "KWL_SETUP_VIDEO" not in desktop.transcript() or not (evidence / "desktop-480.png").exists():
                raise RuntimeError("Incomplete first boot display test")
            shutil.copyfile(serial, evidence / "desktop.log")
    after = state.disk.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise RuntimeError("Unexpected change to the original deployment")
    print("Disk-only display test finished. Inspect the guest screens to identify first-run status.")


def stage_files(folder, args, data, code, *, preview=False):
    setup_state._mkdir(folder)
    if not setup_state._private(folder, True) or len(str(folder / "provider.sock").encode()) >= 108:
        raise ValueError("Choose a short private temporary directory")
    usb, profile = answers(**data)
    if preview:
        profile = PREVIEW_PROFILE
    token = secrets.token_hex(16).encode()
    tools(folder / "stage.iso", args.helper, args.helper_sha256, args.driver, token, profile)
    if code is not None:  # Linux-managed guests have their own pinned firmware.
        (folder / "code.fd").write_bytes(code)
    (folder / "diagnostic.img").write_bytes(usb)
    return token


def apply(qemu, dvd, region, state, folder, token, *, proof=None, preview=None):
    cmd = command(qemu, dvd, region, state, folder / "stage.iso")
    mark_new(state, token)
    with whpx.process(cmd, folder, folder / "stage.log", "deployment") as (vm, watchdog):
        watchdog.cancel()
        with setup_host.cable(folder / "provider.sock") as port:
            try:
                monitor(vm, port, proof, preview)
            except Exception:
                if proof and vm.vm.poll() is None:
                    setup_diagnostic.screenshot(vm, proof / "stopped.png")
                raise
    with state.disk.open("rb") as source:
        source.seek(512)
        if source.read(8) != b"EFI PART":
            raise RuntimeError("Missing GPT header")
    print("Windows image deployed. Boot the saved disk to review first-run settings.", flush=True)


def verify_profile(opts):
    if (opts.get("profile") != "tiny11" or opts.get("index") != 1
            or opts.get("locale") != "en-US" or opts.get("slim")):
        raise ValueError("Expected reviewed English Tiny11 media with one image")


def run(args, *, preview_tools_sha256=None, progress=None):
    if sys.platform != "win32" or not args.deploy_new:
        raise ValueError("Select --deploy-new on a WHPX host")
    preview = preview_tools_sha256 is not None
    if progress is not None and not preview:
        raise ValueError("App progress requires the offline preview profile")
    if preview and args.check_boot:
        raise ValueError("The app preview must boot separately with the pinned tools CD")
    if os.path.lexists(args.state):
        raise ValueError("Choose a new private VM directory. Existing states cannot be overwritten.")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu:
        raise ValueError("Select a trusted QEMU with WHPX")
    proof = args.evidence.absolute()
    data = dict(name=args.owner, locale=args.locale, keyboard=args.keyboard, timezone=args.timezone)
    with whpx.Disc(args.iso) as cd, tempfile.TemporaryDirectory(prefix="ow-stage-") as tmp:
        if cd.verify_image(lambda k: print(f"Checking {k}", flush=True)) != args.iso_sha256.lower():
            raise ValueError("Unexpected OsWiz disc")
        region, answer, opts = cd.windows(args.dvd_sha256)
        if answer:
            raise ValueError("Unexpected embedded deployment settings")
        verify_profile(opts)
        flash = whpx.uefi.firmware(args.ovmf, reader="preview")
        split = whpx.uefi.READER_FIRMWARE[0][1]
        folder = Path(tmp) / "vm"
        token = stage_files(folder, args, data, flash[split:], preview=preview)
        proof.mkdir()
        cd.unchanged()
        if progress is not None and not progress.connected():
            raise ConnectionAbortedError("Desktop closed before preview creation")
        with setup_state.session(args.state, resume=False, variables=bytes(flash[:split]),
                                 iso_sha256=args.iso_sha256.lower(), dvd_sha256=args.dvd_sha256.lower(),
                                 code_sha256=hashlib.sha256(flash[split:]).hexdigest(),
                                 preview_tools_sha256=preview_tools_sha256) as state:
            if progress is None:
                apply(str(Path(qemu).absolute()), cd.path, region, state, folder, token, proof=proof)
            else:
                if not progress.connected():
                    raise ConnectionAbortedError("Desktop closed before Windows deployment")
                apply(str(Path(qemu).absolute()), cd.path, region, state, folder, token, preview=progress)
            cd.unchanged()
            if args.check_boot:
                check_new_boot(cd, str(Path(qemu).absolute()), state, folder, proof)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--deploy-new", action="store_true", required=True)
    parser.add_argument("--check-boot", action="store_true",
                        help="Test the newly deployed disk on a temporary overlay. Use lab data only.")
    for name in ("iso", "driver", "helper", "ovmf", "state", "evidence"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("iso", "dvd", "helper"):
        parser.add_argument("--" + name + "-sha256", required=True)
    parser.add_argument("--owner", required=True, help="Registered owner, never a password or login")
    parser.add_argument("--locale", choices=setup_profile.LOCALES, default="en-US")
    parser.add_argument("--keyboard", choices=setup_profile.LOCALES, default="en-US")
    parser.add_argument("--timezone", choices=setup_profile.TIMEZONES, default="UTC")
    run(parser.parse_args())
