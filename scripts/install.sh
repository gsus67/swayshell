#!/usr/bin/env bash
# Without Python the catalogs cannot be loaded: the system language picks between the
# Spanish and English texts written in this file.
# system_language prints "en" or "es" from the first of LC_ALL, LC_MESSAGES and LANG that has a value.
system_language() {
    case ${LC_ALL:-${LC_MESSAGES:-${LANG:-es}}} in
        en|en[_-]*|en.*|en@*) printf 'en\n' ;;
        *) printf 'es\n' ;;
    esac
}

# pick SPANISH ENGLISH [ARGUMENT...] prints one of them as a printf format.
pick() {
    local format=$1
    if [[ $(system_language) == en ]]; then format=$2; fi
    shift 2
    # shellcheck disable=SC2059 # both formats are literals from this file
    printf -- "$format" "$@"
}

if (( EUID == 0 )); then
    pick 'Ejecuta el instalador con tu usuario.\n' 'Run the installer as your own user.\n' >&2
    exit 1
fi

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
            install.missing_dependencies)
                pick 'Faltan dependencias obligatorias: %s.\n' 'Missing required dependencies: %s.\n' "${2#*=}" ;;
            install.required_prompt)
                pick '¿Instalar las dependencias obligatorias? [S/n]\n' 'Install the required dependencies? [Y/n]\n' ;;
            install.ui_dependencies_prompt)
                pick 'La ventana del instalador necesita estos programas: %s. ¿Instalarlos ahora? [S/n]\n' \
                    'The installer window needs these programs: %s. Install them now? [Y/n]\n' "${2#*=}" ;;
            install.package_command) pick 'Comando de instalación:\n' 'Package installation command:\n' ;;
            install.package_terminal_title) pick 'Instalar · swayshell\n' 'Install · swayshell\n' ;;
            install.package_manager_missing)
                pick 'No hay un gestor de paquetes compatible disponible con sudo. Instala las dependencias desde los repositorios oficiales del sistema.\n' \
                    'No supported package manager is available with sudo. Install the dependencies from your system'\''s official repositories.\n' ;;
            install.invalid_home)
                pick 'HOME debe ser una ruta absoluta distinta de /.\n' 'HOME must be an absolute path other than /.\n' ;;
            install.fedora_key_missing)
                pick 'No se encontró la clave de firma de los paquetes de Fedora. Comprueba el paquete fedora-gpg-keys.\n' \
                    'The Fedora package signature key was not found. Check the fedora-gpg-keys package.\n' ;;
            install.package_terminal_missing)
                pick 'La instalación de paquetes requiere una terminal interactiva o una sesión de Sway con foot.\n' \
                    'Package installation requires an interactive terminal or a Sway session with foot.\n' ;;
            install.required_unavailable)
                pick 'Instala las dependencias obligatorias antes de continuar. Consulta docs/INSTALACION.md.\n' \
                    'Install the required dependencies before continuing. See docs/INSTALACION.md.\n' ;;
            install.python_required)
                pick 'Se necesita Python 3.11 o posterior. Consulta docs/INSTALACION.md.\n' \
                    'Python 3.11 or later is required. See docs/INSTALACION.md.\n' ;;
            install.unknown_option) pick 'Opción desconocida: %s\n' 'Unknown option: %s\n' "${2#*=}" ;;
            install.usage)
                pick 'Uso: %s [--yes] [--uninstall] [--dry-run] [--keep-original-bar] [--no-reload] [--driver-permissions]\n' \
                    'Usage: %s [--yes] [--uninstall] [--dry-run] [--keep-original-bar] [--no-reload] [--driver-permissions]\n' "${2#*=}" ;;
        esac
        return
    fi
    "$translator" -I -B -c '
import sys

sys.path.insert(0, sys.argv[1])
from swayshell.config import configured_language
from swayshell.i18n import t, using_language

with using_language(configured_language()):
    fields = dict(arg.split("=", 1) for arg in sys.argv[3:])
    if "reason_key" in fields:
        fields["reason"] = t(fields.pop("reason_key"))
    print(t(sys.argv[2], **fields))
' "$root/lib" "$@"
}

fail() {
    message "$@" >&2
    exit 1
}

uninstall=false
dry_run=false
yes=false
no_reload=false
# Only with --driver-permissions: install the helper that gives the user the device of a driver
# (a udev uaccess rule written by root from a fixed template). Off by default.
driver_permissions=false
sway_options=()
# Optional installer window: gui turns true once the user presses Install in it.
gui=false
ui_dir=
ui_pid=
relay_pid=
# Solo la última línea del guion lo pone a true: sin eso la ventana nunca dice «done».
completed=false
ui_lang=
ui_theme=
ui_tty=0
ui_optional=
ui_enable=
ui_disable=
# Answer about the .exe thumbnails, applied once the files are being written.
exe_choice=
temporary=
for argument in "$@"; do
    case $argument in
        --uninstall) uninstall=true ;;
        --dry-run) dry_run=true ;;
        --yes) yes=true ;;
        --no-reload) no_reload=true ;;
        --driver-permissions) driver_permissions=true ;;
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

# login_shell_name prints the name of the login shell: the last component of SHELL ("bash" when it is
# unset or empty; empty when SHELL ends in a slash). It is the one rule for both the profile that
# login_profile picks and the profile check_destinations looks at. Bash fills SHELL in from the
# password database without exporting it, so the Python program below gets the name from here and
# never reads SHELL itself.
login_shell_name() {
    local login_shell=${SHELL:-bash}
    printf '%s\n' "${login_shell##*/}"
}

