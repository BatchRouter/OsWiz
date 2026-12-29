"""Private, per-build VM selection for the Windows OsWiz media kit."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from disc import Disc, unique
from macos.intel_media import INTEL
from refresh import layout, settings, MAC, WINDOWS
from windows import setup_state

KIT = Path(__file__).resolve().parents[1]
MAX_RECORD = 16 << 10
PREVIEW_NOTICE = ("Create a separate sparse 64 GiB Windows lab disk from this Tiny11 build? "
                  "First launch can take several minutes.\n\n"
                  "Windows Audit Mode signs in automatically as the built-in Administrator "
                  "only in a temporary guest with no network. No personal profiles are used. "
                  "Existing installations stay unchanged. The lab disk is kept for future previews.")
FRESH_NOTICE = ("Install Tiny11 from the selected DVD into memory inside OsWiz Linux? "
                "Allow at least 19 GiB of free RAM and several minutes. This starts one offline VM "
                "with automatic temporary Windows Administrator sign-in. Use test data only.\n\n"
                "No existing Windows disk is attached. Closing the VM discards the entire installation.")
ON_DEMAND_NOTICE = ("Allow a new offline Windows preview from this Tiny11 build?\n\n"
                    "ShellWiz starts first. If you choose a Windows app in ShellWiz, the launcher "
                    "will create a separate sparse 64 GiB lab disk and start Windows. "
                    "This can take several minutes. Future sessions boot the prepared disk only "
                    "when Linux requests a Windows app.\n\n"
                    "Audit Mode signs in automatically as Administrator in a temporary guest "
                    "without networking. The lab disk is kept. App session changes are discarded.")


def digest(value):
    if not isinstance(value, str) or not re.fullmatch("[a-fA-F0-9]{64}", value):
        raise ValueError("Expected a complete SHA-256 digest")
    return value.lower()


def local(path):
    if (not path.name or not path.is_absolute() or ".." in path.parts or not str(path).isprintable()
            or (os.name == "nt" and (not re.fullmatch("[A-Za-z]:", path.drive)
                or any(p.endswith((" ", ".")) or ":" in p for p in path.parts[1:])
                or setup_state.kernel.GetDriveTypeW(path.anchor) != 3))):
        raise ValueError("Choose an absolute path on a fixed local drive")
    return path


def library(path, *, create=False):
    """Use a private, preselected parent. Keep VM state outside the ISO folder."""
    root = local(path)
    for parent in reversed(root.parents):
        setup_state._check(parent, directory=True, parent=True)
    if create and not os.path.lexists(root):
        setup_state._mkdir(root)
    setup_state._check(root, directory=True)
    return root


@dataclass(frozen=True)
class Build:
    image: str
    iso: str
    dvd: str
    ipsw: str | None
    intel: str | None = None

    def __post_init__(self):
        if not isinstance(self.image, str) or local(Path(self.image)).suffix.lower() != ".iso":
            raise ValueError("Expected a local ISO path")
        for value in (self.iso, self.dvd):
            if digest(value) != value:
                raise ValueError("Noncanonical digest")
        if self.ipsw is not None and digest(self.ipsw) != self.ipsw:
            raise ValueError("Invalid restore digest")
        if self.intel is not None and (self.ipsw is not None or digest(self.intel) != self.intel):
            raise ValueError("Invalid or conflicting Intel disc digest")

    def state(self, root):
        return root / ("VM-" + self.iso)

    def saved(self, root):
        state = self.state(root)
        if not os.path.lexists(state):
            return False
        setup_state._check(state, directory=True)
        if not (state / "state.json").is_file():
            raise ValueError("Incomplete VM directory. The launcher will not overwrite it.")
        return True

    def label(self):
        return f"{Path(self.image).name}    {self.iso[:12]}    " + (
            "Tiny11 + Intel EFI test" if self.intel else "Tiny11 + macOS restore" if self.ipsw else "Tiny11")


def read(root, key):
    root = library(root)
    key = digest(key)
    # Older pickers only enumerate <digest>.json and reject unknown fields.
    # Keep new profiles out of their index without splitting VM disk identities.
    record = root / (key + ".json")
    intel = root / (key + ".intel.json")
    if os.path.lexists(intel):
        if os.path.lexists(record):
            raise ValueError("Ambiguous VM library entries")
        record = intel
    size = record.lstat().st_size
    if not 0 < size <= MAX_RECORD:
        raise ValueError("Unexpected build record size")
    setup_state._check(record, size)
    with record.open("rb") as source:
        data = json.loads(source.read(MAX_RECORD + 1), object_pairs_hook=unique)
    fields = {"image", "iso", "dvd", "ipsw"}
    if record == intel:
        fields.add("intel")
    if not isinstance(data, dict) or set(data) != fields or (record == intel and data["intel"] is None):
        raise ValueError("Invalid build record")
    build = Build(**data)
    if build.iso != digest(key):
        raise ValueError("Unexpected ISO identity")
    return build


def entries(root):
    if not os.path.lexists(local(root)):
        return []
    records = [path for path in library(root).iterdir() if re.fullmatch("[0-9a-f]{64}([.]intel)?[.]json", path.name)]
    return [read(root, path.name[:64]) for path in sorted(records, key=lambda p: p.lstat().st_mtime_ns, reverse=True)]


def record_product(root, image, expected, *, verified_manifest=None):
    """Register a freshly verified native pack result or check a trusted external pin."""
    expected = digest(expected)
    image = local(image.absolute())
    with Disc(image) as cd:
        if verified_manifest is None:
            if cd.verify_image(lambda k: print("Verifying", k, flush=True)) != expected:
                raise ValueError("Combined image SHA-256 mismatch")
        elif cd.meta != verified_manifest:
            raise ValueError("Published image differs from the verified build")
        layout(cd.meta, False)
        settings(cd)
        if cd.meta["profile"] != "ShellWiz" or cd.meta.get("windows") != {
                "boot": "separate-guest", "index": 1, "locale": "en-US", "slim": False, "profile": "tiny11"}:
            raise ValueError("Automatic deployment requires the reviewed English Tiny11 profile")
        dvd = cd.section(WINDOWS[0])[1]
        ipsw = cd.section(MAC)[1] if MAC in cd.meta["files"] else None
        intel = cd.section(INTEL)[1] if INTEL in cd.meta["files"] else None
        cd.unchanged()
    build = Build(str(image), expected, dvd, ipsw, intel)
    suffix, other = (".intel.json", ".json") if intel else (".json", ".intel.json")
    target = library(root, create=True) / (build.iso + suffix)
    if os.path.lexists(root / (build.iso + other)):
        raise ValueError("Conflicting VM library profile")
    fields = asdict(build)
    if intel is None:
        del fields["intel"]  # Keep older kits compatible with the original profiles.
    payload = (json.dumps(fields, sort_keys=True) + "\n").encode()
    if len(payload) > MAX_RECORD:
        raise ValueError("Build path is too long")
    if os.path.lexists(target):
        if read(root, expected) != build:
            raise ValueError("This ISO is already registered at another location")
    else:
        setup_state._write(target, payload)
    return read(root, build.iso)


def kit_pin(name):
    key = "OSWIZ_" + name + "_SHA256"
    try:
        return digest(os.environ.get(key))
    except ValueError as exc:
        raise ValueError("Configure the trusted kit digest in " + key) from exc


def check_source(path):
    if local(path).suffix.lower() != ".iso":
        raise ValueError("Select a combined OsWiz ISO")
    for parent in reversed(path.parents):
        setup_state._check(parent, directory=True, parent=True)
    if not os.path.lexists(path):
        raise ValueError("The original combined ISO is unavailable")
    setup_state._check(path, path.lstat().st_size, parent=True)


def preview_source(build):
    check_source(Path(build.image))
    return build.image


def import_product(root, image, expected):
    """Apply the launcher's local-file checks before reading an external ISO."""
    check_source(image)
    return record_product(root, image, expected)


