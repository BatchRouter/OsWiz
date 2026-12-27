# How to decide whether OsWiz is fast

> Linux reference study. The [current OsWiz kernel](../README.md) boots independently. These findings describe the earlier Linux design.

There is no speed claim yet. The initial result is a functional boot under software CPU emulation. The relevant comparison is a complete, usable desktop with the same application workload, graphics quality, services and power constraints.

## Experiments in order

| Question | Controlled comparison | Primary measurements |
|---|---|---|
| What does our shell cost? | Same root and kernel, stock session versus ShellWiz X11 versus ShellWiz Wayland. Match scale, refresh, animations and wallpaper. | Time to first usable terminal, idle CPU and wakeups, proportional memory, compositor frame misses, power. |
| What does the compatibility layer cost? | Same hardware, Windows native control, native Linux where equivalent, then identical Windows build through a pinned runner. | Time to a usable document, output correctness, frame-time distribution, crashes and power. Record prefix creation separately. |
| Does background work damage responsiveness? | Idle versus indexing a fixed tree, copying a known corpus and compiling a locked project. Repeat with per-app controls. | Input-to-present latency, audio underruns, foreground completion, aggregate background throughput and pressure stalls. |
| Is the newer kernel or driver better? | Change only one supported kernel, firmware, Mesa or driver variable per comparison wherever possible. Record coupled changes. | Suspend failures, GPU resets, regressions, missing peripherals, p99 latency and watts. |
| Does an optimization survive daily use? | Repeat after an update, rollback, cold boot, low battery, docking and lock/resume. | Session recovery, data integrity, heat, standby drain and consistency over time. |

### Measurement protocol

1. Publish exact image and app hashes, CPU, GPU and driver IDs, RAM, firmware, storage, display topology, power supply, power profile, compositor and session versions. Use the same physical machine across variants. Include at least an AMD or Intel integrated GPU laptop and an NVIDIA desktop before broad claims. Record hybrid systems separately.
2. Freeze the corpus and app state. Keep a clean test account. Measure first run, subsequent cold boot and warm app separately. Never silently discard shader compilation, prefix initialization, index creation or downloads. Compare offline and online paths independently.
3. Alternate or randomize run order in matched blocks. Stabilize temperature before each block. Start with ten paired cold boots and thirty paired warm launches per configuration, repeat on another day and expand if uncertain. Publish raw samples, medians, paired deltas and uncertainty intervals. Do not estimate a meaningful p99 from ten starts.
4. For interactive traces collect thousands of presentation intervals per run. At 60 Hz one interval is 16.67 ms, at 120 Hz 8.33 ms and at 144 Hz 6.94 ms. Count missed refreshes, p95 and p99 per run and longest consecutive stalls. Record VRR state. Treat runs, not frames from the same run, as independent samples. Measure actual end-to-end input latency with an external sensor where possible. A render-complete timestamp misses scanout.
5. For idle, wait for initialization, then log ten quiet minutes and repeat with a video wallpaper, battery operation and an external screen. Collect process PSS and system available memory separately. Report GPU memory, energy per job and background task throughput alongside foreground scores. A faster front window obtained by starving builds or draining the battery needs an explicit tradeoff.
6. Retain all failures and timeouts in the denominator. Require identical task output and settings. A benchmark run cannot waive broken sign-in, lock, suspend, accessibility or file integrity. Proposed initial review threshold is a repeatable 5% regression in median launch time or energy, or one additional refresh interval at the frame-time tail. These are investigation triggers to calibrate against measured noise.

### Tuning sequence

Start with the distributor's policies. Instrument the app and compositor first. Use BenchWiz for command and file trials and a separate presentation trace for frame timing. Verify that ShellWiz sleeps when idle, batches filesystem events, bounds thumbnails, and does not decode a hidden live wallpaper. Track full-screen direct scanout eligibility with and without effects, overlays, fractional scaling and color correction before implementing compositor changes.

Use [pressure stall information](https://docs.kernel.org/accounting/psi.html) to separate runnable CPU contention, reclaim and I/O delays. Group each app and its helpers under one [cgroup v2](https://docs.kernel.org/admin-guide/cgroup-v2.html) scope. Compare relative CPU and I/O weights for search and updates under contention, then test memory pressure with a mixed browser and build workload. Avoid hard caps on foreground work. Require the background job to finish.

Only after a trace points to the kernel should we compare [multi-gen LRU](https://docs.kernel.org/admin-guide/mm/multigen_lru.html), [CPU frequency policy](https://docs.kernel.org/admin-guide/pm/cpufreq.html) or a reversible [sched_ext](https://docs.kernel.org/scheduler/sched-ext.html) experiment. Keep supported security mitigations and thermal protections on. Never ship a host-specific CPU build as the generic x86-64 image.

## Compatibility scorecard

The experimental unit is an app version, a workflow, a hardware profile and a runner version. States are untested, blocked, launches, workflow passes, regression and recovered. Store failures alongside successes. Include the route in every result. A streamed Windows app is never a local Wine pass.

| Trial | Minimum pass condition |
|---|---|
| Native editor | Open a Unicode path, edit, save, reopen after logout, handle canceled file access. |
| Windows command-line fixture | Match the Windows reference output and exit status. First event scenario demonstrated. |
| Windows GUI editor | Install, launch from shell, input non-ASCII text, save through a restricted folder, close, reopen offline and uninstall without losing documents. |
| Game | Controller, audio, shader warmup, frame pacing, save/load, suspend and update. Multiplayer requires a separately verified session. |
| Creative workload | Load the same project, test the required plug-in, preview, export and compare output. Record missing acceleration. |
| Mac application | Check architecture, frameworks and license, compare the same document journey on a Mac. Keep remote and local results separate. |
| Recovery | Break the candidate image on a disposable disk, automatically return to a working login, confirm new documents and app state survived. |

Change the order when the user's indispensable applications are known. Prioritize a small set of real workflows over a large catalog of applications that merely opened.