# Resolve existing parents as well as missing tails before any user-file writes.
# Internal configuration links remain supported; managed app/CLI links are checked separately.
check_destinations() {
    local shell_name uninstalling=install
    if [[ ${HOME:-} != /* || ${HOME:-} =~ ^/+$ ]]; then fail install.invalid_home; fi
    [[ -n $translator ]] || return 0
    shell_name=$(login_shell_name)
    if $uninstall; then uninstalling=uninstall; fi
    "$translator" -I -B - "$root/lib" "$shell_name" "$uninstalling" <<'DESTINATIONS'
import os
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from swayshell.config import configured_language
from swayshell.i18n import t, using_language

def translated(key, **fields):
    with using_language(configured_language()):
        return t(key, **fields)
home = Path(os.environ.get("HOME", ""))
if not home.is_absolute() or home.resolve() == Path("/"):
    raise SystemExit(translated("install.invalid_home"))
home = home.resolve()
def xdg(name, fallback):
    value = Path(os.environ.get(name) or str(home / fallback))
    return value if value.is_absolute() else home / fallback

config = xdg("XDG_CONFIG_HOME", ".config")
state = xdg("XDG_STATE_HOME", ".local/state")
cache = xdg("XDG_CACHE_HOME", ".cache")
data = xdg("XDG_DATA_HOME", ".local/share")
paths = [config, config / "swayshell", config / "swayshell/modules",
         config / "systemd/user", config / "sway/config", config / "foot/foot.ini",
         config / "foot/swayshell-theme.ini", config / "sway-bar", home / ".local/bin",
         state / "swayshell", cache / "swayshell", home / ".sway/config"]
# The mark of a finished installation ignores XDG_STATE_HOME (complete_mark_path). Its folder and
# that of the Nautilus extension are checked, not the files: both may be links.
paths += [home / ".local/state/swayshell", data / "nautilus-python/extensions"]
paths += [home / name for name in (".bash_profile", ".bash_login", ".profile", ".zprofile")]
paths.append(config / "xdg-desktop-portal/sway-portals.conf")
# The Windows-program handler (exe_handler.py install, undone by uninstall) writes the desktop
# launcher, the .exe MIME package and the thumbnailer under the data home, and the default-application
# lists and the opt-out marker under the configuration home. It also deletes the legacy swayshell-run-exe.sh
# script, under the data home and under ~/.local/share, and the legacy desktop file under
# ~/.local/share only when that is not the data home (under the data home that file is the
# launcher it writes). All of them are checked.
legacy = home / ".local/share"
paths += [data, data / "applications", data / "applications/swayshell-run-exe.desktop",
          data / "thumbnailers", data / "thumbnailers/swayshell-exe.thumbnailer",
          data / "mime", data / "mime/packages", data / "mime/packages/swayshell-run-exe.xml",
          data / "swayshell/swayshell-run-exe.sh", legacy / "swayshell/swayshell-run-exe.sh",
          legacy / "applications/swayshell-run-exe.desktop",
          data / "applications/swayshell-apk.desktop",
          config / "mimeapps.list", config / "sway-mimeapps.list",
          config / "swayshell/exe-handler-opt-out", config / "swayshell/exe-thumbnails-opt-out"]
# zsh reads ZDOTDIR at login, when the current directory is HOME: a relative value is below HOME,
# and only an unset one means HOME. An empty one makes zsh read /.zprofile: for a zsh login shell that
# is outside HOME and stops the install here like ZDOTDIR=/; for another shell nothing reads it. The
# uninstall never touches /.zprofile (it takes the block out of ~/.zprofile), so it is not stopped
# by it. The shell name comes from bash (login_shell_name), the same one login_profile uses.
shell_name = sys.argv[2]
uninstalling = sys.argv[3] == "uninstall"
zdotdir = os.environ.get("ZDOTDIR")
if zdotdir:
    paths.append(home / zdotdir / ".zprofile")
elif zdotdir == "" and shell_name == "zsh" and not uninstalling:
    paths.append(Path("/.zprofile"))
# A path listed twice (ZDOTDIR is HOME) is checked, and told about, once.
for path in dict.fromkeys(paths):
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError) as error:
        raise SystemExit(translated("install.invalid_destination", path=path)) from error
    if not resolved.is_relative_to(home):
        raise SystemExit(translated("install.destination_outside_home", path=path, resolved=resolved))
    if path != resolved:
        print(translated("install.destination_resolved", path=path, resolved=resolved))
DESTINATIONS
}
check_destinations

has_command() {
    type -P "$1" >/dev/null
}

# Arch-only code stays hidden elsewhere: Fedora also packages pacman, so the command proves nothing.
arch_system=
is_arch() {
    # The decision lives in the start menu's maintenance module, which reads os-release; asked once,
    # but only when Python is available: without it nothing is known yet, so nothing is cached
    # (Python can be installed later by the installer itself and the question must be asked again).
    if [[ -z $arch_system ]]; then
        [[ -n $translator ]] || return 1
        if "$translator" -I -B "$root/shell/modules/startmenu/maintenance.py" is-arch 2>/dev/null; then
            arch_system=yes
        else
            arch_system=no
        fi
    fi
    [[ $arch_system == yes ]]
}

# Arch splits BlueZ: bluetoothctl comes from bluez-utils, which does not depend on the daemon in bluez.
split_bluez() {
    is_arch && has_command pacman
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
        bluez) if split_bluez; then pacman -Qq -- bluez >/dev/null 2>&1; else has_command bluetoothctl; fi ;;
        bluez-utils) has_command bluetoothctl ;;
        sway-systemd|xdg-desktop-portal|xdg-desktop-portal-wlr|xdg-desktop-portal-gtk|gnome-keyring|libsecret|google-noto-color-emoji-fonts)
            has_command rpm && rpm -q -- "$1" >/dev/null 2>&1 ;;
        # wpa_supplicant is offered even with iwd installed: NetworkManager uses iwd only if configured to.
        NetworkManager-wifi|wpa_supplicant|wireless-regdb|*-firmware)
            has_command rpm && rpm -q -- "$1" >/dev/null 2>&1 ;;
        python3-gobject-base|glib2)
            local package=$1
            if [[ $package == python3-gobject-base ]]; then package=python-gobject; fi
            { has_command rpm && rpm -q -- "$1" >/dev/null 2>&1; } ||
                { is_arch && has_command pacman && pacman -Qq -- "$package" >/dev/null 2>&1; }
            ;;
        nightlight) has_command wlsunset || has_command gammastep ;;
        firewall-cmd) has_command firewall-cmd || { is_arch && { has_command ufw || [[ -x /usr/sbin/ufw ]]; }; } ;;
        # tuned-ppd serves the same D-Bus API without the command and conflicts with power-profiles-daemon.
        powerprofilesctl) has_command powerprofilesctl ||
            { has_command rpm && rpm -q -- tuned-ppd >/dev/null 2>&1; } ||
            { is_arch && has_command pacman && pacman -Qq -- tuned-ppd >/dev/null 2>&1; } ;;
        gvfs|papirus|tumbler|thunar-archive-plugin|file-roller|gvfs-smb)
            local package=$1
            if [[ $package == papirus ]]; then package=papirus-icon-theme; fi
            { has_command rpm && rpm -q -- "$package" >/dev/null 2>&1; } ||
                { is_arch && has_command pacman && pacman -Qq -- "$package" >/dev/null 2>&1; }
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
        if ! key=$(fedora_gpg_key); then
            message install.fedora_key_missing >&2
            return 1
        fi
        [[ $sudo_bin = /* ]] || sudo_bin=$PWD/$sudo_bin
        packages=([quickshell]=quickshell [sway]=sway [swaybg]=swaybg [foot]=foot [git]=git [python3]=python3
            [python3-gobject-base]=python3-gobject-base [glib2]=glib2
            [sway-systemd]=sway-systemd
            [xdg-desktop-portal]=xdg-desktop-portal [xdg-desktop-portal-wlr]=xdg-desktop-portal-wlr
            [xdg-desktop-portal-gtk]=xdg-desktop-portal-gtk [gnome-keyring]=gnome-keyring [libsecret]=libsecret
            [google-noto-color-emoji-fonts]=google-noto-color-emoji-fonts
            # Wi-Fi: with weak dependencies off and no hardware groups, nothing else brings these in.
            [NetworkManager-wifi]=NetworkManager-wifi [wpa_supplicant]=wpa_supplicant [wireless-regdb]=wireless-regdb
            [iwlwifi-mvm-firmware]=iwlwifi-mvm-firmware [iwlwifi-mld-firmware]=iwlwifi-mld-firmware
            [iwlwifi-dvm-firmware]=iwlwifi-dvm-firmware [iwlegacy-firmware]=iwlegacy-firmware
            [realtek-firmware]=realtek-firmware [atheros-firmware]=atheros-firmware [mt7xxx-firmware]=mt7xxx-firmware
            [brcmfmac-firmware]=brcmfmac-firmware [nxpwireless-firmware]=nxpwireless-firmware
            [iwlbluetooth-firmware]=iwlbluetooth-firmware
            [nerd-font]=cascadia-mono-nf-fonts [symbols-font]=google-noto-sans-symbols-2-fonts
            # Fedora ships bluetoothctl in bluez itself, so both keys name that package.
            [chromium]=chromium [flatpak]=flatpak [btop]=btop [bluez]=bluez [bluez-utils]=bluez [nightlight]=gammastep
            [fastfetch]=fastfetch [fzf]=fzf [fuzzel]=fuzzel [thunar]=Thunar [gvfs]=gvfs [papirus]=papirus-icon-theme
            [tumbler]=tumbler [thunar-archive-plugin]=thunar-archive-plugin [file-roller]=file-roller [gvfs-smb]=gvfs-smb
            [mousepad]=mousepad [imv]=imv [mpv]=mpv [xdg-mime]=xdg-utils
            [cp]=coreutils [mkdir]=coreutils [mv]=coreutils [rmdir]=coreutils
            [rm]=coreutils [install]=coreutils [false]=coreutils [sudo]=sudo
            [findmnt]=util-linux [lsblk]=util-linux [mount]=util-linux
            [udisksctl]=udisks2 [xdg-open]=xdg-utils [ntfs-3g]=ntfs-3g [ntfs-3g.probe]=ntfs-3g
            [qrencode]=qrencode [wl-copy]=wl-clipboard [lspci]=pciutils [fwupdmgr]=fwupd
            [firewall-cmd]=firewalld [ss]=iproute [powerprofilesctl]=power-profiles-daemon [brightnessctl]=brightnessctl [ddcutil]=ddcutil
            [systemd-run]=systemd [pkexec]=polkit [udevadm]=systemd-udev [nmcli]=NetworkManager [curl]=curl [ping]=iputils
            [wg]=wireguard-tools [wpctl]=wireplumber [pipewire]=pipewire [pactl]=pulseaudio-utils [swaylock]=swaylock
            [grim]=grim [slurp]=slurp [swayidle]=swayidle [pgrep]=procps-ng [pidwait]=procps-ng [notify-send]=libnotify [bwrap]=bubblewrap
            [icotool]=icoutils [wrestool]=icoutils [update-desktop-database]=desktop-file-utils
            [update-mime-database]=shared-mime-info
            [restorecon]=policycoreutils [semanage]=policycoreutils-python-utils
            [getenforce]=libselinux-utils [getsebool]=libselinux-utils [matchpathcon]=libselinux-utils
            [sestatus]=policycoreutils [setsebool]=policycoreutils
            [sealert]=setroubleshoot-server [setenforce]=libselinux-utils
            [gio]=glib2 [gsettings]=glib2 [gdbus]=glib2 [bash]=bash [podman]=podman
            [xfreerdp]=freerdp [xfreerdp3]=freerdp [sdl-freerdp]=freerdp [sdl-freerdp3]=freerdp
            # Start menu tools: mapped, never offered here. HandBrake is not in Fedora (the menu uses Flatpak).
            [gcc]=gcc [make]=make [pip3]=python3-pip [node]=nodejs [nvim]=neovim [rg]=ripgrep [jq]=jq [gh]=gh
            [obs]=obs-studio [kdenlive]=kdenlive [audacity]=audacity [gimp]=gimp [inkscape]=inkscape
            [krita]=krita [blender]=blender [ghb]=HandBrake-gui [ffmpeg]=ffmpeg-free [firefox]=firefox
            [nmap]=nmap [wireshark]=wireshark [hydra]=hydra [medusa]=medusa [john]=john [arp-scan]=arp-scan)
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
        "$translator" -I -B "$root/shell/modules/startmenu/maintenance.py" installer-arch; then
        [[ $sudo_bin = /* ]] || sudo_bin=$PWD/$sudo_bin
        # The SELinux tools come from the AUR on Arch; they are mapped but never offered.
        packages=([quickshell]=quickshell [sway]=sway [swaybg]=swaybg [foot]=foot [git]=git [python3]=python
            [python3-gobject-base]=python-gobject [glib2]=glib2
            [nerd-font]=ttf-nerd-fonts-symbols-mono [symbols-font]=noto-fonts
            [chromium]=chromium [flatpak]=flatpak [btop]=btop [bluez]=bluez [bluez-utils]=bluez-utils [nightlight]=gammastep
            [fastfetch]=fastfetch [fzf]=fzf [fuzzel]=fuzzel [thunar]=thunar [gvfs]=gvfs [papirus]=papirus-icon-theme
            [tumbler]=tumbler [thunar-archive-plugin]=thunar-archive-plugin [file-roller]=file-roller [gvfs-smb]=gvfs-smb
            [mousepad]=mousepad [imv]=imv [mpv]=mpv [xdg-mime]=xdg-utils
            [cp]=coreutils [mkdir]=coreutils [mv]=coreutils [rmdir]=coreutils
            [rm]=coreutils [install]=coreutils [false]=coreutils [sudo]=sudo
            [findmnt]=util-linux [lsblk]=util-linux [mount]=util-linux
            [udisksctl]=udisks2 [xdg-open]=xdg-utils [ntfs-3g]=ntfs-3g [ntfs-3g.probe]=ntfs-3g
            [qrencode]=qrencode [wl-copy]=wl-clipboard [lspci]=pciutils [fwupdmgr]=fwupd
            [firewall-cmd]=firewalld [ss]=iproute2 [powerprofilesctl]=power-profiles-daemon [brightnessctl]=brightnessctl [ddcutil]=ddcutil
            [systemd-run]=systemd [pkexec]=polkit [udevadm]=systemd [nmcli]=networkmanager [curl]=curl [ping]=iputils
            [wg]=wireguard-tools [wpctl]=wireplumber [pipewire]=pipewire [pactl]=libpulse [swaylock]=swaylock
            [grim]=grim [slurp]=slurp [swayidle]=swayidle [pgrep]=procps-ng [pidwait]=procps-ng [notify-send]=libnotify [bwrap]=bubblewrap
            [icotool]=icoutils [wrestool]=icoutils [update-desktop-database]=desktop-file-utils
            [update-mime-database]=shared-mime-info
            [restorecon]=policycoreutils [semanage]=selinux-python
            [getenforce]=libselinux [getsebool]=libselinux [matchpathcon]=libselinux
            [sestatus]=policycoreutils [setsebool]=policycoreutils
            [sealert]=setroubleshoot-server [setenforce]=libselinux
            [gio]=glib2 [gsettings]=glib2 [gdbus]=glib2 [bash]=bash [podman]=podman
            [xfreerdp]=freerdp [xfreerdp3]=freerdp [sdl-freerdp]=freerdp [sdl-freerdp3]=freerdp
            # Start menu tools: mapped, never offered here.
            [gcc]=gcc [make]=make [pip3]=python-pip [node]=nodejs [nvim]=neovim [rg]=ripgrep [jq]=jq [gh]=github-cli
            [obs]=obs-studio [kdenlive]=kdenlive [audacity]=audacity [gimp]=gimp [inkscape]=inkscape
            [krita]=krita [blender]=blender [ghb]=handbrake [ffmpeg]=ffmpeg [firefox]=firefox
            [librewolf]=librewolf [vivaldi-stable]=vivaldi
            [nmap]=nmap [wireshark]=wireshark-qt [hydra]=hydra [medusa]=medusa [john]=john [arp-scan]=arp-scan)
        manager_command=("$sudo_bin" /usr/bin/pacman -S --needed --noconfirm --)
    fi
}

# confirm_default_yes returns 0 for yes, 1 for an answer that is not yes and 2 when there is no answer
# to act on (no input at all, or yes or blank not closed with Enter). Only an answer closed with Enter
# can be yes. Text typed and ended by end of input
# instead of Enter (n, Ctrl-D, Ctrl-D) is not closed: read fails on it but leaves the text in answer. It
# declines (1) when it is anything but yes or empty, and yes or only spaces without Enter is not an answer
# to act on (2), so a package install or the login block never starts from it.
confirm_default_yes() {
    local answer="" closed=true
    # Enter accepts, so one typed before the question is on screen must not answer it.
    if [[ -t 0 ]]; then
        discard_typed_input
    else
        { discard_typed_input </dev/tty; } 2>/dev/null || true
    fi
    message "$@" >&2
    if [[ -t 0 ]]; then
        IFS= read -r answer || closed=false
    else
        { IFS= read -r answer </dev/tty; } 2>/dev/null || closed=false
    fi
    if ! $closed && [[ -z $answer ]]; then return 2; fi
    answer=${answer#"${answer%%[![:space:]]*}"}
    answer=${answer%"${answer##*[![:space:]]}"}
    case $answer in
        ''|[sS]|[sS][iI]|sí|Sí|sÍ|SÍ|[yY]|[yY][eE][sS])
            if $closed; then return 0; fi
            return 2
            ;;
        *) return 1 ;;
    esac
}

offer_packages() (
    local kind=$1 dependency package status required_count=0
    shift
    if (( ${#manager_command[@]} == 0 )); then detect_package_manager || return 1; fi
    if (( ${#manager_command[@]} == 0 )); then
        message install.package_manager_missing >&2
        return 1
    fi
    local -a targets=() terminal=()
    local -A selected=()
    for dependency in "$@"; do
        if [[ $dependency == -- ]]; then
            required_count=${#targets[@]}
            continue
        fi
        package=${packages[$dependency]}
        if [[ ${selected[$package]:-} ]]; then continue; fi
        selected[$package]=1
        targets+=("$package")
    done
    message install.package_command >&2
    printf '%q ' "${manager_command[@]}" "${targets[@]}" >&2
    printf '\n' >&2
    if $dry_run; then return 0; fi
    # Pressing Install in the window already confirmed the required packages.
    if [[ $kind == required ]] && ! $yes && ! $gui && ! confirm_default_yes install.required_prompt; then return 1; fi
    if $gui && ! "${manager_command[0]}" -n -v 2>/dev/null; then
        # The password is typed in the terminal; the window only says so.
        ui_set password 1
        "${manager_command[0]}" -v || true
        if "${manager_command[0]}" -n -v 2>/dev/null; then ui_set password 0; fi
    fi
    # With the installer window everything stays in the terminal that already has sudo.
    if [[ $kind != assistant ]] && ! $gui && [[ -S ${SWAYSOCK:-} ]] && has_command foot && has_command swaymsg &&
        swaymsg -q 'for_window [app_id="^swayshell-maintenance$"] floating enable'; then
        terminal=(foot -T "$(message install.package_terminal_title)" -o locked-title=yes -a swayshell-maintenance --)
    elif [[ ! -t 0 ]]; then
        if ( : </dev/tty ) 2>/dev/null; then
            exec </dev/tty >/dev/tty 2>&1
        else
            message install.package_terminal_missing >&2
            return 1
        fi
    fi
    if "${terminal[@]}" "${manager_command[@]}" "${targets[@]}"; then
        return 0
    else
        status=$?
    fi
    if (( required_count == ${#targets[@]} || ${#targets[@]} == 1 )); then return "$status"; fi
    if [[ $kind == required ]]; then
        # A missing icon package must not block the required packages.
        if (( required_count )); then
            "${terminal[@]}" "${manager_command[@]}" "${targets[@]:0:required_count}" || return "$?"
        fi
    else
        message install.optional_batch_retry "status=$status" >&2
    fi
    for package in "${targets[@]:required_count}"; do
        if "${terminal[@]}" "${manager_command[@]}" "$package"; then
            continue
        else
            status=$?
            if [[ $kind == optional ]]; then
                message install.optional_package_failed "package=$package" "status=$status" >&2
            fi
        fi
    done
    return 0
)

collect_optional() {
    local feature=$1 entry key name names='' keys=''
    shift
    for entry in "$@"; do
        key=${entry%%:*}
        if available "$key"; then continue; fi
        name=${entry#*:}
        names+=${names:+" + "}$name
        keys+=${keys:+ }$key
        optional_dependencies+=("$key")
    done
    if [[ -n $names ]]; then
        optional_names+=("$names")
        optional_keys+=("$keys")
        optional_reasons+=("install.optional_$feature")
    fi
}

collect_optionals() {
    optional_dependencies=()
    optional_names=()
    optional_keys=()
    optional_reasons=()
    collect_optional fonts 'nerd-font:Nerd Font' 'symbols-font:Noto Sans Symbols 2'
    # These package names and RPM probes belong to the Fedora adapter.
    if has_command dnf; then
        collect_optional fonts 'google-noto-color-emoji-fonts:Noto Color Emoji'
        collect_optional desktop_integration sway-systemd xdg-desktop-portal xdg-desktop-portal-wlr \
            xdg-desktop-portal-gtk gnome-keyring libsecret
        collect_optional wifi NetworkManager-wifi wpa_supplicant wireless-regdb \
            iwlwifi-mvm-firmware iwlwifi-mld-firmware iwlwifi-dvm-firmware iwlegacy-firmware \
            realtek-firmware atheros-firmware mt7xxx-firmware brcmfmac-firmware nxpwireless-firmware
    fi
    collect_optional chromium chromium:Chromium
    collect_optional flatpak flatpak
    collect_optional btop btop
    if split_bluez; then
        collect_optional bluez bluez bluez-utils
    elif has_command dnf; then
        # Without its own firmware package an Intel adapter is left with no controller.
        collect_optional bluez bluez iwlbluetooth-firmware
    else
        collect_optional bluez bluez
    fi
    collect_optional nightlight nightlight:wlsunset/gammastep
    collect_optional fastfetch fastfetch
    collect_optional fzf fzf
    collect_optional fuzzel fuzzel
    collect_optional thunar thunar:Thunar gvfs:GVfs \
        thunar-archive-plugin:thunar-archive-plugin file-roller:file-roller gvfs-smb:gvfs-smb
    collect_optional mousepad mousepad:Mousepad
    collect_optional imv imv
    collect_optional mpv mpv
    collect_optional hotspot qrencode wl-copy:wl-clipboard
    collect_optional network nmcli:NetworkManager curl ping:iputils
    collect_optional wireguard wg:WireGuard
    # ss comes from iproute in Fedora and from iproute2 in Arch. The Arch name is shown only on an Arch
    # host (rule 8), and only where dnf is not the adapter that detect_package_manager picks first.
    if ! has_command dnf && is_arch; then
        collect_optional firewall firewall-cmd:firewalld ss:iproute2
    else
        collect_optional firewall firewall-cmd:firewalld ss:iproute
    fi
    collect_optional drivers lspci:pciutils
    collect_optional firmware fwupdmgr:fwupd
    collect_optional power powerprofilesctl:power-profiles-daemon
    collect_optional windows_vm podman:Podman
    collect_optional brightness brightnessctl ddcutil
    collect_optional audio pipewire:PipeWire wpctl:WirePlumber pactl
    collect_optional privileges pkexec:polkit udevadm:udev
    collect_optional lock swaylock swayidle pgrep:procps-ng
    collect_optional disks lsblk:util-linux findmnt:util-linux mount:util-linux udisksctl:udisks2 xdg-open:xdg-utils \
        ntfs-3g.probe:ntfs-3g
    collect_optional desktop_integration xdg-mime 'gio:gio (GLib)' 'gsettings:gsettings (GLib)' \
        update-desktop-database:desktop-file-utils update-mime-database:shared-mime-info
}

show_optionals() {
    local template=$1 index key report
    local -a entry_keys=()
    for index in "${!optional_names[@]}"; do
        report=message
        # La pantalla final solo avisa de lo que se dejó marcado en la ventana.
        if $gui; then
            read -ra entry_keys <<<"${optional_keys[index]}"
            for key in "${entry_keys[@]}"; do
                if [[ " $ui_optional " == *" $key "* ]]; then report=ui_warn; fi
            done
        fi
        "$report" "$template" "name=${optional_names[index]}" "reason_key=${optional_reasons[index]}" >&2
    done
}

seed_default_app() {
    local dependency=$1 name=$2 role=$3
    if available "$dependency" && available xdg-mime &&
        ! "$translator" -I -B "$root/shell/modules/startmenu/default_apps.py" seed "$seed_language" "$role"; then
        ui_warn install.default_app_failed "name=$name"
    fi
}

# The Fedora packages with firmware for Bluetooth adapters.
bluetooth_firmware=(iwlbluetooth-firmware realtek-firmware atheros-firmware mt7xxx-firmware)
bluetooth_firmware_absent=()
bluez_absent=false

# Called before this run installs any Bluetooth package (the window's own quickshell and python3 may
# already be in), so ensure_bluetooth can tell what it brought.
note_bluetooth_packages() {
    local package
    bluetooth_firmware_absent=()
    bluez_absent=false
    if ! available bluez; then bluez_absent=true; fi
    has_command dnf || return 0
    for package in "${bluetooth_firmware[@]}"; do
        if ! available "$package"; then bluetooth_firmware_absent+=("$package"); fi
    done
}

bluetooth_firmware_added() {
    local package
    for package in "${bluetooth_firmware_absent[@]}"; do
        if available "$package"; then return 0; fi
    done
    return 1
}

bluetooth_usb_adapter() {
    local device
    for device in /sys/bus/usb/drivers/btusb/*:*; do
        if [[ -e $device ]]; then return 0; fi
    done
    return 1
}

# A PCIe or UART adapter: bound to one of its drivers, or already registered by the kernel.
bluetooth_fixed_adapter() {
    local device
    for device in /sys/class/bluetooth/hci* /sys/bus/pci/drivers/btintel_pcie/*:* \
        /sys/bus/serial/drivers/{hci_uart_*,btmtkuart,btnxpuart}/serial*; do
        if [[ -e $device ]]; then return 0; fi
    done
    return 1
}

# A Bluetooth rfkill switch is set, by software or by hardware.
bluetooth_blocked() {
    local entry kind soft hard
    for entry in /sys/class/rfkill/rfkill*; do
        { read -r kind < "$entry/type" && read -r soft < "$entry/soft" &&
            read -r hard < "$entry/hard"; } 2>/dev/null || continue
        if [[ $kind == bluetooth && ($soft == 1 || $hard == 1) ]]; then return 0; fi
    done
    return 1
}

# BlueZ may take a few seconds to list a controller. bluetoothctl waits for a daemon that is not
# there, so each attempt has a limit.
bluetooth_controller() {
    local attempt list
    for attempt in 1 2 3 4 5; do
        list=$(timeout 3 bluetoothctl list 2>/dev/null) || list=
        if [[ $list == *"Controller "* ]]; then return 0; fi
        if (( attempt < 5 )); then sleep 1; fi
    done
    return 1
}

# Runs one command as root with the same sudo as the package installation.
bluetooth_root() {
    local sudo_bin
    sudo_bin=$(type -P sudo) || return 1
    if $gui && ! "$sudo_bin" -n -v 2>/dev/null; then
        ui_set password 1
        "$sudo_bin" -v || true
        if "$sudo_bin" -n -v 2>/dev/null; then ui_set password 0; fi
    fi
    "$sudo_bin" "$@"
}

# Switches on a BlueZ that this run brought: a package installed now is not started until the next
# boot. One that was already there and is off was turned off on purpose, and stays off. An adapter that
# had no firmware at boot gets btusb reloaded; a PCIe or UART one needs a restart. A blocked adapter is
# only reported, never unblocked. Nothing here ends the installation.
ensure_bluetooth() {
    available bluez || return 0
    if $bluez_absent && { ! systemctl is-enabled --quiet bluetooth.service ||
        { [[ -d /sys/class/bluetooth ]] && ! systemctl is-active --quiet bluetooth.service; }; }; then
        message install.bluetooth_enabling >&2
        bluetooth_root /usr/bin/systemctl enable --now bluetooth.service ||
            ui_warn install.bluetooth_service_failed
    fi
    if bluetooth_firmware_added && systemctl is-enabled --quiet bluetooth.service; then
        if bluetooth_usb_adapter; then
            if ! bluetooth_controller; then
                message install.bluetooth_reloading >&2
                if ! { bluetooth_root /usr/sbin/modprobe -r btusb && bluetooth_root /usr/sbin/modprobe btusb &&
                    bluetooth_controller; }; then
                    ui_warn install.bluetooth_reboot
                fi
            fi
        elif bluetooth_fixed_adapter && ! bluetooth_controller; then
            ui_warn install.bluetooth_reboot
        fi
    fi
    if bluetooth_blocked; then ui_warn install.bluetooth_blocked; fi
    return 0
}

# Installer window (scripts/installer_ui.py). Every failure here leaves the text install as it was.
installer_ui() {
    "$translator" -I -B "$root/scripts/installer_ui.py" "$@"
}

ui_step() {
    if $gui; then installer_ui step "$ui_dir" "$1" "$2" || true; fi
}

ui_set() {
    if [[ -n $ui_dir ]]; then installer_ui set "$ui_dir" "$1" "$2" || true; fi
}

# Un aviso que, además de salir en la terminal, lista la pantalla final de la ventana.
ui_warn() {
    local text
    text=$(message "$@")
    printf '%s\n' "$text" >&2
    if [[ -n $ui_dir ]]; then installer_ui warn "$ui_dir" "$text" || true; fi
}

stop_installer_ui() {
    if [[ -n $ui_pid ]]; then kill "$ui_pid" 2>/dev/null || true; fi
    if [[ -n $ui_dir ]]; then rm -rf -- "$ui_dir"; fi
    ui_pid=
    ui_dir=
    # The window's signal handling must not outlive the window.
    trap - HUP INT USR1 USR2 PIPE ALRM TERM
}

# The installer writes into the relay's pipe; if the relay fails, keep draining it
# (to the terminal if possible) so that the installation is not killed by SIGPIPE.
relay_output() {
    # Al cerrar la terminal debe seguir copiando al registro y a la ventana.
    trap '' HUP
    installer_ui relay "$ui_dir" "$log_file" >&3 2>&4 || cat >&3 2>/dev/null || cat >/dev/null
}

on_exit() {
    local status=$? attempt
    # Otra señal (SIGHUP de terminal y shell, Ctrl+C repetido) no debe cortar el estado final.
    trap '' HUP INT TERM
    set +e
    if [[ -n $temporary ]]; then rm -f -- "$temporary"; fi
    if $gui; then
        # Close the pipe to the relay so that the log is complete before the final state.
        exec >&3 2>&4 3>&- 4>&-
        for (( attempt = 0; attempt < 20; attempt++ )); do
            kill -0 "$relay_pid" 2>/dev/null || break
            sleep 0.1
        done
        # Tras una señal sin trap, $? es el de la última orden acabada, casi siempre 0.
        if (( status == 0 )) && $completed; then
            ui_set phase "done"
        else
            if (( status == 0 )); then status=1; fi
            ui_set error "$status"
            ui_set phase error
        fi
        # The window keeps the final screen once it has read it.
        for (( attempt = 0; attempt < 50; attempt++ )); do
            if [[ -e $ui_dir/seen ]] || ! kill -0 "$ui_pid" 2>/dev/null; then break; fi
            sleep 0.1
        done
        ui_pid=
    fi
    stop_installer_ui
}
trap on_exit EXIT

collect_required() {
    local dependency
    required=(quickshell sway swaybg foot python3)
    if [[ -e $root/.git ]]; then required+=(git); fi
    if { has_command rpm && [[ $(rpm -E %fedora 2>/dev/null) =~ ^[0-9]+$ ]]; } || is_arch; then
        required+=(python3-gobject-base glib2)
    fi
    missing=()
    for dependency in "${required[@]}"; do
        if ! available "$dependency"; then missing+=("$dependency"); fi
    done
    # Icons, thumbnails and the Print key tools ship with the base install; like the
    # icon tools, they never block it.
    missing_desktop_extras=()
    for dependency in papirus tumbler grim slurp wl-copy notify-send; do
        if ! available "$dependency"; then missing_desktop_extras+=("$dependency"); fi
    done
    missing_icon_tools=()
    # Only for thumbnails that are already active: otherwise they are asked about first.
    if ! exists "$(exe_thumbnailer_file)"; then return 0; fi
    for dependency in bwrap icotool wrestool; do
        if ! available "$dependency"; then missing_icon_tools+=("$dependency"); fi
    done
}

# The package each missing required program comes from, as the window shows it.
required_label() {
    case $1 in
        python3-gobject-base) if is_arch; then printf 'python-gobject\n'; else printf '%s\n' "$1"; fi ;;
        papirus) printf 'papirus-icon-theme\n' ;;
        bwrap) printf 'bubblewrap\n' ;;
        icotool|wrestool) printf 'icoutils\n' ;;
        wl-copy) printf 'wl-clipboard\n' ;;
        notify-send) printf 'libnotify\n' ;;
        *) printf '%s\n' "$1" ;;
    esac
}

# Keys typed while the window was open must not answer the text prompts that follow.
discard_typed_input() {
    [[ -t 0 ]] || return 0
    if [[ -n $translator ]]; then
        "$translator" -I -B -c 'import sys, termios; termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)' \
            2>/dev/null && return 0
    fi
    local _
    while read -r -t 0 2>/dev/null; do
        read -r -n 1 -t 0.05 _ 2>/dev/null || break
    done
    return 0
}

exists() {
    [[ -e $1 || -L $1 ]]
}

exe_thumbnailer_file() {
    local data=$HOME/.local/share
    if [[ ${XDG_DATA_HOME:-} == /* ]]; then data=$XDG_DATA_HOME; fi
    printf '%s\n' "$data/thumbnailers/swayshell-exe.thumbnailer"
}

# The .exe thumbnails are asked about once: not where they are active or were refused, nor where
# swayshell is already installed (a removal made by an earlier version left no record).
exe_thumbnails_unanswered() {
    local config=$HOME/.config
    if [[ ${XDG_CONFIG_HOME:-} == /* ]]; then config=$XDG_CONFIG_HOME; fi
    ! exists "$(exe_thumbnailer_file)" && ! exists "$config/swayshell/app" &&
        ! exists "$config/swayshell/exe-thumbnails-opt-out"
}

# Sets exe_choice to install or decline; it stays empty when nobody answered. Accepting also brings
# the missing packages.
ask_exe_thumbnails() {
    local status=0 dependency
    local -a needed=() unavailable=()
    if $gui; then
        exe_choice=decline
        if [[ " $ui_optional " == *" exe-thumbnails "* ]]; then exe_choice=install; fi
    elif $dry_run; then
        message install.exe_thumbnails_offer >&2
    elif $yes; then
        exe_choice=install
    else
        confirm_default_yes install.exe_thumbnails_prompt || status=$?
        case $status in
            0) exe_choice=install ;;
            1) exe_choice=decline ;;
        esac
    fi
    if [[ $exe_choice != install ]]; then return 0; fi
    for dependency in bwrap icotool wrestool tumbler; do
        if ! available "$dependency"; then needed+=("$dependency"); fi
    done
    if (( ${#needed[@]} == 0 )); then return 0; fi
    offer_packages optional "${needed[@]}" || message install.optional_batch_failed "status=$?" >&2
    for dependency in "${needed[@]}"; do
        if ! available "$dependency"; then unavailable+=("$dependency"); fi
    done
    if (( ${#unavailable[@]} )); then
        ui_warn install.icon_tools_unavailable "dependencies=${unavailable[*]}"
    fi
}

# normalize_dir prints a directory path in a form that Path leaves unchanged in the autostart script:
# repeated slashes, "." components and a trailing slash are dropped (the root becomes empty, so
# "$dir/name" stays right). It is not what Path writes for every input (Path keeps two leading slashes),
# but Path leaves its output unchanged, so the profile paths come out as the script prints them and a
# warning can take its copy of the path off.
normalize_dir() {
    local path=$1 previous=
    while [[ $path != "$previous" ]]; do
        previous=$path
        path=${path//\/\//\/}
        path=${path//\/.\//\/}
        path=${path%/.}
        path=${path%/}
        if [[ $path == ./?* ]]; then path=${path#./}; fi
    done
    printf '%s\n' "$path"
}

# zsh_dir prints the directory zsh reads .zprofile from: ZDOTDIR, or HOME only when it is unset (an
# empty ZDOTDIR makes zsh read /.zprofile, so the directory is the root).
# zsh resolves ZDOTDIR at login, when the current directory is HOME, so a relative value is below HOME
# (not below the directory the installer was launched from).
zsh_dir() {
    local dir=${ZDOTDIR-$HOME}
    if [[ -z $dir ]]; then dir=/; fi
    if [[ $dir != /* ]]; then dir=$HOME/$dir; fi
    normalize_dir "$dir"
}

# login_profile prints the profile that starts Sway on tty1 for the login shell, nothing for a shell
# without one (fish, tcsh, nu...). The window asks for the option only when this is not empty.
login_profile() {
    local home zdotdir
    home=$(normalize_dir "$HOME")
    zdotdir=$(zsh_dir)
    case $(login_shell_name) in
        bash|'')
            local profile
            for profile in .bash_profile .bash_login .profile; do
                if exists "$home/$profile"; then printf '%s\n' "$home/$profile"; return; fi
            done
            printf '%s\n' "$home/.bash_profile"
            ;;
        zsh) printf '%s\n' "$zdotdir/.zprofile" ;;
        sh|dash|ksh) printf '%s\n' "$home/.profile" ;;
    esac
}

# login_profile_candidates prints every profile where an install may have written the Sway block, each
# one once: two names for the same file (ZDOTDIR=$HOME/, or a link) would warn and refresh it twice.
login_profile_candidates() {
    local home path seen
    local -a listed_profiles=() candidates
    home=$(normalize_dir "$HOME")
    candidates=("$home/.bash_profile" "$home/.bash_login" "$home/.profile")
    # An empty ZDOTDIR points zsh at /.zprofile: never a candidate, the installer does not write in /.
    if [[ -n ${ZDOTDIR-x} ]]; then candidates+=("$(zsh_dir)/.zprofile"); fi
    candidates+=("$home/.zprofile")
    for path in "${candidates[@]}"; do
        for seen in ${listed_profiles[@]+"${listed_profiles[@]}"}; do
            if [[ $path == "$seen" || $path -ef $seen ]]; then continue 2; fi
        done
        listed_profiles+=("$path")
        printf '%s\n' "$path"
    done
}

# refresh_login_profiles prints the profiles, other than the one given, that already hold the block
# of an earlier install: they get the current block unless the offer was declined, so it never goes
# stale. A profile with CRLF line ends holds it too.
refresh_login_profiles() {
    local path
    while IFS= read -r path; do
        if [[ $path != "$1" && ! $path -ef $1 ]] && login_block_present "$path"; then
            printf '%s\n' "$path"
        fi
    done < <(login_profile_candidates)
}

# login_block_present says whether a profile already holds the block of an earlier install. It reads
# lines as sway-autostart.py does (bytes.splitlines): a line ends at LF, CRLF or a lone CR, so a profile
# with CRLF, CR or CR CR LF line ends holds it too. No -q: grep reads it all, so pipefail never sees a
# SIGPIPE from tr.
login_block_present() {
    [[ -f $1 ]] &&
        { tr '\r' '\n' 2>/dev/null <"$1" | grep -axF -e "# BEGIN swayshell (Sway on tty1)" >/dev/null 2>&1; }
}

start_installer_ui() {
    local sudo_bin dependency attempt index label
    local -a needed=() options=()
    local -A listed=()
    sudo_bin=$(type -P sudo) || return 0
    [[ ${XDG_RUNTIME_DIR:-} == /* && -d $XDG_RUNTIME_DIR && -O $XDG_RUNTIME_DIR ]] || return 0
    for dependency in quickshell python3; do
        if ! available "$dependency"; then needed+=("$dependency"); fi
    done
    if (( ${#needed[@]} )); then
        # Nothing is installed before the window exists unless the user agrees; otherwise, text mode.
        confirm_default_yes install.ui_dependencies_prompt "dependencies=${needed[*]}" || return 0
        "$sudo_bin" -v || return 0
        offer_packages assistant "${needed[@]}" -- || return 0
    fi
    if ! python_available; then
        translator=
        return 0
    fi
    quickshell --version >/dev/null 2>&1 || return 0
    ui_dir=$(mktemp -d -- "$XDG_RUNTIME_DIR/swayshell-installer.XXXXXXXX") || return 0
    trap 'exit 129' HUP
    trap 'exit 130' INT
    # Sin trap, bash podía terminar sin dejar el estado final a la ventana.
    trap 'exit 138' USR1
    trap 'exit 140' USR2
    trap 'exit 141' PIPE
    trap 'exit 142' ALRM
    trap 'exit 143' TERM
    collect_optionals
    for index in "${!optional_names[@]}"; do
        options+=(--optional "${optional_keys[index]}|${optional_names[index]}|${optional_reasons[index]}")
    done
    # Not a package of its own: its switch answers the thumbnails question.
    if exe_thumbnails_unanswered; then
        options+=(--optional "exe-thumbnails|bubblewrap + icoutils + tumbler (.exe)|install.optional_exe_thumbnails")
    fi
    # Pressing Install installs the missing required packages: the window lists them before that.
    collect_required
    for dependency in "${missing[@]}" "${missing_desktop_extras[@]}" "${missing_icon_tools[@]}"; do
        label=$(required_label "$dependency")
        if [[ -z ${listed[$label]:-} ]]; then
            listed[$label]=1
            options+=(--required "$dependency|$label")
        fi
    done
    # Only where the profile can be written: for another shell the window would offer what is skipped.
    if ! systemctl is-active --quiet display-manager.service && [[ -n $(login_profile) ]]; then
        options+=(--tty-login)
    fi
    if ! installer_ui catalog "$ui_dir" "${options[@]}"; then
        stop_installer_ui
        return 0
    fi
    if [[ -S ${SWAYSOCK:-} ]] && has_command swaymsg; then
        # Sway discards a for_window rule whose criteria and command repeat one it already has
        # (criteria_already_exists), so sending it on every run adds it once; a reload drops it.
        swaymsg -q 'for_window [title="^swayshell-installer$"] floating enable, move position center' || true
    fi
    # Ignored signals: Ctrl+C or a closed terminal are for the installer, not for its window.
    (
        trap '' HUP INT
        SWAYSHELL_INSTALLER_DIR=$ui_dir exec quickshell --no-color -p "$root/shell/installer/installer.qml"
    ) </dev/null >"$ui_dir/window.log" 2>&1 &
    ui_pid=$!
    for (( attempt = 0; attempt < 100; attempt++ )); do
        if [[ -e $ui_dir/ready ]]; then return 0; fi
        kill -0 "$ui_pid" 2>/dev/null || break
        sleep 0.1
    done
    stop_installer_ui
    discard_typed_input
}

ask_installer_ui() {
    local answers key value action='' state_home log_file
    message install.ui_continue >&2
    if ! answers=$(installer_ui wait "$ui_dir" "$ui_pid"); then
        # The window was closed or nobody answered in time: go on in text mode, with a clean input
        # so that keys typed meanwhile cannot answer the prompts that accept by default.
        stop_installer_ui
        discard_typed_input
        return 0
    fi
    while IFS='=' read -r key value; do
        case $key in
            action) action=$value ;;
            lang) ui_lang=$value ;;
            theme) ui_theme=$value ;;
            tty) ui_tty=$value ;;
            optional) ui_optional=$value ;;
            enable) ui_enable=$value ;;
            disable) ui_disable=$value ;;
        esac
    done <<<"$answers"
    if [[ $action != install ]]; then
        ui_set phase cancelled
        message install.ui_cancelled >&2
        exit 1
    fi
    check_destinations
    case ${XDG_STATE_HOME:-} in
        /*) state_home=$XDG_STATE_HOME ;;
        *) state_home=$HOME/.local/state ;;
    esac
    log_file=$state_home/swayshell/install.log
    mkdir -p -- "$state_home/swayshell" || true
    if [[ -L $log_file ]] || ! : >>"$log_file"; then
        # Outside ui_dir: the window still shows this path after the installer removes its directory.
        log_file=$(mktemp -- "$XDG_RUNTIME_DIR/swayshell-install-log.XXXXXXXX") || log_file=$ui_dir/install.log
    fi
    exec 3>&1 4>&2
    exec > >(relay_output) 2>&1
    relay_pid=$!
    gui=true
    ui_set logPath "$log_file"
    ui_set phase install
    ui_step dependencies running
}

# The same commands the user would run; nothing is written here directly.
apply_installer_answers() {
    local -a ids=()
    "$root/bin/swayshellctl" set lang "$ui_lang" || ui_warn install.ui_apply_failed
    if [[ -n $ui_theme ]]; then
        "$root/bin/swayshellctl" appearance theme "$ui_theme" || ui_warn install.ui_apply_failed
    fi
    if [[ -n $ui_enable ]]; then
        read -ra ids <<<"$ui_enable"
        "$root/bin/swayshellctl" enable "${ids[@]}" || ui_warn install.ui_apply_failed
    fi
    if [[ -n $ui_disable ]]; then
        read -ra ids <<<"$ui_disable"
        "$root/bin/swayshellctl" disable "${ids[@]}" || ui_warn install.ui_apply_failed
    fi
}

if ! has_command systemctl; then fail install.missing_dependencies dependencies=systemctl; fi

if $uninstall; then
    if [[ -z $translator ]]; then fail install.python_required; fi
else
    # Only for an interactive run in a Wayland session; otherwise nothing changes.
    if ! $yes && ! $dry_run && [[ -n ${WAYLAND_DISPLAY:-} && -t 0 && -t 2 ]]; then
        start_installer_ui
        if [[ -n $ui_pid ]]; then ask_installer_ui; fi
    fi
    if ! $dry_run; then note_bluetooth_packages; fi
    collect_required
    if (( ${#missing[@]} )); then
        missing_labels=()
        for dependency in "${missing[@]}"; do missing_labels+=("$(required_label "$dependency")"); done
        message install.missing_dependencies "dependencies=${missing_labels[*]}" >&2
    fi
    if (( ${#missing[@]} || ${#missing_desktop_extras[@]} || ${#missing_icon_tools[@]} )); then
        if ! offer_packages required "${missing[@]}" -- "${missing_desktop_extras[@]}" "${missing_icon_tools[@]}" &&
            ! $dry_run && (( ${#missing[@]} )); then
            fail install.required_unavailable
        fi
        if ! $dry_run; then
            if ! python_available; then fail install.python_required; fi
            for dependency in "${missing[@]}"; do
                if ! available "$dependency"; then
                    fail install.missing_dependencies "dependencies=$(required_label "$dependency")"
                fi
            done
            unavailable_desktop_extras=()
            for dependency in "${missing_desktop_extras[@]}"; do
                if ! available "$dependency"; then unavailable_desktop_extras+=("$(required_label "$dependency")"); fi
            done
            if (( ${#unavailable_desktop_extras[@]} )); then
                ui_warn install.desktop_extras_unavailable "dependencies=${unavailable_desktop_extras[*]}"
            fi
            unavailable_icon_tools=()
            for dependency in "${missing_icon_tools[@]}"; do
                if ! available "$dependency"; then unavailable_icon_tools+=("$dependency"); fi
            done
            if (( ${#unavailable_icon_tools[@]} )); then
                ui_warn install.icon_tools_unavailable "dependencies=${unavailable_icon_tools[*]}"
            fi
        fi
    fi
    if [[ -z $translator ]]; then exit 0; fi

    ui_step dependencies "done"
    ui_step optional running
    check_destinations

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
import sys

sys.path.insert(0, sys.argv[1])
from swayshell.config import configured_language

print(configured_language())
' "$root/lib")
    fi
    if $gui; then seed_language=$ui_lang; fi
    if ! available mise; then
        if ! $dry_run && ! $yes && ! $gui && { [[ -t 0 ]] || ( : </dev/tty ) 2>/dev/null; } &&
            [[ -S ${SWAYSOCK:-} ]] && has_command foot && has_command swaymsg &&
            swaymsg -q 'for_window [app_id="^swayshell-maintenance$"] floating enable'; then
            foot -T "$(message startmenu.install) · mise" -o locked-title=yes -a swayshell-maintenance -- \
                "$translator" -I -B "$root/shell/modules/startmenu/maintenance.py" \
                run-floating "$seed_language" install-mise "" || ui_warn install.mise_dependency
        else
            ui_warn install.mise_dependency
        fi
    fi
    collect_optionals
    if $gui; then
        # Only the packages left switched on in the window.
        chosen=()
        for dependency in "${optional_dependencies[@]}"; do
            if [[ " $ui_optional " == *" $dependency "* ]]; then chosen+=("$dependency"); fi
        done
        if (( ${#chosen[@]} )); then
            offer_packages optional "${chosen[@]}" || message install.optional_batch_failed "status=$?" >&2
            collect_optionals
            show_optionals install.optional_unavailable
        fi
    elif (( ${#optional_dependencies[@]} )); then
        message install.optional_list_title >&2
        show_optionals install.optional_offer
        if $dry_run || $yes || confirm_default_yes install.optional_batch_prompt; then
            offer_packages optional "${optional_dependencies[@]}" ||
                message install.optional_batch_failed "status=$?" >&2
            if ! $dry_run; then collect_optionals; fi
        fi
        if ! $dry_run; then show_optionals install.optional_unavailable; fi
    fi
    if exe_thumbnails_unanswered; then ask_exe_thumbnails; fi
    if ! $dry_run; then
        seed_default_app mousepad Mousepad editor
        seed_default_app imv imv images
        seed_default_app mpv mpv video
        ensure_bluetooth
    fi
    ui_step optional "done"
    ui_step files running
fi

case ${XDG_CONFIG_HOME:-} in
    /*) config_home=$XDG_CONFIG_HOME ;;
    *) config_home=$HOME/.config ;;
esac
config_dir=$config_home/swayshell
app=$config_dir/app
cli=$HOME/.local/bin/swayshellctl
keys=$HOME/.local/bin/swayshell-keys
# The «Open terminal here» entry that scripts/gtk-appearance.py links for Nautilus.
case ${XDG_DATA_HOME:-} in
    /*) nautilus_extension=$XDG_DATA_HOME ;;
    *) nautilus_extension=$HOME/.local/share ;;
esac
nautilus_extension+=/nautilus-python/extensions/swayshell_terminal.py
unit_dir=$config_home/systemd/user
legacy_unit=sway-bar.service
unit=swayshell.service
unit_path=$unit_dir/$unit
polkit_unit=swayshell-polkit.service
polkit_unit_path=$unit_dir/$polkit_unit
sway_config=$config_home/sway/config
legacy_sway_config=$HOME/.sway/config
foot_theme=$config_home/foot/swayshell-theme.ini
foot_stub=$config_home/foot/foot.ini
portal_config=$config_home/xdg-desktop-portal/sway-portals.conf
# Keep these literals in sync with stub_ini() in lib/swayshell/foot_theme.py.
# shellcheck disable=SC2016  # backticks belong to the literal header, not a substitution
stub_header='# Generated by swayshell; regenerate with `swayshellctl apply`.'
stub_note='# Your own settings below this line override the generated theme.'

owns_portal_config() {
    # True when $portal_config is what the installer publishes: a regular file, never a link, with the
    # bytes of config/sway-portals.conf. One with other bytes was edited or comes from another copy.
    [[ -f $portal_config && ! -L $portal_config ]] &&
        cmp -s -- "$root/config/sway-portals.conf" "$portal_config"
}

owns_link() {
    [[ -L $1 && ( $1 -ef $2 || $(readlink -- "$1") == "$2" ) ]]
}

stub_body() {
    # Byte for byte the stub that lib/swayshell/foot_theme.py writes.
    printf '%s\n' "$stub_header" "$stub_note" "include=$foot_theme"
}

owns_foot_stub() {
    # The stub is ours only when its content is exactly the generated one: a
    # foot.ini where the user added their own settings is never taken for ours.
    [[ -f $foot_stub && ! -L $foot_stub ]] || return 1
    cmp -s -- "$foot_stub" <(stub_body)
}

owns_foot_theme() {
    [[ -f $foot_theme && ! -L $foot_theme ]] || return 1
    "$translator" -I -B -c '
import runpy
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1] + "/lib")
from swayshell.foot_theme import theme_ini

try:
    palette = runpy.run_path(sys.argv[1] + "/scripts/sway-autostart.py")["sway_palette"](Path(sys.argv[2]))
    expected = theme_ini(palette).encode()
    sys.exit(Path(sys.argv[3]).read_bytes() != expected)
except (OSError, ValueError, KeyError):
    sys.exit(1)
' "$root" "$config_dir" "$foot_theme"
}

foot_include_present() {
    [[ -f $foot_stub && ! -L $foot_stub ]] || return 1
    grep -aFxq -- "include=$foot_theme" "$foot_stub"
}

foot_link_keeps_include() {
    # A foot.ini that is a link (dotfiles, say) is never edited, so its include=
    # line survives the removal of the theme it points to. Only a link that is
    # readable and still holds the line, with the theme gone, is worth a warning.
    [[ -L $foot_stub ]] || return 1
    [[ ! -e $foot_theme && ! -L $foot_theme ]] || return 1
    grep -aFxq -- "include=$foot_theme" "$foot_stub" 2>/dev/null
}

drop_foot_include() {
    # A foot.ini with the user's own settings is kept whole: only the include
    # line of the generated fragment goes away. grep -a reads the file as text
    # even when it holds bytes outside UTF-8 (a Latin-1 comment, say), so none
    # of the user's lines are dropped. Returns 1 when the include is not there
    # (nothing to do); anything above that is a failure which leaves the
    # foot.ini untouched and is propagated, so the caller reports it instead
    # of hiding it.
    foot_include_present || return $? # 1: no include; >1: the file could not be read
    local edited rc=0
    edited=$(mktemp --tmpdir="$config_home/foot" .foot.ini.XXXXXX) || return 2
    grep -aFvx -- "include=$foot_theme" "$foot_stub" > "$edited" || rc=$?
    if (( rc > 1 )); then
        rm -f -- "$edited"
        return "$rc"
    fi
    chmod --reference="$foot_stub" "$edited" || { rm -f -- "$edited"; return 2; }
    mv -- "$edited" "$foot_stub" || { rm -f -- "$edited"; return 2; }
}

owns_unit() {
    local unit_path=${1:-$unit_path}
    [[ -f $unit_path && ! -L $unit_path ]] &&
        { cmp -s -- "$root/systemd/$unit" "$unit_path" ||
            matches_previous_unit "$unit_path"; }
}

matches_previous_unit() {
    local candidate=$1 name
    # Identify copies left by older installers while preserving unrelated units. The project first
    # lived in %E/sway-bar and was renamed to %E/swayshell: units of both names are ours.
    for name in swayshell sway-bar; do
        if grep -Fxq "WorkingDirectory=%E/$name/app" "$candidate" &&
            grep -Fxq \
                -e "ExecStart=quickshell --no-color -p %E/$name/app/shell/shell.qml" \
                -e "ExecStart=/usr/bin/env \"I3SOCK=\${SWAYSOCK}\" /usr/bin/quickshell --no-color -p %E/$name/app/shell/shell.qml" \
                "$candidate"; then
            return 0
        fi
    done
    return 1
}

known_unit() {
    # True when the file holds an unedited version of the unit $1 that the project shipped.
    "$translator" -I -B -c '
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1] + "/lib")
from swayshell.units import shipped

sys.exit(not shipped(sys.argv[2], Path(sys.argv[3])))
' "$root" "$1" "$2"
}

edited_unit() {
    # True when what is at $2 is the user's doing: a link (even to the shipped content) or a
    # file that is not a version of the unit $1 that the project shipped.
    [[ -L $2 ]] ||
        { [[ -f $2 ]] && ! cmp -s -- "$root/systemd/$1" "$2" && ! known_unit "$1" "$2" &&
            ! known_unit "$legacy_unit" "$2"; }
}

same_copy() {
    # True when $1 already holds what is at $2: the same link target or the same bytes.
    if [[ -L $2 ]]; then
        [[ -L $1 && $(readlink -- "$1") == "$(readlink -- "$2")" ]]
    else
        [[ -f $1 && ! -L $1 ]] && cmp -s -- "$1" "$2"
    fi
}

existing_copy() {
    # Print the copy of the unit at $1 that already holds what is there now; fail if none does.
    local copy
    for copy in "$1.swayshell.bak" "$1.swayshell.bak".*; do
        if same_copy "$copy" "$1"; then
            printf '%s\n' "$copy"
            return 0
        fi
    done
    return 1
}

backup_edited_unit() {
    # The unit $1 at $2 is about to be replaced or removed: keep a copy of the user's edits.
    # A link is copied as a link, so its target is neither read nor touched.
    local backup=$2.swayshell.bak copy
    edited_unit "$1" "$2" || return 0
    # A retry after a failed disable finds the copy it made before.
    if copy=$(existing_copy "$2"); then
        message install.unit_backup "unit=$2" "path=$copy" >&2
        return 0
    fi
    if exists "$backup"; then backup=$(mktemp -- "$backup.XXXXXXXX"); fi
    cp --remove-destination -pP -- "$2" "$backup"
    message install.unit_backup "unit=$2" "path=$backup" >&2
}

installed_unit() {
    [[ -f $1 || -L $1 ]]
}

app_elsewhere() {
    # The app link exists and is not ours: another checkout is installed there.
    exists "$app" && ! owns_link "$app" "$root"
}

removable_unit() {
    # Uninstalling takes an unedited shipped unit unless another checkout owns the app link it
    # depends on. An edited or linked one only when that link is ours: otherwise it belongs to
    # another checkout or to the user.
    { [[ -f $2 ]] && ! edited_unit "$1" "$2" && ! app_elsewhere; } || owns_link "$app" "$root"
}

warn_dropins() {
    # Settings added with `systemctl --user edit` stay after the unit at $1 goes away.
    if [[ -d $1.d ]]; then message install.unit_dropins "path=$1.d"; fi
}

preview_unit() {
    # What uninstalling would do with the unit $1 at $2.
    local copy
    installed_unit "$2" || return 0
    if ! removable_unit "$1" "$2"; then
        message install.dry_unit_kept "unit=$2" "app=$app"
        return
    fi
    message install.dry_uninstall_unit "unit=$2"
    warn_dropins "$2"
    edited_unit "$1" "$2" || return 0
    if copy=$(existing_copy "$2"); then
        message install.dry_unit_backup_found "unit=$2" "path=$copy"
    else
        message install.dry_unit_backup "unit=$2"
    fi
}

disable_unit() {
    # Uninstalling the unit $1 at $2: the copy goes first, because disabling a linked unit
    # also removes its link.
    local broken=false
    if [[ -L $2 && ! -f $2 ]]; then broken=true; fi # dangling or masked
    backup_edited_unit "$1" "$2"
    if ! systemctl --user disable --now "$1"; then
        if ! $broken; then fail install.disable_failed "unit=$1"; fi
        if systemctl --user is-active --quiet "$1"; then systemctl --user stop "$1"; fi
    fi
}

remove_unit() {
    local link
    rm -f -- "$2"
    # What a failed disable leaves behind.
    for link in "$unit_dir"/*.wants/"$1" "$unit_dir"/*.requires/"$1"; do
        if [[ -L $link && ! -e $link ]]; then rm -f -- "$link"; fi
    done
    systemctl --user daemon-reload
    warn_dropins "$2" >&2
}

ensure_directory() {
    check_destinations
    if [[ ! -d $1 ]]; then
        ensure_directory "$(dirname -- "$1")"
        install -d -m 700 -- "$1"
    fi
}

link_commands() {
    ensure_directory "${cli%/*}"
    if ! exists "$cli"; then ln -sT -- "$root/bin/swayshellctl" "$cli"; fi
    if ! exists "$keys"; then ln -sT -- "$root/scripts/sway-keys.sh" "$keys"; fi
}

edit_sway() {
    "$translator" -I "$root/scripts/sway-autostart.py" "$@" --keybindings "$config_dir/keybindings.conf"
}

edit_login() {
    "$translator" -I "$root/scripts/sway-autostart.py" --login-profile "$@"
}

# refresh_stale_login updates, or with --check only checks, the block of an earlier install in a profile
# other than the one asked about (the dry run uses it on that one too). A failure is a warning with the
# reason, never the end of the install.
refresh_stale_login() {
    local path=$1 reason
    shift
    if reason=$(edit_login "$path" "$@" 2>&1 >/dev/null); then return 0; fi
    # edit_login says "path: reason" and a read-only profile ends the reason with its path again: the
    # warning names the path once. A different path (a link target) stays.
    reason=${reason#"$path: "}
    reason=${reason%": $path"}
    # The dry run says what the install would do, not what it did.
    if $dry_run; then
        message install.dry_tty_login_refresh_skipped "path=$path" "reason=$reason" >&2
    else
        message install.tty_login_refresh_skipped "path=$path" "reason=$reason" >&2
    fi
    return 1
}

# tty_login_asked says whether the install asks about starting Sway on tty1: only on a terminal and
# without a display manager. The dry run uses it to predict the same.
tty_login_asked() {
    [[ -t 0 ]] || return 1
    ! systemctl is-active --quiet display-manager.service
}

offer_tty_login() {
    tty_login_asked || return 1
    local status=0
    confirm_default_yes install.tty_login_prompt || status=$?
    # Only an answer that is not yes declines: an old login block then stays as it was.
    if (( status == 1 )); then tty_login_declined=true; fi
    return "$status"
}

in_sway() {
    [[ -n ${WAYLAND_DISPLAY:-} && -n ${SWAYSOCK:-} && -S $SWAYSOCK ]]
}

# The mark of a finished installation: written by the install, taken back by the uninstall and read by
# the first-login notice of swayshell-iso. Both use the same fixed path under $HOME/.local/state and
# ignore XDG_STATE_HOME: the notice runs from /etc/profile.d, before the user's own startup files can
# export that variable, so it could not agree with an installer that honoured it.
complete_mark_path() {
    printf '%s\n' "$HOME/.local/state/swayshell/instalacion-completa"
}

if $uninstall; then
    # Only a notice: uninstalling never runs Podman, so the virtual machine and its data stay.
    case ${XDG_STATE_HOME:-} in
        /*) state_home=$XDG_STATE_HOME ;;
        *) state_home=$HOME/.local/state ;;
    esac
    if exists "$state_home/swayshell/windows-vm.json"; then
        message install.windows_vm_kept >&2
    fi
    # The active config may have changed since installation.
    sway_configs=("$sway_config")
    # A broken link holds no block and cannot be edited.
    if { [[ -f $legacy_sway_config ]] || ! exists "$legacy_sway_config"; } &&
        [[ ! $legacy_sway_config -ef $sway_config && $legacy_sway_config != "$sway_config" ]]; then
        sway_configs+=("$legacy_sway_config")
    fi
    # The autostart and login blocks start the app behind the link, call the swayshellctl and
    # swayshell-keys links and share the foot theme: with anything there that is not our link
    # (another checkout, a plain file or directory, even a broken link) they stay with it, and
    # install.blocks_kept says how to finish.
    blocks_kept=false
    if app_elsewhere; then blocks_kept=true; fi
    mapfile -t login_profiles < <(login_profile_candidates)
    if ! $blocks_kept; then
        for path in "${sway_configs[@]}"; do
            edit_sway "$path" --uninstall --dry-run
        done
        for path in "${login_profiles[@]}"; do
            if exists "$path"; then edit_login "$path" --uninstall --dry-run; fi
        done
    fi
    if $dry_run; then
        if $blocks_kept; then
            message install.dry_blocks_kept "app=$app"
        else
            for path in "${sway_configs[@]}"; do
                message install.dry_uninstall_sway "path=$path"
            done
        fi
        if ! $blocks_kept; then
            for path in "$state_home/swayshell/module-setup"/*; do
                if [[ -f $path ]]; then message install.dry_uninstall_module "module=${path##*/}"; fi
            done
        fi
        preview_unit "$polkit_unit" "$polkit_unit_path"
        preview_unit "$unit" "$unit_path"
        if ! $blocks_kept; then
            message install.dry_uninstall_links "app=$app" "cli=$cli"
            if owns_foot_theme || owns_foot_stub || foot_include_present || foot_link_keeps_include; then
                message install.dry_uninstall_foot "path=$config_home/foot"
            fi
            if exists "$portal_config"; then
                if owns_portal_config; then
                    message install.dry_uninstall_portal "path=$portal_config"
                else
                    message install.dry_portal_kept "path=$portal_config"
                fi
            fi
            complete_mark=$(complete_mark_path)
            if exists "$complete_mark"; then
                message install.dry_uninstall_mark "path=$complete_mark"
            fi
        fi
        # Status 0: something of ours would be removed. 3: nothing of ours is registered. Any other
        # status is a failure to check, which the real run would meet too: it must not claim a removal.
        # With the app of another copy the launcher and the lists name that copy: they stay with it.
        exe_status=3
        if ! $blocks_kept; then
            exe_status=0
            "$translator" -IB "$root/shell/modules/startmenu/exe_handler.py" uninstall --check || exe_status=$?
        fi
        if (( exe_status == 0 )); then
            message install.dry_uninstall_exe
        elif (( exe_status != 3 )); then
            message install.dry_uninstall_exe_unchecked
        fi
        # And for the .apk handler of the Android applications.
        apk_status=3
        if ! $blocks_kept; then
            apk_status=0
            "$translator" -IB "$root/shell/modules/startmenu/android_handler.py" uninstall --check || apk_status=$?
        fi
        if (( apk_status == 0 )); then
            message install.dry_uninstall_apk
        elif (( apk_status != 3 )); then
            message install.dry_uninstall_apk_unchecked
        fi
        # The same check for the helper of the device permissions of the drivers (status 3: none).
        if ! $blocks_kept; then
            udev_status=0
            "$translator" -IB "$root/scripts/udev_helper_setup.py" remove --check || udev_status=$?
            if (( udev_status == 0 )); then
                message install.dry_uninstall_udev_helper
            elif (( udev_status != 3 )); then
                message install.dry_uninstall_udev_helper_unchecked
            fi
        fi
        exit 0
    fi
    # The mark goes first: if a later step fails and cuts the uninstall short (set -e), the first-login
    # notice of swayshell-iso is left offering the installation, never treating a half-removed one as
    # finished. With the app of another copy nothing of ours is removed, so the mark stays with that copy.
    if ! $blocks_kept; then
        complete_mark=$(complete_mark_path)
        if exists "$complete_mark" && ! rm -f -- "$complete_mark"; then
            message install.complete_mark_remove_failed "path=$complete_mark" >&2
        fi
    fi
    # Both units depend on the app link removed below: when it is ours, edited or linked ones are
    # retired too.
    if installed_unit "$polkit_unit_path"; then
        if removable_unit "$polkit_unit" "$polkit_unit_path"; then
            disable_unit "$polkit_unit" "$polkit_unit_path"
            remove_unit "$polkit_unit" "$polkit_unit_path"
        else
            message install.unit_kept "unit=$polkit_unit_path" "app=$app" >&2
        fi
    fi
    main_retired=false
    if installed_unit "$unit_path"; then
        if removable_unit "$unit" "$unit_path"; then
            main_retired=true
            disable_unit "$unit" "$unit_path"
        else
            message install.unit_kept "unit=$unit_path" "app=$app" >&2
        fi
    fi
    foot_failed=false
    if $blocks_kept; then
        message install.blocks_kept "app=$app" >&2
    else
        for path in "${sway_configs[@]}"; do
            edit_sway "$path" --uninstall
        done
        for path in "${login_profiles[@]}"; do
            if exists "$path"; then edit_login "$path" --uninstall; fi
        done
    fi
    if $main_retired; then remove_unit "$unit" "$unit_path"; fi
    # The kept blocks call the links and use the foot files: they stay with the blocks.
    if ! $blocks_kept; then
        if owns_link "$cli" "$root/bin/swayshellctl"; then rm -- "$cli"; fi
        if owns_link "$keys" "$root/scripts/sway-keys.sh"; then rm -- "$keys"; fi
        if owns_link "$nautilus_extension" "$root/scripts/nautilus-terminal.py"; then rm -- "$nautilus_extension"; fi
        if owns_link "$app" "$root"; then rm -- "$app"; fi
        foot_removed=false
        # The foot.ini is dealt with before the generated theme goes: when it cannot be
        # edited the uninstall fails at the end, after the Windows-program step, and the theme
        # stays, so the include= line that remains in the foot.ini never points to a theme that
        # is gone.
        theme_ours=false
        if owns_foot_theme; then
            theme_ours=true
        elif exists "$foot_theme"; then
            message install.foot_theme_kept "path=$foot_theme" >&2
        fi
        if owns_foot_stub; then
            rm -- "$foot_stub"
            foot_removed=true
        else
            foot_status=0
            drop_foot_include || foot_status=$?
            if (( foot_status == 0 )); then
                # The user's own foot.ini keeps everything but the include of the theme.
                message install.foot_kept "path=$config_home/foot"
            elif (( foot_status > 1 )); then
                # Not final yet: the Windows-program step below still has to run.
                message install.foot_edit_failed "path=$config_home/foot" >&2
                foot_failed=true
            fi
        fi
        # With the foot.ini edit failed the theme stays (the exit comes after the exe step).
        if $theme_ours && ! $foot_failed; then
            rm -- "$foot_theme"
            foot_removed=true
        fi
        # A foot.ini that is a link is never edited: once the theme is gone its include= line dangles.
        if foot_link_keeps_include; then
            message install.foot_link_include "path=$foot_stub" >&2
        fi
        if $foot_removed; then
            message install.foot_removed "path=$config_home/foot"
        fi
        # The install publishes it for every Sway session: take it back only when it is still the
        # file the installer wrote. The folder stays, since other portal settings may live there.
        if owns_portal_config; then
            rm -- "$portal_config"
            message install.portal_removed "path=$portal_config"
        elif exists "$portal_config"; then
            message install.portal_kept "path=$portal_config" >&2
        fi
    fi
    # The launcher is recognised by its mark and its Exec names the copy that installed it, so
    # with the app of another copy it and its entries in the lists stay with that copy.
    if ! $blocks_kept && ! "$translator" -IB "$root/shell/modules/startmenu/exe_handler.py" uninstall; then
        message install.exe_handler_remove_failed >&2
    fi
    if ! $blocks_kept && ! "$translator" -IB "$root/shell/modules/startmenu/android_handler.py" uninstall; then
        message install.android_handler_remove_failed >&2
    fi
    # What the one-step setup of a module started is stopped with its authorized copy, which is kept in
    # the state folder. With the app of another copy it stays with that copy.
    if ! $blocks_kept; then
        for path in "$state_home/swayshell/module-setup"/*; do
            if [[ -f $path ]] &&
                ! "$translator" -IB "$root/bin/swayshellctl" module setup "${path##*/}" --remove >/dev/null; then
                message install.module_stop_failed "module=${path##*/}" >&2
                foot_failed=true
            fi
        done
    fi
    # The helper of the device permissions (if it was installed): it asks for the administrator
    # password only when something of it is on the system, and lists what it will remove first.
    if ! $blocks_kept; then
        udev_options=()
        if $yes; then udev_options+=(--yes); fi
        if ! "$translator" -IB "$root/scripts/udev_helper_setup.py" remove "${udev_options[@]}"; then
            message install.udev_helper_remove_failed >&2
            foot_failed=true
        fi
    fi
    if $foot_failed; then exit 1; fi
    message install.uninstalled
    exit 0
fi

# As Sway does: a broken link must not hide the configuration it loads.
if [[ -f $legacy_sway_config ]]; then
    sway_config=$legacy_sway_config
fi
for link in "$app" "$cli" "$keys"; do
    destination=$root
    if [[ $link == "$cli" ]]; then destination=$root/bin/swayshellctl; fi
    if [[ $link == "$keys" ]]; then destination=$root/scripts/sway-keys.sh; fi
    if exists "$link" && ! owns_link "$link" "$destination"; then
        fail install.unmanaged_path "path=$link"
    fi
done
if exists "$unit_path" && ! owns_unit; then
    fail install.unmanaged_unit "unit=$unit_path"
fi
if exists "$polkit_unit_path" && { [[ -L $polkit_unit_path ]] ||
    { ! cmp -s -- "$root/systemd/$polkit_unit" "$polkit_unit_path" &&
        ! known_unit "$polkit_unit" "$polkit_unit_path"; }; }; then
    fail install.unmanaged_unit "unit=$polkit_unit_path"
fi
preview=--check
if $dry_run; then preview=--dry-run; fi
# A reload follows only inside Sway: then a configuration it rejects is never left in place.
if ! $dry_run && ! $no_reload && in_sway; then sway_options+=(--validate); fi
edit_sway "$sway_config" "$preview" "${sway_options[@]}"
if exists "$unit_dir/$legacy_unit.d"; then
    message install.legacy_dropins "path=$unit_dir/$legacy_unit.d" "unit=$unit" >&2
fi
if $dry_run; then
    message install.dry_install "config=$config_dir" "cli=$cli" "unit=$unit_path"
    message install.dry_configure_sway "legacy_unit=$legacy_unit" "path=$sway_config"
    # A real install refreshes the block of an earlier install in every profile that holds it, unless
    # the first-console question is answered no: a dry run asks nothing and says so. It makes the same
    # checks as the install, without writing, and takes the answer Enter gives (yes) where the install
    # would ask: the profile asked about is checked as the install does, so a damaged block in it ends
    # the dry run too. After that, a block that is current says nothing, one that cannot be
    # refreshed is a warning with its reason, and only one that would change is announced.
    profile=$(login_profile)
    if [[ -z $profile ]]; then
        # A shell without a profile: where the install would have asked (on a terminal without a display
        # manager, in text or in the window, which does not offer the option for such a shell) it says so,
        # and the dry run does too, with the same message (on stderr), never skipping it silently.
        if tty_login_asked; then message install.tty_login_unsupported "login_shell=${SHELL##*/}" >&2; fi
    elif tty_login_asked; then
        edit_login "$profile" --check
        # The question is asked on a terminal without a display manager, in the window or in text, and
        # Enter is yes. A profile without the block would get it: said here, with the path. One that
        # holds it is announced by the refresh below, and when nothing is asked nothing is added.
        # With no answer (end of input, or "s" then Ctrl-D, Ctrl-D) the install adds nothing: the text
        # says it is added when the question is answered yes.
        if ! login_block_present "$profile" && [[ -n $(edit_login "$profile" --dry-run) ]]; then
            message install.dry_add_login "path=$profile"
        fi
    fi
    while IFS= read -r path; do
        if refresh_stale_login "$path" --check && [[ -n $(edit_login "$path" --dry-run) ]]; then
            message install.dry_refresh_login "path=$path"
        fi
    done < <(refresh_login_profiles "")
    if in_sway; then
        message install.dry_start "unit=$unit"
        if ! $no_reload; then message install.dry_reload; fi
    else
        message install.dry_wait
    fi
    if $driver_permissions; then message install.dry_udev_helper; fi
    exit 0
fi

# The quick install (`git clone --depth 1`) already lands on main tracking origin and
# needs nothing here. A clone made earlier at a release tag (`--branch vX.Y.Z`) is
# detached, which neither the menu update nor scripts/bootstrap.sh accept: in the
# official source copy, give it a local main that tracks origin. Files are untouched: the
# branch stays on the release commit, and scripts/bootstrap.sh moves it by updateChannel.
# Same isolation as scripts/bootstrap.sh and the menu update (OPTIONS in
# lib/swayshell/shell_update.py): no user attributes, ignore files, hooks or fsmonitor.
release_git() {
    env -i PATH="$PATH" HOME="$HOME" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
        GIT_ATTR_NOSYSTEM=1 GIT_OPTIONAL_LOCKS=0 GIT_NO_REPLACE_OBJECTS=1 GIT_TERMINAL_PROMPT=0 \
        "$git_bin" -c core.filemode=true -c core.autocrlf=false -c core.eol=lf -c core.ignorecase=false \
        -c core.symlinks=true -c core.hooksPath=/dev/null -c core.fsmonitor=false \
        -c core.attributesFile=/dev/null -c core.excludesFile=/dev/null -c protocol.allow=never \
        -C "$root" "$@"
}
# Only the settings the menu update accepts (CONFIG_KEYS and BRANCH_KEY in
# lib/swayshell/shell_update.py, same list as scripts/bootstrap.sh) may be in .git/config, and
# neither commondir, info/grafts nor info/attributes (Git cannot be told to skip it) may exist.
release_config_supported() {
    local config=$root/.git/config key keys
    [[ -f $config && ! -L $config && ! -e $root/.git/commondir && ! -L $root/.git/commondir &&
        ! -e $root/.git/info/grafts && ! -L $root/.git/info/grafts &&
        ! -e $root/.git/info/attributes && ! -L $root/.git/info/attributes ]] || return 1
    keys=$(release_git config --file "$config" --no-includes --name-only --list 2>/dev/null) || return 1
    while IFS= read -r key; do
        case $key in
            ''|core.repositoryformatversion|core.bare|core.logallrefupdates|core.precomposeunicode|\
            core.filemode|core.autocrlf|core.eol|core.ignorecase|core.symlinks|core.safecrlf|\
            core.hookspath|core.fsmonitor|extensions.objectformat|extensions.refstorage|\
            remote.origin.url|remote.origin.fetch|user.name|user.email|pull.ff|pull.rebase|\
            branch.?*.remote|branch.?*.merge|branch.?*.rebase) ;;
            *) return 1 ;;
        esac
    done <<< "$keys"
}
# Reads .git/HEAD raw, before any Git command or the settings check. Returns 0 when nothing
# needs adopting (HEAD names a branch, or there is no regular HEAD file), 1 when HEAD is
# detached and 2 when it cannot be read or is empty (the caller warns). The reftable backend always
# writes a placeholder symbolic HEAD, so it cannot tell and is left to Git (1).
release_on_branch() {
    local head=$root/.git/HEAD line=
    [[ -f $head && ! -L $head ]] || return 0
    # The group keeps the shell's own, untranslated redirection error out of the output.
    { IFS= read -r line < "$head"; } 2>/dev/null || [[ -n $line ]] || return 2
    [[ $line == ref:* && $line != 'ref: refs/heads/.invalid' ]] || return 1
}
adopt_release_clone() {
    local git_bin home_real on_branch=0
    home_real=$(cd -- "$HOME" && pwd -P) || return 0
    [[ $root == "$home_real/.local/share/swayshell-src" && -d $root/.git && ! -L $root/.git ]] || return 0
    git_bin=$(type -P git) || return 0
    release_on_branch || on_branch=$?
    if (( on_branch == 2 )); then
        message install.release_head_unreadable "path=$root" >&2
        return 0
    fi
    (( on_branch == 1 )) || return 0
    # Before any other Git command: the local settings are only read raw, never acted on.
    if ! release_config_supported; then
        message install.release_config_unsupported "path=$root" >&2
        return 0
    fi
    release_git symbolic-ref -q HEAD >/dev/null 2>&1 && return 0
    release_git show-ref --verify --quiet refs/heads/main && return 0
    release_git describe --tags --exact-match --match 'v*' HEAD >/dev/null 2>&1 || return 0
    if ! { release_git switch -q -c main &&
        release_git config branch.main.remote origin &&
        release_git config branch.main.merge refs/heads/main; }; then
        message install.release_branch_failed "path=$root" >&2
    fi
}
adopt_release_clone

