"""Verify absolute guest pointer motion, button edges and a title-bar drag."""
import argparse
from pathlib import Path
import subprocess
import time

from graphical import Monitor, wait_ready


def move(monitor, x, y):
    monitor.input_events(*[
        {"type": "abs", "data": {"axis": axis, "value": round(pixel * 32767 / end)}}
        for axis, pixel, end in (("x", x, 1151), ("y", y, 719))
    ])


def button(monitor, name, down):
    monitor.input_events({"type": "btn", "data": {"button": name, "down": down}})
    time.sleep(0.1)


def expect(monitor, screenshot, samples):
    """Wait for guest rendering. Cropping here would miss stranded cursors."""
    deadline = time.monotonic() + 5
    while True:
        time.sleep(0.12)
        monitor.request("screendump", filename=str(screenshot), format="ppm")
        header, size, maximum, rgb = screenshot.read_bytes().split(b"\n", 3)
        if (header, size, maximum) != (b"P6", b"1152 720", b"255"):
            raise AssertionError(f"Bad guest display: {header}, {size}, {maximum}")
        for x, y, expected in samples:
            i = (y * 1152 + x) * 3
            actual = rgb[i:i + 3].hex()
            if actual != expected:
                break
        else:
            return
        if time.monotonic() >= deadline:
            raise AssertionError(f"{screenshot.name} ({x},{y}) expected {expected}, got {actual}")


def check(monitor, out):
    if not any(m["current"] and m["absolute"] for m in monitor.request("query-mice")):
        raise AssertionError("Guest did not enable the absolute pointing device")
    # A single packet can cross both axes. Test reversals, repeats, and
    # isolated updates to just one axis. Each pass recycles the 64-slot ring.
    for i in range(32):
        move(monitor, (109 * i) % 1152, (79 * i) % 720)
        time.sleep(0.024)
    positions = [(0, 0), (1148, 0), (1148, 716), (0, 716),
                 (864, 540), (215, 187), (940, 187), (940, 63), (215, 187)]
    for i, (x, y) in enumerate(positions):
        move(monitor, x, y)
        # Two opaque colors in the guest-drawn ShellWiz arrow. The
        # 32-pixel cursor's hotspot is (+6,+4) from its painted origin.
        expect(monitor, out / f"cursor{i}.ppm", [
            (x + 1, y, "0c1724"), (x + 1, y + 2, "fafafa"),
            (x + 2, y + 1, "6c727a"),
        ])
    print("ABSOLUTE_MOTION_PASS", flush=True)

    # A right click toggles Start. Closing it with a second right press
    # verifies the driver also delivered the intervening release.
    for name, color in [("opened", "101d2d"), ("dismissed", "427aed")]:
        button(monitor, "right", True)
        button(monitor, "right", False)
        expect(monitor, out / f"start-{name}.ppm", [(360, 400, color)])
    print("RIGHT_CLICK_PASS", flush=True)

    # Left click Terminal on the Welcome page. Drag its title bar, then
    # release and move again to verify that the window stays in place.
    move(monitor, 368, 411)
    button(monitor, "left", True)
    button(monitor, "left", False)
    expect(monitor, out / "terminal.ppm", [(300, 400, "07121e")])
    move(monitor, 412, 154)
    button(monitor, "left", True)
    move(monitor, 325, 104)
    expect(monitor, out / "moved.ppm", [(140, 400, "07121e")])
    button(monitor, "left", False)
    move(monitor, 901, 590)
    expect(monitor, out / "released.ppm", [(140, 400, "07121e"), (902, 592, "fafafa")])
    print("LEFT_DRAG_PASS", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    parser.add_argument("--kernel", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    serial = out / "serial.log"
    serial.write_bytes(b"")
    cmd = [str(args.qemu.resolve()), "-no-user-config", "-nodefaults", "-no-reboot",
           "-display", "none", "-serial", f"file:{serial}", "-monitor", "none",
           "-nic", "none", "-m", "64", "-smp", "1", "-accel", "tcg", "-cpu", "Nehalem",
           "-device", "VGA", "-device", "virtio-tablet-pci,disable-legacy=on",
           "-device", "isa-debug-exit,iobase=0xf4,iosize=4",
           "-kernel", str(args.kernel.resolve()), "-qmp", "stdio"]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as vm:
        try:
            monitor = Monitor(vm)
            wait_ready(vm, serial)
            check(monitor, out)
            monitor.request("quit")
            if vm.wait(timeout=5) != 0:
                raise RuntimeError("Unexpected QEMU exit")
        finally:
            if vm.poll() is None:
                vm.kill()
                vm.wait()
    print("POINTER_PASS")


if __name__ == "__main__":
    main()
