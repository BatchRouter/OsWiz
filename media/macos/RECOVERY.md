# Boot the Intel Sierra restore environment

This is a diskless experiment for an older x86-64 image. It boots Apple's
original loader and Darwin kernel and reaches restore startup. The last
confirmed screen is a verbose log. There is no confirmed graphical Recovery
session, usable Mac desktop, persistent installation or Mac app handoff.
For the separate Apple silicon IPSW path see [Mac host](README.md).

## Local results

| Test | Result |
| --- | --- |
| Bare read-only HFS+ on USB or optical media | UEFI opened the files. Darwin waited for its root device. |
| GPT using 2048-byte logical sectors on a second AHCI DVD | Darwin 16.7.0 found the partition, mounted OS X Base System and started launchd. |
| Rust loader with verbose console | The restore process made temporary RAM disks and started services. The standalone run stayed in text mode through 200 seconds. There were startup warnings including disk alignment errors. |
| Combined private ISO | The two live SetupWiz panels showed the Tiny11 language picker and Intel restore boot messages. The progress bar checks display connectivity. |
| Compiled loader and tests in CI | Only code and synthetic data are eligible for hosted checks. All guest boot evidence stays local. |

The Windows host starts three separate QEMU processes. KernelWiz hands
control to Linux in the desktop VM. Linux runs ShellWiz and SetupWiz. The
desktop and Windows DVD use WHPX. Only the Sierra test uses CPU emulation
with QEMU TCG, two Penryn vCPUs and 2 GiB RAM. It has no network or install
target. Its optical drives expose the Intel ISO and a second read-only
range entirely inside that ISO. The same bytes back both views.

The [Rust UEFI application](recovery-loader/src/main.rs) needs QEMU TCG.
It loads OpenHfsPlus, publishes a clock and console interfaces, selects
a unique read-only volume of the tested size and invokes the original
`System/Library/CoreServices/boot.efi`. OVMF and per-run UEFI variables
come from the local preview kit. The guest files are unchanged.

The [XNU clock code](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/osfmk/i386/tsc.c)
and [QEMU's TCG CPU model](https://github.com/qemu/qemu/blob/master/target/i386/tcg/system/misc_helper.c)
informed the fixture's bus clock calculation. The divisor is specific to
the tested model. The [IOKit root selection code](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/iokit/bsddev/IOKitBSDInit.cpp)
explains why passing firmware file access alone was insufficient.
The test used QEMU 11.2.0 on Windows. The CPUID guard prevents accidental
use of the loader on other platforms. It cannot authenticate a VM.

## Prepare the private files

Use media you have permission to run on eligible hardware. Check the
[terms for your release](https://www.apple.com/legal/sla/). Keep all inputs,
generated discs, reports, screenshots and logs outside the source tree
and out of public releases. The builder never downloads an OS.

1. The tested source was the Sierra download from
   [Apple's installer page](https://support.apple.com/en-us/102662), build
   16G29. Check `InstallOS.dmg` against the table below before extraction.
   Different versions require separate review.
2. Use a trusted local 7-Zip, tested with 26.06 x64. In an empty private
   staging directory extract `InstallOS.pkg` from `InstallOS.dmg`, then
   `InstallESD.dmg` from that package. Extract `BaseSystem.dmg` and
   `BaseSystem.chunklist` from the OS X Install ESD volume. Use the DMG
   handler to extract `4.hfs` from `BaseSystem.dmg`. Do not mount or run
   the package. Allow at least 24 GiB free in addition to the originals.
3. Extract only `X64/EFI/OC/Drivers/OpenHfsPlus.efi` from the
   [OpenCore 1.0.8 RELEASE archive](https://github.com/acidanthera/OpenCorePkg/releases/tag/1.0.8).
   No OpenCore installation, guest patch or custom machine identity is needed.

| Local file | SHA-256 observed |
| --- | --- |
| InstallOS.dmg | `c793c9aae9b59302b4b01a52aad387d7e4873cf00c48352afc1ffcc826cb0208` |
| BaseSystem.dmg | `af3bb4ea49ffb330a66bbce511c530afc0df20e490387f08c42b62845a9f729d` |
| BaseSystem.chunklist | `6f79d40cecd8015075840a9c34ea24aa5d7d553ef46736931615f728240e1a68` |
| 4.hfs | `0de493d02f7d3310deb5f6f414aca96f4ae03f7004fad1c7f8e1c1abc946cbf7` |
| OpenHfsPlus.efi | `ebc5d139ecfae078dcd618e72e7b2e229de5d60cca3d5edfef995e2f43b7ed31` |

The 46 chunk digests matched during local extraction. These measurements
check byte identity only. They do not prove a publisher signature.
The builder enforces the HFS+ and driver pins, a caller-supplied loader pin
and the exact digest of the final read-only GPT volume.

## Build and preview

From the repository root in PowerShell, set `$stage` to the absolute path
of the private staging directory. Install Python with pycdlib (tested
with Python 3.12 and pycdlib 1.22.0) and Rust with the UEFI target.

```powershell
rustup target add x86_64-unknown-uefi
$manifest = 'media/macos/recovery-loader/Cargo.toml'
cargo build --locked --release --target x86_64-unknown-uefi --manifest-path $manifest --target-dir "$stage/target"
if ($LASTEXITCODE) { throw 'UEFI build failed' }
$loader = "$stage/target/x86_64-unknown-uefi/release/recovery.efi"
$pin = (Get-FileHash -Algorithm SHA256 -LiteralPath $loader).Hash
Push-Location media
try {
    python -B -m macos.recovery_iso --base "$stage/4.hfs" `
        --driver "$stage/OpenHfsPlus.efi" --loader $loader `
        --loader-sha256 $pin --output "$stage/Recovery.iso"
    if ($LASTEXITCODE) { throw 'Recovery ISO build failed' }
} finally {
    Pop-Location
}
```

Pass the resulting `Recovery.iso` and the printed **ISO** digest to the
[combined builder](INTEL.md) with the verified Tiny11 disc and its report.
Choose **Test both discs** for the paired view or **Test Intel ISO** for
a larger read-only window. The desktop labels the second display **Intel EFI**.
The host validates the whole combined disc and the nested volume before
starting either guest. If the image is rebuilt, use the new printed pin.
Optical timestamps can change. Close the outer VM window to stop the test.
