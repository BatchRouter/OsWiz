# Running apps from three platforms

> Linux reference study. The [current OsWiz kernel](../README.md) boots independently. These findings describe the earlier Linux design.

## What “Linux subsystem for Windows apps” can mean

The user experience is one launcher, one file picker, one taskbar and one place to stop or uninstall an app. Underneath, keep an explicit record of which runtime actually ran it. [Microsoft's WSL comparison](https://learn.microsoft.com/windows/wsl/compare-versions) separates syscall translation from the managed VM in WSL 2. Reversing the direction gives two materially different designs.

**Preferred path.** On an x86-64 Linux PC, execute x86-64 Windows program instructions on the CPU. Wine loads PE code and provides Windows interfaces using user-space libraries, a coordinating server and Linux facilities. This still translates system behavior. It needs no Windows kernel, Windows guest or CPU instruction translation for matching architectures. It cannot supply every Windows driver or service. [Wine source](https://github.com/ValveSoftware/wine/tree/bleeding-edge) and [Linux Syscall User Dispatch](https://docs.kernel.org/admin-guide/syscall-user-dispatch.html) explain the boundary.

**Optional path.** If the requirement becomes a real Windows kernel, a separately licensed Windows installation under [KVM](https://docs.kernel.org/virt/kvm/api.html) can use hardware virtualization. A bridge such as [WinApps](https://github.com/winapps-org/winapps) can show remote windows through FreeRDP. This is a guest with separate memory, updates, boot, licensing, files and security policy. It can involve virtual devices and remote rendering. Keep it disabled unless the user chooses it. Do not hide a VM behind a compatibility badge. [Windows process containers share a compatible Windows kernel](https://learn.microsoft.com/en-us/virtualization/windowscontainers/deploy-containers/version-compatibility), so unpacking a Windows container on Linux does not solve this.

## Proposed launch policy

| Input | First route | If unavailable |
|---|---|---|
| Trusted Linux desktop entry or ELF | Native Linux with the correct loader, architecture, libraries and permissions | Show the missing requirement. Offer a verified package when known. |
| .ewz | ExeWiz validation, then a matching Linux payload | Explain available targets. Do not silently run another payload or bypass approval. |
| Windows x64 productivity app | Reviewed per-app Wine runner and prefix | Offer diagnostics and a known-good version. Ask before any guest or remote route. |
| Steam game | Steam-managed [Proton](https://github.com/ValveSoftware/Proton), matched to the title | Test publisher support, launchers, updates, multiplayer and saves. Never promise universal game support. |
| Windows system component, driver, privileged security client | Require explicit support evidence | Explain that a native Windows environment may be required. Guests can also be rejected. |
| Mach-O or .app | Seek a supported Linux build first, then an opt-in Darling test if compatible | Offer a separately configured Mac if permitted. Otherwise explain the missing architecture or framework. |
| Unrecognized, damaged, or ambiguous file | No execution | Inspect or let the person pick a trusted handler. Never infer trust from an extension. |

For a future Rust planner, split inspection, user decision and launch. Inspect bounds-checked headers, bundle metadata, CPU slices, runtime dependencies, signatures, source trust and app identity without running installer code. Treat document handlers separately from executable targets. Record the chosen runner version, isolated state directory, declared permissions, source digest, and last successful scenario. Revalidate the opened object before execution. Use argument vectors and scoped file grants. Never assemble shell commands from paths. Never automatically retry a failed installer with broader access.

Example acceptance journey: a person opens a verified drawing app from FileWiz, sees the selected Wine runner on first use, grants access to one project folder, and saves a Unicode filename. The window appears under the right identity in ShellWiz. Closing it flushes files. It reopens offline after reboot. Resetting the runtime or removing the app leaves the project intact. A launch splash alone fails this test.

## Windows performance and compatibility

* For Windows graphics, compare native Vulkan with [DXVK](https://github.com/ValveSoftware/dxvk) for Direct3D 9–11 and [vkd3d-proton](https://github.com/HansKristian-Work/vkd3d-proton) for Direct3D 12. Verify the selected adapter, Vulkan extensions and 32-bit dependencies per runner. Separate shader compilation from steady-state frames. Verify video decoding, IME, accessibility, controller hotplug, audio latency and overlay behavior.
* The [Linux NT synchronization driver](https://docs.kernel.org/userspace-api/ntsync.html) provides event, mutex and semaphore semantics. Detect the kernel interface, device permissions and runtime support independently. Measure a contended workload with the same runner before drawing performance conclusions. The tiny event probe proves semantics only. It does not establish use of this driver.
* Keep title-specific Proton settings in Steam. Test native Wine Wayland and Xwayland separately. [Xwayland](https://wayland.freedesktop.org/docs/book/Xwayland.html) generally shares an X server, so clients can interact. A prefix is a directory of app state, not a sandbox. Use a scoped environment, per-app mounts, portal grants and restricted IPC for untrusted workloads. The [Flatpak permission model](https://docs.flatpak.org/en/latest/sandbox-permissions.html) and [file chooser portal](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.FileChooser.html) give concrete interfaces. Check actual file, display, clipboard and device access. A broad home mapping defeats the intended isolation.
* [Valve documents](https://partner.steamgames.com/doc/steamhardware/proton) kernel anti-cheat limitations. Game launch, multiplayer admission and continued support after updates are different tests. Assess DRM, VPNs, filter drivers, hardware tools, Windows Store services, complex office add-ins and specialty devices individually.
* On ARM64, x86-64-only programs require instruction translation or a different machine. Keep that outside a same-architecture promise. Win32 on x64 needs appropriate 32-bit or WoW64 support. No such result follows from a PE32+ test.

## Mac compatibility

[Darling](https://github.com/darlinghq/darling) combines a Mach-O loader, a user-space server for Mach and Darwin behavior, and framework implementations. Its [project FAQ](https://www.darlinghq.org/) describes some GUI applications working. This is a reason to run experiments, not evidence for a particular commercial application. A correct CPU slice only clears the first hurdle. Objective-C runtime behavior, Swift libraries, AppKit, Metal, Keychain, entitlements, iCloud, plug-ins and app licensing can each block a real workflow.

1. Build a small self-authored command-line fixture on a Mac. Record stdout, exit status, Unicode paths, timers, file permissions and a reference result on the matching architecture. Repeat on Darling with no copied proprietary frameworks.
2. Follow with a Foundation app and a simple AppKit document window. Require open, edit, save, reopen, clipboard and clean quit. Test Intel and Apple silicon separately. A universal binary needs a compatible slice. A pass in one framework does not infer a pass in the next.
3. Treat remote use of an authorized Mac as a separate user choice, with explicit file transfers, revocable pairing and no automatic clipboard sync. Do not silently upload local files. For virtualization, [Apple's tooling](https://developer.apple.com/documentation/virtualization/running-macos-in-a-virtual-machine-on-apple-silicon) and the [macOS Tahoe license, section 2B(iii)](https://www.apple.com/legal/sla/docs/macOSTahoe.pdf) describe a constrained Apple-hardware route with purpose limits. Check the actual version, license and use case. No general PC macOS guest or bundled Apple software is proposed.

No Mac executable, full Windows installation or commercial desktop app was tested in this phase. The measured result is limited to the [event fixture](experiments.md).
