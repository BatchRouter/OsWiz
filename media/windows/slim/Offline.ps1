# Dot-source this file, then call New-OsWizOfflineImage explicitly.
# No DISM operations occur when the file is loaded.

function Test-OsWizConsumerApp {
    param($Package, [ValidateSet('Standard', 'Minimal')][string]$Profile = 'Standard')
    $publishers = @{
        'Microsoft.BingNews'                     = '8wekyb3d8bbwe'
        'Microsoft.BingWeather'                  = '8wekyb3d8bbwe'
        'Microsoft.MicrosoftSolitaireCollection' = '8wekyb3d8bbwe'
        'Clipchamp.Clipchamp'                    = 'yxz26nhyzhsrt'
    }
    if ($Profile -eq 'Minimal') {
        foreach ($candidate in @('Microsoft.WindowsFeedbackHub', 'Microsoft.MicrosoftOfficeHub',
                'Microsoft.Getstarted', 'Microsoft.YourPhone', 'Microsoft.PowerAutomateDesktop',
                'Microsoft.Todos', 'Microsoft.WindowsMaps', 'Microsoft.ZuneVideo',
                'Microsoft.ZuneMusic', 'Microsoft.OutlookForWindows', 'Microsoft.People')) {
            $publishers[$candidate] = '8wekyb3d8bbwe'
        }
    }
    $name = [string]$Package.DisplayName
    if (-not $publishers.ContainsKey($name)) { return $false }
    $pattern = '\A' + [regex]::Escape($name) +
        '_[0-9]+(?:\.[0-9]+){3}_(?:neutral|x64|x86)_(?:~)?_' + $publishers[$name] + '\z'
    return ([string]$Package.PackageName -match $pattern)
}

function Get-OsWizLocalPath {
    param([string]$Path)
    if ($Path -notmatch '^[a-zA-Z]:\\' -or $Path.Substring(2) -match '[:*?\[\]#]') {
        throw 'Use an absolute local path without wildcards, alternate streams or #.'
    }
    $full = [IO.Path]::GetFullPath($Path).TrimEnd('\')
    if ($full.Length -le 3) { throw 'Use a directory below the drive root.' }
    $drive = [IO.DriveInfo]::new($full.Substring(0, 3))
    if ($drive.DriveType -ne 'Fixed' -or $drive.DriveFormat -ne 'NTFS') {
        throw 'Use a fixed local NTFS volume.'
    }
    for ($cursor = $full; $cursor.Length -gt 3; $cursor = [IO.Path]::GetDirectoryName($cursor)) {
        if (Test-Path -LiteralPath $cursor) {
            $item = Get-Item -LiteralPath $cursor -Force -ErrorAction Stop
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw 'Symlinks and junctions are not allowed.'
            }
        }
    }
    return $full
}

function Get-OsWizSourceFiles {
    param([string]$Root)
    foreach ($item in Get-ChildItem -LiteralPath $Root -Force -ErrorAction Stop) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Source contains a reparse point.'
        }
        if ($item.Name -in @('Autounattend.xml','Unattend.xml','PID.txt','$OEM$') -or
            $item.Name -like 'install*.swm') {
            throw "Unsupported setup customization or split media: $($item.Name)"
        }
        if ($item.PSIsContainer) { Get-OsWizSourceFiles $item.FullName }
        else { $item }
    }
}

function Assert-OsWizEdition {
    param($Image)
    if ($Image.ImageName -notmatch '^Windows 11\b' -or
        [string]$Image.Architecture -notin @('9', 'x64', 'amd64') -or
        $Image.InstallationType -ne 'Client' -or
        [int]$Image.Build -lt 22000) {
        throw 'Select an x64 Windows 11 client edition.'
    }
}

function Invoke-OsWizOscdimg {
    param([string]$Tool, [string]$Tree, [string]$Iso)
    $boot = "-bootdata:2#p0,e,b$Tree\boot\etfsboot.com#pEF,e,b$Tree\efi\microsoft\boot\efisys.bin"
    & $Tool '-m' '-o' '-u2' '-udfver102' '-h' $boot $Tree $Iso | Out-Host
    if ($LASTEXITCODE -ne 0 -or -not [IO.File]::Exists($Iso)) {
        throw 'Oscdimg did not complete successfully.'
    }
}

function Assert-OsWizBuildHost {
    param([string]$Oscdimg)
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Offline DISM requires an already authorized administrator session.'
    }
    if ($Oscdimg) {
        $sig = Get-AuthenticodeSignature -LiteralPath $Oscdimg
        if ([IO.Path]::GetFileName($Oscdimg) -ne 'oscdimg.exe' -or $sig.Status -ne 'Valid' -or
            $sig.SignerCertificate.Subject -notmatch '(^|,\s*)O=Microsoft Corporation(,|$)') {
            throw 'Supply a valid Microsoft-signed ADK oscdimg.exe.'
        }
    }
}

