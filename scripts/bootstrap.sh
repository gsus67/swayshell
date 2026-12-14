#!/usr/bin/env bash
set -euo pipefail
umask 077

origin=https://github.com/gsus67/swayshell.git

say() {
    case ${LC_ALL:-${LC_MESSAGES:-${LANG:-es}}} in
        en|en[_-]*|en.*) printf '%s' "$2" ;;
        *) printf '%s' "$1" ;;
    esac
}

fail() {
    say "$@" >&2
    printf '\n' >&2
    exit 1
}

isolated_git() {
    env -i PATH="$PATH" HOME="$HOME" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
        GIT_ATTR_NOSYSTEM=1 GIT_OPTIONAL_LOCKS=0 GIT_NO_REPLACE_OBJECTS=1 GIT_TERMINAL_PROMPT=0 \
        "$git_bin" -c core.hooksPath=/dev/null -c core.attributesFile=/dev/null \
        -c core.excludesFile=/dev/null -c protocol.allow=never -c protocol.https.allow=always \
        -c http.sslVerify=true -c http.followRedirects=false "$@"
}

source_git() {
    isolated_git -C "$source" --git-dir="$source/.git" --work-tree="$source" "$@"
}

# Keep in sync with install.sh. Bootstrap can run from stdin before checkout.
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

