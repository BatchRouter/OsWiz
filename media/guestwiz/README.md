# GuestWiz inside OsWiz

This experimental Rust service runs in the RAM-only OsWiz desktop.
The optical test starts two installer
previews. The [app test](#run-an-existing-windows-preview-in-linux)
boots a temporary copy of a prepared Windows system and can add the
Sierra recovery console. The [RAM installation](#install-tiny11-in-memory)
starts from the Tiny11 DVD and a blank disk inside Linux. All three use
a single outer VM on the Windows host.

The [VM research notes](../../docs/research/README.md) cover nested CPU
faults, display performance and the difference between Intel EFI,
Sierra Recovery and an Apple silicon restore.

**Video connected** confirms that the preview received a frame. Windows
can display a stop screen while QEMU still reports a running VM. Watch
the actual guest display. If QEMU explicitly reports a terminal
[`GUEST_PANICKED` event](https://github.com/qemu/qemu/blob/v8.2.2/qapi/run-state.json#L417-L467),
GuestWiz records `OW_LINUX_GUEST_PANIC` with the guest role and the
fixed action `pause` or `poweroff`. The classifier discards the optional
crash payload. This leaves the guest CPU features unchanged. A missing
event cannot rule out a guest crash.

## Install Tiny11 in memory

This experimental profile requires the local VGA, AHCI, KVM and Windows
app overlays. See the [VM picker](../VM-LIBRARY.md#try-a-new-windows-installation-in-memory)
or run `python -B media/windows/fresh_apps.py --help` in the kit. Use
only trusted English Tiny11 index 1 and a validated Intel EFI disc.
Use Sierra recovery with older desktops. The Intel slot is not booted
during Windows deployment.
Keep the private DVD and the signed driver files out of source control.
This option deploys into a temporary VM with automatic Windows Audit Mode
sign-in. It never writes an installation to the laptop.

The outer WHPX VM has 16896 MiB of RAM, six virtual CPUs and no NIC.
The launcher verifies both full discs when a separate boot CD is needed,
the embedded Tiny11 image and the pinned tools. It creates a new random
marker, the matching [deployment CD](../windows/deploy_new.md) and a
FAT12 answer image for this launch only. All four virtio inputs are
read-only. There is no host Windows VM, writable drive or shared folder.

| Linux input | Serial | Purpose |
| --- | --- | --- |
| vda | ow-new-dvd0 or ow-new-dvd1 | 4096-byte marker and DVD selection |
| vdb | ow-win-tools | Windows app tools for first boot |
| vdc | ow-new-helper | Pinned WinPE helper, driver and setup profile |
| vdd | ow-new-usb | Setup answer image for a temporary USB overlay |

GuestWiz verifies the Tiny11 extent on the selected DVD and exposes
only that extent through loop0. It exclusively creates a sparse 64 GiB
file in a dedicated 11 GiB tmpfs. The guest sees its full logical size.
If allocated blocks exceed the memory limit, setup can fail. The single-vCPU
KVM deployment guest uses 3 GiB, the Tiny11 and helper DVDs, the answer
USB and one new disk. WinPE checks the marker again before partitioning.
GuestWiz accepts only the eight ordered acknowledgements from the
deployment port, normal QEMU exit and a GPT header. The app guest then
boots with 4 GiB, the new disk and the tools CD. The installer, answer
USB and deployment port are absent. WinPE runs as UID 1103. Only after
the helper finishes, the VM exits and the GPT check passes does the new
disk change ownership to the app VM's UID 1101. Closing the window
releases the RAM disk.

The KVM setup VM releases its memory before the 4 GiB app VM starts.
The software setup diagnostic keeps its 4 GiB allocation. At each disk
sample and after Windows Setup exits, `OW_LINUX_RAM_MIB` reports the
allocated tmpfs disk blocks and the Linux guest's available memory.
The host has its own separate memory budget. The cumulative writes in
`OW_LINUX_DEPLOY_IO` include blocks that have since been replaced.

Rebuild GuestWiz and add `--linux-setup-bios /path/to/bios-256k.bin`
to the desktop build with `--app-overlay`, `--linux-display`,
`--linux-guests`, `--linux-kvm` and `--linux-ata`. Supply the trusted
SeaBIOS ROM from the local QEMU distribution. The builder checks its
size and SHA-256 against `SETUP_BIOS_SHA256` in [direct.py](../direct.py)
before it marks the new desktop as `tiny11-ram-v2`. Do not add a ROM
or private guest media to this repository.

Only WinPE uses SeaBIOS. WinPE starts from the default BIOS entry on
the DVD and runs [BCDBoot](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/bcdboot-command-line-options-techref-di?view=windows-11)
with `/s S: /f UEFI` after applying the image. The helper checks for
the fallback loader and BCD. The installed Windows guest boots with
OVMF and its own copy of the variable store. The diskless installer
previews and prepared app VM keep their original firmware.

For a diagnostic build, add `--features software-setup` to the GuestWiz
test and release build commands. This uses QEMU TCG for WinPE only and
extends the installation deadlines. Linux still requires KVM to start
the installed Windows apps. Check the two `accel=` markers separately.
Do not treat a successful software setup as evidence of accelerated setup.

On the WHPX test machine, the diskless control reached Windows Setup.
One earlier UEFI KVM deployment reported suberror 1 (instruction emulation
failure) and QEMU returned `internal-error` before the first disk write.
Other runs timed out on a control request or remained in the running
state with no write progress. The software setup test read the answer
USB and helper disc without reaching the first checkpoint in ten minutes.
With SeaBIOS, a four-vCPU test reached image application and wrote
over 430 MiB before the deployment channel closed unexpectedly. A zero
QEMU exit status alone is insufficient. Check for a shutdown reason
in `OW_LINUX_DEPLOY_INTERRUPTED` if the progress stream closes early.
A single-vCPU run reached the same checkpoint and wrote 2.59 GiB to
the temporary disk before the lab's host RAM guard stopped the test.
The byte counter includes repeated writes and cannot predict completion.

A subsequent run used 15872 MiB for the outer VM and left **Session log**
closed. It completed all eight steps in about 10 minutes, exited WinPE
cleanly, passed the GPT check, and booted the new disk with OVMF and
KVM. The Windows launcher connected and displayed the queued Notepad
window in ShellWiz after about 14 minutes from launch. The viewer then
received a caret update, but typing did not appear and a second app
did not open. Windows still shut down cleanly on request and GuestWiz
released the RAM disk. This test does not identify the cause of the
stall. Leave fresh deployment experimental. The prepared-disk preview
accepted keyboard input alongside FileWiz and Sierra recovery.

A repeat run at 15872 MiB started with 20808 MiB available on the host.
The host fell below the lab's 2000 MiB reserve after 509 seconds, while
WinPE was applying the image at step 3. The harness ended only the test
VM. No first sign-in was reached in that run. The available memory at
launch is not a guarantee of headroom throughout deployment.

A smaller 14336 MiB trial started with 18358 MiB available. The same
guard stopped it after 589 seconds, also at step 3. No Windows apps
started. This run cannot validate the new provider at first sign-in.
Keep the original tools CD with each prepared disk. Use a fresh
temporary deployment to test a different provider.

A diagnostic with 13312 MiB for Linux and 3072 MiB for WinPE reached
step 3. Windows had issued 3769961472 bytes of writes and the disk
occupied 2173 MiB. The host reserve tripped while other tests were
starting, before the next checkpoint. This does not establish a lower
minimum for the launcher or a successful deployment with 3 GiB.

During deployment and the first Windows startup on that RAM disk, GuestWiz polls
[`query-status`](https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html#command-QMP-query-status)
every three seconds while the control channel responds. Prepared disk
previews check CPU execution with each 30-second startup sample. A stopped CPU
can leave a responsive monitor and a static frame. Check for
`OW_LINUX_EXECUTION_STOPPED`, then `OW_LINUX_RAM_RELEASED` on a RAM
installation. The panel reports the failure and ShellWiz remains usable.
Once the helper sends READY, normal shutdown and disk verification take
over. The separate deployment deadlines still cover running guests
that never reach the next checkpoint. The app session reports
`OW_LINUX_APP_LINK_TIMEOUT` if the Windows app service has not connected
within 30 minutes after boot.

After connection, GuestWiz tracks one request at a time. If 20 seconds
pass without a full reply, `OW_LINUX_APP_WAIT true` tells SetupWiz to
show the delay and suspend new launches from its panel. A reply clears
the warning with `OW_LINUX_APP_WAIT false`. An idle app has no deadline.
The warning does not discard the guest or retry the pending operation.
The log records no input text or pointer coordinates from this check.

The prepared-disk path retains its existing startup checks. In two
nested tests with the additional three-second polling, Windows itself
showed a blue screen while QEMU still reported a running VM. The
original launcher and a build limited to polling fresh installs both
reached Notepad and accepted keyboard input on the same prepared disk.
The comparison does not identify the cause of the Windows crash.

Check for `OW_LINUX_FRESH_DVD`, `OW_LINUX_DVD_VERIFIED`, the eight
`OW_LINUX_DEPLOY` notices, `OW_LINUX_FRESH_GPT` and a separate
`OW_LINUX_GUEST_RUNNING FreshApps` with KVM. The GPT check alone cannot
prove that Windows starts. Verify `OW_LINUX_APP_LINKED`, type into
Notepad, close it, shut Windows down and check `OW_LINUX_RAM_RELEASED`.
Regular optical previews never enter this path.

## Watch both installers

Choose **Boot both in Linux** on a combined Tiny11 and Intel EFI build.
Generic EFI media requires a [compatible combined DVD](../macos/INTEL.md#linux-managed-optical-guests).
KernelWiz hands control to Linux. ShellWiz opens SetupWiz, which requests
one diskless preview. GuestWiz starts two local QEMU processes, sends
their displays to SetupWiz, and owns both child lifetimes. Choose
**Stop session** to return to the desktop.

### What crosses the VM boundary in the optical test

The Windows launcher validates the combined image and its payloads,
including the nested recovery volume when present. It starts one WHPX q35 machine
with six vCPUs and 7680 MiB of RAM. Only the display port and serial
log connect to the host for the preview. The current launcher automatically
uses the [boot DVD](#read-the-installers-from-the-boot-dvd) for combined
images built with optical discovery. Older images and tests using a
separate desktop CD still use these three read-only virtio views for Sierra.

| Device | Serial | Content | Guest user |
| --- | --- | --- | --- |
| vda | ow-tiny11 | Tiny11 setup DVD | 1101 |
| vdb | ow-sierra | Intel EFI boot disc | 1102 |
| vdc | ow-base | Partitioned Sierra recovery volume | 1102 |

The manager checks the device types, read-only flags, serials and size
bounds before changing access in devtmpfs. Each child has its own
unprivileged uid, RAM-only firmware variables, 2 GiB of guest memory
and a private QMP connection. Software emulation uses two CPUs.
[Accelerated Windows](#accelerate-windows-inside-linux) uses one CPU
for both boot DVD pairings and four with the earlier virtio views. The Windows DVD
receives a short series of F9 boot keys. Both guests have no installation
disk or network interface. All `OWS1` profiles require the exact preview
request and allow one unacknowledged frame per display. Profile 130 accepts
only frame acknowledgements and stop. A boot DVD with `/etc/kw-preview-controls`
advertises profile 146 for Windows controls. Adding `/etc/kw-intel-controls`
enables profile 178 for both installers. The separate prepared Windows
apps console remains view-only for Intel EFI.

Choose one guest to control. F12 returns to the pair. Windows uses `C`
to take control and stops receiving automatic boot keys on takeover.
Intel EFI uses `I` and requires an `i` prefix on every key, motion, click
or wheel packet. Both use `Z` to release focus. GuestWiz sends input
only to the selected live guest after its first display acknowledgement.
The active capture interval drops from one second to 150 ms. Actual frame
rates depend on guest load and acknowledgements. Sierra uses the existing
UHCI keyboard and tablet. Generic EFI uses an emulated xHCI controller
with a keyboard and tablet in profile 178. The first accepted Intel key
and pointer event produce `OW_LINUX_INTEL_KEY` and `OW_LINUX_INTEL_POINTER`
without recording the inputs.

GuestWiz keeps the last complete screen per guest. It compares the next
dump in 128 KiB chunks, then replaces changed content in place. A resize,
manual reset or interrupted read forces the next complete frame to be sent.
Unchanged frames still require a QEMU dump but skip PNG encoding and delivery.
See the [isolated read benchmark](../../docs/research/guest-display-performance.md#measuring-the-frame-reader).

On a Sierra boot DVD, a private 1 MiB serial ring feeds a bounded matcher.
GuestWiz normally polls once a second. It drains up to four 8 KiB chunks
in a turn and schedules another poll in 100 ms if all four were full.
Polls start before display acknowledgements. The Setup log receives only
fixed descriptions. The serial log records the first occurrence of each
label with a separate `OW_LINUX_SIERRA_TIME` observation. Time starts
immediately before the Sierra VM launch. The observer distinguishes the
page counts from a page hash warning and a disk root from a network fallback.
`OW_LINUX_SIERRA_MARKER efi_exit_event` is a loader observation. A Darwin
banner, mounted Base System and usable Recovery window are separate tests.
Silence is inconclusive. The generic Intel EFI profile has no Sierra probe.

The paired Sierra preview also records a bounded series of numeric samples
for up to ten minutes, roughly every five seconds for two minutes and then
every thirty seconds. All samples use the same monotonic clock.

- `OW_LINUX_PRESSURE` gives current Linux available memory, changes in file
  refaults, memory stall microseconds and optical reads across the entire
  outer guest. The longest polling gap and number of full serial reads
  help identify incomplete coverage. A full read alone cannot prove loss.
- `OW_LINUX_SIERRA_IO` reports cumulative read operations, bytes, read time
  in nanoseconds and reported failures for each optical frontend. `loop1`
  is the boot DVD and `loop2` is the recovery volume. Their underlying
  file nodes do not count a second time.
- `OW_LINUX_SIERRA_CPU` gives cumulative Linux scheduling and runnable wait
  nanoseconds summed over unique Sierra vCPU threads. These counters do
  not measure time the outer hypervisor kept Linux off a physical core.

Treat `na` and `unavailable` as missing data. Compare changes between
samples over the same boot phase. A device wait can be followed by a
successful mount. Do not infer the cause of a delay from one counter.

After both guests start, a stopped preview no longer closes the other
panel. The manager checks each guest's QMP status on the capture interval.
The optical VMs keep the control channel open on shutdown so GuestWiz
can log a reset, shutdown or panic if QEMU reports the reason. A failed
preview is closed without a reboot. Look for `OW_LINUX_PREVIEW_LOST`
and the affected guest name. SetupWiz removes the stale frame. The
other preview can continue until **Stop session**. Missing media,
startup failure or loss of the shared SetupWiz connection still ends
the whole test. Rebuild both GuestWiz and the SetupWiz overlay together.

The faster [Windows app preview](../windows/HANDOFF.md) still uses a
separate accelerated Windows VM managed on the host. This diskless test
cannot install an OS, run guest applications or provide GPU passthrough.
The Intel test uses the [Sierra recovery profile](../macos/RECOVERY.md).
Private media, QEMU runtime files and captured screens stay outside Git.

### Read the installers from the boot DVD

This experimental profile uses a single read-only SATA DVD in the outer
VM. The default launcher connects the VMWiz display port. A build with
the [local VGA console](../desktop/README.md#standard-qemu-window) can
also run in QEMU's own window. Both paths use a 1920 × 1080 desktop.
The previews fit inside SetupWiz.

The [compact preview](../COMPACT-PREVIEW.md) also uses this profile.
Look for `OW_LINUX_WINDOWS_PAIRED_CPUS 1` when Windows uses KVM
alongside generic Intel EFI or Sierra on the boot DVD. This reduces
concurrent work. A Windows VM process still exited early in one trial.

1. Follow [Build a private desktop](#build-a-private-desktop) below. Use
   the same pinned Ubuntu package as the optional KVM instructions.
   Run `bash media/guestwiz/stage-kvm.sh "$UBUNTU_MODULES_DEB" "$BUILD/ata" ata`.
2. Supply `--linux-ata "$BUILD/ata"` with `--linux-guests "$BUILD"` to
   `media/direct.py`. The two AHCI drivers are independent of KVM. Supply
   the separate KVM directory as well to enable accelerated Windows.
   Add `--linux-display "$BUILD/display"` for a standalone QEMU window.
3. Use the resulting desktop and its pin with the native [media builder](../VM-LIBRARY.md).
   Include Tiny11 and the supported Intel Sierra recovery image. Verify
   the **whole** image against its trusted SHA-256 before use. The installer
   digests stored on that same image cannot authenticate the disc.
4. Choose **Boot both in Linux**. The launcher recognizes `guest_media`
   set to `ahci-v1` on the combined disc. It supplies one CD and no virtio
   block drives. A separate boot image always uses the older layout.

After SetupWiz requests a preview, GuestWiz opens only the private,
read-only `/dev/sr0`. It reads the native builder's single-sector ISO 9660
directories and supports contiguous level 3 files. It checks lengths,
bounds and overlap, validates the EFI catalog, hashes both installers,
and checks any partitioned Sierra volume in the same pass. No filesystem is mounted. SetupWiz reports
verification progress. The virtual DVD must remain connected throughout.

Expect `OW_LINUX_DVD_READY`, `OW_LINUX_DVD_FOUND` and
`OW_LINUX_DVD_VERIFIED` before either guest runs. Windows gets loop0.
Generic EFI gets only loop1. Sierra gets loop1 and loop2. All projections
are size-limited and read-only. The parent holds the handles and the kernel detaches
each mapping on last close. Check both screens and the shutdown records
as in [the optical test](#run-the-optical-test). A failed check ends the
test without retrying a different media source.

## Run an existing Windows preview in Linux

Start with a trusted handoff desktop,
the matching private guest tools, and an existing offline Tiny11 **preview**
disk enrolled by the [VM library](../VM-LIBRARY.md). A saved personal VM
cannot substitute for the preview. Windows signs in automatically as
Administrator in the lab. Only use disposable data.

Set `OSWIZ_LINUX_APPS=1` and `OSWIZ_HANDOFF_PREVIEW=1` in the kit,
select the build that owns the preview and choose **Run prepared Windows
apps inside Linux**. The picker prefers an existing prepared copy keyed
by the build and tools digests. If the selected build includes Intel
recovery the picker also requests the Sierra console. The local display
kit can pair that recovery with a different [prepared disk](../VM-LIBRARY.md#reuse-a-prepared-windows-disk-after-an-update)
when the embedded Windows DVD and tools match. The command line can
select the recovery media separately.

```powershell
python -B media/vm_library.py --preview-apps $BuildHash --handoff --preload --linux-apps
python -B media/vm_library.py --preview-apps $BuildHash --handoff --preload --linux-apps --warm --intel-recovery $SierraHash
```

Use `--warm` only for an existing copy that reached the first Windows
Setup restart. The two builds must have the same verified Tiny11 DVD.
For older installer media, see the [desktop pin rules](../windows/HANDOFF.md#full-hd-desktop).
An isolated launcher can still use the latest desktop for both guests.
With a matching combined build the outer VM boots that disc directly.
Without Sierra it boots the kit's standalone handoff CD.

### Open Windows apps in QEMU's own window

Use the [local VGA build](../desktop/README.md#standard-qemu-window) and
add `--local-display` to either command above. The boot CD needs both
GuestWiz and the VGA overlay. The Windows preview still needs its separate
enrolled disk, firmware variables and tools CD. Keep both images
available if using a separate boot CD.

The host runs one QEMU window. The serial console carries the Linux
boot log. The host checks for the local keyboard and mouse, the 1920 × 1080
root window and the ShellWiz taskbar before accepting the desktop.
The host has no Windows app or display relay. The same lock, private
tools copy and read-only drive checks apply in both display modes.

For kits with this support, set `OSWIZ_LOCAL_DISPLAY=1` before opening
the picker. The local display checkbox applies to **Run prepared Windows
apps inside Linux** and **Boot both in Linux**. Clear it for older images.
For a rebuilt desktop and matching Mac receiver, also set
`OSWIZ_LOCAL_MAC_DISPLAY=1` to enable it for **Windows in Linux + Mac
windows…**. Leave the second flag unset on older kits to keep VMWiz.

For a prepared disk that has already reached its first Windows Setup
restart, this opens the local desktop without either Mac source.

```powershell
python -B media/vm_library.py --preview-apps $BuildHash --handoff --preload --linux-apps --warm --local-display
```

### Read Sierra from the DVD beside Windows apps

A new desktop built with `--linux-guests` and `--linux-ata` advertises
`app_media=sierra-dvd-v1`. Rebuild GuestWiz before creating the desktop.
The host verifies the combined disc, including its Windows payload and
the embedded Intel recovery volume. It passes three read-only Windows
devices to Linux. The firmware device serial selects one of two fixed
DVD positions. It never contains a filesystem path.

| Boot arrangement | Firmware serial | Recovery source |
| --- | --- | --- |
| Current combined ISO | `ow-vars-dvd0` | Linux reads the boot DVD at `sr0` |
| Updated desktop and a pinned combined ISO with `guest_media=ahci-v1` | `ow-vars-dvd1` | Linux reads the second DVD at `sr1` |
| Earlier desktop or earlier recovery layout | `ow-win-vars` | Host supplies two read-only slices |

The console connects to its viewer before verifying the recovery disc.
When the prepared Windows VM uses KVM, GuestWiz delays the local Sierra
console's disk reads and CPU emulation to reduce competing work at boot.
Look for `OW_LINUX_SIERRA_WAIT`, then `OW_LINUX_SIERRA_START` with
`linked` when the Windows app channel connects, `ended` if the Windows
session exits first, or `deadline` after 180 seconds without either
signal. The last two cases let Sierra start even when Windows fails.
The wait applies to both local recovery layouts. It does not delay the
two-installer preview or an external Mac connection.

For the DVD layout look for `OW_LINUX_SIERRA_DVD`, the device name,
then the progress reports and `OW_LINUX_DVD_VERIFIED`. The latter
requires the embedded Intel image hash, the pinned recovery partition
hash and two read-only loop devices. Sierra gets only loop1 and loop2.
Linux skips a second read of the unused Windows installer and leaves
loop0 unattached. Verify `OW_LINUX_GUEST_RUNNING SierraConsole` and
check the actual display. This tests recovery startup only.

### Check the Windows session

Choose **Notepad** or **Character Map** while Windows starts. Open
**Session log** to see a read-only startup view. Every 30 seconds the log
shows cumulative reads and temporary writes for the Windows system disk
when the counters are available. These totals show disk activity even
when the screen stays dark. Close the log to return to the app list.
Video and disk updates stop when the app channel connects. **Shut down
Windows** sends an ACPI request. If the guest cannot finish shutting
down, **Discard Windows session** ends only the temporary Windows VM.

If Windows rejects an app launch, the panel names the app and offers
another attempt. The first successful window minimizes the panel.
Later launches update the status line and leave the panel available.
In a 1920 × 1080 run with a prepared Tiny11 disk and Sierra console,
Character Map failed when queued during boot. The same session accepted
text in Notepad and a second attempt opened Character Map. A mouse click
selected a character, both windows closed and Windows shut down cleanly.
This result does not establish a reliable launch at first sign-in.

Two boots with staggered starts and two Windows CPUs reached Notepad
in 120 and 145 seconds. One accepted input and opened Character Map
beside Sierra. The other stopped replying to input after Sierra started.
FileWiz and the Windows shutdown control still responded. The log showed
an unanswered input request and a port close. These observations cannot
establish that concurrent startup caused the earlier crashes.

The paired single-CPU test used one 1920 × 1080 WHPX window, KVM
for Windows and TCG for Sierra. Notepad opened in 145 seconds. After
the recovery console appeared, Notepad accepted text. Character Map
failed to open once, then opened on retry and responded to a click
alongside FileWiz. Both app windows closed through their title
bars. The viewer reported `KWL_LAUNCHER_ENDED` and the Windows VM
exited with status zero. A second boot of the same image reached
Notepad after 152 seconds but stalled on input once Sierra started.
Shutdown still worked. The relay reported `OW_LINUX_APP_VIEWER_INTERRUPTED`
and the viewer reported an interrupted stream. Neither reported a clean
end to the unanswered request. The input stall occurred with both CPU
counts. Use the Windows-only profile for interactive tests.
Sierra still showed read-only boot text. A separate packaging test with
a missing header library search path prevented the viewer from starting.
The `ended` signal released Sierra independently. Follow the
[viewer link instructions](../windows/HANDOFF.md#update-the-windows-app-panel-in-the-handoff-cd)
to include the relative library search path.

After 20 seconds without a complete response to a pending request, the
panel warns once. Check the following guest log entries together.

| Log entry | What it shows |
| --- | --- |
| `OW_LINUX_APP_STALL op=… phase=…` | Operation and last I/O step, without typed text, coordinates or titles |
| `OW_LINUX_APP_PORT open=…` | A QEMU event for the guest end of the app channel |
| `OW_LINUX_APP_RESET` | A reset reported by the Windows VM |
| `OW_LINUX_APP_WAIT false` | A complete response arrived after a stall |

`send` means the request write is in progress. `header`, `title`,
`rectangle` and `pixels` mean the bridge is reading that part of the
reply. `desktop` means it is forwarding data to the local viewer.
An event can remain queued until the next monitor command. The manager
checks CPU execution once on a stall. A port event alone cannot establish
which process owns the port or whether a specific request reached the app.

Check for `OW_LINUX_APP_LINKED` followed by a window frame. A running
KVM process alone does not establish that Windows reached the desktop.
With four virtual CPUs one app VM crashed during startup and another
stalled before its first disk read. The two-CPU profile reached Notepad,
accepted keyboard input and shut down on request. The cause of the earlier
failures is still unknown. The manager now reports a failed child process
even if ShellWiz remains responsive.
After a normal shutdown expect `OW_LINUX_APP_SHUTDOWN`, exit status
zero for the Windows guest and `KWL_LAUNCHER_ENDED`. GuestWiz and
the viewer use a [local end record](../integration/GUEST-SURFACES.md#ending-a-local-launcher-session)
to distinguish this from a dropped connection. If a reply never arrived,
the guest can exit successfully while the viewer reports an error. Check
both logs. Earlier builds could report an interrupted stream even after
the last reply arrived and the VM shut down successfully.
Closing the QEMU window or VMWiz ends the entire desktop, including Sierra.

### Show selected Mac windows beside Windows apps

Use an updated desktop and a matching launcher. A separate Mac runs
the application or its VM. On that Mac, set up a [one-use window
offer](../macos/transport/README.md). Select the registered build with
the prepared Windows preview on the PC. Enable KernelWiz handoff and
choose **Windows in Linux + Mac windows…**. Enter the verified Mac SSH
alias and private offer ID when prompted. Wait for the viewer-ready
message on the PC before approving the selection on the Mac.

The default connection is view only. For a separate, explicitly approved
[button session](../macos/transport/BUTTONS.md), check **Request Mac
button access** before launching. A press can change Mac data even
when the temporary Windows session is discarded. The command-line
alternative for a view-only WZM1 pipe adds `--mac` to the first
`--linux-apps` example above. Use a binary pipe that preserves every byte.

This mode uses 7680 MiB of RAM and the three Windows devices only.
The host handles SSH and a dedicated virtio port for the Mac stream.
The Linux desktop reports `OW_LINUX_MAC_LINK` and `OW_DIRECT_MAC_READY`.
GuestWiz owns the Windows process, app launcher and input inside Linux.
Closing the shared Mac windows leaves Windows and ShellWiz running.
The external Mac feed and local Sierra console share a viewer, so the
launcher rejects a request for both. The optical test stays separate.

With `--local-display` and `--mac`, the guest requires a prepared
Windows disk and exactly one external VirtIO channel, port 4 for macOS.
Look for `OW_VGA_MAC_LINK` and `OW_DIRECT_PORT macos`. There must be
no host display, Windows control or Windows app port. The host's
connection to the Mac stays outside the guest network boundary.

A 1920 × 1080 WHPX boot with KVM inside Linux received all seven
records of the [two-window Swift test stream](../macos/windows/Tests.swift)
through a private binary pipe. The test matched the pinned stream
digest. Screen captures verified the two initial images, a 90 × 40
patch and the second window at 300 × 180 after moving and resizing.
Closing the first left the second visible alongside a real Tiny11
Notepad. After the second closed and the stream ended, Notepad
accepted more text, Character Map opened and Windows shut down
cleanly. This checks the local receiver and guest integration only.
A live Mac offer, network transport and Mac input still need a separate
end-to-end test.

### Device and process ownership

The host verifies the media, takes the existing preview lock and starts a
single WHPX Linux VM with six CPUs and 7680 MiB of RAM, or 9728 MiB with
Sierra. The host connects the desktop display and serial log, plus the
Mac port only when an external feed is requested. Windows application
events stay inside the Linux VM.

| Device | Serial | Content | Use inside Linux |
| --- | --- | --- | --- |
| vda | ow-win-preview | Enrolled 64 GiB raw test disk | Temporary QEMU snapshot in RAM |
| vdb | ow-win-tools | Verified private tools CD | Read-only DVD |
| vdc | ow-win-vars or the DVD selector above | Enrolled firmware variables | Copied into the private runtime directory |
| vdd | ow-sierra | Earlier Intel EFI layout only | Read-only DVD for Sierra |
| vde | ow-base | Earlier Sierra recovery layout only | Read-only second DVD for Sierra |

All block devices are read-only at the outer boundary. The inner
Windows app VM has 4 GiB of RAM and normally two virtual CPUs. The
prepared KVM session paired with local Sierra uses one Windows CPU.
Look for `OW_LINUX_APP_PAIRED_CPUS 1` in this profile.
GuestWiz validates
the app protocol on private Unix sockets inside Linux. It accepts a
fixed launcher greeting, four window slots, bounded image updates,
input to eligible windows and close or resize requests. A read-only
utility only accepts close. The isolated Sierra process has 2 GiB and
its own read-only viewer. It sends full frames when dimensions change
and patches otherwise, preserving the local position of the window.
No guest has a network adapter or a shared host directory.

This profile needs a prior deployment. A standalone physical installation,
Windows GPU acceleration and a usable Mac desktop remain open.

## Accelerate Windows inside Linux

The optional KVM build works with both profiles. KernelWiz hands off to
the Linux desktop. The outer hypervisor must expose hardware virtualization
to that Linux kernel. In the tested AMD configuration, the standard Windows
QEMU 11.2.0 build with WHPX exposed SVM. See the [WHPX partition setup](https://github.com/qemu/qemu/blob/88504569ca0b866453260fbc01f7990bbbf40b47/target/i386/whpx/whpx-all.c#L3281-L3293).
Intel VMX support in the guest startup script still needs a hardware test.

1. Follow [Build a private desktop](#build-a-private-desktop) through
   staging the runtime. Obtain Ubuntu's amd64
   `linux-modules-6.8.0-163-generic_6.8.0-163.163_amd64.deb` from a
   trusted archive. Set `UBUNTU_MODULES_DEB` to its absolute path.
2. Run `bash media/guestwiz/stage-kvm.sh "$UBUNTU_MODULES_DEB" "$BUILD/modules"`
   on the Linux build machine. It checks the package digest and extracts
   five modules to a new directory without installing them.
3. Add `--linux-kvm "$BUILD/modules"` alongside `--linux-guests "$BUILD"`
   when running `media/direct.py`. The authoring tool checks the kernel and
   every decompressed module against pinned SHA-256 values. Use the new
   desktop digest in the private launch kit.

On boot, `OW_LINUX_KVM_READY` means the matching driver loaded. Only the
Windows guest user gets access to the KVM device. Further nesting is off.
If the modules cannot load, expect `OW_LINUX_KVM_UNAVAILABLE` and software
emulation. Builds without the modules also default to software emulation.
GuestWiz requires QEMU's `query-kvm` to confirm that KVM is present and
enabled before reporting `accel=kvm` for `Apps` or `Windows`. A failed
KVM launch ends the test. The app panel shows the accelerator in **Session
log**. Sierra continues to use the emulated Penryn CPU.

In one offline test with a prepared Tiny11 disk and Sierra, the Linux
display connected at 29 seconds and the first Notepad frame arrived at
132 seconds from launcher start. A previous software-emulated trial took
1,222 seconds to show Notepad. Two editors accepted different text and
Character Map appeared alongside FileWiz. Windows exited with status zero
after an ACPI request. The surface viewer logged an interrupted stream
after guest exit. Check the guest exit record separately. These are sample
times for this machine and measure startup only. The desktop still uses
software rendering. Sierra displayed recovery boot text only.

## Build a private desktop

Use a trusted Ubuntu 24.04 x86-64 environment, with the matching QEMU
8.2.2 packages, dependencies, qemu-system-data and SeaBIOS staged
locally. `PREFIX` is the absolute root containing `usr/bin`,
`usr/lib/x86_64-linux-gnu` and `usr/share`. Set `BUILD` to an empty
absolute private directory outside the checkout. The staging script
runs the trusted binary and ldd. Do not use files from a guest disc.
Provide the pinned non-SMM OVMF code and variable template from
[uefi.py](../uefi.py) under `$BUILD/firmware`.

From the repo root, after building the KernelWiz and wiz-ports inputs
as described in [the handoff guide](../windows/HANDOFF.md), run

```sh
rustup target add x86_64-unknown-linux-musl
manifest=media/guestwiz/Cargo.toml
cargo test --locked --manifest-path "$manifest"
cargo build --locked --release --manifest-path "$manifest" \
    --target x86_64-unknown-linux-musl --target-dir "$BUILD/target"
cp "$BUILD/target/x86_64-unknown-linux-musl/release/guestwiz" "$BUILD/guestwiz"
bash media/guestwiz/stage.sh "$PREFIX" "$BUILD/runtime"
python3 -B media/direct.py "$BASE" "$BASE_SHA256" out/media/direct/kernelwiz.bin \
    out/media/direct/wiz-ports "$BUILD/GuestWiz.iso" --linux-guests "$BUILD"
```

The input desktop must contain SetupWiz with the two-panel preview
protocol. For the app test, include the updated [SetupWiz overlay](../windows/HANDOFF.md#update-the-windows-app-panel-in-the-handoff-cd)
using `--app-overlay` **on the same authoring command** as `--linux-guests`.
The base must also include the read-only EFI viewer for the optional Sierra
console. The GuestWiz overlay adds the service, the pinned firmware,
QEMU, its loader, selected libraries and three firmware support files.
The build checks file structure and size, not the provenance of local
programs. Use this base and its printed pin with the private media
builder, regular Tiny11 with its matching report, and Sierra recovery.
Use only media and binaries you trust.

## Run the optical test

Set `OSWIZ_HANDOFF_PREVIEW=1` and `OSWIZ_LINUX_GUESTS=1` in the kit to
enable the action. The verified kit must include the updated VMWiz and
`OSWIZ_VIEWER_SHA256`. For a single combined CD the equivalent command is

```powershell
python -B media/windows/intel_preview.py --linux-guests --iso $Combined `
  --iso-sha256 $CombinedHash --dvd-sha256 $Tiny11Hash --intel-sha256 $IntelHash
```

To reuse the installers from a previous verified handoff image, provide
`--desktop-iso` and `--desktop-sha256` together. The picker does this
only for the exact combined image identified by
`OSWIZ_INSTALLER_ONLY_SHA256`. Only the updated desktop boots in this
mode. KernelWiz and GRUB must still match. No external firmware option
or host-managed second VM is used.

For a smoke test check `OW_LINUX_MANAGER_READY`, the two distinct
`OW_LINUX_GUEST_RUNNING` lines and `OW_LINUX_DUAL_VIDEO`. Confirm that
both panels advance beyond a black frame. Stop through SetupWiz and
check both `OW_LINUX_GUEST_STOPPED` lines and `OW_LINUX_PREVIEW_ENDED`.
Verify that ShellWiz remains interactive. Closing the outer window
ends the entire RAM-only session.
