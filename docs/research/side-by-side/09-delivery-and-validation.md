# 09 · How to decide whether to build the product

[Research index](README.md) · Proposed engineering gates and performance targets

**Spend the next engineering cycle on the observed input failure and one native test application.** That resolves the largest uncertainty in the user experience without taking on an installer, a new hypervisor and a GPU driver at once. Keep the [standalone path](07-kernelwiz-host.md) independently testable.

## Work in dependency order

| Step | Build or measure | Exit criterion | Stop condition |
|---|---|---|---|
| 0. Freeze the reference | Record exact release or PR, source commit, package hash, renderer, driver and test resolution. Archive the failing evidence. | A second operator can reproduce the baseline or explain every difference. | A changed package or layout makes the comparison ambiguous. |
| 1. Make Start reliable | Trace the second-open failure across the viewer, X server, taskbar, event loop and paint. | 30 fresh sessions per arm, 10 open/close cycles per session. Report startup failures separately. Zero unexplained misses or duplicate actions in the qualifying run. | Any lost transition, dropped release, crash, or dependence on a hidden retry. |
| 2. Establish one launch | Add one fixed application ID for a separately built, original Windows test window. Show it as a task in real ShellWiz. | 50 launch, switch, close and reconnect sequences. One window per request, correct focus, accurate task state and no input in the wrong environment. | Host elevation, arbitrary command execution, persistent keyboard hooks or editing user startup settings is required. |
| 3. Prove save and recovery | Add a synthetic document and a scoped writable grant using the [filesystem plan](04-files-and-steam.md). | The native app writes, closes, reopens and verifies a digest. Interrupted saves preserve a known good version. Revocation and reboot are exercised. | A guest sees an ungranted file, an orphaned temporary file replaces good data, or two systems write the same volume independently. |
| 4. Prove rendering headroom | Run the controlled frame-pacing experiment below. Test a real swapchain and controller in the original app. | Repeated measurements meet agreed budgets with stable input, audio and memory. | Only offscreen readbacks or average FPS are available. |
| 5. Try one ordinary Windows game | Choose an appropriately licensed, unprotected offline title with a repeatable scene. Start via its supported client. | Install, launch from ShellWiz, switch away and back, save, update, reload, exit, relaunch after reboot and uninstall from a disposable library. | Account-sensitive automation, unclear test rights, data-loss risk or an unsupported environment. |
| 6. Evaluate individual online titles | Apply the [publisher matrix](05-games-and-anti-cheat.md) and complete the [title record](10-title-record.md). | Permitted configuration and approved test evidence for each claimed mode. | Negative or unclear policy. Keep the route unavailable for automatic protected testing. |

All sample sizes and budgets in this chapter are **proposals**. They are intended to make decisions falsifiable. The 12 trials in [chapter 06](06-experiment.md) have not satisfied these gates.

## First isolate the missing menu transition

Start with the exact current baseline. Give one click a sequence number at the test boundary and record timestamps at each transition. Do not log user content or record input outside the private desktop.

| Observation | Next controlled change |
|---|---|
| The viewer logs a send but the server sees no event | Compare the local virtual display event path with RFB using the same synthetic action and layout. |
| The server sees the event but the taskbar receives no matching pair | Record the target, active window, focus changes, scale conversion and any outstanding grab. |
| Taskbar sees a pair but menu state never changes | Compare state before and after the first close. Check event handling and timer progress in a diagnostic build of the owning app. |
| State changes but no new picture reaches the viewer | Trace rendering, X11 messages, compositor damage and framebuffer delivery. |
| A picture arrives but the point test fails | Compare the saved full frame with a semantic open/closed event. Fix the classifier only when discrepancies are demonstrated. |
| Failure cannot be reproduced | Preserve the original records and mark it intermittent. Keep the regression test. |

Use an equal ready condition in all arms. Shuffle trial order with a recorded seed, count startup timeouts and report raw denominators. Compare each workload independently before combining them. A closed-looking frame cannot identify which stage lost the transition. Group results by boot because clicks in one session can share the same fault.

## A benchmark that can answer the gaming question

**Workload.** Build an original native Windows scene with a fixed camera path, seeded objects, a visible frame number and an input-triggered color change. Use a constant resolution, graphics preset, refresh rate, frame cap and presentation mode. Record power policy, temperature, driver, shader-cache state and background work. Start with fixed refresh and repeat the final configuration with VRR or HDR separately if available. Use the same binary and assets throughout.