def preview_state(root, build, tools):
    """Keep automatic first-boot tools tied to the exact enrolled lab disk."""
    state = root / f"Preview-{build.iso}-{tools}"
    legacy = root / f"Preview-{build.iso}"
    if os.path.lexists(state) or not os.path.lexists(legacy):
        return state
    # Older kits used the ISO alone. Select that disk only for a matching
    # tools CD. setup_state.session still checks every pin and file identity
    # under the state lock before the guest can start.
    setup_state._check(legacy, directory=True)
    marker = legacy / "state.json"
    if not os.path.lexists(marker):
        raise ValueError("Incomplete preview directory. The launcher will not overwrite it.")
    size = marker.lstat().st_size
    if not 0 < size <= MAX_RECORD:
        raise ValueError("Unexpected legacy preview record size")
    setup_state._check(marker, size)
    with marker.open("rb") as stream:
        record = json.loads(stream.read(MAX_RECORD + 1), object_pairs_hook=unique)
    if not isinstance(record, dict) or record.get("iso_sha256") != build.iso:
        raise ValueError("Unexpected legacy preview identity")
    previous = digest(record.get("audit_preview_tools_sha256"))
    return legacy if previous == tools else state


def compatible_previews(root, builds, selected):
    """Offer only enrolled ready copies of the exact Tiny11 DVD and tools.

    The VM opener rechecks every pin and file identity under the original
    lock. Listing a disk never changes its enrollment or creates state.
    """
    if not selected.intel:
        return []
    tools = kit_pin("TOOLS")
    choices = []
    for build in builds:
        if build.iso == selected.iso or build.dvd != selected.dvd:
            continue
        state = root / f"Ready-Preview-{build.iso}-{tools}"
        marker = state / "state.json"
        try:
            setup_state._check(state, directory=True)
            size = marker.lstat().st_size
            if not 0 < size <= MAX_RECORD:
                continue
            setup_state._check(marker, size)
            with marker.open("rb") as stream:
                data = json.loads(stream.read(MAX_RECORD + 1), object_pairs_hook=unique)
            if (isinstance(data, dict) and data.get("version") == 1
                    and data.get("iso_sha256") == build.iso
                    and data.get("dvd_sha256") == selected.dvd
                    and data.get("audit_preview_tools_sha256") == tools):
                choices.append(build)
        except (ValueError, OSError):
            continue
    return choices


