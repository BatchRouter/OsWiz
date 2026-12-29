# Classic Windows application windows in ShellWiz

This optional lab path connects **two private QEMU instances on Linux**.
The [Rust provider](../windows/surfaces/notepad.rs) runs in the disposable
Windows VM. Its own new classic Notepad supplies the pixels for a single
managed X11 window in the [ShellWiz surfaces image](CONTROLS.md). The
provider accepts printable ASCII, Enter, Backspace and close. All edits
are discarded on close or a detected stream error. Use synthetic text only.

## Prerequisites

- Build the Linux CD with the current `OSWIZ_SURFACES=1` client as described
  in [CONTROLS.md](CONTROLS.md). The combined viewer build selects the
  Windows client at boot. Reserve its app channel for surfaces.
  Never connect this channel to VNC, RDP or a network.
- Use an already prepared, isolated Windows x64 lab VM with a disposable
  profile and the trusted virtio-win vioserial driver. For a diskless
  deployment check see [the Setup diagnostic](../windows/setup_diagnostic.md).
  The reviewed Windows
  11 Enterprise LTSC 2024 image has System32 Notepad 10.0.26100.1, 360448
  bytes, SHA-256 `f8f6599de9b8a27f4dbabd996b9d2a02a55640f87ee523338c43cfbe74cd9443`.
  A different executable, registered Store Notepad or package lookup error
  blocks launch. Do not use a personal session or restore files into the guest.
- Compile `host.rs` on x64 Windows as shown in CONTROLS.md and stage
  `oswiz-controls.exe` as a trusted read-only input in that VM. No driver,
  Windows application, guest OS or setup action is supplied by the bridge.

## Launch with the OsWiz runners

To stage guest tools, extract just `vioserial/w11/amd64` from the
[virtio-win 0.1.302-1 driver disc](https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/archive-virtio/virtio-win-0.1.302-1/).
Verify both the INF and SYS against the signed catalog with Windows SDK
`signtool verify /kp /c vioser.cat vioser.inf` and the same command with
`vioser.sys`. Use an independently verified SHA-256 for the provider you built.
The packer checks the three driver hashes, adds the provider and a README,
then verifies each file from the new nonbootable CD. It requires pycdlib.

```sh
python3 -B media/windows/app_tools.py --driver "$DRIVER" \
  --provider "$HOST" --provider-sha256 "$HOST_SHA" --output "$TOOLS"
```

Keep the CD private. Boot an installed Windows VM on Linux. Use its own
window to log in and select the signed serial driver from the guest CD in
Device Manager. There is no autorun and no host driver installation.

```sh
python3 -B media/windows/guest.py --boot --state "$STATE" --app-port \
  --app-tools "$TOOLS" --app-tools-sha256 "$TOOLS_SHA"
```

In another terminal, with the same private state directory and a trusted
KernelWiz desktop containing the surfaces client, run

```sh
python3 -B media/boot.py "$ISO" --windows-app-socket "$STATE/windows-wzf.sock"
```

After `WZF1_BRIDGE_READY`, launch `OSWIZ.EXE --guest-notepad` from the tools
CD **inside the disposable guest**. The Linux runner connects the serial
channel only after the surfaces client starts. The controls mode is still
available for transport testing. This installed-app path needs a completed
Windows installation. The deployment diagnostic has its own boot options,
runtime checks and temporary settings USB.

## Manual launch

Create a private Linux directory using `umask 077` and `lab=$(mktemp -d)`.
Start the ShellWiz CD with `boot.machine(..., windows_apps=True)` and its Windows endpoint at
`$lab/linux-wzf.sock`. Include these arguments on the disposable Windows
QEMU command line, using a distinct socket in the same private directory.

```sh
-device virtio-serial-pci,id=wzfbus \
-chardev "socket,id=wzf,path=$lab/windows-wzf.sock,server=on,wait=off" \
-device virtserialport,bus=wzfbus.0,chardev=wzf,name=org.oswiz.windows.0
```

Wait for `KWL_SURFACE_STARTED` in the Linux serial log and for the Windows
test account to be ready. Run this from the checkout on the Linux host.

```sh
python3 -B media/integration/guest_bridge.py "$lab/linux-wzf.sock" "$lab/windows-wzf.sock"
```

