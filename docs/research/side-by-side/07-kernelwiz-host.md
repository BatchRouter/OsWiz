# 07 · Can KernelWiz eventually boot first?

[Research index](README.md) · Long-term engineering proposal

**Yes, it is a meaningful systems research project. We have no demonstration of Windows booting under KernelWiz.** We can develop a standalone kernel, a machine monitor and a desktop as separate parts. Keeping their interfaces separate gives us a practical way to test each one long before they all work together.

## “Standalone” has three different milestones

| Milestone | What has to happen | Current evidence |
|---|---|---|
| A kernel in its own right | Own privileged execution, program mappings and selected system calls. | Demonstrated with the independent Rust guest and selected Linux applications in a virtual machine. |
| A system that boots the physical PC | Start from firmware, own real interrupts, processors and device drivers and recover safely. | Unproven here. A WHP loader hands over a prepared machine. |
| A system that can host Windows | Create and isolate virtual CPUs, RAM, firmware, devices and a persistent guest platform suitable for the chosen Windows version. | No such KernelWiz host has been demonstrated. A PE executable or a Windows-looking path does not exercise any of these requirements. |

A machine can execute guest instructions directly on the CPU and still be virtualized. Most ordinary instructions can run on a physical core. The monitor arbitrates privileged machine behavior, memory isolation and device access. Passing an entire graphics card to Windows changes the device path. It leaves Windows a guest. Windows components also rely on their supported boot environment and driver stack. Giving a second kernel pointers to host memory is incompatible with the isolation we need.

## Three implementation paths worth comparing

