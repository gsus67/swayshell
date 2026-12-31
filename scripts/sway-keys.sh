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

command -v grim >/dev/null 2>&1 || exit 0
if [ "$1" = clip ]; then
    # Full screen to the clipboard through a private temporary file, never the
    # screenshots folder. Without pipefail a pipeline hides grim's status, so each
    # step is checked on its own and wl-copy never receives empty data.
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
fi
geometry=
if [ "$1" = region ]; then
    command -v slurp >/dev/null 2>&1 || exit 0
    geometry=$(slurp) || exit 0
    [ -n "$geometry" ] || exit 0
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
# ones and only the final folder is private.
if [ ! -d "$directory" ]; then
    [ -d "$pictures" ] || (umask 022 && mkdir -p -- "$pictures")
    mkdir -m 0700 -- "$directory" || [ -d "$directory" ]
fi
file=$(mktemp -- "$directory/swayshell-$(date +%Y%m%d-%H%M%S)-XXXXXX.png")
saved=false
trap 'if [ "$saved" = false ]; then rm -f -- "$file"; fi' EXIT
trap 'exit 1' HUP INT TERM
if [ -n "$geometry" ]; then
    grim -g "$geometry" -- "$file"
else
    grim -- "$file"
fi
saved=true
if command -v notify-send >/dev/null 2>&1; then
    # The configured language, else the installer's rule for the system language (scripts/install.sh).
    language=$(python3 -I -B -c '
import sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).resolve().parents[1] / "lib"))
from swayshell.config import configured_language
print(configured_language())
' "$0" 2>/dev/null) || case ${LC_ALL:-${LC_MESSAGES:-${LANG:-es}}} in
        en|en[_-]*|en.*|en@*) language=en ;;
        *) language=es ;;
    esac
    case $language in
        en) title='Screenshot saved' ;;
        *) title='Captura guardada' ;;
    esac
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
