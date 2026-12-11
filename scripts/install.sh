#!/usr/bin/env bash
set -euo pipefail
umask 077

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
translator=$(command -v python3) || translator=/usr/bin/python3
if ! "$translator" -I -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    printf '%s\n' 'Python 3.11 or later is required. See docs/INSTALACION.md.' >&2
    exit 1
fi

message() {
    "$translator" -I -B -c '
import sys

sys.path.insert(0, sys.argv[1])
from swayshell.config import configured_language
from swayshell.i18n import t, using_language

with using_language(configured_language()):
    print(t(sys.argv[2], **dict(arg.split("=", 1) for arg in sys.argv[3:])))
' "$root/lib" "$@"
}

fail() {
    message "$@" >&2
    exit 1
}

uninstall=false
dry_run=false
no_reload=false
sway_options=()
for argument in "$@"; do
    case $argument in
        --uninstall) uninstall=true ;;
        --dry-run) dry_run=true ;;
        --no-reload) no_reload=true ;;
        --keep-original-bar) sway_options+=(--keep-original-bar) ;;
        -h|--help)
            message install.usage "script=${0##*/}"
            exit 0
            ;;
        *)
            message install.unknown_option "option=$argument" >&2
            exit 2
            ;;
    esac
done

dependencies=(python3 systemctl)
if ! $uninstall; then
    dependencies+=(quickshell sway)
fi
missing=()
for executable in "${dependencies[@]}"; do
    if ! command -v "$executable" >/dev/null; then
        missing+=("$executable")
    fi
