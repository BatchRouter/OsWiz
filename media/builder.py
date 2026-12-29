"""Build a private OsWiz ISO using a trusted desktop base on Linux or Windows/WSL."""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from make import validate_tiny11
from disc import Disc
from macos import sierra

HERE = Path(__file__).resolve().parent
WSL = ["wsl.exe", "-d", os.environ.get("OSWIZ_WSL", "Ubuntu-24.04"), "--exec"]


def translate(path):
    if os.name == "nt":
        return subprocess.check_output(WSL + ["wslpath", "-a", "-u", path.absolute().as_posix()],
                                       encoding="utf-8").strip()
    return str(path.absolute())


def digest(text):
    if not text or not re.fullmatch("[0-9a-fA-F]{64}", text.strip()):
        raise ValueError("Supply the expected SHA-256 for each input")
    return text.strip().lower()


def command(args):
    tiny11 = validate_tiny11(args, args.windows)
    chosen = [(args.base_iso, args.base_sha256, "--base-iso", "--base-sha256")]
    intel = getattr(args, "intel_iso", None)
    intel_hash = getattr(args, "intel_sha256", None)
    if intel or intel_hash:
        if args.macos or args.macos_sha256:
            raise ValueError("Choose either an Intel EFI ISO or an Apple silicon IPSW")
        if not (tiny11 and os.name == "nt" and os.environ.get("OSWIZ_NATIVE_PACK") == "1"
                and os.environ.get("OSWIZ_OPTICAL_LAYOUT") == "python"):
            raise ValueError("Intel EFI discs require the Windows native Tiny11 builder")
        chosen.append((intel, intel_hash, "--intel-iso", "--intel-sha256"))
    apple = (args.macos, args.macos_sha256, "--macos-image", "--macos-sha256")
    if args.macos and args.macos.suffix.lower() == ".dmg":
        if not (tiny11 and os.name == "nt" and os.environ.get("OSWIZ_NATIVE_PACK") == "1"
                and os.environ.get("OSWIZ_OPTICAL_LAYOUT") == "python"):
            raise ValueError("Sierra needs the native Windows Tiny11 builder")
        if args.macos_sha256 and digest(args.macos_sha256) != sierra.INSTALLER:
            raise ValueError("Only the tested Sierra InstallOS.dmg digest is supported")
        sierra.configuration()
        apple = (args.macos, sierra.INSTALLER, "--sierra-dmg", "--sierra-sha256")
    for pair in ((args.windows, args.windows_sha256, "--windows-iso", "--windows-sha256"), apple):
        if pair[0] or pair[1]:
            chosen.append(pair)
    refreshing = getattr(args, "refresh", False)
    if refreshing:
        if len(chosen) != 1 or args.stock or args.require_all or str(args.image_index) != "1" or args.locale != "en-US":
            raise ValueError("A refresh keeps the original installers and Windows settings")
        chosen.append((args.source, args.source_sha256, "--source", "--source-sha256"))
    elif getattr(args, "source", None) or getattr(args, "source_sha256", None):
        raise ValueError("Select --refresh to use an existing combined image")
    elif (len(chosen) == 1 and not tiny11) or (args.require_all and len(chosen) + int(tiny11) != 3):
        raise ValueError("Select both installers" if args.require_all else "Select at least one installer")
    out = args.output
    if not out or out.suffix.lower() != ".iso" or not out.parent.is_dir() or out.exists() or out.is_symlink():
        raise ValueError("Choose a new .iso in an existing directory")
    if not 1 <= int(args.image_index) <= 65535 or not re.fullmatch("[a-z]{2}-[A-Z]{2}", args.locale):
        raise ValueError("Check Windows image index and locale (for example 1 and en-US)")
    for file, sha, flag, _ in chosen:
        if not file or file.is_symlink() or not file.is_file():
            raise ValueError(f"{flag} needs a regular local file")
        digest(sha)
    native = os.name == "nt" and os.environ.get("OSWIZ_NATIVE_PACK") == "1"
    reuse = False
    if native and refreshing and not tiny11 and os.environ.get("OSWIZ_OPTICAL_LAYOUT") == "python":
        # Inspect only the profile for routing. The worker must verify the
        # original disc pin and the resulting payloads before publication.
        with Disc(args.source) as source:
            profile = source.meta.get("windows")
            reuse = isinstance(profile, dict) and profile.get("profile") == "tiny11"
    if native and (tiny11 or reuse):
        cmd = [sys.executable, "-B", "-u", str(HERE / "pack_windows.py"),
               "--output", str(out)]
        if reuse:
            cmd.append("--reuse-tiny11")
        else:
            cmd.extend(["--tiny11-iso", str(args.tiny11_iso), "--tiny11-report", str(args.tiny11_report)])
        for file, sha, flag, hash_flag in chosen:
            cmd.extend([flag, str(file), hash_flag, digest(sha)])
        if args.require_all:
            cmd.append("--require-all")
        if getattr(args, "vm_library", None):
            cmd.extend(["--vm-library", str(args.vm_library)])
        return cmd
    cmd = WSL.copy() if os.name == "nt" else []
    tools = os.environ.get("OSWIZ_BUILD_TOOLS")
    modules = os.environ.get("OSWIZ_BUILD_MODULES") if tiny11 else None
    if tools or modules:
        cmd.append("env")
    if tools:
        cmd.extend([f"PATH={tools}/usr/bin:/usr/bin:/bin",
                    f"LD_LIBRARY_PATH={tools}/usr/lib/x86_64-linux-gnu:{tools}/lib/x86_64-linux-gnu",
                    f"GRUB_DIR={tools}/usr/lib/grub/i386-pc"])
    if modules:
        cmd.append(f"PYTHONPATH={modules}")
    script = "refresh.py" if refreshing else "make.py"
    cmd.extend(["python3", "-B", "-u", translate(HERE / script), "--output", translate(out)])
    if tiny11:
        cmd.extend(["--tiny11-iso", translate(args.tiny11_iso), "--tiny11-report", translate(args.tiny11_report)])
    elif not refreshing:
        cmd.extend(["--image-index", str(args.image_index), "--locale", args.locale])
    for file, sha, flag, hash_flag in chosen:
        cmd.extend([flag, translate(file), hash_flag, digest(sha)])
    for name in ("stock", "require_all"):
        if getattr(args, name):
            cmd.append("--" + name.replace("_", "-"))
    return cmd


