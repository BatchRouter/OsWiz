# Accelerated KernelWiz boot

Choose **Boot KernelWiz and hand off to Linux** in **Test in VM**, select a registered Tiny11 build and click **Preview Windows apps**. Leave the terminal open. Open Notepad from the Windows apps panel to start the guest. The panel can queue the request while Windows boots. Shut down Windows from that panel before closing the viewer.

The preview uses a temporary offline Windows Audit Mode Administrator session. Use test data only. On the first run the launcher may ask to create a separate Windows preview disk. The [VM library](../VM-LIBRARY.md) explains disk use, locking, preparation and saved installations. Closing VMWiz ends the RAM-only Linux session.

## What boots

1. QEMU boots a GRUB BIOS CD on a q35 machine under Windows Hypervisor Platform (WHPX). The host checks the entire CD against the supplied digest, including the manifest and payloads.
2. The Rust KernelWiz entry point consumes the Multiboot memory map. It checks the mode-8 desktop payload, Linux boot protocol, memory limits, entry offset and placement of the compressed kernel and initramfs. It builds the Linux boot parameters and identity mapping, then transfers execution to the x86-64 decompressor.
3. Linux owns the four virtual CPUs and the machine after that transfer. KernelWiz does not stay resident. The original mode-4 CD still runs Linux under the KernelWiz monitor using software CPU emulation.
4. The upstream ShellWiz and FileWiz programs run inside the diskless Linux desktop. Mesa llvmpipe performs software rendering. The launcher waits for the real ShellWiz desktop and taskbar before connecting VMWiz. Windows runs in a separate WHPX VM with a virtual VGA adapter.
5. The viewer, SetupWiz panel, individual Windows apps and optional Mac windows have distinct virtio serial ports. The host connects the requested ports in a private local directory before the VM starts. There is no TCP listener, network adapter or shared host folder.

| Mode | Linux display | Windows panel | App surfaces | Fourth port |
| --- | --- | --- | --- | --- |
| Windows preview | Yes | Yes | Yes | Optional approved Mac stream or a read-only Sierra console |
| Installer or dual optical test | Yes | Yes | No | Unused |
| Single Intel EFI test | Yes | No | No | Read-only EFI display |

