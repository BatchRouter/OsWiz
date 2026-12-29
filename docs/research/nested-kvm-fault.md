# Windows preview stopped at a nested instruction fetch

**Reducing Windows to one CPU did not prevent the fault.** Both previews stopped in that trial. Two instruction fetches failed at `0xb0000`, inside the same legacy VGA window as the original `0xa0000` failure. The evidence identifies the failed accesses. It does not establish whether OVMF or a later boot component had control, or which layer first went wrong.

## What ran

Both diskless trials used QEMU with WHPX on Windows to boot Linux with six virtual CPUs. Linux reported KVM ready. Separate QEMU processes confirmed KVM for the Intel EFI and Windows previews. Both trials reached the dual video marker. Neither initial video nor a clean process exit during cleanup demonstrates a successful Windows boot.

The [launcher](../../media/guestwiz/src/machine.rs) uses Q35, host CPU passthrough under KVM, 2 GiB per preview, standard VGA, pflash firmware and read-only optical media. Intel EFI is a workload label. The fault records use AMD SVM semantics.

| Windows CPUs | Intel EFI CPUs | Observed outcome with both using KVM |
| --- | --- | --- |
| 4 | 2 | One reported fetch failure at `0xa0000`. Windows stopped. The companion remained available until teardown. |
| 1 | 2 | Two reported fetch failures at `0xb0000` about 0.48 seconds apart. Both previews stopped. |

Both later register snapshots show CPL 0, 64-bit code, zero CS base, active paging and long mode. RIP equals the reported guest physical address in each. Both CR3 values are identical numerically. These are guest-relative page table roots in separate address spaces. The equality alone says nothing about shared backing pages. The error stream did not tag each dump by guest, so the order of the two failures remains uncertain. The outcome rules out a requirement for a second Windows processor. It leaves concurrent firmware execution and interference between accelerated guests open.

