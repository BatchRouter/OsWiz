# Optional offline Windows image preparation

Use this on an authorized Windows build machine before packaging your private OsWiz ISO. The input is a trusted, already extracted Windows 11 x64 installation tree. Verify the original Microsoft ISO first. The builder does not download media, mount an ISO, request elevation, accept terms, supply a key or run Setup.

## Check the original DVD without mounting it

The optional `preflight.py` command uses Python 3 and an existing `pycdlib` installation (tested with 1.22.0). Run it as a regular user with a trusted SHA-256 for the original Windows ISO. It reads the whole ISO to check the digest, then inspects its UDF tree, EFI boot catalog and the selected Windows image metadata. Use the reported edition, index and language to check your choice before preparing the extracted tree.

```powershell
python -B media/windows/slim/preflight.py --iso "$OriginalIso" --sha256 "$OriginalSHA256" --image-index 1
```

The supported profile is an x64 Windows 11 client with one unsplit WIM or ESD and readable, uncompressed XML metadata. The check rejects embedded setup answers, OEM overlays and product-key files. It does not authenticate a separate extracted tree, install anything or inspect an installed Windows profile.

## What a smaller image changes

The [paired KernelWiz timer test](../../../docs/efi-reader.md) reads the original `boot.wim` to reach NT hardware discovery. It never applies `install.wim`. For the original x64 Windows 11 Enterprise LTSC 2024 evaluation DVD, the installation payload is 4,300,455,560 bytes. Reducing that file may help later deployment and storage tests.

A separate local export used the [Tiny11 Builder Setup-only idea](https://github.com/ntdevlabs/tiny11builder/blob/winui-preview/tests/Tiny11Builder.Core.Tests/StockBootImageTests.cs#L14-L33). Windows Imaging API exported Setup from index 2 to a single bootable index 1 with LZX compression and integrity data. This reduced `boot.wim` from 538,987,776 to 526,917,482 bytes, a saving of 11.51 MiB (2.24%). The archive test reported 20,164 files and 5,038 directories. The exported image was never booted. No Tiny11 installation or speed comparison was performed.

Keep the original DVD for the current timer test. Repacking changes the trusted digest and can change the file extents, size and checksum required by that profile. Use a separate image for deployment comparisons. Measure preparation time, time to the first desktop and application compatibility independently.

## Export the selected edition

Use Windows PowerShell 5.1 with DISM compatible with the target build. Real offline servicing requires an already authorized administrator session. Use private folders on a fixed local NTFS volume, with room for two WIM exports, the other setup files and an optional ISO. The destination must be new, outside the source, with an existing parent. Use the actual image index shown for your licensed edition.

```powershell
. .\media\windows\slim\Offline.ps1
Get-WindowsImage -ImagePath 'D:\Media\Win11\sources\install.wim'

$build = @{
    Source = 'D:\Media\Win11'
    ImageIndex = 1
    Profile = 'Minimal'
    Destination = 'D:\Builds\Win11-private'
    Oscdimg = 'C:\Program Files (x86)\Windows Kits\10\Assessment and Deployment Kit\Deployment Tools\amd64\Oscdimg\oscdimg.exe'
}
New-OsWizOfflineImage @build -WhatIf
$result = New-OsWizOfflineImage @build
$result | Format-List
```

Substitute `install.esd` for the inventory command if that is the sole installation image. Omit `Oscdimg` to produce the media folder only. The optional Microsoft-signed ADK utility builds a dual BIOS/UEFI UDF ISO using the original boot files. Use the returned `IsoSHA256` for this new ISO, **index 1** and the matching language. Use the guest runner's `--stock` profile and matching answer image to skip duplicate first-boot cleanup.

## Verify the repacked DVD and pass it to the OsWiz builder

When `Windows.iso` was produced, supply both independent file hashes from the export report. This reads the ISO and the full embedded WIM without extracting them. It requires a single image at index 1 and compares the embedded WIM byte digest with the offline export. Only this verified-output mode prints `builder_args`. These arguments select the WIM language and skip duplicate cleanup while retaining the guest-only Setup answer file. Review the report before building. Use an existing trusted OsWiz base and a new output path.

```powershell
$json = python -B media/windows/slim/preflight.py --iso $result.Iso --sha256 $result.IsoSHA256 --wim-sha256 $result.WimSHA256
if ($LASTEXITCODE -ne 0) { throw 'Windows media verification failed' }
$verified = ($json -join [Environment]::NewLine) | ConvertFrom-Json
$verified | Format-List
$windowsArgs = @($verified.builder_args)
python -B media/builder.py --base-iso "$BaseISO" --base-sha256 "$BaseSHA256" --output "$NewISO" @windowsArgs
```

Verification checks packaging consistency. It cannot establish which apps were removed or prove that the resulting installer boots. Run `python -B -m unittest discover -s media/windows/slim -v` for the synthetic Python checks.

## Scope and recovery

- The builder exports one edition and mounts only that working WIM. The default `Standard` profile selects News, Weather, Solitaire and Clipchamp by exact identity and publisher.
- The example opts into `Minimal`. It also selects Feedback Hub, Microsoft Office Hub, Get Started, Phone Link, Power Automate Desktop, To Do, Maps, Movies & TV, Media Player, Outlook for Windows and People. Review these choices before use. The effect applies to new profiles in this new image. A selected app may be absent, protected by servicing rules or required for a user workflow. Use `Standard` to retain the extra eleven packages.
- It compares all remaining provisioned package names before saving. No service, driver, runtime, gaming, Store, security, update or component-store cleanup is requested. LTSC may have none of the selected apps. Size savings vary.
- The builder rejects split media, embedded setup answers, product-key files, OEM overlays and reparse points. It preserves channel configuration. Only use unmodified official sources. Automatic checks cannot authenticate an extracted tree.
- The final export is `media\sources\install.wim`. The workspace retains `working.wim` and an empty mount directory after a successful dismount. Keep all artifacts private. On failure, ignore partial output. The script attempts to discard only a mount it created. If interrupted, inspect `Get-WindowsImage -Mounted` and verify the exact working WIM and mount path before any recovery. Never remove an active mount folder.
- Run `powershell.exe -NoProfile -File .\media\windows\slim\Test-Offline.ps1` without elevation. Tests use synthetic files and mocked servicing and ISO creation. Validate real media separately in a disposable guest. The output is customized media and no longer matches Microsoft's original ISO hash.

Microsoft documents [image export](https://learn.microsoft.com/powershell/module/dism/export-windowsimage), [offline AppX removal](https://learn.microsoft.com/powershell/module/dism/remove-appxprovisionedpackage), [saving or discarding a mount](https://learn.microsoft.com/powershell/module/dism/dismount-windowsimage) and [Oscdimg boot entries](https://learn.microsoft.com/en-us/troubleshoot/windows-server/deployment/create-iso-image-for-uefi-platforms).
