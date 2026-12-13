#!/usr/bin/env bash
set -euo pipefail
umask 077

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)

python_available() {
    translator=$(type -P python3) &&
        "$translator" -I -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null
}

if ! python_available; then translator=; fi

message() {
    if [[ -z $translator ]]; then
        # These messages are needed before Python can load the catalogs.
        case $1 in
            install.missing_dependencies) printf 'Faltan dependencias obligatorias: %s\n' "${2#*=}" ;;
            install.required_prompt) printf '¿Instalar las dependencias obligatorias? [S/n]\n' ;;
            install.package_command) printf 'Comando de instalación:\n' ;;
            install.package_terminal_title) printf 'Instalar · swayshell\n' ;;
            install.package_manager_missing) printf 'Instala las dependencias desde los repositorios oficiales del sistema.\n' ;;
            install.fedora_key_missing)
                case ${LC_ALL:-${LC_MESSAGES:-${LANG:-es}}} in
                    en|en[_-]*|en.*) printf 'The Fedora package signature key was not found. Check the fedora-gpg-keys package.\n' ;;
                    *) printf 'No se encontró la clave de firma de los paquetes de Fedora. Comprueba el paquete fedora-gpg-keys.\n' ;;
                esac
                ;;
            install.package_terminal_missing) printf 'La instalación de paquetes requiere una terminal interactiva o una sesión de Sway con foot.\n' ;;
            install.as_root) printf 'Ejecuta el instalador con tu usuario.\n' ;;
            install.required_unavailable|install.python_required)
                printf 'Se necesita Python 3.11 o posterior. Consulta docs/INSTALACION.md.\n' ;;
            install.unknown_option) printf 'Opción desconocida: %s\n' "${2#*=}" ;;
            install.usage) printf 'Uso: %s [--yes] [--dry-run] [--uninstall] [--keep-original-bar] [--no-reload]\n' "${2#*=}" ;;
        esac
        return
    fi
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

if (( EUID == 0 )); then fail install.as_root; fi

uninstall=false
dry_run=false
yes=false
no_reload=false
sway_options=()
for argument in "$@"; do
    case $argument in
        --uninstall) uninstall=true ;;
        --dry-run) dry_run=true ;;
        --yes) yes=true ;;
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

has_command() {
    type -P "$1" >/dev/null
}

has_font() {
    has_command fc-list || return 1
    local kind=$1 line family
    local nerd_re='(^|[^A-Za-z0-9_])Nerd Font([^A-Za-z0-9_]|$)'
    local short_re='^.+ NF[MP]?( [A-Za-z]+)*$'
    while IFS= read -r line || [[ -n $line ]]; do
        while [[ -n $line ]]; do
            if [[ $line == *,* ]]; then
                family=${line%%,*}
                line=${line#*,}
            else
                family=$line
                line=
            fi
            case $kind in
                nerd)
                    if [[ $family =~ $nerd_re || $family =~ $short_re ]]; then return 0; fi
                    ;;
                symbols)
                    if [[ $family == "Noto Sans Symbols 2" || $family == "Symbola" ]]; then return 0; fi
                    ;;
                dejavu)
                    if [[ $family == "DejaVu Sans" ]]; then return 0; fi
                    ;;
            esac
        done
    done < <(fc-list -f '%{family}\n' 2>/dev/null)
    return 1
}

available() {
    case $1 in
        python3) [[ -n $translator ]] ;;
        fonts) has_font nerd && { has_font symbols || has_font dejavu; } ;;
        nerd-font) has_font nerd ;;
        symbols-font) has_font symbols || has_font dejavu ;;
        chromium)
            local browser
            for browser in chromium chromium-browser google-chrome google-chrome-stable google-chrome-beta \
                google-chrome-unstable brave brave-browser brave-browser-stable brave-browser-beta brave-browser-nightly; do
                if has_command "$browser"; then return 0; fi
            done
            return 1
            ;;
        bluez) has_command bluetoothctl ;;
        python3-gobject-base|glib2) rpm -q -- "$1" >/dev/null 2>&1 ;;
        nightlight) has_command wlsunset || has_command gammastep ;;
        firewall-cmd) has_command firewall-cmd || has_command ufw || [[ -x /usr/sbin/ufw ]] ;;
        thunar)
            has_command thunar && { { has_command rpm && rpm -q -- gvfs papirus-icon-theme >/dev/null 2>&1; } ||
                { has_command pacman && pacman -Qq -- gvfs papirus-icon-theme >/dev/null 2>&1; }; }
            ;;
        *) has_command "$1" ;;
    esac
}

