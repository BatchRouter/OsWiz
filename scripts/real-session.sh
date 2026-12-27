#!/usr/bin/env bash
# Run only under real-display.sh, in its synthetic, network-isolated session.
set -euo pipefail
[[ $HOME == /home/wiz && $DISPLAY == :71 && -S /output/display.sock && -x /opt/wiz/bin/shellwiz ]] || exit 2
export XDG_CONFIG_HOME=$HOME/.config XDG_DATA_HOME=$HOME/.local/share XDG_CACHE_HOME=$HOME/.cache
export GSETTINGS_BACKEND=keyfile
mkdir -p "$HOME/.local/state" "$HOME/Desktop"
# Use ShellWiz's built-in Silk background instead of the distribution's
# missing default GNOME image. Changes in Settings last for this session.
mkdir -p "$XDG_CONFIG_HOME/ShellWiz"
printf '%s\n' '{"mode":"ours"}' >"$XDG_CONFIG_HOME/ShellWiz/wallpaper.json"
mouse=org.gnome.desktop.peripherals.mouse
gsettings get "$mouse" natural-scroll >/dev/null
# The private X server uses absolute coordinates. Only map buttons and
# wheel direction here. Never apply pointer acceleration to coordinates.
apply_buttons() {
    local primary='1 2 3' wheel='4 5'
    if [[ $(gsettings get "$mouse" left-handed) == true ]]; then primary='3 2 1'; fi
    if [[ $(gsettings get "$mouse" natural-scroll) == true ]]; then wheel='5 4'; fi
    # This Xtigervnc display advertises ten buttons. Keep the others intact.
    xmodmap -e "pointer = $primary $wheel 6 7 8 9 10"
}
apply_buttons
gsettings monitor "$mouse" | while read -r name _; do
    case "$name" in natural-scroll:|left-handed:) apply_buttons ;; esac
done >/output/buttons.log 2>&1 &
if [[ -f /opt/wiz/lib/kernelwiz/profiles.json ]]; then
    # This file lives only in the synthetic home. Keep normal TermWiz tabs
    # on their standard profile and add the named program profiles.
    mkdir -p "$XDG_CONFIG_HOME/TermWiz"
    install -m 600 /opt/wiz/lib/kernelwiz/profiles.json "$XDG_CONFIG_HOME/TermWiz/settings.json"