def diagnostic_tools(*, console=False):
    tools, _ = sierra.configuration(console=console)
    if not all((tools / name).is_file() for name in ("recovery.efi", "OpenHfsPlus.efi")):
        raise ValueError("Sierra diagnostics need the local recovery loader and HFS driver")


def prepared_enabled(library):
    if not library:
        return False
    import vm_library
    try:
        vm_library.kit_pin("TOOLS")
    except ValueError:
        return False
    return True


def prepared_builds(args):
    """Filter by declared DVD identity only. The worker verifies the locked media and disk."""
    import vm_library
    from windows.slim.tiny11 import report_info

    if args.refresh:
        vm_library.check_source(args.source.absolute())
        with Disc(args.source) as cd:
            dvd = cd.section(vm_library.WINDOWS[0])[1]
            intel = cd.section(vm_library.INTEL)[1]
            cd.unchanged()
    else:
        report = vm_library.local(args.tiny11_report.absolute())
        info = report.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 16 << 20:
            raise ValueError("Expected a regular local Tiny11 job report")
        dvd, _ = report_info(json.loads(report.read_text(encoding="utf-8-sig")), args.tiny11_iso.lstat().st_size)
        intel = digest(args.intel_sha256)
    # A compact DVD has no registered identity. Include the source build itself if ready.
    target = argparse.Namespace(iso=None, dvd=dvd, intel=intel)
    return vm_library.compatible_previews(args.vm_library, vm_library.entries(args.vm_library), target)


