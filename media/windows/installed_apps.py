"""Run an installed Windows lab VM and publish guest app windows to the OsWiz desktop."""
import argparse
from contextlib import ExitStack, contextmanager, nullcontext, suppress
import hashlib
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

import whpx
import mac_console
import setup_host
import setup_state
from integration.guest_bridge import exchange
from integration.macwindows import bridge as mac
from setup_host import cable


def tools_image(path, digest):
    if path is None and digest is None:
        return None
    if not path or not digest or path.suffix.lower() != ".iso":
        raise ValueError("Provide both --tools and --tools-sha256 for the optional tools ISO")
    image = whpx.pinned(path, digest)
    if image.stat().st_size % 2048:
        raise ValueError("Expected a sector-aligned tools ISO")
    with image.open("rb") as stream:
        stream.seek(16 * 2048)
        pvd = stream.read(2048)
    if pvd[:7] != b"\x01CD001\x01" or pvd[40:72].rstrip() != b"OSWIZTOOLS":
        raise ValueError("Expected the private OSWIZTOOLS CD")
    return image


def windows_command(qemu, state, tools, display="gtk", *, temporary_folder=None):
    cmd = whpx.machine(qemu)
    cmd.remove("-no-reboot")
    disk = state.drive("disk")
    if temporary_folder is None:
        cmd[cmd.index("if=pflash,unit=1,format=raw,file=vars.fd")] = state.drive("variables")
    else:
        # QEMU runs in this fresh private directory. Protect the original
        # writable pflash attachment as well as the Windows disk.
        with state.variables.open("rb") as source, (temporary_folder / "vars.fd").open("xb") as target:
            shutil.copyfileobj(source, target)
        disk += ",snapshot=on"
    cmd.extend(["-S", "-display", display, "-name", "OsWiz - Windows lab VM", "-boot", "order=c,strict=on",
                "-drive", disk, "-device", "ide-hd,bus=ide.0,drive=test",
                "-device", "qemu-xhci",
                "-device", "virtio-serial-pci,id=wzfbus",
                "-chardev", "socket,id=wzf,path=provider.sock,server=on,wait=off",
                "-device", "virtserialport,bus=wzfbus.0,chardev=wzf,name=org.oswiz.windows.0"])
    if display == "none":
        cmd.extend(["-device", "usb-tablet"])
    if tools:
        # Only the explicitly pinned tools CD. No Setup media or answer USB.
        cmd.extend(whpx.optical(tools, 0, tools.stat().st_size))
    return cmd


def desktop_command(qemu, iso, display="gtk", *, mac_apps=False, inside_oswiz=False):
    cmd = whpx.boot.machine(qemu, iso, Path("windows.sock"), windows_apps=not inside_oswiz,
                            surface_link=Path("surfaces.sock") if inside_oswiz else None,
                            mac_link=Path("macos.sock") if mac_apps else None, mac_apps=mac_apps)
    cmd.extend(["-display", display])
    cmd[cmd.index("-serial") + 1] = "file:desktop.log"
    return cmd


def mac_ready(desktop):
    mac.wait_for(desktop, "KWL_MAC_VIEWER_WZM1", 45)
    mac.wait_for(desktop, "KWL_CONSOLE_OPEN macos", 45)


@contextmanager
def mac_view(desktop, folder, source, *, console=False, buttons=None, app_channel=None):
    """Keep the Mac transport on its own channel, separate from the Windows guest."""
    if buttons is not None and (source is None or console):
        raise ValueError("Buttons require a selected-window feed")
    if app_channel is not None and (source is None or console):
        raise ValueError("A private Mac app channel requires a selected-window feed")
    if source is None:
        yield
        return
    label = "Mac console" if console else "Mac app"
    try:
        if app_channel is None:
            mac_ready(desktop)
            channel = cable(folder / "macos.sock")
        else:
            channel = app_channel
    except BaseException:
        source.close()
        raise
    stopping = threading.Event()
    errors = []
    with channel as peer:
        peer.settimeout(120)
        if buttons is not None:
            print("Mac button viewer ready. Review the selected windows before approving on the Mac.", flush=True)
        elif not console:
            print("Mac app viewer ready. Approve window sharing on the Mac.", flush=True)

        def display():
            try:
                with source:
                    if console:
                        mac_console.display(desktop, peer, source)
                    elif buttons is not None:
                        mac_apps.forward_frames(desktop, peer, source, update)
                    else:
                        mac.stream(desktop, peer, source, check=False, evidence=None)
                print(f"{label} stream ended.", flush=True)
            except (OSError, EOFError, ValueError, RuntimeError) as error:
                if not stopping.is_set():
                    errors.append(error)
                    print(f"{label} stream failed. Shut down the Windows guest normally.",
                          file=sys.stderr, flush=True)
            finally:
                try:
                    peer.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        # A silent writer can block a read. Use a dedicated pipe handle,
        # never the interpreter's shared stdin buffer. The process owns the
        # reader for one VM session. Closing the reader cannot end Windows.
        if buttons is not None:
            import mac_apps
            session = mac_apps.button_session(peer, buttons, desktop=desktop)
        else:
            session = nullcontext()
        # Stop return traffic before the caller can release the SSH pipe,
        # even if the display worker still waits for the next image.
        with session as update:
            worker = threading.Thread(target=display, daemon=True)
            worker.start()
            try:
                yield
            finally:
                stopping.set()
                try:
                    peer.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                worker.join(1)
        if errors:
            raise RuntimeError(f"The {label} pipe failed") from errors[0]


