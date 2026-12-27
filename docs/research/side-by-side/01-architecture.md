# 01 · Which system should own the PC?

[Research index](README.md) · Decision proposed for the first gaming prototype

The hard requirement is a continuously available ShellWiz desktop where a person can start a Windows game, switch back to a Wiz app, and return without rebooting. The long-term requirement is a standalone Rust KernelWiz. These goals create two different engineering tests. We can test the first on the current Windows machine while continuing to investigate the second.

## A decision that can be reversed

**Give Windows the GPU and the native game process for the first prototype.** Keep KernelWiz booted and serving the real ShellWiz session. Have the two communicate through a small, replaceable application interface. The user can later change the operating environment that supplies an app without changing its FileWiz association or pinned shortcut.

The PC already runs a hypervisor. On Hyper-V, the Windows root partition has access to physical devices and manages child partitions. Windows Hypervisor Platform (WHP) gives a user-mode virtualization program the building blocks for guest memory and virtual CPUs. Our WHPWiz runner uses that API. The root and child roles matter when asking where a driver or game actually executes. [Hyper-V architecture](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/architecture) · [WHP API](https://learn.microsoft.com/en-us/virtualization/api/hypervisor-platform/hypervisor-platform)

```text
Current machine, with the proposed connection marked *

Monitor attached to the RTX 3080
    └── Windows display system
         ├── Steam and game, normal Windows processes *
         ├── VMWiz, a Windows window containing the ShellWiz desktop
         │    └── private WSL 2 display service, X server and compositor
         └── user-session launch service *
                   ↕ bounded requests and status *
             WHPWiz → KernelWiz → real Linux ShellWiz executable
```

The diagram shows ownership and data paths. Windows and WSL 2 are already involved in the lab. The launch service and game integration are design proposals. This arrangement does not yet boot a PC into KernelWiz on its own.

## Compare the same requirements across designs

| Design | Where Windows code runs | GPU and screen | Simultaneous use | Decision |
|---|---|---|---|---|
| Windows host, KernelWiz guest | Installed host Windows | Original Windows driver and native game window | Yes in the graphics control | First prototype. Lowest disruption to the installed Windows gaming stack. |
| Linux host with KVM | Windows in a guest, or selected Windows apps via Proton on Linux | Linux desktop plus virtual graphics or device assignment | Practical for a secondary test platform | Useful for [testing the monitor interfaces](07-kernelwiz-host.md). The VM and Proton routes need separate title approval. |
| KernelWiz host, whole Windows guest | Windows installed from authorized media in a VM | Needs a virtual GPU or exclusive assignment with a return path | Plausible after substantial platform work | Preserve as the standalone research track. Windows still runs as a guest. |
| Small type-1 hypervisor, sibling operating systems | Separate Windows and KernelWiz partitions | Device ownership must be assigned or mediated | Yes in principle | More control over scheduling. New boot dependency, drivers and trust requirements. |
| Cooperative kernels with dedicated CPUs | Code written to cooperate across kernel boundaries | Specific devices and memory regions agreed in advance | Demonstrated in specialized systems | Research precedent. No demonstrated general Windows 11 port to this design. |
| KernelWiz implements the application interfaces | The app runs in a KernelWiz process | Requires compatible graphics and other user-space APIs | Possible for supported programs | Keep for testable subsets. Compatibility expands one application at a time. |
| Separate authorized machine for an app | Original OS on a different device | Its native driver plus a remote display connection | Yes across machines | Optional extension, especially for Mac workflows. Fails the strict single-PC test. |

A disk partition is a storage boundary. It cannot divide interrupt controllers, device resets, power management, GPU memory or CPU scheduling. Installing two systems on separate partitions by itself gives no concurrent execution. A device must have a coordinating owner, or hardware and drivers must expose genuinely independent functions.

## The interesting research branch — reverse the graphics request

If KernelWiz eventually boots first, it might delegate the physical GPU to a Windows service VM. Windows would present the game directly. For the desktop, KernelWiz could submit a small set of graphics requests to an ordinary rendering application running inside that VM. Returning an image to a second desktop is also possible, at a bandwidth cost.

That is a hypothesis. The design has three hard dependencies.

1. **Boot independence.** KernelWiz needs a usable console and recovery path before the Windows driver exists. A single physical output assigned away may take the visible desktop with it.
2. **Trust and failure.** A Windows crash, guest reset, driver update or service hang must leave a way to control KernelWiz. A graphics server cannot be allowed to read arbitrary guest RAM or impersonate trusted consent UI.
3. **Support.** NVIDIA documents a limited GeForce passthrough configuration. This does not certify a KernelWiz hypervisor or a Windows 11 game running as a guest. A game publisher can independently disallow a guest. [NVIDIA's GeForce passthrough guidance](https://nvidia.custhelp.com/app/answers/detail/a_id/5173) · [Publisher evidence](05-games-and-anti-cheat.md)

With one display adapter, the decisive demonstration is recovering the desktop after deliberately stopping a synthetic graphics provider. Prove this with a virtual display first. A prototype that only works after starting Windows and becomes unusable when Windows stops is still dependent on Windows.

## What multi-kernel research actually gives us

| Precedent | Result we can use | Where the analogy stops |
|---|---|---|
| [Barrelfish/DC, ETH Zürich](https://www.usenix.org/conference/osdi14/technical-sessions/presentation/zellweger) | A research kernel can separate application state from the specific CPU serving it, even replacing kernel code on a core. | Requires cooperating kernel designs. It cannot make an unmodified vendor OS surrender a running core. |
| [RIKEN IHK/McKernel](https://github.com/RIKEN-SysSoft/mckernel) | A lightweight kernel and Linux can share a node and delegate selected services. | Designed for high-performance compute nodes. Rich desktop graphics and commercial drivers remain separate problems. |
| [IntervalZero RTX64](https://help.intervalzero.com/product_help/RTX64_4/Content/Topics/SystemArchitecture.htm) | A specialized real-time subsystem beside Windows can reserve processors and communicate through shared memory. | Requires its own supported Windows integration. It is not a loader for interchangeable desktop kernels. |
| [Project ACRN partition mode](https://projectacrn.github.io/3.3/developer-guides/hld/hv-partitionmode.html) | Explicitly assign processors and build separate guest memory maps. | A useful reference for static isolation. No assumption of support on this AMD PC. |
| [Microsoft Drawbridge](https://www.microsoft.com/en-us/research/project/drawbridge/) | A reduced system interface and a specially adapted library OS can isolate individual apps. | Microsoft refactored Windows for this research. An ordinary installation image does not contain a ready-made equivalent. |

The reusable idea is **delegation**. A kernel can own one task well and ask another environment to supply a service through a stable interface. Every extra service adds latency, a version boundary and a recovery obligation. Start with a single user action whose result is unambiguous.

## Before changing the base

Retain the Windows-hosted proof until an alternative passes all of these checks on a spare test platform.

- Boot to a useful local desktop, operate the pointer, and display a recovery console when Windows is offline.
- Start a second kernel, isolate its memory and survive guest shutdown, a busy loop, and invalid device messages without losing the first kernel.
- Run an unmodified, licensed user application with measured graphics, audio and input performance. Verify separate storage recovery after a failed update.
- Explain the environment accurately to the user and obtain title-specific support evidence before any protected multiplayer claim.
- Restore the previous working system without touching user data.

The first design can deliver a useful desktop without settling who ultimately boots first. Keeping launch, file and window interfaces independent of WHP prevents the prototype from deciding that question by accident.

[Next — desktop integration](02-desktop-and-launch.md)
