# OsWiz

Keep personal data, setup answers, VM disks, Windows media and Apple restore images on your own machine. Combined installers are private. Only a standalone OsWiz ISO is eligible for publication. Check screenshots and logs before sharing them in an issue.

The [bootable desktop CD](media/README.md) starts KernelWiz first. Its RAM-only Linux guest runs the upstream ShellWiz and FileWiz. The [private media builder](media/VM-LIBRARY.md) combines the desktop, a user-supplied Windows DVD and an optional macOS restore archive.

The [accelerated KernelWiz boot](media/windows/HANDOFF.md) gives Linux control of the VM after KernelWiz validates the boot payload. The Windows host runs both Linux and Tiny11 with WHPX. The desktop uses software rendering. The original nested monitor remains available for KernelWiz experiments.

On the Windows lab host, SetupWiz deployed Tiny11 to a new virtual disk. The [app session](media/windows/installed_apps.md) uses one host display. Windows runs as a separate WHPX guest. An [offline preview](media/VM-LIBRARY.md#preview-windows-apps) connects to the Windows app launcher automatically using a temporary Audit Mode session. The [ShellWiz header integration](media/setupwiz/README.md) keeps guest app controls separate from the local window frame. A [diskless diagnostic](media/windows/setup_diagnostic.md) verified typing in two Windows PE editors while the Mac viewer replayed synthetic frames. An everyday Windows account, a live Mac and bare-metal installation remain unverified.

[Two guests under KernelWiz](docs/paired-guests.md) covers two independent Linux boots, eight cross-guest worker requests and a separate desktop test that enters UEFI in slot two and resumes the real ShellWiz environment. The [UEFI and DVD experiment](docs/firmware-dvd.md) reaches the DXE driver phase and independently reads the Windows x64 EFI file through KernelWiz.

The [Windows boot tests](docs/efi-reader.md) run the DVD bootstrap in slot two, check the complete Windows PE image transfer, display the boot logo and reach `ntoskrnl.exe`. In the [timer test](docs/efi-reader.md#one-acknowledged-interrupt-in-slot-2), NT rearms a timer and acknowledges one interrupt before KernelWiz resumes the small Linux test guest. A complete Windows PE boot remains unverified. Running Setup still needs the companion VM. [Offline image preparation](media/windows/slim/README.md) is a separate deployment experiment.

The [per-window Mac display test](media/integration/macwindows/BRIDGE.md) replayed two synthetic windows on the real ShellWiz desktop. A Mac running the [capture provider](media/macos/windows/README.md) and a trusted connection are still required to test live app windows.

The [Intel EFI disc test](media/macos/INTEL.md) showed Tiny11 Setup and
[Sierra restore startup](media/macos/RECOVERY.md) together in SetupWiz.
The [Windows app preview with Sierra](media/windows/HANDOFF.md#view-sierra-startup-beside-windows-apps)
also displayed Linux FileWiz, interactive Windows Notepad and a live read-only
Sierra console together in ShellWiz. This uses a prepared Tiny11 test disk
and a separate diskless Intel guest with software CPU emulation. Sierra has
reached text-mode system services. Graphical Recovery, a Mac desktop and
individual Mac apps remain unverified.

[KernelWiz monitor lab](docs/monitor-lab.md) boots Linux inside a disposable KernelWiz VM using QEMU software virtualization. The [storage prototype](docs/storage-design.md) projects one folder into a read-only FAT16 volume and tests NTFS and ext4 image files. Windows Setup runs separately in QEMU.

**The default viewer starts [the upstream ShellWiz desktop and 20 Wiz apps](docs/upstream-desktop.md).** These are real Linux programs in a temporary Ubuntu 24.04 environment under WSL 2. Open Settings or double-click the app shortcuts. Closing the viewer discards the session. Network and host files are unavailable to the apps.

[Run console programs from ShellWiz](docs/upstream-desktop.md#start-diskless-kernelwiz-programs-from-shellwiz) in separate diskless KernelWiz guests. KernelWiz is the intended standalone base. Its [graphical lab](docs/graphical.md) boots in QEMU and exercises display, input and small user programs. Its experimental desktop is separate from the upstream Linux session. [The runtime inventory](docs/suite-port.md) describes the work needed for the same upstream apps to run on KernelWiz.

On Windows x64, the [hardware-assisted guest profile](docs/whp.md) uses the Windows Hypervisor Platform to boot the serial kernel directly for each console program. Run VMWiz with `--shellwiz-whp` after staging that profile. The Linux desktop uses Mesa D3D12 separately. QEMU TCG remains available for comparison and for hosts without hardware support.

[Packaged Linux programs on KernelWiz](docs/packaged.md) covers 20 executable startup checks and the fifth console shortcut. HashWiz CLI reads the boot filesystem directly using the same executable as the Linux package. A [static build](docs/boot-files.md) remains available. The full graphical HashWiz application keeps its existing Linux desktop icon.

The [graphical guest profile](docs/guest-display.md) adds XEyes and XCalc to the hardware desktop. Each original Ubuntu client executes on standalone KernelWiz and displays its interactive window through a private Linux X server. In the [separate ShellWiz preview](docs/guest-display.md#shellwiz-on-kernelwiz), the upstream ShellWiz app, Settings UI and Mesa software renderer execute inside KernelWiz. Launch VMWiz with `--kernelwiz-shell` after staging that image. The full session and installed suite still require Linux.

## Run the standalone kernel lab

On x86-64 Linux or WSL2, use stable Rust, GNU binutils for x86-64, Python 3, Bash, GNU coreutils and QEMU system x86 with its Multiboot firmware. The build uses Rust's [freestanding target](https://doc.rust-lang.org/rustc/platform-support/x86_64-unknown-none.html).

```sh
rustup target add x86_64-unknown-none
# Desktop requires a sibling ShellWiz clone, Git, tar, patch, LLVM 18 with LLD and QEMU SDL.
CHECK_SESSION=1 bash scripts/build-desktop.sh
bash scripts/desktop.sh

# The smaller serial lab builds independently.
bash scripts/build.sh
bash scripts/boot.sh smoke
bash scripts/boot.sh console
```

With a prebuilt `out/kernelwiz.bin`, only the boot step is needed. The default is QEMU TCG with 64 MiB of guest RAM and a Nehalem virtual CPU. Set `ACCEL=kvm` only if KVM is available. The lab uses QEMU's debug-exit device to end the guest. The wrapper treats exit status 33 as successful shutdown.

The following commands are available in the serial lab. In the graphical build press F2 and enter `help`.

| Command | What it does |
|---|---|
| `status` | Show task and system-call counts |
| `linux` | Run an embedded static ELF64 program in ring 3 |
| `win64` | Call a Win64 integer function and check that it returns 37 |
| `darwin` | Exercise Darwin-style x86-64 BSD calls and error flags |
| `guard` | Check that a user task cannot read the kernel's first page |
| `test` | Run all probes, then rerun the ELF after the expected page fault |
| `poweroff` | End this VM |

## What is running

[Entry assembly](kernelwiz/entry.S) handles the Multiboot handoff, long mode, page tables, privilege transitions, system-call entry, timer interrupts and the expected fault. [Rust](kernelwiz/main.rs) owns the console and sequential test execution. [Format and ABI checks](kernelwiz/lib.rs) validate the narrow ELF layout, resolve call numbers and bound reads. No external program can be supplied from the prompt.

Read [the evidence and limits](docs/kernelwiz.md) before extending it. The [earlier research](docs/research.md) covers the Linux compatibility baseline. Its Wine result applies only to that environment.

## Verify

```sh
cargo fmt --check
cargo test --locked
cargo clippy --locked --lib --tests -- -D warnings
cargo clippy --locked --release --target x86_64-unknown-none --bin kernelwiz -- -D warnings
bash scripts/build.sh
bash scripts/boot.sh smoke
```

Use [the development guide](AGENTS.md) to check incoming Wiz work. Keep experimental kernels inside disposable VMs.
