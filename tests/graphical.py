"""Drive the real KernelWiz display and input devices over a private QMP pipe."""
import argparse
import json
from pathlib import Path
import queue
import subprocess
import threading
import time

# US keyboard layout using QEMU QKeyCode names.
PUNCT = dict(zip("-=[];'`\\,./ ", "minus equal bracket_left bracket_right semicolon apostrophe grave_accent backslash comma dot slash spc".split()))
SHIFTED = dict(zip("!@#$%^&*()_+{}:\"~|<>?", "1234567890-=[];'`\\,./"))


class Monitor:
    def __init__(self, process):
        self.process = process
        self.responses = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        if 'QMP' not in self.receive():
            raise RuntimeError("Missing QEMU monitor greeting")
        self.request("qmp_capabilities")

    def _read(self):
        for line in self.process.stdout:
            self.responses.put(line)
        self.responses.put(None)

    def receive(self):
        while True:
            try:
                line = self.responses.get(timeout=10)
            except queue.Empty as err:
                raise TimeoutError("QEMU monitor stalled") from err
            if line is None:
                raise RuntimeError("QEMU closed its monitor unexpectedly")
            response = json.loads(line)
            if 'event' not in response:
                return response

    def request(self, name, **arguments):
        self.process.stdin.write(json.dumps({"execute": name, "arguments": arguments}) + "\n")
        self.process.stdin.flush()
        result = self.receive()
        if 'error' in result:
            raise RuntimeError(f"{name} failed: {result['error']}")
        return result['return']

    def key(self, key):
        self.request("send-key", keys=[{"type": "qcode", "data": k} for k in key.split("+")],
                     **{"hold-time": 40})
        time.sleep(0.10)

    def input_events(self, *events):
        self.request("input-send-event", events=list(events))


def key_name(ch):
    shift = ch.isupper() or ch in SHIFTED
    symbol = SHIFTED.get(ch, ch.lower())
    return ("shift+" if shift else "") + PUNCT.get(symbol, symbol)


def wait_ready(vm, serial):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        log = serial.read_text(errors="replace") if serial.exists() else ""
        if "SHELLWIZ_READY" in log:
            return
        if vm.poll() is not None or any(s in log for s in ("KERNELWIZ_FAIL", "KERNELWIZ_PANIC")):
            raise RuntimeError(f"KernelWiz failed at boot, QEMU exit={vm.poll()}")
        time.sleep(0.10)
    raise TimeoutError("Missing SHELLWIZ_READY after 45 seconds")


def move(qmp, x, y, tx, ty):
    if not (0 <= tx < 1152 and 0 <= ty < 720):
        raise ValueError(f"outside 1152x720 desktop: {tx},{ty}")
    if any(m["current"] and m["absolute"] for m in qmp.request("query-mice")):
        qmp.input_events(*[
            {"type": "abs", "data": {"axis": axis, "value": round(pos * 32767 / end)}}
            for axis, pos, end in (("x", tx, 1151), ("y", ty, 719))
        ])
        time.sleep(0.15)
        return tx, ty
    while (x, y) != (tx, ty):
        dx = max(-40, min(tx - x, 40))
        dy = max(-40, min(ty - y, 40))
        qmp.input_events({"type": "rel", "data": {"axis": "x", "value": dx}},
                         {"type": "rel", "data": {"axis": "y", "value": dy}})
        x, y = x + dx, y + dy
        time.sleep(0.055)
    time.sleep(0.15)
    return x, y


def run(qmp, out, actions, x, y):
    for action in actions:
        name, _, arg = action.partition(':')
        print(action, flush=True)
        if name == "wait":
            time.sleep(float(arg))
        elif name == "shot":
            if not arg or not all(c.isalnum() or c in "_-" for c in arg):
                raise ValueError("use a simple screenshot name")
            time.sleep(0.4)
            shot = out / (arg + ".ppm")
            qmp.request("screendump", filename=str(shot), format="ppm")
            with shot.open("rb") as f:
                print(f"{shot}: {f.readline().strip()!r} {f.readline().strip()!r}", flush=True)
        elif name == "key":
            qmp.key(arg)
        elif name == "type":
            for ch in arg:
                qmp.key(key_name(ch))
        elif name == "mouse":
            tx, ty = map(int, arg.split(","))
            x, y = move(qmp, x, y, tx, ty)
        elif name in ("click", "down", "up"):
            for pressed in {"click": (True, False), "down": (True,), "up": (False,)}[name]:
                qmp.input_events({"type": "btn", "data": {"button": arg or "left", "down": pressed}})
                time.sleep(0.13)
        elif name == "quit":
            return
        else:
            raise ValueError(f"invalid action {action!r}")