install_git() {
    local sudo_bin answer repo channel key
    if ! type -P dnf >/dev/null || ! sudo_bin=$(type -P sudo); then
        fail 'Falta Git. Instálalo desde los repositorios oficiales de tu sistema y vuelve a ejecutar el bootstrap.' \
            'Git is missing. Install it from your systemʼs official repositories and run the bootstrap again.'
    fi
    key=$(fedora_gpg_key) || fail \
        'No se encontró la clave de firma de los paquetes de Fedora. Comprueba el paquete fedora-gpg-keys.' \
        'The Fedora package signature key was not found. Check the fedora-gpg-keys package.'
    [[ $sudo_bin = /* ]] || sudo_bin=$PWD/$sudo_bin
    local -a command=("$sudo_bin" /usr/bin/dnf --no-plugins --repo=fedora --repo=updates
        '--exclude=kernel,kernel-*' --setopt=install_weak_deps=False -y)
    for repo in fedora updates; do
        case $repo in
            fedora) channel="fedora-\$releasever" ;;
            updates) channel="updates-released-f\$releasever" ;;
        esac
        command+=("--setopt=$repo.baseurl=" "--setopt=$repo.mirrorlist="
            "--setopt=$repo.metalink=https://mirrors.fedoraproject.org/metalink?repo=$channel&arch=\$basearch"
            "--setopt=$repo.sslverify=True" "--setopt=$repo.pkg_gpgcheck=True"
            "--setopt=$repo.gpgkey=file://$key")
    done
    command+=(install git)
    say $'Falta Git. Comando de instalación:\n' $'Git is missing. Package installation command:\n' >&2
    printf '%q ' "${command[@]}" >&2
    printf '\n' >&2
    if $dry_run; then return; fi
    if ! $yes; then
        say '¿Instalar Git desde los repositorios oficiales? [S/n] ' \
            'Install Git from the official repositories? [Y/n] ' >&2
        if [[ -t 0 ]]; then
            IFS= read -r answer || answer=n
        else
            { IFS= read -r answer </dev/tty; } 2>/dev/null || answer=n
        fi
        answer=${answer#"${answer%%[![:space:]]*}"}
        answer=${answer%"${answer##*[![:space:]]}"}
        case $answer in
            ''|[sS]|[sS][iI]|sí|Sí|sÍ|SÍ|[yY]|[yY][eE][sS]) ;;
            *) fail 'Se necesita Git para descargar swayshell.' 'Git is required to download swayshell.' ;;
        esac
    fi
    if [[ -S ${SWAYSOCK:-} ]] && type -P foot >/dev/null && type -P swaymsg >/dev/null &&
        swaymsg -q 'for_window [app_id="^swayshell-maintenance$"] floating enable'; then
        foot -T "$(say 'Instalar · Git' 'Install · Git')" -o locked-title=yes -a swayshell-maintenance -- "${command[@]}"
    elif [[ -t 0 ]]; then
        "${command[@]}"
    elif ( : </dev/tty ) 2>/dev/null; then
        "${command[@]}" </dev/tty
    else
        fail 'La instalación de paquetes requiere una terminal interactiva o una sesión de Sway con foot.' \
            'Package installation requires an interactive terminal or a Sway session with foot.'
    fi
    git_bin=$(type -P git) || fail 'Git sigue sin estar disponible.' 'Git is still unavailable.'
}

check_source() {
    local config=$source/.git/config key keys actual_origin status tracked
    [[ ! -L $source && -d $source/.git && ! -L $source/.git && -f $config && ! -L $config &&
        ! -e $source/.git/commondir && ! -L $source/.git/commondir &&
        ! -e $source/.git/info/grafts && ! -L $source/.git/info/grafts ]] ||
        fail 'La ruta de descarga existe y no es una copia Git compatible.' \
            'The download path exists and is not a supported Git checkout.'
    keys=$(isolated_git config --file "$config" --no-includes --name-only --list 2>/dev/null) ||
        fail 'No se pudo leer la configuración local de Git.' 'Could not read the local Git configuration.'
    while IFS= read -r key; do
        case $key in
            ''|core.repositoryformatversion|core.filemode|core.bare|core.logallrefupdates|core.ignorecase|\
            remote.origin.url|remote.origin.fetch|branch.main.remote|branch.main.merge) ;;
            *) fail 'La copia tiene una configuración local de Git que el bootstrap no admite.' \
                'The checkout has local Git settings that the bootstrap does not support.' ;;
        esac
    done <<< "$keys"
    actual_origin=$(isolated_git config --file "$config" --no-includes --get-all remote.origin.url 2>/dev/null && printf '.') ||
        fail 'La copia no tiene un origin válido.' 'The checkout does not have a valid origin.'
    [[ $actual_origin == "$origin"$'\n.' ]] || fail "El origin debe ser exactamente $origin." \
        "The origin must be exactly $origin."
    [[ $(source_git symbolic-ref -q HEAD) == refs/heads/main ]] ||
        fail 'La copia debe tener activa la rama main.' 'The checkout must be on the main branch.'
    tracked=$(source_git ls-files -v) || fail 'No se pudo comprobar el índice de la copia.' \
        'Could not inspect the checkoutʼs index.'
    if [[ $tracked =~ (^|$'\n')([[:lower:]]|S)\  ]]; then
        fail 'La copia tiene archivos locales que Git omite al comprobar cambios.' \
            'The checkout has local files that Git skips when checking for changes.'
    fi
    status=$(source_git status --porcelain=v1 --untracked-files=all --ignore-submodules=none) ||
        fail 'No se pudo comprobar el estado de la copia.' 'Could not inspect the checkoutʼs status.'
    [[ -z $status ]] || fail 'La copia tiene cambios locales. Revísalos antes de volver a ejecutar el bootstrap.' \
        'The checkout has local changes. Review them before running the bootstrap again.'
}

main() {
    local yes=false dry_run=false source git_bin argument updating=false
    for argument in "$@"; do
        case $argument in
            --yes) yes=true ;;
            --dry-run) dry_run=true ;;
            *) fail 'Uso: bootstrap.sh [--yes] [--dry-run]' 'Usage: bootstrap.sh [--yes] [--dry-run]' ;;
        esac
    done
    (( EUID != 0 )) || fail 'Ejecuta el bootstrap con tu usuario.' 'Run the bootstrap as your own user.'
    [[ $HOME == /* ]] || fail 'HOME debe ser una ruta absoluta.' 'HOME must be an absolute path.'
    source=$HOME/.local/share/swayshell-src
    if [[ -e $source || -L $source ]]; then updating=true; fi
    if ! git_bin=$(type -P git); then
        install_git
    fi
    if [[ -n $git_bin && $git_bin != /* ]]; then git_bin=$PWD/$git_bin; fi
    if $updating; then
        if [[ -n $git_bin ]]; then
            check_source
        else
            say $'Se verificaría la copia existente después de instalar Git.\n' \
                $'The existing checkout would be verified after installing Git.\n'
        fi
    fi
    if $dry_run; then
        say "Se prepararía $source desde $origin y se ejecutaría scripts/install.sh." \
            "The bootstrap would prepare $source from $origin and run scripts/install.sh."
        printf '\n'
        return
    fi
    if $updating; then
        source_git fetch --no-tags --no-recurse-submodules "$origin" refs/heads/main
        source_git merge-base --is-ancestor HEAD FETCH_HEAD ||
            fail 'La rama local no se puede actualizar por avance rápido al origin.' \
                'The local branch cannot be fast-forwarded to origin.'
        source_git merge --ff-only --no-overwrite-ignore FETCH_HEAD
    else
        mkdir -p -- "${source%/*}"
        isolated_git clone --template= --branch main --single-branch -- "$origin" "$source"
    fi
    if [[ ! -t 0 ]] && ( : </dev/tty ) 2>/dev/null; then
        exec bash "$source/scripts/install.sh" "$@" </dev/tty
    fi
    exec bash "$source/scripts/install.sh" "$@"
}

main "$@"
