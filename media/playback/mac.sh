#!/bin/bash
# For a disposable hosted macOS runner only.
# Optional: --appkit /path/to/reader --chroma I420 --stream-vm /path/to/boot-directory
set -euo pipefail
test "$(uname -m)" = arm64
for ((i=1; i<=$#; i++)); do
    if [[ ${!i} == --stream-vm ]]; then
        j=$((i + 1))
        boot=${!j:-}
        if [[ $boot != /* || ! -f $boot/vmlinuz || ! -f $boot/initrd.gz ]]; then
            echo 'Supply --stream-vm with an absolute directory containing vmlinuz and initrd.gz.' >&2
            exit 2
        fi
    fi
done
cd "$RUNNER_TEMP"
curl -fsSL --retry 3 --max-time 120 https://download.videolan.org/pub/vlc/3.0.24/macosx/vlc-3.0.24-arm64.dmg -o vlc.dmg
echo "64a89d93cdd30b0e97131743e246373db82d6826ea882d265d46d74b136da2b7  vlc.dmg" | shasum -a 256 -c -
mkdir -m 700 volume
hdiutil attach -nobrowse -readonly -mountpoint "$RUNNER_TEMP/volume" vlc.dmg
trap 'hdiutil detach "$RUNNER_TEMP/volume"' EXIT
ditto volume/VLC.app VLC.app
codesign --verify --deep --strict VLC.app
/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' VLC.app/Contents/Info.plist
defaults write org.videolan.vlc SUEnableAutomaticChecks -bool false
defaults write org.videolan.vlc SUHasLaunchedBefore -bool true
python3 -B "$GITHUB_WORKSPACE/media/playback/player.py" --vlc "$RUNNER_TEMP/VLC.app/Contents/MacOS/VLC" \
  --video "$RUNNER_TEMP/OsWiz-1080p60.mp4" --sha256 "$CLIP_SHA256" --mode "$VLC_MODE" "$@"
