#!/usr/bin/env bash
set -euo pipefail

# Bash handles the prompts. The Python helper validates the selection,
# shows the installation plan, and makes changes after confirmation.

usage() {
    cat <<'EOF'
Usage: bash install.sh [--dry-run] [--path DIRECTORY]

Install the Fallout theme into an existing rEFInd installation. The installer
asks for the installation directory, graphics mode, and icon profile, then
previews its changes. Press Enter at the path prompt to use /boot/efi/EFI/refind.

  --dry-run           Inspect settings and report changes without writing.
  --path DIRECTORY    Select the rEFInd directory without probing for candidates.
  --help              Show this help and exit.

Requires Bash 4 or later and Python 3.9 or later. Run with sufficient write
access to the selected installation directory to apply changes.
EOF
}

fail() {
    printf 'Error: %s\n' "$1" >&2
    exit 1
}

read_answer() {
    # Preserve spaces and backslashes in paths. The caller names the variable
    # that receives the answer.
    printf '%s' "$1" >&2
    IFS= read -r "$2" || fail 'Input ended before a selection was made.'
}

parse_options() {
    dry_run=false
    install_path=''
    while (( $# )); do
        case "$1" in
            --dry-run)
                dry_run=true
                ;;
            --path)
                if (( $# < 2 )) || [[ -z "$2" || "$2" == --* ]]; then
                    fail '--path requires a directory.'
                fi
                install_path=$2
                shift
                ;;
            --help|-h)
                usage
                exit 0
                ;;
            *)
                fail "Unknown option '$1'. See --help."
                ;;
        esac
        shift
    done
}

check_dependencies() {
    local source_dir

    (( BASH_VERSINFO[0] >= 4 )) || fail 'Bash 4 or later is required.'
    command -v python3 >/dev/null || fail 'Install Python 3.9 or later and run this script again.'
    command -v dirname >/dev/null || fail 'Install dirname from GNU coreutils and run this script again.'
    python3 -B -c 'import sys; sys.exit(sys.version_info < (3, 9))' ||
        fail 'Python 3.9 or later is required.'

    # Resolve the helper relative to the script so the installer can run from
    # another working directory.
    source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
    helper=$source_dir/scripts/install-support.py
    [[ -f "$helper" ]] || fail 'The archive is missing scripts/install-support.py.'
}

choose_install_path() {
    local default_path=/boot/efi/EFI/refind
    local candidates_text answer index
    local -a candidates=()

    # An explicit --path skips discovery. Every path still goes through the
    # same validation before the installer asks about assets.
    if [[ -z "$install_path" ]]; then
        candidates_text=$(python3 -B "$helper" candidates)
        if [[ -n "$candidates_text" ]]; then
            mapfile -t candidates <<< "$candidates_text"
            printf 'Detected rEFInd installation directories:\n'
            for index in "${!candidates[@]}"; do
                printf ' %2d) %s\n' "$((index + 1))" "${candidates[index]}"
            done
        fi
        read_answer "Enter the rEFInd installation directory or a listed number [$default_path]: " answer
        install_path=${answer:-$default_path}
        for index in "${!candidates[@]}"; do
            if [[ "$answer" == "$((index + 1))" ]]; then
                install_path=${candidates[index]}
                break
            fi
        done
    fi
    install_path=$(python3 -B "$helper" check-path -- "$install_path")
}

choose_resolution() {
    local menu_options answer index
    local -a resolutions

    menu_options=$(python3 -B "$helper" resolutions)
    mapfile -t resolutions <<< "$menu_options"
    printf '\nChoose the resolution that rEFInd can use at boot. Firmware modes can differ from desktop modes.\n'
    for index in "${!resolutions[@]}"; do
        printf ' %2d) %s\n' "$((index + 1))" "${resolutions[index]}"
    done

    while true; do
        read_answer 'Resolution (number or WIDTHxHEIGHT): ' answer
        for index in "${!resolutions[@]}"; do
            if [[ "$answer" == "$((index + 1))" || "$answer" == "${resolutions[index]}" ]]; then
                resolution=${resolutions[index]}
                return 0
            fi
        done
        printf 'No matching background. Choose a resolution listed above.\n' >&2
    done
}

choose_icon_profile() {
    local profiles_text answer index name state detail
    local -a profile_rows profiles=() profile_states=()

    # The helper reports whether each profile fits the selected resolution.
    # Keep unavailable profiles visible so users can see why they cannot pick them.
    profiles_text=$(python3 -B "$helper" profiles "$resolution")
    mapfile -t profile_rows <<< "$profiles_text"
    printf '\nChoose an icon profile. The first number is the OS icon size and the second is the tool icon size, in pixels.\n'
    for index in "${!profile_rows[@]}"; do
        IFS=$'\t' read -r name state detail <<< "${profile_rows[index]}"
        profiles+=("$name")
        profile_states+=("$state")
        printf ' %2d) %-7s %s\n' "$((index + 1))" "$name" "$detail"
    done

    while true; do
        read_answer 'Icon profile (number or BIG-SMALL): ' answer
        for index in "${!profiles[@]}"; do
            if [[ "$answer" == "$((index + 1))" || "$answer" == "${profiles[index]}" ]]; then
                if [[ "${profile_states[index]}" == available ]]; then
                    profile=${profiles[index]}
                    return 0
                fi
                break
            fi
        done
        printf 'Choose a listed profile that fits this resolution.\n' >&2
    done
}

choose_firmware_mode() {
    local answer

    # Choosing a wallpaper and asking firmware to switch modes are separate
    # decisions. Only add a resolution directive after an explicit yes.
    printf '\nThe wallpaper is drawn pixel-for-pixel. If the active rEFInd mode differs, it can be cropped or bordered.\n'
    printf 'Only request a mode from rEFInd if your UEFI firmware offers it. The default uses your non-Fallout configuration.\n'
    while true; do
        read_answer "Set rEFInd's resolution directive to $resolution? [y/N] " answer
        case "${answer,,}" in
            y|yes)
                mode=request
                return 0
                ;;
            n|no|'')
                mode=keep
                return 0
                ;;
            *)
                printf 'Enter yes or no.\n' >&2
                ;;
        esac
    done
}

preview_and_apply() {
    local answer

    # Validate and show the same plan for dry runs and real installations.
    python3 -B "$helper" plan "$install_path" "$resolution" "$profile" "$mode"
    if [[ "$dry_run" == true ]]; then
        printf '\nDry run complete. No files were written.\n'
        return 0
    fi

    read_answer 'Proceed with installation? [y/N] ' answer
    case "${answer,,}" in
        y|yes)
            python3 -B "$helper" apply "$install_path" "$resolution" "$profile" "$mode"
            ;;
        *)
            printf 'Installation canceled. No files were written.\n'
            ;;
    esac
}

main() {
    # Stage 1. Parse command-line options and find the helper.
    parse_options "$@"
    check_dependencies

    # Stage 2. Find and verify the rEFInd installation.
    choose_install_path

    # Stage 3. Choose the wallpaper, icon profile, and firmware override.
    choose_resolution
    choose_icon_profile
    choose_firmware_mode

    # Stage 4. Preview the changes and install after confirmation.
    preview_and_apply
}

main "$@"