The host orchestrates the VMs in these modes. These profiles require the matching launcher and ports. A separate [standard QEMU window](../desktop/README.md#standard-qemu-window) can display a standalone desktop or Linux-managed installer previews. Generic VirtualBox boot, bare-metal installation, Windows graphics passthrough and game compatibility are unverified. For Linux GPU rendering the separate [WSL2 preview](FAST.md) skips this boot sequence.

### Full HD desktop

New handoff builds start Xtigervnc at **1920 × 1080**. Rebuild both the
desktop CD and VMWiz. On a large enough screen the initial client area
is exactly 1920 × 1080 pixels. On a smaller desktop VMWiz fits the
guest within the available work area. Resizing uses the same proportions
and coordinate transform for painting and mouse events. Empty margins
stay outside the guest. The viewer still accepts older 1152 × 720 and
1440 × 900 images. The original resident monitor has a fixed framebuffer.

An existing Sierra disc can supply the two installers to an updated
standalone handoff desktop. Set `OSWIZ_INSTALLER_ONLY_SHA256` to the
trusted digest of that whole combined image in the kit launcher. Only
that build receives `--boot-standalone` in the Windows app preview. Both
discs must pass their original pins. The KernelWiz and GRUB files must
match, and all Windows disk, DVD and tools checks still apply. The boot
payload on the older disc is never executed. Leave the variable unset
for the usual single-image boot.

For two read-only installers or a prepared Windows preview with a
separate Sierra console running inside the Linux guest, see
[GuestWiz](../guestwiz/README.md). These experimental modes expose
only the display and serial log to the host.

## Build a standalone CD

Start from an independently verified, desktop-only OsWiz mode-4 CD containing SetupWiz, the app renderers, the Linux virtio console driver and the X11 session. Use a recent stable Rust toolchain, GNU binutils, Python 3.11 or later and pycdlib in the build environment. On Linux, run from the source root with `BASE` and `BASE_SHA256` set to the trusted base and its expected digest.

```sh
rustup target add x86_64-unknown-none x86_64-unknown-linux-musl
DIRECT_MEDIA=1 bash media/build-kernel.sh
rustc --edition 2021 --target x86_64-unknown-linux-musl -C opt-level=3 \
  -C strip=symbols -C panic=abort media/desktop/ports.rs -o out/media/direct/wiz-ports
python3 -B media/direct.py "$BASE" "$BASE_SHA256" out/media/direct/kernelwiz.bin \
  out/media/direct/wiz-ports out/media/direct/KernelWiz-Handoff.iso
```

The author appends a small initramfs overlay and keeps the original applications. It refuses to overwrite a file. Save the verified product digest separately. Build the matching native Windows viewer with `cargo build --release --locked --manifest-path native/vmwiz/Cargo.toml` on Windows.

### Update the Windows app panel in the handoff CD

The optional `--app-overlay BUILD_DIR` argument to `media/direct.py` takes three local Linux binaries built together. It appends a compressed initramfs archive with the new SetupWiz panel, X11 app viewer and window header library. The underlying ShellWiz and FileWiz programs stay in the original archive. Only use a trusted build directory. The ELF checks verify the file type and architecture, and cannot authenticate the build.

On x86-64 Linux, prepare the directory from the repository root with X11 development headers and a Rust toolchain.

```sh
export CARGO_TARGET_DIR="$PWD/out/setupwiz"
cargo build --locked --release --manifest-path media/setupwiz/Cargo.toml
overlay="$CARGO_TARGET_DIR/release"
cc -std=c11 -O2 -Wall -Wextra -Werror -DOSWIZ_WIZ_HEADER \
  media/integration/surfaces.c -L"$overlay" -lwiz_header \
  '-Wl,-rpath,$ORIGIN/../lib' -lX11 -o "$overlay/wiz-surfaces"
python3 -B media/direct.py "$BASE" "$BASE_SHA256" out/media/direct/kernelwiz.bin \
  out/media/direct/wiz-ports out/media/direct/Panel.iso --app-overlay "$overlay"
```

Pin the resulting CD separately. Rebuild a combined Sierra ISO from that CD before using both together. The original, unchanged two-app guest tools work with the updated panel. A [three-app lab build](surfaces/SELECTED.md#private-lab-launcher) requires a new tools digest and its own preview disk. Keep existing disk records and tools unchanged.

## Configure the Windows kit

Keep the existing verified firmware, tools, deployment driver, helper, base CD and library configuration. Place the new CD and viewer in `Advanced/KernelWiz-Handoff.iso` and `Advanced/vmwiz.exe` beside the kit's `media` directory. Pin these files in `OSWIZ_HANDOFF_SHA256` and `OSWIZ_VIEWER_SHA256`. Set `OSWIZ_HANDOFF_PREVIEW=1` to enable the picker. Use a Windows QEMU build with WHPX and local AF_UNIX support.

With the kit environment set, replace `BUILD_DIGEST` with the registered combined ISO SHA-256. These commands start distinct sessions. Use one at a time.

```powershell
python -B media/vm_library.py --preview-apps BUILD_DIGEST --handoff --on-demand
python -B media/vm_library.py --preview-apps BUILD_DIGEST --handoff --preload --warm
```

The second command requires an existing prepared copy keyed by the exact build and tools hashes. The picker can reuse it automatically. Preloading never prepares a new disk.

## View Sierra startup beside Windows apps

For first use, select an Intel Sierra handoff build in **Test in VM**,
keep the KernelWiz handoff option enabled and choose **Sierra + Windows apps**.
The [VM library](../VM-LIBRARY.md) also supports this on the command line.
Choose a Windows app in ShellWiz to request deployment. The same combined
ISO must supply both recovery and the Tiny11 guest on first boot. Use a
private fixed drive with room for installation and the temporary overlay.
Preloading still requires a prepared disk. The recovery console opens
as a compact view below the app list. This leaves names and actions
visible even when Sierra opens last. Once the first Windows app paints,
the console expands on the right. Drag its title bar to reposition it.
The standalone Intel test keeps its larger centered view.

Use the digest of the registered build that prepared the Windows preview for `BUILD_DIGEST`. For `RECOVERY_DIGEST`, use the digest of the entire [combined Sierra ISO](../macos/RECOVERY.md). These can be the same build. Both must contain the same Tiny11 DVD. The recovery build must also contain the exact handoff desktop from the kit.

```powershell
python -B media/vm_library.py --preview-apps BUILD_DIGEST --handoff --preload --warm --intel-recovery RECOVERY_DIGEST
```

The launcher verifies both CDs, the embedded Intel disc and the Sierra volume. It boots KernelWiz from the combined ISO. Windows uses a temporary overlay on the original prepared disk. The launcher checks its original enrollment and tools even when the recovery ISO comes from another build. To defer the Windows boot, replace `--preload` with `--on-demand`. Omit `--warm` if the existing preview disk has never booted Windows Setup.

The **Intel EFI** window shows the live, read-only display of a separate diskless VM using software CPU emulation. Bring it forward from the taskbar if another app covers it. This mode takes the fourth port, so it cannot accept an external Mac feed or relay input. Sierra has reached text-mode restore startup. Graphical Recovery and Mac applications remain unverified.

Choose **Shut down Windows** in the Windows panel. The desktop and Sierra can stay open. Closing the viewer ends the session.

## Build a combined installer

For a new private installer, enable the Windows native Tiny11 builder with `OSWIZ_NATIVE_PACK=1` and `OSWIZ_OPTICAL_LAYOUT=python`. Pass the handoff CD and its pin explicitly.

```powershell
python -B media/builder.py --base-iso Advanced/KernelWiz-Handoff.iso --base-sha256 $env:OSWIZ_HANDOFF_SHA256
```

Select a **regular Tiny11** ISO and the matching Builder report. You can also add a [verified Intel EFI ISO](../macos/INTEL.md), the [original Sierra DMG](../macos/RECOVERY.md) with a configured kit, or an Apple silicon restore image. Choose a fresh local output path. Never publish the combined ISO. The launcher detects handoff media after verification. **Boot installer in VM** opens SetupWiz. With Intel media, **Test both discs** waits for SetupWiz in Linux to request both read-only guests. The host provides both VMs and ends them when the in-guest session stops. Existing saved installations keep their original resume path.

## Test boundaries

The combined first-use test started ShellWiz and the read-only Sierra
console with no Windows disk. A request for Notepad triggered Tiny11
deployment and automatic sign-in to the offline test VM. Notepad appeared
about 411 seconds after the test started. Windows exited with status zero
while Linux and Sierra continued. The check used an automated client on
the VM display. The harness removed its whole test directory afterward.
The normal picker keeps the preview base.

An automated click followed immediately by a burst of keystrokes moved
the Notepad insertion point during typing in that run. A separate prepared
boot opened Notepad in about 65 seconds and showed both lines correctly
with a 220 ms pause after each click. The input ordering issue remains
open. Neither measurement is a guaranteed startup time.

A local WHPX trial reached the native VMWiz window in about 12 seconds. The first Windows Notepad frame arrived about 34 seconds after the on-demand request with a prepared evaluation disk. Timing from key dispatch to the next Linux surface receipt excludes display scanout. Host load, storage and guest setup state affect these measurements.

The dual optical test displayed Windows Setup alongside Intel Sierra restore startup logs. Graphical Recovery and Mac applications remain unverified. Separate synthetic Mac window tests exercised the private stream and button replies while Windows Notepad remained responsive. An IPSW still needs the [Mac companion](../macos/host/README.md) on a compatible Apple silicon Mac. All test media and captures stay private.
