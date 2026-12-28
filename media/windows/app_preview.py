"""Prepare or boot an isolated Tiny11 application preview in OsWiz."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace

import deploy_new
import installed_apps
import whpx


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--preview", action="store_true", required=True,
                        help="Boot a temporary offline Windows Audit Mode session as Administrator")
    parser.add_argument("--prepare", action="store_true",
                        help="First create a separate blank virtual disk and deploy Tiny11 to it")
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
    args = parser.parse_args(argv)
    if args.mac_apps != args.inside_oswiz or (args.mac_buttons and not args.mac_apps):
        parser.error("Mac app viewing requires both --mac-apps and --inside-oswiz")
    inputs = (args.source, args.helper, args.driver, args.helper_sha256)
    if args.prepare and not all(inputs):
        parser.error("Preparation requires a source ISO, deployment helper, its digest and driver")
    if not args.prepare and any(value is not None for value in inputs):
        parser.error("Installation inputs are only used with --prepare")
    return args


def prepare(args):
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
        deploy_new.run(deployment, preview_tools_sha256=args.tools_sha256)


def run(args):
    if not args.preview:
        raise ValueError("Choose --preview to use the offline test environment")
    if args.mac_buttons:
        # Reject a failed handshake before creating a new preview disk.
        with installed_apps.authorized_buttons(args) as link:
            return launch(args, button_link=link)
    if args.mac_apps:
        installed_apps.check_mac_pipe(False)
    launch(args)


def launch(args, *, button_link=None):
    if args.prepare:
        prepare(args)
    print("Preview only. Windows will start in Audit Mode as Administrator in an offline VM.\n"
          "The Windows apps link automatically. All session changes are temporary.", flush=True)
    session = SimpleNamespace(
        iso=args.iso, iso_sha256=args.iso_sha256, install_sha256=args.install_sha256,
        state=args.state, dvd_sha256=args.dvd_sha256, ovmf=args.ovmf,
        tools=args.tools, tools_sha256=args.tools_sha256, display="gtk",
        temporary=True, inside_oswiz=True, mac_apps=args.mac_apps, mac_console=False)
    installed_apps.run(session, preview=True, button_link=button_link)


if __name__ == "__main__":
    try:
        run(arguments())
    except (ValueError, RuntimeError, EOFError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"App preview stopped. {exc}")
