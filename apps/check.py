"""Check the native report on a Linux, Windows or macOS x86-64 host."""
import calendar
import difflib
import math
from pathlib import Path
import subprocess
import sys


def prime_report():
    primes = [
        n for n in range(2, 101)
        if all(n % d for d in range(2, math.isqrt(n) + 1))
    ]
    rows = ["".join(f"{p:4}" for p in primes[i:i + 5]) for i in range(0, len(primes), 5)]
    return ["Prime numbers through 100", "", *rows, "",
            f"Count: {len(primes)}   Sum: {sum(primes)}"]


def temperature_report():
    rows = [f"{c:6}{round(c * 1.8 + 32):12}" for c in range(0, 101, 5)]
    return ["Temperature converter", "", " Celsius   Fahrenheit", *rows]


def calendar_report():
    rows = ["Calendar for 2027", "", "Month   First day   Days"]
    for month in range(1, 13):
        first, days = calendar.monthrange(2027, month)
        rows.append(f"{calendar.month_abbr[month]}     {calendar.day_abbr[first]}{days:12}")
    return rows


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 apps/check.py OUTPUT_DIRECTORY")
    name, expected = {
        "linux": ("linux.elf", prime_report),
        "win32": ("windows.exe", temperature_report),
        "darwin": ("macos.macho", calendar_report),
    }[sys.platform]
    program = (Path(sys.argv[1]) / name).resolve()
    actual = subprocess.check_output([program], timeout=5, text=True, encoding="ascii")
    diff = list(difflib.unified_diff(expected(), actual.splitlines(), lineterm=""))
    if diff:
        sys.exit("\n".join(diff))
    print(f"{name} passed on {sys.platform} with {len(actual.splitlines())} lines")