done
if (( ${#missing[@]} )); then
    fail install.missing_dependencies "dependencies=${missing[*]}"
fi

if ! $uninstall; then
    for executable in foot sudo fastfetch fzf; do
        if ! command -v "$executable" >/dev/null; then
            missing+=("$executable")
        fi
    done
    if (( ${#missing[@]} )); then
        message install.missing_optional_dependencies "dependencies=${missing[*]}" >&2
    fi
    for executable in wl-copy qrencode fwupdmgr lspci; do
        if ! command -v "$executable" >/dev/null; then
            message "install.optional_${executable//-/_}" >&2
        fi
    done
fi

case ${XDG_CONFIG_HOME:-} in
    /*) config_home=$XDG_CONFIG_HOME ;;
    *) config_home=$HOME/.config ;;
esac
config_dir=$config_home/swayshell
app=$config_dir/app
cli=$HOME/.local/bin/swayshellctl
unit_dir=$config_home/systemd/user
legacy_unit=sway-bar.service
unit=swayshell.service
unit_path=$unit_dir/$unit
sway_config=$config_home/sway/config
legacy_sway_config=$HOME/.sway/config

exists() {
    [[ -e $1 || -L $1 ]]
}

owns_link() {
    [[ -L $1 && ( $1 -ef $2 || $(readlink -- "$1") == "$2" ) ]]
}

owns_unit() {
    [[ -f $unit_path && ! -L $unit_path ]] &&
        { cmp -s -- "$root/systemd/$unit" "$unit_path" ||
            matches_previous_unit; }
}

matches_previous_unit() {
    # Identify copies left by older installers while preserving unrelated units.
    grep -Fxq 'WorkingDirectory=%E/swayshell/app' "$unit_path" &&
        grep -Fxq \
            -e 'ExecStart=quickshell --no-color -p %E/swayshell/app/shell/shell.qml' \
            -e "ExecStart=/usr/bin/env \"I3SOCK=\${SWAYSOCK}\" /usr/bin/quickshell --no-color -p %E/swayshell/app/shell/shell.qml" \
            "$unit_path"
}

ensure_directory() {
    if [[ ! -d $1 ]]; then
        ensure_directory "$(dirname -- "$1")"
        install -d -m 700 -- "$1"
    fi
}

edit_sway() {
    python3 "$root/scripts/sway-autostart.py" "$@" --keybindings "$config_dir/keybindings.conf"
}

in_sway() {
    [[ -n ${WAYLAND_DISPLAY:-} && -n ${SWAYSOCK:-} && -S $SWAYSOCK ]]
}

if $uninstall; then
    # The active config may have changed since installation.
    sway_configs=("$sway_config")
    if [[ ! $legacy_sway_config -ef $sway_config && $legacy_sway_config != "$sway_config" ]]; then
        sway_configs+=("$legacy_sway_config")
    fi
    for path in "${sway_configs[@]}"; do
        edit_sway "$path" --uninstall --dry-run
    done
    if $dry_run; then
        for path in "${sway_configs[@]}"; do
            message install.dry_uninstall_sway "path=$path"
        done
        message install.dry_uninstall_files "unit=$unit_path" "app=$app" "cli=$cli"
        exit 0
    fi
    if owns_unit; then
        systemctl --user disable --now "$unit"
    fi
    for path in "${sway_configs[@]}"; do
        edit_sway "$path" --uninstall
    done
    if owns_unit; then
        rm -- "$unit_path"
        systemctl --user daemon-reload
    fi
    if owns_link "$cli" "$root/bin/swayshellctl"; then rm -- "$cli"; fi
    if owns_link "$app" "$root"; then rm -- "$app"; fi
    message install.uninstalled
    exit 0
fi

if exists "$legacy_sway_config"; then
    sway_config=$legacy_sway_config
fi
for link in "$app" "$cli"; do
    destination=$root
    if [[ $link == "$cli" ]]; then destination=$root/bin/swayshellctl; fi
    if exists "$link" && ! owns_link "$link" "$destination"; then
        fail install.unmanaged_path "path=$link"
    fi
done
if exists "$unit_path" && ! owns_unit; then
    fail install.unmanaged_unit "unit=$unit_path"
fi
preview=--check
if $dry_run; then preview=--dry-run; fi
edit_sway "$sway_config" "$preview" "${sway_options[@]}"
if exists "$unit_dir/$legacy_unit.d"; then
    message install.legacy_dropins "path=$unit_dir/$legacy_unit.d" "unit=$unit" >&2
fi
if $dry_run; then
    message install.dry_install "config=$config_dir" "cli=$cli" "unit=$unit_path"
    message install.dry_configure_sway "legacy_unit=$legacy_unit" "path=$sway_config"
    if in_sway; then
        message install.dry_start "unit=$unit"
        if ! $no_reload; then message install.dry_reload; fi
    else
        message install.dry_wait
    fi
    exit 0
fi

# Check the manager before making changes, even when installing outside Sway.
systemctl --user show-environment >/dev/null
installed_units=$(systemctl --user list-unit-files --no-legend --no-pager)
running=false
if systemctl --user is-active --quiet "$unit"; then
    running=true
else
    # Migrate before creating the destination. On restart, ExecStartPre prepares it.
    "$root/bin/swayshellctl" apply --if-missing
fi

ensure_directory "$config_dir"
ensure_directory "$config_dir/modules"
ensure_directory "${cli%/*}"
ensure_directory "$unit_dir"
if ! exists "$app"; then ln -sT -- "$root" "$app"; fi
if ! exists "$cli"; then ln -sT -- "$root/bin/swayshellctl" "$cli"; fi

edit_sway "$sway_config" "${sway_options[@]}"

old_path=$unit_dir/$legacy_unit
# A dangling wants/requires link may be invisible in list-unit-files.
legacy_links=()
for link in "$unit_dir"/*.wants/"$legacy_unit" "$unit_dir"/*.requires/"$legacy_unit"; do
    if [[ -L $link ]]; then legacy_links+=("$link"); fi
done
if exists "$old_path" || (( ${#legacy_links[@]} )) ||
    [[ $installed_units =~ (^|$'\n')"$legacy_unit"[[:blank:]] ]]; then
    broken=false
    for link in "$old_path" "${legacy_links[@]}"; do
        if [[ -L $link && ! -e $link ]]; then broken=true; fi
    done
    if ! systemctl --user disable --now "$legacy_unit"; then
        if ! $broken; then fail install.disable_failed "unit=$legacy_unit"; fi
        if systemctl --user is-active --quiet "$legacy_unit"; then
            systemctl --user stop "$legacy_unit"
        fi
        if (( ${#legacy_links[@]} )); then rm -f -- "${legacy_links[@]}"; fi
    fi
    rm -f -- "$old_path"
    message install.legacy_removed "unit=$legacy_unit" >&2
fi

if ! cmp -s -- "$root/systemd/$unit" "$unit_path"; then
    temporary=$(mktemp -- "$unit_dir/.swayshell.service.XXXXXXXX")
    trap 'rm -f -- "$temporary"' EXIT
    install -m 644 -- "$root/systemd/$unit" "$temporary"
    mv -fT -- "$temporary" "$unit_path"
    trap - EXIT
fi
if [[ $installed_units =~ (^|$'\n')"$unit"[[:blank:]]+enabled(-runtime)?([[:blank:]]|$) ]]; then
    # Retire the old target enablement. The Sway block starts the unit with its session environment.
    systemctl --user disable "$unit"
fi
systemctl --user daemon-reload

if in_sway; then
    systemctl --user import-environment WAYLAND_DISPLAY SWAYSOCK
    # A newly installed unit may not have been loaded yet.
    systemctl --user reset-failed "$unit" 2>/dev/null || true
    if $running; then
        systemctl --user restart "$unit"
    else
        systemctl --user start "$unit"
    fi
    if ! $no_reload && ! swaymsg reload >/dev/null 2>&1; then
        message install.reload_failed >&2
    fi
    if command -v pgrep >/dev/null && pgrep -u "$EUID" -x waybar >/dev/null; then
        message install.waybar_running >&2
    fi
else
    message install.next_login
fi
if [[ :$PATH: != *":${cli%/*}:"* ]]; then
    message install.cli_path "path=${cli%/*}" >&2
fi
