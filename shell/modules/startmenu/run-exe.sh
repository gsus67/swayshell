#!/usr/bin/bash
# swayshell run-exe launcher

# Same choice as scripts/sway-keys.sh: the configured language, else the installer's rule for the system language.
notification_language() {
    python3 -I -B -c '
import sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).resolve().parents[3] / "lib"))
from swayshell.config import configured_language
print(configured_language())
' "$0" 2>/dev/null && return
    case ${LC_ALL:-${LC_MESSAGES:-${LANG:-es}}} in
        en|en[_-]*|en.*|en@*) printf 'en\n' ;;
        *) printf 'es\n' ;;
    esac
}

# Usage: notify_failure SPANISH_BODY ENGLISH_BODY
notify_failure() {
    local body
    command -v notify-send >/dev/null || return 0
    case $(notification_language) in
        en) body=$2 ;;
        *) body=$1 ;;
    esac
    # The notification server shows plain text (bodyMarkupSupported: false), so
    # there is no HTML escaping. The file name is untrusted: control characters
    # (a newline, an escape) become U+FFFD, as display_name does in cleanup.py.
    # notify-send does interpret backslash escapes in the body (\n, \\), so each
    # backslash is doubled: the user sees it once.
    body=${body//[[:cntrl:]]/�}
    body=${body//\\/\\\\}
    notify-send -- 'swayshell · Proton' "$body" || :
}

make_log() {
    local LC_ALL=C
    local file=$1 marker='swayshell exe log'
    local directory=${XDG_CACHE_HOME:-$HOME/.cache}/swayshell-exe
    local slug stamp latest candidate first target index count=1
    local -a logs
    mkdir -p -- "$directory" && [[ ! -L $directory && -O $directory ]] || return 1
    chmod 700 -- "$directory" || return 1
    exec {log_lock}<"$directory" || return 1
    flock -x "$log_lock" || return 1

    slug=${file##*/}
    slug=${slug//[^a-zA-Z0-9._-]/_}
    stamp=$(date -u +%Y%m%dT%H%M%S%NZ) || return 1
    log=$(mktemp -- "$directory/launch-$stamp-${slug:0:64}-$$-XXXXXXXX.log") || return 1
    exec {log_fd}>>"$log" || return 1
    printf '%s\n' "$marker" >&"$log_fd" || return 1

    latest=$directory/latest.log
    if [[ -L $latest ]]; then
        target=$(readlink -- "$latest") || return 1
        if [[ $target == launch-*.log && $target != */* ]]; then
            ln -sfnT -- "${log##*/}" "$latest" || return 1
        fi
    elif [[ ! -e $latest ]]; then
        ln -sT -- "${log##*/}" "$latest" || return 1
    fi

    logs=("$directory"/launch-*.log)
    for ((index=${#logs[@]} - 1; index >= 0; index--)); do
        candidate=${logs[index]}
        if [[ $candidate != "$log" && -f $candidate && ! -L $candidate ]] &&
            IFS= read -r first < "$candidate" && [[ $first == "$marker" ]]; then
            count=$((count + 1))
            if ((count > 30)); then
                rm -- "$candidate" || return 1
            fi
        fi
    done
}

if (($# != 1)) || [[ $1 != /* ]] ||
    ! IFS= read -r -d '' file < <(realpath -ze -- "$1") ||
    ! IFS= read -r -d '' lexical < <(realpath -zms -- "$1") || [[ $file != "$lexical" || ! -f $file ]]; then
    notify_failure 'Selecciona un archivo .exe o .msi que exista.' 'Select an existing .exe or .msi file.'
    exit 2
fi
case $file in
    *.[mM][sS][iI]) args=(msiexec /i "$file") ;;
    *.[eE][xX][eE]) args=("$file") ;;
    *) notify_failure 'Selecciona un archivo .exe o .msi que exista.' 'Select an existing .exe or .msi file.'; exit 2 ;;
esac

previous_umask=$(umask)
umask 077
if ! make_log "$file"; then
    notify_failure 'No se pudo crear el registro de ejecución.' 'Could not create the launch log.'
    exit 1
fi
exec {log_lock}<&-
umask "$previous_umask"

export WINEPREFIX=${WINEPREFIX:-$HOME/.local/share/umu/default}
export GAMEID=${GAMEID:-umu-default}
export PROTONPATH=${PROTONPATH:-GE-Proton}

umu='umu-run'
if ! command -v "$umu" >/dev/null; then
    umu=/usr/local/bin/umu-run
    if [[ ! -f $umu || ! -x $umu ]]; then
        printf '%s\n' 'umu-run is missing.' >&"$log_fd"
        notify_failure "Falta umu-run. Registro: $log" "umu-run is missing. Log: $log"
        exit 127
    fi
fi

(cd -- "${file%/*}/" && "$umu" "${args[@]}") >&"$log_fd" 2>&1
result=$?
if ((result != 0)); then
    notify_failure "No se pudo abrir $file (código $result). Registro: $log" \
        "Could not open $file (exit $result). Log: $log"
fi
exit "$result"
