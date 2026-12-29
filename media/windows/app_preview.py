"""Prepare or boot an isolated Tiny11 application preview in OsWiz."""
import argparse
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
from types import SimpleNamespace

import deploy_new
import installed_apps
import setup_host
import whpx


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--preview", action="store_true", required=True,
                        help="Boot a temporary offline Windows Audit Mode session as Administrator")
    parser.add_argument("--prepare", action="store_true",
                        help="First create a separate blank virtual disk and deploy Tiny11 to it")
    parser.add_argument("--on-demand", action="store_true",
                        help="Start ShellWiz first. Prepare or boot Windows only when a Windows app is opened")
    parser.add_argument("--preload", action="store_true",
                        help="Boot a previously prepared offline Windows preview as ShellWiz opens")
    parser.add_argument("--linux-apps", action="store_true",
                        help="Let GuestWiz boot a prepared Windows preview inside OsWiz Linux")
    parser.add_argument("--local-display", action="store_true",
                        help="Use QEMU VGA with --linux-apps and a desktop built with --linux-display")
    desktop = parser.add_mutually_exclusive_group()
    desktop.add_argument("--handoff", action="store_true",
                         help="Boot KernelWiz and hand off to Linux with WHPX acceleration")
    desktop.add_argument("--fast", action="store_true",
                        help="Use the WSL2 GPU desktop with --on-demand or --preload")
    parser.add_argument("--prepare-warm", action="store_true",
                        help="Advance a new private copy to the first Windows Setup restart, then stop")
    parser.add_argument("--mac-apps", action="store_true",
                        help="View approved WZM1 app windows from a dedicated binary pipe")
    parser.add_argument("--mac-buttons", action="store_true",
                        help="Use a separate one-use Mac button offer from the launcher")
    parser.add_argument("--inside-oswiz", action="store_true",
                        help="Route the optional Mac feed to ShellWiz alongside the Windows apps")
    for option in ("state", "iso", "tools", "ovmf"):
        parser.add_argument("--" + option, type=Path, required=True)
    for option in ("iso", "tools", "install", "dvd"):
        parser.add_argument("--" + option + "-sha256", required=True)
    for option in ("source", "helper", "driver"):
        parser.add_argument("--" + option, type=Path)
    parser.add_argument("--helper-sha256")
    parser.add_argument("--recovery-iso", type=Path)
    parser.add_argument("--boot-standalone", action="store_true",
                        help="Boot the pinned handoff desktop and use the combined disc for installers only")
    parser.add_argument("--recovery-sha256")
    parser.add_argument("--intel-sha256")
    args = parser.parse_args(argv)
    if args.linux_apps and (not args.handoff or not args.preload):
        parser.error("--linux-apps requires --handoff --preload")
    if args.local_display and (not args.linux_apps or args.mac_apps):
        parser.error("--local-display requires --linux-apps without an external Mac feed")
    recovery = (args.recovery_iso, args.recovery_sha256, args.intel_sha256)
    if args.boot_standalone and not all(recovery):
        parser.error("--boot-standalone requires a verified recovery image")
    if any(v is not None for v in recovery) and (
            not all(recovery) or not args.handoff or args.mac_apps):
        parser.error("Local recovery needs a pinned ISO and Intel image with the handoff preview")
    if args.recovery_iso is not None and args.prepare and (
            not args.on_demand or args.source != args.recovery_iso
            or args.install_sha256.lower() != args.recovery_sha256.lower()):
        parser.error("First deployment requires Windows on demand and a single pinned combined ISO")
    accelerated = args.fast or args.handoff
    if args.preload and (not accelerated or args.on_demand or args.prepare or args.prepare_warm):
        parser.error("--preload needs an existing accelerated preview without --on-demand")
    if accelerated and not (args.on_demand or args.preload):
        parser.error("--fast or --handoff requires --on-demand or --preload")
    if args.prepare_warm and (not args.fast or args.prepare or args.mac_apps):
        parser.error("--prepare-warm requires --fast with an existing Windows-only preview")
    if args.mac_apps != args.inside_oswiz or (args.mac_buttons and not args.mac_apps):
        parser.error("Mac app viewing requires both --mac-apps and --inside-oswiz")
    inputs = (args.source, args.helper, args.driver, args.helper_sha256)
    if args.prepare and not all(inputs):
        parser.error("Preparation requires a source ISO, deployment helper, its digest and driver")
    if not args.prepare and any(value is not None for value in inputs):
        parser.error("Installation inputs are only used with --prepare")
    return args


def prepare(args, *, progress=None):
    if not args.prepare or os.path.lexists(args.state):
        raise ValueError("Preparation requires a new preview directory")
    if not installed_apps.tools_image(args.tools, args.tools_sha256):
        raise ValueError("Preview requires a verified tools CD")
    with whpx.Disc(args.iso) as cd:
        whpx.verified_desktop(cd, args)
        cd.unchanged()
    print("Preparing a separate Windows preview base. This may take several minutes.", flush=True)
    with tempfile.TemporaryDirectory(prefix="ow-check-") as tmp:
        deployment = SimpleNamespace(
            deploy_new=True, check_boot=False, state=args.state, iso=args.source,
            iso_sha256=args.install_sha256, dvd_sha256=args.dvd_sha256,
            ovmf=args.ovmf, driver=args.driver, helper=args.helper, helper_sha256=args.helper_sha256,
            evidence=Path(tmp) / "setup", owner="OsWiz Lab", locale="en-US", keyboard="en-US",
            timezone="UTC")
        if progress is None:
            deploy_new.run(deployment, preview_tools_sha256=args.tools_sha256)
        else:
            deploy_new.run(deployment, preview_tools_sha256=args.tools_sha256, progress=progress)


