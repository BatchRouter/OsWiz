# Restartable Windows lab storage

Choose a **new absolute directory** on a trusted local fixed drive, for example `F:\Private\SetupWiz-01`. Its parent must already exist. Pass `--state` on the host. To restart, wait for the VM to stop and pass the same path with `--resume` and the same verified OsWiz ISO, Windows DVD and firmware. A restart is a disk boot. It does not restore RAM or guarantee that Windows Setup finished.

Keep `setup_state.session(...)` open until QEMU exits. Only the host chooses the path and resume flag. Give QEMU `state.drive("disk")` and `state.drive("variables")` as separate `-drive` values. Keep the first-launch answer USB in temporary storage and omit it on restart.

Windows creates an owner and SYSTEM directory with protected permissions. Its sparse `test.raw` can grow to 64 GiB. Keep space available and protect its contents like a full Windows computer. `vars.fd` holds writable UEFI state. `state.json` records file identities and media and firmware digests. It contains no account settings. It checks consistency and cannot authenticate untrusted VM files.

An active session holds an exclusive lock. On Windows, an open disk or firmware file also prevents restart. The portable test implementation uses advisory locks. An interrupted creation may leave an incomplete directory. The helper never overwrites it or automatically removes it. Inspect it separately and choose a new path.
