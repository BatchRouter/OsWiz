# Optional offline Windows image preparation

Use this on an authorized Windows build machine before packaging your private OsWiz ISO. The input is a trusted, already extracted Windows 11 x64 installation tree. Verify the original Microsoft ISO first. The builder does not download media, mount an ISO, request elevation, accept terms, supply a key or run Setup.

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

## Scope and recovery

- The builder exports one edition and mounts only that working WIM. The default `Standard` profile selects News, Weather, Solitaire and Clipchamp by exact identity and publisher.
- The example opts into `Minimal`. It also selects Feedback Hub, Microsoft Office Hub, Get Started, Phone Link, Power Automate Desktop, To Do, Maps, Movies & TV, Media Player, Outlook for Windows and People. Review these choices before use. The effect applies to new profiles in this new image. A selected app may be absent, protected by servicing rules or required for a user workflow. Use `Standard` to retain the extra eleven packages.
- It compares all remaining provisioned package names before saving. No service, driver, runtime, gaming, Store, security, update or component-store cleanup is requested. LTSC may have none of the selected apps. Size savings vary.
- The builder rejects split media, embedded setup answers, product-key files, OEM overlays and reparse points. It preserves channel configuration. Only use unmodified official sources. Automatic checks cannot authenticate an extracted tree.
- The final export is `media\sources\install.wim`. The workspace retains `working.wim` and an empty mount directory after a successful dismount. Keep all artifacts private. On failure, ignore partial output. The script attempts to discard only a mount it created. If interrupted, inspect `Get-WindowsImage -Mounted` and verify the exact working WIM and mount path before any recovery. Never remove an active mount folder.
- Run `powershell.exe -NoProfile -File .\media\windows\slim\Test-Offline.ps1` without elevation. Tests use synthetic files and mocked servicing and ISO creation. Validate real media separately in a disposable guest. The output is customized media and no longer matches Microsoft's original ISO hash.

Microsoft documents [image export](https://learn.microsoft.com/powershell/module/dism/export-windowsimage), [offline AppX removal](https://learn.microsoft.com/powershell/module/dism/remove-appxprovisionedpackage), [saving or discarding a mount](https://learn.microsoft.com/powershell/module/dism/dismount-windowsimage) and [Oscdimg boot entries](https://learn.microsoft.com/en-us/troubleshoot/windows-server/deployment/create-iso-image-for-uefi-platforms).
