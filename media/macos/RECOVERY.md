# Boot the Intel Sierra restore environment

This is a diskless experiment for an older x86-64 image. It boots Apple's
original loader and Darwin kernel. The optional console build reaches
an interactive single-user shell on the read-only Base System. A long
diagnostic reached a spinning cursor over the verbose log. There is no
confirmed graphical Recovery session, usable Mac desktop, persistent
installation or Mac app handoff.
For the separate Apple silicon IPSW path see [Mac host](README.md).

## Check the recovery shell

Build the Rust loader below with `--features recovery-console` alone.
This selects `boot.efi -v -s debug=0x100` and keeps the local console.
Use the [installer pair instructions](../COMPACT-PREVIEW.md#optional-sierra-recovery-shell).
The serial diagnostics build redirects console traffic and is mutually
exclusive with this mode. Neither feature changes the original Apple
partition or the default loader.

In the diskless test, the standalone and paired Sierra guests each
answered `sw_vers` with Mac OS X 10.12.6, build 16G29. In the paired
session the operator switched to Windows Setup, opened and dismissed
its quit prompt, then returned to the same Sierra shell and ran
`echo oswiz`. Both guests stopped cleanly. The screen response verified
keyboard delivery beyond the firmware handoff. The single-user session
does not test WindowServer, graphics acceleration or an installed system.

## Observe boot milestones on Windows

For a standalone diskless Sierra preview from the source checkout, use
the same verified private image, firmware and digests as the
[Intel preview](INTEL.md). In PowerShell from the repository root, run

```powershell
python -B media/windows/intel_preview.py --iso $output --iso-sha256 $combinedPin `
    --dvd-sha256 $dvdPin --intel-sha256 $efiPin --ovmf $firmware --sierra-milestones
```

The switch requires the verified nested Sierra recovery volume. It cannot
be combined with `--with-windows` or `--linux-guests`. Without it, the
standalone guest serial port stays disabled.

The observer reads a [1 MiB QEMU memory buffer](https://www.qemu.org/docs/master/system/invocation.html)
using [binary-safe QMP reads](https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html#command-ringbuf-read).
It prints each fixed label once with elapsed seconds since monitoring began.
It saves no serial file. The times indicate when the host observed a
message. Missing markers are inconclusive because the buffer may wrap,
the guest may stop or the loader may have serial diagnostics disabled.

The [ordinary loader](recovery-loader/src/main.rs) writes an
`efi_exit_event` marker from its ExitBootServices callback. This is a
firmware milestone only. The switch leaves boot arguments unchanged.
In a 100-second headless Windows test with the pinned Sierra volume,
the standalone TCG guest and live observer reported this event at
9.8 seconds. No other tracked marker appeared. The QEMU process
exited cleanly. The graphical viewer was outside this test.

The earlier diagnostic profile described below can also emit `darwin_16`,
`base_system_mount`, `launchd`, `display_client` and independent
`dsmos_wait` and `dsmos_arrival` observations. These are string matches.
Confirm interactive Recovery separately by inspecting the guest controls.
For an existing private serial file, the [offline checker](recovery_trace.py)
still reports marker order and DSMOS counts.

## Optional serial diagnostics

For the Sierra test fixture, add `--features serial-diagnostics` to
the loader build command below. Use a separate tools folder and compute
its own loader digest. This keeps `-v`, enables early kernel diagnostics
and selects the serial console. The screen may stay on early kernel text.
Use [the compact preview option](../COMPACT-PREVIEW.md#optional-sierra-startup-log)
to try the loader without changing the saved image. The default loader
retains its original options.

The [comparison](../../docs/research/paired-input-and-sierra.md) reached
launchd in both standalone and paired diagnostics. This is a startup
milestone. A graphical Recovery session remains unconfirmed.

## What the graphics trace established

A 490-second diagnostic used the same two read-only optical devices, two
emulated Penryn CPUs, 2 GiB of RAM, standard VGA, a USB keyboard and a tablet.
The second DVD must expose the partitioned recovery volume. A control run
that attached the inner HFS+ bytes directly stalled waiting for the root device.

For the diagnostic runs only, the local loader passed
`boot.efi -v debug=0x108 io=0xd serial=3` and QEMU captured serial output
in a private file. The normal kit keeps its on-screen text. Keep raw logs
private because they can include identifiers.

- Sierra mounted the recovery partition and started system services.
  The trace recorded registration of `IONDRVFramebuffer` and
  `IODisplayWrangler`. Other user clients attached, but the log contained
  no `IOFramebufferUserClient::attach` or `IOFramebufferSharedUserClient::attach`.
- The trace again reported a 240-second wait for `AppleACPICPU`. Neither
  that warning nor the launchd notices identify the reason the GUI is absent.
- A 590-second run with one virtual CPU mounted the same root and also
  reported the 240-second timeout. At about 570 seconds the trace showed
  `IOFramebufferUserClient::attach(.Display_boot)` and IOSurface clients.
  An arrow and then a spinning wait cursor appeared over the text. The
  last serial message was `Waiting for DSMOS...`. The first run ended
  earlier, so this does not establish that the CPU count caused the change.
- An 825-second two-CPU run reproduced the same transition. The display client
  attached around 560 seconds, followed by the wait cursor and the same
  serial message. The cursor was still spinning over boot text at the
  end. No Recovery controls appeared. The last serial message alone
  cannot identify the cause. Check the actual screen for interactive controls.
- Adding `-x` to this diagnostic triggered Safe Mode. The Apple loader
  reported a memory allocation failure while loading the kernel cache. This
  happened earlier than the normal boot, before graphical startup.

### Input after framebuffer attachment

Two further diskless tests used the same two optical devices, two
emulated Penryn CPUs and 2 GiB of RAM. These tests captured the inner
1280 × 800 display directly. The outer OsWiz desktop uses 1920 × 1080.

1. In a 615-second run the cursor spun in the top-left corner. Two
   absolute movements did not move it. QEMU still reported the PS/2
   mouse as current, leaving the choice of input device in doubt.
2. In a 636-second run, at 600 seconds, the harness selected the USB
   tablet with [mouse_set](https://www.qemu.org/docs/master/system/monitor.html)
   and checked [query-mice](https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html#command-query-mice).
   QEMU reported the absolute tablet as current before movement and
   after both requests. The targets were (320, 266) and (960, 533).
   All pixel changes stayed within the top-left 21 × 22 pixels. The
   serial log and recovery DVD read counter remained unchanged through
   the last capture. No Recovery controls appeared.

3. A 624-second run used an ICH9 UHCI controller and USB 1 keyboard and
   tablet. Darwin registered the UHCI driver, QEMU USB tablet and HID
   event driver. A local trace of just the emulated tablet showed both
   synthetic movement reports. The first target produced no visible
   movement. Five seconds after the second request, the spinning cursor
   was at (960, 533). Successive captures changed only in a 22 × 20 pixel
   area around that target. The last serial message remained
   `Waiting for DSMOS...`. The recovery DVD read counter did not advance
   during the input test. No buttons, menus or installer appeared.

The third test confirms limited pointer movement in a standalone,
diskless VM. It does not establish keyboard input or a functioning
Recovery UI. GuestWiz now uses the same emulated devices for the Sierra
profiles. The paired controls send virtual input only to the selected
guest. No host USB devices are passed through. To reproduce the hardware
configuration with QEMU, add these arguments to the Sierra guest only.

```text
-device ich9-usb-uhci1,id=uhci,addr=1d.0
-device usb-kbd,bus=uhci.0,usb_version=1
-device usb-tablet,bus=uhci.0,usb_version=1
```

The [XNU trace flags](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/iokit/IOKit/IOKitDebug.h)
and [IOService attachment logging](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/iokit/Kernel/IOService.cpp)
explain what the trace records. The [Sierra framebuffer implementation](https://github.com/apple-oss-distributions/IOGraphics/blob/IOGraphics-515.3/IOGraphicsFamily/IOFramebuffer.cpp)
creates its server client after a successful framebuffer open. Registration
alone does not establish that the server connected. A missing log line cannot
distinguish a missing request from a failed open.

## Use the original DMG in the media builder

On a Windows preview kit with the Sierra tools configured, open **Create
OsWiz ISO**. Select the regular Tiny11 DVD and matching builder report.
Leave the standard Windows fields blank. Under **Mac IPSW, ISO or DMG**
select the original Sierra `InstallOS.dmg`. The picker supplies the single
supported digest. The file contents must match it. Select a new ISO on a
private local drive with at least 11 GiB free. Choose **Create ISO**,
then **Test in VM** and **Test both discs**. The Intel slot contains the
recovery environment only. The full installer package is never embedded.

The five preparation stages verify local tools, unpack the package, check
the recovery image and 46 chunks, verify HFS+, and build the optical
volume. Every extraction has a fixed input hash and fixed output names.
The job runs without mounting a filesystem, executing the guest installer
or needing administrator privileges. The temporary files live beside the
selected output in a private job directory and are removed on exit.
An interrupted process may leave a temporary directory after a crash.

For the equivalent command use PowerShell from the repository root.
Set the input and output variables to your own absolute paths. The two
tool variables are provisioned by the Windows kit as described below.

```powershell
$env:OSWIZ_NATIVE_PACK = '1'
$env:OSWIZ_OPTICAL_LAYOUT = 'python'
python -B media/builder.py --base-iso $base --base-sha256 $basePin `
    --tiny11-iso $dvd --tiny11-report $report --macos $sierraDmg `
    --require-all --vm-library $privateLibrary --output $output
```

The original DMG is recognized only for this pinned release. A different
Intel ISO still needs its own digest. An IPSW goes through the separate
Apple silicon workflow.

## Local results

| Test | Result |
| --- | --- |
| Bare read-only HFS+ on USB or optical media | UEFI opened the files. Darwin waited for its root device. |
| GPT using 2048-byte logical sectors on a second AHCI DVD | Darwin 16.7.0 found the partition, mounted OS X Base System and started launchd. |
| Rust loader with verbose console | The restore process made temporary RAM disks and started services. The standalone run stayed in text mode through 200 seconds. There were startup warnings including disk alignment errors. |
| Display and input diagnostics | A serial trace registered IONDRVFramebuffer on virtual VGA. A separate 320-second run with virtual USB keyboard and tablet remained in text mode and reported a 240-second AppleACPICPU busy timeout. |
| Combined private ISO | The two live SetupWiz panels showed the Tiny11 language picker and Intel restore boot messages. The progress bar checks display connectivity. |
| Compiled loader and tests in CI | Only code and synthetic data are eligible for hosted checks. All guest boot evidence stays local. |

The Windows host starts three separate QEMU processes. KernelWiz hands
control to Linux in the desktop VM. Linux runs ShellWiz and SetupWiz. The
desktop and Windows DVD use WHPX. Only the Sierra test uses CPU emulation
with QEMU TCG, two Penryn vCPUs and 2 GiB RAM. It has no network or install
target. Its optical drives expose the Intel ISO and a second read-only
range entirely inside that ISO. The same bytes back both views.

The [Rust UEFI application](recovery-loader/src/main.rs) needs QEMU TCG.
It loads OpenHfsPlus, publishes a clock and console interfaces, selects
a unique read-only volume of the tested size and invokes the original
`System/Library/CoreServices/boot.efi`. OVMF and per-run UEFI variables
come from the local preview kit. The guest files are unchanged.

The [IOService wait code](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/iokit/Kernel/IOService.cpp#L3537-L3621)
reports a service that is still busy. The timeout alone does not establish
why graphical Recovery has yet to appear.

The [XNU clock code](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/osfmk/i386/tsc.c)
and [QEMU's TCG CPU model](https://github.com/qemu/qemu/blob/master/target/i386/tcg/system/misc_helper.c)
informed the fixture's bus clock calculation. The divisor is specific to
the tested model. The [IOKit root selection code](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/iokit/bsddev/IOKitBSDInit.cpp)
explains why passing firmware file access alone was insufficient.
The test used QEMU 11.2.0 on Windows. The CPUID guard prevents accidental
use of the loader on other platforms. It cannot authenticate a VM.

## Provision the local tools once

Use media you have permission to run on eligible hardware. Check the
[terms for your release](https://www.apple.com/legal/sla/). Keep all inputs,
generated discs, reports, screenshots and logs outside the source tree
and out of public releases. The builder never downloads an OS.

1. The tested source was the Sierra download from
   [Apple's installer page](https://support.apple.com/en-us/102662), build
   16G29. Check `InstallOS.dmg` against the table below before extraction.
   Different versions require separate review.
2. Put copies of `7z.exe` and `7z.dll` from trusted 7-Zip 26.06 x64
   in an empty private tools folder. The exact executable and DLL pins
   are in [sierra.py](sierra.py). The extractor runs from a fresh private
   directory with only the verified tool files and job inputs.
3. Extract only `X64/EFI/OC/Drivers/OpenHfsPlus.efi` from the
   [OpenCore 1.0.8 RELEASE archive](https://github.com/acidanthera/OpenCorePkg/releases/tag/1.0.8).
   Put the driver in the tools folder. No OpenCore installation, guest
   patch or custom machine identity is needed.
4. Build the loader as described below and copy it to the same folder.
   Use regular files without links. Configure the launcher with the absolute
   path of the folder and the SHA-256 of your trusted loader build.

| Local file | SHA-256 observed |
| --- | --- |
| InstallOS.dmg | `c793c9aae9b59302b4b01a52aad387d7e4873cf00c48352afc1ffcc826cb0208` |
| BaseSystem.dmg | `af3bb4ea49ffb330a66bbce511c530afc0df20e490387f08c42b62845a9f729d` |
| BaseSystem.chunklist | `6f79d40cecd8015075840a9c34ea24aa5d7d553ef46736931615f728240e1a68` |
| 4.hfs | `0de493d02f7d3310deb5f6f414aca96f4ae03f7004fad1c7f8e1c1abc946cbf7` |
| OpenHfsPlus.efi | `ebc5d139ecfae078dcd618e72e7b2e229de5d60cca3d5edfef995e2f43b7ed31` |

The 46 chunk digests matched during local extraction. These measurements
check byte identity only. They do not prove a publisher signature.
The builder enforces the HFS+ and driver pins, a caller-supplied loader pin
and the exact digest of the final read-only GPT volume.

## Build the Rust loader

From the repository root in PowerShell, set `$stage` and `$tools` to the
absolute paths of the private staging and tools directories respectively.
Install Python with pycdlib (tested
with Python 3.12 and pycdlib 1.22.0) and Rust with the UEFI target.

```powershell
rustup target add x86_64-unknown-uefi
$manifest = 'media/macos/recovery-loader/Cargo.toml'
cargo build --locked --release --target x86_64-unknown-uefi --manifest-path $manifest --target-dir "$stage/target"
if ($LASTEXITCODE) { throw 'UEFI build failed' }
$loader = "$stage/target/x86_64-unknown-uefi/release/recovery.efi"
$pin = (Get-FileHash -Algorithm SHA256 -LiteralPath $loader).Hash
Copy-Item -LiteralPath $loader -Destination $tools
$env:OSWIZ_SIERRA_TOOLS = $tools
$env:OSWIZ_RECOVERY_SHA256 = $pin
```

## Optional manual recovery disc

For testing an individual component, extract `InstallOS.pkg` from
`InstallOS.dmg` and `InstallESD.dmg` from the package in a private staging
directory. Extract `BaseSystem.dmg` and `BaseSystem.chunklist` from the OS X
Install ESD volume. Use the DMG handler to extract `4.hfs` from
`BaseSystem.dmg`. Compare the hashes above. Keep the driver in the
tools folder. Then run the disc builder from the repository root.

```powershell
Push-Location media
try {
    python -B -m macos.recovery_iso --base "$stage/4.hfs" `
        --driver "$tools/OpenHfsPlus.efi" --loader $loader `
        --loader-sha256 $pin --output "$stage/Recovery.iso"
    if ($LASTEXITCODE) { throw 'Recovery ISO build failed' }
} finally {
    Pop-Location
}
```

Pass the resulting `Recovery.iso` and the printed **ISO** digest to the
[combined builder](INTEL.md) with the verified Tiny11 disc and its report.
Choose **Test both discs** for the paired view or **Test Intel ISO** for
a larger read-only window. The desktop labels the second display **Intel EFI**.
The host validates the whole combined disc and the nested volume before
starting either guest. If the image is rebuilt, use the new printed pin.
Optical timestamps can change. Close the outer VM window to stop the test.