class Demand(setup_host.Monitor):
    """Wait for one guest request. Only the host chooses media, state and permissions."""

    def __init__(self, args):
        super().__init__(None, None)
        self.args = args
        self.desktop = self.checkpoint = None
        self.closed = self.requested = False

    def greet(self, desktop, pipe):
        if self.desktop is not None:
            raise RuntimeError("The on-demand session is already connected")
        self.desktop, self.stream = desktop, pipe
        if self.args.preload:
            # SetupWiz's existing automatic preview mode sends a single
            # resume request. Only the host can select this startup policy.
            pipe.sendall(b"OWS1\x9f")
            print("Starting the offline Windows preview as ShellWiz opens.", flush=True)
            return
        pipe.sendall(b"OWS1\x9c" if self.args.prepare else b"OWS1\x9d")
        print("ShellWiz is starting. Windows stays off until you open a Windows app.", flush=True)

    def connected(self):
        # Until the provider is running the guest has no controls or video
        # acknowledgements to send. A cancellation or EOF is terminal.
        if self.closed:
            return False
        try:
            if (self.desktop.vm.poll() is not None or "KWL_SETUP_EXIT" in self.desktop.transcript()
                    or select.select([self.stream], [], [], 0)[0]):
                self.closed = True
        except (ValueError, OSError):
            self.closed = True
        return not self.closed

    def tick(self, vm, now, step):
        # Never forward guest input into the deployment environment. Once
        # writing has begun, allow the offline disk transaction to finish even
        # if the user closed the desktop. No startup follows a disconnect.
        if step == self.checkpoint or not self.connected():
            return
        labels = deploy_new.Preview.labels
        self.checkpoint = step
        try:
            self.report(3, labels[step], install=(list(labels).index(step)+1, len(labels)+1))
        except (OSError, ValueError):
            self.closed = True

    def start(self):
        if self.requested or self.closed or self.desktop is None:
            raise RuntimeError("Expected one request on a live on-demand session")
        self.requested = True
        line = setup_host.request(self.stream, self.desktop)
        if line is None:
            self.closed = True
            return False
        expected = b'{"mode":"resume"}\n' if self.args.preload else b'{"mode":"preview-apps"}\n'
        if line != expected:
            raise ValueError("Unexpected Windows app request")
        if not self.connected():
            return False
        if not self.args.preload:
            print("ShellWiz requested an offline Windows application.", flush=True)
        status = "ShellWiz is running on WSL2" if self.args.fast else "KernelWiz and ShellWiz are running"
        self.report(1, "KernelWiz started Linux and ShellWiz" if self.args.handoff else status)
        if self.args.prepare:
            self.report(2, "Verifying the Tiny11 installation media")
            try:
                prepare(self.args, progress=self)
            except ConnectionAbortedError:
                if self.closed:
                    return False
                raise
        if not self.connected():
            return False
        self.report(2, "Checking the offline preview disk")
        return True


def run(args):
    if not args.preview:
        raise ValueError("Choose --preview to use the offline test environment")
    if args.prepare_warm:
        import warm_preview
        return warm_preview.prepare(args, args.state.with_name("Ready-" + args.state.name))
    if args.mac_buttons:
        # Reject a failed handshake before creating a new preview disk.
        with installed_apps.authorized_buttons(args) as link:
            return launch(args, button_link=link)
    if args.mac_apps:
        installed_apps.check_mac_pipe(False)
    launch(args)


def launch(args, *, button_link=None):
    if args.prepare and not args.on_demand:
        prepare(args)
    print("Preview only. Windows will start in Audit Mode as Administrator in an offline VM.\n"
          "The Windows apps link automatically. All session changes are temporary.", flush=True)
    session = SimpleNamespace(
        iso=args.iso, iso_sha256=args.iso_sha256, install_sha256=args.install_sha256,
        state=args.state, dvd_sha256=args.dvd_sha256, ovmf=args.ovmf,
        tools=args.tools, tools_sha256=args.tools_sha256, display="gtk",
        temporary=True, inside_oswiz=True, mac_apps=args.mac_apps, mac_console=False,
        fast=args.fast, handoff=args.handoff, linux_apps=args.linux_apps, local_display=args.local_display)
    if args.recovery_iso is not None:
        recovery = SimpleNamespace(iso=args.recovery_iso, iso_sha256=args.recovery_sha256,
                                   intel_sha256=args.intel_sha256, boot_standalone=args.boot_standalone)
        installed_apps.run(session, preview=True, demand=Demand(args), recovery=recovery)
    elif args.on_demand or args.preload:
        installed_apps.run(session, preview=True, button_link=button_link, demand=Demand(args))
    else:
        installed_apps.run(session, preview=True, button_link=button_link)


if __name__ == "__main__":
    try:
        run(arguments())
    except (ValueError, RuntimeError, EOFError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"App preview stopped. {exc}")
