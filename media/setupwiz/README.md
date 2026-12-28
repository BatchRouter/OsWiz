# SetupWiz inside OsWiz

The **media builder** runs on the PC that creates the ISO. The **installer UI**
runs inside the booted Linux guest. Keep the two programs separate. On this
lab's Windows host, the only interactive window required at boot is the
OsWiz QEMU display.

## Build the guest UI

On Ubuntu x86-64, use the same Rust toolchain as ShellWiz and the pinned
DesignWiz dependency. The app uses X11, software OpenGL and the shared
Inter typeface. It has no Python or Windows GUI dependency.

```sh
cd media/setupwiz
cargo test --locked
cargo build --locked --release
export OSWIZ_SETUPWIZ="$PWD/target/release/setupwiz"
```

When using a custom Cargo target directory, point `OSWIZ_SETUPWIZ` at the
actual executable there. Follow [the desktop build](../desktop/README.md)
with the display and companion overlay enabled. Build a fresh desktop CD.
The optional executable changes only the resulting Linux initramfs. Keep
the regular desktop CD for interactive VNC or individual app tests.

Create a new private combined ISO using `media/builder.py` and the trusted
desktop CD digest. Choose the [Tiny11](../windows/slim/TINY11.md) DVD
and matching build report. To include a Mac, supply a compatible IPSW and
its independently obtained SHA-256. Keep all private images and keys out
of the repository.

## Boot the installer VM

Use Windows x64, WHPX, QEMU for Windows, Python 3.11+ and the pinned
development OVMF pair from `media/uefi.py`. From the repository root:

```powershell
python -B media/windows/whpx.py --setupwiz --iso $PrivateIso `
  --iso-sha256 $CombinedHash --dvd-sha256 $Tiny11Hash --ovmf $FirmwareFolder
```

The launcher verifies the complete image and every manifest payload before
booting. The desktop runs on the simulated CPU through GRUB, KernelWiz and
Linux. The session launches SetupWiz inside ShellWiz. A separate Windows VM
starts on the host's hardware virtualization service only after review.
It reads the original byte range from the same disc. Windows has no network
interface, shared folders, host disks or visible VM window of its own.

* **Preview only** boots the Windows DVD without an installation disk.
* **Use a temporary virtual disk** creates a fresh sparse 64 GiB file and
  an answer USB in the private session directory. The settings specify a
  registered owner, regional format, keyboard and time zone. They do not
  create a login or include a password, product key or license acceptance.
  The Windows display language is the one present in the image. Nothing
  persists after a normal session exit. Ensure space for disk growth.
* **Use ShellWiz** dismisses setup and leaves the RAM-only desktop running.
  Booting the ISO alone without the host's private console is also possible
  on the supported simulated CPU. The Windows test is then unavailable.
* **macOS** is skipped when there is no Mac restore log. The separate
  [Apple host workflow](../macos/host/README.md) requires compatible Apple
  silicon. A connected guest can read an explicitly supplied local log
  via `OSWIZ_MAC_EVENTS`. The VM harness does not mount host files or forward
  this log automatically. Apple displays its own video locally on that Mac.

This is a live VM test, with no persistent installer for a physical machine.
A license, account or other interactive Windows screen is a stopping point
in the current read-only preview. Closing the preview is safe. Powering
off the VM or host abruptly may leave local temporary files.

## OWS1 private console

The guest talks only to `/run/wiz/windows.sock`. KernelWiz routes its bytes
through the existing virtio console. The Windows helper connects to QEMU's
AF_UNIX socket in a private temporary directory. The greeting is `OWS1` and
one byte of flags. Bit 0 allows a fresh disk, bit 1 starts the diskless test
automatically. Evidence runs never permit a disk. The guest sends one JSON
line of at most 4096 bytes. Only the preview or temporary profile schema is
accepted. The helper supplies no path or command from the guest to QEMU.

Replies consist of a type byte, a little-endian 32-bit length and a body.
`S` is a bounded stage event and `P` is a PNG of the Windows framebuffer.
At most one image awaits an `F` acknowledgment. `X` ends the session. No
keyboard or mouse input is forwarded. Only the initial UEFI DVD boot
prompt receives F9. The boot progress counts four real checks. It does
not estimate a percentage of the Windows installation.

For automated evidence, pass `--evidence NEW_DIRECTORY`. This starts the
diskless preview headlessly, saves both displays and a serial transcript,
and requires a decoded frame in the guest. Use `--dvd FILE` only as an
explicit control when comparing a desktop-only ISO to the combined one.
Inspect the display captures to identify which OS screens were reached.
