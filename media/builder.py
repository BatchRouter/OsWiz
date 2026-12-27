"""Build a private OsWiz ISO using a trusted desktop base on Linux or Windows/WSL."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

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
    chosen = [(args.base_iso, args.base_sha256, "--base-iso", "--base-sha256")]
    for pair in ((args.windows, args.windows_sha256, "--windows-iso", "--windows-sha256"),
                 (args.macos, args.macos_sha256, "--macos-image", "--macos-sha256")):
        if pair[0] or pair[1]:
            chosen.append(pair)
    refreshing = getattr(args, "refresh", False)
    if refreshing:
        if len(chosen) != 1 or args.stock or args.require_all or str(args.image_index) != "1" or args.locale != "en-US":
            raise ValueError("A refresh keeps the original installers and Windows settings")
        chosen.append((args.source, args.source_sha256, "--source", "--source-sha256"))
    elif getattr(args, "source", None) or getattr(args, "source_sha256", None):
        raise ValueError("Select --refresh to use an existing combined image")
    elif len(chosen) == 1 or (args.require_all and len(chosen) != 3):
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
    cmd = WSL.copy() if os.name == "nt" else []
    tools = os.environ.get("OSWIZ_BUILD_TOOLS")
    if tools:
        cmd.extend(["env", f"PATH={tools}/usr/bin:/usr/bin:/bin",
                    f"LD_LIBRARY_PATH={tools}/usr/lib/x86_64-linux-gnu:{tools}/lib/x86_64-linux-gnu",
                    f"GRUB_DIR={tools}/usr/lib/grub/i386-pc"])
    script = "refresh.py" if refreshing else "make.py"
    cmd.extend(["python3", "-B", "-u", translate(HERE / script), "--output", translate(out)])
    if not refreshing:
        cmd.extend(["--image-index", str(args.image_index), "--locale", args.locale])
    for file, sha, flag, hash_flag in chosen:
        cmd.extend([flag, translate(file), hash_flag, digest(sha)])
    for name in ("stock", "require_all"):
        if getattr(args, name):
            cmd.append("--" + name.replace("_", "-"))
    return cmd


def window(args):
    import tkinter as tk
    from tkinter import filedialog, ttk, messagebox
    root = tk.Tk()
    root.title("OsWiz • Refresh desktop" if args.refresh else "OsWiz • Create installation media")
    root.minsize(735, 470)
    panel = ttk.Frame(root, padding=22)
    panel.pack(fill="both", expand=True)
    panel.columnconfigure(1, weight=1)
    title = "Update an existing OsWiz ISO" if args.refresh else "Create a private OsWiz ISO"
    subtitle = ("Keep your installers and Windows settings. Save the new desktop in a separate ISO."
                if args.refresh else "KernelWiz boots first. Linux runs ShellWiz. Choose one or both installers.")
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
            else:
                path = filedialog.askopenfilename(filetypes=[(label, "*." + suffix)])
            if path:
                var.set(path)
        if suffix:
            ttk.Button(panel, text="Browse…", command=select).grid(row=row, column=2, padx=(10, 0))

    stock = tk.BooleanVar(value=args.stock)
    require = tk.BooleanVar(value=args.require_all)
    if args.refresh:
        field(2, "Existing OsWiz ISO", "source", "iso")
        field(3, "Full ISO SHA-256", "source_sha256")
        note = ("Use the digest of the complete original OsWiz disc. The desktop base is checked separately. "
                "The original disc stays unchanged. Allow enough space for another full image.")
    else:
        field(2, "Windows ISO", "windows", "iso")
        field(3, "Windows SHA-256", "windows_sha256")
        field(4, "macOS restore IPSW", "macos", "ipsw")
        field(5, "macOS SHA-256", "macos_sha256")
        options = ttk.Frame(panel)
        options.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(14, 8))
        for label, key in (("Windows edition index", "image_index"), ("Setup language", "locale")):
            entries[key] = tk.StringVar(value=str(getattr(args, key)))
            ttk.Label(options, text=label).pack(side="left")
            ttk.Entry(options, textvariable=entries[key], width=9).pack(side="left", padx=(7, 18))
        ttk.Checkbutton(panel, text="Require both installers", variable=require).grid(
            row=8, column=0, columnspan=3, sticky="w")
        ttk.Checkbutton(panel, text="Skip optional Windows consumer app cleanup at first setup", variable=stock).grid(
            row=9, column=0, columnspan=3, sticky="w")
        note = ("Use trusted hashes. The IPSW needs a compatible Mac to install. "
                "Creating the ISO never runs Setup.")
    field(6, "New output ISO", "output", "iso")
    ttk.Label(panel, text=note, wraplength=670).grid(row=10, column=0, columnspan=3, sticky="w", pady=14)
    status = tk.StringVar(value="Ready")
    ttk.Label(panel, textvariable=status, wraplength=490).grid(row=11, column=0, columnspan=2, sticky="w")
    bar = ttk.Progressbar(panel, mode="indeterminate")
    bar.grid(row=12, column=0, columnspan=3, sticky="ew", pady=(12, 0))
    def start():
        try:
            for key, var in entries.items():
                text = var.get().strip()
                if key in ("windows", "macos", "source", "output"):
                    setattr(args, key, Path(text) if text else None)
                else:
                    setattr(args, key, text)
            args.stock, args.require_all = stock.get(), require.get()
            proc = subprocess.Popen(command(args))
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            messagebox.showerror("Check your media", str(error))
            return
        status.set("Verifying and building… See the terminal for progress.")
        button.state(["disabled"])
        bar.start()
        root.protocol("WM_DELETE_WINDOW", lambda: messagebox.showinfo("Building", "Wait for the builder to finish."))
        def poll():
            if proc.poll() is None:
                root.after(350, poll)
                return
            bar.stop()
            button.state(["!disabled"])
            root.protocol("WM_DELETE_WINDOW", root.destroy)
            status.set(f"Saved {args.output}" if proc.returncode == 0 else "Build failed. See the terminal output.")
        poll()
    button = ttk.Button(panel, text="Create ISO", command=start)
    button.grid(row=11, column=2, sticky="e")
    root.mainloop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-iso", type=Path, default=HERE.parent / "OsWiz.iso")
    parser.add_argument("--base-sha256", default=os.environ.get("OSWIZ_BASE_SHA256"))
    parser.add_argument("--refresh", action="store_true", help="Replace the desktop and retain embedded installers")
    for name in ("windows", "macos", "source"):
        parser.add_argument("--" + name, type=Path)
        parser.add_argument("--" + name + "-sha256")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--stock", action="store_true")
    parser.add_argument("--require-all", action="store_true")
    parser.add_argument("--image-index", type=int, default=1)
    parser.add_argument("--locale", default="en-US")
    args = parser.parse_args()
    try:
        if (args.source or args.source_sha256) and not args.refresh:
            raise ValueError("Select --refresh to use an existing combined image")
        if not args.output and not (args.windows or args.macos):
            digest(args.base_sha256)
            window(args)
        else:
            subprocess.run(command(args), check=True)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
