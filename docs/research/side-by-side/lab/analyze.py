"""Recheck the published trial ledger with the Python standard library."""
import json
from pathlib import Path
import re
from statistics import median


def require(condition, label):
    if not condition:
        raise ValueError(label)


def report(trials):
    ids = set()
    hashes = None
    readbacks = intervals = 0
    phases = ["open-0", "closed-0", "open-1", "closed-1"]
    durations = {"combined": [], "guest-only": []}
    counts = dict.fromkeys(durations, 0)
    for t in trials:
        label, arm = t["id"], t["arm"]
        require(label not in ids, "Repeated trial " + label)
        ids.add(label)
        counts[arm] += 1
        passed = t["status"] == "pass"
        checks = t["frame_checks"]
        require(t["status"] in ("pass", "fail"), label)
        expected = ["initial"] + (phases if passed else phases[:3])
        require(set(checks) == set(expected), label + " frame set")
        for phase in expected:
            item = checks[phase]
            menu = phase.startswith("open") and (passed or phase != "open-1")
            require(item["menu"] == menu and item["desktop"] != menu, label + " " + phase)
            require(re.fullmatch("[a-f0-9]{64}", item["sha256_bgra"]), label + " frame digest")
        if not passed:
            require(t["error"] == "RuntimeError: Unexpected frame for open-1.bgra", label)
            print(label, "failed on the second open")
            continue
        record = t["record"]
        samples = record["samples"]
        expected = (["before"] if arm == "combined" else []) + phases
        require([s["phase"] for s in samples] == expected, label + " phase order")
        previous = -1
        for s in samples:
            require(s["elapsed_s"] > previous, label + " time")
            previous = s["elapsed_s"]
            require(len(s["x11_bytes"]) == 2 and min(s["x11_bytes"]) > 0, label + " X11")
        durations[arm].append(previous)
        if arm == "combined":
            hashes = hashes or record["sha256"]
            require(hashes == record["sha256"], label + " input changed")
            require(all(b > a for a, b in zip(samples[0]["x11_bytes"],
                                               samples[-1]["x11_bytes"])), label + " traffic")
            for n, s in enumerate(samples, 1):
                require(s["d3d11_readbacks"] == n * 32, label + " D3D11")
            progress = samples[-1]["glx_intervals"] - samples[0]["glx_intervals"]
            require(progress >= 2, label + " GLX")
            intervals += progress
            readbacks += samples[-1]["d3d11_readbacks"]
    require(ids == {a + str(i) for a in "CDEF" for i in range(1, 4)}, "trial set")
    for arm, values in durations.items():
        print(f"{arm}: {len(values)}/{counts[arm]} complete, "
              f"median {median(values):.3f} s, range {min(values):.3f}-{max(values):.3f} s")
    print(f"Completed combined runs: {readbacks} D3D11 readbacks, {intervals} GLX reports")


if __name__ == "__main__":
    path = Path(__file__).resolve().parents[1] / "evidence" / "trials.json"
    report(json.loads(path.read_text(encoding="utf-8")))
