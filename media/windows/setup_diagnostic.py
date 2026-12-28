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
from types import SimpleNamespace

import installed_apps
import prepare
import setup_host
import setup_state
import whpx
from integration.guest_bridge import exchange
from integration.native_windows import frames


def answer_usb(multi=False):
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
    if multi:
        xml = xml.replace(b"--guest-pe-notepad", b"--guest-pe-windows")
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


def matches(desktop, windows, x, y, target=None):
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
        # Paired editors are placed at fixed, non-overlapping positions by
        # the provider. The same text in the other editor is not a match.
        expected = target is None or 20 + (target-1)*480 <= left < 160 + (target-1)*480
        if (expected and p % 3 == 0 and 0 <= top <= other_height - 24 and left <= other_width - 80
                and all(reference.startswith(line, origin + j * other_width * 3) for j, line in glyphs)):
            return True
        p = reference.find(anchor, p + 1)
    return False


def screenshot(vm, path):
    vm.request("screendump", filename=str(path), format="png")


def verify_views(desktop, windows, folder, output, multi=False):
    indexes = (1, 2) if multi else (1,)
    end = time.monotonic() + 55
    while time.monotonic() < end:
        time.sleep(2)
        for name, vm in (("desktop", desktop), ("windows", windows)):
            vm.request("screendump", filename=str(folder / (name + ".ppm")))
        current = frames(desktop.transcript())
        screen, peer = ppm(folder / "desktop.ppm"), ppm(folder / "windows.ppm")
        if all(matches(screen, peer, *current[i][:2], i if multi else None) for i in indexes):
            screenshot(desktop, output / "ShellWiz.png")
            screenshot(windows, output / "Windows-Setup.png")
            print("Verified matching text pixels on both guest displays.", flush=True)
            return
    raise TimeoutError("The typed line did not appear on both guest displays")


def focus(desktop, index):
    x, y, _ = frames(desktop.transcript())[index]
    x, y = x + 24, y + 44
    if not (0 <= x < 1152 and 0 <= y < 720):
        raise ValueError("Guest surface outside the test display")
    events = [{"type": "abs", "data": {"axis": axis, "value": round(v * 32767 / n)}}
              for axis, v, n in (("x", x, 1151), ("y", y, 719))]
    desktop.request("input-send-event", events=events)
    time.sleep(1.7)
    for down in (True, False):
        desktop.request("input-send-event", events=[
            {"type": "btn", "data": {"button": "left", "down": down}}])
        time.sleep(0.5)
    time.sleep(1.5)


def check_swift_windows(desktop, folder, output, source):
    # This is an explicit test stream, never evidence of a macOS boot.
    target = output / "synthetic-mac"
    target.mkdir()
    installed_apps.mac_ready(desktop)
    with setup_host.cable(folder / "macos.sock") as link:
        link.settimeout(60)
        installed_apps.mac.stream(desktop, link, source, check=True, evidence=target)
    print("Verified synthetic Swift frames alongside live setup editors.", flush=True)


