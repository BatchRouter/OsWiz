# Import the IPSW from a combined OsWiz ISO on a Mac

Use this standalone helper on a Mac with a local copy of the private
OsWiz ISO. It copies only `macos/restore.ipsw`. It never mounts the ISO,
attaches a disk, downloads an image, accepts a license or starts a VM.
The importer uses Foundation, Darwin and [Apple CryptoKit SHA-256](https://developer.apple.com/documentation/cryptokit/sha256).
Python and the Virtualization entitlement are unnecessary for this step.

## Build and import

From the checkout root in a native Apple silicon terminal on macOS 14+
with Xcode 15+ or matching command line tools, use a regular account.
Choose a fresh output directory on a local volume with hard link support
and enough free space for the entire IPSW. Keep the ISO and the new
directory outside the source checkout. No group or public write permission
is allowed on the destination directory.

```sh
set -e
src="$PWD/media/macos/host"
work="/absolute/path/to/new-private-import-directory"
iso="/absolute/path/to/Private.iso"
mkdir -m 700 "$work"
xcrun --sdk macosx swiftc -swift-version 5 -parse-as-library \
    "$src/Import.swift" -o "$work/oswiz-import"
"$work/oswiz-import" "$iso" "$work/Restore.ipsw" --sha256 "${MAC_SHA:?Set the trusted IPSW SHA-256}"
```

Set `MAC_SHA` to the 64 hexadecimal digits recorded for the **original
IPSW** independently of the ISO. Use the same trusted value supplied to
`media/make.py --macos-sha256`. The whole ISO has a different hash.
If you no longer have an independent digest, recover it from your trusted
source before importing. The manifest on the ISO cannot authenticate itself.

Progress goes to standard error. Exit 0 and 100% indicate that the verified
file was published. Any ordinary error exits 1. An existing output path,
including a symlink, is never replaced. A hidden 0600 staging file in the
same directory is removed on normal return or error. Forced termination or
power loss may leave a hidden `.oswiz-*.partial` file. Never use a partial
file as installation media.

Build the [Mac VM host](README.md#build-and-run-on-the-mac) separately.
Use its capability and Apple restore checks before choosing whether to
install. Set `tool` to the absolute path of `oswiz-mac`.

```sh
"$tool" capabilities && "$tool" inspect "$work/Restore.ipsw"
```

## Validation scope

The reader accepts the primary ISO 9660 directory layout written by
`media/make.py` with OSWIZ volume ID, 2048-byte sectors, format 1,
a `ShellWiz` or `ShellWiz-UEFI-probe` profile and the KernelWiz-first boot sequence. It checks both
byte orders, record boundaries, plain ISO names, the unique Mac directory
and manifest, and contiguous level 3 extents in directory order. It reads
at most 1 MiB per payload chunk or directory, and at most 64 KiB for
the plain ASCII JSON manifest. Escaped JSON and duplicate keys are outside
this format. A single extent and a consecutive multi-extent file both work.

The restore size and trusted hash must agree with the manifest's file and
Mac records. The importer hashes the actual copied bytes, checks source
identity and timestamps again, and publishes by an exclusive hard link.
It verifies the requested byte stream only. It does not inspect the IPSW
ZIP, verify Apple's signature, authorize use of an OS, validate unrelated
disc contents or establish that a specific Mac can install it. For a full
payload check with Python, see [combined media verification](../../README.md).

## Synthetic tests

Use the same `src` and `work` variables as above. These tests require
no ISO, restore image or VM. They create a temporary ~1 MiB payload.

```sh
xcrun --sdk macosx swiftc -swift-version 5 -parse-as-library -D IMPORT_TESTS \
    "$src/Import.swift" "$src/ImportTests.swift" -o "$work/import-tests"
"$work/import-tests"
```

The tests cover single and multiple extents, both desktop profiles,
progress, bad digests, damaged metadata and payloads, duplicate keys,
truncation, fragmentation, destination collisions and symlinks, source
replacement and cleanup. A final-byte change in the second extent must
fail SHA-256 verification before progress reaches 100%.

### Linux test build

On Ubuntu with Swift, Python 3 and the system OpenSSL development headers
(`libssl-dev`), run from the checkout root:

```sh
REQUIRE_SWIFT=1 bash media/macos/host/test.sh
```

The script creates a temporary Swift module map for the system OpenSSL
EVP header. Only the Linux `IMPORT_TESTS` executable uses this SHA-256
adapter. Linux also exposes the file timestamps under different field
names. Both platforms run the same ISO reader, manifest checks, streaming
copy loop, digest comparison, publication and cleanup. Production builds
require macOS and use CryptoKit. The script downloads nothing.

Swift 6.0.3 compiled and ran the synthetic suite in Swift 5 language mode
on x86-64 Ubuntu 24.04 under WSL2. The macOS build and its CryptoKit
integration still need a native Mac run. No real restore media was imported.
