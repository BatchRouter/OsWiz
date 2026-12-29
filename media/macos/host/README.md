# OsWiz Mac host

This companion runs on a separate Apple silicon Mac. KernelWiz still boots
first on the PC. Its Linux orchestration guest can later open the Mac VM's
desktop through the [Linux viewer](../README.md#open-the-linux-window).
The Mac's native window works independently of that network path. This
tool creates its own bundle, separate from Apple's sample app.

## Launch directly from a local IPSW

On an Apple silicon Mac running macOS 14 or later, sign in to a regular
graphical session and open a native arm64 terminal. Select Xcode 15 or
matching command line tools. Review the [terms for the release](https://www.apple.com/legal/sla/).
Use a trusted checkout, a readable local `.ipsw` file you own and an
independently recorded SHA-256 for that file. Choose a new bundle path
in a private directory you own with space for a growing 128 GiB sparse disk.

```sh
# From the checkout root on the Mac
launcher="$PWD/media/macos/host/launch.sh"
vm="/absolute/path/to/private/OsWiz.vm"
image="/absolute/path/to/Original.ipsw"
bash "$launcher" setup-ipsw "$vm" "$image" "${MAC_SHA:?Set the original IPSW SHA-256}"
```

The launcher reads the original in place, without copying, renaming or
overwriting it. A read-only file works. Use the actual file path because
the launcher rejects a symbolic link. Keep it unchanged and available
until the restore finishes. Append `--guest-tools` to prepare the optional
[read-only tools share](#transfer-guest-tools-offline) for first boot.

The launcher checks virtualization, verifies the digest and asks Apple's
framework to inspect the image. Type **INSTALL** to recheck the digest
and install. After the bundle passes validation, type **BOOT** to open
Setup Assistant. Press Return at either prompt to stop. If you stopped
before installation, repeat the same command. After installation, run
`bash "$launcher" boot "$vm"` without the image. Preserve a partial
installation for diagnosis and choose a new bundle path for another attempt.

## Launch from a combined OsWiz ISO

On an Apple silicon Mac running macOS 14 or later, sign in to a regular
graphical session and use a native arm64 terminal. Have Xcode 15 or
matching command line tools selected. Review the [terms for the release](https://www.apple.com/legal/sla/).
Keep the trusted OsWiz checkout separate from the ISO. The launcher
compiles tools from the checkout and never executes code from the ISO.

Choose a private local directory you own on a volume with hard link
support. Reserve room for a full copy of the IPSW and the growing
128 GiB sparse VM disk. Use absolute paths. Set `MAC_SHA` to the trusted
SHA-256 of the **original IPSW**, recorded independently of the ISO.
The SHA-256 of the complete ISO is a different value.

To monitor this restore inside SetupWiz, use the
[one-use SSH preview](../installer_link/README.md) in place of the plain
setup command below. Connect the reader before confirming **INSTALL**.

```sh
# From the checkout root on the Mac
launcher="$PWD/media/macos/host/launch.sh"
vm="/absolute/path/to/private/OsWiz.vm"
iso="/absolute/path/to/Private.iso"
bash "$launcher" setup "$vm" "$iso" "${MAC_SHA:?Set the original IPSW SHA-256}"
```

To make the app-window provider and network helper available on the first
boot, append `--guest-tools` to that command or to `resume`. This requires
a macOS 14.2+ SDK and guest. The launcher builds the tools before importing
or installing. Only the confirmed **BOOT** step attaches the read-only
share. After Setup Assistant, follow [Transfer guest tools offline](#transfer-guest-tools-offline)
without restarting. The option never carries over to another launch.

The script builds the host in a temporary directory, checks virtualization
support and runs the [Swift importer](IMPORT.md). It verifies the IPSW
before publishing it beside the new bundle as `OsWiz.vm.ipsw`. Apple’s
framework then checks restore compatibility. The script never downloads
an installer or supplies license responses. Apple’s installer or the
guest may require network access during restore or activation.

1. Type **INSTALL** to provision a new bundle. The launcher rehashes the
   cached IPSW after the prompt before starting the restore. Keep the files
   unchanged. Leave the terminal open until installation finishes.
2. After installation and a successful bundle check, type **BOOT** to
   open the native VM window. Complete Setup Assistant there. The optional
   guest IP helper path printed by the launcher lasts for this session.
   Shut down from the guest Apple menu before closing the terminal.

Press Return at either prompt to stop. The launcher removes its temporary
builds, keeping the cached IPSW and any VM data. Use the same `launcher`
and `vm` variables for the following commands.

| State | Next command |
|---|---|
| Import finished but installation has not started | `bash "$launcher" resume "$vm" "$MAC_SHA"` |
| Installation finished, including after cancelling BOOT | `bash "$launcher" boot "$vm"` |
| Copy the [guest tools](#transfer-guest-tools-offline) on a single boot | `bash "$launcher" boot "$vm" --guest-tools` |
| Publish [selected app windows](#selected-app-windows-over-virtio) to a local test reader | `bash "$launcher" boot "$vm" --app-windows 4>&1 1>&2 \| wc -c` |
| Complete installation needs [Recovery](#persistence-and-recovery) | `bash "$launcher" boot "$vm" --recovery` |

`resume` verifies the cache before inspection and again after confirmation.
It needs no ISO. `boot` checks the existing installation and starts it
without requiring an ISO, cache or digest. It does not reinstall. If a
failed restore left a partial VM directory, preserve it for diagnosis and
choose a fresh path for setup. The launcher never overwrites an existing
bundle or cache. An interrupted import may leave a hidden partial file,
which cannot be used with `resume`.

For the Linux viewer, see [Connect the correct guest to ShellWiz](#connect-the-correct-guest-to-shellwiz).
The following manual build path also supports standalone IPSW files.

## Build and run on the Mac

Use a regular user's graphical login on macOS 14 or later with Xcode 15 or
later and the corresponding macOS SDK. Use a native arm64 terminal. Confirm
the [license for your release and use](https://www.apple.com/legal/sla/).
Provide a trusted, compatible Apple silicon IPSW on a local volume. No
installer, keys, operating system files or account credentials are included.

Run from the OsWiz root. Choose a new output directory, an existing local
IPSW and a new VM directory in a private location outside the checkout.
The example uses a 128 GiB sparse disk. Reserve enough free space for the
restore and for disk growth. Keep the IPSW unchanged while the tool runs.

```sh
mkdir -p "$PWD/out"
bash media/macos/host/build.sh "$PWD/out/mac-host"
tool="$PWD/out/mac-host/oswiz-mac"
image="/absolute/path/to/Restore.ipsw"
vm="/absolute/path/to/new/OsWiz.vm"

"$tool" capabilities
"$tool" inspect "$image"
```

The build produces two locally signed arm64 executables. Only `oswiz-mac`
has the [virtualization entitlement](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.security.virtualization).
The optional `oswiz-guest-ip` runs inside a macOS 14+ guest and has no
special entitlements.
The capabilities command calls [VZVirtualMachine.isSupported](https://developer.apple.com/documentation/virtualization/vzvirtualmachine/issupported)
before starting AppKit. It prints `virtualization=supported` with exit 0 or
`virtualization=unavailable` with exit 3. Other errors exit 1. This checks
general virtualization support. Inspect the specific image separately.
The inspect command uses [Apple's restore image API](https://developer.apple.com/documentation/virtualization/vzmacosrestoreimage)
to find a supported hardware model and resource limits. It creates no VM.
It complements the [portable digest check](../README.md#inspect-the-restore-image-offline).
A compatible model alone cannot guarantee successful installation.

When ready to provision the VM, run these two commands in order. The
destination's parent must already exist. Keep the terminal and native VM window open.
The host reports [restore progress](https://developer.apple.com/documentation/virtualization/vzmacosinstaller/progress)
to standard error. Wait for the success message and exit code 0 even if
progress already shows 100%. During installation, the native window shows
the [VM framebuffer](https://developer.apple.com/documentation/virtualization/vzvirtualmachineview)
when the guest provides video. It may stay blank. Its title also shows
restore progress. Closing the window cannot request a stop during restore.

```sh
"$tool" install "$image" "$vm" && "$tool" boot "$vm"
```

Finish Setup Assistant and review the terms in the guest. The app supplies
no automatic responses. It uses [VZMacOSInstaller](https://developer.apple.com/documentation/virtualization/vzmacosinstaller)
with the specified file and never requests a download of the latest restore
image. Apple services may require network access during restore or activation.
The VM uses NAT, an initial 1600 × 1000 display, USB keyboard and pointer emulation,
and initially targets four CPUs and 4 GiB RAM within framework and image
limits. Resize the native window to request a matching guest resolution on
supported systems. Host folder sharing is off by default. This app leaves
microphone, USB passthrough, SSH service and Screen Sharing disabled or
unchanged.

### Installer events

The `install` and `boot` commands write newline-delimited events to standard
output alongside human-readable messages. Filter for the exact prefix
`OSWIZ_MAC_EVENT ` and decode the remainder of each matching line as JSON.
An example event looks like this.

```text
OSWIZ_MAC_EVENT {"stage":"installing","progress":0.427,"message":"Restoring macOS on the Mac."}
```

| Stage | Meaning |
|---|---|
| `installing` | Apple's observed `fractionCompleted` between 0 and 1, without rounding. A value of 1 alone does not establish success. |
| `installed` | Apple's installer reported success and the host saved the VM identity. |
| `setup` | The immediate post-install boot started. Wait for Setup Assistant and complete it manually on the Mac. |
| `running` | An ordinary or Recovery VM start succeeded. |
| `stopped` | The guest shut down normally. |
| `failed` | Host operation failed. Progress is the last observed fraction, or zero without a measurement. See local standard error. |

After restore, progress stays at 1 for successful boot and shutdown events.
This measures restore only. No event confirms that a desktop is visible,
the guest account is configured or a user has signed in. The launcher
marks its first confirmed boot with `OSWIZ_MAC_FIRST_BOOT=1`. Set this
variable on a direct `oswiz-mac boot` invocation to request the same
handoff. Recovery ignores it. The launcher, compiler and importer can
also fail before the host produces an event. Always check process exit
status and require the expected success event.

The standard output event stream carries no video, credentials or Setup
Assistant responses. Keep ordinary terminal output private.

### Optional local restore preview

The host sends nothing on the preview channel by default. To feed a trusted
local reader, supply a **write-only pipe** on file descriptor 3 and set
`OSWIZ_MAC_FEED=1`. No listener opens. The script below illustrates the
pipe wiring with `reader` set to the absolute path of your trusted local
consumer. Keep the redirections in this order to separate binary packets
from ordinary terminal output. Use a private terminal on the Mac.

```sh
OSWIZ_MAC_FEED=1 bash "$launcher" setup "$vm" "$iso" "$MAC_SHA" 3>&1 1>&2 | "$reader"
```

The same redirections work for `resume` and direct host commands.
Only `install` can offer video. Choose **Progress Only** to decline, or
**Share Restore Window** to start a read-only preview. Follow any system
permission prompts. The receiver can save everything you share. To stop
new captures during restore, click the window's close button. The window
stays open and the restore continues. In-flight data may still arrive.
Capture ends before Setup Assistant. No boot, Recovery or login window is
shared. There is no input, audio, clipboard or desktop capture.

Video requires a macOS 14.4+ SDK at build time and a macOS 14.4+ Mac.
The host uses [current-process windows](https://developer.apple.com/documentation/screencapturekit/scshareablecontent/getcurrentprocessshareablecontent%28completionhandler%3A%29)
and a [single-window filter](https://developer.apple.com/documentation/screencapturekit/sccontentfilter/init%28desktopindependentwindow%3A%29)
for its own restore window, including its fixed title and progress.
ScreenCaptureKit may return a blank image if there is no guest video.
When capture is unavailable, the pipe can still carry progress.

Every packet is one ASCII type byte, a four-byte unsigned little-endian
body length, then exactly that many bytes. No greeting or acknowledgment
is used. A recording for offline verification has the same layout.

| Type | Payload |
|---|---|
| `M` | One UTF-8 `OSWIZ_MAC_EVENT ` line including LF, at most 512 bytes |
| `P` | A complete PNG up to 960 × 640 and 4 MiB, at most once per second |

Discard incomplete or oversized packets and end the session on a protocol
error. Slow consumers can miss frames or intermediate progress. A blocked
write times out after two seconds and disables further output for that
host process. Never infer success from EOF or the last image.

To exercise a decoder offline, run the following in a **new private test
directory** with `src` set to the absolute path of `media/macos/host`.
The bounded synthetic recording contains a single blue pixel and six event
labels, including a failure case. It does not represent a VM session.

```sh
(umask 077; set -C; bash "$src/test.sh" --feed-fixture > sample.feed)
```

Use the guest's Apple menu to shut down. Closing the
[VZVirtualMachineView](https://developer.apple.com/documentation/virtualization/vzvirtualmachineview)
window requests a graceful stop and waits for the guest. Keep the process
and terminal open until shutdown completes.

## Check and boot an existing installation

On the Mac, use the existing bundle with the same account. Neither command
requires the original IPSW. Run the check while the VM is stopped.

```sh
"$tool" check "$vm" && "$tool" boot "$vm"
```

`check` locks the bundle, reads its installed identity and checks the raw
disk's logical size, auxiliary storage, file access, and the saved CPU and
memory settings against this Mac's limits. It uses a read-only disk
attachment for [configuration validation](https://developer.apple.com/documentation/virtualization/vzvirtualmachineconfiguration/validate()).
It never starts the VM. Success prints one JSON object with `status`,
`network`, `mac_address`, `cpu_count`, `memory_bytes` and `disk_bytes`.
Keep this output private. It describes the configuration, without checking
guest filesystem integrity or the availability of Screen Sharing.

`boot` rechecks the bundle with the writable disk attachment. A successful
framework start prints the NAT adapter's MAC address. Wait for the guest
login screen or Setup Assistant before interacting with the OS.

### Give an installed app more CPU or memory for one boot

Use the built `oswiz-mac` executable directly. The temporary `launch.sh`
wrapper still uses the saved resources. For example, on a Mac with enough
headroom and a bundle saved with at most six CPUs and 8 GiB, run

```sh
"$tool" boot "$vm" --cpus 6 --memory-gib 8
```

Each flag is optional and accepts a positive whole number. Omitted values
come from the bundle. You can combine the flags with one boot mode. The
host prints the effective allocation to stderr and keeps the saved settings
and machine identity unchanged. The next ordinary boot uses the original
allocation. Applications and documents still persist on the writable disk.

The host rejects reductions and requests outside Apple's configuration
limits. For CPU increases, OsWiz leaves at least two active processors
or a quarter of them, whichever is greater. Memory increases leave at least
4 GiB or a quarter of physical RAM, whichever is greater. They also require
the current estimate of free plus inactive pages to cover the guest plus
2 GiB. If the estimate is unavailable or too low, close other apps or omit
the memory override. Inactive pages may still be in use. These checks
cannot guarantee performance or prevent later memory pressure.

For VLC, compare the same local video in the native VM window with and
without overrides. Check dropped frames and CPU load before introducing
the remote viewer. More CPUs or memory cannot guarantee hardware decoding.

### Trace the guest display during boot

```sh
OSWIZ_MAC_DISPLAY_TRACE=1 "$tool" boot "$vm"
```

Resize the native window twice and compare the reported pixel sizes with
the guest display settings. Local stderr shows elapsed milliseconds since
observer setup, the initial display size (`attached`), the size at successful
VM start (`started`) and each [completed display reconfiguration](https://developer.apple.com/documentation/virtualization/vzgraphicsdisplayobserver/displaydidendreconfiguration%28_%3A%29)
(`reconfigured`). The latter means frame updates arrived at the requested
configuration. The dimensions can repeat. The window uses points, which
can differ from guest pixels. A missing size prints `unavailable`.

The trace is off by default and only runs on boot. It captures no pixels
and sends no installer events. Check the visible login or setup screen
and its response to input separately.

## Transfer guest tools offline

If you started with `--guest-tools`, go straight to step 1 below.
Otherwise shut down the guest after Setup Assistant. With a macOS 14.2+
SDK on the Apple silicon host and a macOS 14.2+ guest, run this from the
same host terminal as setup.

```sh
bash "$launcher" boot "$vm" --guest-tools
```

The launcher builds the IP helper, window provider and sample locally.
The host attaches only a temporary, read-only [VirtioFS share](https://developer.apple.com/documentation/virtualization/vzvirtiofilesystemdeviceconfiguration)
for this session. Keep the launcher running. The VM title indicates the
share is enabled. No path argument is accepted. Installation, Recovery
and boots without the explicit option leave the share detached.

1. In **guest Finder**, choose Go → Computer and locate the automatically
   mounted shared volume. Copy `oswiz-guest-ip`, `oswiz-windows` and
   `WindowSample.zip` into a fresh private guest folder. Extract the ZIP
   there to get `WindowSample.app`. Leave the host build files untouched.
2. Use the IP helper below for the desktop route. For individual test
   windows, set `bin` to that guest folder and follow the
   [guest-only provider steps](../windows/README.md#manual-test-on-a-mac-guest).
   Copying these tools does not launch them, request screen access, open
   a connection or provide a live transport to Linux.
3. Shut down the guest. On the next ordinary boot, verify the shared
   volume is gone and the copied tools remain in the guest. The launcher
   removes its temporary files on normal exit.

## Selected app windows over VirtIO

After copying the latest guest tools and shutting down the guest, choose
**one** of the following modes for the next boot. These modes attach a
VM-local socket device without any shared folder. The Mac host opens no
IP listener. Ordinary boot, restore, Recovery and guest-tools mode do not
install this listener.

For a first read-only check, run this in the Mac host terminal. The
redirection order keeps binary frames separate from diagnostic output.
The byte counter discards the pixels.

```sh
set -o pipefail
bash "$launcher" boot "$vm" --app-windows 4>&1 1>&2 | wc -c
```

In the **guest**, follow the [provider steps](../windows/README.md#publish-to-the-physical-mac)
to select windows and approve sharing. Expect a nonzero byte count after
the provider ends. Keep the terminal open while the VM runs. A count
alone does not verify that a viewer displayed the pixels.

To supply a real reader use a dedicated write-only pipe on descriptor
4. The stream is standard WZM1. The optional button mode also requires a
separate read-only WZB1 pipe on descriptor 5 and guest approval. Use
fresh private FIFOs with trusted peers already waiting. Never redirect
these descriptors to files.

```sh
bash "$launcher" boot "$vm" --app-buttons 4> "$FRAME_PIPE" 5< "$BUTTON_PIPE"
```

This connects the macOS guest **to its physical Mac**. For a Windows PC,
the [dedicated Mac button offer](../transport/BUTTONS.md) creates both
pipes and connects them to an explicitly selected SSH session. Running the
[Linux bridge](../../integration/macwindows/BRIDGE.md#button-return-pipe)
on another computer still needs a trusted connection between computers.
Do not expose these unauthenticated pipes publicly. The same guest's
other processes could claim the first connection. Use a disposable VM
with only trusted software.

The [socket device](https://developer.apple.com/documentation/virtualization/vzvirtualmachineconfiguration/socketdevices)
accepts one guest connection per boot via a [VirtIO socket listener](https://developer.apple.com/documentation/virtualization/vzvirtiosocketlistenerdelegate).
Port 49711 offers viewing and 49712 offers buttons. The guest checks
the four-byte mode greeting before publishing a frame. The host checks
the stream identity, sequence, window count, geometry, payload sizes
and closures. Button requests must match a published revision. A stopped
or failed relay leaves the guest running. Shut it down normally before
starting another session.

The portable test uses unnamed socket pairs and anonymous pipes to check
both modes, malformed input, fragmented frames, the mode greeting and
stale button rejection. A native Mac run is still required to establish
SDK compatibility, VirtIO socket availability, guest permissions and
end-to-end rendering.

## Connect the correct guest to ShellWiz

1. In macOS **inside the VM**, finish setup and configure password-protected
   Screen Sharing. On the Mac **host**, prepare the existing SSH login.
   Follow step 5 of the [companion instructions](../README.md#provision-once-on-the-mac).
   Avoid sharing the host's own screen. Do not expose port 5900 publicly.
2. Use the [offline transfer](#transfer-guest-tools-offline) above or your
   existing trusted transfer method to copy `out/mac-host/oswiz-guest-ip`
   into the guest. Run the following in a guest terminal from the folder
   containing the helper, replacing the example MAC address with the value
   printed by `boot` or the `mac_address` field from `check`.

   ```sh
   ./oswiz-guest-ip 02:1b:3c:4d:aa:08
   ```

   The helper compares the MAC against [local interfaces](https://developer.apple.com/documentation/systemconfiguration/scnetworkinterfacegethardwareaddressstring(_:))
   and [local IP addresses](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man3/getifaddrs.3.html).
   It prints one private IPv4 address on success. It requires a unique
   matching Ethernet device and an active connection with one distinct
   RFC 1918 address. It makes no DNS queries, network probes or changes.
   A MAC match helps identify the intended adapter but does not authenticate
   the guest. Without the helper, check the guest's Ethernet settings directly.
3. On the Linux host, substitute the verified SSH login for the **Mac host**
   and the current private address of the **guest**. From the OsWiz root:

   ```sh
   python3 -B media/boot.py "$ISO" --macos-ssh operator@mac.example 192.168.64.5
   ```

   Open the macOS shortcut in ShellWiz. The SSH tunnel ends on the Mac.
   Keep the final VNC leg on the isolated NAT segment. Recheck the guest
   address after each reboot. Closing the viewer leaves the VM running.

## Persistence and recovery

The 0700 bundle contains `Disk.img`, `AuxiliaryStorage`, a persistent
`.lock` file and `Installed.plist`. The app holds an exclusive kernel lock
while open. The plist is created only after installation succeeds. It
preserves the hardware model, machine identifier, MAC address, CPU count
and memory size. Back up the entire stopped bundle together, including the
hidden file. Never open a bundle supplied by an untrusted party.

An existing destination stops a new installation. A failure can leave a
partial bundle that the boot command rejects. Preserve it for diagnosis and
choose a fresh destination for another attempt. The app never removes or
reformats an existing disk. There is no snapshot or saved-RAM support.

For a complete installation that cannot boot normally, back up the stopped
bundle and use the Mac's native window to request [macOS Recovery](https://developer.apple.com/documentation/virtualization/vzmacosvirtualmachinestartoptions/startupfrommacosrecovery).

```sh
"$tool" boot "$vm" --recovery
```

This requests Recovery for this launch only. It attaches the same writable
guest disk and leaves any repair decisions to you. Screen Sharing may be
unavailable in Recovery. Shut down the guest and omit `--recovery` on the
next boot. The option cannot complete an interrupted installation.

## Checks and current limits

```sh
# Test the launcher alone with synthetic files and mock commands.
python3 -B media/macos/host/test_launch.py -v
bash media/macos/host/test.sh
# Require native Swift execution even on Linux.
REQUIRE_SWIFT=1 bash media/macos/host/test.sh
```

With Swift installed, the script parses the production Swift files for
the Apple silicon macOS 14 target and
compiles and runs the same command parser, file validation, bundle locking
and identity storage used by the Mac app. Tests cover Recovery arguments,
resource limits, report fields and a one-byte disk sentinel. Synthetic
interface lists exercise active flags, duplicate MACs, multiple addresses,
link-local and public address rejection, and invalid input without querying
the machine's interfaces. Linux [import tests](IMPORT.md#linux-test-build)
also require the system OpenSSL development headers. No test supplies a
valid OS image or starts a VM.

The launcher tests use an unprivileged account and a private pseudo-terminal
to exercise actual Bash prompts, cached-media hashing, cancellation, failure
handling and existing-bundle reuse. The direct IPSW checks cover a read-only
original, an unrelated cache, optional tools and replacement of the image
after inspection. The tests substitute mock platform commands, compilation,
signing, archiving, importer and VM operations. All 15 cases passed under
WSL2. A real Mac launcher run remains unverified.

On Linux without Swift the script still runs the launcher tests and checks
the entitlement and unsupported-host guard unless `REQUIRE_SWIFT=1` is set.
On Apple silicon the script also builds the app, verifies its signature,
checks invalid arguments and probes host capability. Hosts without
virtualization stop there. This includes [GitHub-hosted arm64 Mac runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners),
which don't support nested virtualization. A capable Mac also exercises
framework rejection of an invalid IPSW and refusal to boot a partial bundle.

The portable suite and Linux guard passed under Ubuntu 24.04 x86-64 WSL2
using Swift 6.0.3 in Swift 5 language mode. The full Mac sources passed
Swift frontend parsing. The macOS SDK type check, signing, actual restore,
Recovery startup, guest share mounting, ScreenCaptureKit restore preview, automatic display resizing,
guest interface enumeration and desktop connection remain
unverified. On a Mac, check the guest version using `sw_vers`, confirm
keyboard and pointer input, verify a second boot fails while the first
process holds the lock, then shut down and boot again to confirm persistence.
Apple's [Virtualization sample](https://developer.apple.com/documentation/virtualization/running-macos-in-a-virtual-machine-on-apple-silicon)
documents the underlying restore and launch sequence.
