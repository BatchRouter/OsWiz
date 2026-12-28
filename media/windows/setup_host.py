"""Host transports for the in-guest SetupWiz app. No host GUI or network listeners."""
from contextlib import ExitStack, nullcontext
import hashlib
import json
import subprocess
import sys
import ctypes
import os
import select
import shutil
import socket
import time

from setup_monitor import Monitor, read_profile
from setup_input import Controls
from setup_mac import MacFeed
import setup_state
from types import SimpleNamespace


def cable(path):
    # CPython Windows does not currently expose the sockaddr_un constructor.
    # QEMU uses the same local-only Winsock family, with a short UTF-8 path.
    if os.name != "nt":
        raise RuntimeError("Expected a Windows WHPX host")
    raw = str(path.absolute()).encode("utf-8")
    if len(raw) >= 108 or b"\0" in raw:
        raise ValueError("Choose a shorter local temporary directory")
    address = b"\x01\x00" + raw.ljust(108, b"\0")
    pipe = socket.socket(1, socket.SOCK_STREAM, 0)
    ws = ctypes.windll.ws2_32
    if ws.connect(ctypes.c_size_t(pipe.fileno()), address, len(address)):
        error = ws.WSAGetLastError()
        pipe.close()
        raise OSError(error, "Unable to open the private OsWiz console")
    return pipe


def request(pipe, desktop):
    line = bytearray()
    while desktop.vm.poll() is None:
        if not select.select([pipe], [], [], 1)[0]:
            if "KWL_SETUP_EXIT" in desktop.transcript():
                return None
            continue
        chunk = pipe.recv(4096)
        if not chunk:
            return None
        line.extend(chunk)
        if len(line) > 4096:
            raise ValueError("Profile too large")
        if b"\n" in line:
            if line.index(10) != len(line) - 1:
                raise ValueError("Unexpected setup data")
            return bytes(line)
    return None


def validate_options(args):
    if getattr(args, "install_sha256", None) is not None and not getattr(args, "disk_only", False):
        raise ValueError("A separate installation digest requires --disk-only")
    helper = [getattr(args, field, None) for field in ("helper", "helper_sha256", "driver")]
    deploy = getattr(args, "deploy_new", False)
    if deploy or any(helper):
        if not (deploy and all(helper) and args.state and not args.resume):
            raise ValueError("Image deployment requires a new state, helper, digest and driver")
    if getattr(args, "disk_only", False) and not args.resume:
        raise ValueError("Disk-only launch requires --resume")
    if args.resume and not args.state:
        raise ValueError("Select the saved VM directory with --state")
    if args.state and (args.dvd or args.evidence or not args.control):
        raise ValueError("A saved Windows VM requires --control without --dvd or --evidence")
    if args.state:
        if not args.state.is_absolute() or not args.state.parent.is_dir():
            raise ValueError("Use an absolute VM directory with an existing parent")
        if args.resume != args.state.exists() or args.state.is_symlink():
            raise ValueError("Select a new VM directory, or use --resume with an existing VM")
    if args.check_profile and (not args.evidence or args.dvd):
        raise ValueError("The temporary profile test requires --evidence and the combined image")
    if args.evidence and (args.control or args.mac_feed):
        raise ValueError("Disable interactive input and Mac video when recording evidence")


def session_flags(args, embedded):
    # Bits 0-1 retain diskless/disposable compatibility. The remaining flags are opt-in.
    disk = embedded and (not args.evidence or args.check_profile)
    return (int(disk) | (2 if args.evidence else 0) | (4 if args.state else 0)
            | (8 if args.resume else 0) | (16 if args.control else 0)
            | (32 if args.mac_feed else 0) | (64 if args.check_profile else 0))


def saved_session(args, folder):
    return setup_state.session(
        args.state, resume=args.resume, variables=(folder / "vars.fd").read_bytes(),
        iso_sha256=(getattr(args, "install_sha256", None) or args.iso_sha256).lower(),
        dvd_sha256=args.dvd_sha256.lower(),
        code_sha256=hashlib.sha256((folder / "code.fd").read_bytes()).hexdigest())


