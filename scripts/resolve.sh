#!/usr/bin/env bash
# Probe one archive in isolation. No host package state or system sources are changed.
set -euo pipefail
case "${1:-}" in
  noble)
    key=${KEYRING:-/usr/share/keyrings/ubuntu-archive-keyring.gpg}
    sources="https://archive.ubuntu.com/ubuntu noble main universe
https://archive.ubuntu.com/ubuntu noble-updates main universe
https://security.ubuntu.com/ubuntu noble-security main universe" ;;
  trixie)
    key=${KEYRING:-/usr/share/keyrings/debian-archive-keyring.gpg}
    sources="https://deb.debian.org/debian trixie main" ;;
  *) echo 'Use noble or trixie with the matching archive keyring' >&2; exit 2 ;;
esac
test -r "$key" || { echo "Missing keyring $key" >&2; exit 1; }
agent=${2:-policykit-1-gnome}
[[ $agent == policykit-1-gnome || $agent == mate-polkit ]] || exit 2
dir=$(mktemp -d)
trap 'rm -rf -- "$dir"' EXIT
mkdir -p "$dir/lists/partial"
touch "$dir/empty"
while read -r line; do echo "deb [arch=amd64 signed-by=$key] $line"; done <<< "$sources" > "$dir/sources.list"
apt=(apt-get -o Dir::Etc::sourcelist="$dir/sources.list" -o Dir::Etc::sourceparts=-
  -o Dir::State::lists="$dir/lists" -o Dir::State::status="$dir/empty" -o Dir::Cache="$dir"
  -o APT::Sandbox::User="$(id -un)" -o Acquire::Languages=none -o APT::Update::Error-Mode=any)
"${apt[@]}" update
"${apt[@]}" --simulate --no-install-recommends install libc6 libgl1 libegl1 libx11-6 libxcursor1 \
  libxi6 libxkbcommon0 libxkbcommon-x11-0 xdg-utils libpam0g libseat1 libinput10 libgbm1 libudev1 \
  muffin cinnamon-session cinnamon-settings-daemon cinnamon-screensaver "$agent" network-manager \
  pulseaudio-utils tesseract-ocr upower xwayland greetd
