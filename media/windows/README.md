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

## Setup behavior

The nonbootable FAT12 image is a **guest-only virtual USB**. Do not write it to physical media or expose its root answer file to any other Windows Setup instance. The launcher provides isolation. Windows Setup treats disk identifiers as relative to the machine it sees. The [answer file](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/windows-setup-automation-overview) configures locale, image selection and [UEFI partitions](https://learn.microsoft.com/en-us/windows-hardware/customize/desktop/unattend/microsoft-windows-setup-diskconfiguration-disk-createpartitions) without requesting a disk wipe. It omits [automatic license acceptance](https://learn.microsoft.com/en-us/windows-hardware/customize/desktop/unattend/microsoft-windows-setup-userdata-accepteula), keys, user accounts and auto-login.

The optional [specialize command](https://learn.microsoft.com/en-us/windows-hardware/customize/desktop/unattend/microsoft-windows-deployment-runsynchronous) removes provisioning only for News, Weather, Solitaire and Clipchamp if present. Its best-effort log goes to `%WINDIR%\Panther\OsWiz-apps.log`. LTSC may already omit all four. This leaves Defender, Windows Update, driver servicing, gaming services and runtimes alone. Steam, games and GPU acceleration are untested. Use `--stock` to skip this step.

## Verification

```sh
python3 -B -m unittest discover -s media/windows -v
```

For a separate disposable headless run add `--probe-seconds 360` to the install invocation with a fresh state path. The probe sends only F9 during the initial 25 seconds to trigger optical boot, saves guest frames under that path and stops on timeout or a `stop` file. It disables reboots and may leave an incomplete guest disk. Inspect the frames to determine progress. A running VM alone proves neither license acceptance nor a successful install.