def check_mac_pipe(console):
    if not stat.S_ISFIFO(os.fstat(0).st_mode):
        option, protocol = ("--mac-console", "P6") if console else ("--mac-apps", "WZM1")
        raise ValueError(f"{option} requires a dedicated binary {protocol} pipe on stdin")


def mac_source(enabled, *, console=False):
    if not enabled:
        return None
    check_mac_pipe(console)
    return os.fdopen(os.dup(0), "rb")


def serve(desktop, windows, folder):
    # Both servers belong to our child processes in a fresh private directory.
    # No externally supplied socket path or TCP fallback.
    with cable(folder / "windows.sock") as linux, cable(folder / "provider.sock") as provider:
        failures = []

        def relay():
            try:
                exchange(linux, provider)
            except Exception as exc:
                failures.append(exc)

        worker = threading.Thread(target=relay, daemon=True)
        paused = False
        try:
            # The disk stays paused until both private pipes are connected.
            # Once resumed, keep the state lock even on a bridge failure.
            try:
                windows.request("cont")
            except RuntimeError:
                # A rejected QMP command leaves this -S guest paused. It
                # cannot respond to a manual guest shutdown in that state.
                paused = True
                raise
            worker.start()
            print("WZF1_BRIDGE_READY", flush=True)
            print("Inside the Windows lab VM, run SHOWAPPS.CMD on the current tools CD "
                  "to select applications. For the original single editor run OSWIZ.EXE "
                  "--guest-notepad. Use temporary test data only.", flush=True)
            while worker.is_alive():
                if windows.vm.poll() is not None or desktop.vm.poll() is not None:
                    raise RuntimeError("A VM stopped before the app channel closed")
                worker.join(.5)
            if failures:
                raise RuntimeError("Private Windows app stream failed") from failures[0]
            print("WZF1_BRIDGE_CLOSED", flush=True)
        finally:
            for peer in (linux, provider):
                try:
                    peer.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            if worker.ident is not None:
                worker.join(3)
            if not paused:
                wait_shutdown(windows)


def open_panel(console, desktop, *, preview=False):
    """Start the guest-side app session and accept only a resume request."""
    # Disk, auto-start, saved state, resume and explicit controls. No setup answers.
    console.sendall(b"OWS1\x9f" if preview else b"OWS1\x1f")
    line = setup_host.request(console, desktop)
    if line is None:
        raise RuntimeError("SetupWiz closed before Windows could resume")
    profile = setup_host.read_profile(line, save=True, resume=True)
    monitor = setup_host.Monitor(profile, console)
    monitor.report(1, "Verified OsWiz boot media")
    monitor.report(2, "KernelWiz and ShellWiz running")
    return monitor


