# OsWiz Mac host

This companion runs on a separate Apple silicon Mac. KernelWiz still boots
first on the PC. Its Linux orchestration guest can later open the Mac VM's
desktop through the [Linux viewer](../README.md#open-the-linux-window).
The Mac's native window works independently of that network path. This
tool creates its own bundle, separate from Apple's sample app.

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

"$tool" inspect "$image"
```

The build produces a locally signed executable with only the
[virtualization entitlement](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.security.virtualization).
The inspect command uses [Apple's restore image API](https://developer.apple.com/documentation/virtualization/vzmacosrestoreimage)
to find a supported hardware model and resource limits. It creates no VM.
It complements the [portable digest check](../README.md#inspect-the-restore-image-offline).
A compatible model alone cannot guarantee successful installation.

When ready to provision the VM, run these two commands in order. The
destination's parent must already exist. Installation runs in the terminal.
The native window appears on boot after the installer reports success.

```sh
"$tool" install "$image" "$vm" && "$tool" boot "$vm"
```

Finish Setup Assistant and review the terms in the guest. The app supplies
no automatic responses. It uses [VZMacOSInstaller](https://developer.apple.com/documentation/virtualization/vzmacosinstaller)
with the specified file and never requests a download of the latest restore
image. Apple services may require network access during restore or activation.
The VM uses NAT, a 1600 × 1000 display, USB keyboard and pointer emulation,
and initially targets four CPUs and 4 GiB RAM within framework and image
limits. No host folders, microphone, USB passthrough, SSH service or screen
sharing are configured by this app.

Use the guest's Apple menu to shut down. Closing the
[VZVirtualMachineView](https://developer.apple.com/documentation/virtualization/vzvirtualmachineview)
window requests a graceful stop and waits for the guest. Keep the process
and terminal open until shutdown completes. For another session run
`"$tool" boot "$vm"`. To use the Linux viewer, set up guest Screen Sharing
and host SSH as described in the [companion instructions](../README.md#provision-once-on-the-mac).
Skip the Apple sample installation steps when using this tool.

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

## Checks and current limits

```sh
bash media/macos/host/test.sh
```

On Linux the script checks the entitlement and the unsupported-host guard.
On Apple silicon it also builds, verifies the signature and checks malformed
arguments, missing or linked media, a synthetic invalid IPSW and an incomplete
bundle. No test supplies a valid OS image or starts a VM.

On the development PC, the shell checks passed under Ubuntu 24.04 WSL2 and
tree-sitter-swift parsed both Swift files. This is syntax evidence only.
The macOS SDK build, signing, actual restore and guest interaction remain
unverified. On a Mac, check the guest version using `sw_vers`, confirm
keyboard and pointer input, verify a second boot fails while the first
process holds the lock, then shut down and boot again to confirm persistence.
Apple's [Virtualization sample](https://developer.apple.com/documentation/virtualization/running-macos-in-a-virtual-machine-on-apple-silicon)
documents the underlying restore and launch sequence.