def choose_prepared(parent, builds):
    import tkinter as tk
    from tkinter import ttk
    if not builds:
        raise ValueError("No prepared Windows lab matches this Tiny11 DVD and the current tools. "
                         "No installation will be created.")
    dialog = tk.Toplevel(parent)
    dialog.title("Preview Windows apps")
    dialog.transient(parent)
    panel = ttk.Frame(dialog, padding=18)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="Choose the original build of a prepared Windows lab").pack(anchor="w")
    menu = ttk.Combobox(panel, state="readonly", width=76, values=[b.label() for b in builds])
    menu.pack(fill="x", pady=8)
    identity = tk.StringVar(master=dialog)
    ttk.Label(panel, textvariable=identity).pack(anchor="w")
    ttk.Label(panel, wraplength=530, justify="left", text=(
        "Run real Windows apps inside OsWiz Linux with the exact matching Tiny11 DVD. "
        "Windows signs in automatically as Administrator in a temporary offline session. "
        "All Windows changes are discarded. The Intel installer is view only.")).pack(anchor="w", pady=12)
    selected = None

    def confirm():
        nonlocal selected
        index = menu.current()
        if 0 <= index < len(builds):
            selected = builds[index].iso
            dialog.destroy()

    launch = ttk.Button(panel, text="Start preview", command=confirm, state="disabled")
    launch.pack(side="right")
    ttk.Button(panel, text="Cancel", command=dialog.destroy).pack(side="right", padx=8)

    def show_build(_event):
        index = menu.current()
        if 0 <= index < len(builds):
            identity.set("ISO SHA-256   " + builds[index].iso)
            launch.state(["!disabled"])

    menu.bind("<<ComboboxSelected>>", show_build)
    dialog.wait_visibility()
    dialog.grab_set()
    menu.focus_set()
    parent.wait_window(dialog)
    return selected


def preview_command(args, *, save=False, diagnostics=False, prepared_apps=None, console=False):
    """Boot the compact DVD. Only the explicit save action may export it."""
    if os.name != "nt":
        raise ValueError("The compact VM preview requires Windows and WHPX")
    if console and (diagnostics or prepared_apps is not None):
        raise ValueError("Use the Sierra recovery shell with the installer pair and turn off serial diagnostics.")
    result = [sys.executable, "-B", "-u", str(HERE / "windows" / "quick_preview.py"),
              "--boot", "--base-iso", str(args.base_iso.absolute()),
              "--base-sha256", digest(args.base_sha256)]
    if prepared_apps is not None:
        if save:
            raise ValueError("A prepared Windows app preview cannot save an ISO")
        if not prepared_enabled(getattr(args, "vm_library", None)):
            raise ValueError("Configure the VM library and trusted tools for prepared apps")
        result.extend(["--prepared-apps", digest(prepared_apps), "--vm-library",
                       str(args.vm_library.absolute()), "--app-kit", str(HERE.parent)])
    if save:
        out = args.output
        if not out or out.suffix.lower() != ".iso" or not out.parent.is_dir() or os.path.lexists(out):
            raise ValueError("Choose a new .iso in an existing directory")
        result.extend(["--save-after-preview", str(out.absolute())])
        if getattr(args, "vm_library", None):
            result.extend(["--vm-library", str(args.vm_library.absolute())])
    if diagnostics:
        diagnostic_tools()
        result.append("--sierra-diagnostics")
    if console:
        diagnostic_tools(console=True)
        result.append("--sierra-console")
    tiny = validate_tiny11(args, args.windows)
    if args.refresh:
        if not args.source or tiny or args.windows or args.macos or getattr(args, "intel_iso", None):
            raise ValueError("Choose an existing Tiny11 and Intel EFI ISO and leave replacement fields blank")
        return result + ["--source", str(args.source.absolute()), "--source-sha256", digest(args.source_sha256)]
    intel = getattr(args, "intel_iso", None)
    if (not tiny or not intel or intel.suffix.lower() != ".iso" or args.macos or args.macos_sha256
            or getattr(args, "source", None) or getattr(args, "source_sha256", None)):
        raise ValueError("Choose a Tiny11 DVD, its report and an Intel EFI ISO for this preview. "
                         "For Sierra DMG or Apple silicon IPSW, use Create ISO.")
    return result + ["--tiny11-iso", str(args.tiny11_iso.absolute()),
                     "--tiny11-report", str(args.tiny11_report.absolute()),
                     "--intel-iso", str(intel.absolute()),
                     "--intel-sha256", digest(getattr(args, "intel_sha256", None))]


