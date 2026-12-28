# Windows Setup connection test

Run this optional deployment check before installing to a new lab VM.
It tests the signed driver, window transport and keyboard return path using
a temporary, empty copy of classic Notepad from the Windows Setup RAM image.
On the ShellWiz side only the 320 × 176 editor client appears. The test
discards the synthetic text, closes both VMs and saves evidence locally.

**Scope** — [Windows PE](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/winpe-intro?view=windows-11)
is a deployment and recovery environment. This check is for diagnosing
the setup connection. It does not provide a Windows desktop or an app
runtime for ordinary use. For normal app work see
[the installed Windows path](installed_apps.md).

## Run on a Windows x64 WHPX host

Use Python 3.11+, a trusted QEMU with WHPX and local Unix sockets, the
pinned OVMF pair, and an English Tiny11 combined ISO built with the
ShellWiz surfaces overlay. Use the private [tools disc](../integration/GUEST-SURFACES.md#launch-with-the-oswiz-runners)
with a provider built from this revision. Record the hashes separately
and choose a new local evidence directory.

```powershell
python -B media/windows/setup_diagnostic.py `
    --iso $combined --iso-sha256 $combinedSha --dvd-sha256 $tiny11Sha `
    --tools $tools --tools-sha256 $toolsSha --ovmf $firmware `
    --evidence $newDirectory
```

This is an explicit headless test. Do not copy its answer volume to any
physical drive or existing VM. The runner verifies the combined disc and
its contents. It boots KernelWiz and ShellWiz on the simulated CPU and
the embedded Windows DVD on WHPX with a second optical drive for the
tools. Both QEMU machines have networking disabled and no hard disk.
The test's temporary answer USB runs only the deployment check in
[windowsPE](https://learn.microsoft.com/en-us/windows-hardware/customize/desktop/unattend/microsoft-windows-setup-runsynchronous-runsynchronouscommand-path).
It contains no account, partition, installation or license choices.

[DrvLoad](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/drvload-command-line-options?view=windows-11)
loads the signed serial driver into the RAM environment. The diagnostic
provider requires the named guest port, MiniNT registry key, X: system
directory and the exact reviewed Notepad digest. It launches an empty
editor on the **visible setup guest desktop**. Only this owned foreground
editor is read. An unexpected process, loss of foreground or undersized
editor stops the test. The installed Windows mode retains its separate
private desktop and Store package checks. It never falls back to this mode.

## Inspect evidence

Compare `ShellWiz.png` with `Windows-Setup.png`. The runner sends
`oswiz setup` to the Linux VM, requires a changed frame after each
letter, checks matching text pixels on both QEMU displays and waits for
the application close acknowledgment. Inspect `Closed.png` and `After.png`
to verify both screens after closing. The serial transcript records the
frame checksums. The test consumes several minutes on a simulated CPU.
A screen that stays blank, a protocol error or a timeout is a failure.
Keep diagnostic screenshots and all private media out of Git.