| Arm | Running alongside the native scene | Main question |
|---|---|---|
| A | No added OsWiz session | What does this Windows installation normally deliver? |
| B | KernelWiz and ShellWiz idle | What is the cost of keeping the desktop available? |
| C | Repeated synthetic ShellWiz actions | What happens when the guest draws and accepts input? |
| D | C plus the Linux GPU control | How much does a second accelerated workload change frame pacing? |
| E | A future accelerated guest surface replacing CPU rendering | Does moving rendering reduce transfer cost without harming the foreground? |

Use at least five randomized blocks per scene, warm each for 60 seconds, then capture 180 seconds per arm. Pair each treatment with the baseline in the same block. Capture individual runs and identify outliers. Report cold starts separately. Stop and record a failure if the app stops responding, a device resets or the renderer silently changes.

**Metrics.** Capture displayed and dropped frames, median, p95 and p99 frame intervals, number of frames above twice the target interval, CPU time, memory, committed and resident graphics memory where available, and host-to-guest bytes. Record transitions and first-present timing separately. [PresentMon](https://github.com/GameTechDev/PresentMon) can provide Windows presentation telemetry for our own application. Use a physical input sensor and high-speed camera or equivalent instrument to claim input-to-photon timing. A present event alone cannot establish that value.

**Initial budget proposal.** At 60 Hz one refresh takes 16.67 ms. At 144 Hz it is 6.94 ms. For the idle desktop, propose at most 5% median frame-time regression and 10% p99 regression against the comparable baseline. For example, an 8.0 ms median and 12.0 ms p99 allow 8.4 ms and 13.2 ms respectively. Inspect the distribution and report whether it meets the target refresh separately. Require no lost input, device resets, hangs or sustained growth in retained guest resources. Revisit budgets if baseline variance alone exceeds them. Include both absolute milliseconds and ratios.

**Decision if it fails.** First reduce redundant desktop repaints and display copies, then measure again. Defer guest background work when the foreground misses deadlines. If those changes fail, prototype one supported graphics service before trying broad device sharing. Avoid a fixed CPU or GPU percentage recommendation until the measurement shows why it would help.

## Reliability beyond FPS

- **Display and input** — one and two monitors, mixed scaling, keyboard layout, pointer capture, Alt+Tab, gamepad unplug, minimize/restore, focus after guest exit and accessibility navigation.
- **Sound** — default device switch, hot unplug, exclusive mode, voice permission denial and audio/video drift. Verify background microphones stay closed by default.
- **Network** — offline startup, reconnect, failed login, suspended downloads, resumed updates and clean cancellation. Leave authentication in the owning client.
- **Recovery** — viewer crash, companion crash, missing provider, full disk, stale launch request, changed app version, locked files, revoked grant and host restart. Log the destination and preserve saves.
- **Privacy** — ensure no credentials, account names, precise home paths or screen captures leave the user's machine through diagnostic exports. Test a synthetic sign-in-shaped string and check the sanitized report.

## Build and release discipline

For every app integration rerun the owning repository's incoming-change check, review branches, open PRs, worktrees, actual manifests and package contents, then pin a specific reviewed artifact. Compare releases, proposed builds and local changes separately. The measured ShellWiz candidate was [PR 123](https://github.com/BatchRouter/ShellWiz/pull/123). Later development at [f679dd1](https://github.com/BatchRouter/ShellWiz/tree/f679dd1e629143b989354293702bebc504de6591) and [PR 130](https://github.com/BatchRouter/ShellWiz/pull/130) must be evaluated separately. No app release was produced in this research.

Use standard GitHub-hosted CI for portable Rust and Python tests, manifest and archive validation, synthetic loading and deterministic software-only boot where available. Record the actual CPU backend. Put WHP, graphics and physical input tests in an explicitly labeled hardware qualification run. An unavailable accelerator yields a skipped hardware test. A software boot is still useful evidence for a separate row.

GitHub documents standard hosted runner usage in public repos as free, and bills larger runners separately. OsWiz was **private** when checked, so verify plan allowance before scheduling runs. A hosted runner label alone cannot establish the lab's GPU, nested virtualization, display or driver configuration. [GitHub billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) · [Hosted runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)

[Next — reusable game record](10-title-record.md)
