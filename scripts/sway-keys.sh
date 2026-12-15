#!/bin/sh
# Screenshot and MPRIS actions used by the base Sway bindings.
set -eu
umask 077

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
    # Full screen straight to the clipboard; nothing is written to disk.
    command -v wl-copy >/dev/null 2>&1 || exit 0
    grim - | wl-copy --type image/png
    exit
fi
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
    language=${LC_MESSAGES:-${LANG:-en}}
    language=$(python3 -I -B -c '
import sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).resolve().parents[1] / "lib"))
from swayshell.config import configured_language
print(configured_language(fallback="es" if sys.argv[2].startswith("es") else "en"))
' "$0" "$language" 2>/dev/null) || language=${LC_MESSAGES:-${LANG:-en}}
    case $language in
        es*) title='Captura guardada' ;;
        *) title='Screenshot saved' ;;
    esac
    notify-send -- "$title" "$file" || :
fi
