#!/usr/bin/env bash
# Build the original Rust CLI from a pinned, locally supplied source archive.
set -euo pipefail
umask 077
archive=${1:?Pass the pinned HashWiz source tar.gz}
dest=${2:?Pass a new directory for the module and notices}
[[ ! -e $dest && ! -L $dest && $(id -u) != 0 ]] || exit 1
printf '%s  %s\n' d0ed248e8c027fa938834507be73b370cfa49e58b68f60838d429a01eb7e55f5 "$archive" | sha256sum -c -
temp=$(mktemp -d)
trap 'rm -rf -- "$temp"' EXIT
mkdir "$temp/source" "$temp/volume"
tar -xzf "$archive" --no-same-owner --strip-components=1 -C "$temp/source"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$temp/target}"
export CARGO_PROFILE_RELEASE_OPT_LEVEL=s CARGO_PROFILE_RELEASE_LTO=fat
export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=1 CARGO_PROFILE_RELEASE_STRIP=symbols
export CARGO_PROFILE_RELEASE_PANIC=abort
target=x86_64-unknown-linux-musl
export CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_RUSTFLAGS="${KW_MUSL_SYSROOT:+--sysroot=$KW_MUSL_SYSROOT }-C relocation-model=static -C link-arg=-Wl,-Ttext-segment=0x400000"
cargo build --manifest-path "$temp/source/Cargo.toml" --locked --release --no-default-features --bin hwz --target "$target"
install -m 755 "$CARGO_TARGET_DIR/$target/release/hwz" "$temp/volume/hwz"
printf 'Hello from KernelWiz\n' > "$temp/volume/message.txt"
: > "$temp/volume/empty.txt"
chmod 644 "$temp/volume/"*.txt
mkdir "$dest"
cp "$temp/source"/{LICENSE,NOTICE,Cargo.lock,README.md} "$dest/"
tar --format=ustar --owner=0 --group=0 --mtime=@0 -cf "$dest/hwz.tar" -C "$temp/volume" hwz message.txt empty.txt
[[ $(stat -c %s "$dest/hwz.tar") -le 2097152 ]]
(cd "$dest" && sha256sum hwz.tar LICENSE NOTICE Cargo.lock README.md > SHA256SUMS)
sha256sum "$temp/volume/hwz" "$dest/hwz.tar"