profile=$(login_profile)
tty_login_declined=false
if [[ -z $profile ]]; then
    # No profile for this shell: say so where the question would have been asked, in the window as in
    # text (the window does not offer the option for such a shell), never skip silently.
    if tty_login_asked; then message install.tty_login_unsupported "login_shell=${SHELL##*/}" >&2; fi
elif $gui; then
    # The window already asked, when it offered the option: it only does where the profile can be written.
    if [[ $ui_tty != 1 ]]; then
        if ! systemctl is-active --quiet display-manager.service; then tty_login_declined=true; fi
        profile=
    fi
elif ! offer_tty_login; then
    profile=
fi
if [[ -n $profile ]]; then edit_login "$profile" --check; fi
# A block from an earlier install is refreshed where nothing was asked (no terminal, a display manager,
# a shell without a profile, end of input with nothing typed, or a yes or blank answer not closed with
# Enter such as "s", Ctrl-D, Ctrl-D, which is no answer and so refreshes the asked profile's old block
# too), unless the user said no (also "n", Ctrl-D, Ctrl-D); --yes does not skip the question.
# What stops it (a block that is damaged, a read-only profile, a link to somewhere else) is reported
# and the install goes on.
stale_profiles=()
if ! $tty_login_declined; then mapfile -t stale_profiles < <(refresh_login_profiles "$profile"); fi
refreshable_profiles=()
for path in "${stale_profiles[@]}"; do
    if refresh_stale_login "$path" --check; then refreshable_profiles+=("$path"); fi
