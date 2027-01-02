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

# Same rule as display_name in cleanup.py: whatever is not printable, or is of the
# format category (Cf: U+202E, U+200B...), becomes U+FFFD. That covers the control
# characters, the C1 ones, U+2028/2029 and undecodable bytes; nothing is cut.
# The result never holds a newline. Without python3 every byte outside printable
# ASCII is replaced, which is stricter.
printable_text() {
    python3 -I -B -c '
import sys
import unicodedata
sys.stdout.buffer.write("".join(
    char if char.isprintable() and unicodedata.category(char) != "Cf" else "\ufffd" for char in sys.argv[1]
).encode("utf-8"))
' "$1" 2>/dev/null && return
    local LC_ALL=C text=$1
    printf '%s' "${text//[^ -~]/�}"
}

# Usage: notify SPANISH_BODY ENGLISH_BODY
# The caller passes the text that comes from outside (file name, log path) already
# through printable_text; the translated text of the program is never altered.
notify() {
    local body
    command -v notify-send >/dev/null || return 0
    case $(notification_language) in
        en) body=$2 ;;
        *) body=$1 ;;
    esac
    # The notification server shows plain text (bodyMarkupSupported: false), so
    # there is no HTML escaping. The file name is untrusted: the callers clean it
    # with printable_text, the rule of display_name in cleanup.py.
    # notify-send does interpret backslash escapes in the body (\n, \\), so each
    # backslash is doubled: the user sees it once.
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
    notify 'Selecciona un archivo .exe o .msi que exista.' 'Select an existing .exe or .msi file.'
    exit 2
fi
case $file in
    *.[mM][sS][iI]) args=(msiexec /i "$file") ;;
    *.[eE][xX][eE]) args=("$file") ;;
    *) notify 'Selecciona un archivo .exe o .msi que exista.' 'Select an existing .exe or .msi file.'; exit 2 ;;
esac

previous_umask=$(umask)
umask 077
if ! make_log "$file"; then
    notify 'No se pudo crear el registro de ejecución.' 'Could not create the launch log.'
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
        log_text=$(printable_text "$log")
        notify "Falta umu-run. Registro: $log_text" "umu-run is missing. Log: $log_text"
        exit 127
    fi
fi

# The first launch builds the environment and shows no window for minutes.
first_launch=0
if [[ ! -e $WINEPREFIX/system.reg ]]; then
    first_launch=1
    notify 'Preparando el entorno de Windows por primera vez; puede tardar varios minutos.' \
        'Setting up the Windows environment for the first time; it can take several minutes.'
fi

# A failure within this time means that the program did not open; a later one,
# that it ran and then ended with an error. On the first launch the time includes
# the preparation, so a later failure does not tell which of the two happened.
early_failure_seconds=30
started=$SECONDS
(cd -- "${file%/*}/" && "$umu" "${args[@]}") >&"$log_fd" 2>&1
result=$?
elapsed=$((SECONDS - started))
if ((result != 0)); then
    file_text=$(printable_text "$file")
    log_text=$(printable_text "$log")
    if ((elapsed < early_failure_seconds)); then
        notify "No se pudo abrir $file_text (código $result). Registro: $log_text" \
            "Could not open $file_text (exit $result). Log: $log_text"
    elif ((first_launch)); then
        notify "La preparación del entorno de Windows o $file_text terminó con código $result. Registro: $log_text" \
            "The Windows environment setup or $file_text ended with exit $result. Log: $log_text"
    else
        notify "$file_text terminó con código $result. Registro: $log_text" \
            "$file_text ended with exit $result. Log: $log_text"
    fi
fi
exit "$result"
