"""Launch the bundled ELF, PE and Mach-O files from a diskless desktop via QMP."""
import argparse
import difflib
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from graphical import Monitor, run, wait_ready

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps"))
from check import calendar_report, prime_report, temperature_report


# Desktop shortcut centers, kernel image kinds and independent native controls.
APPS = [
    (53, "Linux", prime_report),
    (150, "Windows", temperature_report),
    (257, "Mac", calendar_report),
]
EXIT = re.compile(r"APP_EXIT kind=(\w+) pid=(\d+) result=(0x[0-9a-f]+) bytes=(\d+)")
RECOVERY = ["shell-memory", "invalid-opcode", "watchdog"]


def events(serial):
    return [line for line in serial.read_text(errors="replace").split("\n")[:-1]
            if line.startswith(("APP_", "CHILD_RECOVERY_"))]


def wait_events(vm, serial, count):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        lines = events(serial)
        if len(lines) >= count:
            return lines
        if vm.poll() is not None:
            raise RuntimeError(f"VM terminated while waiting for event {count}")
        time.sleep(0.05)
    raise TimeoutError(f"Missing event {count} in {lines}")


def launch(qmp, out, serial, app, index):
    y, kind, report = app
    # Hold the single-click selection for longer than the 50-tick double-click
    # interval. Any dispatch, including a rejected file, is a failure.
    run(qmp, out, [f"mouse:1078,{y}", "click", "wait:0.65"], 0, 0)
    if len(events(serial)) != index:
        raise AssertionError(f"Unexpected launch on single click of {kind}")
    run(qmp, out, ["click", "click"], 0, 0)
    line = wait_events(qmp.process, serial, index + 1)[index]
    match = EXIT.fullmatch(line)
    if not match or match[1] != kind or match[3] != "0x100":
        raise AssertionError(f"Expected clean {kind} exit, got {line}")

    # APP_EXIT precedes the final copy to the restored desktop. Wait for the
    # guest to repaint before inspecting the dedicated application reply.
    run(qmp, out, [f"shot:{index}-{kind}"], 0, 0)
    size = int(match[4])
    if not 0 < size <= 2048:
        raise AssertionError(f"Invalid report length in {line}")
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        path = Path(tmp) / "report"
        qmp.request("memsave", val=0x05400000, size=size, filename=str(path))
        actual = path.read_bytes()
    expected = ("\n".join(report()) + "\n").encode("ascii")
    if actual != expected:
        diff = difflib.unified_diff(report(), actual.decode("ascii", "replace").splitlines(),
                                    fromfile="control", tofile=kind, lineterm="")
        raise AssertionError(f"{kind} expected {len(expected)} bytes, got {size}\n" + "\n".join(diff))
    print(f"{kind} passed with {len(report())} lines, {size} bytes, PID {match[2]}", flush=True)


def check(qmp, out, serial):
    if not any(m["current"] and m["absolute"] for m in qmp.request("query-mice")):
        raise RuntimeError("The guest did not enable the absolute tablet")
    for index, app in enumerate(APPS):
        launch(qmp, out, serial, app, index)

    run(qmp, out, ["key:f2", "type:test", "key:ret"], 0, 0)
    records = wait_events(qmp.process, serial, 9)
    for i, label in enumerate(RECOVERY):
        event, marker = records[3 + i * 2:5 + i * 2]
        match = EXIT.fullmatch(event)
        if not match or match[1] != "Linux" or int(match[3], 16) != 0x400 + i or match[4] != "0":
            raise AssertionError(f"{label} exited unexpectedly: {event}")
        if marker != f"CHILD_RECOVERY_OK {label}":
            raise AssertionError(f"{label} recovery failed: {marker}")
    run(qmp, out, ["shot:recovery"], 0, 0)
    launch(qmp, out, serial, APPS[0], 9)
    run(qmp, out, ["key:f2", "type:poweroff", "key:ret", "key:ret"], 0, 0)
    code = qmp.process.wait(timeout=5)
    if code != 33 or "result=0x100 ready=true" not in serial.read_text():
        raise RuntimeError(f"Guest shutdown failed with QEMU exit {code}")
    records = events(serial)
    pids = {match[2] for line in records if (match := EXIT.fullmatch(line))}
    if len(records) != 10 or len(pids) != 7:
        raise AssertionError(f"Expected exactly seven distinct child tasks, got {records}")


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
            qmp = Monitor(vm)
            wait_ready(vm, serial)
            check(qmp, out, serial)
        finally:
            if vm.poll() is None:
                vm.kill()
                vm.wait()
            print(serial.read_text(errors="replace")[-1400:], flush=True)
    print("NATIVE_APPS_PASS")


if __name__ == "__main__":
    main()
