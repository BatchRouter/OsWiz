# Windows image deployment inside an OsWiz lab VM

This opt-in path uses the reviewed x64 Enterprise LTSC evaluation image
exported by regular Tiny11 Builder. The source must have one English
`sources\install.esd` at index 1. It is preprocessed before assembly.
The example uses Windows 11 build 26100 and a Windows x64 WHPX host.
The launcher still needs the QEMU and firmware in [the SetupWiz
guide](setup_profile.md). Keep all private images and tools out of Git.

## Install from SetupWiz

Prepare these inputs first.

- A verified combined OsWiz disc and both hashes, taken at build time.
- The [signed x64 vioserial driver files](../integration/GUEST-SURFACES.md#launch-with-the-oswiz-runners)
  from the reviewed driver CD. The builder checks the INF, SYS and CAT pins.
- A fresh absolute path for a **new virtual machine** on a local disk
  with room for a 64 GiB sparse file. No existing VM is eligible.
- An x64 guest helper compiled from this checkout. Only its synthetic test
  binary runs on the PC. The deployment executable belongs inside WinPE.

```powershell
rustc --edition 2021 -Dwarnings --test media/windows/deploy/guest.rs -o "$lab\stage-tests.exe"
& "$lab\stage-tests.exe"
rustc --edition 2021 -Dwarnings -C opt-level=s media/windows/deploy/guest.rs -o "$lab\stage.exe"
$stageSha = (Get-FileHash "$lab\stage.exe" -Algorithm SHA256).Hash
python -B media/windows/whpx.py --setupwiz --control `
    --iso $iso --iso-sha256 $isoSha --dvd-sha256 $tinySha --ovmf $firmware `
    --state $newVM --deploy-new --helper "$lab\stage.exe" --helper-sha256 $stageSha --driver $driver
```

Choose the saved-disk option, enter regional settings and the registered
owner, then review and start the installation inside the VM. Preview mode
does not create a disk. SetupWiz presents progress, with keyboard and mouse
forwarding disabled during image application. Leave the command window
open. Closing the preview during this phase allows the current deployment
to finish, then exits without starting Windows. The launcher prints
progress in either case. An interrupted or failed write can leave a
partial VM. Do not retry deployment into it.

On successful completion the deployment VM shuts down. The next boot
uses the installed disk and its firmware. There is no setup DVD, answer
USB, helper CD, networking or physical disk passthrough. Open **Windows
controls** in SetupWiz for Microsoft's license and account prompts.
Only the registered owner, locale, keyboard, media language and time zone
are preconfigured. Use test data. No credentials are embedded or forwarded
by the deployment process. Normal interactive input goes to the guest
when controls are enabled.

To start the same installation again, use the same hashes and state.

```powershell
python -B media/windows/whpx.py --setupwiz --control `
    --iso $iso --iso-sha256 $isoSha --dvd-sha256 $tinySha --ovmf $firmware `
    --state $newVM --resume --disk-only
```

Use Windows shutdown before ending an interactive session. After first-run
setup, see [selected Windows apps](surfaces/SELECTED.md). The optional
[Mac app handoff](../macos/transport/README.md) is a separate, read-only
channel.

### Start without the installer

Keep the small standalone ShellWiz CD used to assemble the image and
its trusted digest. With a saved VM, the combined image and its embedded
installers can stay offline. Initially verify that the standalone CD contains
the same KernelWiz, guest and GRUB files at build time. A reviewed desktop
update can later change the boot CD and its digest together, provided it
keeps the SetupWiz protocol. Keep both CD hashes and the original Tiny11
hash with the launcher.

```powershell
python -B media/windows/whpx.py --setupwiz --control `
    --iso $desktop --iso-sha256 $desktopSha --install-sha256 $isoSha `
    --dvd-sha256 $tinySha --ovmf $firmware --state $newVM --resume --disk-only
```

The launcher reads and verifies the entire desktop CD. It compares
`--install-sha256` and `--dvd-sha256` with the original installation
record when locking the disk. Those pins identify the installation.
They do not validate absent media or authenticate a modified VM disk.
The host operator must supply the trusted desktop digest independently.
Only a payload-free ShellWiz CD is accepted in this mode.

## Deployment boundary

The host exclusively creates private [state](setup_state.md) and a one-time
marker in the first block of the otherwise empty disk. Only that disk is
attached as a hard drive. A private settings USB starts the deployment
helper from a read-only CD. The helper requires Windows PE on X:, a named
VM port, one install image, unoccupied target letters, and a 64 GiB disk 0
with the matching random marker and an otherwise empty first 4 KiB.
The marker guards against mistakes. It does not authenticate a hostile
hypervisor or a compromised Windows image. Use trusted inputs.

DiskPart creates GPT partitions without a clean command. DISM applies
the compact image and adds the pinned driver to the offline system.
A limited OOBE answer is written to Panther with `HideEULAPage=false`.
BCDBoot creates the EFI loader. REAgentC registers the recovery image.
Success requires ordered guest acknowledgements, normal VM shutdown and
a GPT header on the new disk. These steps alone do not prove first boot.

Microsoft documents [image application](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/capture-and-apply-windows-using-a-single-wim?view=windows-11),
[offline drivers](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/add-and-remove-drivers-to-an-offline-windows-image?view=windows-11),
[Panther answer files](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/windows-setup-automation-overview?view=windows-11)
and [Windows Welcome license display](https://learn.microsoft.com/en-us/windows-hardware/customize/desktop/unattend/microsoft-windows-shell-setup-oobe-hideeulapage).

## Reproducible offline lab check

The separate operator command below explicitly creates and provisions a
new saved test disk. Use a synthetic owner and a private, new evidence
directory. It records screens during setup, then boots the disk through
a temporary write overlay in SetupWiz for eight minutes without sending
any inputs to Windows. It has no argument for testing an existing personal
installation. Inspect the paired captures for the actual result. A video
acknowledgement alone is insufficient to identify first-run setup.

```powershell
python -B media/windows/deploy_new.py --deploy-new --check-boot `
    --iso $iso --iso-sha256 $isoSha --dvd-sha256 $tinySha --ovmf $firmware `
    --driver $driver --helper "$lab\stage.exe" --helper-sha256 $stageSha `
    --owner "OsWiz Lab" --state $freshLabVM --evidence $newEvidence
```
