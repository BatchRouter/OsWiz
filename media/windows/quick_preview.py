"""Preview Tiny11 and Intel EFI in OsWiz and optionally save the exact verified DVD."""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import direct_desktop
from direct_desktop import check_memory
import preview_drive
from preview_locks import locked_file
import setup_host
import setup_state
from builder import digest
from compact_disc import LogicalDisc, Reader, Writer, author, check_destination, staged_preview
from disc import Archive, Disc, SECTOR
from macos import intel_media, recovery_iso
from pack_windows import plan, verify
from refresh import WINDOWS, pin


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--base-iso", type=Path, required=True, help="Standalone GuestWiz desktop")
    parser.add_argument("--base-sha256", required=True)
    parser.add_argument("--tiny11-iso", type=Path)
    parser.add_argument("--tiny11-report", type=Path)
    parser.add_argument("--intel-iso", type=Path)
    parser.add_argument("--intel-sha256")
    parser.add_argument("--source", type=Path, help="Reuse both installers from a combined ISO")
    parser.add_argument("--source-sha256")
    parser.add_argument("--save-after-preview", type=Path, metavar="NEW.iso",
                        help="After Stop session and VM exit, save the exact verified DVD")
    parser.add_argument("--vm-library", type=Path, help="Library for ISO export or a ready Windows app preview")
    parser.add_argument("--prepared-apps", metavar="BUILD_SHA256",
                        help="Use an existing offline lab disk with automatic temporary Administrator sign-in")
    parser.add_argument("--app-kit", type=Path, help="Trusted local kit with firmware and the pinned tools CD")
    loader = parser.add_mutually_exclusive_group()
    loader.add_argument("--sierra-diagnostics", action="store_true",
                        help="Rebuild the temporary Sierra boot disc using a pinned local diagnostic loader")
    loader.add_argument("--sierra-console", action="store_true",
                        help="Boot the read-only Sierra recovery shell with a pinned console loader")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check-only", action="store_true", help="Verify without starting a VM")
    action.add_argument("--boot", action="store_true", help="Open the selected 1080p preview")
    args = parser.parse_args(argv)
    if args.save_after_preview and not args.boot:
        parser.error("--save-after-preview requires --boot")
    if args.prepared_apps is not None:
        if args.sierra_console:
            parser.error("--sierra-console is only available in the diskless installer pair")
        if not (args.prepared_apps and args.vm_library and args.app_kit) or args.save_after_preview:
            parser.error("--prepared-apps requires --vm-library and --app-kit, and cannot export an ISO")
    elif args.app_kit or (args.vm_library and not args.save_after_preview):
        parser.error("--app-kit needs --prepared-apps. Use --vm-library only for apps or ISO export")
    pair = (args.tiny11_iso, args.tiny11_report, args.intel_iso, args.intel_sha256)
    if args.source is not None or args.source_sha256 is not None:
        if not (args.source and args.source_sha256) or any(x is not None for x in pair):
            parser.error("Choose either a pinned combined ISO or a Tiny11 and Intel EFI pair")
    elif not all(pair):
        parser.error("Supply Tiny11, its matching report, an Intel ISO and its trusted digest")
    return args


@contextmanager
def diagnostic_disc(source, volume, folder, lock, *, console=False):
    """Reauthor the OsWiz EFI disc. Only the exact checked GPT comes from the source."""
    from macos import sierra

    if volume is None or volume.length != recovery_iso.DISC_SIZE or volume.flags:
        raise ValueError("Sierra diagnostics need the verified Sierra recovery volume")
    tools, trusted = sierra.configuration(console=console)
    fat = recovery_iso.trusted_boot_image(lock(tools / "recovery.efi"), trusted,
                                          lock(tools / "OpenHfsPlus.efi"))
    # A pinned loader can still be the wrong build for this preview. The
    # console build uses the local keyboard and never redirects to COM1.
    prompt = "boot.efi -v -s debug=0x100\0".encode("utf-16le")
    if (prompt in fat) != console:
        raise ValueError("Select the matching recovery-console loader and --sierra-console together")
    path, offset = source
    offset += volume.start
    literal = folder / "sierra-layout.bin"
    # Read the GPT at its absolute offset in the locked source. An embedded
    # Archive is a bounded view and has no file descriptor for POSIX pread.
    with (Reader([(path, offset, volume.length)]) as wrapped,
          recovery_iso.recovery_layout(fat, wrapped) as layout):
        layout.force_consistency()
        start = layout.get_record(iso_path="/BASE.GPT;1").extent_location() * SECTOR
        with path.open("rb") as original:
            target = Writer(layout.pvd.space_size * SECTOR, [(start, path, offset, volume.length)],
                            literal, {path: original})
            layout.write_fp(target, blocksize=4 << 20)
            expected = target.seal()
    with lock(literal).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").digest() != expected:
            raise ValueError("Sierra layout changed during sealing")
    with Reader(target.runs) as rebuilt:
        intel_media.probe(rebuilt, rebuilt.size)
        region = recovery_iso.volume(rebuilt, rebuilt.size)
        if region is None or region.start != start or region.length != volume.length:
            raise ValueError("Rebuilt Sierra volume differs from the verified source")
        rebuilt.seek(0)
        digest = recovery_iso.digest(rebuilt, rebuilt.size)
        rebuilt.seek(0)
        yield rebuilt, region, (path, offset), digest
        rebuilt.unchanged()