def preview_command(root, key, *, mac=False, on_demand=False, fast=False, warm=False,
                    prepare_warm=False, auto_warm=False, preload=False, handoff=False,
                    intel_recovery=None, linux_apps=False, local_display=False):
    if local_display and not linux_apps:
        raise ValueError("Local VGA requires GuestWiz")
    if local_display and mac and os.environ.get("OSWIZ_LOCAL_MAC_DISPLAY") != "1":
        raise ValueError("Local VGA with Mac windows needs an updated GuestWiz desktop and launcher")
    if linux_apps and (not handoff or not preload):
        raise ValueError("GuestWiz needs --handoff --preload")
    accelerated = fast or handoff
    if intel_recovery is not None and (not handoff or mac or prepare_warm):
        raise ValueError("Local recovery requires the handoff desktop without an external Mac feed")
    if fast and handoff:
        raise ValueError("Choose one preview desktop")
    if preload and (not accelerated or on_demand or prepare_warm):
        raise ValueError("Preloading requires an existing accelerated preview without on-demand startup")
    if accelerated and not (on_demand or preload):
        raise ValueError("Choose on-demand or preloaded Windows apps for the accelerated preview")
    if prepare_warm and mac:
        raise ValueError("--prepare-warm cannot connect to Mac windows")
    if (warm and not accelerated) or (prepare_warm and (not fast or warm)):
        raise ValueError("Choose one prepared-disk option. Preparing a copy requires --fast")
    build = read(root, key)
    tools = kit_pin("TOOLS")
    # The picker may reuse only an exact build/tools pair, never a legacy
    # ISO-only copy. The normal state checks below also validate its marker.
    ready = root / f"Ready-Preview-{build.iso}-{tools}"
    if auto_warm and accelerated and not prepare_warm and os.path.lexists(ready):
        setup_state._check(ready, directory=True)
        if os.path.lexists(ready / "state.json"):
            warm = True
    if auto_warm and warm:
        state = ready
    else:
        state = preview_state(root, build, tools)
        if warm:
            state = state.with_name("Ready-" + state.name)
    advanced = KIT / "Advanced"
    desktop = advanced / "KernelWiz-Handoff.iso" if handoff else KIT / "OsWiz.iso"
    args = [sys.executable, "-B", "-u", str(KIT / "media/windows/app_preview.py"),
            "--preview", "--state", str(state), "--iso", str(desktop),
            "--iso-sha256", kit_pin("HANDOFF" if handoff else "BASE"), "--install-sha256", build.iso,
            "--dvd-sha256", build.dvd, "--ovmf", str(KIT / "firmware"),
            "--tools", str(advanced / "OsWiz-Tools.iso"), "--tools-sha256", tools]
    if on_demand:
        args.append("--on-demand")
    if preload:
        args.append("--preload")
    if linux_apps:
        args.append("--linux-apps")
    if local_display:
        args.append("--local-display")
    if fast:
        args.append("--fast")
    if handoff:
        args.append("--handoff")
    if prepare_warm:
        args.append("--prepare-warm")
    if mac:
        args += ["--mac-apps", "--inside-oswiz"]
    if intel_recovery is not None:
        # A second build can provide recovery, never a different Windows
        # installation or an alternate enrollment for the existing disk.
        source = read(root, intel_recovery)
        if not source.intel or source.dvd != build.dvd:
            raise ValueError("Select an Intel recovery build with the same Tiny11 DVD")
        args += ["--recovery-iso", preview_source(source), "--recovery-sha256", source.iso,
                 "--intel-sha256", source.intel]
        # A kit can retain one older verified image for its installers while
        # booting an updated desktop. Bind this exception to that exact disc.
        if source.iso == os.environ.get("OSWIZ_INSTALLER_ONLY_SHA256"):
            args.append("--boot-standalone")
    if os.path.lexists(state):
        setup_state._check(state, directory=True)
        marker = state / "state.json"
        if not os.path.lexists(marker):
            raise ValueError("Incomplete preview directory. The launcher will not overwrite it.")
        setup_state._check(marker, marker.lstat().st_size)
    elif warm or prepare_warm or preload:
        raise ValueError("The chosen preview disk has not been prepared")
    else:
        # A first boot can deploy only from the same verified combined CD
        # and only after an explicit request inside the Linux desktop.
        if intel_recovery is not None and (not on_demand or source != build):
            raise ValueError("Choose the same combined build for the first Windows app preview")
        driver = advanced / "Deployment"
        args += ["--prepare", "--source", preview_source(build),
                 "--helper", str(driver / "STAGE.EXE"), "--helper-sha256", kit_pin("HELPER"),
                 "--driver", str(driver)]
    return args


def command(root, key, *, apps=False, mac=False, mac_console=False, temporary=False):
    """No executable, state directory, command or extra argument comes from the record."""
    build = read(root, key)
    saved = build.saved(root)
    if mac_console and (not apps or mac):
        raise ValueError("A Mac console pipe requires an app session with no other Mac feed")
    if temporary and not apps:
        raise ValueError("Temporary overlays require an installed app test")
    if apps and not saved:
        raise ValueError("Install Windows and finish first-run setup before testing apps")
    windows = KIT / "media/windows"
    advanced = KIT / "Advanced"
    tool = "installed_apps.py" if apps else "whpx.py"
    args = [sys.executable, "-B", "-u", str(windows / tool),
            "--dvd-sha256", build.dvd, "--ovmf", str(KIT / "firmware"),
            "--state", str(build.state(root))]
    if not apps:
        args += ["--setupwiz", "--control"]
    if mac_console:
        args += ["--mac-console"]
    if mac:
        if not apps and not build.ipsw:
            raise ValueError("The chosen build has no Mac restore image")
        args += ["--mac-apps" if apps else "--mac-feed"]
    if saved:
        args += ["--iso", str(KIT / "OsWiz.iso"), "--iso-sha256", kit_pin("BASE"),
                 "--install-sha256", build.iso]
        if apps:
            args += ["--inside-oswiz", "--tools", str(advanced / "OsWiz-Tools.iso"),
                     "--tools-sha256", kit_pin("TOOLS")]
            if temporary:
                args.append("--temporary")
        else:
            args += ["--resume", "--disk-only"]
    else:
        path = Path(build.image)
        for parent in reversed(path.parents):
            setup_state._check(parent, directory=True, parent=True)
        if path.is_symlink() or not path.is_file():
            raise ValueError("The original combined ISO is unavailable")
        driver = advanced / "Deployment"
        args += ["--iso", build.image, "--iso-sha256", build.iso, "--deploy-new",
                 "--helper", str(driver / "STAGE.EXE"), "--helper-sha256", kit_pin("HELPER"),
                 "--driver", str(driver)]
    return args


