# A live Windows Setup control alongside Sierra

**One paired boot passed a late pointer test.** Three minutes after
the Windows 11 language dialog appeared, the Next button responded to
hover and returned to its neutral appearance when the pointer moved
away. The test sent no click or text. The installer stayed on the
same page. Sierra was still showing startup text.

This was a private diagnostic variant of the [compact preview](../../media/COMPACT-PREVIEW.md)
on the code at `a0d25d8`. That preview was view-only. A later
[paired build](paired-input-and-sierra.md) adds explicit Windows controls
and verifies click and keyboard delivery separately.
No screen references, guest images or diagnostic media are included.

## What ran

One 1920 × 1080 Q35 machine on the Windows host used WHPX, six virtual
CPUs and 7.5 GiB RAM. KernelWiz started Linux. Linux mapped the
ShellWiz desktop and taskbar, checked both installers, and started two
independent QEMU processes. Tiny11 used one KVM CPU and 2 GiB. The
Sierra image used two emulated Penryn CPUs and 2 GiB. Both guests had
read-only optical media, fresh firmware variables, no network and no
installation disk. The diagnostic added an emulated xHCI USB tablet to
Windows only.

| Time after launch | Observation |
| --- | --- |
| 21 s | The host opened one VM after checking the logical DVD. |
| 39 s | The desktop and a 1920 × 1080 SDL window were ready. |
| 88 s | The first frame from each guest reached SetupWiz. |
| About 135 s | The Windows frame matched the full language-page reference. |
| About 315 s | After 180 s at that page, GuestWiz sent a pointer position over Next. |
| About 318 s | Three consecutive native captures matched the highlighted button. GuestWiz moved the pointer away. |
| About 321 s | Three consecutive captures matched the original page again. |
| 339 s | Both guest processes and the host VM had exited with status zero on request. |

## How to distinguish a repaint from a moving cursor

1. On a headless, diskless reference boot of the same Tiny11 DVD and
   firmware, confirm the language dialog at the native 1280 × 800
   resolution. Capture the page, the hover state and the page after
   moving away. Keep these private. A difference confined to a cursor
   provides no evidence that the application processed the motion.
2. In a separate diagnostic build, inspect each successful P6 capture
   in [GuestWiz](../../media/guestwiz/src/machine.rs) before duplicate
   suppression. Compare the full RGB image with the qualified reference,
   ignoring only the two small cursor rectangles. Leave enough of
   the button visible to verify both its left and right sides. Skip
   unfamiliar resolutions, pages and styles. Reset the dwell timer if
   the reference changes.
3. With the verified page stable for 180 seconds, send an absolute
   position inside the button using the Windows guest's private
   [QMP input command](https://github.com/qemu/qemu/blob/v8.2.2/qapi/ui.json).
   In this test the coordinates were (900, 635). Compare the next
   captures against the highlighted reference. Only after three
   matches send (625, 436) over blank space. Require three neutral
   matches. Stop on timeout. No input protocol is added to SetupWiz.
4. Check the outer display independently. The scaled Windows pane
   changed by 220 pixels around the button. After restoration,
   30 changed pixels remained in the pointer region on the blank
   background. The button area matched its initial appearance.

Windows documents [pointer movement](https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-mousemove)
and [button hot-state changes](https://learn.microsoft.com/en-us/windows/win32/controls/bcn-hotitemchange).
The color transition outside the cursor masks supports a live Windows UI
and a working return path to SetupWiz at that instant. It cannot prove
keyboard focus, button activation, installation success or sustained
stability. A layout mismatch is inconclusive.

## Controls and unresolved failures

In separate WHPX tests, Tab did not produce the expected visible focus
change. This held with several key timings, the SetupWiz event format,
a USB keyboard and a 4 GiB run. F4 did not visibly open a list.
[Dialog key handling](https://learn.microsoft.com/en-us/windows/win32/dlgbox/dlgbox-programming-considerations)
and [focus cue visibility](https://learn.microsoft.com/en-us/windows/win32/menurc/wm-changeuistate)
are separate from pointer hover. No keyboard acceptance claim follows.

The host reported a failed write to register `0x2095` with status
`0xc0350005` during both unsuccessful keyboard trials and a successful
standalone pointer test. Microsoft's [register definitions](https://github.com/microsoft/win32metadata/blob/main/generation/WinSDK/RecompiledIdlHeaders/um/WinHvPlatformDefs.h#L188)
identify the timestamp counter deadline. The [status header](https://github.com/microsoft/win32metadata/blob/main/generation/WinSDK/RecompiledIdlHeaders/shared/ntstatus.h#L21798-L21804)
identifies an invalid hypervisor parameter. [QEMU's WHPX reset path](https://github.com/qemu/qemu/blob/88504569ca0b866453260fbc01f7990bbbf40b47/target/i386/whpx/whpx-all.c#L501-L514)
attempts to clear the deadline. The warning alone cannot explain the
different outcomes.

Other paired trials had a Windows blue screen with four KVM CPUs and an
early Windows QEMU process exit with signal 11 on one CPU. The latter is
a Linux process failure. Its cause is still unknown. See the [earlier CPU
experiments](nested-kvm-fault.md) and [Sierra boot limits](darwin-boot-diagnostics.md).
Repeat the test across cold starts before treating the profile as stable.