done

# Check the manager before making changes, even when installing outside Sway.
systemctl --user show-environment >/dev/null
running=false
if systemctl --user is-active --quiet "$unit"; then
    running=true
else
    # An earlier install: link the commands first, or apply warns that swayshell-keys cannot answer.
    # A new one links them later, so that a failed migration leaves none behind.
    if exists "$app"; then link_commands; fi
    # Migrate before creating the destination. On restart, ExecStartPre prepares it.
    "$root/bin/swayshellctl" apply --if-missing --from-installer
fi

ensure_directory "$config_dir"
ensure_directory "$config_dir/modules"
ensure_directory "${cli%/*}"
ensure_directory "$unit_dir"
# Publish a complete file without replacing even a dangling user symlink.
if ! exists "$portal_config"; then
    ensure_directory "${portal_config%/*}"
    temporary=$(mktemp -- "${portal_config%/*}/.sway-portals.conf.XXXXXXXX")
    install -m 600 -- "$root/config/sway-portals.conf" "$temporary"
    ln -T -- "$temporary" "$portal_config" || exists "$portal_config"
    rm -f -- "$temporary"
    temporary=
fi
if ! "$translator" -IB "$root/shell/modules/startmenu/exe_handler.py" install; then
    ui_warn install.default_app_failed "name=Proton"