def smoke(qmp, out):
    # Drive real PS/2 devices, then check distinctive interior pixels. The
    # position of Terminal after moving is independent of its default frame.
    actions = [
        "shot:boot", "mouse:368,411", "click", "type:status", "key:ret",
        "shot:terminal", "mouse:412,154", "down", "mouse:325,104", "up",
        "key:f3", "type:6*7", "key:ret", "shot:multi",
        "mouse:333,693", "click", "shot:start", "type:notes", "key:ret",
        "type:hello from KernelWiz", "shot:notes", "key:f4", "mouse:214,364", "click", "mouse:904,217", "click",
        "shot:theme", "mouse:920,69", "click", "shot:maximized",
        "mouse:1081,21", "click", "shot:restored", "mouse:877,69", "click",
        "shot:minimized", "mouse:758,688", "click", "mouse:963,69", "click",
        "shot:closed", "mouse:970,692", "click", "shot:confirm"
    ]
    run(qmp, out, actions, 905, 570)
    expected = [
        ("boot", 321, 451, "1a2c40"), ("terminal", 300, 400, "07121e"),
        ("multi", 140, 400, "07121e"), ("multi", 960, 490, "38d2d4"),
        ("start", 360, 310, "28455d"), ("notes", 330, 300, "101d2d"),
        ("theme", 382, 300, "f7fbff"), ("maximized", 100, 300, "f7fbff"),
        ("restored", 382, 300, "f7fbff"), ("minimized", 330, 300, "f7fbff"),
        ("closed", 330, 300, "f7fbff"), ("confirm", 642, 410, "b43e50"),
    ]
    for name, x, y, color in expected:
        magic, size, maximum, rgb = (out / (name + ".ppm")).read_bytes().split(b"\n", 3)
        if (magic, size, maximum) != (b"P6", b"1152 720", b"255"):
            raise AssertionError(f"Bad framebuffer in {name}")
        i = 3 * (1152*y + x)
        actual = rgb[i:i+3].hex()
        if actual != color:
            raise AssertionError(f"{name} ({x},{y}) expected {color}, got {actual}")
    qmp.key("ret")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", required=True, type=Path)
    parser.add_argument("--kernel", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--start", default="905,570", help="initial pointer coordinates")
    parser.add_argument("--ps2", action="store_true")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("actions", nargs="*", help="wait:2 shot:boot key:f2 type:status key:ret mouse:100,100 click down up quit")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    serial = out / "serial.log"
    serial.write_bytes(b"")
    cmd = [str(args.qemu.resolve()), "-no-user-config", "-nodefaults", "-no-reboot",
           "-display", "none", "-serial", f"file:{serial}", "-monitor", "none",
           "-nic", "none", "-m", "64", "-smp", "1", "-accel", "tcg", "-cpu", "Nehalem",
           "-device", "VGA", "-device", "isa-debug-exit,iobase=0xf4,iosize=4",
           "-kernel", str(args.kernel.resolve()), "-qmp", "stdio"]
    if not args.ps2:
        cmd.extend(["-device","virtio-tablet-pci,disable-legacy=on"])
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as vm:
        try:
            qmp = Monitor(vm)
            wait_ready(vm, serial)
            print("SHELLWIZ_READY", flush=True)
            if args.smoke:
                smoke(qmp, out)
                if vm.wait(timeout=5) != 33 or "result=0x100 ready=true" not in serial.read_text():
                    raise RuntimeError("KernelWiz failed during guest poweroff")
                print("GRAPHICAL_PASS")
                return
            run(qmp, out, args.actions, *map(int, args.start.split(",")))
            qmp.request("quit")
            if vm.wait(timeout=5) != 0:
                raise RuntimeError("QEMU failed during shutdown")
        finally:
            if vm.poll() is None:
                vm.kill()
                vm.wait()
            print(serial.read_text(errors="replace")[-1400:], flush=True)


if __name__ == "__main__":
    main()
