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

## Two editors in ShellWiz

Use `--inside-oswiz --multi` with a current combined image to check the
separate Windows console and app channels in a single desktop. This check
waits for the Windows preview and automatic minimization before typing.
It exercises only the diskless deployment environment and never opens
installed state. The readiness check stops polling the Windows preview
before comparing the actual editor pixels.

Add `--multi` with the matching WZA1 Linux client, bridge and tools CD.
The temporary USB selects `--guest-pe-windows` instead of the original
single-Notepad command. Both editors belong to fresh, pinned processes.
They sit side by side in the disposable Windows Setup VM. The provider
checks process ownership and rejects minimized, off-screen or obscured
client regions in that guest. Each EDIT supplies its own pixels via a
client DC. No host desktop or user document is involved.

The test clicks each ShellWiz window, types different setup notes, and
requires the other editor to stay unchanged. It locates the glyphs in the
corresponding left and right regions of the Windows display, closes window
two, then verifies that window one still accepts a character. Compare
`Remaining.png` and `Remaining-Setup.png` before the final close.

For a separate interoperability test add `--swift-fixture $sample` to
`--multi`. Generate the pinned file with the Swift provider test in
[the Mac window guide](../macos/windows/README.md). Only that synthetic
sequence is accepted. The test replays the seven records through a second
port while the Windows editors remain open and checks the five visible
stages on the ShellWiz display. Only the `synthetic-mac` subfolder
contains these stages. This test runs without a Mac and establishes no
macOS boot or application compatibility.

## Inspect evidence for one editor

Compare `ShellWiz.png` with `Windows-Setup.png`. The runner sends
`oswiz setup` to the Linux VM, requires a changed frame after each
letter, checks matching text pixels on both QEMU displays and waits for
the application close acknowledgment. Inspect `Closed.png` and `After.png`
to verify both screens after closing. The serial transcript records the
frame checksums. The test consumes several minutes on a simulated CPU.
A screen that stays blank, a protocol error or a timeout is a failure.
Keep diagnostic screenshots and all private media out of Git.

## What ran in the lab

The x64 Windows run used a TCG KernelWiz desktop with the ShellWiz and
FileWiz packages, plus a separate WHPX guest booted from the Tiny11
deployment image on the same combined disc. Both `--multi` and
`--multi --swift-fixture` passed. The two temporary Windows processes
showed different text. After closing the second, a click and another
character changed the first editor. The mixed run also checked the
display after both Swift test windows closed. It used the fixture bytes
forwarded through the portable Swift relay and checked against the pinned
digest before playback. No physical Mac or Mac guest participated.

In a direct provider check the letters in the two test strings produced
9 × 18 patches, or 648 pixel bytes each, following the initial 225,280
pixel bytes per editor. These counts exclude framing and are specific
to the test strings and font. They measure payload size, not latency.
The desktop CPU is simulated. Startup took minutes and WHPX emitted
register warnings. This does not establish interactive performance,
installed Windows compatibility or support for arbitrary applications.
