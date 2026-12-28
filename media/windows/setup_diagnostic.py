"""Diskless input and video test for the Windows setup environment in OsWiz."""
import argparse
from contextlib import ExitStack
from pathlib import Path
import shutil
import os
import socket
import sys
import tempfile
import threading
import time

import installed_apps
import prepare
import setup_host
import setup_state
import whpx
from integration.guest_bridge import exchange
from integration.native_windows import frames


def answer_usb():
    # The only sources are two pinned optical images. This answer must never be
    # attached to installed guests or included on a distributable installer.
    xml = br"""<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend"
          xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
  <settings pass="windowsPE">
    <component name="Microsoft-Windows-International-Core-WinPE" processorArchitecture="amd64"
               publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <SetupUILanguage><UILanguage>en-US</UILanguage></SetupUILanguage>
      <InputLocale>en-US</InputLocale><SystemLocale>en-US</SystemLocale>
      <UILanguage>en-US</UILanguage><UserLocale>en-US</UserLocale>
    </component>
    <component name="Microsoft-Windows-Setup" processorArchitecture="amd64"
               publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <RunSynchronous>
        <RunSynchronousCommand wcm:action="add">
          <Order>1</Order>
          <Path>cmd.exe /d /c for %d in (D E F G) do if exist %d:\OSWIZ.EXE if exist %d:\VIOSER.INF (drvload %d:\VIOSER.INF &amp;&amp; %d:\OSWIZ.EXE --guest-pe-notepad)</Path>
        </RunSynchronousCommand>
      </RunSynchronous>
    </component>
  </settings>
</unattend>"""
    return prepare.volume(xml)


def setup_command(qemu, dvd, offset, length, tools):
    cmd = whpx.setup(qemu, dvd, offset, length)
    del cmd[cmd.index("-vnc"):]
    cmd.extend([
        "-drive", "if=none,id=tools,media=cdrom,format=raw,readonly=on,file="
        + str(tools.absolute()).replace(",", ",,"),
        "-device", "ide-cd,bus=ide.3,drive=tools",
        "-device", "virtio-serial-pci,id=wzfbus",
        "-chardev", "socket,id=wzf,path=provider.sock,server=on,wait=off",
        "-device", "virtserialport,bus=wzfbus.0,chardev=wzf,name=org.oswiz.windows.0",
        "-device", "qemu-xhci",
        "-drive", "if=none,id=settings,file=diagnostic.img,format=raw,snapshot=on",
        "-device", "usb-storage,drive=settings,removable=on",
    ])
    return cmd


def ppm(path):
    magic, dims, maxval, data = path.read_bytes().split(b"\n", 3)
    width, height = map(int, dims.split())
    if (magic != b"P6" or maxval != b"255" or not 1 <= width <= 4096 or
            not 1 <= height <= 3072 or len(data) != width * height * 3):
        raise ValueError("Invalid QEMU display")
    return width, height, data


