#!/bin/bash
# Keep the Mac's bundled Bash 3.2 supported. Never execute files from the ISO.
set -euo pipefail
umask 077

usage() {
    cat <<'EOF'
Usage on Apple silicon, using absolute paths:
  bash launch.sh setup NEW_BUNDLE PRIVATE_ISO IPSW_SHA256 [--guest-tools]
  bash launch.sh setup-ipsw NEW_BUNDLE ORIGINAL.ipsw IPSW_SHA256 [--guest-tools]
  bash launch.sh resume NEW_BUNDLE IPSW_SHA256 [--guest-tools]
  bash launch.sh boot EXISTING_BUNDLE [--recovery | --guest-tools | --app-windows | --app-buttons]
Window mode needs a private output pipe on fd 4. Buttons also needs an input pipe on fd 5.
Guest tools attaches a temporary read-only share only on the requested boot.
Setup caches NEW_BUNDLE.ipsw. Resume rechecks that file before provisioning.
Setup-ipsw reads the original IPSW in place without creating a cache.
Existing bundles are never overwritten. Only boot can start an existing VM.
EOF
}

stop() {
    printf 'OsWiz: %s\n' "$1" >&2
    exit 2
}

confirm() {
    local answer
    printf 'Type %s to continue, or press Return to stop: ' "$1" >&2
    if ! IFS= read -r answer || [[ $answer != "$1" ]]; then
        stop 'Cancelled. Kept any imported media and VM files.'
    fi
}

verify_image() {
    local file=$1 expected=$2 hash
    [[ ! -L $file && -f $file && -s $file && -O $file && -r $file ]] || stop 'Expected a readable, regular IPSW you own.'
    echo 'Checking the IPSW against the trusted SHA-256…'
    hash=$(shasum -a 256 < "$file")
    [[ ${hash%% *} == "$expected" ]] || stop 'IPSW digest mismatch. Kept the file untouched.'
}