function New-OsWizOfflineImage {
    [CmdletBinding(SupportsShouldProcess)]
    param(
        [Parameter(Mandatory)][string]$Source,
        [Parameter(Mandatory)][ValidateRange(1,65535)][int]$ImageIndex,
        [Parameter(Mandatory)][string]$Destination,
        [ValidateSet('Standard', 'Minimal')][string]$Profile = 'Standard',
        [string]$Oscdimg
    )
    $ErrorActionPreference = 'Stop'
    $src = Get-OsWizLocalPath $Source
    $dest = Get-OsWizLocalPath $Destination
    if ($Oscdimg) { $Oscdimg = Get-OsWizLocalPath $Oscdimg }
    if (-not [IO.Directory]::Exists($src) -or
        -not [IO.Directory]::Exists([IO.Path]::GetDirectoryName($dest)) -or
        (Test-Path -LiteralPath $dest) -or
        $dest.StartsWith("$src\", [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Use an existing source and a fresh destination outside it, with an existing parent.'
    }
    $files = @(Get-OsWizSourceFiles $src)
    $images = @($files | Where-Object { $_.FullName -in @("$src\sources\install.wim", "$src\sources\install.esd") })
    if ($images.Count -ne 1) { throw 'Expected exactly one sources\install.wim or install.esd.' }
    foreach ($relative in @('setup.exe','sources\boot.wim','boot\etfsboot.com','efi\microsoft\boot\efisys.bin')) {
        if (-not [IO.File]::Exists("$src\$relative")) { throw "Missing $relative" }
    }
    if (-not $PSCmdlet.ShouldProcess($dest, "Build offline image from index $ImageIndex")) { return }
    Assert-OsWizBuildHost $Oscdimg
    $original = $images[0].FullName
    $edition = Get-WindowsImage -ImagePath $original -Index $ImageIndex
    Assert-OsWizEdition $edition

    $tree = "$dest\media"
    $mount = "$dest\mount"
    $work = "$dest\working.wim"
    $final = "$tree\sources\install.wim"
    New-Item -ItemType Directory -Path $dest | Out-Null
    New-Item -ItemType Directory -Path $mount | Out-Null
    foreach ($file in $files) {
        if ($file.FullName -eq $original) { continue }
        $target = $tree + $file.FullName.Substring($src.Length)
        [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target)) | Out-Null
        [IO.File]::Copy($file.FullName, $target, $false)
    }
    Export-WindowsImage -SourceImagePath $original -SourceIndex $ImageIndex -DestinationImagePath $work -CompressionType max -CheckIntegrity | Out-Null
    $mounted = $false
    try {
        Mount-WindowsImage -Path $mount -ImagePath $work -Index 1 -CheckIntegrity | Out-Null
        $mounted = $true
        $before = @(Get-AppxProvisionedPackage -Path $mount)
        $removed = @($before | Where-Object { Test-OsWizConsumerApp $_ -Profile $Profile })
        foreach ($app in $removed) {
            Remove-AppxProvisionedPackage -Path $mount -PackageName $app.PackageName | Out-Null
        }
        $expected = @($before | Where-Object { -not (Test-OsWizConsumerApp $_ -Profile $Profile) } |
            ForEach-Object { $_.PackageName } | Sort-Object)
        $actual = @(Get-AppxProvisionedPackage -Path $mount | ForEach-Object { $_.PackageName } | Sort-Object)
        if (($expected -join "|") -cne ($actual -join "|")) {
            throw 'Provisioned app inventory changed outside the exact removal plan.'
        }
        Dismount-WindowsImage -Path $mount -Save -CheckIntegrity | Out-Null
        $mounted = $false
    } finally {
        if ($mounted) { Dismount-WindowsImage -Path $mount -Discard | Out-Null }
    }
    # Re-export to omit unreferenced WIM resources left by the commit.
    Export-WindowsImage -SourceImagePath $work -SourceIndex 1 -DestinationImagePath $final -CompressionType max -CheckIntegrity | Out-Null
    $result = @(Get-WindowsImage -ImagePath $final)
    if ($result.Count -ne 1 -or $result[0].ImageIndex -ne 1 -or $result[0].ImageName -ne $edition.ImageName) {
        throw 'Exported edition mismatch.'
    }
    $iso = $null
    if ($Oscdimg) {
        $iso = "$dest\Windows.iso"
        Invoke-OsWizOscdimg $Oscdimg $tree $iso
    }
    [pscustomobject]@{
        Edition = $edition.ImageName
        Profile = $Profile
        ImageIndex = 1
        Removed = @($removed | ForEach-Object { $_.PackageName })
        Wim = $final
        WimSHA256 = (Get-FileHash -LiteralPath $final -Algorithm SHA256).Hash
        Iso = $iso
        IsoSHA256 = if ($iso) { (Get-FileHash -LiteralPath $iso -Algorithm SHA256).Hash }
    }
}
