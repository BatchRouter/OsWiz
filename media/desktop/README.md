# Linux desktop payload

This is the RAM-only Linux payload for the KernelWiz guest. The archive by
itself boots Linux and is useful for a control run. Only the enclosing
KernelWiz boot demonstrates the nested path.

## Standard QEMU window

The optional `--linux-display` build adds Linux drivers, Xorg and input
support to the [handoff CD](../windows/HANDOFF.md#build-a-standalone-cd).
With no display port, the Linux desktop uses the QEMU q35 standard VGA
card and its PS/2 keyboard and mouse. No VMWiz, network, host folder or
display socket is needed. The existing launcher still selects Xtigervnc
over its private port. Both use the same installed Wiz programs. Graphics
remain software-rendered. Other VM chipsets and laptops are untested.

1. Prepare these Ubuntu 24.04 amd64 packages in a private directory,
   using the package names below as filenames with a `.deb` suffix.
   Check them against a trusted Ubuntu package index. The staging script
   also checks every package against a fixed SHA-256 digest.

   | Package | Version |
   | --- | --- |
   | `linux-modules-6.8.0-163-generic`, `linux-modules-extra-6.8.0-163-generic` | 6.8.0-163.163 |
   | `xserver-xorg-core` | 2:21.1.12-1ubuntu1.9 |
   | `xserver-xorg-input-evdev` | 1:2.10.6-2build3 |
   | `libevdev2` | 1.13.1+dfsg-1build1 |
   | `libmtdev1t64` | 1.1.6-1.1build1 |
   | `libudev1` | 255.4-1ubuntu8.19 |
   | `libxcvt0` | 0.1.2-1build1 |

2. With absolute Linux paths, run
   `bash media/desktop/stage-display.sh "$PACKAGES" "$BUILD/display"`.
   Use a new directory on a filesystem that supports Unix permissions.
   The script uses `dpkg-deb`, `tar` and `zstd` without installing packages.
3. Add `--linux-display "$BUILD/display"` to `media/direct.py`. The builder
   checks the Linux kernel and all 15 extracted files. For two previews,
   also follow [Read the installers from the boot DVD](../guestwiz/README.md#read-the-installers-from-the-boot-dvd).
   Keep the combined image private. Verify its entire SHA-256 against the
   trusted build result before booting.
4. On a WHPX host, run the following from the image directory. Supply the
   verified ISO filename. The standard VGA option is required. Leave the
   virtual machine diskless and keep the DVD attached.

```sh
qemu-system-x86_64 -no-user-config -nodefaults -no-reboot -machine q35 \
  -accel whpx -cpu host -smp 6 -m 8192 -nic none -device VGA \
  -display sdl -monitor none -serial null -boot order=d,strict=on \
  -drive media=cdrom,format=raw,if=ide,index=2,readonly=on,file=OsWiz.iso
```

Click inside the VM for input. Use **Ctrl+Alt+G** to release it and
**Ctrl+Alt+F** to toggle fullscreen. Choose **Stop session** to leave
the previews. Double-click **Home** to open FileWiz. Closing QEMU loses
the RAM-only desktop. For diagnosis, replace `-serial null` with
`-serial stdio` in a private terminal. Look for `OW_VGA_READY` after
the 1920 × 1080 check and `KWL_DESKTOP_READY` after ShellWiz maps its
desktop and taskbar. These markers say nothing about guest boot progress.
The VGA session uses a 1:1 scale for Linux and Windows app headers.
For a prepared Tiny11 disk and live application windows see
[GuestWiz application launch](../guestwiz/README.md#open-windows-apps-in-qemus-own-window).

## Build the Linux desktop payload

Build in an Ubuntu 24.04 amd64 lab with a private `LAB` directory. The builder
reads only already staged dependencies and system packages. No package is
installed or downloaded. It requires the following inputs.

* `$LAB/real/xruntime/root` from the existing real-display staging step.
* Set `REAL_STAGE` to a new private directory containing the extracted
  `usr/` tree from both original Debian packages. Use `dpkg-deb -x` on
  each package into the same empty parent and set `REAL_STAGE` to its
  `usr` directory. Do not run installer scripts. Both app binaries are checked again.
* [ShellWiz v0.1.19](https://github.com/BatchRouter/ShellWiz/releases/tag/v0.1.19)
  at `c4bd0e8e0871024adcb4edf2a2fa1612dd0b65bb` has Linux x64 package SHA-256
  `74e67c6f1e3ef067845557544ac128fc11e4822bc6063385cdc284dedadedea5`
  and executable SHA-256 `16bd1fdab05b9d227b77afc56468179b1c97b33de67b77aa107c5b840d3fcb17`.
  [FileWiz v0.3.0](https://github.com/BatchRouter/FileWiz/releases/tag/v0.3.0)
  at `d270b8953dac29da112fd675852ab4e34c876a7c` has Linux x64 package SHA-256
  `c932187f552c310acd23a6cb1a793c307f390b634589467cdfd03218da3104cd`
  and executable SHA-256 `d4965dce2cc2a283985832c6f7ee8af8006a92c0c7b045300db67d3a9b94f66a`.
  Keep the standalone FileWiz executable and desktop entries even though
  this ShellWiz version also embeds FileWiz in its own file browser.
* The [ShellWiz v0.1.18 preview](https://github.com/BatchRouter/ShellWiz/releases/tag/v0.1.18)
  Linux x64 package has SHA-256 `3fc002e48aedef8b081d9fedb4fe99b48e3e75cc524d664d13e947304add63c8`.
  Its `usr/bin/shellwiz` has SHA-256 `8bbb02ff34d635be1b5db766cbfcd6f8163d4f020ed00f83ceae8db635ccc0aa`.
  The [FileWiz v0.2.2 release](https://github.com/BatchRouter/FileWiz/releases/tag/v0.2.2)
  Linux x64 package has SHA-256 `64a1e2bbd0b015d1ebccc417fd42ec11ab26bd181853691c82c8372c986b096f`.
  Its `usr/bin/filewiz` has SHA-256 `385635addcdfa58ce7414b6d10980276bf0df091615be78e080e10c33b9a66d5`.
  The earlier FileWiz pin in `scripts/wiz-dev.json` remains supported.
* The [ShellWiz v0.1.17 Linux x64 prerelease](https://github.com/BatchRouter/ShellWiz/releases/tag/v0.1.17)
  ships `shellwiz-linux-x64.deb` with SHA-256
  `8f5933bf960b8e935406f5a5d3f234c2ab0ee3a520b9d3a88240c842da872f7d`.
  Verify this before extraction. Its `usr/bin/shellwiz` has SHA-256
  `1435e9e87bf890e828924716f7006ad499b806489526b8dec47e895725c3d7cb`.
  The two older lab artifacts still work, including [PR 123](https://github.com/BatchRouter/ShellWiz/actions/runs/52141576658)
  at `d8e2bf2b5bdd653de59d83d9956a8f8bf9c2386e` (package SHA-256
  `b664cfa6d2e18985f330480d4b0494b4debe6b9277624c8ab522584ea7650991`)
  and the earlier `78903589` candidate from `scripts/stage-real.sh`.
  The version string alone cannot distinguish these builds. Rebuild the
  desktop ISO to change the embedded executable. Previously authored
  combined images retain the payload they were built with.
* The pinned static x86-64 BusyBox at `$LAB/alpine/busybox`, Ubuntu Mesa
  llvmpipe with GLX and EGL, DejaVu, the X11 runtime, D-Bus, Python 3 and
  a C compiler. X11 headers can be system headers, the private extracted
  headers under `$LAB/mesa/root/usr/include`, or `OSWIZ_X11_HEADERS`.
  Only use trusted binaries. The builder uses `ldd` to resolve their libraries.

The output path must be new. With identical compiler and staged/system
files, the sorted newc archive and gzip header are deterministic. Lab-only
inputs vary between Ubuntu updates. A public release would also need to
supply applicable package notices and corresponding source.

```sh
work=$(mktemp -d /var/tmp/desktop.XXXXXXXX)
bash media/desktop/build.sh "$work/desktop.cpio.gz"
bash media/desktop/test.sh "$work/control.png"
```

The test builds its own base archive and runs the extracted session under
Bubblewrap with a new PID namespace, a private display, no network and an
empty synthetic home. Its PNG is a **userspace control**, so its memory
and storage widgets can reflect the build environment.

The production builder accepts optional trusted directory overlays
`OSWIZ_DISPLAY_OVERLAY` and `OSWIZ_REMOTEAPP_OVERLAY` containing regular
files under `usr/`. The former must supply `usr/local/bin/wiz-link`.
The guest starts that helper on display `:71` after X11 is ready. The
session uses a Unix-only display socket and never opens a TCP listener.
Run only in the disposable guest. The bridge and shell run as guest root.

The display helper uses the XTest, XFixes and XDamage headers and libraries.
Include `libxdamage-dev` in the build environment. Link version 2 sends
the current XFixes shape separately. KernelWiz clips it at screen boundaries
and redraws it from a clean backing buffer on tablet events. The guest
uses XDamage regions for capture with periodic full refresh. It still
submits a full buffer and the monitor compares the pages. Version 1 keeps
the original in-frame cursor. The link needs a trusted, single-vCPU guest.

On one QEMU TCG test, a 12-move replay at 1152×720 measured a median of
633 ms with the old link and 63 ms with version 2. Both used the same
ShellWiz 0.1.18 and FileWiz 0.2.2 builds. The slowest move still took
610 ms. The timer covered QMP tablet injection until a screen dump showed
changes at both old and new cursor positions. It includes the capture cost.
Desktop startup took 73 and 90 seconds respectively. App rendering and
Windows guest performance need their own measurements.

The v0.1.19/v0.3.0 desktop also passed a diskless session with KernelWiz
under TCG and Tiny11 PE under WHPX. ShellWiz mapped its desktop and
taskbar. The Windows session panel minimized as the two editor windows
arrived. The test compared text pixels on both displays, closed one editor
and typed into the other. The simultaneous Mac input stream contained
synthetic Swift frames. A separate resume test used a temporary Windows
disk overlay and a private copy of UEFI variables. First-run setup appeared
inside the session panel. F12 returned from the larger controls view, and
ACPI shutdown succeeded. This does not test signed-in application launches.

For a **direct Linux control** with the existing local demo kernel and
QEMU binaries, use the following command. The VM has no disk or network.
The session stays running after the proof, so stop the control after
`KWL_DESKTOP_DONE`. Allow a few minutes on TCG.

```sh
out/demo/qemu-local -accel tcg -cpu Nehalem -m 1024 -smp 1 \
    -no-user-config -nodefaults -display none -serial stdio -monitor none \
    -no-reboot -nic none -kernel out/demo/vmlinuz -initrd "$work/desktop.cpio.gz" \
    -append 'console=ttyS0,115200 quiet panic=-1 rdinit=/init'
```

`KWL_DESKTOP_READY` requires both ShellWiz Desktop and ShellWiz Taskbar to
be viewable X11 windows. `KWL_DESKTOP_DONE` follows a successful capture
of the composited 1152×720 root, a check for nonuniform pixels across the
wallpaper and bottom strip, and a SHA-256 digest of `/tmp/desktop.ppm`.
The screenshot stays in guest RAM. These checks do not prove that the
outer framebuffer or keyboard and pointer transport are working.

## Optional Windows and macOS companion windows

One desktop can include the RFB clients and both individual window clients.
Set `OSWIZ_SURFACES=1 OSWIZ_MAC_WINDOWS=1` when invoking
`media/display/build.sh`, and keep `OSWIZ_VIEWER_ROOT` enabled for the
desktop build. KernelWiz identifies the Windows and Mac RFB channels by
PCI slots 10 and 11. Slots 12 and 13 select the respective individual
window protocols. Each OS has one active channel. The guest suppresses the
corresponding full-screen viewer launcher for an app channel. Checking the
same ISO in different modes still requires separate VM launches.

On Ubuntu 24.04 amd64 the explicit preparation step downloads the pinned
TigerVNC viewer package and missing dependencies using the existing signed
APT indices. It only extracts files into a new private directory. The image
builder checks the executable digest and copies its ELF dependencies.

```sh
bash media/desktop/prepare-viewer.sh "$work/viewer"
export OSWIZ_VIEWER_ROOT="$work/viewer/root"
bash media/desktop/test.sh "$work/viewer-control.png"
# For the actual guest, point OSWIZ_DISPLAY_OVERLAY at the staged usr/ tree
# containing both usr/local/bin/wiz-link and usr/local/bin/wiz-console.
bash media/desktop/build.sh "$work/desktop-viewer.cpio.gz"
```

Viewer builds add Windows and macOS shortcuts to both ShellWiz Start and
the synthetic desktop. Each shortcut runs `/usr/bin/wiz-companion` with
one argument, either `windows` or `macos`. Each companion opens in its
own normal 1030×580 window, clear of the taskbar and shortcut icons.
TigerVNC 1.13.1 uses scrollbars for larger remote displays. Clipboard
exchange, primary selection exchange and remote resizing are disabled.
Without `OSWIZ_VIEWER_ROOT`, the builder omits both shortcuts and the viewer.

After `KWL_DESKTOP_DONE`, the session starts the optional `wiz-console`
helper when the monitor link is running. It waits up to three seconds for
`/run/wiz/windows.sock` and opens the Windows preview automatically if
available. The local Windows socket uses RFB security type None.
`KWL_WINDOWS_VIEWER_STARTED` records process launch. See `/tmp/viewer.log`
for connection details.

The macOS shortcut connects to `/run/wiz/macos.sock` only on request.
It uses VncAuth with TigerVNC's interactive password prompt. The launcher
does not supply a password. Connection details go to `/tmp/macos-viewer.log`.
Neither shortcut accepts a hostname or port. If a socket is absent, the
launcher displays an offline message immediately. Closing a viewer does
not trigger automatic reconnection. The KernelWiz bridge accepts one connection per channel. Restart the
desktop after disconnecting. A persistent external socket in a direct
Linux session can instead be reopened from its shortcut.

With the viewer enabled, the Bubblewrap test uses two private synthetic
TigerVNC servers. It checks automatic preview, double-clicking each real
ShellWiz shortcut, the VncAuth prompt without entering credentials, the
offline dialog after socket removal and the absence of TCP listeners.
It does not boot Windows or macOS. The viewer adds about 33 MiB compressed
and 83 MiB unpacked. Allow enough guest memory for the larger archive.