**A. Develop the services on an existing hypervisor.** Run KernelWiz as a guest and keep the supported hardware owner. Use the existing Windows root partition first. A separate Linux/KVM development machine would allow two sibling guests and a Linux device service. Windows as a sibling becomes a VM, so game compatibility has to be assessed again. The [KVM API](https://docs.kernel.org/virt/kvm/api.html) separates VM, memory and vCPU operations and user-space device work. It is a useful reference for our own platform boundary.

**B. Give a small monitor control of the physical machine.** Run KernelWiz as the desktop and policy owner, and use an isolated service domain for drivers. A service domain can reduce the driver effort but becomes an explicit dependency. If it can read all guest memory or reset the only GPU, it is part of the trusted computing base. Prove restricted queue access, recovery and boot independence first. [Xen architecture](https://xenbits.xen.org/docs/latest/admin-guide/introduction.html) · [Device isolation with VFIO](https://docs.kernel.org/driver-api/vfio.html)

**C. Make KernelWiz the hardware owner and hypervisor.** This is the closest match to the original vision. It also makes us responsible for the physical platform as well as a credible virtual one. Build a minimal isolated guest runner first. Reuse an existing open-source firmware implementation under its distribution terms and keep device models outside the privileged core where possible. Maintain a software-rendered diagnostic console. A system that loses all visibility when Windows owns the GPU cannot recover independently. [TianoCore EDK II](https://github.com/tianocore/edk2) · [Virtio transport model](https://docs.kernel.org/driver-api/virtio/virtio.html)

Path A can test the desktop interface for B and C. Neither application success on A nor a successful guest boot proves the physical-host work on C.

## What to build and what would disprove readiness

| Gate | Implementation work | Minimum evidence before advancing |
|---|---|---|
| H0 · Independent boot | Define firmware handoff, physical memory map, allocator ownership, page permissions, serial output and a panic record. | Same clean kernel reaches a console through two independent loaders. Deliberate allocation exhaustion stops cleanly. |
| H1 · Scheduling and time | Add preemption, timer deadlines, exception handling, per-core state, interprocessor interrupts, atomic synchronization and bounded cancellation. | A spinning user process cannot starve the desktop. Multiple processors survive extended concurrent allocation, interrupt and teardown tests. |
| H2 · Isolation | Separate user address spaces, validate all crossings, account for pinned memory, revoke stale grants and enforce limits. | Every invalid request from a synthetic client fails locally. Killing a client releases its handles and pages. Untrusted workloads remain out of scope until independent review. |
| H3 · One tiny guest | Start with one CPU family in a lab. Build a run/exit interface, nested address translation, saved register state, virtual interrupts, timers and a serial device. | An original diskless payload increments a counter, sleeps, wakes, faults in a controlled way and terminates. Repeated start/stop returns allocated guest pages to baseline. |
| H4 · Usable devices | Add discovery, block, console, RNG and network front ends with bounded queues and explicit reset. Isolate back ends from each other. | A disposable Linux guest boots, writes a synthetic dataset, restarts, verifies it and survives individual device-service restarts. |
| H5 · Modern guest platform | Add firmware variables, ACPI tables, interrupt controllers, multi-vCPU topology, stable clocks, a compatible storage controller, supported driver sources and a maintained virtual security-device implementation. | Independent guest diagnostics pass across cold and warm starts. Reinstall and restore remain possible. No private guest state is included in a distributed image. |
| H6 · Windows evaluation | Review entitlement and current requirements. Use original installation media on a separate disposable virtual disk with a supported security configuration. | Setup, device discovery, update, reboot, time, shutdown and recovery pass. A standard application opens and saves. Record the platform's actual support status. |
| H7 · Graphics | Test a supported provider or dedicated device on an isolated bench with independent console access. | Prove display recovery after guest loss, reset isolation, bounded latency and repeatable driver startup before performance claims. |
| H8 · Product suitability | Add backup, staged updates, rollback, diagnostics, accessibility, suspend and secure recovery. | Another operator can reproduce the machine from documented inputs, recover a failed update and remove the experiment without data loss. |

These gates are proposed acceptance tests. The current kernel still has a small cooperative process model. H0–H2 alone are significant work. [Current session limitations](https://github.com/BatchRouter/OsWiz/blob/c946f2bbf982fdee751ce3476347f78ab387e04a/docs/guest-display.md#shellwiz-session)

## Keeping device work bounded

Expose an interface with operations equivalent to create machine, map owned range, create CPU, run until exit, deliver event, attach queue, freeze, detach and destroy. A memory grant identifies an owner, a generation, a page range, a direction and a lifetime. Separate the ability to submit work from the ability to map memory. Limit both bytes and outstanding operations. Validate each descriptor before making a stable local copy. Give every service an explicit dead state and a recovery path.

Use the same model for a file request or a display surface. A queued frame cannot outlive its backing pages. Reset invalidates outstanding grants, drains or cancels device work, waits for completion and only then permits memory reuse. A crashed consumer should cause a bounded drop or a reconnect, never unbounded retained surfaces. Shared-memory ring buffers are a useful transport precedent. [Linux virtqueues](https://docs.kernel.org/driver-api/virtio/virtio.html)

Direct memory access adds a separate isolation problem. CPU page tables alone cannot constrain a bus-mastering device. Hardware topology may place several functions in a single isolation group. Validate ownership, interrupt remapping, reset scope and recovery on the actual board before considering physical assignment. Unsupported combinations stay on software or mediated paths. [VFIO ownership model](https://docs.kernel.org/driver-api/vfio.html)

## What can be tested inside another VM?

A normal VM can test boot, scheduling, synthetic queues, protocols, files, service restarts and most error handling. To exercise a hardware-backed hypervisor inside a guest the outer platform must also expose the required virtualization facilities. The current WHP session is an ordinary guest. No nested support was established. [Nested virtualization concepts](https://docs.kernel.org/virt/kvm/x86/running-nested-guests.html)

Use a separate nested-capable test system for H3–H6 where available. Label the layers L0 physical host, L1 KernelWiz monitor and L2 disposable guest. First validate L2 with an original payload and Linux. A missing nested facility should yield an explicit skipped result. Firmware behavior, IOMMU grouping, GPU reset, real suspend, thermal limits and physical input-to-display latency require hardware validation.

For Windows 11, Microsoft lists VM requirements including at least two virtual processors, 4 GB RAM and 64 GB storage, along with platform-specific firmware and security requirements. Plan for a current supported CPU, UEFI, Secure Boot and TPM 2.0 support. Verify the exact version and virtualization platform at test time. Meeting minimum resources alone confers no certification. [Windows 11 VM requirements](https://learn.microsoft.com/en-us/windows/whats-new/windows-11-requirements#virtual-machine-support)

**Decision point.** If the goal is native competitive gaming, keep the supported Windows execution route available independently of this program. If the goal is a self-hosting Rust OS, measure the H gates directly. One program should never require a game publisher to certify the other.

[Next — operating systems, media and licensing](08-platforms-and-licensing.md)