def fresh_command(root, key):
    """Build a RAM-only deployment command. Never select an enrolled disk."""
    build = read(root, key)
    if not build.intel:
        raise ValueError("Select a combined Tiny11 and Intel EFI build")
    image = preview_source(build)
    advanced = KIT / "Advanced"
    driver = advanced / "Deployment"
    args = [sys.executable, "-B", "-u", str(KIT / "media/windows/fresh_apps.py"), "--install-in-ram",
            "--iso", image, "--iso-sha256", build.iso, "--dvd-sha256", build.dvd,
            "--tools", str(advanced / "OsWiz-Tools.iso"), "--tools-sha256", kit_pin("TOOLS"),
            "--helper", str(driver / "STAGE.EXE"), "--helper-sha256", kit_pin("HELPER"),
            "--driver", str(driver)]
    # This is only a capability hint. The launcher checks both full images
    # and requires identical KernelWiz and GRUB before starting anything.
    with Disc(Path(image)) as cd:
        if cd.meta.get("fresh_media") != "tiny11-ram-v2":
            args += ["--desktop-iso", str(advanced / "KernelWiz-Handoff.iso"),
                     "--desktop-sha256", kit_pin("HANDOFF")]
    return args


def intel_command(root, key, *, windows=False, linux_guests=False, local_display=False):
    if local_display and not linux_guests:
        raise ValueError("Local VGA requires GuestWiz")
    build = read(root, key)
    if not build.intel:
        raise ValueError("Select a build containing an Intel EFI ISO")
    args = [sys.executable, "-B", "-u", str(KIT / "media/windows/intel_preview.py"),
            "--iso", preview_source(build), "--iso-sha256", build.iso, "--dvd-sha256", build.dvd,
            "--intel-sha256", build.intel]
    if linux_guests:
        if not windows:
            raise ValueError("GuestWiz starts both read-only guests")
        args.append("--linux-guests")
        if local_display:
            args.append("--local-display")
        if build.iso == os.environ.get("OSWIZ_INSTALLER_ONLY_SHA256"):
            args += ["--desktop-iso", str(KIT / "Advanced/KernelWiz-Handoff.iso"),
                     "--desktop-sha256", kit_pin("HANDOFF")]
        return args
    args += ["--ovmf", str(KIT / "firmware")]
    return args + (["--with-windows"] if windows else [])


def mac_only_command():
    return [sys.executable, "-B", "-u", str(KIT / "media/windows/mac_apps.py"),
            "--iso", str(KIT / "OsWiz.iso"), "--iso-sha256", kit_pin("BASE"),
            "--mac-apps", "--inside-oswiz"]


def connect_mac(window, cmd, *, apps, buttons=False):
    from tkinter import messagebox, simpledialog
    if buttons:
        if not apps:
            raise ValueError("The installer preview is view only.")
        from macos.transport.control import start_viewer
        title, kind = "Connect selected Mac buttons", "button session"
        if not messagebox.askyesno(
                title, "Send clicks to enabled buttons in the selected, focused Mac windows?\n\n"
                "A button can change or delete data on the Mac. Use a disposable guest. "
                "Changes on the Mac can persist even when Windows changes are discarded. "
                "The Mac must also approve this session.",
                parent=window, default="no"):
            return None
    elif apps:
        from macos.transport.receive import start_viewer
        title, kind = "View selected Mac windows", "window sharing"
    else:
        from macos.installer_link.installer_receive import start_viewer
        title, kind = "Mac restore preview", "installer"
    alias = simpledialog.askstring(title, "Enter the previously verified SSH alias of the Mac.", parent=window)
    if not alias:
        return None
    session = simpledialog.askstring("Connect and boot",
        f"Enter the private one-use {kind} ID. OK connects to the Mac and starts OsWiz.",
        show="*", parent=window)
    return start_viewer(cmd, alias, session) if session else None


def view_mac_only(parent, button, *, buttons=False):
    from tkinter import messagebox
    try:
        vm = connect_mac(parent, mac_only_command(), apps=True, buttons=buttons)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        messagebox.showerror("Could not start the Mac viewer", str(exc), parent=parent)
        return
    if vm is None:
        return
    button.state(["disabled"])

    def poll():
        if vm.poll() is None:
            parent.after(750, poll)
            return
        button.state(["!disabled"])
        if vm.returncode:
            messagebox.showerror("Mac viewer ended", "Check the launcher terminal for details.", parent=parent)
    poll()


