# Bundled console programs

Build the three x86-64 programs from the OsWiz root on Linux or WSL2. Put Clang and LLD on PATH. The build was verified with LLVM 18.1.3, using the unversioned tools in Ubuntu's `/usr/lib/llvm-18/bin`. No C library, guest SDK or OS image is required to build them.

```sh
bash apps/build.sh out/apps
python3 apps/check.py out/apps
```

The check runs the executable for the current host and compares every line of output with an independent calculation. On x64 Windows use `python apps/check.py out/apps` on the same files. On macOS use an x86-64-compatible Mac where local unsigned programs can run.

| Program | Report | Platform calls |
|---|---|---|
| `linux.elf` | All primes up to 100 and their count and sum | Linux x86-64 write and exit |
| `windows.exe` | Celsius to Fahrenheit from freezing to boiling in five-degree steps | KERNEL32.dll GetStdHandle, WriteFile, ExitProcess |
| `macos.macho` | First weekday and length of each month in 2027 | Darwin x86-64 BSD write and exit |

Each executable computes its report using integer arithmetic, writes the report to standard output and returns zero on success. A short write or a failed write returns one. The Windows application uses an import library created from the three names in `kernel32.def`. The macOS application has a conventional dyld path and libSystem load command. The local text stub supplies the library name for linking. The code calls the x86-64 Darwin kernel directly, so it has no lazy bindings. These fixtures exercise a narrow subset of each ABI. They do not use GUI toolkits or a language runtime.

See the [Linux and Darwin syscall references](../docs/kernelwiz.md) and Microsoft's [x64 calling convention](https://learn.microsoft.com/en-us/cpp/build/x64-calling-convention) and [WriteFile contract](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-writefile).
