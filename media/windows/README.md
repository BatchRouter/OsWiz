# Windows guest media

This Linux helper runs **inside the orchestration layer** or as a separate Linux control. KernelWiz and its Linux guest need a working hypervisor path, SDL display, storage and enough RAM before they can use it. It does not install either outer layer. No Windows binaries or credentials ship here.

## Run

Use a trusted local x64 Windows 11 ISO, the matching published SHA-256 from the distributor, a private Linux filesystem with room for an 80 GiB sparse disk, Python 3.11+, QEMU x86-64 with SDL, swtpm and the Microsoft-enrolled OVMF firmware pair. Check edition and image index against your license. The English US Windows 11 Enterprise LTSC 2024 Evaluation ISO uses index 1 for the standard edition and 2 for N. Microsoft describes its [evaluation terms and limitations](https://www.microsoft.com/en-us/evalcenter/evaluate-windows-11-enterprise).

From the repository root, supply the paths and digest through the variables below. `STATE` must be a **new directory** in a trusted, private parent. Never point it at a previous install. The example uses KVM and the host CPU. Omitting `--kvm` selects slow TCG with a Nehalem CPU for boot diagnostics. It does not certify Windows 11 CPU compatibility.

```sh
python3 -B media/windows/guest.py --install --kvm --state "$STATE" \
  --iso "$ISO" --sha256 "$SHA256" --ovmf "$OVMF" --image-index 1 --locale en-US
```

Press a key in the guest when the DVD boot prompt appears. Read and decide on the Microsoft license terms yourself. Setup may request a product key, edition confirmation or account details. No network adapter is present. Any activation, sign-in or setup step that requires connectivity remains unavailable. No hardware, account or licensing checks are bypassed. After a successful install and a normal Windows shutdown, start the guest without the setup media.

```sh
python3 -B media/windows/guest.py --boot --kvm --state "$STATE"
```

Keep the entire state directory private and together, including the TPM state and UEFI variables. Each installation generates its own state. The runner never deletes old state or attaches a host disk, share or network adapter. It checks the input digest, uses raw file formats and gives Setup a newly created virtual disk 0. Keep ISO and firmware files immutable during use. Run the helper as a regular user.

Use `--vnc-socket` with either `--install` or `--boot` for a local RFB viewer in place of SDL. Connect to `$STATE/screen.sock` from the same Linux account. QEMU listens only on that Unix socket (0600 inside the private guest directory). This grants full guest screen and input access without a VNC password. Keep the socket private. For a live session omit `--probe-seconds`. A bounded probe can also use this socket but will still terminate when the timer expires.

## Embedded DVD

When the trusted outer ISO stores the Windows DVD as a contiguous raw extent, pass its byte offset and length from the verified image layout. Supply the digest of the **inner DVD** and the packaged answer file. The runner checks sector alignment, bounds and SHA-256 on the same open file descriptor QEMU inherits. QEMU sees only that read-only slice as its DVD. No separate Windows ISO is extracted. The entire supplied FAT image must match the generated profile, including index, locale and `--stock` selection. The verified bytes are copied into private guest state.

```sh
python3 -B media/windows/guest.py --install --state "$STATE" --ovmf "$OVMF" \
  --iso "$OUTER_ISO" --iso-offset "$DVD_OFFSET" --iso-length "$DVD_LENGTH" \
  --sha256 "$DVD_SHA256" --answer "$ANSWER_IMG" --vnc-socket --setup-preview
```

`--setup-preview` runs the same DVD boot probe without a timer. It retains only the latest `preview.ppm`, disables reboot, and stops when `$STATE/stop` appears. Use a fresh state directory for a full installation without either probe flag.

## Setup behavior

The nonbootable FAT12 image is a **guest-only virtual USB**. Do not write it to physical media or expose its root answer file to any other Windows Setup instance. The launcher provides isolation. Windows Setup treats disk identifiers as relative to the machine it sees. The [answer file](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/windows-setup-automation-overview) configures locale, image selection and [UEFI partitions](https://learn.microsoft.com/en-us/windows-hardware/customize/desktop/unattend/microsoft-windows-setup-diskconfiguration-disk-createpartitions) without requesting a disk wipe. It omits [automatic license acceptance](https://learn.microsoft.com/en-us/windows-hardware/customize/desktop/unattend/microsoft-windows-setup-userdata-accepteula), keys, user accounts and auto-login.

The optional [specialize command](https://learn.microsoft.com/en-us/windows-hardware/customize/desktop/unattend/microsoft-windows-deployment-runsynchronous) removes provisioning only for News, Weather, Solitaire and Clipchamp if present. Its best-effort log goes to `%WINDIR%\Panther\OsWiz-apps.log`. LTSC may already omit all four. This leaves Defender, Windows Update, driver servicing, gaming services and runtimes alone. Steam, games and GPU acceleration are untested. Use `--stock` to skip this step.

## Verification

```sh
python3 -B -m unittest discover -s media/windows -v
```

For a separate disposable headless run add `--probe-seconds 360` to the install invocation with a fresh state path. The probe sends only F9 during the initial 25 seconds to trigger optical boot, saves guest frames under that path and stops on timeout or a `stop` file. It disables reboots and may leave an incomplete guest disk. Inspect the frames to determine progress. A running VM alone proves neither license acceptance nor a successful install.

## Persistent installation from a private OsWiz ISO

On Linux, use the private OsWiz ISO and an independently trusted SHA-256 of the **Windows DVD embedded inside it**. Set `STATE` to a new directory in a private Linux parent. The wrapper reads the DVD location and setup profile from the disc, checks the packaged answer image, and starts the interactive guest with automatic reboots enabled. The guest runner verifies the DVD range before creating the virtual disk. Only the small answer volume is staged temporarily.

```sh
python3 -B media/windows/install_from_disc.py --install --iso "$OUTER_ISO" \
  --sha256 "$DVD_SHA256" --state "$STATE" --ovmf "$OVMF"
```

SDL and TCG are the defaults. Add `--kvm` for hardware acceleration or `--vnc-socket` for the private display socket. Press a key at the first optical boot prompt and review the license terms yourself. This command has no probe timeout. Keep the VM state after shutdown. For subsequent boots use `python3 -B media/windows/guest.py --boot --state "$STATE"` with the same acceleration and display options.

## Open persistent Windows from ShellWiz

Use two Linux terminals on the same host and account. In both, set `OUTER_ISO` to the trusted OsWiz ISO and `STATE` to a short absolute path under a private Linux directory. Keep the first terminal running until Windows shuts down normally. The two VMs run separately and share only the display and input stream.

**First installation.** In terminal one, set `DVD_SHA256` to the trusted digest of the embedded Windows ISO and `OVMF` to the firmware directory. Use a new state path.

```sh
python3 -B media/windows/install_from_disc.py --install --iso "$OUTER_ISO" \
  --sha256 "$DVD_SHA256" --state "$STATE" --ovmf "$OVMF" --vnc-socket --wait-viewer
```

**Later boots.** In terminal one, use the existing state after installation. No Windows DVD, answer file or firmware template is attached again. Append `--kvm` to the Windows command in both cases if using KVM.

```sh
python3 -B media/windows/guest.py --boot --state "$STATE" --vnc-socket --wait-viewer
```

**For either command**, wait for the exact line `OSWIZ_WINDOWS_WAITING` before starting terminal two. Socket creation alone is too early. If the Windows helper exits first, inspect its error. Launch the desktop and open **Windows** in ShellWiz.

```sh
python3 -B media/boot.py "$OUTER_ISO" --windows-socket "$STATE/screen.sock"
```

The Windows CPU starts when QEMU reports [VNC_INITIALIZED](https://github.com/qemu/qemu/blob/v8.2.2/qapi/ui.json#L718-L742). Terminal one prints `OSWIZ_WINDOWS_CONNECTED` after the guest resumes. The helper sends no keys. Focus the viewer, respond to the first DVD boot prompt and review the license and account screens yourself. Wait mode runs only once per launch and cannot be combined with a disposable probe or preview. Closing the viewer or desktop leaves the persistent VM running. Use Windows shutdown before closing its terminal.
