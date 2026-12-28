# Run in a new output directory. The source directory is never used for staging.
$ErrorActionPreference = 'Stop'
foreach ($file in 'main.obj', 'BOOTX64.EFI', 'Test.iso') {
    if (Test-Path -LiteralPath $file) { throw "Use a fresh output directory. $file exists." }
}
$hostLine = (rustc -vV | Select-String -Pattern '^host: (\S+)$')
if (-not $hostLine) { throw "Unable to identify the Rust host" }
$target = $hostLine.Matches[0].Groups[1].Value
$linker = Join-Path (rustc --print sysroot) "lib/rustlib/$target/bin/rust-lld.exe"
if (-not (Test-Path -LiteralPath $linker)) { throw "The Rust host needs rust-lld.exe" }
rustc --edition 2021 --target x86_64-pc-windows-msvc -C panic=abort -C opt-level=s --emit=obj "$PSScriptRoot/main.rs" -o main.obj
if ($LASTEXITCODE) { throw "rustc failed" }
& $linker -flavor link /subsystem:efi_application /entry:efi_main /nodefaultlib /machine:x64 /timestamp:0 /out:BOOTX64.EFI main.obj
if ($LASTEXITCODE) { throw "Linker failed" }
python -B "$PSScriptRoot/make.py"
if ($LASTEXITCODE) { throw "EFI image checks failed" }