After `WZF1_BRIDGE_READY`, manually run **one** command in the Windows VM
within 120 seconds. Use `oswiz-controls.exe --guest-notepad` for the
temporary Notepad window or `oswiz-controls.exe --guest-notepads` for two independently controlled editors on the private guest desktop. Use `oswiz-controls.exe --guest-port` for the two
native test controls instead. The original no-argument invocation still
supplies only the control fixture over pipes. Each run needs a fresh client.

The bridge connects only to distinct, user-owned Unix sockets in private
directories. It validates each full frame and each input event, with one
request outstanding. It has no authentication or encryption. Trust both
VMs, their supervisor and the host account. The dedicated port is an
explicit setup dependency, not proof of virtualization.

## Multiple windows and smaller updates

The WZA1 mode can publish two independent temporary Notepad clients or
[a local selection of pinned Windows utilities](../windows/surfaces/SELECTED.md).
The Linux client gives each one its own X11 window, label
and close action. Clicks use local client coordinates. Keystrokes update
only the addressed editor. Each change sends the bounding rectangle of
modified RGB pixels. Idle windows do not generate traffic.

All fields are little endian. WZA1 uses these rules.

- Each 12-byte header is `<4sHHHH>` with magic, slot ID, full width,
  full height and `operation << 8 | count`. Count stays fixed at 1–4.
- Initial operation 1 declares slots 1 through count in order. It sends a
  nonempty, 48-byte printable ASCII label padded with zero bytes, followed
  by top-down BGRX pixels. Maximum dimensions are 960 × 640. The Rust
  provider emits 320 × 176 for editors and the actual client dimensions
  for supported utility dialogs.
- Each eight-byte `<HHHH>` event contains ID, kind and two arguments.
  Kind 1 carries a printable ASCII character, Enter or Backspace and zero.
  Kind 2 carries a left click at local x and y. Kind 3 closes the addressed
  editor and requires both arguments to be zero.
- One request is outstanding. Operation 2 repeats the original slot
  dimensions and appends `<HHHH>` for x, y, patch width and patch height
  followed by packed BGRX rows. Four zeros acknowledge no change.
  Operation 3 has zero dimensions, no body and retires the slot. There
  is no remote process launch, resizing or slot reuse.

The bridge and viewer reject malformed frames, mixed protocols and stale
slots. The [diskless deployment check](../windows/setup_diagnostic.md)
uses this protocol with `--multi`. The [X11 client test](check_surfaces.py)
expects a fresh private virtual display and synthetic records.

## Launching from the Linux desktop

For an installed, disposable Windows guest with a matching client and
provider, manually run `OSWIZ.EXE --guest-launcher` in Windows after
`WZF1_BRIDGE_READY`. Only this provider mode offers launches. The bridge
recognizes it from the first packet and takes no additional arguments.
Update the bridge and desktop before using the new tools CD. Older desktops
cannot run the WZL2 launcher. The updated desktop still accepts WZL1 CDs.

- Windows sends exactly one little-endian `<4sHHHH>` announcement
  `(WZL2, 0, 3, 1, 0)` or, on older CDs, `(WZL1, 0, 3, 0, 0)`. The mask
  3 enables both standard aliases. Resize mask 1 permits only Notepad to resize.
  WZL1 windows have fixed pixel dimensions. No windows are open yet.
- Linux opens a free slot with `<HHHH>` containing slot ID 1–4, kind 4,
  alias 1 for Notepad or 2 for Character Map, and zero. The request
  carries no path, command line or file data.
- Windows replies with WZA1 and the requested ID. Flags `0x104` introduce
  the bounded dimensions, 48-byte label and full BGRX image described
  above. All launches are limited to 960 × 640. WZL2 and WZL3 Notepad start at
  exactly 320 × 176. Flags `0x404` with zero dimensions and no payload indicate a
  failed launch. The slot stays free and other windows are unaffected.
- Only one request may be outstanding. Live slots use the same key,
  click and close events as WZA1. Count always means capacity 4, so
  patch flags are `0x204` and close flags are `0x304`. A successful
  close frees the ID for reuse, even after the last window closes.
  The channel stays open for more launches. Shut down Windows through
  the installed guest controls.

### Ending a local launcher session

Only the GuestWiz supervisor inside Linux sends the local viewer a
little-endian `<4sHHHH>` end record `(WZE1, 0, 0, 0, 0)`. It first
checks for a requested shutdown and successful VM exit, then stops the
relay between requests. The Windows provider cannot forward this record.
The viewer requires an active WZL launcher, an exact header and no
pending replies. Success logs `KWL_LAUNCHER_ENDED` and removes the
launcher socket. Unexpected disconnection, a partial request or response,
or an end record during an outstanding request still indicates failure.
Rebuild the viewer and GuestWiz together for clean shutdown reporting.

