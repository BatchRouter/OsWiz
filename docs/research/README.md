# OsWiz VM research

The current VM boots KernelWiz and hands control to Linux. Linux runs
ShellWiz and GuestWiz. GuestWiz starts separate guests with their own
firmware and devices. An OsWiz window can contain several guest displays.
The [build and test guide](../../media/guestwiz/README.md) distinguishes
optical previews, temporary Windows installation and prepared app sessions.

| Question | Evidence and next decision |
| --- | --- |
| Did Sierra find and mount its startup disk? | [Sierra boot measurements](sierra-first-mount.md) separates VM page initialization, disk selection, filesystem mount and userspace. It also explains the limits of CPU and read measurements. |
| Can I use Windows while Sierra boots? | [Paired input and Sierra startup](paired-input-and-sierra.md) covers a verified click, keyboard response and boot milestones. The [earlier pointer test](windows-setup-response.md) isolates hover and CPU stability. |
| Can we retest a new desktop without saving another multi-gigabyte ISO? | [Compact optical preview](../../media/COMPACT-PREVIEW.md) describes the verified layout, the two real guests and the limits of the boot test. |
| Why do the two previews sometimes stop? | [Nested KVM faults](nested-kvm-fault.md) decodes the failing fetch and compares processor count, acceleration and CPU placement. |
| How far did Sierra actually boot? | [Darwin diagnostics](darwin-boot-diagnostics.md) compares nine serial captures with XNU source and explains why a moving pointer is insufficient evidence of Recovery. |
| Which Mac media can reach an installer? | [Mac platform options](mac-platform-options.md) distinguishes Intel EFI, OpenCore and Apple silicon restore images. It lists separate tests for restore, boot and app windows. |
| What makes 1080p feel slow? | [Guest display performance](guest-display-performance.md) follows the actual pixel paths and defines measurements for latency, CPU load and unchanged frames. |

## Lab record

For each trial, keep the same input media and change one variable at a
time. Record the outer hypervisor, Linux CPU count, inner accelerators,
firmware, time to the same visible milestone, observation interval and
shutdown result. Identify synthetic media explicitly. A successful firmware
test does not establish that the guest operating system works.

Keep logs, screenshots, image hashes tied to private media and all combined
images local. Publish only reproducible settings, aggregate findings and
links to sources. Earlier work on the [side-by-side architecture](side-by-side/README.md)
and [Linux compatibility](../research.md) describes different experiments.
