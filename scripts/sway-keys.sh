#!/bin/sh
# Screenshot and MPRIS actions used by the base Sway bindings.
set -eu
umask 077

case ${1:-} in
    play) method=PlayPause ;;
    pause) method=Pause ;;
    next) method=Next ;;
    previous) method=Previous ;;
    full|region) method= ;;
    *) exit 2 ;;
esac

if [ -n "$method" ]; then
    command -v busctl >/dev/null 2>&1 || exit 0
    # Use the first registered player; service names are passed as one argument.
    busctl --user --no-pager --no-legend list 2>/dev/null |
        while read -r name rest; do
            case $name in
                org.mpris.MediaPlayer2.*)
                    busctl --user call "$name" /org/mpris/MediaPlayer2 \
                        org.mpris.MediaPlayer2.Player "$method" >/dev/null 2>&1 || :
                    break ;;
            esac
        done
    exit 0
fi

command -v grim >/dev/null 2>&1 || exit 0
geometry=
if [ "$1" = region ]; then
    command -v slurp >/dev/null 2>&1 || exit 0
    geometry=$(slurp) || exit 0
    [ -n "$geometry" ] || exit 0
fi

directory=$HOME/Pictures/Screenshots
mkdir -p -- "$directory"
file=$(mktemp "$directory/swayshell-$(date +%Y%m%d-%H%M%S)-XXXXXX.png")
saved=false
trap 'if [ "$saved" = false ]; then rm -f -- "$file"; fi' EXIT
trap 'exit 1' HUP INT TERM
if [ -n "$geometry" ]; then
    grim -g "$geometry" "$file"
else
    grim "$file"
fi
saved=true
if command -v notify-send >/dev/null 2>&1; then
    notify-send -- 'Captura guardada' "$file" || :
fi