fi
# Only the read-only, staged suite supplies launchers. Keep the upstream names and icons.
for entry in /opt/wiz/share/applications/*.desktop; do
    case "${entry##*/}" in shellwiz*|filewiz-view.desktop) continue ;; esac
    grep -Eq '^(Hidden|NoDisplay)=true' "$entry" && continue
    # Keep the same slot for the source and GitHub package versions.
    filename=${entry##*/}
    if [[ $filename == com.batchrouter.FileWiz.desktop ]]; then filename=filewiz.desktop; fi
    if [[ $filename == com.batchrouter.KeyWiz.desktop ]]; then filename=keywiz.desktop; fi
    if [[ $filename == com.batchrouter.TermWiz.desktop ]]; then filename=termwiz.desktop; fi
    install -m 700 "$entry" "$HOME/Desktop/$filename"
done
# Only the hardware profile has a private display device. A guest window
# comes from the packaged Ubuntu binary running on KernelWiz.
if [[ ${OSWIZ_ACCEL:-} == whp && -S /output/xeyes.sock && -S /output/xcalc.sock ]]; then
    while read -r order name program icon; do
        cat > "$HOME/Desktop/zz-$order.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$name
Comment=Run $name on KernelWiz
Exec=runwiz $program
TryExec=runwiz
Icon=$icon
Terminal=false
Categories=Utility;
EOF
        chmod 700 "$HOME/Desktop/zz-$order.desktop"
    done <<'APPS'
6 XEyes xeyes face-glasses
7 XCalc xcalc accessories-calculator
APPS
fi
shellwiz --session >/output/shell.log 2>&1 &
shell=$!
for _ in {1..200}; do
    if xprop -name 'ShellWiz Desktop' >/dev/null 2>&1; then break; fi
    if ! kill -0 "$shell" 2>/dev/null; then tail -30 /output/shell.log; exit 1; fi
    sleep .1
done
xprop -name 'ShellWiz Desktop' >/dev/null
xwininfo -root -tree > /output/windows.txt
echo SHELLWIZ_SESSION_STARTED
if [[ ${1:-} == pointer-check ]]; then
    # Observe packets from the external RFB client, without moving the
    # pointer ourselves. Never touch an existing viewer or host display.
    for pair in 100:120 1280:680 350:680 350:150 12:12 1420:870 710:400; do
        x=${pair%:*}
        y=${pair#*:}
        echo "$pair" >> /output/wanted
        for _ in {1..120}; do
            actual=$(xdotool getmouselocation --shell | awk 'NR <= 2' | paste -sd ' ')
            if [[ $actual == "X=$x Y=$y" ]]; then break; fi
            sleep .05
        done
        [[ $actual == "X=$x Y=$y" ]] || { echo "Wanted $pair, received $actual" >&2; exit 1; }
        echo "$actual" >> /output/received
    done
    exit 0
fi
if [[ ${1:-} == shell-check ]]; then
    # Use the installed shell's own screenshot probe in the synthetic home.
    mkdir -p "$HOME/evidence"
    cd "$HOME"
    timeout 90 shellwiz --render > /output/panels.log 2>&1
    for panel in closed start quick calendar network mixer trayapps notifications settings; do
        image="evidence/linux-$panel.png"
        [[ -s $image ]] || { echo "Missing $panel" >&2; exit 1; }
        cp "$image" /output/
    done
    # Send read-only page requests to the actual running session as well.
    : >/output/pages.txt
    for page in display keyboard sound network themes mouse; do
        shellwiz --settings "$page"
        sleep 1
        xwininfo -name Settings | grep 'Map State: IsViewable' >/dev/null
        kill -0 "$shell"
        echo "$page" >>/output/pages.txt
    done
    if [[ ${OSWIZ_RENDERER:-} == d3d12 ]]; then
        # Confirm actual taskbar and background clients loaded the WSL driver.
        for title in 'ShellWiz Desktop' 'Settings'; do
            id=$(xdotool search --onlyvisible --name "^$title$" | head -1)
            pid=$(xdotool getwindowpid "$id")
            [[ $(readlink "/proc/$pid/exe") == /opt/wiz/bin/shellwiz ]]
            grep -q 'libd3d12core.so' "/proc/$pid/maps"
            echo "$title loaded D3D12" >>/output/renderer.txt
        done
    fi
    echo SHELLWIZ_PANELS_VERIFIED
    sleep 3
    for choice in true false; do
        gsettings set "$mouse" left-handed "$choice"
        gsettings set "$mouse" natural-scroll "$choice"
        expected='1 2 3 4 5'
        if [[ $choice == true ]]; then expected='3 2 1 5 4'; fi
        for _ in {1..50}; do
            actual=$(xmodmap -pp | awk '$1 ~ /^[1-5]$/ {print $2}' | paste -sd ' ')
            if [[ $actual == "$expected" ]]; then break; fi
            sleep .1
        done
        echo "X11 pointer buttons $actual"
        [[ $actual == "$expected" ]] || exit 1
    done
    echo SHELLWIZ_BUTTONS_VERIFIED
    exit 0
fi
if [[ ${1:-} == file-check ]]; then
    # Drive FileWiz's own upstream verification mode against synthetic files.
    mkdir -p "$HOME/Documents/Project"/{src,evidence}
    cd "$HOME/Documents/Project"
    printf '%s\n' 'fn main() { println!("Hello from OsWiz"); }' > src/main.rs
    printf '%s\n' 'pub const EXAMPLE: u32 = 27;' > src/lib.rs
    printf '%s\n' '# Project' > README.md
    timeout 90 filewiz "$PWD" --verify-files > /output/file-check.log 2>&1
    for shot in filewiz filewiz-preview; do
        [[ -s evidence/$shot.png ]]
        cp "evidence/$shot.png" /output/
    done
    kill -0 "$shell"
    echo FILEWIZ_VERIFIED
    exit 0
fi
if [[ ${1:-} == verify ]]; then
    : > /output/wins
    failed=0
    for cmd in filewiz keywiz bootwiz taskwiz-desktop termwiz spacewiz hashwiz-desktop apiwiz-desktop benchwiz-desktop copywiz-desktop diskwiz exewiz grepwiz-desktop mcpwiz-desktop searchwiz sortwiz startwiz-setup storewiz watchwiz-desktop zipwiz-desktop; do
        "/opt/wiz/bin/$cmd" >"/output/$cmd.log" 2>&1 &
        pid=$!
        title=
        for _ in {1..80}; do
            id=$(xdotool search --onlyvisible --pid "$pid" 2>/dev/null | head -1 || true)
            if [[ -n $id ]]; then
                title=$(xdotool getwindowname "$id" 2>/dev/null || true)
                [[ -n $title ]] && break
            fi
            kill -0 "$pid" 2>/dev/null || break
            sleep .15
        done
        [[ -n $title ]] || failed=1
        printf '%s\t%s\n' "$cmd" "${title:-FAILED}" >>/output/wins
        kill -TERM "$pid" 2>/dev/null || true
        wait "$pid" || true
    done
    cat /output/wins
    kill -0 "$shell" || failed=1
    exit "$failed"
fi
# Only used with the synthetic 1440x900 desktop and its pinned launchers.
if [[ ${1:-} == shortcuts || ${1:-} == key-check || ${1:-} == guest-windows || ${1:-} == modules ]]; then
# The Settings title can be present before the first frame maps. Wait
# for its actual X11 map state before minimizing the first-use wizard.
welcome_visible() {
    xwininfo -name Settings 2>/dev/null | grep 'Map State: IsViewable' >/dev/null
}
# A session without a welcome window is also valid.
for attempt in {1..150}; do
    if [[ $1 == guest-windows && $attempt -ge 25 ]];then break;fi
    welcome_visible && break
    sleep .2
done
dismiss() {
    local welcome
    for _ in {1..30}; do
        if ! welcome_visible; then
            sleep .4
            welcome_visible || return 0
        fi
        welcome=$(xwininfo -name Settings | awk '/Window id:/ {print $4}')
        [[ -n $welcome ]] && xdotool windowminimize "$welcome"
        sleep .3
    done
    echo 'Welcome still covers desktop icons' >&2
    return 1
}
dismiss
sleep 2
if [[ ${1:-} == guest-windows ]]; then
    echo READY > /output/ready
    for _ in {1..1200}; do
        [[ ! -f /output/stop ]] || exit 0
        if [[ -f /output/report ]]; then
            xwininfo -root -tree > /output/tree
            rm -f /output/report
        fi
        sleep .1
    done
    exit 1
fi
if [[ ${1:-} == key-check ]]; then
    keywiz --self-check
    keywiz --version > /output/hotkeys.txt
    check_key() {
        local key=$1 title=$2 program=$3 win= pid
        if xdotool search --onlyvisible --name "^$title" >/dev/null 2>&1; then exit 1; fi
        xdotool key --clearmodifiers "ctrl+alt+$key"
        for _ in {1..70}; do
            win=$(xdotool search --onlyvisible --name "^$title" 2>/dev/null | head -1 || true)
            [[ -n $win ]] && break
            sleep .1
        done
        [[ -n $win ]] || { echo "No window for Ctrl+Alt+$key" >&2; exit 1; }
        pid=$(xdotool getwindowpid "$win")
        [[ $(readlink "/proc/$pid/exe") == "/opt/wiz/bin/$program" ]]
        echo "Ctrl+Alt+$key opened $title via /opt/wiz/bin/$program" >> /output/hotkeys.txt
        sleep 1
        timeout 5 xdotool windowactivate --sync "$win" key alt+F4
        sleep 1
    }
    # On Linux this opens the built-in Shortcuts page.
    check_key k Settings shellwiz
    check_key f FileWiz filewiz
    # Exercise the real KeyWiz file format in the disposable home. ShellWiz
    # should pick it up without a restart and unregister the old binding.
    config="$XDG_CONFIG_HOME/KeyWiz"
    grep -Eq '^Open FileWiz +Ctrl \+ Alt \+ F +active$' "$config/runtime.txt"
    printf '%s\n' '{"bindings":{"file_wiz":{"ctrl":true,"alt":true,"shift":false,"key":66}}}' > "$config/shortcuts.json"
    for _ in {1..70}; do
        if grep -Eq '^Open FileWiz +Ctrl \+ Alt \+ B +active$' "$config/runtime.txt"; then break; fi
        sleep .1
    done
    # Wait for the new global key grab before checking both chords.
    grep -Eq '^Open FileWiz +Ctrl \+ Alt \+ B +active$' "$config/runtime.txt"
    xdotool key --clearmodifiers ctrl+alt+f
    sleep 1
    if xdotool search --onlyvisible --name '^FileWiz' >/dev/null 2>&1; then exit 1; fi
    echo "Old Ctrl+Alt+f binding inactive after live remap" >> /output/hotkeys.txt
    check_key b FileWiz filewiz
    kill -0 "$shell"
    cat /output/hotkeys.txt
    exit 0
fi
if [[ $1 == modules ]]; then
    [[ -x /opt/wiz/bin/runwiz ]] || exit 1
    apps=(linux:463 windows:567 mac:671)
    if [[ -f /opt/wiz/lib/kernelwiz/busybox ]]; then apps+=(busybox:47); fi
    if [[ -f /opt/wiz/lib/kernelwiz/hwz.tar ]]; then apps+=(hwz:151); fi
    for pair in "${apps[@]}"; do
        kind=${pair%:*}
        dismiss
        # On a cold Mesa start the first frame can follow the window map.
        if [[ $kind == linux ]]; then sleep 4; dismiss; fi
        x=383
        if [[ $kind == busybox || $kind == hwz ]]; then x=489; fi
        xdotool mousemove "$x" "${pair#*:}" sleep .35 click --repeat 2 --delay 130 1
        for _ in {1..100}; do
            win=$(xdotool search --onlyvisible --name '^TermWiz' 2>/dev/null | head -1 || true)
            [[ -n $win ]] && break
            sleep .15
        done
        if [[ -z $win ]]; then
            xwininfo -root -tree >"/output/$kind.tree"
            echo "No TermWiz window for $kind" >&2
            exit 1
        fi
        [[ $(readlink "/proc/$(xdotool getwindowpid "$win")/exe") == /opt/wiz/bin/termwiz ]]
        xdotool windowactivate --sync "$win"
        sleep 3
        if [[ $kind == busybox ]]; then
            xdotool type --delay 80 'factor 65535 2027'
            xdotool key Return
            sleep 2
        fi
        if [[ $kind == hwz ]]; then
            xdotool type --delay 80 'sha256'
            xdotool key Return
            sleep 2
            xdotool type --delay 80 'self'
            xdotool key Return
            sleep 2
        fi
        xdotool key s Return
        report="$HOME/Documents/KernelWiz-$kind.txt"
        for _ in {1..100}; do
            [[ -s $report ]] && break
            sleep .2
        done
        [[ -s $report ]] || { echo "No report for $kind" >&2; exit 1; }
        cp "$report" "/output/module-$kind.txt"
        sleep 3
        xdotool key q Return
        sleep .6
        if xdotool search --onlyvisible --name '^TermWiz' >/dev/null; then
            xdotool windowclose "$win"
        fi
        sleep .8
    done
    kill -0 "$shell"
    exit 0
fi
: >/output/shortcuts.tsv
while read -r x y name; do
    dismiss
    sleep .5
    xdotool mousemove "$x" "$y" sleep .3 click --repeat 2 --delay 140 1
    for _ in {1..40}; do
        win=$(xdotool search --onlyvisible --name "^$name" 2>/dev/null | head -1 || true)
        [[ -n $win ]] && break
        sleep .15
    done
    if [[ -z $win ]]; then
        xwininfo -root -tree >"/output/$name.tree"
        echo "No window for $name" >&2
        exit 1
    fi
    pid=$(xdotool getwindowpid "$win")
    echo "$name $(readlink "/proc/$pid/exe")" >>/output/shortcuts.tsv
    sleep .35
    [[ $(readlink "/proc/$pid/exe") == /opt/wiz/* && $pid != "$shell" ]] || exit 1
    kill -TERM "$pid"
    sleep 1
done <<'APPS'
277 465 FileWiz
383 151 KeyWiz
383 254 SpaceWiz
383 357 TermWiz
383 47 SearchWiz
171 47 ExeWiz
171 151 GrepWiz
171 255 HashWiz
171 359 McpWiz
171 463 SortWiz
171 567 StartWiz
171 671 StoreWiz
277 151 WatchWiz
277 255 ZipWiz
277 359 CopyWiz
277 567 ApiWiz
277 671 DiskWiz
65 567 BootWiz
65 671 BenchWiz
277 47 TaskWiz
APPS
cat /output/shortcuts.tsv
[[ $(wc -l </output/shortcuts.tsv) == 20 ]]
exit 0
fi
wait "$shell"