def serve_embedded(desktop, windows, folder, *, preview=False, active_panel=None, surface_channel=None):
    """Keep the saved Windows console usable independently of the app stream."""
    args = SimpleNamespace(control=not preview, resume=True, check_profile=False, evidence=None, inside_oswiz=True,
                           preview=preview)
    if active_panel is not None and not preview:
        raise ValueError("An existing panel requires a temporary app preview")
    connection = cable(folder / "windows.sock") if active_panel is None else nullcontext()
    with connection as console:
        monitor = open_panel(console, desktop, preview=preview) if active_panel is None else active_panel
        stream = nullcontext(surface_channel) if surface_channel is not None else cable(folder / "surfaces.sock")
        with stream as surfaces, cable(folder / "provider.sock") as provider:
            stopping = threading.Event()
            failures = []

            def relay():
                try:
                    exchange(surfaces, provider)
                    print("WZF1_BRIDGE_CLOSED", flush=True)
                except Exception as exc:
                    # QEMU closes its chardev just before the process exits.
                    if isinstance(exc, (EOFError, OSError)) and stopping.wait(1):
                        return
                    if windows.vm.poll() is None:
                        failures.append(exc)
                        print("App stream failed. Shut down Windows through SetupWiz.",
                              file=sys.stderr, flush=True)

            worker = threading.Thread(target=relay, daemon=True)
            resumed = True
            try:
                if active_panel is not None and not active_panel.connected():
                    resumed = False
                    return
                try:
                    windows.request("cont")
                except RuntimeError:
                    # QMP rejected cont. No live guest to power down.
                    resumed = False
                    raise
                worker.start()
                monitor.report(3, "Preparing the offline preview. Apps will connect automatically." if preview
                               else "Windows is running. Open SHOWAPPS.CMD on the tools CD and choose L.")
                print("WZF1_BRIDGE_READY", flush=True)
                if not preview:
                    print("In SetupWiz, open controls, sign in manually and run SHOWAPPS.CMD "
                          "from the tools CD. Choose L to link apps, then press F12. "
                          "Shut down Windows before closing OsWiz.", flush=True)
                try:
                    setup_host.watch(args, monitor, desktop, windows, folder, None, saved=True)
                except ConnectionError:
                    # The WHPX desktop exits as soon as its viewer closes. A
                    # pending panel read can finish after the last poll.
                    closed = getattr(desktop, "closed", None)
                    if not preview or closed is None or not closed.is_set():
                        raise
            finally:
                stopping.set()
                for peer in (surfaces, provider):
                    with suppress(OSError):
                        peer.shutdown(socket.SHUT_RDWR)
                # The launcher greeting can arrive immediately before shutdown.
                # Let the relay finish registering both descriptors with its
                # selector before invalidating either one. Winsock can still
                # need a close to unblock a pending recv.
                if worker.ident is not None:
                    worker.join(.5)
                for peer in (surfaces, provider):
                    with suppress(OSError):
                        peer.close()
                if resumed:
                    setup_host.disconnect_saved(windows.vm)
                if worker.ident is not None:
                    worker.join(3)
            if failures:
                raise RuntimeError("Private Windows app stream failed") from failures[0]
            if windows.vm.poll() != 0:
                raise RuntimeError("Windows did not exit cleanly")


def wait_shutdown(windows):
    # whpx.process normally terminates a preview on context exit. Hold the
    # state lock until the writable guest has actually finished instead.
    if windows.vm.poll() is None:
        print("Shut down Windows from its VM window to finish and release the state lock.", flush=True)
    while windows.vm.poll() is None:
        try:
            time.sleep(.5)
        except KeyboardInterrupt:
            print("Waiting for Windows shutdown to protect the installed disk.", flush=True)
    if windows.vm.returncode:
        raise RuntimeError(f"Windows VM exited with status {windows.vm.returncode}")


def authorized_buttons(args):
    from macos.transport import control
    if (not args.mac_buttons or not args.mac_apps or not args.inside_oswiz
            or getattr(args, "mac_console", False)):
        raise ValueError("Mac buttons require --mac-apps and --inside-oswiz")
    return control.attach(sys.stdin.buffer)