@contextmanager
def prepare(args, folder):
    """Keep author, sealed layout and file locks alive through the last VM read."""
    started = time.monotonic()

    def report(phase):
        print(f"Preview +{time.monotonic() - started:.1f}s  {phase}", flush=True)

    with ExitStack() as stack:
        def lock(path):
            return stack.enter_context(locked_file(path))

        def disc(path, expected):
            cd = stack.enter_context(Disc(lock(path)))
            pin(cd, digest(expected))
            return cd

        base = disc(args.base_iso, args.base_sha256)
        if (base.meta.get("desktop_mode") != "kernelwiz-handoff-v1"
                or base.meta.get("guest_media") != "ahci-v1"):
            raise ValueError("Choose a GuestWiz desktop with AHCI DVD discovery")
        key = "boot/guest.bin"
        sources = {key: (base.path, base.locate(key).start)}
        if args.source is not None:
            original = disc(args.source, args.source_sha256)
            if intel_media.INTEL not in original.meta["files"]:
                raise ValueError("The source must contain an Intel EFI disc. IPSW restore needs a Mac.")
            meta = plan(base, original, None, None)

            def embedded(name):
                region = original.section(name)[0]
                sources[name] = (original.path, region.start)
                return stack.enter_context(Archive(original.stream, region))

            dvd, intel = embedded(WINDOWS[0]), embedded(intel_media.INTEL)
        else:
            windows_path = lock(args.tiny11_iso)
            trusted = verify(windows_path, lock(args.tiny11_report))
            for warning in trusted["warnings"]:
                print("Tiny11 builder warning", warning, flush=True)
            intel_path = lock(args.intel_iso)
            mac = intel_media.inspect(intel_path, digest(args.intel_sha256))
            meta = plan(base, None, windows_path, trusted, mac)
            dvd = stack.enter_context(windows_path.open("rb"))
            intel = stack.enter_context(intel_path.open("rb"))
            sources.update({WINDOWS[0]: (windows_path, 0), intel_media.INTEL: (intel_path, 0)})

        recovery = recovery_iso.volume(intel, meta["files"][intel_media.INTEL]["bytes"])
        intel.seek(0)
        region = None
        if args.sierra_diagnostics or args.sierra_console:
            name = intel_media.INTEL
            intel, region, sources[name], sha = stack.enter_context(
                diagnostic_disc(sources[name], recovery, folder, lock, console=args.sierra_console))
            meta["macos"] = {"profile": "intel-efi", "bytes": intel.size, "sha256": sha}
            meta["files"][name] = {"bytes": intel.size, "sha256": sha}
            report("Temporary Sierra boot disc rebuilt with the pinned local loader")
            if args.sierra_console:
                report("Diskless Sierra single-user shell. Choose Intel EFI controls and press F12 to return.")
        if recovery is None and base.meta.get("intel_media") != "efi-dvd-v1":
            raise ValueError("Generic Intel EFI needs a desktop with EFI DVD support")
        report("Source media verified")
        literal = folder / "layout.bin"
        runs, sha = author(base, meta, dvd, intel, sources, literal, lock, report,
                           recovery_region=region)
        report("Logical DVD and every embedded payload verified")
        path = folder / "preview.vmdk"
        data = preview_drive.descriptor(runs)
        with path.open("xb") as file:
            file.write(data)
        path = lock(path)
        if path.read_bytes() != data:
            raise ValueError("Optical descriptor changed during preparation")
        view = stack.enter_context(LogicalDisc(runs))
        view.preview_sha256 = sha
        base.unchanged()
        if args.source is not None:
            original.unchanged()
        label = "Sierra Recovery" if recovery is not None else "Intel EFI"
        used = literal.stat().st_size + len(data)
        if region is not None:
            used += (folder / "sierra-layout.bin").stat().st_size
        print(f"Verified Tiny11 and {label}. Logical DVD {view.stream.size:,} bytes. "
              f"Temporary layout {used:,} bytes.", flush=True)
        print("Private preview SHA-256", sha, flush=True)
        yield view, path
        view.unchanged()


