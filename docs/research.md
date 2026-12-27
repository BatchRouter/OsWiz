# OsWiz • First research report

> Linux reference study. The [current OsWiz kernel](../README.md) boots independently. These findings describe the earlier Linux design.

27 December 2026 · Architecture proposal and measured experiments

**Build OsWiz as a Linux distribution with a Rust desktop and application integration layer.** Keep the Linux kernel and mature device stack. The place to innovate is what happens when someone opens a file, launches an app, switches windows, updates the system or needs to recover from a failure.

## Three findings that change the plan

**The desktop already exists in source.** [ShellWiz's Linux work](https://github.com/BatchRouter/ShellWiz/blob/7b98151b98ab13243bbee4aa763bf865f1269447/docs/linux.md) includes an X11 session and a separate, more experimental Wayland compositor written in Rust. Reuse its window handling, FileWiz, DesignWiz and app settings. Verify gaps before creating a competing Wiz app. Start integration with the existing Debian package and run Wayland as a second session until hardware tests justify making it the default.

**A Windows application can work without starting Windows.** The same 4,096-byte Windows program passed on Windows, under Wine on x86-64 Linux in WSL2, and under Wine inside the OsWiz prototype. It exercised Win32 event state and output, then exited with code 37. The Linux guest used QEMU software CPU emulation for the boot test. The WSL2 run used a virtualized Linux environment. Neither booted Windows as a guest of Linux. This does not establish bare-metal speed or ordinary desktop app coverage.

**The smallest boot image and the most compatible desktop are different engineering targets.** The Rust base initramfs was 1,236,040 bytes before compression, excluding the kernel. A test image containing the Ubuntu Wine runtime was over 680 MB before compression. Put optional compatibility runtimes on disk, deduplicate read-only components and create per-app writable state on demand. Do not copy the experiment's entire runtime into production early boot.

## Recommended direction

| Decision | Working choice | Evidence still needed |
|---|---|---|
| First hardware | x86-64 PCs with a maintained distro kernel | Actual GPU, laptop and peripheral priorities |
| First desktop image | Ubuntu 24.04 integration control and a Debian 13 challenger | Real start, lock, resume, app access and recovery. No commitment to a public base yet. |
| Desktop | Existing ShellWiz with Wayland as the intended direction, X11 as the baseline | Physical graphics, accessibility, input, portals and multi-display testing |
| Linux software | Native Linux packages and validated EWZ payloads first | App identity, updates, permission grants and removal |
| Windows software | Same-architecture Wine for apps and Steam-managed Proton for games | Pick the first essential apps and test complete workflows |
| Windows kernel workloads | Unsupported unless separately approved for a licensed guest or remote PC | Whether any VM is acceptable and which programs truly require one |
| Mac software | Native ports first, experimental Darling on matching hardware, optional authorized Mac connection | A named app, architecture and framework inventory |
| System servicing | Signed, versioned image with a recovery path separate from user data | Power-loss and failed-update drills before installation |

## Research notebook

1. [Base comparison and update design](base.md) covers Ubuntu, Debian, Fedora bootc, NixOS, Buildroot and a custom kernel. It includes two real package-resolution trials and a Debian substitution.
2. [Desktop and incoming Wiz changes](desktop.md) identifies source revisions, release gaps, session commands, safety gates and integration owners.
3. [Application subsystems](subsystems.md) compares API translation, hardware virtualization, remote applications and architecture constraints. It describes a native-first launcher and the safety boundaries.
4. [Experiment log](experiments.md) contains the reproduction steps, successful checks and failed configurations.
5. [Performance plan](performance.md) sets up controlled comparisons for responsiveness, compatibility, energy and recovery.

## The next prototype

Build a disposable desktop VM with an ordinary login manager, an independent recovery option, a pinned ShellWiz session, FileWiz and TermWiz. Run the existing smoke tests there before adding the first graphical Windows program. The milestone is opening a document from FileWiz in that program, editing it, saving it and reopening it after a reboot. Require an explicit file grant and verify that the application cannot read unrelated files.

Choose the initial target workflows before committing to a kernel fork, installer, custom authentication or a Windows guest. Three answers would narrow the work most. Which applications or games are indispensable? Which GPU and laptop or desktop should lead testing? Should a program that needs a Windows kernel remain unavailable, or may the user explicitly opt into a separate guest?