fi
# The .apk launcher names the copy that wrote it: rewritten only where it is already ours.
if ! "$translator" -IB "$root/shell/modules/startmenu/android_handler.py" refresh; then
    ui_warn install.default_app_failed "name=Android"
fi
# Before the application link: an installation that has it counts as already asked.
if [[ -n $exe_choice ]] &&
    ! "$translator" -IB "$root/shell/modules/startmenu/exe_thumbnail.py" "$exe_choice"; then
    ui_warn install.exe_thumbnails_failed
fi
if ! exists "$app"; then ln -sT -- "$root" "$app"; fi
link_commands

edit_sway "$sway_config" "${sway_options[@]}" || fail install.sway_partial "path=$sway_config"

old_path=$unit_dir/$legacy_unit
# A dangling wants/requires link may be invisible in list-unit-files.
legacy_links=()
for link in "$unit_dir"/*.wants/"$legacy_unit" "$unit_dir"/*.requires/"$legacy_unit"; do
    if [[ -L $link && $(readlink -m -- "$link") == "$(readlink -m -- "$old_path")" ]]; then
        legacy_links+=("$link")
    fi
done
if owns_unit "$old_path" || [[ -L $old_path && ! -e $old_path ]]; then
    broken=false
    for link in "$old_path" "${legacy_links[@]}"; do
        if [[ -L $link && ! -e $link ]]; then broken=true; fi
    done
    # An older installer wrote it and the user may have edited or linked it since: keep a copy.
    # It goes first, because disabling a linked unit also removes its link.
    backup_edited_unit "$unit" "$old_path"
    if ! systemctl --user disable --now "$legacy_unit"; then
        if ! $broken; then fail install.disable_failed "unit=$legacy_unit"; fi
        if systemctl --user is-active --quiet "$legacy_unit"; then
            systemctl --user stop "$legacy_unit"
        fi
        if (( ${#legacy_links[@]} )); then rm -f -- "${legacy_links[@]}"; fi
    fi
    rm -f -- "$old_path"
    message install.legacy_removed "unit=$legacy_unit" >&2
elif exists "$old_path"; then
    message install.legacy_kept "unit=$legacy_unit" >&2
fi
for link in "${legacy_links[@]}"; do
    if [[ -L $link && ! -e $link ]]; then rm -f -- "$link"; fi
done

if ! cmp -s -- "$root/systemd/$unit" "$unit_path"; then
    backup_edited_unit "$unit" "$unit_path"
    temporary=$(mktemp -- "$unit_dir/.swayshell.service.XXXXXXXX")
    install -m 644 -- "$root/systemd/$unit" "$temporary"
    mv -fT -- "$temporary" "$unit_path"
    temporary=
fi
if ! cmp -s -- "$root/systemd/$polkit_unit" "$polkit_unit_path"; then
    temporary=$(mktemp -- "$unit_dir/.swayshell-polkit.service.XXXXXXXX")
    install -m 644 -- "$root/systemd/$polkit_unit" "$temporary"
    mv -fT -- "$temporary" "$polkit_unit_path"
    temporary=
fi
ui_step files "done"
ui_step service running
systemctl --user daemon-reload
systemctl --user enable "$polkit_unit"
systemctl --user enable "$unit"
if [[ -n $profile ]]; then edit_login "$profile"; fi
for path in "${refreshable_profiles[@]}"; do refresh_stale_login "$path" || true; done
if $gui; then apply_installer_answers; fi

if in_sway; then
    systemctl --user import-environment WAYLAND_DISPLAY SWAYSOCK
    # Sway runs the `exec` of sway-systemd when it starts, not on reload: a session where it never ran
    # keeps sway-session.target (and the portals) down. Its script sets and imports
    # XDG_SESSION_TYPE=wayland and ends by itself when the target is already active.
    session_pending=false
    if ! $no_reload; then
        if ! systemctl --user is-active --quiet sway-session.target &&
            [[ -x /usr/libexec/sway-systemd/session.sh ]]; then
            # The script runs asynchronously and the target it starts brings both units up, in order.
            # One left running is stopped first: no restart pulls the portal in before the target (#522).
            systemctl --user stop "$unit" "$polkit_unit"
            session_pending=true
        fi
        swaymsg -q exec 'test ! -x /usr/libexec/sway-systemd/session.sh || exec /usr/libexec/sway-systemd/session.sh' ||
            session_pending=false
    fi
    # A newly installed unit may not have been loaded yet.
    systemctl --user reset-failed "$unit" 2>/dev/null || true
    if ! $session_pending; then
        systemctl --user restart "$polkit_unit"
        if $running; then
            systemctl --user restart "$unit"
        else
            systemctl --user start "$unit"
        fi
    fi
    if ! $no_reload; then
        # The helper validates the configuration first and prints a key when there is something to say.
        # Nothing is restored here: the messages of the installer must not claim that it was.
        if reason=$("$translator" -I "$root/shell/core/sway_reload.py" "$sway_config"); then
            if [[ -n $reason ]]; then ui_warn "$reason"; fi
        else
            case $reason in
                sway.config_invalid) ui_warn install.reload_rejected ;;
                sway.validate_unavailable|sway.validate_timeout) ui_warn install.reload_unchecked ;;
                *) ui_warn install.reload_failed ;;
            esac
        fi
    fi
    if command -v pgrep >/dev/null && pgrep -u "$EUID" -x waybar >/dev/null; then
        message install.waybar_running >&2
    fi
else
    message install.next_login
fi
# The mark of a finished installation, written only here, once every step above has succeeded (set -e
# stops the script before it otherwise) and before the window is told "done": if the terminal is closed
# at that point the installation is finished all the same, so the mark must already be there. The
# first-login notice of swayshell-iso reads it: the source copy that the bootstrap publishes before
# running this script is not proof that the installation finished. A symlink is refused and the file is
# opened for appending, never truncated, so a link cannot make the installer empty another file (the
# same guard as the install log).
complete_mark=$(complete_mark_path)
if [[ -L $complete_mark ]] || ! { mkdir -p -- "${complete_mark%/*}" && : >>"$complete_mark"; }; then
    ui_warn install.complete_mark_failed "path=$complete_mark"
fi
ui_step service "done"
if [[ :$PATH: != *":${cli%/*}:"* ]]; then
    message install.cli_path "path=${cli%/*}" >&2
fi
# The device permissions helper goes last and on its own: the installation is already complete and
# marked, so a refused password or a failure leaves it as it is and only reports this step.
if $driver_permissions; then
    udev_options=()
    if $yes; then udev_options+=(--yes); fi
    if ! "$translator" -IB "$root/scripts/udev_helper_setup.py" install "${udev_options[@]}"; then
        ui_warn install.udev_helper_failed
        exit 1
    fi
fi
completed=true