def scratch_root(tmp):
    # Windows can supply a DOS short name in TEMP. Expand only this newly
    # created directory. Preserve strict path checks for user-selected media.
    path = Path(tmp).absolute()
    for parent in reversed(path.parents):
        setup_state._check(parent, directory=True, parent=True)
    identity = setup_state._check(path, directory=True, parent=True)
    resolved = path.resolve(strict=True)
    if setup_state._check(resolved, directory=True, parent=True) != identity:
        raise ValueError("Temporary directory identity changed")
    return resolved


class IncompletePreview(RuntimeError):
    """The preview ended before both displays and a clean stop were observed."""


def completed_preview(transcript):
    lines = transcript.splitlines()
    if any(line.startswith(("OW_LINUX_SESSION_ERROR", "OW_LINUX_MANAGER_FAILED",
                            "OW_LINUX_PREVIEW_LOST", "OW_LINUX_GUEST_PANIC")) for line in lines):
        return False
    try:
        checked = lines.index("OW_LINUX_DVD_VERIFIED")
        live = lines.index("OW_LINUX_DUAL_VIDEO", checked + 1)
        ended = lines.index("OW_LINUX_PREVIEW_ENDED", live + 1)
    except ValueError:
        return False
    stopped = lines[live + 1:ended]
    return ("OW_LINUX_GUEST_STOPPED Windows exit status: 0" in stopped
            and any(f"OW_LINUX_GUEST_STOPPED {kind} exit status: 0" in stopped
                    for kind in ("Sierra", "IntelEfi")))


def run(args):
    if sys.platform != "win32":
        raise ValueError("The compact preview uses Windows file locks")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if args.boot and not qemu:
        raise ValueError("Select QEMU with WHPX to boot a preview")
    if args.boot:
        # Avoid locking and rehashing multi-gigabyte inputs when the host
        # already lacks capacity. Check again immediately before QEMU starts.
        check_memory(apps=bool(args.prepared_apps))
    out = args.save_after_preview
    if out and args.vm_library:
        import vm_library
        vm_library.local(out)
        vm_library.local(args.vm_library)
    with tempfile.TemporaryDirectory(prefix="owp-") as tmp, ExitStack() as export:
        folder = scratch_root(tmp) / "vm"
        setup_state._mkdir(folder)
        if not setup_state._private(folder, True) or len(str(folder / "log.sock").encode()) >= 108:
            raise ValueError("Use a short private local temporary directory")
        with prepare(args, folder) as (cd, path):
            if args.prepared_apps:
                from compact_apps import prepared, wait_for_apps
                with prepared(cd, args) as (devices, intel):
                    if args.boot:
                        check_memory(apps=True)
                        with direct_desktop.process(str(Path(qemu).absolute()), cd, folder, folder / "desktop.log",
                                                    local_apps=devices, local_sierra=intel, local_display=True,
                                                    preview_drive=path) as (desktop, _):
                            wait_for_apps(desktop)
                return
            if not args.boot:
                return
            if out:
                check_destination(out, cd.stream.size)
                print("Wait for both displays. Choose Stop session, then close QEMU to save this ISO.",
                      flush=True)
            check_memory(apps=False)
            transcript = ""
            with direct_desktop.process(str(Path(qemu).absolute()), cd, folder, folder / "desktop.log",
                                        installer=True, boot_disc=True, local_display=True,
                                        preview_drive=path) as (desktop, _):
                setup_host.wait_shell(desktop)
                transcript = desktop.transcript()
                if "OW_LINUX_MANAGER_FAILED" in transcript:
                    raise RuntimeError("The Linux guest manager did not finish normally")
                if "OW_LINUX_PREVIEW_LOST" in transcript:
                    raise RuntimeError("One of the installer previews stopped unexpectedly. No VM disk was saved.")
            if out:
                if not completed_preview(transcript):
                    raise IncompletePreview("Preview ended before both guests stopped cleanly. No ISO was saved.")
                sha, meta = cd.preview_sha256, cd.meta
                print("Writing and verifying the exact preview DVD…", flush=True)
                commit = export.enter_context(staged_preview(cd, sha, out))
        if out:
            # prepare() rechecks all original file identities as it releases the locks.
            commit()
            print("Saved private ISO", sha, out, flush=True)
            if args.vm_library:
                try:
                    vm_library.record_product(args.vm_library, out, sha, verified_manifest=meta)
                except (ValueError, OSError) as exc:
                    raise ValueError(f"ISO saved. VM registration failed: {exc}") from exc


if __name__ == "__main__":
    try:
        run(arguments())
    except IncompletePreview as error:
        print(str(error), file=sys.stderr)
        sys.exit(3)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
