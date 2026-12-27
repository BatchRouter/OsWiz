#!/usr/bin/env bash
# Run only under real-display.sh, in its synthetic, network-isolated session.
set -euo pipefail
[[ $HOME == /home/wiz && $DISPLAY == :71 && -S /output/display.sock && -x /opt/wiz/bin/shellwiz ]] || exit 2
export XDG_CONFIG_HOME=$HOME/.config XDG_DATA_HOME=$HOME/.local/share XDG_CACHE_HOME=$HOME/.cache
export GSETTINGS_BACKEND=keyfile
mkdir -p "$HOME/.local/state" "$HOME/Desktop"
if [[ -f /opt/wiz/lib/kernelwiz/profiles.json ]]; then
    # This file lives only in the synthetic home. Keep normal TermWiz tabs
    # on their standard profile and add three named program profiles.
    mkdir -p "$XDG_CONFIG_HOME/TermWiz"
    install -m 600 /opt/wiz/lib/kernelwiz/profiles.json "$XDG_CONFIG_HOME/TermWiz/settings.json"
fi
# Only the read-only, staged suite supplies launchers. Keep the upstream names and icons.
for entry in /opt/wiz/share/applications/*.desktop; do
    case "${entry##*/}" in shellwiz*|filewiz-view.desktop) continue ;; esac
    grep -Eq '^(Hidden|NoDisplay)=true' "$entry" && continue
    install -m 700 "$entry" "$HOME/Desktop/"
done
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
if [[ ${1:-} == shortcuts || ${1:-} == modules ]]; then
# The Settings title can be present before the first frame maps. Wait
# for its actual X11 map state before minimizing the first-use wizard.
welcome_visible() {
    xwininfo -name Settings 2>/dev/null | grep 'Map State: IsViewable' >/dev/null
}
for _ in {1..150}; do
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
if [[ $1 == modules ]]; then
    [[ -x /opt/wiz/bin/runwiz ]] || exit 1
    for pair in linux:463 windows:567 mac:671; do
        kind=${pair%:*}
        dismiss
        xdotool mousemove 383 "${pair#*:}" sleep .35 click --repeat 2 --delay 130 1
        for _ in {1..100}; do
            win=$(xdotool search --onlyvisible --name '^TermWiz' 2>/dev/null | head -1 || true)
            [[ -n $win ]] && break
            sleep .15
        done
        [[ -n $win && $(readlink "/proc/$(xdotool getwindowpid "$win")/exe") == /opt/wiz/bin/termwiz ]]
        xdotool windowactivate --sync "$win"
        sleep 3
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
