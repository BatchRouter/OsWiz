#!/usr/bin/env bash
# Ubuntu 24.04 amd64, using Ubuntu's signed APT indexes and no installed Wine.
set -euo pipefail
out=$(realpath -m "${OUT:-out}")
mkdir -p "$out"
init="${CARGO_TARGET_DIR:-linux/target}/x86_64-unknown-linux-gnu/release/oswiz-init"
if [[ ! -x "$init" ]]; then bash scripts/build-linux.sh; fi
if [[ $# == 0 ]]; then
  rustc --edition 2024 fixtures/event.rs --target x86_64-pc-windows-msvc \
    -C linker=rust-lld -C opt-level=s -C panic=abort -C link-arg=/entry:start \
    -C link-arg=/subsystem:console -C link-arg=/Brepro -o "$out/event.exe"
  probe=$out/event.exe
else
  probe=$1
fi
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
if [[ -n "${DEBS:-}" ]]; then
  cp "$DEBS"/{libwine_9.0~repack-4build3_amd64,wine64_9.0~repack-4build3_amd64,libz-mingw-w64_1.3.1+dfsg-1_all}.deb "$root/"
else
  (cd "$root" && apt-get download wine64=9.0~repack-4build3 libwine=9.0~repack-4build3 libz-mingw-w64=1.3.1+dfsg-1)
fi
(cd "$root" && sha256sum -c - <<'SUMS'
eb421a3660bfdc090d70ce16b06aadfde1c2bce2593292023e520988f45d009e  libwine_9.0~repack-4build3_amd64.deb
7f4f912b21917f28c281c99e3244ee801be2e20f0a23cd9f6d37acc97f5041ff  wine64_9.0~repack-4build3_amd64.deb
eb4ffd7e941578c58a323331b6b6953cef8a0bd61d6e0ba82f1b9b6e66650d16  libz-mingw-w64_1.3.1+dfsg-1_all.deb
SUMS
)
for deb in "$root"/*.deb; do dpkg-deb -x "$deb" "$root"; done
python3 scripts/image.py "$init" "$out/windows.cpio" --wine-root "$root" --probe "$probe"
sha256sum "$probe" "$out/windows.cpio"