def run(args, *, preview=False, button_link=None, demand=None, recovery=None):
    if sys.platform != "win32":
        raise ValueError("Use a Windows WHPX host")
    console = getattr(args, "mac_console", False)
    mac_enabled = args.mac_apps or console
    if demand is not None and not preview:
        raise ValueError("Windows on demand requires the offline preview profile")
    fast = getattr(args, "fast", False) is True
    handoff = getattr(args, "handoff", False) is True
    local_apps = getattr(args, "linux_apps", False) is True
    local_display = getattr(args, "local_display", False) is True
    if local_display and (not local_apps or mac_enabled):
        raise ValueError("Local VGA requires Linux-managed Windows without an external Mac feed")
    if local_apps and (not preview or not handoff or fast or console
                       or demand is None or not demand.args.preload
                       or demand.args.prepare or demand.args.on_demand):
        raise ValueError("GuestWiz requires a prepared offline preview in the Linux handoff desktop")
    accelerated = fast or handoff
    if recovery is not None and (not preview or not handoff or mac_enabled or button_link is not None):
        raise ValueError("Local recovery requires an isolated handoff preview without a Mac feed")
    if accelerated and (demand is None or console or (fast and handoff)):
        raise ValueError("The fast desktop requires a preview panel without a Mac console")
    if preview and (not args.temporary or not args.inside_oswiz or console or
                    not args.tools or not args.tools_sha256 or not args.install_sha256):
        raise ValueError("Preview requires a temporary, offline OsWiz session with pinned media")
    if button_link is not None:
        if not args.mac_apps or console or not args.inside_oswiz:
            raise ValueError("Mac buttons require an app session inside ShellWiz")
    elif mac_enabled:
        check_mac_pipe(console)
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu:
        raise ValueError("Set QEMU to a Windows build with WHPX and a local display")
    qemu = str(Path(qemu).absolute())
    tools = tools_image(args.tools, args.tools_sha256)
    with whpx.Disc(args.iso) as cd, tempfile.TemporaryDirectory(prefix="ow-app-") as tmp:
        enrollment = whpx.verified_desktop(cd, args)
        if args.install_sha256 is None:
            _, answer, opts = cd.windows(args.dvd_sha256)
            if answer is not None or opts.get("profile") != "tiny11":
                raise ValueError("Expected the combined Tiny11 profile")
        flash = whpx.uefi.firmware(args.ovmf, reader="preview")
        split = whpx.uefi.READER_FIRMWARE[0][1]
        folder = Path(tmp) / "vm"
        setup_state._mkdir(folder)
        if not setup_state._private(folder, True):
            raise ValueError("Expected a private socket directory")
        if len(str(folder / "provider.sock").encode("utf-8")) >= 108:
            raise ValueError("Choose a shorter local temporary directory")
        code = flash[split:]
        (folder / "code.fd").write_bytes(code)
        serial = folder / "desktop.log"
        if preview:
            # Audit Mode starts a binary from this disc automatically. Check the
            # actual private copy before attaching it, even if the source moved.
            copy = folder / "OSWIZTOOLS.iso"
            shutil.copyfile(tools, copy)
            tools = tools_image(copy, args.tools_sha256)
        def lock():
            return setup_state.session(args.state, resume=True, variables=bytes(flash[:split]),
                                       preview_tools_sha256=args.tools_sha256 if preview else None,
                                       iso_sha256=enrollment,
                                       dvd_sha256=args.dvd_sha256.lower(),
                                       code_sha256=hashlib.sha256(code).hexdigest())

        with ExitStack() as session:
            if local_apps:
                # The enrolled disk, variables and checked tools are read-only
                # block devices. Only the Linux guest gets an app channel.
                import direct_desktop
                boot_cd, sierra = cd, None
                if recovery is not None:
                    import intel_preview
                    sierra = session.enter_context(intel_preview.recovery_source(cd, recovery, args.dvd_sha256))
                    if not recovery.boot_standalone:
                        boot_cd = sierra[0]
                state = session.enter_context(lock())
                print("GuestWiz is starting the Windows preview inside Linux. "
                      "Check Session log for CPU acceleration. Close the VM window to discard the session.", flush=True)
                cd.unchanged()
                with direct_desktop.process(qemu, boot_cd, folder, serial, local_apps=(state, tools), mac_apps=mac_enabled,
                                            local_sierra=sierra, local_display=local_display) as (desktop, _):
                    with ExitStack() as links:
                        if mac_enabled:
                            if desktop.mac is None:
                                raise RuntimeError("Missing Mac window channel")
                            source, buttons = button_link if button_link is not None else (mac_source(True), None)
                            links.enter_context(mac_view(desktop, folder, source, buttons=buttons,
                                                         app_channel=desktop.mac))
                        setup_host.wait_shell(desktop)
                    cd.unchanged()
                    log = desktop.transcript().splitlines()
                    if any(line.startswith("OW_LINUX_GUEST_STOPPED Apps ") and
                           line != "OW_LINUX_GUEST_STOPPED Apps exit status: 0" for line in log):
                        raise RuntimeError("The temporary Windows VM exited abnormally. The preview disk is read-only.")
                    if "OW_LINUX_MANAGER_FAILED" in log or any(
                            line.startswith("OW_LINUX_SESSION_ERROR ") for line in log):
                        raise RuntimeError("The Linux guest manager did not finish normally")
                return
            if demand is None:
                state = session.enter_context(lock())
            inside = getattr(args, "inside_oswiz", False)
            if handoff:
                import direct_desktop
                boot_cd = cd
                if recovery is not None:
                    import intel_preview
                    cd, intel, volume = session.enter_context(
                        intel_preview.recovery_source(cd, recovery, args.dvd_sha256))
                    if getattr(recovery, "boot_standalone", False) is not True:
                        boot_cd = cd
                runtime = direct_desktop.process(qemu, boot_cd, folder, serial,
                                                 mac_apps=mac_enabled or recovery is not None)
            elif fast:
                import fast_desktop
                runtime = fast_desktop.process(cd.path, args.iso_sha256, mac_apps=mac_enabled)
            else:
                cmd = desktop_command(qemu, cd.path, args.display, mac_apps=mac_enabled, inside_oswiz=inside)
                runtime = whpx.process(cmd, folder, serial, "desktop")
            with runtime as (desktop, desktop_timer):
                if not accelerated:
                    markers = ["KWL_CONSOLE_OPEN windows", "KWL_SURFACE_STARTED"]
                    if inside:
                        markers.extend(["KWL_CONSOLE_OPEN surfaces", "KWL_SETUP_LAUNCHED"])
                    text = desktop.wait(lambda s: all(marker in s for marker in markers), 450)
                    whpx.boot.verify(text.splitlines())
                    desktop_timer.cancel()
                cd.unchanged()
                if demand is not None:
                    # The guest waits only 30s for the initial greeting. Connect
                    # before the Mac stream, and keep both alive beyond Windows.
                    pipe = desktop.panel if accelerated else session.enter_context(cable(folder / "windows.sock"))
                    demand.greet(desktop, pipe)
                if tools:
                    tools_image(tools, args.tools_sha256)
                temporary = getattr(args, "temporary", False)
                if temporary:
                    print("Temporary app session. Windows disk and firmware changes will be discarded.", flush=True)
                if button_link is not None:
                    source, buttons = button_link
                else:
                    source, buttons = mac_source(mac_enabled, console=console), None
                channel = {"app_channel": desktop.mac} if accelerated and mac_enabled else {}
                if recovery is not None:
                    view = intel_preview.app_console(qemu, cd, folder, flash, desktop, intel, volume)
                else:
                    view = mac_view(desktop, folder, source, console=console, buttons=buttons, **channel)
                with view:
                    if demand is not None and not demand.start():
                        return setup_host.wait_shell(desktop)
                    with ExitStack() as guest:
                        if demand is not None:
                            cd.unchanged()
                            tools_image(tools, args.tools_sha256)
                            state = guest.enter_context(lock())
                            if not demand.connected():
                                return
                        command = windows_command(qemu, state, tools, "none" if inside else args.display,
                                                  temporary_folder=folder if temporary else None)
                        options = {"interactive": True} if accelerated else {}
                        with whpx.process(command, folder, serial, "installed Windows", **options) as (windows, timer):
                            timer.cancel()
                            if demand is not None:
                                serve_embedded(desktop, windows, folder, preview=True, active_panel=demand,
                                               surface_channel=desktop.surfaces if accelerated else None)
                            elif preview:
                                serve_embedded(desktop, windows, folder, preview=True)
                            elif inside:
                                serve_embedded(desktop, windows, folder)
                            else:
                                serve(desktop, windows, folder)
                    if demand is not None:
                        print("Windows stopped. ShellWiz remains available until you close OsWiz.", flush=True)
                        setup_host.wait_shell(desktop)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--iso", type=Path, required=True, help="combined OsWiz ISO or standalone ShellWiz CD")
    parser.add_argument("--install-sha256", help="original combined ISO digest for a standalone desktop CD")
    parser.add_argument("--iso-sha256", required=True)
    parser.add_argument("--dvd-sha256", required=True, help="embedded Windows DVD digest")
    parser.add_argument("--ovmf", type=Path, required=True, help="pinned firmware directory")
    parser.add_argument("--state", type=Path, required=True, help="existing installed SetupWiz state directory")
    parser.add_argument("--tools", type=Path, help="optional read-only guest tools CD")
    parser.add_argument("--tools-sha256")
    parser.add_argument("--temporary", action="store_true",
                        help="Use a disposable disk overlay and a temporary copy of firmware variables")
    parser.add_argument("--inside-oswiz", action="store_true",
                        help="Show the Windows console and app windows inside OsWiz only")
    apple = parser.add_mutually_exclusive_group()
    apple.add_argument("--mac-apps", action="store_true",
                       help="Also show approved Mac app windows from a private WZM1 stdin pipe")
    apple.add_argument("--mac-console", action="store_true",
                       help="View an already running Intel Mac VM from a private binary P6 stdin pipe")
    parser.add_argument("--mac-buttons", action="store_true",
                        help="Use a separate one-use Mac button offer from the launcher")
    parser.add_argument("--display", choices=["sdl", "gtk"], default="gtk",
                        help="local QEMU windows only (default: gtk)")
    try:
        args = parser.parse_args()
        if args.mac_buttons:
            with authorized_buttons(args) as link:
                run(args, button_link=link)
        else:
            run(args)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