def picker(parent, root, preferred=None, *, standalone=False):
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk
    builds = entries(root)
    window = tk.Toplevel(parent)
    window.title("Test an OsWiz build")
    if not standalone:
        window.transient(parent)
    panel = ttk.Frame(window, padding=22)
    panel.pack(fill="both", expand=True)
    header = ttk.Frame(panel)
    header.pack(fill="x")
    ttk.Label(header, text="Choose a build", font=("TkDefaultFont", 16, "bold")).pack(side="left")
    add = ttk.Button(header, text="Open existing combined ISO…", command=lambda: open_iso())
    add.pack(side="right", padx=(24, 0))
    status = ttk.Label(panel, wraplength=480)
    status.pack(anchor="w")
    box = ttk.Frame(panel)
    box.columnconfigure(0, weight=1)
    menu = ttk.Combobox(box, values=[b.label() for b in builds], state="readonly", width=72)
    menu.grid(sticky="ew", pady=(14, 4))
    if builds:
        menu.current(next((n for n, b in enumerate(builds) if preferred and Path(b.image) == preferred), 0))
        box.pack(fill="both", expand=True)
    preview_row = ttk.Frame(box)
    preview_row.grid(sticky="w", pady=(10, 0))
    preview_button = ttk.Button(preview_row, text="Preview Windows apps", command=lambda: start(preview=True))
    preview_button.pack(side="left")
    preview_both = ttk.Button(preview_row, text="Windows + Mac apps…", command=lambda: start(preview=True, mac=True))
    preview_both.pack(side="left", padx=8)
    previews = [preview_button, preview_both]
    if os.environ.get("OSWIZ_ON_DEMAND") == "1":
        desktop = ttk.Button(preview_row, text="ShellWiz · Windows on demand",
                             command=lambda: start(preview=True, on_demand=True))
        desktop.pack(side="left")
        previews.append(desktop)
    gpu = handoff = local_screen = None
    compatible = []
    source_box = None
    ram_install = None
    if os.environ.get("OSWIZ_HANDOFF_PREVIEW") == "1":
        handoff = tk.BooleanVar(master=window, value=True)
        boot_preview = ttk.Checkbutton(
            box, text="Boot KernelWiz and hand off to Linux (WHPX CPU, software graphics)", variable=handoff)
        boot_preview.grid(sticky="w", pady=(6, 0))
        previews.append(boot_preview)
        if os.environ.get("OSWIZ_LOCAL_DISPLAY") == "1":
            local_screen = tk.BooleanVar(master=window, value=True)
            screen = ttk.Checkbutton(box, text="Use QEMU's 1080p window for local Linux-managed guests",
                                     variable=local_screen)
            screen.grid(sticky="w", pady=(6, 0))
            previews.append(screen)
        if os.environ.get("OSWIZ_LINUX_APPS") == "1":
            local_row = ttk.Frame(box)
            local_row.grid(sticky="w", pady=(6, 0))
            local_apps = ttk.Button(local_row, text="Run prepared Windows apps inside Linux",
                                    command=lambda: start(preview=True, linux_apps=True))
            local_apps.pack(side="left")
            linked_apps = ttk.Button(local_row, text="Windows in Linux + Mac windows…",
                                     command=lambda: start(preview=True, linux_apps=True, mac=True))
            linked_apps.pack(side="left", padx=(8, 0))
            previews.extend([local_apps, linked_apps])
            if local_screen is not None and os.environ.get("OSWIZ_RAM_INSTALL") == "1":
                ram_install = ttk.Button(local_row, text="Install Tiny11 in RAM…",
                                         command=lambda: start(fresh=True))
                previews.append(ram_install)
            if local_screen is not None:
                source_row = ttk.Frame(box)
                source_row.grid(sticky="ew", pady=(6, 0))
                ttk.Label(source_row, text="Windows disk for Intel EFI preview").pack(side="left")
                source_box = ttk.Combobox(source_row, state="readonly", width=49)
                source_box.pack(side="left", padx=(8, 0), fill="x", expand=True)
    if os.environ.get("OSWIZ_FAST_PREVIEW") == "1":
        gpu = tk.BooleanVar(master=window, value=False)
        fast_preview = ttk.Checkbutton(
            box, text="Use WSL2 GPU for previews (Windows on demand, without KernelWiz)", variable=gpu)
        fast_preview.grid(sticky="w", pady=(6, 0))
        previews.append(fast_preview)
        if handoff is not None:
            fast_preview.configure(command=lambda: handoff.set(False) if gpu.get() else None)
            boot_preview.configure(command=lambda: gpu.set(False) if handoff.get() else None)
    intel_row = ttk.Frame(box)
    intel_row.grid(sticky="w", pady=(8, 0))
    intel_actions = []
    for label, both in (("Test Intel ISO", False), ("Test both discs", True)):
        action = ttk.Button(intel_row, text=label, command=lambda both=both: start(intel=True, both=both))
        action.pack(side="left", padx=(0, 8))
        intel_actions.append(action)
    if handoff is not None:
        combined = ttk.Button(intel_row, text="Sierra + Windows apps",
                              command=lambda: start(preview=True, sierra=True))
        combined.pack(side="left")
        intel_actions.append(combined)
        if os.environ.get("OSWIZ_LINUX_GUESTS") == "1":
            local = ttk.Button(intel_row, text="Boot both in Linux",
                               command=lambda: start(intel=True, both=True, linux_guests=True))
            local.pack(side="left", padx=(8, 0))
            intel_actions.append(local)
    ttk.Label(box, text="Previews discard Windows changes. Mac windows open view only by default.").grid(
        sticky="w", pady=(6, 0))
    mac_buttons = tk.BooleanVar(master=window, value=False)
    allow = ttk.Checkbutton(box, text="Request Mac button access for the next app connection",
                            variable=mac_buttons)
    allow.grid(sticky="w", pady=(6, 0))
    ttk.Separator(box).grid(sticky="ew", pady=(12, 0))
    details = tk.StringVar()
    ttk.Label(box, textvariable=details, wraplength=560, justify="left").grid(sticky="w", pady=12)
    include_apps = tk.BooleanVar(master=window, value=False)
    include = ttk.Checkbutton(box, text="Show approved Mac windows during the app test",
                              variable=include_apps)
    include.grid(sticky="w", pady=(0, 12))
    temporary = tk.BooleanVar(master=window, value=False)
    overlay = ttk.Checkbutton(box, text="Discard Windows changes after this app test",
                              variable=temporary)
    overlay.grid(sticky="w", pady=(0, 12))
    buttons = ttk.Frame(box)
    buttons.grid(sticky="e")
    running = False
    empty = "No builds yet. Open a combined OsWiz ISO containing English Tiny11."

    def open_iso():
        nonlocal running
        if running:
            return
        path = filedialog.askopenfilename(parent=window, title="Open existing combined ISO",
                                          filetypes=[("OsWiz ISO", "*.iso")])
        if not path:
            return
        pin = simpledialog.askstring("Verify combined ISO",
                                     "Enter the trusted SHA-256 of the entire combined ISO.\n"
                                     "Keep the original file in place. No VM will start.", parent=window)
        if pin is None:
            return
        running = True
        add.state(["disabled"])
        menu.state(["disabled"])
        status.configure(text="Verifying the complete ISO and its contents. This can take several minutes.")
        worker = ThreadPoolExecutor(max_workers=1)
        result = worker.submit(import_product, root, Path(path), pin.strip())
        worker.shutdown(wait=False)

        def finish():
            nonlocal running
            if not result.done():
                window.after(150, finish)
                return
            running = False
            add.state(["!disabled"])
            menu.state(["!disabled", "readonly"])
            status.configure(text="" if builds else empty)
            try:
                imported = result.result()
            except Exception as exc:
                messagebox.showerror("Could not open combined ISO", str(exc), parent=window)
                return
            builds[:] = [imported, *(b for b in builds if b.iso != imported.iso)]
            menu.configure(values=[b.label() for b in builds])
            menu.current(0)
            status.configure(text="Verified. Choose an action to start a VM.")
            box.pack(fill="both", expand=True)
            select()
        window.after(150, finish)

    def start(apps=False, mac=False, preview=False, intel=False, both=False, on_demand=False,
              sierra=False, linux_guests=False, linux_apps=False, fresh=False):
        nonlocal running
        if running or not builds:
            return
        build = builds[menu.current()]
        request = mac and (apps or preview) and mac_buttons.get()
        mac_buttons.set(False)
        try:
            if fresh:
                if not handoff.get() or not local_screen.get() or (gpu and gpu.get()):
                    raise ValueError("Enable KernelWiz handoff and QEMU's 1080p window for the RAM installation.")
                if not messagebox.askyesno("Install Tiny11 in memory", FRESH_NOTICE, parent=window, default="no"):
                    return
                cmd = fresh_command(root, build.iso)
            elif intel:
                if linux_guests and (handoff is None or not handoff.get() or (gpu and gpu.get())):
                    raise ValueError("Enable KernelWiz handoff and select a GuestWiz build with an Intel EFI disc.")
                cmd = intel_command(root, build.iso, windows=both, linux_guests=linux_guests,
                                    local_display=linux_guests and local_screen is not None and local_screen.get())
                message = ("Boot the Intel EFI disc and Tiny11 DVD" if both else "Boot the Intel EFI disc")
                if linux_guests:
                    message = ("Allow 8 GiB of RAM for GuestWiz. Sierra recovery uses software emulation. "
                               "Other Intel EFI discs need a compatible combined boot DVD.\n\n"
                               "Start the Intel EFI disc and Tiny11 inside OsWiz Linux")
                if not messagebox.askyesno("Diskless boot test", message + " in offline test VMs?\n\n"
                        "Only use media you trust. No installation disk or networking is attached. "
                        "The display is read only. EFI startup does not establish macOS compatibility.",
                        parent=window, default="no"):
                    return
            elif linux_apps:
                if handoff is None or not handoff.get() or (gpu and gpu.get()):
                    raise ValueError("Enable KernelWiz handoff to run Windows inside Linux.")
                recovery = build.iso if build.intel and not mac else None
                choice = source_box.current() if source_box is not None and recovery and compatible else 0
                if not 0 <= choice <= len(compatible):
                    raise ValueError("Select a prepared Windows disk for the Intel EFI preview.")
                original = compatible[choice - 1] if choice else build
                local = local_screen is not None and local_screen.get()
                if local and mac and os.environ.get("OSWIZ_LOCAL_MAC_DISPLAY") != "1":
                    if request:
                        raise ValueError("This kit cannot share Mac windows in QEMU's 1080p window. "
                                         "Deselect the 1080p window to request buttons in VMWiz.")
                    local = False
                cmd = preview_command(root, original.iso, handoff=True, preload=True, auto_warm=True,
                                      warm=bool(choice),
                                      linux_apps=True, mac=mac, intel_recovery=recovery,
                                      local_display=local)
                mode = ("Include the read-only Intel EFI console and allow 10 GiB of RAM. " if recovery
                        else "Allow 8 GiB of RAM. ")
                if choice:
                    mode += (f"Use the read-only Windows disk from {original.label()} with "
                             f"Intel EFI from {build.label()}. Both builds use the same Tiny11 DVD. ")
                if mac:
                    display = "QEMU's 1080p window" if local else "VMWiz"
                    mode += f"Show selected Mac windows in {display}. The Intel EFI console stays off. "
                    mode += ("Button access needs separate approval here and on the Mac. "
                             "Changes on the Mac persist. " if request else "Mac windows are view only. ")
                if not messagebox.askyesno("Run Windows inside Linux",
                        "Boot the existing offline Tiny11 preview inside OsWiz? " + mode +
                        "Without KVM acceleration startup can take over 20 minutes. Windows signs in automatically as "
                        "Administrator. Windows changes are temporary. Use test data only.",
                        parent=window, default="no"):
                    return
            elif preview:
                fast = gpu is not None and gpu.get()
                direct = handoff is not None and handoff.get()
                if sierra and (not direct or fast or not build.intel):
                    raise ValueError("Select an Intel Sierra build and enable the KernelWiz handoff preview.")
                on_demand = on_demand or fast or direct
                cmd = preview_command(root, build.iso, mac=mac, on_demand=on_demand,
                                      fast=fast, handoff=direct, auto_warm=fast or direct,
                                      intel_recovery=build.iso if sierra else None)
                if sierra or "--prepare" in cmd:
                    notice = ON_DEMAND_NOTICE if on_demand else PREVIEW_NOTICE
                    if sierra:
                        if "--prepare" not in cmd:
                            notice = ("Choose a Windows app in ShellWiz to start a temporary offline "
                                      "Administrator session on the existing preview disk.")
                        notice = ("Boot this ISO in ShellWiz with a read-only Sierra recovery console? "
                                  "Expect startup logs. A Mac desktop is unavailable.\n\n" + notice)
                    if not messagebox.askyesno("Preview Windows apps", notice, parent=window, default="no"):
                        return
            else:
                cmd = command(root, build.iso, apps=apps, mac=mac, temporary=apps and temporary.get())
            if mac:
                vm = connect_mac(window, cmd, apps=apps or preview, buttons=request)
                if vm is None:
                    return
            else:
                vm = subprocess.Popen(cmd)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            messagebox.showerror("Could not start the VM", str(exc), parent=window)
            return
        running = True
        add.state(["disabled"])
        menu.state(["disabled"])
        if source_box is not None:
            source_box.state(["disabled"])
        boot.state(["disabled"])
        for item in previews + intel_actions:
            item.state(["disabled"])
        allow.state(["disabled"])
        link.state(["disabled"])
        apps_button.state(["disabled"])
        include.state(["disabled"])
        overlay.state(["disabled"])
        details.set("Installing Tiny11 in memory. Open Session log inside OsWiz to follow setup." if fresh else
                    "Starting Windows inside OsWiz. Choose an app in ShellWiz while it boots." if linux_apps else
                    "Starting Sierra and ShellWiz. Choose a Windows app to start Tiny11." if sierra else
                    "Starting the diskless test. Close the OsWiz VM window to stop all test guests." if intel else
                    "Starting ShellWiz. Choose a Windows app in Linux to start Windows. Keep the terminal open."
                    if on_demand else
                    "Starting an offline Windows preview. Keep the terminal open. First launch can take several minutes."
                    if preview else "The launcher is checking the image. Keep the terminal open. Setup runs in the VM.")
        def poll():
            nonlocal running
            if vm.poll() is None:
                window.after(750, poll)
                return
            running = False
            add.state(["!disabled"])
            menu.state(["!disabled", "readonly"])
            select()
            if vm.returncode:
                messagebox.showerror("VM ended", "Check the launcher terminal for details.", parent=window)
        poll()
    link = ttk.Button(buttons, text="Boot with Mac preview…", command=lambda: start(mac=True))
    link.pack(side="left")
    apps_button = ttk.Button(buttons, text="Test installed apps",
                             command=lambda: start(apps=True, mac=include_apps.get()))
    apps_button.pack(side="left", padx=8)
    boot = ttk.Button(buttons, command=start)
    boot.pack(side="left")
    def select(_event=None):
        nonlocal compatible
        if running:
            return
        build = builds[menu.current()]
        if source_box is not None:
            compatible = compatible_previews(root, builds, build)
            if compatible:
                source_box.configure(values=["This build only", *(b.label() for b in compatible)])
                source_box.current(0)
                source_box.state(["!disabled", "readonly"])
                source_row.grid()
            else:
                source_row.grid_remove()
        mac_buttons.set(False)
        allow.state(["!disabled"])
        for item in previews:
            item.state(["!disabled"])
        if ram_install is not None:
            if build.intel:
                ram_install.pack(side="left", padx=(8, 0))
            else:
                ram_install.pack_forget()
        if build.intel:
            intel_row.grid()
            for item in intel_actions:
                item.state(["!disabled"])
        else:
            intel_row.grid_remove()
        try:
            saved = build.saved(root)
        except (ValueError, OSError) as exc:
            details.set(str(exc))
            boot.state(["disabled"])
            link.state(["disabled"])
            apps_button.state(["disabled"])
            include.state(["disabled"])
            overlay.state(["disabled"])
            return
        boot.configure(text="Resume VM" if saved else "Boot installer in VM")
        boot.state(["!disabled"])
        link.state(["!disabled" if build.ipsw else "disabled"])
        apps_button.state(["!disabled" if saved else "disabled"])
        include.state(["!disabled" if saved else "disabled"])
        include_apps.set(False)
        overlay.state(["!disabled" if saved else "disabled"])
        temporary.set(False)
        mode = ("Resume the saved disk. After Windows setup, use Test installed apps to open apps inside ShellWiz."
                if saved else "Review settings inside SetupWiz. App previews use a separate Windows lab disk.")
        if build.ipsw:
            mode += " The Mac restore image needs a separate Apple silicon host."
        elif build.intel:
            mode += " Test Intel ISO and Test both discs boot read-only media. No macOS install is performed."
            if handoff is not None:
                mode += " Sierra + Windows apps requires Sierra recovery. A generic EFI disc cannot use that action."
        details.set(f"{build.image}\n\n{mode}\n\nVM folder   {build.state(root)}")
    menu.bind("<<ComboboxSelected>>", select)
    if builds:
        select()
    else:
        status.configure(text=empty)
    return window


