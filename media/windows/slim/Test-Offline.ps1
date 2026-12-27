# Non-admin tests. Synthetic files only, no DISM cmdlet, ISO tool or elevation.
param([string]$TempRoot = [IO.Path]::GetTempPath())
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\Offline.ps1"

function Assert-Result($Condition, $Message) {
    if (-not $Condition) { throw $Message }
}
function Assert-Rejected([scriptblock]$Operation, [string]$Reason) {
    try { & $Operation } catch {
        if ($_.Exception.Message -like "*$Reason*") { return }
        throw
    }
    throw "Expected rejection: $Reason"
}
function New-FakePackage($Name, $Publisher = '8wekyb3d8bbwe') {
    [pscustomobject]@{ DisplayName = $Name; PackageName = $Name + '_1.2.3.4_neutral_~_' + $Publisher }
}
$script:consumer = New-FakePackage 'Microsoft.BingNews'
$script:store = New-FakePackage 'Microsoft.WindowsStore'
$script:calls = [Collections.Generic.List[string]]::new()
$script:scenario = 'success'
$script:mountedAt = $null
function Assert-OsWizBuildHost { param($Oscdimg) }
function Get-WindowsImage {
    param($ImagePath, $Index)
    if ($Index) {
        Assert-Result ($Index -eq 3) 'Incorrect input edition.'
        return [pscustomobject]@{ ImageName = 'Windows 11 Pro'; Architecture = 9; Build = 26100; InstallationType = 'Client' }
    }
    [pscustomobject]@{ ImageName = 'Windows 11 Pro'; ImageIndex = 1 }
}
function Export-WindowsImage {
    param($SourceImagePath, $SourceIndex, $DestinationImagePath, $CompressionType, [switch]$CheckIntegrity)
    Assert-Result ($CheckIntegrity -and $CompressionType -eq 'max') 'Integrity or compression missing.'
    Assert-Result (-not (Test-Path -LiteralPath $DestinationImagePath)) 'Unexpected append.'
    $script:calls.Add("export$SourceIndex")
    [IO.File]::WriteAllText($DestinationImagePath, "export $SourceIndex")
}
function Mount-WindowsImage {
    param($Path, $ImagePath, $Index, [switch]$CheckIntegrity)
    Assert-Result ($ImagePath.EndsWith('\working.wim') -and $Index -eq 1 -and $CheckIntegrity) 'Wrong mount.'
    $script:calls.Add('mount')
    if ($script:scenario -eq 'mountFail') { throw 'Synthetic mount failure' }
    $script:mountedAt = $Path
}
function Get-AppxProvisionedPackage {
    param($Path)
    Assert-Result ($Path -and $Path -eq $script:mountedAt) 'Inventory outside offline mount.'
    if ($script:calls -notcontains 'remove') {
        if ($script:scenario -ne 'empty') { $script:consumer }
        $script:store
    } elseif ($script:scenario -ne 'unexpected') { $script:store }
}
function Remove-AppxProvisionedPackage {
    param($Path, $PackageName)
    Assert-Result ($Path -eq $script:mountedAt -and $PackageName -eq $script:consumer.PackageName) 'Unsafe removal.'
    $script:calls.Add('remove')
    if ($script:scenario -eq 'removeFail') { throw 'Synthetic package failure' }
}
function Dismount-WindowsImage {
    param($Path, [switch]$Save, [switch]$Discard, [switch]$CheckIntegrity)
    Assert-Result ($Path -eq $script:mountedAt -and ($Save -xor $Discard)) 'Invalid dismount.'
    if ($Save) {
        Assert-Result $CheckIntegrity 'Save without integrity.'
        $script:calls.Add('save')
    } else { $script:calls.Add('discard') }
    $script:mountedAt = $null
}
function Invoke-OsWizOscdimg {
    param($Tool, $Tree, $Iso)
    Assert-Result ([IO.File]::Exists("$Tree\sources\install.wim")) 'Missing final WIM.'
    $script:calls.Add('iso')
    [IO.File]::WriteAllText($Iso, 'mock ISO')
}

