# One classic Windows application in a ShellWiz window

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
temporary Notepad window. Use `oswiz-controls.exe --guest-port` for the two
native test controls instead. The original no-argument invocation still
supplies only the control fixture over pipes. Each run needs a fresh client.

The bridge connects only to distinct, user-owned Unix sockets in private
directories. It validates each full frame and each input event, with one
request outstanding. It has no authentication or encryption. Trust both
VMs, their supervisor and the host account. The dedicated port is an
explicit setup dependency, not proof of virtualization.

## Limits and checks

The Notepad mode shows the owned EDIT client on a separate Win32 desktop.
The provider never switches the input desktop or accepts an existing PID,
HWND, file path or command. It verifies the new process owns both the
Notepad window and its visible, initially empty EDIT child. It sends
bounded WM_CHAR messages and prints that client after each key. It kills
only the temporary process when the stream ends. Menus, arbitrary windows,
non-ASCII input, pointer selection, persistence and resize are unsupported.

`WZN1` uses the same fixed-size frames and eight-byte event format as
[WZF1](CONTROLS.md) with ID 1 only. A 320 × 176 BGRX frame opens the
window. Each accepted key produces a frame. A zero-size reply acknowledges
close. A connection cannot change protocols. Existing bridge status markers
use the WZF1 prefix for both modes.

Run the Windows Rust tests from CONTROLS.md. On Linux, run
`cd media/integration && python3 -B -m unittest test_guest_bridge test_native_windows`.
Under WSL, set OSWIZ_WIN32_FIXTURE to the trusted compiled fixture for a
live control round trip over both sockets. Tests use synthetic inputs,
including a private Win32 EDIT and synthetic WZN1 frames. They do not
launch Microsoft Notepad. The deployment diagnostic has demonstrated the
driver and two-VM link with the pinned editor in the Windows setup environment.
The installed LTSC private desktop path still needs its own live test.
