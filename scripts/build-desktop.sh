#!/usr/bin/env bash
# Extract only the reviewed files from the pinned ShellWiz commit.
set -euo pipefail
out=${OUT:-out}
mkdir -p "$out/desktop"
d=$(realpath "$out/desktop")
src=$(mktemp -d)
trap 'rm -rf -- "$src"' EXIT
base=7621ee960fa5e550667bda93bc87d59faa9fa8bc
git -C "${SHELLWIZ:-../ShellWiz}" archive "$base" pictures LICENSE NOTICE \
  src/calculator.rs src/surfaces/search/rank.rs | tar -xf - -C "$src"
patch -s -d "$src" -p1 < desktop/shellwiz.patch
mkdir -p "$out/notices/ShellWiz" "$out/notices/DesignWiz"
cp "$src"/{LICENSE,NOTICE} "$out/notices/ShellWiz/"
cp desktop/assets/{LICENSE,NOTICE,Inter-LICENSE.txt} "$out/notices/DesignWiz/"

# Only the image generator and comparison tests run on the host.
rustc --edition 2024 --crate-type rlib --crate-name shellwiz_pictures -O \
  "$src/pictures/src/lib.rs" -o "$d/libshellwiz_pictures.rlib"
rustc --edition 2024 -O desktop/pictures.rs \
  --extern shellwiz_pictures="$d/libshellwiz_pictures.rlib" -o "$d/pictures"
"$d/pictures" "$d"
if [[ ${CHECK_SESSION:-0} == 1 ]]; then
    cargo test --locked --offline --manifest-path "$src/freestanding/Cargo.toml"
fi

export OSWIZ_APPS="$d/apps"
mkdir -p "$OSWIZ_APPS"
bash apps/build.sh "$OSWIZ_APPS"
target=x86_64-unknown-none
export OSWIZ_DESKTOP="$d/session.bin" OSWIZ_ASSETS="$d"
args=(--target "$target" -C panic=abort -C opt-level=3 -C relocation-model=static --edition 2024)
export RUSTFLAGS="-C relocation-model=static"
if [[ -n ${KW_SYSROOT:-} ]]; then
    args+=(--sysroot "$KW_SYSROOT")
    export RUSTFLAGS="$RUSTFLAGS --sysroot=$KW_SYSROOT"
fi
rustc "${args[@]}" --crate-type rlib --crate-name shellwiz_session \
  "$src/freestanding/src/lib.rs" -o "$d/libshellwiz_session.rlib"
rustc "${args[@]}" --crate-type rlib --crate-name notewiz native/notewiz/src/lib.rs -o "$d/libnotewiz.rlib"
rustc "${args[@]}" --extern notewiz="$d/libnotewiz.rlib" --crate-name oswiz_session -C link-arg=-Tdesktop/link.ld \
  --extern shellwiz_session="$d/libshellwiz_session.rlib" desktop/main.rs -o "$d/session.elf"
objcopy -O binary "$d/session.elf" "$OSWIZ_DESKTOP"
cargo build --locked --release --bin kernelwiz --target "$target" --features desktop
objcopy -O binary "${CARGO_TARGET_DIR:-target}/$target/release/kernelwiz" "$out/oswiz.bin"
sha256sum "$out/oswiz.bin"