def disconnect_saved(vm):
    """The desktop closed unexpectedly. Give Windows time to shut down before QEMU exits."""
    if vm.poll() is not None:
        return
    try:
        # Do not block on a QMP reply from a dying guest.
        vm.stdin.write(b'{"execute":"system_powerdown"}\n')
        vm.stdin.flush()
        vm.wait(timeout=60)
    except subprocess.TimeoutExpired:
        print("Windows did not shut down after the console closed. Ending the VM.", flush=True)
        try:
            vm.stdin.write(b'{"execute":"quit"}\n')
            vm.stdin.flush()
            vm.wait(timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            pass
    except OSError:
        pass


def serve(args, desktop, desktop_timer, folder, serial, qemu, dvd, offset, length, opts, *, panel=None):
    import whpx
    if not args.evidence and desktop_timer is not None:
        desktop_timer.cancel()
    feed = MacFeed() if args.mac_feed else None
    if feed:
        feed.start(sys.stdin.buffer)
    with (nullcontext(panel) if panel is not None else cable(folder / "windows.sock")) as pipe:
        disk_only = getattr(args, "disk_only", False)
        flags = session_flags(args, opts is not None or disk_only)
        pipe.sendall(b"OWS1" + bytes([flags]))
        print("SetupWiz connected inside OsWiz.", flush=True)
        line = request(pipe, desktop)
        if line is None:
            return wait_shell(desktop)
        monitor = Monitor(None, pipe)
        try:
            monitor.profile = read_profile(line, save=bool(args.state), resume=args.resume)
            if monitor.profile and not flags & 1:
                raise ValueError("Read-only media")
            monitor.report(1, "Verified OsWiz boot media" if disk_only else "Verified OsWiz image and Windows DVD")
            monitor.report(2, "KernelWiz started Linux and ShellWiz" if panel is not None
                           else "KernelWiz and ShellWiz running")
            if not disk_only:
                command = whpx.setup(qemu, dvd, offset, length)
                del command[command.index("-vnc"):]
            with ExitStack() as stack:
                state = None
                preview = None
                if monitor.profile or args.resume:
                    deploying = bool(monitor.profile and getattr(args, "deploy_new", False))
                    if deploying:
                        import deploy_new
                        deploy_new.verify_profile(opts)
                        staging = folder / "deploy"
                        token = deploy_new.stage_files(staging, args, monitor.profile,
                                                       (folder / "code.fd").read_bytes())
                    if args.state:
                        state = stack.enter_context(saved_session(args, folder))
                    if deploying:
                        preview = deploy_new.Preview(desktop, monitor, staging, feed)
                        region = SimpleNamespace(start=offset, length=length)
                        deploy_new.apply(qemu, dvd, region, state, staging, token, preview=preview)
                        if preview.closed:
                            return
                        disk_only = True
                    if disk_only:
                        import deploy_new
                        command = deploy_new.disk_command(qemu, state, overlay=False)
                    else:
                        monitor.configure(command, folder, opts, state=state, resume=args.resume)
                if args.control or args.check_profile:
                    if "qemu-xhci" not in command:
                        command.extend(["-device", "qemu-xhci"])
                    command.extend(["-device", "usb-tablet"])
                windows, timer = stack.enter_context(whpx.process(command, folder, serial, "Windows"))
                if not args.evidence:
                    timer.cancel()
                if state:
                    stack.callback(disconnect_saved, windows.vm)
                if preview:
                    total = len(preview.labels) + 1
                    monitor.report(3, "Starting Windows from the new disk", install=(total, total))
                else:
                    monitor.report(3, "Hardware-accelerated Windows VM running")
                watch(args, monitor, desktop, windows, folder, feed, state is not None,
                      deployment=preview)
        except Exception as exc:
            try:
                monitor.report(-1, f"{type(exc).__name__} during {monitor.stage}")
            except OSError:
                pass
            raise
        finally:
            for name in ("answer.img", "test.raw", "frame.png"):
                (folder / name).unlink(missing_ok=True)
        if args.evidence:
            shutil.copyfile(serial, args.evidence / "desktop.log")
            if "KWL_SETUP_VIDEO" not in desktop.transcript():
                raise RuntimeError("SetupWiz did not decode Windows video")
            print("Guest SetupWiz decoded the private Windows display.", flush=True)
            return
        return wait_shell(desktop)


def wait_shell(desktop):
    while desktop.vm.poll() is None:
        time.sleep(0.5)


def request_frame(windows, frame):
    """A shutdown can close QMP while select() is waiting for the next frame."""
    if windows.vm.poll() is not None:
        return False
    try:
        windows.request("screendump", filename=str(frame), format="png")
    except (OSError, json.JSONDecodeError):
        # A Windows pipe write after process exit can report EINVAL. Let the
        # watch loop classify the exit status. Preserve errors from live VMs.
        try:
            windows.vm.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        if windows.vm.poll() is None:
            raise
        return False
    return True


def watch(args, monitor, desktop, windows, folder, feed, saved, *, first_boot=False, deployment=None,
          check_app_panel=False):
    dual = getattr(args, "intel_preview", False)
    if dual and (saved or not feed or deployment or args.control or args.resume or args.check_profile
                 or first_boot or check_app_panel or args.evidence or getattr(args, "inside_oswiz", False)):
        raise ValueError("A local second display requires a read-only diskless preview")
    if check_app_panel and (saved or args.resume or args.control or deployment or first_boot):
        raise ValueError("The panel check requires a diskless, read-only setup diagnostic")
    pipe = monitor.stream
    frame = folder / "frame.png"
    start = time.monotonic()
    key_at = start + 1
    capture_at = start + 1
    waiting = confirmed = tab_sent = secondary_ready = False
    app_session = getattr(args, "inside_oswiz", False)
    # The offline app picker has no Windows console. Avoid encoding and
    # transferring a hidden desktop, including while the user is typing.
    preview = app_session and getattr(args, "preview", False)
    if preview:
        capture_at = float("inf")
    apps_ready = False
    app_windows = set()
    app_log = 0
    last = None
    controls = Controls(allowed=args.control, navigation_test=args.check_profile)
    # A final PE frame can still be in flight across the VM restart.
    # Drain its acknowledgement before sending the first installed frame.
    draining = False
    if deployment:
        controls = deployment.controls
        waiting = draining = deployment.waiting
    samples = [15, 45, 90, 130, 165] if args.check_profile else [15, 45, 90, 130]
    if first_boot:
        if not args.evidence or args.control or not args.resume or args.check_profile or saved:
            raise ValueError("First boot checks require an offline disposable overlay")
        samples = [30, 75, 120, 180, 240, 300, 360, 420, 480]
    while desktop.vm.poll() is None and windows.vm.poll() is None:
        transcript = desktop.transcript()
        if "KWL_SETUP_EXIT" in transcript:
            return
        # A connected provider alone does not mean a window exists. Wait for
        # the Linux renderer to paint one before yielding keyboard focus.
        if app_session and (confirmed or preview):
            # The serial reader may end in the middle of a line. Each event
            # applies once, even across repeated polls of the same transcript.
            end = transcript.rfind("\n") + 1
            for line in transcript[app_log:end].splitlines():
                if line == "KWL_LAUNCHER_READY":
                    monitor.report(4, "Linked. Choose an app here or in ShellWiz.")
                elif line.startswith("KWL_LAUNCH_FAILED id="):
                    monitor.report(4, "Windows could not open this app. Check the tools CD console.")
                elif line.startswith("KWL_SURFACE_CLOSED id="):
                    slot = line.split()[1]
                    if slot in app_windows:
                        app_windows.remove(slot)
                        if not app_windows:
                            monitor.report(4, "All app windows closed. Windows is still running.")
                elif line.startswith("KWL_SURFACE_FRAME id="):
                    slot = line.split()[1]
                    if slot not in app_windows and slot in {"id=1", "id=2", "id=3", "id=4"}:
                        app_windows.add(slot)
                        monitor.report(4, "Windows app opened in ShellWiz.")
                        if not apps_ready:
                            monitor.send(b"W", b"")
                            apps_ready = True
            app_log = end
        if check_app_panel:
            if apps_ready and "KWL_WINDOWS_MINIMIZE" in transcript:
                return
            if time.monotonic() - start > 240:
                raise TimeoutError("Waiting for the in-guest Windows session to minimize")
        now = time.monotonic()
        if feed:
            feed.flush(monitor)
        if select.select([pipe], [], [], max(0, min(0.25, capture_at - now)))[0]:
            data = pipe.recv(1024)
            if not data:
                return
            for event in controls.parse(data):
                if event == b"X":
                    return
                if event == b"H":
                    if not saved:
                        raise ValueError("Power controls require a saved machine")
                    windows.request("system_powerdown")
                    monitor.report(4, "Shutting down the Windows preview." if preview
                                   else "Shutdown requested. If Windows is still open, shut down from its menu.")
                elif event == b"F":
                    if not waiting:
                        raise ValueError("Unexpected video acknowledgement")
                    waiting = False
                    if draining:
                        draining = False
                        continue
                    if not confirmed:
                        if dual and secondary_ready:
                            monitor.report(4, "Both displays connected. This preview is read-only.")
                        elif not dual:
                            monitor.report(4, "Windows connected. Open controls to handle prompts." if args.control
                                           else "Windows display connected. This preview is read-only.")
                        confirmed = True
                elif event == b"a" and feed and feed.waiting:
                    feed.waiting = False
                    if dual and confirmed and not secondary_ready:
                        monitor.report(4, "Both displays connected. This preview is read-only.")
                    secondary_ready = True
                elif isinstance(event, list) and deployment and not confirmed:
                    continue
                elif isinstance(event, list) and confirmed:
                    windows.request("input-send-event", events=event)
                    if args.check_profile:
                        tab_sent = True
                        print("Verified guest navigation request (Tab only).", flush=True)
                    # A stream of keys or wheel events must not keep pushing
                    # the next capture into the future.
                    capture_at = min(capture_at, time.monotonic() + 0.1)
                else:
                    raise ValueError("Unexpected console response")
        now = time.monotonic()
        elapsed = now - start
        # The Windows disk always boots first on resume. Never send keys into an existing installation.
        if not args.resume and not deployment and now >= key_at and elapsed <= 15 and not controls.engaged:
            windows.request("send-key", keys=[{"type": "qcode", "data": "f9"}])
            key_at = now + 1
        if now >= capture_at:
            capture_at = now + (0.25 if controls.engaged else 4 if apps_ready else 1)
            if not waiting:
                if not request_frame(windows, frame):
                    break
                with frame.open("rb") as f:
                    data = f.read((8 << 20) + 1)
                frame.unlink()
                if data != last:
                    monitor.send(b"P", data)
                    waiting = True
                    last = data
        if args.evidence and elapsed >= samples[0]:
            second = samples.pop(0)
            for name, guest in (("windows", windows), ("desktop", desktop)):
                path = args.evidence / f"{name}-{second}.png"
                guest.request("screendump", filename=str(path), format="png")
            print(f"Captured both displays after {second}s", flush=True)
            if args.check_profile and second == 90:
                # The guest exercises its own control encoder. Only Tab is valid on this session.
                monitor.send(b"T", b"")
            if not samples:
                if not confirmed or args.check_profile and not tab_sent:
                    raise RuntimeError("Missing video or navigation acknowledgement")
                return
    if windows.vm.poll() is not None and desktop.vm.poll() is None:
        if args.evidence or windows.vm.returncode:
            raise RuntimeError("Windows VM stopped")
        monitor.send(b"E", b"")