launch_main() (
    local src action vm image iso digest boot_mode parent version mode host tools
    src=$(cd -P -- "$(dirname -- "$BASH_SOURCE")" && pwd)
    action=${1:-}
    boot_mode=
    case "$action" in
        -h|--help) usage; exit 0 ;;
        setup|setup-ipsw)
            if [[ $# == 5 && $5 == --guest-tools ]]; then
                boot_mode=$5
            elif [[ $# != 4 ]]; then
                usage >&2; exit 2
            fi
            digest=$4 ;;
        resume)
            if [[ $# == 4 && $4 == --guest-tools ]]; then
                boot_mode=$4
            elif [[ $# != 3 ]]; then
                usage >&2; exit 2
            fi
            digest=$3 ;;
        boot)
            if [[ $# == 3 && ( ${3:-} == --recovery || ${3:-} == --guest-tools ||
                               ${3:-} == --app-windows || ${3:-} == --app-buttons ) ]]; then
                boot_mode=$3
            elif [[ $# != 2 ]]; then
                usage >&2; exit 2
            fi ;;
        *) usage >&2; exit 2 ;;
    esac
    vm=$2
    image="$vm.ipsw"
    if [[ $action == setup-ipsw ]]; then
        image=$3
        [[ $image == /*.[iI][pP][sS][wW] && $image != *[[:cntrl:]]* ]] ||
            stop 'Supply an absolute path to the original .ipsw file.'
    elif [[ $action == setup ]]; then
        iso=$3
    fi
    [[ $vm == /* && $vm != */ && $vm != */. && $vm != */.. && $vm != *[[:cntrl:]]* ]] ||
        stop 'Supply an absolute bundle path with no trailing slash.'
    [[ $(uname -s) == Darwin && $(uname -m) == arm64 && $EUID != 0 ]] ||
        stop 'Run in a regular user’s native arm64 terminal on an Apple silicon Mac.'
    version=$(sw_vers -productVersion)
    [[ $version =~ ^[0-9]+\. ]] && (( ${version%%.*} >= 14 )) || stop 'Requires macOS 14 or newer.'
    xcode-select -p >/dev/null 2>&1 || stop 'Select an installed Xcode or Command Line Tools first.'

    [[ ! -L $vm ]] || stop 'Refusing a symbolic link for the VM.'
    if [[ $action == boot ]]; then
        [[ -d $vm && -f $vm/Installed.plist && ! -L $vm/Installed.plist ]] ||
            stop 'Expected a complete OsWiz VM. Preserve any interrupted restore and use a new bundle.'
    else
        [[ -t 0 ]] || stop 'Setup and resume require an interactive terminal.'
        [[ ! -e $vm ]] || stop 'Bundle already exists. Use boot for a complete VM or choose a fresh path.'
        [[ $digest =~ ^[0-9a-fA-F]{64}$ ]] || stop 'Supply the trusted SHA-256 of the original IPSW.'
        digest=$(printf '%s' "$digest" | tr 'A-F' 'a-f')
        parent=$(dirname -- "$vm")
        [[ -d $parent && -O $parent && ! -L $parent ]] || stop 'Use a local directory you own.'
        mode=$(stat -f '%Lp' "$parent")
        [[ $mode =~ ^[0-7]{3,4}$ ]] && (( (8#$mode & 0022) == 0 )) ||
            stop 'Use a directory without group or public write access.'
        [[ ! -L $image ]] || stop 'Refusing linked restore media.'
        if [[ $action == setup ]]; then
            [[ ! -e $image ]] || stop 'Restore cache exists. Use resume to verify it or choose a new bundle path.'
            [[ $iso == /* && -f $iso && -s $iso && ! -L $iso && $iso != *[[:cntrl:]]* ]] ||
                stop 'Supply an absolute path to a regular local ISO.'
        else
            [[ -f $image && -s $image && -O $image && -r $image ]] || stop 'Expected a readable, regular IPSW you own.'
        fi
    fi

    # macOS Bash 3.2 unwinds function locals before the EXIT trap on
    # failure. Keep scratch in this function's subshell for its lifetime.
    scratch=$(mktemp -d "${TMPDIR:-/tmp}/oswiz-launch.XXXXXXXX") || stop 'Could not create a temporary build directory.'
    [[ -d $scratch && ! -L $scratch && -O $scratch ]] || stop 'Invalid temporary build directory.'
    trap 'rm -rf -- "$scratch"' EXIT
    /bin/bash "$src/build.sh" "$scratch/bin"
    host="$scratch/bin/oswiz-mac"
    "$host" capabilities
    # Fail before a large import or a persistent restore if the selected
    # SDK cannot build the optional guest binaries. Only boot gets this share.
    if [[ $boot_mode == --guest-tools ]]; then
        /bin/bash "$src/../windows/build.sh" "$scratch/windows"
        tools="$scratch/bin/OsWiz Tools"
        mkdir -m 700 "$tools"
        cp "$scratch/bin/oswiz-guest-ip" "$scratch/windows/oswiz-windows" "$tools/"
        ditto -c -k --keepParent "$scratch/windows/WindowSample.app" "$tools/WindowSample.zip" ||
            stop 'Could not package the guest sample.'
        chmod 444 "$tools/WindowSample.zip"
        chmod 555 "$tools/oswiz-guest-ip" "$tools/oswiz-windows"
        chmod 755 "$tools"
    fi

    if [[ $action == setup ]]; then
        xcrun --sdk macosx swiftc -swift-version 5 -parse-as-library -target arm64-apple-macosx14.0 \
            "$src/Import.swift" -o "$scratch/bin/oswiz-import"
        "$scratch/bin/oswiz-import" "$iso" "$image" --sha256 "$digest"
    elif [[ $action != boot ]]; then
        verify_image "$image" "$digest"
    fi

    if [[ $action != boot ]]; then
        "$host" inspect "$image"
        printf 'Install macOS into a new 128 GiB sparse VM at %s\n' "$vm"
        echo 'Review the applicable Apple license and confirm you have enough local free space.'
        confirm INSTALL
        [[ ! -e $vm && ! -L $vm ]] || stop 'The bundle path changed.'
        # A terminal prompt can stay open indefinitely. Recheck the bytes
        # after confirmation, immediately before passing them to Apple.
        verify_image "$image" "$digest"
        "$host" install "$image" "$vm"
    fi

    "$host" check "$vm"
    export OSWIZ_MAC_FIRST_BOOT=0
    if [[ $action != boot ]]; then
        echo 'Installation completed. You can also use boot later without the ISO.'
        if [[ $boot_mode == --guest-tools ]]; then
            echo 'This first boot will include the read-only guest tools share.'
        fi
        confirm BOOT
        export OSWIZ_MAC_FIRST_BOOT=1
    fi
    printf 'Guest IP helper available during this session at %s\n' "$scratch/bin/oswiz-guest-ip"
    if [[ $boot_mode == --guest-tools ]]; then
        echo 'Guest tools are shared read-only for this boot. Copy the three files from the shared volume in Finder.'
    fi
    if [[ $boot_mode == --app-windows || $boot_mode == --app-buttons ]]; then
        "$host" boot "$vm" "$boot_mode" &
        local child=$!
        exec 4>&- 5<&-
        wait "$child"
    elif [[ -n $boot_mode ]]; then
        "$host" boot "$vm" "$boot_mode"
    else
        "$host" boot "$vm"
    fi
)

if [[ $BASH_SOURCE == "$0" ]]; then
    export PATH=/usr/bin:/bin:/usr/sbin:/sbin
    if [[ ${1:-} == boot && ( ${3:-} == --app-windows || ${3:-} == --app-buttons ) ]]; then
        # Release inherited pipe copies so the consumer sees EOF when the
        # provider exits, while keeping the VM and temporary tools alive.
        launch_main "$@" &
        child=$!
        exec 4>&- 5<&-
        wait "$child"
    else
        launch_main "$@"
    fi
fi
