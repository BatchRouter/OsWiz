#!/usr/bin/env bash
# Run only under real-display.sh, in its synthetic, network-isolated session.
set -euo pipefail
[[ $HOME == /home/wiz && $DISPLAY == :71 && -S /output/display.sock && -x /opt/wiz/bin/shellwiz ]] || exit 2
export XDG_CONFIG_HOME=$HOME/.config XDG_DATA_HOME=$HOME/.local/share XDG_CACHE_HOME=$HOME/.cache
export GSETTINGS_BACKEND=keyfile
mkdir -p "$HOME/.local/state" "$HOME/Desktop"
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
if [[ ${1:-} == shortcuts ]]; then
for _ in {1..70}; do
    xdotool search --onlyvisible --name '^Settings$' >/dev/null && break
    sleep .25
done
# The Welcome window can map before it paints its first interactive frame.
# Minimize it through the window manager before testing desktop coordinates.
dismiss() {
    local welcome
    for _ in {1..20}; do
        welcome=$(xdotool search --onlyvisible --name '^Settings$' 2>/dev/null | head -1 || true)
        [[ -n $welcome ]] || return 0
        xdotool windowminimize "$welcome" || true
        sleep .3
    done
    echo 'Welcome still covers desktop icons' >&2
    return 1
}
dismiss
sleep 2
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
