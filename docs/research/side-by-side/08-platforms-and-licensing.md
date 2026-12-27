# 08 · What can someone bring from Windows, Linux or macOS?

[Research index](README.md) · Engineering and distribution review · 27 December 2026

**Recommended intake model** — link to an existing supported execution environment, or guide the user through the vendor's complete supported installation on an eligible machine. Keep each operating system's updates, credentials, activation and drivers with that installation. Do not design an installer around harvesting components from an ISO.

This is a product planning assessment based on specific published terms. Edition, acquisition channel, contract, version, country and local rights can change the answer. Obtain a distribution review for the actual product before shipping proprietary integrations.

## The compatibility stack

| Layer | Linux example | Windows example | macOS example |
|---|---|---|---|
| CPU instruction set | x86-64 or Arm64 | x64 or Arm64 | Intel or Apple silicon |
| Executable loader | ELF and dynamic linker | PE and imports | Mach-O and dyld |
| Operating environment | Linux syscalls, threads, signals, files, IPC | NT services, Win32, registry, COM, service manager | Mach, BSD, launch services, entitlements |
| Desktop and GPU | X11 or Wayland, Mesa or vendor driver | Windows display model, DXGI, Direct3D | WindowServer, AppKit, Metal |
| Product dependencies | Portal, audio, browser runtime, package data | Store, update, game services, drivers | Framework versions, signing, privacy permissions, account services |

Successfully running a tiny binary exercises only the subset it calls. A self-contained command-line fixture may require a loader, writes and exit. A store client may spawn helpers, embed a browser, handle login, contact update servers, launch a child process and expect persistence after reboot. A multiplayer game may also require an approved security platform. Track these as separate support levels.

## Windows

**First path.** On this PC, let the installed Windows instance run the Windows client. The OsWiz companion requests approved operations through normal Windows APIs. Keep operating-system files and Steam content where Windows already manages them. This avoids creating a second Windows instance in the initial prototype. Reassess the relevant terms for remote access or a multi-user product.

**Full guest path.** A user-supplied image can be input to a normal Windows installation when the chosen machine, rights and platform support it. An ISO is installation media. Its presence does not establish a license for another concurrent installation or permission to separate parts of the OS. Microsoft’s Windows 11 OEM terms distinguish physical and virtual devices, limit a standard licensed instance and restrict separate use or virtualization of features. Review sections 2a, 2c and 2d(iv) in the [Windows 11 OEM terms](https://www.microsoft.com/content/dam/microsoft/usetm/documents/windows/11/oem-%28pre-installed%29/UseTerms_OEM_Windows_11_English.pdf). Review the agreement supplied with the actual product for the relevant purchase channel.

**Why a copied kernel is insufficient.** Windows normally starts through a boot and firmware environment with platform drivers, system configuration, services, libraries and an update process. KernelWiz would still need to supply a compatible machine or reimplement the app-facing interfaces. Keeping the original installation coherent is easier to service and verify. Check [Windows 11 platform requirements](https://learn.microsoft.com/en-us/windows/whats-new/windows-11-requirements).

**Different processors.** A shared file layout cannot turn an x64 driver into an Arm64 driver. Windows on Arm supports certain x86 and x64 user applications through emulation. Microsoft requires kernel-mode components compiled for Arm64. Record the app, OS and driver architectures separately. [Windows on Arm execution model](https://learn.microsoft.com/en-us/windows/arm/apps-on-arm-x86-emulation)

## Linux

1. **Real Linux services.** Retain a supported Linux environment for the full suite while expanding KernelWiz coverage. WSL 2 is useful on the current Windows host. A Linux guest or separate system would serve a different deployment. Document the actual host, kernel and graphics driver in every compatibility record. [Microsoft WSL architecture](https://learn.microsoft.com/en-us/windows/wsl/compare-versions)
2. **Direct KernelWiz application support.** Continue testing unchanged Linux executables one dependency at a time against real Linux behavior. Start with small portable Rust utilities, then GUI processes and persistence. Capture the first missing semantic requirement with a synthetic fixture. Compare success, error codes, cancellation, retry and cleanup. The measured ShellWiz session is a meaningful example with limited system services. [Experiment](06-experiment.md)
3. **Linux Steam and Proton.** A valuable optional route for specific supported games. Proton uses Wine and additional components. It does not provide a booted Windows kernel. A working title on Linux cannot establish the same result under a partially implemented Linux ABI in KernelWiz. [Valve Proton](https://github.com/ValveSoftware/Proton) · [Steamworks platform guidance](https://partner.steamgames.com/doc/steamhardware/proton)

For redistribution, maintain a bill of materials with commit or package version, source, digest, license, modifications, notices and corresponding source obligations where applicable. Audit the actual linked and bundled files including fonts, artwork, firmware and runtime libraries. A repository's public visibility does not grant every downstream use.

## macOS

**Best initial fit** — a companion running on an eligible Mac. Pair it explicitly, show its name and connection state, and offer app discovery plus selected document transfer. Begin with an original unprivileged Mac app. Use a user-approved display path that respects macOS privacy permissions. Measure interactive latency, keyboard mapping and Retina scaling before treating a remote window as a local-quality experience. Label it as remote. A Mac companion has not been tested here.

**Virtualized macOS** — the example [macOS Tahoe license, section 2B(iii)](https://www.apple.com/legal/sla/docs/macOSTahoe.pdf) permits up to two additional virtual instances under specified conditions on an Apple-branded computer the user owns or controls that is already running the Apple software. Listed uses include development, development testing, macOS Server and personal noncommercial use. The provision has limits on service offerings. Check the [specific license](https://www.apple.com/legal/sla/) for the version and intended use. Apple's [Virtualization framework example](https://developer.apple.com/documentation/virtualization/running-macos-in-a-virtual-machine-on-apple-silicon) is a practical starting point on Apple silicon. No supported macOS VM path on this Ryzen PC was established.

**Direct Mach-O experiments** — keep original, redistributable fixtures as loader tests. Apple's [XNU source](https://github.com/apple-oss-distributions/xnu) describes the kernel component. It does not supply all of the commercial desktop, frameworks, store services and device stack. A portable command-line program and an AppKit application have different requirements. Record the distinction when displaying support.

## If we eventually accept installation media

1. The user selects a complete image, intended platform and isolated destination. Display the proposed mode, edition, disk size and access before any writes.
2. Keep the image read-only. Compare its digest to a trusted publisher reference where available. Never infer entitlement from a filename or activation result. Stop on mismatched architecture or unsupported destinations.
3. Create a fresh virtual disk with a storage ceiling. Show the difference between reserved and maximum growth. Do not attach the host's live system volume as writable guest storage.
4. Use the vendor-supported installer. Keep keys, recovery material and sign-in entirely within its supported flow. Never include activated state, authenticated profiles, private guest security state or installation media in OsWiz release artifacts.
5. Test update and recovery on disposable test content. A snapshot of just the virtual disk can be insufficient when firmware variables and virtual security state also change. Use the platform's supported consistent backup mechanism.
6. Make removal explicit. Unlinking an OS keeps its storage. Deleting a virtual disk or saves is a separate, confirmed operation with a clear list of affected files.

None of these installation steps ran during the research. The measured lab used existing staged software, a diskless guest and synthetic input only.

[Next — delivery and validation](09-delivery-and-validation.md)