def exercise(desktop, windows, folder, output, linux, provider, multi=False, swift=None, panel=None):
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

    def type_line(index, text):
        # A space may not produce visible ink. Require a changed frame for
        # each other character and verify the actual glyphs in both VMs.
        for letter in text:
            previous = frames(desktop.transcript())[index][2]
            send("spc" if letter == " " else letter)
            if letter != " ":
                desktop.wait(lambda s: alive() and frames(s)[index][2] != previous, 30)
            else:
                time.sleep(2)

    worker = threading.Thread(target=relay, daemon=True)
    worker.start()
    try:
        if panel:
            windows.request("cont")
            panel.report(3, "Testing the Windows Setup app connection")
            args = SimpleNamespace(control=False, resume=False, check_profile=False,
                                   evidence=None, inside_oswiz=True)
            setup_host.watch(args, panel, desktop, windows, folder, None, saved=False, check_app_panel=True)
            transcript = desktop.transcript()
            if not all(token in transcript for token in (
                    "KWL_WINDOWS_SESSION", "KWL_SETUP_VIDEO", "KWL_WINDOWS_MINIMIZE")):
                raise RuntimeError("The Windows session did not display and minimize")
            print("Verified Windows display and automatic minimization in ShellWiz.", flush=True)
        indexes = {1, 2} if multi else {1}
        desktop.wait(lambda s: alive() and indexes <= frames(s).keys(), 180)
        time.sleep(12 if panel else 4)
        screenshot(desktop, output / "Before.png")
        if multi:
            for i, line in ((1, "setup notes"), (2, "driver test")):
                other = frames(desktop.transcript())[3-i][2]
                focus(desktop, i)
                type_line(i, line)
                if frames(desktop.transcript())[3-i][2] != other:
                    raise RuntimeError("Input changed the wrong editor")
                print(f"Verified independent input in window {i}.", flush=True)
        else:
            if panel:
                focus(desktop, 1)
            type_line(1, "oswiz setup")
        verify_views(desktop, windows, folder, output, multi)
        if swift is not None:
            check_swift_windows(desktop, folder, output, swift)
            verify_views(desktop, windows, folder, output, multi)
            focus(desktop, 2)
        if multi:
            send("alt", "f4")
            desktop.wait(lambda s: alive() and "KWL_SURFACE_CLOSED id=2" in s, 40)
            time.sleep(2)
            focus(desktop, 1)
            type_line(1, "x")
            time.sleep(2)
            screenshot(desktop, output / "Remaining.png")
            screenshot(windows, output / "Remaining-Setup.png")
            print("The first editor still accepts input after closing the second.", flush=True)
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
    swift = None
    if args.swift_fixture:
        if not args.multi:
            raise ValueError("--swift-fixture requires --multi")
        with args.swift_fixture.open("rb") as source:
            swift = installed_apps.mac.fixture(source)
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
        (folder / "diagnostic.img").write_bytes(answer_usb(args.multi))
        serial = folder / "desktop.log"
        inside = args.inside_oswiz
        desk_cmd = installed_apps.desktop_command(qemu, cd.path, "none", mac_apps=swift is not None,
                                                  inside_oswiz=inside)
        win_cmd = setup_command(qemu, cd.path, region.start, region.length, tools)
        if inside:
            win_cmd += ["-S"]
        with ExitStack() as stack:
            desktop, _ = stack.enter_context(whpx.process(desk_cmd, folder, serial, "desktop"))
            windows, _ = stack.enter_context(whpx.process(win_cmd, folder, serial, "setup diagnostic"))
            try:
                provider = stack.enter_context(setup_host.cable(folder / "provider.sock"))
                markers = ["KWL_CONSOLE_OPEN windows", "KWL_SURFACE_STARTED"]
                if inside:
                    markers += ["KWL_CONSOLE_OPEN surfaces", "KWL_SETUP_LAUNCHED"]
                else:
                    for _ in range(12):
                        time.sleep(1)
                        windows.request("send-key", keys=[{"type": "qcode", "data": "f9"}])
                text = desktop.wait(lambda s: all(m in s for m in markers), 430)
                whpx.boot.verify(text.splitlines())
                cd.unchanged()
                linux = stack.enter_context(setup_host.cable(folder / "windows.sock"))
                panel = None
                if inside:
                    panel = installed_apps.open_panel(linux, desktop)
                    linux = stack.enter_context(setup_host.cable(folder / "surfaces.sock"))
                exercise(desktop, windows, folder, output, linux, provider, args.multi, swift, panel)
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
    parser.add_argument("--multi", action="store_true", help="Verify two separate setup editors")
    parser.add_argument("--inside-oswiz", action="store_true",
                        help="Check the separate controls panel, video and automatic minimization")
    parser.add_argument("--swift-fixture", type=Path,
                        help="Add pinned synthetic Mac window records alongside the two editors")
    run(parser.parse_args())
