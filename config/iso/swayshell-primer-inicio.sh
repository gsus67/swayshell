# shellcheck shell=sh
# swayshell: primer inicio de sesión tras instalar desde la ISO (se instala en /etc/profile.d).
# Se ejecuta con «.» dentro de la shell de login de cada usuario: no debe terminar la sesión
# ni dejar variables ni funciones. Está escrito en sh estándar.
#
# Solo actúa si se cumple todo lo siguiente: terminal interactiva en tty1 (XDG_VTNR=1, que fija la
# sesión de login), sin sesión gráfica, sin ser root, sin la marca de instalación completada que
# escribe install.sh al terminar (una copia en swayshell-src sin esa marca es una instalación fallida o
# a medias y se vuelve a ofrecer; una copia Git o un enlace no se tocan), sin respuesta negativa
# anterior y con el tarball del repositorio y su SHA256SUMS en /usr/share/swayshell (los deja el
# kickstart de la ISO). Comprobar si existen esos archivos o la terminal en la que se está no es un
# sondeo de capacidades. Se corre en cada inicio de sesión: la función se ejecuta en un subshell de la
# shell de login (para no dejar variables ni cambiar el umask de la sesión; es la propia shell, no un
# programa). Primero van las comprobaciones que no ejecutan ningún programa externo (órdenes internas de la
# shell y variables) y solo si todas piden ofrecer la instalación se ejecuta el único programa externo,
# «id -u»; así, una sesión que no es de tty1, o una vez instalado, no ejecuta ninguno.
# No descarga nada: bootstrap.sh --from-file comprueba el SHA-256 y ejecuta install.sh como el usuario.

swayshell_primer_inicio() (
    umask 077
    directory=/usr/share/swayshell
    [ -t 0 ] && [ -t 1 ] || return 0
    [ "${XDG_VTNR:-}" = 1 ] || return 0
    [ -z "${WAYLAND_DISPLAY:-}" ] && [ -z "${DISPLAY:-}" ] || return 0
    case ${HOME:-} in /?*) ;; *) return 0 ;; esac
    [ -d "$HOME" ] || return 0
    # The copy of the sources is not proof of an installation: the bootstrap publishes it before it runs
    # install.sh, so a failed or interrupted installation leaves it behind. Only the mark that install.sh
    # writes as its last step counts as done. Two copies are left alone because the bootstrap refuses
    # them (it never replaces a Git checkout or follows a link): they are the user's own.
    source=$HOME/.local/share/swayshell-src
    [ ! -L "$source" ] && [ ! -e "$source/.git" ] && [ ! -L "$source/.git" ] || return 0
    # A fixed path, the same one install.sh writes the mark to: this file runs from /etc/profile.d, before the
    # user's own startup files could set XDG_STATE_HOME, so that variable cannot be trusted to agree.
    state=$HOME/.local/state
    [ ! -e "$state/swayshell/instalacion-completa" ] || return 0
    declined=$state/swayshell/primer-inicio-omitido
    [ ! -e "$declined" ] || return 0
    set -- "$directory"/swayshell-*.tar.gz
    [ "$#" -eq 1 ] && [ -f "$1" ] && [ ! -L "$1" ] || return 0
    tarball=$1
    sums=$directory/SHA256SUMS
    bootstrap=$directory/bootstrap.sh
    [ -f "$sums" ] && [ ! -L "$sums" ] && [ -f "$bootstrap" ] && [ ! -L "$bootstrap" ] || return 0
    # Lo único que ejecuta un programa externo, y solo cuando todo lo demás ya pide ofrecer la instalación.
    [ "$(id -u)" -ne 0 ] || return 0

    case ${LC_ALL:-${LC_MESSAGES:-${LANG:-es}}} in
        en|en_*|en-*|en.*|en@*) english=1 ;;
        *) english=0 ;;
    esac
    if [ "$english" -eq 1 ]; then
        later="To install it later, run: bash $bootstrap --from-file $tarball --sums $sums"
    else
        later="Para instalarlo más tarde, ejecuta: bash $bootstrap --from-file $tarball --sums $sums"
    fi
    # A clear refusal is final (it is recorded); an answer that is not understood is asked again, at most
    # three times; no answer (the terminal closed or Ctrl-D) or three misses record nothing, say why nothing
    # was installed and show the command: neither is a yes or a refusal, so it is offered at the next login.
    mistakes=0
    while :; do
        if [ "$english" -eq 1 ]; then
            printf '%s' 'swayshell is on this system but not yet installed for your user. Install it now? [Y/n] '
        else
            printf '%s' 'swayshell está en este sistema, pero aún no está instalado para tu usuario. ¿Instalarlo ahora? [S/n] '
        fi
        answer=x
        if ! read -r answer; then
            printf '\n'
            if [ "$english" -eq 1 ]; then
                printf '%s\n' "Nothing was installed (no answer). It will be offered again at your next login. $later"
            else
                printf '%s\n' "No se instaló nada (sin respuesta). Se volverá a ofrecer en tu próximo inicio de sesión. $later"
            fi
            return 0
        fi
        # Written without a case-folding tool (no external program runs here); «SÍ» is spelled out because a
        # bracket pattern is not safe for a multibyte letter in every shell.
        case $answer in
            ''|[sS]|[sS][iI]|sí|Sí|sÍ|SÍ|[yY]|[yY][eE][sS]) break ;;
            [nN]|[nN][oO])
                # A clear refusal is final: it is not asked again on every login.
                if mkdir -p -- "${declined%/*}" && : > "$declined"; then :; fi
                if [ "$english" -eq 1 ]; then
                    printf '%s\n' "Understood. $later"
                else
                    printf '%s\n' "Entendido. $later"
                fi
                return 0 ;;
        esac
        mistakes=$((mistakes + 1))
        if [ "$mistakes" -ge 3 ]; then
            if [ "$english" -eq 1 ]; then
                printf '%s\n' "Answer not recognised: nothing was installed. It will be offered again at your next login. $later"
            else
                printf '%s\n' "Respuesta no reconocida: no se instaló nada. Se volverá a ofrecer en tu próximo inicio de sesión. $later"
            fi
            return 0
        fi
        if [ "$english" -eq 1 ]; then
            printf '%s\n' 'Answer not recognised: reply y (yes) or n (no).'
        else
            printf '%s\n' 'Respuesta no reconocida: responde s (sí) o n (no).'
        fi
    done
    # An empty SWAYSHELL_RELEASE keeps a stray value from the environment out of the local flow.
    if SWAYSHELL_RELEASE='' /usr/bin/bash "$bootstrap" --from-file "$tarball" --sums "$sums"; then
        return 0
    fi
    if [ "$english" -eq 1 ]; then
        printf '%s\n' 'The installation did not finish. It will be offered again at your next login.'
    else
        printf '%s\n' 'La instalación no terminó. Se volverá a ofrecer en tu próximo inicio de sesión.'
    fi
    return 0
)

swayshell_primer_inicio
unset -f swayshell_primer_inicio
