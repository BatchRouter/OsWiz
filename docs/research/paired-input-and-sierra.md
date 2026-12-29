# Windows input and Sierra startup on one OsWiz desktop

Two cold starts of the updated [compact preview](../../media/COMPACT-PREVIEW.md)
passed the same reversible control test. One used the ordinary Sierra
loader. The other used the diagnostic build. Each boot used one host
WHPX machine at 1920 × 1080. KernelWiz transferred control to Linux.
ShellWiz and SetupWiz ran there alongside two QEMU children. Windows
used one KVM CPU and Sierra used two software-emulated Penryn CPUs.
Both guests had 2 GiB of RAM, fresh firmware variables, no network and
no writable installation disk.

## What counted as a response

1. Open **Windows controls** once the first Windows 11 language dialog appears.
2. Click the time and currency dropdown. Capture its expanded state.
3. Use Escape to dismiss it, F4 to open it and Escape to dismiss it again.
4. Press F12 to return to both displays. Check that the selected value
   stayed unchanged. **Stop session** returns to ShellWiz.

On the ordinary run, 84,975 pixels changed inside the 353 × 528 list
region. The mouse-open and keyboard-open captures were identical there,
as were the two dismissed captures. An earlier build delivered hover
and keyboard events but its click left the list closed. QEMU's
[input dispatcher](https://github.com/qemu/qemu/blob/master/ui/input.c#L145-L214)
synchronizes after the batch. The [tablet implementation](https://github.com/qemu/qemu/blob/master/hw/input/hid.c#L115-L203)
updates button state before that synchronization. Sending press and release
in separate requests fixed the observed click. Neither run went past
the language dialog. These trials say little about sustained frame rate,
typing into other applications or game compatibility.

## Isolating the Sierra serial output

Four separate Windows-hosted diskless trials used the same pinned Sierra
Base System, firmware and CPU model. Each boot used a small OsWiz EFI disc
and the original read-only partitioned recovery volume as a second drive.
Only the launch options in the OsWiz loader changed. Times are seconds
to first observation from QMP monitoring. A dash means no matching serial
report within the interval. Each configuration ran once.

| Loader options | EFI exit callback | Darwin banner | VM pages | Base System | launchd | Observed for |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `-v debug=0x100` | 9.64 | — | — | — | — | 45.0 |
| `-v debug=0x108` | 9.61 | 9.61 | — | — | — | 45.2 |
| `-v debug=0x108 serial=1` | 9.92 | 9.92 | 10.17 | 19.77 | 20.78 | 24.8 |
| `debug=0x108 serial=1` | 10.16 | 10.16 | 10.41 | 20.00 | 20.75 | 24.8 |

This agrees with Apple's Sierra [kernel debug flags](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/osfmk/kern/debug.h#L307-L316)
and [x86 serial initialization](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/osfmk/i386/i386_init.c#L425-L445).
The standalone experiment also matched the
[page initialization report](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/osfmk/vm/vm_resident.c#L824-L835)
without keeping the numbers. No read filled an 8 KiB chunk. All four
QEMU processes exited cleanly. The timestamps measure observation,
including polling delay. They do not measure a speed advantage.

## Paired diagnostic result

The temporary optical layout used 9,063,427 bytes in addition to the
existing media. GuestWiz reported EFI, Darwin 16, Base System mount
and launchd in the SetupWiz drawer. The Sierra view stayed on early
kernel text while later messages arrived on the serial channel. The
Windows dropdown responded during this session. Both guest processes
and the outer VM exited with status zero.

Sierra has reached user space. There was no interactive Recovery window,
desktop login, installed system or Mac application handoff in this test.
The [longer graphics trials](darwin-boot-diagnostics.md) still apply.
The next visual acceptance check requires a responsive Recovery control.
Never infer it from a serial string, cursor or screen connection alone.
