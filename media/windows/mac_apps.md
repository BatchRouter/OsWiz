# View Mac app windows in diskless ShellWiz on Windows

This viewer boots one diskless ShellWiz desktop under QEMU TCG. It needs
the standalone OsWiz desktop ISO and its trusted SHA-256 digest. It does
not start Windows or macOS guests. The Mac app must already be running
on the sharing side. You can move its local view in ShellWiz. The default
viewer keeps input local. The [separate button offer](../macos/transport/BUTTONS.md)
can send one press per displayed window revision after explicit approval.

Prepare the [one-use Mac window offer](../macos/transport/README.md)
and keep the sharing prompt open. On the Windows receiver, set `ISO`
and `ISO_SHA` to the standalone desktop media path and digest, and
`SESSION` to the private offer ID. Run this from the checkout root in
Command Prompt (`cmd.exe`) with your verified SSH alias in place of
`mac-lab`. Keep diagnostics separate from the binary pipe.

```bat
python -B media\macos\transport\receive.py mac-lab %SESSION% | python -B -u media\windows\mac_apps.py --iso "%ISO%" --iso-sha256 %ISO_SHA% --inside-oswiz --mac-apps
```

Wait for both `Mac feed connected` and `WZM1 viewer ready` before
approving the selected windows on the Mac. Closing the QEMU desktop
stops viewing locally. The desktop also exits when the provider closes
all views and finishes the stream. An incomplete frame or a missing
window close is an error. Check both programs' diagnostics because
Command Prompt may only report the last command's exit code.

Run the synthetic tests without starting a VM or contacting a Mac.

```bat
python -B -m unittest discover -s media/windows -p test_mac_apps.py
```
