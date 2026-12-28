# Working on OsWiz

- Keep all personal information, credentials, VM disks and guest media local. This includes CI logs, attachments and releases. Only a reviewed standalone OsWiz ISO may be published. A combined image is private even if its filename is OsWiz.iso.

- Before recommending a replacement, planning an integration or pinning a Wiz app, check the owning repository's current development and release branches, open pull requests, relevant feature branches, and available local worktrees and changes. Run `python3 scripts/incoming.py ShellWiz FileWiz` for the relevant names, then read the actual manifests, packaging and platform docs at the chosen revisions. Repeat before integration if work has moved. Distinguish released, merged, proposed and local work. Say when a source could not be checked.
- Coordinate with the owners of incoming work. Do not edit other worktrees or silently track moving heads. Pin reviewed commits in image builds. A project may use main without dev.
- Follow the [shared development guide](https://github.com/BatchRouter/CoreWiz/blob/dev/AI/instructions/development.md). Keep app behavior and artwork in their owning Wiz repositories. Keep private data, local paths and captured prefixes out of Git.
- Use dev for integration and PRs for promotion. Test Rust formatting, locked tests, Clippy, Python tests and diskless boot. Changes to the Windows fixture require both a Windows control and a Linux run. Record failures and identify the CPU accelerator.
- Limit lab scripts to synthetic fixtures, private temporary state and diskless guests. No implicit downloads of guest operating systems, installer actions, session changes or use of real profiles.