def matches(desktop, windows, x, y):
    """Match the first line including glyphs, excluding the blinking caret."""
    width, height, image = desktop
    other_width, other_height, reference = windows
    if not (0 <= x <= width - 320 and 0 <= y <= height - 176):
        return False
    # More than half a line of actual ink must be present in several rows.
    # Uniform paper, an insertion caret, or an unrelated title are insufficient.
    glyphs = []
    for row in range(24):
        start = ((y + row) * width + x) * 3
        line = image[start:start + 80 * 3]
        if sum(v < 170 for v in line[::3]) < 8:
            continue
        glyphs.append((row, line))
    if len(glyphs) < 5:
        return False
    row, anchor = max(glyphs, key=lambda pair: sum(v < 170 for v in pair[1][::3]))
    p = reference.find(anchor)
    while p >= 0:
        origin = p - row * other_width * 3
        top, left = divmod(origin // 3, other_width)
        if (p % 3 == 0 and 0 <= top <= other_height - 24 and left <= other_width - 80
                and all(reference.startswith(line, origin + j * other_width * 3) for j, line in glyphs)):
            return True
        p = reference.find(anchor, p + 1)
    return False


def screenshot(vm, path):
    vm.request("screendump", filename=str(path), format="png")


def verify_views(desktop, windows, folder, output):
    x, y, _ = frames(desktop.transcript())[1]
    end = time.monotonic() + 55
    while time.monotonic() < end:
        time.sleep(2)
        for name, vm in (("desktop", desktop), ("windows", windows)):
            vm.request("screendump", filename=str(folder / (name + ".ppm")))
        if matches(ppm(folder / "desktop.ppm"), ppm(folder / "windows.ppm"), x, y):
            screenshot(desktop, output / "ShellWiz.png")
            screenshot(windows, output / "Windows-Setup.png")
            print("Verified matching text pixels on both guest displays.", flush=True)
            return
    raise TimeoutError("The typed line did not appear on both guest displays")


def exercise(desktop, windows, folder, output, linux, provider):
    failures = []

    def relay():
        try:
            exchange(linux, provider)
        except Exception as error:
            failures.append(error)

    def alive():
        if failures:
            raise RuntimeError("The guest transport failed") from failures[0]
        if windows.vm.poll() is not None:
            raise RuntimeError("The setup guest stopped")
        return True

    def send(*keys):
        desktop.request("send-key", keys=[dict(type="qcode", data=k) for k in keys],
                        **{"hold-time": 180})
        time.sleep(0.7)

    worker = threading.Thread(target=relay, daemon=True)
    worker.start()
    try:
        desktop.wait(lambda s: alive() and 1 in frames(s), 180)
        time.sleep(4)
        screenshot(desktop, output / "Before.png")
        # No local host keyboard or arbitrary user input. Each letter must
        # change the client frame. A space can be visually indistinguishable.
        for letter in "oswiz setup":
            previous = frames(desktop.transcript())[1][2]
            send("spc" if letter == " " else letter)
            if letter != " ":
                desktop.wait(lambda s: alive() and frames(s)[1][2] != previous, 30)
            else:
                time.sleep(2)
        verify_views(desktop, windows, folder, output)
        send("alt", "f4")
        desktop.wait(lambda s: alive() and "KWL_SURFACE_CLOSED id=1" in s, 40)
        worker.join(timeout=10)
        if worker.is_alive() or failures:
            raise RuntimeError("The guest did not acknowledge close")
        time.sleep(4)
        screenshot(desktop, output / "Closed.png")
        screenshot(windows, output / "After.png")
        print("Temporary editor closed. Setup link check passed.", flush=True)
    finally:
        for peer in (linux, provider):
            try:
                peer.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        worker.join(3)


def run(args):
    if sys.platform != "win32":
        raise ValueError("This setup test requires a Windows WHPX host")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu:
        raise ValueError("Select QEMU with WHPX support")
    qemu = str(Path(qemu).absolute())
    output = args.evidence.absolute()
    output.mkdir()
    tools = installed_apps.tools_image(args.tools, args.tools_sha256)
    with whpx.Disc(args.iso) as cd, tempfile.TemporaryDirectory(prefix="ow-check-") as tmp:
        if cd.verify_image(lambda k: print(f"Checking {k}", flush=True)) != args.iso_sha256.lower():
            raise ValueError("Unexpected combined ISO digest")
        region, answer, opts = cd.windows(args.dvd_sha256)
        if answer is not None or opts.get("profile") != "tiny11" or opts.get("locale") != "en-US":
            raise ValueError("Expected the combined English Tiny11 test disc")
        flash = whpx.uefi.firmware(args.ovmf, reader="preview")
        split = whpx.uefi.READER_FIRMWARE[0][1]
        folder = Path(tmp) / "vm"
        setup_state._mkdir(folder)
        if not setup_state._private(folder, True):
            raise ValueError("Expected a private local socket directory")
        (folder / "code.fd").write_bytes(flash[split:])
        (folder / "vars.fd").write_bytes(flash[:split])
        (folder / "diagnostic.img").write_bytes(answer_usb())
        serial = folder / "desktop.log"
        desk_cmd = installed_apps.desktop_command(qemu, cd.path, "none")
        win_cmd = setup_command(qemu, cd.path, region.start, region.length, tools)
        with ExitStack() as stack:
            desktop, _ = stack.enter_context(whpx.process(desk_cmd, folder, serial, "desktop"))
            windows, _ = stack.enter_context(whpx.process(win_cmd, folder, serial, "setup diagnostic"))
            try:
                provider = stack.enter_context(setup_host.cable(folder / "provider.sock"))
                for _ in range(12):
                    time.sleep(1)
                    windows.request("send-key", keys=[{"type": "qcode", "data": "f9"}])
                text = desktop.wait(lambda s: "KWL_CONSOLE_OPEN windows" in s and
                                    "KWL_SURFACE_STARTED" in s, 430)
                whpx.boot.verify(text.splitlines())
                cd.unchanged()
                linux = stack.enter_context(setup_host.cable(folder / "windows.sock"))
                exercise(desktop, windows, folder, output, linux, provider)
            except Exception:
                for vm, name in ((desktop, "desktop"), (windows, "setup")):
                    if vm.vm.poll() is None:
                        screenshot(vm, output / (name + "-failure.png"))
                raise
            finally:
                if serial.is_file():
                    shutil.copyfile(serial, output / "desktop.log")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("iso", "tools", "ovmf", "evidence"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("iso", "dvd", "tools"):
        parser.add_argument("--" + name + "-sha256", required=True)
    run(parser.parse_args())
