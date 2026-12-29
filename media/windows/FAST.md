# ShellWiz performance preview

Use this profile to check desktop response, app switching and text input on
a Windows machine. For boot, driver and kernel work, use the regular KernelWiz
profile. You can run that profile with the same app picker.

| Profile | Linux desktop | Windows apps |
| --- | --- | --- |
| Standard boot with `--on-demand` | KernelWiz, nested Linux, software GL | Separate offline WHPX guest started by the picker |
| Add `--fast` | WSL2 Linux, Mesa D3D12, VMWiz | Same provider and isolated guest |
| `--fast --preload` | Same GPU desktop | Starts an existing offline preview as ShellWiz opens |
| Standard boot without either flag | KernelWiz with the original startup sequence | Starts Windows automatically |

The current WSL2 desktop requests a 1920 × 1080 framebuffer. Ship the
updated VMWiz executable and its SHA-256 with this guest script. The
viewer preserves the aspect ratio when the client area is smaller.

The performance preview skips the KernelWiz boot. The GPU accelerates
the Linux applications. TigerVNC still copies changed pixels to the local
viewer. Windows uses a virtual VGA adapter and four WHPX virtual CPUs.
No Windows GPU passthrough, macOS guest, Steam or game compatibility is
implied by a working editor.

The performance preview starts VMWiz at above-normal scheduling priority.
On hosts with at least eight logical CPUs it also gives that priority to
the four-vCPU preview and preparation VMs. These settings last only for
the lifetime of those processes. Other programs keep their own settings.

## Run the kit

Use a trusted local kit, on a machine with WHPX, QEMU, WSL2 and a working
GPU driver. This prototype was tested with an x64 Ubuntu 24.04 WSL2 image
with Mesa D3D12, `glxinfo`, `xkbcomp`, X11 data, D-Bus, Bash, Python 3.12,
coreutils and util-linux. The launcher installs no packages. The desktop
comes from the pinned standalone OsWiz ISO. The kit needs matching
firmware, a verified Tiny11 lab build, the deployment helper and the tools
ISO described in [the VM library](../VM-LIBRARY.md). The kit launchers
set those paths and hashes. For a development kit also set
`OSWIZ_FAST_DISTRO` to your chosen WSL2 distribution and
`OSWIZ_VIEWER_SHA256` to the trusted digest of `Advanced/vmwiz.exe`
built from [VMWiz](../../native/vmwiz). Use native Windows Python.

For a development kit, build the read-only cache once and pin the hash
it prints as `OSWIZ_CACHE_SHA256` in the launcher. Keep the executable,
kit scripts and pins together in a trusted directory.

```powershell
python -B media/windows/fast_pack.py OsWiz.iso $env:OSWIZ_BASE_SHA256 Advanced/desktop.pack
```

```powershell
python -B -u media/vm_library.py --preview-apps $build --on-demand --fast
```

Choose **Open** by Notepad or Character Map in ShellWiz. If no lab disk
exists, the setup action creates a new sparse 64 GiB disk in the private
library. The first boot takes longer. You can use ShellWiz while it runs.
Click **Windows apps** on the taskbar to open more apps or shut down
Windows. Close the viewer to end Linux. To start Windows after shutting
it down, start a fresh session.

The panel opens Windows in Audit Mode as the guest Administrator. Keep
the kit and the disk private and use disposable text. Preview edits,
including unsaved text, are discarded. Windows has no network interface,
shared folders or shared clipboard. Use appropriately licensed media.

## Start Windows in the background

If you expect to use Windows, run the command below with an existing
preview disk. It starts the disposable Windows VM as soon as the ShellWiz
panel is ready. This consumes four virtual CPUs and up to 4 GiB of RAM
even if you stay in Linux. It never deploys a new disk.

```powershell
python -B -u media/vm_library.py --preview-apps $build --fast --preload --warm
```

Use `--warm` only with the independent copy described below. Omit it for
an existing first-boot preview. Choose **Open when ready** to queue the
first app. Or minimize the panel, work in Linux and return to
**Windows apps** when ready. The boot time still counts towards elapsed
time from launcher start. This is a cold VM boot on every run.

## Selected Mac windows

In the VM picker choose **Use WSL2 GPU for previews** and then **Windows +
Mac apps…**. This uses a [separate Mac companion](../macos/transport/README.md)
and a one-use offer. It opens view only unless you explicitly request
[button access](../macos/transport/BUTTONS.md) and approve on the Mac.
The Mac viewer uses its own channel. It can disconnect while Windows
apps and the Linux desktop keep running. The Mac runs elsewhere.

For a private binary input pipe carrying an approved WZM1 stream, append
`--mac` to an on-demand or preloaded preview command. Use the picker for
SSH pairing. A regular console is unsuitable. Rebuild and pin the cache
if it predates the Mac viewer. A Windows-only run needs no Mac.

## Optional one-time first boot

If you already have the offline lab disk, you can advance Windows setup
to its first restart on a private copy. Allow space for another sparse 64 GiB image
plus temporary changes. The first command is a separate operation. It
copies allocated ranges on NTFS, starts the copy without a display or
input, and stops on a guest-requested reset before the first sign-in.
Run it only once for a given build and tools version.

```powershell
python -B -u media/vm_library.py --preview-apps $build --on-demand --fast --prepare-warm
python -B -u media/vm_library.py --preview-apps $build --on-demand --fast --warm
```

Only the new unpublished disk batches guest flushes. If setup is interrupted,
the incomplete directory has no state record and cannot be launched.
After a clean exit with the expected QMP restart event both files are
flushed before publishing the record. A prepared launch still boots a fresh WHPX VM with temporary
changes. No live memory or user session is saved. The original preview
remains available by leaving off both options.

## Isolation and verification

* The launcher uses WSL root only to set up a private mount, network,
  PID, IPC and UTS namespace and a temporary chroot. It binds selected
  system directories read-only, passes the GPU
  device and drops to UID 65534 before reading media or running a desktop
  app. The normal WSL home directories and Windows drives are absent.
  This shares the WSL kernel and GPU driver. Use only a trusted kit and
  distro. It is not a security sandbox for hostile software.
* The host verifies the standalone ISO at startup. The Linux side checks
  the cache digest and embedded ISO identity before decompressing a
  bounded initramfs. It extracts selected regular files into
  memory. It runs the ISO builds of ShellWiz, FileWiz, SetupWiz, the
  window manager, X server and Windows app renderer with WSL system
  libraries. It checks hardware GL in that X session and D3D12 in the
  live ShellWiz process. It fails if either check fails.
* The host streams the cache once over a private pipe. Display, panel
  and app frames then travel over separate channels of the
  child process pipes. No externally listening VNC service is needed.
  The viewer requires binary pipes for `--fast-stdio`. The host checks a
  single fixed app request, the private disk identity, firmware and
  tools. The normal preview uses a temporary disk overlay and copied EFI
  variables. This profile never attaches an installed user VM.
* For timing, distinguish viewer startup, first app boot, subsequent app
  launches, input-to-app-update and display refresh. A small RFB response
  time alone does not establish a frame rate. A marker from ShellWiz on
  WSL2 cannot validate KernelWiz or a standalone installation.