fedora_gpg_key() {
    local releasever basearch directory key
    releasever=$(rpm -E %fedora 2>/dev/null) && basearch=$(uname -m) || return 1
    [[ $releasever =~ ^[0-9]+$ && $basearch =~ ^[a-zA-Z0-9_]+$ ]] || return 1
    for directory in /etc/pki/rpm-gpg /usr/share/pki/rpm-gpg; do
        key=$directory/RPM-GPG-KEY-fedora-$releasever-$basearch
        if [[ -f $key ]]; then
            printf '%s\n' "$key"
            return 0
        fi
    done
    return 1
}

# Each adapter sets the package table and the command prefix for a transaction.
declare -A packages=()
manager_command=()
detect_package_manager() {
    local sudo_bin repo channel key
    if has_command dnf && sudo_bin=$(type -P sudo); then
        key=$(fedora_gpg_key) || fail install.fedora_key_missing
        [[ $sudo_bin = /* ]] || sudo_bin=$PWD/$sudo_bin
        packages=([quickshell]=quickshell [sway]=sway [swaybg]=swaybg [foot]=foot [git]=git [python3]=python3
            [python3-gobject-base]=python3-gobject-base [glib2]=glib2
            [nerd-font]=cascadia-mono-nf-fonts [symbols-font]=google-noto-sans-symbols-2-fonts
            [chromium]=chromium [flatpak]=flatpak [btop]=btop [bluez]=bluez [nightlight]=gammastep
            [fastfetch]=fastfetch [fzf]=fzf [thunar]=Thunar [gvfs]=gvfs [papirus]=papirus-icon-theme
            [mousepad]=mousepad [imv]=imv [mpv]=mpv [xdg-mime]=xdg-utils
            [qrencode]=qrencode [wl-copy]=wl-clipboard [lspci]=pciutils [fwupdmgr]=fwupd
            [firewall-cmd]=firewalld [powerprofilesctl]=power-profiles-daemon [brightnessctl]=brightnessctl
            [pkexec]=polkit [udevadm]=systemd-udev [nmcli]=NetworkManager [curl]=curl [ping]=iputils
            [wg]=wireguard-tools [wpctl]=wireplumber [pipewire]=pipewire [swaylock]=swaylock
            [swayidle]=swayidle [pgrep]=procps-ng [notify-send]=libnotify [bwrap]=bubblewrap
            [icotool]=icoutils [wrestool]=icoutils [update-desktop-database]=desktop-file-utils
            [gio]=glib2 [gsettings]=glib2)
        # Run the system's DNF, even if the interactive PATH has a wrapper.
        manager_command=("$sudo_bin" /usr/bin/dnf --no-plugins --repo=fedora --repo=updates
            '--exclude=kernel,kernel-*' --setopt=install_weak_deps=False -y)
        for repo in fedora updates; do
            case $repo in
                fedora) channel="fedora-\$releasever" ;;
                updates) channel="updates-released-f\$releasever" ;;
            esac
            manager_command+=("--setopt=$repo.baseurl=" "--setopt=$repo.mirrorlist="
                "--setopt=$repo.metalink=https://mirrors.fedoraproject.org/metalink?repo=$channel&arch=\$basearch"
                "--setopt=$repo.sslverify=True" "--setopt=$repo.pkg_gpgcheck=True"
                "--setopt=$repo.gpgkey=file://$key")
        done
        manager_command+=(install)
    elif has_command pacman && [[ -n $translator ]] && sudo_bin=$(type -P sudo) &&
        "$translator" -B "$root/shell/modules/startmenu/maintenance.py" installer-arch; then
        [[ $sudo_bin = /* ]] || sudo_bin=$PWD/$sudo_bin
        packages=([quickshell]=quickshell [sway]=sway [swaybg]=swaybg [foot]=foot [git]=git [python3]=python
            [nerd-font]=ttf-nerd-fonts-symbols-mono [symbols-font]=noto-fonts
            [chromium]=chromium [flatpak]=flatpak [btop]=btop [bluez]=bluez [nightlight]=gammastep
            [fastfetch]=fastfetch [fzf]=fzf [thunar]=thunar [gvfs]=gvfs [papirus]=papirus-icon-theme
            [mousepad]=mousepad [imv]=imv [mpv]=mpv [xdg-mime]=xdg-utils
            [qrencode]=qrencode [wl-copy]=wl-clipboard [lspci]=pciutils [fwupdmgr]=fwupd
            [firewall-cmd]=firewalld [powerprofilesctl]=power-profiles-daemon [brightnessctl]=brightnessctl
            [pkexec]=polkit [udevadm]=systemd [nmcli]=networkmanager [curl]=curl [ping]=iputils
            [wg]=wireguard-tools [wpctl]=wireplumber [pipewire]=pipewire [swaylock]=swaylock
            [swayidle]=swayidle [pgrep]=procps-ng [notify-send]=libnotify [bwrap]=bubblewrap
            [icotool]=icoutils [wrestool]=icoutils [update-desktop-database]=desktop-file-utils
            [gio]=glib2 [gsettings]=glib2)
        manager_command=("$sudo_bin" /usr/bin/pacman -S --needed --noconfirm --)
    fi
}

confirm_default_yes() {
    local answer
    message "$1" >&2
    if [[ -t 0 ]]; then
        IFS= read -r answer || return 1
    else
        { IFS= read -r answer </dev/tty; } 2>/dev/null || return 1
    fi
    answer=${answer#"${answer%%[![:space:]]*}"}
    answer=${answer%"${answer##*[![:space:]]}"}
    case $answer in
        ''|[sS]|[sS][iI]|sí|Sí|sÍ|SÍ|[yY]|[yY][eE][sS]) return 0 ;;
        *) return 1 ;;
    esac
}

offer_packages() {
    local prompt=$1 dependency package
    shift
    if (( ${#manager_command[@]} == 0 )); then detect_package_manager; fi
    if (( ${#manager_command[@]} == 0 )); then
        if [[ $prompt == install.required_prompt ]]; then message install.package_manager_missing >&2; fi
        return 1
    fi
    local -a command=("${manager_command[@]}")
    for dependency in "$@"; do
        package=${packages[$dependency]}
        case " ${command[*]} " in *" $package "*) continue ;; esac
        command+=("$package")
    done
    message install.package_command >&2
    printf '%q ' "${command[@]}" >&2
    printf '\n' >&2
    if ! $yes && ! $dry_run && ! confirm_default_yes "$prompt"; then return 1; fi
    if $dry_run; then return 0; fi
    if [[ -S ${SWAYSOCK:-} ]] && has_command foot && has_command swaymsg &&
        swaymsg -q 'for_window [app_id="^swayshell-maintenance$"] floating enable'; then
        foot -T "$(message install.package_terminal_title)" -o locked-title=yes -a swayshell-maintenance -- "${command[@]}"
    elif [[ -t 0 ]]; then
        "${command[@]}"
    elif ( : </dev/tty ) 2>/dev/null; then
        "${command[@]}" </dev/tty
    else
        message install.package_terminal_missing >&2
        return 1
    fi
}

if ! has_command systemctl; then fail install.missing_dependencies dependencies=systemctl; fi

if $uninstall; then
    if [[ -z $translator ]]; then fail install.python_required; fi
else
    required=(quickshell sway swaybg foot git python3)
    if has_command rpm && [[ $(rpm -E %fedora 2>/dev/null) =~ ^[0-9]+$ ]]; then
        required+=(python3-gobject-base glib2)
    fi
    missing=()
    for dependency in "${required[@]}"; do
        if ! available "$dependency"; then missing+=("$dependency"); fi
    done
    if (( ${#missing[@]} )); then
        message install.missing_dependencies "dependencies=${missing[*]}" >&2
        if ! offer_packages install.required_prompt "${missing[@]}" && ! $dry_run; then
            fail install.required_unavailable
        fi
        if ! $dry_run; then
            if ! python_available; then fail install.python_required; fi
            for dependency in "${missing[@]}"; do
                if ! available "$dependency"; then fail install.missing_dependencies "dependencies=$dependency"; fi
            done
        fi
    fi
    if [[ -z $translator ]]; then exit 0; fi

    # Keep the dry-run summary of tools used by the terminal and its pickers.
    if $dry_run; then
        missing=()
        for dependency in foot sudo fastfetch fzf; do
            if ! available "$dependency"; then missing+=("$dependency"); fi
        done
        if (( ${#missing[@]} )); then message install.missing_tools "dependencies=${missing[*]}" >&2; fi
    fi
    if ! $dry_run; then
        seed_language=$("$translator" -I -B -c '
import os
import re
import sys

sys.path.insert(0, sys.argv[1])
from swayshell.config import configured_language

print(configured_language(fallback=re.split(r"[_@.-]", os.environ.get("LANG", ""), maxsplit=1)[0]))
' "$root/lib")
    fi
    if ! available mise; then
        if ! $dry_run && ! $yes && { [[ -t 0 ]] || ( : </dev/tty ) 2>/dev/null; } &&
            [[ -S ${SWAYSOCK:-} ]] && has_command foot && has_command swaymsg &&
            swaymsg -q 'for_window [app_id="^swayshell-maintenance$"] floating enable'; then
            foot -T "$(message startmenu.install) · mise" -o locked-title=yes -a swayshell-maintenance -- \
                "$translator" -B "$root/shell/modules/startmenu/maintenance.py" \
                run-floating "$seed_language" install-mise "" || message install.mise_dependency >&2
        else
            message install.mise_dependency >&2
        fi
    fi
    for dependency in fonts chromium flatpak btop bluez nightlight fastfetch fzf thunar mousepad imv mpv; do
        reason=$(message "install.optional_$dependency")
        name=$dependency
        optional=("$dependency")
        role=
        case $dependency in
            fonts)
                optional=()
                if ! available nerd-font; then optional+=(nerd-font); fi
                if ! available symbols-font; then optional+=(symbols-font); fi
                case ${#optional[@]} in
                    2) name="Nerd Font + Noto Sans Symbols 2" ;;
                    1)
                        if [[ ${optional[0]} == nerd-font ]]; then
                            name="Nerd Font"
                        else
                            name="Noto Sans Symbols 2"
                        fi
                        ;;
                esac
                ;;
            nightlight) name=wlsunset/gammastep ;;
            thunar) name="Thunar + GVfs + Papirus-Dark"; optional+=(gvfs papirus) ;;
            mousepad) name=Mousepad; role=editor ;;
            imv) role=images ;;
            mpv) role=video ;;
        esac
        if [[ -n $role ]] && ! available xdg-mime; then optional+=(xdg-mime); fi
        if ! available "$dependency" || { [[ -n $role ]] && ! available xdg-mime; }; then
            message install.optional_offer "name=$name" "reason=$reason" >&2
            if ! offer_packages install.optional_prompt "${optional[@]}" || { ! $dry_run && ! available "$dependency"; }; then
                message install.optional_unavailable "name=$name" "reason=$reason" >&2
                continue
            fi
        fi
        if ! $dry_run && [[ -n $role ]] &&
            ! "$translator" -B "$root/shell/modules/startmenu/default_apps.py" seed "$seed_language" "$role"; then
            message install.default_app_failed "name=$name" >&2
        fi
    done
    # Tools the shell runs by absolute path. Each group is one confirmed transaction; nothing here
    # enables a system service, so the reasons of the groups that ship one say so.
    unmet=()
    offer_feature() {
        local feature=$1 name=$2 key reason before
        local -a absent=()
        shift 2
        for key in "$@"; do
            if ! available "$key"; then absent+=("$key"); fi
        done
        if (( ${#absent[@]} == 0 )); then return 0; fi
        reason=$(message "install.optional_${feature//-/_}")
        message install.optional_offer "name=$name" "reason=$reason" >&2
        if ! offer_packages install.optional_prompt "${absent[@]}"; then
            message install.optional_unavailable "name=$name" "reason=$reason" >&2
            unmet+=("${absent[@]}")
            return 0
        fi
        if $dry_run; then return 0; fi
        before=${#unmet[@]}
        for key in "${absent[@]}"; do
            if ! available "$key"; then unmet+=("$key"); fi
        done
        if (( ${#unmet[@]} > before )); then
            message install.optional_unavailable "name=$name" "reason=$reason" >&2
        fi
    }
    offer_feature hotspot "qrencode + wl-clipboard" qrencode wl-copy
    offer_feature network "NetworkManager + curl + iputils" nmcli curl ping
    offer_feature wireguard WireGuard wg
    offer_feature firewall firewalld firewall-cmd
    offer_feature drivers pciutils lspci
    offer_feature firmware fwupd fwupdmgr
    offer_feature power power-profiles-daemon powerprofilesctl
    offer_feature brightness brightnessctl brightnessctl
    offer_feature audio "PipeWire + WirePlumber" pipewire wpctl
    offer_feature privileges "polkit + udev" pkexec udevadm
    offer_feature lock "swaylock + swayidle + procps-ng" swaylock swayidle pgrep
    offer_feature notifications libnotify notify-send
    offer_feature exe-icons "bubblewrap + icoutils" bwrap icotool wrestool
    offer_feature desktop-integration "GLib + desktop-file-utils" gio gsettings update-desktop-database
    # Last resort: tell the user what stays disabled when a package could not be installed.
    for executable in "${unmet[@]}"; do
        case $executable in
            wl-copy|qrencode|fwupdmgr|lspci) message "install.optional_${executable//-/_}" >&2 ;;
        esac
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

edit_login() {
    python3 "$root/scripts/sway-autostart.py" --login-profile "$@"
}

login_profile() {
    local login_shell=${SHELL:-bash}
    case ${login_shell##*/} in
        bash|'')
            local profile
            for profile in .bash_profile .bash_login .profile; do
                if exists "$HOME/$profile"; then printf '%s\n' "$HOME/$profile"; return; fi
            done
            printf '%s\n' "$HOME/.bash_profile"
            ;;
        zsh) printf '%s\n' "${ZDOTDIR:-$HOME}/.zprofile" ;;
        sh|dash|ksh) printf '%s\n' "$HOME/.profile" ;;
    esac
}

offer_tty_login() {
    [[ -t 0 ]] || return 1
    if systemctl is-active --quiet display-manager.service; then return 1; fi
    confirm_default_yes install.tty_login_prompt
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
    login_profiles=("$HOME/.bash_profile" "$HOME/.bash_login" "$HOME/.profile"
                    "${ZDOTDIR:-$HOME}/.zprofile")
    if [[ -n ${ZDOTDIR:-} && $ZDOTDIR != "$HOME" ]]; then login_profiles+=("$HOME/.zprofile"); fi
    for path in "${login_profiles[@]}"; do
        if exists "$path"; then edit_login "$path" --uninstall --dry-run; fi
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
    for path in "${login_profiles[@]}"; do
        if exists "$path"; then edit_login "$path" --uninstall; fi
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

profile=$(login_profile)
if [[ -z $profile ]] || ! offer_tty_login; then
    profile=
else
    edit_login "$profile" --check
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
systemctl --user enable "$unit"
if [[ -n $profile ]]; then edit_login "$profile"; fi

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
