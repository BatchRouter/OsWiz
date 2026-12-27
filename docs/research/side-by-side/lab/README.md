# Lab · Recheck the results or repeat the workload

[Experiment](../06-experiment.md) · [Research index](../README.md)

## Read the evidence anywhere

Use a current Python 3 interpreter and the folder as delivered. No VM, GPU, third-party packages, network access or Windows account is needed for this check.

```sh
python3 lab/analyze.py
```

Run from the research directory. On Windows use `python lab/analyze.py`. Expected output follows.

```text
C3 failed on the second open
F1 failed on the second open
combined: 5/6 complete, median 16.019 s, range 15.298-17.698 s
guest-only: 5/6 complete, median 16.484 s, range 12.570-18.445 s
Completed combined runs: 800 D3D11 readbacks, 15 GLX reports
```

This validates the structure, phase sequence and recorded results of this particular dataset and calculates the summary. It cannot authenticate the original capture or establish anything about another machine.

## Repeat the actual VM experiment

The live lab depends on a **prepared OsWiz checkout** on a Windows volume accessible to WSL. The research ZIP includes the test source and results only. It contains no runnable OS, proprietary system image or game.

1. Use the [source baseline](https://github.com/BatchRouter/OsWiz/tree/c946f2bbf982fdee751ce3476347f78ab387e04a) plus this research folder. Keep the same source revision, guest inputs, screen size, software renderer and taskbar layout for a comparison.
2. First follow the repository's [guest display and session build](https://github.com/BatchRouter/OsWiz/blob/c946f2bbf982fdee751ce3476347f78ab387e04a/docs/guest-display.md#shellwiz-session), including the earlier preview prerequisites. Run only on a machine with an existing WHP setup and WSL 2 Windows executable interoperability. Use a disposable, approved stage and an isolated X server. No disk, store login or user profile is needed.
3. In the WSL shell, retain the build's exported `LAB` and `REAL_STAGE` values. The former is a private Linux filesystem directory with `real/xruntime/root`. The latter is the verified staged Linux suite containing `bin/shellwiz` and `share/doc/oswiz-suite/SHA256SUMS`. The combined workload also needs working accelerated Mesa D3D12, `glxinfo`, `glxgears`, `timeout` and `script` inside the isolated environment. The scripts use Python 3.11+.
4. Use the `session-lab` profile, not a catalog build or the windowed preview. Confirm the normal guest session test works first. Compare the `sha256` fields in [trials.json](../evidence/trials.json) to local inputs. A different toolchain can change executable hashes. Record local differences with any rerun. Do not mix the results into the published dataset.

### Native Windows build

From the repository root in PowerShell, with MinGW-w64 and its D3D11 headers available (GCC 16.2.0 in the measured lab), choose a fresh build directory.

```powershell
$probeDir = 'out/gui/research'
if (Test-Path -LiteralPath $probeDir) { throw 'Choose a fresh build directory' }
New-Item -ItemType Directory -Path $probeDir | Out-Null
g++.exe -std=c++17 -Wall -Wextra -Werror -O2 -static docs/research/side-by-side/lab/host_gpu.cpp -ld3d11 -ldxgi -o "$probeDir/host_gpu.exe"
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
```

The input protocol is binary. Use this exact three-byte smoke check to avoid a trailing newline from PowerShell.

```powershell
python -c "import subprocess; subprocess.run(['out/gui/research/host_gpu.exe'], input=b'ppp', check=True)"
```

Expect a hardware adapter name followed by `VERIFIED 32`, `VERIFIED 64`, `VERIFIED 96`. The control is offscreen. It does not read the user's display. Source is in [host_gpu.cpp](host_gpu.cpp).

### WSL run

From the same repository root in Bash, with the prepared variables exported, use a unique output directory. Ensure WSL interop is available and the existing display runtime is prepared before starting. The lab never invokes the display preparation or package download mode.

```bash
set -euo pipefail
umask 077
export PYTHONDONTWRITEBYTECODE=1
test -d "$LAB/real/xruntime/root"
test -f "$REAL_STAGE/share/doc/oswiz-suite/SHA256SUMS"
test -f "$REAL_STAGE/bin/shellwiz"
for file in kernelwiz.bin session.tar whpwiz.exe; do
    test -f "out/gui/session-lab/$file"
done
test -x out/gui/research/host_gpu.exe
trial=$(mktemp -d "$LAB/coexist.XXXXXX")
scripts=docs/research/side-by-side/lab
printf 'Private output %s\n' "$trial"
python3 -u "$scripts/guest_only.py" --out "$trial/reference"
python3 -u "$scripts/coexist.py" --out "$trial/combined" --probe "$PWD/out/gui/research/host_gpu.exe" --runs 1
```

[guest_only.py](guest_only.py) writes `guest.json` on success. [coexist.py](coexist.py) writes `run-1.json` and `capture-1`. The combined command supports one to five runs. Either script raises on the first failure. The Bash example also stops on failure. Preserve stderr, the last frame and the run ID before independently starting the next trial in a new directory. A missing success file must never be treated as a pass.

Frames are headerless BGRA, 1440 × 900, 5,184,000 bytes each. A local viewer can use `ffplay -f rawvideo -pixel_format bgra -video_size 1440x900 -loop 0 -i open-1.bgra`. A color mismatch on an updated layout needs human inspection before changing the test. The consolidated JSON was assembled from individual results, frame checks and failed-run diagnostics. Keep raw images and logs private. Publish only reviewed, sanitized summaries.

If there is no hardware device, the reported names disagree, or acceleration is unavailable, the combined test has not passed. Do not silently substitute a software adapter. For interpreting a failed second menu open, see the [failure analysis](../06-experiment.md#most-useful-next-experiment).