The [session](../../media/desktop/session) checks Linux `6.8.0-163-generic` before announcing KVM readiness. [Module staging](../../media/guestwiz/stage-kvm.sh) pins Ubuntu `6.8.0-163.163` by digest and [runtime staging](../../media/guestwiz/stage.sh) checks inner QEMU 8.2.2. The decoding below uses upstream Linux 6.8 and QEMU 8.2.2. The exact Ubuntu patch set could not be independently retrieved. The six observed words match the upstream layout. Recheck that layout when changing kernels because the trailing debug words are outside the stable ABI. [Linux KVM userspace definitions](https://github.com/torvalds/linux/blob/v6.8/include/uapi/linux/kvm.h#L342-L370)

## Mixed acceleration and the first stability check

The four-CPU Windows guest reached **Windows 11 Setup, Select language settings** with KVM enabled. The two-CPU companion ran the OsWiz synthetic EFI test on TCG with its `max` CPU model. Both displays were visible at the same time in one 1920 × 1080 local window. The first captured Setup screen was about 108 seconds after launch, including the optical verification. Both inputs were read-only and there was no installation target.

At 136 seconds, Windows showed a blue stop screen. The EFI test was still visible. The reduced preview did not preserve a legible stop code. Both QEMU processes shut down cleanly on request. The display connection stayed up during the crash, so the connection status cannot establish guest health.

The [current GuestWiz policy](../../media/guestwiz/src/machine.rs) reserves KVM for Windows. The prior dual-KVM experiment and this control differ in companion acceleration, CPU model and timing. Reaching Setup is progress past the early fault. It does not establish stability or demonstrate macOS, GPU acceleration or a Windows desktop.

### Single-CPU Windows trial

Build `4bc26cd` kept the two-CPU synthetic Intel EFI guest on TCG,
the same input discs, six outer CPUs, KVM for Windows and the same
guest RAM. It reduced the Windows preview to one CPU and changed the
outer panel labels to describe video connectivity. The setting applies
to the generic EFI pair only. The first captured language screen was
at 109 seconds. Nine sampled 1920 × 1080 frames from then through
304 seconds matched exactly. No guest loss or reset was observed.
The OsWiz log drawer opened and Stop session ended both processes.

On a second cold boot of the same disc, Setup was partly drawn at
105 seconds. Nine full-screen samples matched the complete reference
from 127.656 through 309.187 seconds. Both guests stopped on request.
The prepared disks retained their sizes and modification times.

Both runs passed a static observation of at least three minutes after
Setup appeared. A stuck guest can produce the same image. We did not
send input to Windows, run an installation, or reproduce a complete
Mac boot. Repeat the cold starts before attributing the result to
CPU count. A subsequent diagnostic change handles explicit QMP panic
events and was not in this image.

## Decode the six words

Internal suberror 1 is an x86 emulation failure. The first word contains flags. With the instruction flag clear, the five architecture-specific words immediately follow. With the flag set, two additional words containing the size and instruction bytes precede those five. [KVM constants](https://github.com/torvalds/linux/blob/v6.8/include/uapi/linux/kvm.h#L216-L225), [x86 record construction](https://github.com/torvalds/linux/blob/v6.8/arch/x86/kvm/x86.c#L8658-L8715), [SVM field order](https://github.com/torvalds/linux/blob/v6.8/arch/x86/kvm/svm/svm.c#L3473-L3489)

| Word | Value | Meaning for this record |
| --- | --- | --- |
| 0 | `0` | KVM included no instruction bytes. |
| 1 | `0x400` | SVM exit reason [nested page fault](https://github.com/torvalds/linux/blob/v6.8/arch/x86/include/uapi/asm/svm.h). |
| 2 | `0x100000014` | EXITINFO1 has bits 32, 4 and 2 set. The fault concerns the final guest physical access, an instruction fetch with the nested user bit set. Present, write, reserved and guest page-table walk bits are clear. [Fault bit definitions](https://github.com/torvalds/linux/blob/v6.8/arch/x86/include/asm/kvm_host.h#L258-L280) |
| 3 | `0xa0000` then `0xb0000` | EXITINFO2 holds the [faulting guest physical address](https://github.com/torvalds/linux/blob/v6.8/arch/x86/kvm/svm/svm.c#L2051-L2073). |
| 4 | `0` | No valid exit interrupt information. |
| 5 | `0` | No associated interrupt error code. This field carries no CPU index. |

The nested user bit alone cannot establish Windows user mode. Check the actual code segment and execution mode. The physical address can also differ from the instruction pointer because of segmentation, paging or an instruction crossing a page boundary. KVM translates the fetch address and reads a guest page. A failed page read can return an emulation I/O request. [Linux fetch path](https://github.com/torvalds/linux/blob/v6.8/arch/x86/kvm/x86.c#L7542-L7568), [emulation failure handling](https://github.com/torvalds/linux/blob/v6.8/arch/x86/kvm/x86.c#L8730-L8757)

QEMU registers a 128 KiB I/O region starting at `0xa0000` for standard VGA. An attempted instruction fetch there is consistent with KVM finding no ordinary RAM to fetch from. A normal display write would have a different access type. The active memory map still needs checking. QEMU prints its own code window using debug reads around CS base plus the instruction pointer. A zero-filled window cannot establish the executed opcode, erased boot media or a defective graphics driver. [VGA mapping](https://github.com/qemu/qemu/blob/v8.2.2/hw/display/vga.c#L2297-L2325), [QEMU error reporting](https://github.com/qemu/qemu/blob/v8.2.2/accel/kvm/kvm-all.c#L2639-L2663), [x86 dump implementation](https://github.com/qemu/qemu/blob/v8.2.2/target/i386/cpu-dump.c#L549-L567)

## Evidence to collect before teardown

1. Keep the existing QMP status check. Record the first abnormal state and elapsed time per guest. If the monitor is still responsive, collect `query-cpus-fast` and use the existing private QMP connection for diagnostic `human-monitor-command` requests with `info registers` per CPU index and `info mtree` once. Bound requests and preserve the original error if a query times out. Keep only the CPU index, CS base and mode, RIP or EIP, paging state, and the mapping covering the fault locally. Preserve the guest label when collecting each register summary. [QMP CPU mapping](https://github.com/qemu/qemu/blob/v8.2.2/qapi/machine.json#L99-L136), [diagnostic monitor interface](https://github.com/qemu/qemu/blob/v8.2.2/qapi/misc.json#L203-L241)
2. If available in a private diagnostic Linux build, correlate both sets of vCPU thread IDs with a bounded `kvm_exit` trace filtered to exit reason 1024 and the VGA range `0xa0000–0xbffff`. Match the fault bits and time to the terminal failure. A routine page fault can resolve successfully. Record the matching Linux CPU, vCPU ID and RIP. Both processes can have a CPU zero. If a secondary CPU is implicated, correlate its preceding INIT and startup interrupts with the fault. [KVM exit fields](https://github.com/torvalds/linux/blob/v6.8/arch/x86/kvm/trace.h#L294-L333), [APIC events](https://github.com/torvalds/linux/blob/v6.8/arch/x86/kvm/trace.h#L514-L562)
3. Distinguish firmware startup from later boot using the last verified milestone. EDK II uses a temporary wakeup buffer and sends startup interrupts to additional processors. A secondary CPU failing near the buffer immediately after startup would support a firmware timing hypothesis. A failure on the bootstrap CPU with one processor rules out a required secondary processor. The EDK II source illustrates the mechanism and does not fingerprint the staged firmware. [EDK II processor startup](https://github.com/tianocore/edk2/blob/edk2-stable202402/UefiCpuPkg/Library/MpInitLib/MpLib.c#L1099-L1218), [startup interrupts](https://github.com/tianocore/edk2/blob/edk2-stable202402/UefiCpuPkg/Library/MpInitLib/MpLib.c#L1309-L1322)

## What would implicate Hyper-V translation handling

Linux SVM allocates address space identifiers (ASIDs) per logical CPU, refreshes them on migration and flushes on generation rollover. Two Linux CPUs can legitimately use the same numeric identifier. A more recent [upstream ASID collision fix](https://github.com/torvalds/linux/commit/25f744ffa0c8e799e06250ce2e618367b166b0d4) concerns CPU offline and online cycles. Neither trial supplied evidence of that trigger. [Allocation](https://github.com/torvalds/linux/blob/v6.8/arch/x86/kvm/svm/svm.c#L1980-L1994), [migration handling](https://github.com/torvalds/linux/blob/v6.8/arch/x86/kvm/svm/svm.c#L3534-L3557)

Hyper-V can cache nested guest physical translations separately from virtual translations. With enlightened nested page table (NPT) handling active, flushing an ASID leaves NPT-derived translations intact. Linux then needs a hypercall to flush the guest physical mapping. Check the Linux kernel startup message for enlightened NPT TLB flush enablement before attributing a failure to that path. WHPX providing SVM alone does not establish this capability. [Microsoft VMCB fields](https://learn.microsoft.com/en-us/virtualization/hyper-v-on-windows/tlfs/datatypes/hv_svm_enlightened_vmcb_fields), [Linux feature detection](https://github.com/torvalds/linux/blob/v6.8/arch/x86/kvm/svm/svm_onhyperv.h#L20-L60)

An [upstream boot failure caused by stale translations](https://github.com/torvalds/linux/commit/e5c972c1fadacc858b6a564d056f177275238040) establishes a precedent. The [Linux 6.8 flush path](https://github.com/torvalds/linux/blob/v6.8/arch/x86/kvm/svm/svm.c#L3887-L3941) already contains that correction. These observations cannot establish a recurrence.

## Next controls

Hold the outer CPU count, inner RAM, CPU model, firmware, fresh variable-store template, media, VGA, launch order and observation window constant unless the row changes one of them. Use three cold starts per condition as an initial reproducibility check. Report successes over attempts, time to the same visible Windows milestone, companion progress, QMP state and fault signature. Require both previews to remain running through a fixed dwell after the milestone. Count timeouts separately.

| Order | Change | What the result would tell us |
| --- | --- | --- |
| 1 | Keep four Windows CPUs on KVM and run the two Intel EFI CPUs on TCG. | This removes the second SVM workload. It also changes the companion CPU model to max and alters firmware timing. Success makes this a candidate workaround. It cannot identify an ASID bug. |
| 2 | Restore both KVM guests. Start both paused, pin each vCPU thread to its own Linux CPU before resuming, then start both together. Compare with the same paused start and unrestricted affinity. | A difference implicates placement, migration or timing. If disjoint placement succeeds, repeat with one CPU shared across guests and the other threads still fixed. Failure only on the shared CPU raises suspicion of context switching or contention. Persistence on disjoint CPUs weakens a requirement for Linux CPU sharing. WHPX can still schedule outer CPUs independently. |
| 3 | Under a failing placement, delay the second guest until the first is visibly past firmware. Keep the first running. Reverse launch order on a separate trial. | Success in both orders points toward overlapping initialization. A previously stable guest failing as the second starts makes simultaneous firmware startup unnecessary. Compare each guest alone if either still fails. |
| 4 | On a disposable Linux build only, repeat the failing overlap with KVM AMD `npt=0` and unchanged `nested=0`. Confirm both guests still use KVM. | Shadow paging changes the expected exit type and cost. Compare boot milestones and RIP, since absence of an NPF is expected. Success increases interest in nested translation handling. The same bad control flow with shadow paging weakens an NPT-only explanation. [Separate SVM parameters](https://github.com/torvalds/linux/blob/v6.8/arch/x86/kvm/svm/svm.c#L190-L204) |

For a stronger outer-layer control, repeat the same inner configuration on an existing native Linux KVM lab host if available. Hardware differences still limit attribution. Avoid changing VGA, writable media, firmware and CPU features together. Leave `nested=0` in Linux alone. It controls whether KVM exposes SVM to its own guests, while this experiment needs Linux itself to receive virtualization support from the outer layer. [Linux SVM feature exposure](https://github.com/torvalds/linux/blob/v6.8/arch/x86/kvm/svm/svm.c#L5085-L5097)

The first control reached Windows Setup with the synthetic EFI payload
and later showed a stop screen. The other placement, sequencing and
paging tests remain proposals.
