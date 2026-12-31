#!/bin/sh
# Panel shortcuts, screenshot and MPRIS actions used by the base Sway bindings.
# `test -O` is not in POSIX, but Fedora's /bin/sh (and dash) have it.
# shellcheck disable=SC3067
set -eu
umask 077

# Panel shortcuts are a single IPC call that must not pay the Python startup of swayshellctl.
# Whatever fails is handed to swayshellctl, which reports it in the configured language.
case ${1:-} in
    startmenu) action=$1; set -- toggleStartMenu ;;
    search) action=$1; set -- toggleSearch ;;
    task-view) action=$1; set -- toggleTaskView ;;
    files) action=$1; set -- open thispc ;;
    *) action= ;;
esac
if [ -n "$action" ]; then
    self=$(readlink -f -- "$0")
    root=${self%/scripts/*}
    shell=$root/shell/shell.qml
    case ${XDG_CONFIG_HOME:-} in
        /*) config_home=$XDG_CONFIG_HOME ;;
        *) config_home=$HOME/.config ;;
    esac
    # The running instance is identified by the path it was started with.
    installed=$config_home/swayshell/app/shell/shell.qml
    if [ "$(readlink -f -- "$installed")" = "$shell" ]; then shell=$installed; fi
    if quickshell=$(command -v quickshell || command -v qs); then
        status=0
        reply=$(timeout -s KILL 5 "$quickshell" ipc -p "$shell" call swayshell "$@" 2>/dev/null) || status=$?
        case $status:$action:$reply in
            0:task-view:false) ;;
            0:*) exit 0 ;;
            # 137: the shell hung with the call; sending it again could toggle the panel twice.
            137:*) export SWAYSHELL_IPC_TIMED_OUT=1 ;;
        esac
    fi
    exec "$root/bin/swayshellctl" "$action"
fi

case ${1:-} in
    play) method=PlayPause ;;
    pause) method=Pause ;;
    next) method=Next ;;
    previous) method=Previous ;;
    full|region|clip) method= ;;
    *) exit 2 ;;
esac

if [ -n "$method" ]; then
    command -v busctl >/dev/null 2>&1 || exit 0
    # Prefer the playing player, then a paused one, then the first registered;
    # service names are passed as one argument and a stuck player cannot block the key.
    busctl --user --timeout=2 --no-pager --no-legend list 2>/dev/null | {
        target='' paused='' first=''
        while read -r name rest; do
            case $name in
                org.mpris.MediaPlayer2.*)
                    status=$(busctl --user --timeout=2 get-property "$name" /org/mpris/MediaPlayer2 \
                        org.mpris.MediaPlayer2.Player PlaybackStatus </dev/null 2>/dev/null) || status=
                    case $status in
                        *'"Playing"') target=$name; break ;;
                        *'"Paused"') [ -n "$paused" ] || paused=$name ;;
                    esac
                    [ -n "$first" ] || first=$name ;;
            esac
        done
        target=${target:-${paused:-$first}}
        [ -z "$target" ] || busctl --user --timeout=2 call "$target" /org/mpris/MediaPlayer2 \
            org.mpris.MediaPlayer2.Player "$method" >/dev/null 2>&1 || :
    }
    exit 0
fi

# Print sends `full` and Shift+Print `region`: the names stay so that bindings already
# loaded work without a Sway reload. `full` selects an area, saves it and copies it;
# `region` saves the whole screen.
runtime=${XDG_RUNTIME_DIR:-}
locks=false
if [ -d "$runtime" ] && [ -w "$runtime" ] && command -v flock >/dev/null 2>&1; then locks=true; fi

# An update does not run the installer, so the key itself offers what is missing,
# in a terminal where sudo and dnf ask before doing anything.
case $1 in
    full) tools='grim slurp wl-copy notify-send' ;;
    region) tools='grim notify-send' ;;
    clip) tools='grim wl-copy' ;;
esac
packages=
for tool in $tools; do
    command -v "$tool" >/dev/null 2>&1 && continue
    case $tool in
        wl-copy) packages="$packages wl-clipboard" ;;
        notify-send) packages="$packages libnotify" ;;
        *) packages="$packages $tool" ;;
    esac
done
# The configured language, else the installer's rule for the system language (scripts/install.sh).
# $1 is the message key and $2 the package list of the install notice; without Python the
# same texts as in i18n/ are written here.
message() {
    python3 -I -B -c '
import sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).resolve().parents[1] / "lib"))
from swayshell.config import configured_language
from swayshell.i18n import t, using_language
with using_language(configured_language()):
    print(t(sys.argv[2], packages=sys.argv[3]))
' "$0" "$1" "${2:-}" 2>/dev/null && return 0
    case ${LC_ALL:-${LC_MESSAGES:-${LANG:-es}}} in
        en|en[_-]*|en.*|en@*) case $1 in
            install.package_terminal_title) echo 'Install · swayshell' ;;
            screenshot.install_notice) printf '%s\n' "These packages will be installed because screenshots need them: $2" ;;
            screenshot.missing_packages) printf '%s\n' "Screenshots need these missing packages: $2" ;;
            screenshot.copied) echo 'Screenshot copied' ;;
            screenshot.copy_failed) echo 'Screenshot saved; it could not be copied' ;;
            screenshot.failed) echo 'Screenshot failed' ;;
            screenshot.copied_not_saved) echo 'Screenshot copied; it could not be saved' ;;
            *) echo 'Screenshot saved' ;;
        esac ;;
        *) case $1 in
            install.package_terminal_title) echo 'Instalar · swayshell' ;;
            screenshot.install_notice) printf '%s\n' "Se van a instalar estos paquetes porque las capturas de pantalla los necesitan: $2" ;;
            screenshot.missing_packages) printf '%s\n' "Faltan estos paquetes para las capturas de pantalla: $2" ;;
            screenshot.copied) echo 'Captura copiada' ;;
            screenshot.copy_failed) echo 'Captura guardada; no se pudo copiar' ;;
            screenshot.failed) echo 'No se pudo capturar la pantalla' ;;
            screenshot.copied_not_saved) echo 'Captura copiada; no se pudo guardar' ;;
            *) echo 'Captura guardada' ;;
        esac ;;
    esac
}
# Replaces this process with the installer terminal; returns when it cannot or must not.
offer_packages() {
    if ! command -v dnf5 >/dev/null 2>&1 || ! terminal=$(command -v foot); then return 0; fi
    # One installer terminal at a time: foot inherits this lock and keeps it until closed.
    if [ "$locks" = true ]; then
        exec 8>>"$runtime/swayshell-capture-install.lock"
        flock -n 8 || return 0
    fi
    title=$(message install.package_terminal_title)
    notice=$(message screenshot.install_notice "${packages# }")
    # --hold keeps a dnf5 error readable. The list only holds the fixed names above; the
    # notice is printed first, passed as an argument and never read as shell code.
    # The private umask of the captures must not reach foot, sudo or dnf5.
    umask 022
    # shellcheck disable=SC2016,SC2086
    exec "$terminal" --hold -T "$title" -o locked-title=yes -a swayshell-maintenance -- \
        /usr/bin/sh -c 'printf "%s\n\n" "$1"; shift; exec "$@"' sh "$notice" \
        /usr/bin/sudo -- /usr/bin/dnf5 install $packages
}
# $2 is only the package list of the notices that name packages.
announce() {
    if command -v notify-send >/dev/null 2>&1; then
        title=$(message "$1" "${2:-}")
        notify-send -- "$title" || :
    fi
}
# After a failure that could not be announced, libnotify is offered. offer_packages
# replaces this process and skips the EXIT trap, so the private file $1 goes first.
offer_notifier() {
    command -v notify-send >/dev/null 2>&1 && return 0
    if [ -n "$1" ]; then rm -f -- "$1"; fi
    packages=' libnotify'
    offer_packages
}
# Ctrl+Print failed: say so.
clip_failed() {
    announce screenshot.failed
    offer_notifier "$1"
    exit 1
}
# A missing notification never blocks a capture: libnotify alone is offered at the end.
if [ -n "$packages" ] && [ "$packages" != ' libnotify' ]; then
    if command -v dnf5 >/dev/null 2>&1 && command -v foot >/dev/null 2>&1; then
        offer_packages
        exit 0
    fi
    # Nothing can offer the install: say what is missing and still take the capture
    # that the installed tools allow.
    announce screenshot.missing_packages "${packages# }"
    command -v grim >/dev/null 2>&1 || exit 0
    if [ "$1" = clip ] && ! command -v wl-copy >/dev/null 2>&1; then exit 0; fi
fi

if [ "$1" = clip ]; then
    # Full screen to the clipboard through a private temporary file, never the
    # screenshots folder. Without pipefail a pipeline hides grim's status, so each
    # step is checked on its own and wl-copy never receives empty data.
<<<<<<< HEAD
    { [ -d "$runtime" ] && [ -w "$runtime" ]; } || runtime=/tmp
    clip=$(mktemp "$runtime/swayshell-clip-XXXXXX") || clip_failed ''
    trap 'rm -f -- "$clip"' EXIT
    trap 'exit 1' HUP INT TERM
    { grim - >"$clip" && [ -s "$clip" ] && wl-copy --type image/png <"$clip"; } ||
        clip_failed "$clip"
    exit 0
fi
# Without slurp Print takes the whole screen; without wl-copy it only saves.
select_area=false
copy=false
if [ "$1" = full ]; then
    if command -v slurp >/dev/null 2>&1; then select_area=true; fi
    if command -v wl-copy >/dev/null 2>&1; then copy=true; fi
=======
    command -v wl-copy >/dev/null 2>&1 || exit 0
    # Only an absolute folder of this user: a relative one depends on where Sway started.
    case ${XDG_RUNTIME_DIR:-} in
        /*) runtime=$XDG_RUNTIME_DIR ;;
        *) runtime=/tmp ;;
    esac
    { [ -d "$runtime" ] && [ -O "$runtime" ] && [ -w "$runtime" ]; } || runtime=/tmp
    clip=$(mktemp -- "$runtime/swayshell-clip-XXXXXX")
    trap 'rm -f -- "$clip"' EXIT
    trap 'exit 1' HUP INT TERM
    grim -- - >"$clip"
    [ -s "$clip" ] || exit 1
    wl-copy --type image/png <"$clip"
    exit
>>>>>>> origin/release/v0.1.142
fi
geometry=
if [ "$select_area" = true ]; then
    # One selector at a time: another press does nothing while one is open.
    if [ "$locks" = true ]; then
        exec 9>>"$runtime/swayshell-capture.lock"
        flock -n 9 || exit 0
    fi
    geometry=$(slurp) || exit 0
    [ -n "$geometry" ] || exit 0
    exec 9>&-
fi

# The pictures folder comes from XDG_PICTURES_DIR. The file is data: it is parsed
# line by line, never executed or sourced, and only "$HOME/..." or an absolute path
# under $HOME without ".." is accepted; anything else falls back to ~/Pictures.
pictures=$HOME/Pictures
case ${XDG_CONFIG_HOME:-} in
    /*) config_home=$XDG_CONFIG_HOME ;;
    *) config_home=$HOME/.config ;;
esac
userdirs=$config_home/user-dirs.dirs
if [ -O "$config_home" ] && [ -f "$userdirs" ] && [ -O "$userdirs" ] && [ -r "$userdirs" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
        case $line in
            'XDG_PICTURES_DIR="'*'"') ;;
            *) continue ;;
        esac
        value=${line#'XDG_PICTURES_DIR="'}
        value=${value%'"'}
        # Validate only the part after $HOME, as written in the file. The single
        # quotes are deliberate: the file holds the literal text $HOME.
        # shellcheck disable=SC2016
        case $value in
            '$HOME/'*) rest=${value#'$HOME/'} ;;
            "$HOME"/*) rest=${value#"$HOME"/} ;;
            *) continue ;;
        esac
        while :; do
            case $rest in
                */) rest=${rest%/} ;;
                *) break ;;
            esac
        done
        case /$rest/ in
            *[\\\`\$\"]* | */../* | */./*) continue ;;
            //) continue ;;
        esac
        pictures=$HOME/$rest
    done <"$userdirs"
fi
directory=$pictures/Screenshots
# Existing folders keep their permissions: a missing parent is created with normal
<<<<<<< HEAD
# ones and only the final folder is private. Called as a condition, where set -e
# does not apply, so every step returns its own failure.
new_file() {
    if [ ! -d "$directory" ]; then
        [ -d "$pictures" ] || (umask 022 && mkdir -p -- "$pictures") || return 1
        mkdir -m 0700 -- "$directory" || [ -d "$directory" ] || return 1
    fi
    file=$(mktemp "$directory/swayshell-$(date +%Y%m%d-%H%M%S)-XXXXXX.png")
}
# Writes the selected area, or the whole screen, to $1; an empty image is a failure.
capture() {
    if [ -n "$geometry" ]; then
        grim -g "$geometry" "$1" || return 1
    else
        grim "$1" || return 1
    fi
    [ -s "$1" ]
}
# Nothing could be saved: Print still copies the image, through a private temporary
# file that the EXIT trap removes.
give_up() {
    if [ -n "$file" ]; then rm -f -- "$file"; fi
    file=
    key=screenshot.failed
    if [ "$copy" = true ]; then
        { [ -d "$runtime" ] && [ -w "$runtime" ]; } || runtime=/tmp
        file=$(mktemp "$runtime/swayshell-clip-XXXXXX") &&
            capture "$file" &&
            wl-copy --type image/png <"$file" &&
            key=screenshot.copied_not_saved
    fi
    announce "$key"
    offer_notifier "$file"
    exit 1
}
file=
=======
# ones and only the final folder is private.
if [ ! -d "$directory" ]; then
    [ -d "$pictures" ] || (umask 022 && mkdir -p -- "$pictures")
    mkdir -m 0700 -- "$directory" || [ -d "$directory" ]
fi
file=$(mktemp -- "$directory/swayshell-$(date +%Y%m%d-%H%M%S)-XXXXXX.png")
>>>>>>> origin/release/v0.1.142
saved=false
trap 'if [ "$saved" = false ] && [ -n "$file" ]; then rm -f -- "$file"; fi' EXIT
trap 'exit 1' HUP INT TERM
<<<<<<< HEAD
new_file || give_up
capture "$file" || give_up
=======
if [ -n "$geometry" ]; then
    grim -g "$geometry" -- "$file"
else
    grim -- "$file"
fi
>>>>>>> origin/release/v0.1.142
saved=true
# The file stays even if the clipboard fails; "copied" is only announced when it worked.
key=screenshot.saved
status=0
if [ "$copy" = true ]; then
    if wl-copy --type image/png <"$file"; then
        key=screenshot.copied
    else
        key=screenshot.copy_failed
        status=1
    fi
fi
if command -v notify-send >/dev/null 2>&1; then
    title=$(message "$key")
    # notify-send interprets backslash escapes (\n, \\) in the body; double each
    # backslash so a path that contains one is shown as written.
    bs=\\
    body=
    rest=$file
    while :; do
        case $rest in
            *"$bs"*) body=$body${rest%%"$bs"*}$bs$bs; rest=${rest#*"$bs"} ;;
            *) body=$body$rest; break ;;
        esac
    done
    notify-send -- "$title" "$body" || :
fi
if [ "$packages" = ' libnotify' ]; then offer_packages; fi
exit "$status"