def window(args):
    import tkinter as tk
    from tkinter import filedialog, ttk, messagebox
    root = tk.Tk()
    root.title("OsWiz Media Builder")
    root.minsize(735, 470)
    panel = ttk.Frame(root, padding=22)
    panel.pack(fill="both", expand=True)
    panel.columnconfigure(1, weight=1)
    title = "Update an existing OsWiz ISO" if args.refresh else "Create a private OsWiz ISO"
    subtitle = ("Keep the existing installers or replace Windows with a verified Tiny11 DVD."
                if args.refresh else "Add your images and save one ISO. Boot that ISO in the OsWiz VM to start setup.")
    ttk.Label(panel, text=title, font=("TkDefaultFont", 17, "bold")).grid(
        row=0, column=0, columnspan=3, sticky="w")
    ttk.Label(panel, text=subtitle).grid(
        row=1, column=0, columnspan=3, sticky="w", pady=(5, 14))
    entries = {}
    def field(row, label, name, suffix=None):
        value = getattr(args, name)
        var = tk.StringVar(value=str(value) if value else "")
        entries[name] = var
        ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w", padx=(0, 14))
        ttk.Entry(panel, textvariable=var, width=68).grid(row=row, column=1, sticky="ew", pady=4)
        def select():
            if name == "output":
                path = filedialog.asksaveasfilename(initialfile="OsWiz-Private.iso", defaultextension=".iso",
                                                     filetypes=[("ISO", "*.iso")])
            elif name == "macos":
                path = filedialog.askopenfilename(filetypes=[
                    ("Mac restore or Intel media", "*.ipsw *.iso *.dmg"),
                    ("Sierra InstallOS.dmg", "*.dmg"),
                    ("Apple silicon restore", "*.ipsw"), ("Intel EFI disc", "*.iso")])
            else:
                path = filedialog.askopenfilename(filetypes=[(label, "*." + suffix)])
            if path:
                var.set(path)
                if name == "macos":
                    entries["macos_sha256"].set(sierra.INSTALLER if path.lower().endswith(".dmg") else "")
        if suffix:
            ttk.Button(panel, text="Browse…", command=select).grid(row=row, column=2, padx=(10, 0))

    stock = tk.BooleanVar(value=args.stock)
    require = tk.BooleanVar(value=args.require_all)
    if args.refresh:
        field(2, "Existing OsWiz ISO", "source", "iso")
        field(3, "Full ISO SHA-256", "source_sha256")
        note = ("Use the hash of the full original disc. Leave both Tiny11 fields blank to keep Windows "
                "unchanged. To add or replace Windows, select the regular Tiny11 DVD and its matching report.")
    else:
        field(2, "Standard Windows ISO", "windows", "iso")
        field(3, "Windows SHA-256", "windows_sha256")
        field(4, "Mac IPSW, ISO or DMG", "macos", "ipsw")
        field(5, "Mac image SHA-256", "macos_sha256")
        options = ttk.Frame(panel)
        options.grid(row=9, column=0, columnspan=3, sticky="ew", pady=(14, 8))
        for label, key in (("Windows edition index", "image_index"), ("Setup language", "locale")):
            entries[key] = tk.StringVar(value=str(getattr(args, key)))
            ttk.Label(options, text=label).pack(side="left")
            ttk.Entry(options, textvariable=entries[key], width=9).pack(side="left", padx=(7, 18))
        ttk.Checkbutton(panel, text="Require both installers", variable=require).grid(
            row=10, column=0, columnspan=3, sticky="w")
        ttk.Checkbutton(panel, text="Skip optional Windows consumer app cleanup at first setup", variable=stock).grid(
            row=11, column=0, columnspan=3, sticky="w")
        note = ("For Tiny11, use its DVD and report and leave standard Windows fields blank. "
                "For a read-only Intel boot test, add an EFI ISO or Sierra InstallOS.dmg. "
                "Sierra needs the local tools and 11 GiB free. An IPSW needs a compatible Mac.")
    field(6, "Tiny11 DVD (optional)", "tiny11_iso", "iso")
    field(7, "Tiny11 Builder report", "tiny11_report", "json")
    field(8, "New output ISO", "output", "iso")
    ttk.Label(panel, text=note, wraplength=670).grid(row=12, column=0, columnspan=3, sticky="w", pady=14)
    status = tk.StringVar(value="Creating an ISO or previewing a disc won’t install anything on this PC.")
    ttk.Label(panel, textvariable=status, wraplength=490).grid(row=13, column=0, columnspan=2, sticky="w")
    bar = ttk.Progressbar(panel, mode="indeterminate")
    bar.grid(row=14, column=0, columnspan=3, sticky="ew", pady=(12, 0))
    preferred = None
    actions = []
    diagnostics = tk.BooleanVar(value=False)
    console = tk.BooleanVar(value=False)
    library = getattr(args, "vm_library", None)
    if library:
        def choose():
            import vm_library
            try:
                vm_library.picker(root, library, preferred)
            except (OSError, ValueError) as exc:
                messagebox.showerror("Check the VM library", str(exc))
        picker = ttk.Button(panel, text="Test in VM…", command=choose)
        picker.grid(row=15, column=2, sticky="e", pady=(14, 0))
        actions.append(picker)
        ttk.Label(panel, text="Verified Tiny11 builds can start in SetupWiz or resume a saved VM.",
                  wraplength=480).grid(row=15, column=0, columnspan=2, sticky="w", pady=(14, 0))
        mac_buttons = tk.BooleanVar(master=root, value=False)
        def mac_only():
            import vm_library
            request = mac_buttons.get()
            mac_buttons.set(False)
            vm_library.view_mac_only(root, view, buttons=request)
        view = ttk.Button(panel, text="View Mac apps…", command=mac_only)
        view.grid(row=16, column=2, sticky="e", pady=(8, 0))
        ttk.Label(panel, text="View shared windows from a Mac in ShellWiz without starting Windows.",
                  wraplength=480).grid(row=16, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Checkbutton(panel, text="Request button access on the next Mac connection here",
                        variable=mac_buttons).grid(row=17, column=0, columnspan=2, sticky="w", pady=(4, 0))
    def start(preview=False, save=False, apps=False):
        try:
            for key, var in entries.items():
                text = var.get().strip()
                if key in ("windows", "macos", "source", "output", "tiny11_iso", "tiny11_report"):
                    setattr(args, key, Path(text) if text else None)
                else:
                    setattr(args, key, text)
            if not args.refresh:
                # The form has one Mac slot. Clear a previous selection on retry.
                args.intel_iso = args.intel_sha256 = None
                if args.macos and args.macos.suffix.lower() == ".iso":
                    args.intel_iso, args.intel_sha256 = args.macos, args.macos_sha256
                    args.macos = args.macos_sha256 = None
            args.stock, args.require_all = stock.get(), require.get()
            argv = preview_command(args, save=save, diagnostics=diagnostics.get(),
                                   console=console.get()) if preview else command(args)
            if apps:
                # Check the form before opening a source or offering any lab disk.
                selected = choose_prepared(root, prepared_builds(args))
                if selected is None:
                    return
                argv = preview_command(args, diagnostics=diagnostics.get(), prepared_apps=selected,
                                       console=console.get())
            proc = subprocess.Popen(argv)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            messagebox.showerror("Check your media", str(error))
            return
        status.set("Verifying the prepared Windows lab and Intel installer…" if apps else
                   "Previewing and saving the same ISO after a successful session…" if save else
                   "Verifying media and opening a read-only VM…" if preview else
                   "Verifying and building… See the terminal for progress.")
        for action in actions:
            action.state(["disabled"])
        bar.start()
        root.protocol("WM_DELETE_WINDOW", lambda: messagebox.showinfo(
            "OsWiz", "Close the preview first." if preview else "Wait for the builder to finish."))
        def poll():
            nonlocal preferred
            if proc.poll() is None:
                root.after(350, poll)
                return
            bar.stop()
            for action in actions:
                action.state(["!disabled"])
            root.protocol("WM_DELETE_WINDOW", root.destroy)
            if preview and proc.returncode == 3:
                status.set("Preview ended before the checks completed. No ISO was saved.")
            elif proc.returncode:
                status.set("Check the terminal for the media or preview error.")
            elif apps:
                status.set("Preview closed. Windows changes were discarded.")
            elif preview and not save:
                status.set("Preview closed. No ISO or VM disk was saved.")
            elif "--vm-library" in argv:
                preferred = args.output.absolute()
                status.set(f"Saved {args.output.name}. Choose Test in VM to open SetupWiz.")
            else:
                status.set(f"Saved {args.output}")
        poll()
    button = ttk.Button(panel, text="Create ISO", command=start)
    button.grid(row=13, column=2, sticky="e")
    actions.append(button)
    if os.name == "nt" and (HERE / "windows" / "quick_preview.py").is_file():
        hint = ("Try the original Tiny11 and Intel EFI discs with this desktop. No output ISO needed."
                if args.refresh else
                "Try Tiny11 and an Intel EFI ISO in a read-only VM. No output ISO needed.")
        ttk.Label(panel, text=hint, wraplength=480).grid(row=18, column=0, columnspan=2, sticky="w", pady=(8, 0))
        quick = ttk.Button(panel, text="Preview without saving", command=lambda: start(True))
        quick.grid(row=18, column=2, sticky="e", pady=(8, 0))
        export = ttk.Button(panel, text="Preview and save ISO", command=lambda: start(True, True))
        export.grid(row=19, column=2, sticky="e", pady=(8, 0))
        actions.extend([quick, export])
        ttk.Label(panel, text="Wait for both displays. Choose Stop session, then close QEMU to save this ISO.",
                  wraplength=480).grid(row=19, column=0, columnspan=2, sticky="w", pady=(8, 0))
        try:
            diagnostic_tools()
        except (ValueError, OSError):
            pass
        else:
            diagnostic = ttk.Checkbutton(panel, text="Use the local Sierra diagnostic loader for previews "
                                         "(included in the saved preview ISO)", variable=diagnostics,
                                         command=lambda: console.set(False) if diagnostics.get() else None)
            diagnostic.grid(row=20, column=0, columnspan=3, sticky="w", pady=(8, 0))
            actions.append(diagnostic)
        try:
            diagnostic_tools(console=True)
        except (ValueError, OSError):
            pass
        else:
            shell = ttk.Checkbutton(panel, text="Use the Sierra recovery shell for installer previews "
                                    "and saved preview ISOs", variable=console,
                                    command=lambda: diagnostics.set(False) if console.get() else None)
            shell.grid(row=22, column=0, columnspan=3, sticky="w", pady=(8, 0))
            actions.append(shell)
        if prepared_enabled(library):
            apps = ttk.Button(panel, text="Preview Windows apps…", command=lambda: start(True, apps=True))
            apps.grid(row=21, column=2, sticky="e", pady=(8, 0))
            actions.append(apps)
            ttk.Label(panel, text="Choose a prepared Windows lab to run beside the Intel installer in Linux.",
                      wraplength=480).grid(row=21, column=0, columnspan=2, sticky="w", pady=(8, 0))
    root.mainloop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-iso", type=Path, default=HERE.parent / "OsWiz.iso")
    parser.add_argument("--base-sha256", default=os.environ.get("OSWIZ_BASE_SHA256"))
    parser.add_argument("--vm-library", type=Path, default=os.environ.get("OSWIZ_VM_LIBRARY"),
                        help="Register native Windows Tiny11 builds in a private local VM library")
    parser.add_argument("--refresh", action="store_true",
                        help="Update the desktop and optionally replace Windows with Tiny11")
    for name in ("windows", "macos", "source"):
        parser.add_argument("--" + name, type=Path)
        parser.add_argument("--" + name + "-sha256")
    parser.add_argument("--intel-iso", type=Path, help="Intel EFI optical image instead of a restore IPSW")
    parser.add_argument("--intel-sha256", help="Expected SHA-256 for the Intel EFI optical image")
    parser.add_argument("--tiny11-iso", type=Path, help="Local regular Tiny11 Builder DVD instead of --windows")
    parser.add_argument("--tiny11-report", type=Path, help="Matching Tiny11 Builder job report.json")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--stock", action="store_true")
    parser.add_argument("--require-all", action="store_true")
    parser.add_argument("--image-index", type=int, default=1)
    parser.add_argument("--locale", default="en-US")
    args = parser.parse_args()
    try:
        if (args.source or args.source_sha256) and not args.refresh:
            raise ValueError("Select --refresh to use an existing combined image")
        if not args.output and not (args.windows or args.macos or args.intel_iso or args.intel_sha256
                                    or args.tiny11_iso or args.tiny11_report):
            digest(args.base_sha256)
            window(args)
        else:
            subprocess.run(command(args), check=True)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