foreach ($cmd in @('Get-WindowsImage','Export-WindowsImage','Mount-WindowsImage','Get-AppxProvisionedPackage',
        'Remove-AppxProvisionedPackage','Dismount-WindowsImage','Invoke-OsWizOscdimg','Assert-OsWizBuildHost')) {
    Assert-Result ((Get-Command $cmd).CommandType -eq 'Function') "Missing mock $cmd"
}
foreach ($name in @('Microsoft.BingNews','Microsoft.BingWeather','Microsoft.MicrosoftSolitaireCollection')) {
    Assert-Result (Test-OsWizConsumerApp (New-FakePackage $name)) "Unexpected exclusion: $name"
}
Assert-Result (Test-OsWizConsumerApp (New-FakePackage 'Clipchamp.Clipchamp' 'yxz26nhyzhsrt')) 'Clipchamp missing.'
foreach ($name in @('Microsoft.WindowsStore','Microsoft.GamingServices','Microsoft.XboxGamingOverlay',
        'Microsoft.SecHealthUI','Microsoft.VCLibs.140.00','Microsoft.NET.Native.Runtime.2.2',
        'Microsoft.DesktopAppInstaller','Microsoft.BingNews.Proxy','Contoso.Help')) {
    Assert-Result (-not (Test-OsWizConsumerApp (New-FakePackage $name) -Profile Minimal)) "Protected package selected: $name"
}
Assert-Result (-not (Test-OsWizConsumerApp (New-FakePackage 'Microsoft.BingNews' 'otherpublisher'))) 'Publisher ignored.'
foreach ($name in @('Microsoft.WindowsFeedbackHub','Microsoft.MicrosoftOfficeHub','Microsoft.Getstarted',
        'Microsoft.YourPhone','Microsoft.PowerAutomateDesktop','Microsoft.Todos','Microsoft.WindowsMaps',
        'Microsoft.ZuneVideo','Microsoft.ZuneMusic','Microsoft.OutlookForWindows','Microsoft.People')) {
    $package = New-FakePackage $name
    Assert-Result (-not (Test-OsWizConsumerApp $package)) 'Unexpected default removal.'
    Assert-Result (Test-OsWizConsumerApp $package -Profile Minimal) "Missing selection: $name"
    $package = New-FakePackage $name 'otherpublisher'
    Assert-Result (-not (Test-OsWizConsumerApp $package -Profile Minimal)) 'Wrong publisher accepted.'
}
$forged = New-FakePackage 'Microsoft.WindowsStore'
$forged.DisplayName = 'Microsoft.BingNews'
Assert-Result (-not (Test-OsWizConsumerApp $forged)) 'Mismatched package identity.'
Assert-Rejected { Assert-OsWizEdition ([pscustomobject]@{
    ImageName = 'Windows 11 Pro'; Build = 26100; Architecture = 12; InstallationType = 'Client'
}) } 'x64'
$root = Join-Path $TempRoot ('oswiz-mock-' + [guid]::NewGuid().ToString('N'))
$source = "$root\source"
foreach ($path in @('setup.exe','sources\boot.wim','sources\install.esd','sources\EI.CFG',
        'boot\etfsboot.com','efi\microsoft\boot\efisys.bin')) {
    $file = "$source\$path"
    [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($file)) | Out-Null
    [IO.File]::WriteAllText($file, 'mock source')
}
function Invoke-FakeBuild([string]$Case) {
    $script:scenario = $Case
    $script:calls.Clear()
    New-OsWizOfflineImage -Source $source -ImageIndex 3 -Destination "$root\$Case" -Oscdimg "$root\oscdimg.exe" -Confirm:$false
}
$report = Invoke-FakeBuild 'success'
Assert-Result (($script:calls -join ',') -eq 'export3,mount,remove,save,export1,iso') 'Incorrect success sequence.'
Assert-Result ($report.ImageIndex -eq 1 -and $report.Removed.Count -eq 1 -and $report.IsoSHA256.Length -eq 64) 'Invalid report.'
Assert-Result (-not (Test-Path "$root\success\media\sources\install.esd")) 'Copied original image.'
Assert-Result ([IO.File]::Exists("$root\success\media\sources\EI.CFG")) 'Lost channel config.'
Assert-Result ([IO.File]::ReadAllText("$source\sources\install.esd") -eq 'mock source') 'Source modified.'
Assert-Rejected { Invoke-FakeBuild 'success' } 'fresh destination'
Assert-Rejected { Invoke-FakeBuild 'mountFail' } 'mount failure'
Assert-Result (($script:calls -join ',') -eq 'export3,mount') 'Discarded a mount we did not create.'
Assert-Rejected { Invoke-FakeBuild 'removeFail' } 'package failure'
Assert-Result (($script:calls -join ',') -eq 'export3,mount,remove,discard') 'Missing rollback.'
Assert-Rejected { Invoke-FakeBuild 'unexpected' } 'outside the exact removal plan'
Assert-Result (($script:calls -join ',') -eq 'export3,mount,remove,discard') 'Committed collateral changes.'
$report = Invoke-FakeBuild 'empty'
Assert-Result ($report.Removed.Count -eq 0 -and $script:calls -notcontains 'remove') 'Expected no removal.'
[IO.File]::WriteAllText("$source\Autounattend.xml", 'mock')
Assert-Rejected { Invoke-FakeBuild 'overlay' } 'Unsupported setup'
Assert-Result ($script:calls.Count -eq 0) 'Ran DISM before validation.'
Write-Output "PASS: offline image selection, exact package policy, media copy, export, ISO and rollback mocks. Fixtures in $root"