def choose(root):
    """Open the library without starting a media build or booting any guest."""
    import tkinter as tk
    app = tk.Tk()
    app.withdraw()
    try:
        window = picker(app, root, standalone=True)
        if window is not None:
            app.wait_window(window)
    finally:
        app.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--library", type=Path, default=os.environ.get("OSWIZ_VM_LIBRARY"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--register", type=Path)
    mode.add_argument("--list", action="store_true")
    mode.add_argument("--picker", action="store_true", help="Choose a registered build and launch mode")
    mode.add_argument("--test-intel", metavar="BUILD_SHA256", help="Read-only boot of an embedded Intel EFI disc")
    parser.add_argument("--with-windows", action="store_true", help="Also boot the Tiny11 DVD with --test-intel")
    mode.add_argument("--boot", metavar="BUILD_SHA256")
    mode.add_argument("--apps", metavar="BUILD_SHA256")
    mode.add_argument("--preview-apps", metavar="BUILD_SHA256",
                      help="Prepare a separate sparse 64 GiB Tiny11 lab disk if needed and run an offline "
                           "temporary guest with automatic Audit Mode Administrator sign-in")
    parser.add_argument("--on-demand", action="store_true",
                        help="With --preview-apps, defer Windows preparation and boot until a Windows app is selected in ShellWiz")
    parser.add_argument("--preload", action="store_true",
                        help="With --preview-apps and --fast or --handoff, start Windows as ShellWiz opens")
    parser.add_argument("--linux-apps", action="store_true",
                        help="Use GuestWiz with --preview-apps --handoff --preload on a prepared disk")
    parser.add_argument("--local-display", action="store_true",
                        help="Show --linux-apps in one 1920 x 1080 QEMU window. With --mac, "
                             "use a compatible kit with OSWIZ_LOCAL_MAC_DISPLAY=1.")
    parser.add_argument("--temporary", action="store_true", help="Discard Windows changes after --apps")
    desktop = parser.add_mutually_exclusive_group()
    desktop.add_argument("--handoff", action="store_true",
                         help="Boot the KernelWiz handoff CD under WHPX for an offline app preview")
    desktop.add_argument("--fast", action="store_true",
                        help="With --on-demand or --preload, run ShellWiz on WSL2 with GPU rendering and optional --mac windows")
    prepared = parser.add_mutually_exclusive_group()
    prepared.add_argument("--warm", action="store_true", help="Use a preview copy at the first Setup restart")
    prepared.add_argument("--prepare-warm", action="store_true",
                          help="Copy a lab disk and run a private offline VM to the first Windows Setup restart")
    parser.add_argument("--iso-sha256")
    feed = parser.add_mutually_exclusive_group()
    feed.add_argument("--intel-recovery", metavar="BUILD_SHA256",
                      help="Show Sierra startup with --handoff. For first use select the same build and --on-demand")
    feed.add_argument("--mac", action="store_true", help="Read a restore preview with --boot or selected Mac windows with --apps or --preview-apps")
    feed.add_argument("--mac-console", action="store_true", help="Read a view-only QEMU P6 display pipe with --apps")
    args = parser.parse_args()
    try:
        if not args.library or bool(args.register) != (args.iso_sha256 is not None):
            raise ValueError("Select --library and provide --iso-sha256 only with --register")
        if args.on_demand and not args.preview_apps:
            raise ValueError("--on-demand requires --preview-apps")
        if args.linux_apps and not args.preview_apps:
            raise ValueError("--linux-apps requires --preview-apps")
        if args.local_display and not args.linux_apps:
            raise ValueError("--local-display requires --linux-apps")
        if args.intel_recovery is not None and not args.preview_apps:
            raise ValueError("--intel-recovery requires --preview-apps")
        accelerated = args.fast or args.handoff
        if args.preload and not (args.preview_apps and accelerated):
            raise ValueError("--preload requires --preview-apps with --fast or --handoff")
        if accelerated and not (args.on_demand or args.preload):
            raise ValueError("--fast or --handoff requires --on-demand or --preload")
        if (args.warm and not accelerated) or (args.prepare_warm and not args.fast):
            raise ValueError("--warm requires an accelerated preview. --prepare-warm requires --fast")
        if args.mac_console and not args.apps:
            raise ValueError("Mac console input requires --apps")
        if args.temporary and not args.apps:
            raise ValueError("Temporary overlays require --apps")
        if args.mac and not (args.boot or args.apps or args.preview_apps):
            raise ValueError("Mac input requires an explicit VM launch")
        if args.with_windows and not args.test_intel:
            raise ValueError("--with-windows requires --test-intel")
        if args.register:
            print(record_product(args.library, args.register, args.iso_sha256).iso)
        elif args.picker:
            choose(args.library)
        elif args.list:
            for item in entries(args.library):
                print(item.iso, "saved" if item.saved(args.library) else "new", item.image)
        elif args.test_intel is not None:
            sys.exit(subprocess.call(intel_command(args.library, args.test_intel, windows=args.with_windows)))
        elif args.preview_apps is not None:
            sys.exit(subprocess.call(preview_command(args.library, args.preview_apps, mac=args.mac,
                                                     on_demand=args.on_demand, fast=args.fast, warm=args.warm,
                                                     prepare_warm=args.prepare_warm, preload=args.preload,
                                                     handoff=args.handoff, intel_recovery=args.intel_recovery,
                                                     linux_apps=args.linux_apps, local_display=args.local_display)))
        else:
            cmd = command(args.library, args.boot or args.apps, apps=bool(args.apps),
                          mac=args.mac, mac_console=args.mac_console, temporary=args.temporary)
            sys.exit(subprocess.call(cmd))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
