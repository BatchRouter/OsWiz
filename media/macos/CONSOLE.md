# View an existing Mac guest display from Windows

The Linux desktop inside the OsWiz VM can show a read-only screen from an
already running QEMU guest. This is separate from the [Apple silicon restore
preview](installer_link/README.md) and [individual app windows](transport/README.md).
The screen adapter has no dependency on an IPSW. An Intel VM uses its own
installed x86-64 disk and firmware. A VirtualMac restore image for Apple silicon
cannot substitute for that disk.

## Input and display

The trusted operator supplies a local binary pipe with an ordered sequence
of P6 QEMU screendumps. Use an existing consented display source with access
only to the intended guest. A full desktop can contain sensitive pixels.
Do not connect a job runner, a personal session or an unattended recording
source. Keep the sender and the receiver private. Review the
[terms for the release](https://www.apple.com/legal/sla/) and intended use.

The adapter opens a diskless KernelWiz VM with the trusted desktop CD,
checks its hash and waits for ShellWiz and the Mac window viewer. It sends
one bounded WZM1 window. It does not send input, use a network, open the
source disk or start the source guest. Keep the producer open for the
duration of viewing. End the stream to close the diskless session.
Closing this preview does not shut down the source VM.

In a Windows kit with WHPX tooling, set `QEMU` to the Windows QEMU executable
and use a short local `TEMP` path. Launch the following receiver **on the
right-hand side of a binary pipe** in Command Prompt. Use a desktop CD
containing the Mac viewer. If SetupWiz appears, choose **Use ShellWiz**.
Allow several minutes for desktop startup.

```bat
python -B media\windows\mac_console.py --iso "%ISO%" --iso-sha256 %ISO_SHA%
```

Every input frame starts with ASCII `P6\nWIDTH HEIGHT\n255\n` and exactly
three RGB bytes per pixel. The size limit is 4096 by 3072. Repeated frames
are suppressed and large frames are downsampled to fit 960 by 576. On
slow displays, wait for the viewer to connect before starting the source.
There is no clipboard, key, button, file transfer, or guest account channel.

## Alongside Windows apps

For a saved Windows VM use the same binary pipe with `--mac-console` on
the [installed apps launcher](../windows/installed_apps.md). The Windows
kit can supply the boot media and firmware from its local configuration.
Set the kit environment as described in the [VM library guide](../VM-LIBRARY.md).
Place this command on the receiving side of the pipe in Command Prompt.
Replace `%BUILD_SHA%` with the registered combined image digest.

```bat
python -B media\vm_library.py --apps %BUILD_SHA% --mac-console
```

This mode opens the Windows disk writable. The source supplies only images
and never receives Windows controls. Its display appears in a ShellWiz
window alongside selected Windows apps. The source must already be running.
An interrupted stream does not close Windows. Use the Windows session
panel to shut down. The Mac console and the independent Mac app feed
share a single slot, so choose one for each session.

## Checks

```sh
python3 -B -m unittest discover -s media/windows -p test_mac_console.py
```

The tests use generated pixels and a simulated transport. The console
does not prove an Intel or Apple silicon guest can boot on a particular
host. Keep Apple's restore checks separate.
