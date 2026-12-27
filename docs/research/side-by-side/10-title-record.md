# 10 · Game compatibility record

[Research index](README.md) · [Policy and evidence rules](05-games-and-anti-cheat.md) · [Performance protocol](09-delivery-and-validation.md)

Copy this file once per title, build, mode and execution route. Start at **unknown / untested**. Keep an older verified report intact when a new release changes the answer. Never put personal account data or credentials in a report.

## User-facing result

| Field | Entry |
|---|---|
| Game, edition, store ID and build | Unknown |
| Mode | Offline / single-player / online / ranked / other |
| Route | Local Windows host / Windows VM / Linux Proton / direct KernelWiz / remote machine |
| Publisher status | Unknown / excluded / permitted for this configuration |
| Test status | Untested / failed / partial / passed / stale |
| What the user can safely conclude | Unverified |
| Reason and supporting link | Pending |
| Last checked, tester and next review trigger | Pending |

## Confirm the scope before running

- [ ] Identify the exact publisher and platform documents. Record URL, section, date and a short paraphrase of what is covered.
- [ ] Distinguish the host with a separate guest from the game executing inside a guest. Include concurrent virtualization, security requirements and supported versions.
- [ ] Confirm the permitted test mode and allowed diagnostics. For protected testing, record the publisher-approved route and stop on ambiguity or exclusion.
- [ ] Establish a disposable test library and recovery plan. Confirm rights for the software, test machine and installation.
- [ ] Confirm that the launcher requires no modifications to game code, system identity, platform protections or game integrity services.

## Environment

| Item | Observed value |
|---|---|
| Physical CPU, RAM, GPU, VRAM and driver | — |
| Monitor topology, resolution, refresh, scaling, VRR, HDR | — |
| OS edition, build, architecture and machine role | — |
| Virtualization provider, guest profile, CPU backend, vCPUs and assigned memory | — |
| Rendering API, actual adapter, display path, input and sound routes | — |
| Relevant platform security requirements and official readiness result | — |
| Store client, game, compatibility runtime and enabled game features | — |
| KernelWiz, OsWiz, ShellWiz and companion revisions and artifact hashes | — |
| Library owner, save owner, backups and recovery point | — |

## Functional evidence

Use pass, fail, blocked, skipped or untested. Include denominators. A pass at an earlier row cannot confer a pass on the next one.

| Check | Result | Repetitions and sanitized evidence |
|---|---|---|
| Native control in the same mode | Untested | — |
| Client sign-in through its supported UI | Untested | — |
| Install to an approved library and verify content | Untested | — |
| Start from ShellWiz and observe a single task | Untested | — |
| Reach the actual game and interact | Untested | — |
| Mouse, keyboard, controller, audio and focus round trip | Untested | — |
| Save, close, reopen and restore | Untested | — |
| Update, reboot and reload | Untested | — |
| Disconnect/reconnect the desktop without duplicating the game | Untested | — |
| Approved online mode, only if covered | Untested | — |
| Approved ranked mode, only if covered | Untested | — |
| Uninstall disposable content and verify save policy | Untested | — |

## Performance and conclusion

Record workload seed, run order, warm-up, sample duration and instrumentation permission. Include each run, native and integrated median/p95/p99 displayed frame intervals, dropped frames, long stalls, focus recovery time, memory high-water mark and device resets. Label estimated, measured and unavailable quantities explicitly.

**Failure record** — note the last known successful event, the first observable failure, a sanitized diagnostic, reproduction frequency, owner, supported remedy and retest outcome. If policy excludes the route, retain the exclusion even if a local launch succeeded.

**Release statement** — “Tested on [date] using [build], [mode] and [route]. [Functions] passed. [Limits] remain.” Reopen the record after changes to the game, anti-cheat, publisher policy, client, OS, driver, runtime, route or relevant OsWiz component.

[Return to research index](README.md)