### Optional WZL3 About Windows lab

Use this variant only in disposable synthetic Windows guests. Build a
separate copy of the Windows provider with the lab flag on Windows x64.

```powershell
rustc --edition 2021 -Dwarnings --cfg oswiz_lab_about media/windows/surfaces/host.rs -o "$env:TEMP\oswiz-controls-about.exe"
```

Stage that provider with its own verified hash and use the matching
bridge and viewer. The normal provider build keeps WZL2. The lab launcher
must announce exactly `(WZL3, 0, 7, 1, 0)` in the same `<4sHHHH>` format.
Mask 7 adds alias 3 for guest-pinned About Windows. The viewer tracks
permissions by requested alias, independent of the window title. About
can be moved and closed locally. Only close is forwarded after launch.
Keys, client clicks and local size changes send no requests to Windows.
The same four slots remain reusable across all three aliases.

The viewer binds exactly one mode-0600 Unix datagram socket in the
current user's private mode-0700 `$XDG_RUNTIME_DIR`. WZL1 and WZL2 use
`oswiz-launch.sock` and accept only a single ASCII byte `1` or `2`.
WZL3 uses `oswiz-launch3.sock` and accepts `1`, `2` or `3`. Extra bytes,
including a newline, invalidate the datagram. An occupied socket path
blocks startup. There is no fallback to another launch socket.

### WZL2 and WZL3 editor resize

Only a live Notepad slot accepts `<HHHH>` containing ID, 5, width and
height. Width must be 320–1152 and height 176–640, inclusive. For example,
maximizing to 1152 × 672 leaves 1152 × 620 below the 52-pixel header.
Restoring the original 360 × 228 window requests 320 × 176 again.

- Success returns `(WZA1, ID, requested_width, requested_height, 0x504)`
  and exactly width × height × 4 bytes of top-down BGRA pixels, with
  no label or patch rectangle.
- Refusal returns `(WZA1, ID, old_width, old_height, 0x604)` with no body.
  The viewer scales the existing image to fit.

During a resize, the decorated viewer clips the old editor at its original
pixel size and fills newly exposed space with the paper color. It coalesces
additional size changes while awaiting Windows. Client clicks during this
transition are dropped to avoid moving the caret to a stale position.
Subsequent clicks and patches use the last acknowledged pixel dimensions
for that slot. Closing it clears both its dimensions and resize permission.

## Limits and checks

The Notepad mode shows the owned EDIT client on a separate Win32 desktop.
The provider never switches the input desktop or accepts an existing PID,
HWND, file path or command. It verifies the new process owns both the
Notepad window and its visible, initially empty EDIT child. It sends
bounded WM_CHAR messages and prints that client after each key. It kills
only the temporary process when the stream ends. Menus, arbitrary windows,
non-ASCII input, pointer selection and persistence are unsupported. Only
the WZL2 and WZL3 launchers support editor resizing.

`WZN1` uses the same fixed-size frames and eight-byte event format as
[WZF1](CONTROLS.md) with ID 1 only. A 320 × 176 BGRX frame opens the
window. Each accepted key produces a frame. A zero-size reply acknowledges
close. A connection cannot change protocols. Existing bridge status markers
use the WZF1 prefix for all modes.

Run the Windows Rust tests from CONTROLS.md. Windows Python can exercise
the relay with socket pairs from `media/integration` using
`python -B -m unittest test_guest_bridge`. On Linux, run
`cd media/integration && python3 -B -m unittest test_guest_bridge test_native_windows`.
Under WSL, set OSWIZ_WIN32_FIXTURE to the trusted compiled fixture for a
live control round trip over both sockets. Tests use synthetic inputs,
including a private Win32 EDIT and synthetic WZN1 frames. They do not
launch Microsoft Notepad. The deployment diagnostic has demonstrated the
driver and two-VM link with the pinned editor in the Windows setup environment.
The [installed LTSC test](../windows/installed_apps.md) exercised a private
desktop with the WZL1 launcher. A second offline test used WZL2 to
resize classic Notepad and edit beyond its initial width from ShellWiz.
The older WZN1 mode was tested with
synthetic frames only.
