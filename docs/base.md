# Which Linux should OsWiz be?

> Linux reference study. The [current OsWiz kernel](../README.md) boots independently. These findings describe the earlier Linux design.

**Recommendation for discussion.** Use a maintained x86-64 Linux kernel with a glibc userspace. Start desktop integration on Ubuntu 24.04 because it is close to the existing Wiz test environment. Build the same test on Debian 13 before choosing a public base. Keep the desktop and application interfaces portable across both. The diskless experiment is independent of this decision.

## Separate four decisions

* **Kernel and hardware support.** Use a distribution kernel, its firmware, supported graphics drivers and matching modules. Linux already provides scheduling, filesystem and syscall interfaces, KVM, input, and the DRM stack. A custom kernel creates another security and driver responsibility. [Linux Rust support](https://docs.kernel.org/rust/index.html) permits targeted work where it is useful. A new kernel would also have to reproduce the compatibility surface that Wine, browsers, Vulkan and games need.
* **System packages.** Select an archive for glibc, graphics, audio, certificates, system services, accessibility, codecs and development tools. Build Wiz binaries against the oldest supported glibc baseline and verify symbol versions. A static Rust init in a lab says little about GPU driver ABI or browser compatibility.
* **Image and updates.** A package archive need not mean package-by-package updates on a user's machine. Build a versioned OS image centrally. Keep previous versions bootable, move user-installed apps out of the system image and define migration rules for state.
* **Desktop and application experience.** Use [the existing ShellWiz sessions](desktop.md). OsWiz owns image assembly, service policy, integration tests, compatibility profiles and recovery. Let apps retain their own source and release schedules.

## Alternatives and what would change the choice

| Option | Attraction | Cost or disqualifying test |
|---|---|---|
| Ubuntu LTS + image builder | Lowest initial drift from ShellWiz's Mint testing and TermWiz's Ubuntu testing. The [LTS lifecycle](https://ubuntu.com/about/release-cycle) gives a planning horizon. | Check support for each Universe component, kernel and driver combination. Test a newer LTS separately. Review [Canonical policy](https://canonical.com/legal/intellectual-property-policy), marks and redistribution before publishing modified images. |
| Debian 13 + [mkosi](https://github.com/systemd/mkosi) | [Debian encourages derivatives](https://www.debian.org/derivatives/). Existing Debian packaging, [glibc](https://packages.debian.org/trixie/libc6) and [Muffin](https://packages.debian.org/trixie/muffin) are a useful fit. | Must qualify policy prompts, media and firmware. Test stock and supported newer kernel/Mesa combinations with the same apps. Monitor the [security archive](https://www.debian.org/security/). Prefer this route if it matches the hardware and session tests with less release work. |
| Fedora family + [bootc](https://github.com/bootc-dev/bootc) | Transactional image updates built from OCI layers. [Bazzite](https://github.com/ublue-os/bazzite) demonstrates a gaming-oriented desktop in this family. | Package the actual session files, services and policies for an RPM/SELinux host. Test an update, rollback, graphics driver change and offline recovery before paying the integration cost. Promote this contender if hardware enablement or recovery clearly wins. |
| [NixOS](https://nixos.org/) | Declarative composition and generations are valuable for fleets and reproducible development. | Budget for proprietary executables that assume conventional paths, runtime dependency discovery, and a second packaging workflow. Compare real application success before adopting. |
| [Buildroot](https://buildroot.org/downloads/manual/manual.html) or a self-built root | Tight control, useful for an appliance, lab or rescue target. | The team becomes the integrator for the full interactive desktop, upgrades and library security. Keep custom roots small until that maintenance cost has an owner. |
| New kernel, or custom Linux fork | Control of a demonstrated missing kernel feature. | Require a reproducible blocker, upstream discussion and a measured improvement that cannot be obtained through user space or kernel configuration. None demonstrated. |

## Measured package feasibility

The [resolver script](../scripts/resolve.sh) used fresh signed amd64 indexes, empty dpkg status and simulated installs. We combined the [ShellWiz package](https://github.com/BatchRouter/ShellWiz/blob/7b98151b98ab13243bbee4aa763bf865f1269447/packaging/linux/deb.sh) runtime, compositor, lock, selected recommendations and greetd explicitly. The resolver does not install ShellWiz or prove a graphical boot.

| Archive snapshot | Result | glibc | Muffin | Xwayland | greetd |
|---|---|---|---|---|---|
| Ubuntu noble, updates and security, main and universe | Resolved 386 packages | 2.39 | 6.0.1 | 23.2.6 | 0.9.0 |
| Debian trixie main, as written | No candidate for recommended policykit-1-gnome | — | — | — | — |
| Debian trixie main, mate-polkit substituted | Resolved 433 packages | 2.41 | 6.4.1 | 24.1.6 | 0.10.3 |

These counts describe different packaging splits and repository selections. They cannot rank footprint, speed or security. The Debian trial intentionally covers the base archive only. Include security and updates in any actual image. The substitution remains provisional until exactly one policy agent starts, prompts on the intended session, handles cancellation and exits on logout. The dependency is a recommendation, so its absence does not prevent installing the core .deb.

## Production image hypothesis

Use systemd for the desktop boot, logind, udev, D-Bus, NetworkManager, PipeWire/WirePlumber, Mesa and vendor drivers where needed. Keep a general-purpose rescue session. Use maintained mount, account, permission, update and power services. The Rust PID 1 in the experiment only runs a fixed test and powers down. It does not supervise a desktop.

For the Debian-family trial, build two root slots with matching [Unified Kernel Images](https://uapi-group.org/specifications/specs/unified_kernel_image/). Bind each trusted boot entry to the expected [dm-verity root hash](https://docs.kernel.org/admin-guide/device-mapper/verity.html). Keep writable home and application data separate. Encryption at rest, key recovery and Secure Boot enrollment require their own tests. The present direct-kernel lab verifies none of them.

1. Produce a manifest of package versions, hashes, source revisions, firmware and third-party notices. Rebuild independently and compare. Sign release metadata and boot artifacts. Separate builder credentials from release signing. Account for replay, expiry and key rotation using the [TUF threat model](https://theupdateframework.io/docs/security/).
2. Download in the background. Check power and free space, verify metadata, write only the inactive slot and verify it before selection. Evaluate [systemd-sysupdate](https://www.freedesktop.org/software/systemd/man/latest/systemd-sysupdate.html) for the transfer. Never advance on an interrupted download.
3. Give the candidate a bounded retry count with [automatic boot assessment](https://systemd.io/AUTOMATIC_BOOT_ASSESSMENT/). Require mounts, policy services and a usable greeter before success. Separately detect repeated post-login shell crashes and offer rescue. Do not require a person to enter a password on an unattended boot.
4. Keep configuration compatible with the previous image. Snapshot before irreversible schema changes. Rollback must preserve new documents and restore the matching OS and driver pair. Test power loss during staging, missing boot entries, full disk, broken graphics, expired metadata, failed migrations and a disconnected network.

**Decision gate.** Build both candidates from the same reviewed Wiz revisions. Require a real sign-in, lock/resume, a working terminal, file exchange, a Windows app with saved state, GPU acceleration and a failed-update recovery. Choose the simplest candidate that meets those tests on target hardware. No candidate has passed that bar yet.
