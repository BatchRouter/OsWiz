"""Preview Tiny11 and an Intel EFI disc inside OsWiz without saving a combined ISO."""
import argparse
from contextlib import ExitStack, contextmanager
import ctypes
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import direct_desktop
import preview_drive
from preview_locks import locked_file
import setup_host
import setup_state
from builder import digest
from compact_disc import LogicalDisc, Reader, Writer, author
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
    parser.add_argument("--sierra-diagnostics", action="store_true",
                        help="Rebuild the temporary Sierra boot disc using a pinned local diagnostic loader")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check-only", action="store_true", help="Verify without starting a VM")
    action.add_argument("--boot", action="store_true", help="Open the 1080p diskless preview")
    args = parser.parse_args(argv)
    pair = (args.tiny11_iso, args.tiny11_report, args.intel_iso, args.intel_sha256)
    if args.source is not None or args.source_sha256 is not None:
        if not (args.source and args.source_sha256) or any(x is not None for x in pair):
            parser.error("Choose either a pinned combined ISO or a Tiny11 and Intel EFI pair")
    elif not all(pair):
        parser.error("Supply Tiny11, its matching report, an Intel ISO and its trusted digest")
    return args


@contextmanager
def diagnostic_disc(source, volume, folder, lock):
    """Reauthor the OsWiz EFI disc. Only the exact checked GPT comes from the source."""
    from macos import sierra

    if volume is None or volume.length != recovery_iso.DISC_SIZE or volume.flags:
        raise ValueError("Sierra diagnostics need the verified Sierra recovery volume")
    tools, trusted = sierra.configuration()
    fat = recovery_iso.trusted_boot_image(lock(tools / "recovery.efi"), trusted,
                                          lock(tools / "OpenHfsPlus.efi"))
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
        if args.sierra_diagnostics:
            name = intel_media.INTEL
            intel, region, sources[name], sha = stack.enter_context(
                diagnostic_disc(sources[name], recovery, folder, lock))
            meta["macos"] = {"profile": "intel-efi", "bytes": intel.size, "sha256": sha}
            meta["files"][name] = {"bytes": intel.size, "sha256": sha}
            report("Temporary Sierra boot disc rebuilt with the pinned local loader")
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


def check_memory():
    # 7.5 GiB for Linux and its guests, with headroom for the host.
    status = (ctypes.c_ulonglong * 8)()
    status[0] = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("Cannot check available memory")
    if min(status[2], status[4]) < 10 << 30:
        raise ValueError("Allow 10 GiB of available RAM and commit capacity for the compact preview")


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


def run(args):
    if sys.platform != "win32":
        raise ValueError("The compact preview uses Windows file locks")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if args.boot and not qemu:
        raise ValueError("Select QEMU with WHPX to boot a preview")
    with tempfile.TemporaryDirectory(prefix="owp-") as tmp:
        folder = scratch_root(tmp) / "vm"
        setup_state._mkdir(folder)
        if not setup_state._private(folder, True) or len(str(folder / "log.sock").encode()) >= 108:
            raise ValueError("Use a short private local temporary directory")
        with prepare(args, folder) as (cd, path):
            if not args.boot:
                return
            check_memory()
            with direct_desktop.process(str(Path(qemu).absolute()), cd, folder, folder / "desktop.log",
                                        installer=True, boot_disc=True, local_display=True,
                                        preview_drive=path) as (desktop, _):
                setup_host.wait_shell(desktop)
                transcript = desktop.transcript()
                if "OW_LINUX_MANAGER_FAILED" in transcript:
                    raise RuntimeError("The Linux guest manager did not finish normally")
                if "OW_LINUX_PREVIEW_LOST" in transcript:
                    raise RuntimeError("One of the installer previews stopped unexpectedly. No VM disk was saved.")


if __name__ == "__main__":
    try:
        run(arguments())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
