# GuestWiz inside OsWiz

This experimental Rust service runs in the RAM-only OsWiz desktop.
There are two launch profiles. The optical test starts two installer
previews. The [app test](#run-an-existing-windows-preview-in-linux)
boots a temporary copy of a prepared Windows system and can add the
Sierra recovery console. Both use a single outer VM on the Windows host.

## Watch both installers

Choose **Boot both in Linux** on a Sierra build in the VM picker.
KernelWiz hands control to Linux. ShellWiz opens SetupWiz, which requests
one diskless preview. GuestWiz starts two local QEMU processes, sends
their displays to SetupWiz, and owns both child lifetimes. Choose
**Stop session** to return to the desktop.

### What crosses the VM boundary in the optical test

The Windows launcher validates the combined image and its payloads,
including the nested recovery volume. It starts one WHPX q35 machine
with six vCPUs and 7680 MiB of RAM. Only the display port and serial
log connect to the host. The three virtio block devices are read-only
views into the same combined image.

| Device | Serial | Content | Guest user |
| --- | --- | --- | --- |
| vda | ow-tiny11 | Tiny11 setup DVD | 1101 |
| vdb | ow-sierra | Intel EFI boot disc | 1102 |
| vdc | ow-base | Partitioned Sierra recovery volume | 1102 |

The manager checks the device types, read-only flags, serials and size
bounds before changing access in devtmpfs. Each child has its own
unprivileged uid, RAM-only firmware variables, software CPU emulation,
2 GiB of guest memory and a private QMP connection. The Windows DVD
receives a short series of F9 boot keys. Both guests have no installation
disk or network interface. The protocol is the existing SetupWiz
`OWS1` profile 130. Only the exact preview request, frame acknowledgements
and stop command are accepted. Each stream has at most one frame awaiting
acknowledgement. A live panel means the display connected. Check the
screen to identify the actual boot stage.

The faster [Windows app preview](../windows/HANDOFF.md) still uses a
separate accelerated Windows VM managed on the host. This diskless test
cannot install an OS, run guest applications or provide GPU passthrough.
The Intel test uses the [Sierra recovery profile](../macos/RECOVERY.md).
Private media, QEMU runtime files and captured screens stay outside Git.

## Run an existing Windows preview in Linux

This is a slow boot experiment. Start with a trusted handoff desktop,
the matching private guest tools, and an existing offline Tiny11 **preview**
disk enrolled by the [VM library](../VM-LIBRARY.md). A saved personal VM
cannot substitute for the preview. Windows signs in automatically as
Administrator in the lab. Only use disposable data.

Set `OSWIZ_LINUX_APPS=1` and `OSWIZ_HANDOFF_PREVIEW=1` in the kit,
select the build that owns the preview and choose **Run prepared Windows
apps inside Linux**. The picker prefers an existing prepared copy keyed
by the build and tools digests. If the selected build includes Intel
recovery the picker also requests the Sierra console. The command line
can select the recovery media separately.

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

Choose **Notepad** or **Character Map** while Windows starts. Open
**Session log** to see a read-only startup view. Every 30 seconds the log
shows cumulative reads and temporary writes for the Windows system disk
when the counters are available. These totals show disk activity even
when the screen stays dark. Close the log to return to the app list.
Video and disk updates stop when the app channel connects. **Shut down
Windows** sends an ACPI request. If the guest cannot finish shutting
down, **Discard Windows session** ends only the temporary Windows VM.
Closing VMWiz ends the entire desktop, including Sierra.

### Device and process ownership

The host verifies the media, takes the existing preview lock and starts a
single WHPX Linux VM with six CPUs and 7680 MiB of RAM, or 9728 MiB with
Sierra. The host connects the desktop display and serial log only. It
does not launch a second VM or handle application events in this mode.

| Device | Serial | Content | Use inside Linux |
| --- | --- | --- | --- |
| vda | ow-win-preview | Enrolled 64 GiB raw test disk | Temporary QEMU snapshot in RAM |
| vdb | ow-win-tools | Verified private tools CD | Read-only DVD |
| vdc | ow-win-vars | Enrolled firmware variables | Copied into the private runtime directory |
| vdd | ow-sierra | Optional Intel EFI disc | Read-only DVD for Sierra |
| vde | ow-base | Optional Sierra recovery volume | Read-only second DVD for Sierra |

All five block devices are read-only at the outer boundary. The inner
Windows VM has two emulated CPUs and 4 GiB of RAM. GuestWiz validates
the app protocol on private Unix sockets inside Linux. It accepts a
fixed launcher greeting, four window slots, bounded image updates,
input to eligible windows and close or resize requests. A read-only
utility only accepts close. The isolated Sierra process has 2 GiB and
its own read-only viewer. It sends full frames when dimensions change
and patches otherwise, preserving the local position of the window.
No guest has a network adapter or a shared host directory.

This profile needs a prior deployment. A standalone physical installation,
fast nested CPU execution, Windows GPU acceleration and a usable Mac
desktop remain open. The app channel and each guest boot must be
verified separately.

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
