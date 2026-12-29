# Sierra Recovery after the wait cursor

**Five captures show a wait and none show the arrival marker.** The
[prior experiment](../../media/macos/RECOVERY.md)
already demonstrated a mounted root, a framebuffer client and limited USB
pointer movement. It did not demonstrate interactive Recovery. This review
compares source code with nine existing private serial captures. No new
Sierra guest was run for this review.

Follow-up testing of the [live marker reader](../../media/macos/RECOVERY.md#observe-boot-milestones-on-windows)
detected the EFI exit callback on a real standalone Sierra boot. Its
ordinary loader does not enable full Darwin serial diagnostics. Keep
that test separate from the nine older diagnostic captures.

The [offline checker](../../media/macos/recovery_trace.py) found two
kernel cache errors, one capture with Darwin alone, one reaching the
mounted base system and launchd, and five reaching a framebuffer client
followed by a DSMOS wait. One of those five also includes UHCI and HID
attachment markers. The five waits were each seen once. No capture
included an arrival. These observations describe the recorded intervals
only. Repeated variants of the same experiment are not independent samples.

Run `python -B media/macos/recovery_trace.py <private-capture>` on a
local copy of a single run. The checker accepts up to 16 MiB and prints
only fixed marker names and two counts. It cannot identify a desktop,
the source of every message or whether the capture is complete.

## What the last message can tell us

Sierra [XNU's page request handler](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/osfmk/kern/page_decrypt.c#L34-L59)
prints a wait notice on the first request with no registered handler and
returns `KERN_ABORTED`. Registration emits a separate arrival notice.
The [protected pager](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/osfmk/vm/vm_apple_protect.c#L730-L770)
can then defer for 10 ms and allow the caller to retry a failed page fault.
Repeated requests can therefore be silent. This could explain an animated
cursor alongside a stalled application. Neither the requesting process
nor the reason for the missing registration appears in that notice.

Record first wait and first arrival independently, including arrival
without a wait. Mark incomplete captures as unknown. Arrival establishes
that registration was attempted. It says nothing about whether a particular
application finished launching. If a complete capture repeatedly ends with
wait alone, prioritize a comparison on a compatible, authorized Intel Mac
using original Apple Recovery. Stop at an unresolved platform dependency.
Do not modify protected components or introduce substitute credentials.

## Why keep Penryn

[QEMU's model definitions](https://github.com/qemu/qemu/blob/master/target/i386/cpu.c)
give Penryn family 6 model 23, SSSE3 and SSE4.1. Nehalem adds SSE4.2
and POPCNT. Neither profile advertises AVX by default. [Sierra XNU](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/osfmk/i386/cpuid.c)
recognizes both families. No reported invalid instruction ties the wait
cursor to a missing extension. The current evidence cannot establish the
requirements of every Recovery executable.

The [loader](../../media/macos/recovery-loader/src/clock.rs) divides a
50 ms TSC frequency estimate by four. [QEMU TCG](https://github.com/qemu/qemu/blob/master/target/i386/tcg/system/misc_helper.c)
reports a multiplier of four in the performance status register.
[XNU timing](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/osfmk/i386/tsc.c)
uses that register on Penryn. Its Nehalem path reads platform information
and flexible ratio registers instead. A CPU swap changes the clock calculation
as well as the instruction set. Before trying another family, use a synthetic
EFI probe to compare the guest CPUID feature bits, measured clock and
family-specific ratio on the actual emulator. Reject a zero or inconsistent
ratio. Upstream QEMU source alone cannot verify the installed binary.

## Separate display and input evidence

The [display adapter](../../media/macos/recovery-loader/src/display.rs)
can select the first GOP for console output and separately select a GOP with
a nonzero framebuffer for the linear display. Confirm that both resolve to
the same active surface before changing adapters. Record only equality,
dimensions, pixel format, stride and size validity. Recheck after a mode
change. [OpenCore's console GOP notes](https://github.com/acidanthera/OpenCorePkg/blob/master/Docs/Configuration.tex)
explain the console handle requirement. [OVMF's QEMU video driver](https://github.com/tianocore/edk2/blob/master/OvmfPkg/QemuVideoDxe/Gop.c)
describes the mode layout. Neither guarantees graphical user space.
[Sierra IOGraphics](https://github.com/apple-oss-distributions/IOGraphics/blob/IOGraphics-515.3/IOGraphicsFamily/IOFramebuffer.cpp)
opens the framebuffer before creating its server client. Once that client
attaches, compare the inner screen with the forwarded image at the same time.

[GuestWiz](../../media/guestwiz/src/machine.rs) and the
[Windows preview](../../media/windows/intel_preview.py) now both specify
ICH9 UHCI with a virtual USB 1 keyboard and tablet for Sierra. The
[command test](../../media/windows/test_intel_preview.py) checks the device
list. Guest input on the updated Windows path remains unverified.
The [common Windows machine](../../media/windows/whpx.py) disables serial
output by default. Scanning known markers requires an explicit option
on the standalone Sierra path. Public viewers stay read-only.

## Proposed checks in order

Keep Q35, fresh private OVMF variables, standard VGA, two Penryn TCG CPUs,
2 GiB and the two verified read-only AHCI discs fixed. Use an isolated
diagnostic harness only where authorized, with no network, host input,
writable guest disk or installation. Compare identical observation windows
of at least 825 seconds unless Recovery appears or a terminal failure occurs.
The earlier framebuffer attachment took about 560 seconds.

| Check | Single change | Decision |
| --- | --- | --- |
| Existing evidence | Summarize retained captures offline | Classify wait, arrival, framebuffer client and any later failure in time order. Skip a repeat if the evidence suffices. |
| Reference | Capture private serial output in the known UHCI setup | Confirm root, launchd, display client and registration milestones. Compare screen changes outside the moving cursor with optical read deltas. |
| Driver probing | Change only `io=0xd` to `io=0xf` | Adds probe logging to attach, start and register. Look for an attempted probe followed by failure. Some messages depend on build flags. Silence is inconclusive. |
| Display | Only if the surface differs or pixels are corrupt, select one other advertised linear GOP mode | Compare inner and forwarded frames. If the inner frame alone shows controls, investigate the viewer. If both show a clean cursor alone, stop changing video modes. |
| CPU | Only after a specific instruction fault, test the implicated instruction in a synthetic fixture | Verify actual feature exposure and clock behavior before considering a separate guest profile. |

The [IOKit flags](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/iokit/IOKit/IOKitDebug.h)
and [probe implementation](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/iokit/Kernel/IOService.cpp)
define the logging comparison. Use [QMP screen capture](https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html#command-screendump)
and [per-device block statistics](https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html#command-query-blockstats)
where available. A flat read counter can also mean cached data. Keep images,
raw logs and identifiers private. Publish only elapsed times and outcomes.

Count Recovery as interactive only after a visible control responds to a
harmless synthetic action such as opening and dismissing a menu in the
isolated test. That result would still leave desktop login, installation
and application handoff unverified.
