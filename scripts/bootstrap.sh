#!/usr/bin/env bash
# say SPANISH ENGLISH prints one of them: the first of LC_ALL, LC_MESSAGES and LANG that has a value picks it.
say() {
    case ${LC_ALL:-${LC_MESSAGES:-${LANG:-es}}} in
        en|en[_-]*|en.*|en@*) printf '%s' "$2" ;;
        *) printf '%s' "$1" ;;
    esac
}

if (( EUID == 0 )); then
    say $'Ejecuta el bootstrap con tu usuario.\n' $'Run the bootstrap as your own user.\n' >&2
    exit 1
fi

set -euo pipefail
umask 077

origin=https://github.com/gsus67/swayshell.git
git_launcher=() # Prefijo de Git: solo merge_source lo usa; nunca llega del entorno.

fail() {
    say "$@" >&2
    printf '\n' >&2
    exit 1
}

isolated_git() {
    env -i PATH="$PATH" HOME="$HOME" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
        GIT_ATTR_NOSYSTEM=1 GIT_OPTIONAL_LOCKS=0 GIT_NO_REPLACE_OBJECTS=1 GIT_TERMINAL_PROMPT=0 \
        ${git_launcher[@]+"${git_launcher[@]}"} "$git_bin" -c core.filemode=true -c core.autocrlf=false -c core.eol=lf -c core.ignorecase=false \
        -c core.symlinks=true -c core.hooksPath=/dev/null -c core.fsmonitor=false \
        -c core.attributesFile=/dev/null -c core.excludesFile=/dev/null \
        -c protocol.allow=never -c protocol.https.allow=always \
        -c http.sslVerify=true -c http.followRedirects=false "$@"
}

source_git() {
    isolated_git -C "$source" --git-dir="$source/.git" --work-tree="$source" "$@"
}

# Ctrl+C y el cierre de la terminal llegan a todo el grupo de primer plano, y un Git cortado a mitad de
# la fusión deja la copia a medias: corre en su propia sesión y la señal se atiende cuando termina.
merge_source() {
    local pending='' status=0
    local -a git_launcher=(setsid --wait)
    trap 'pending=INT' INT
    trap 'pending=TERM' TERM
    trap 'pending=HUP' HUP
    source_git merge --ff-only --no-overwrite-ignore "$1" || status=$?
    trap - INT TERM HUP
    [[ -z $pending ]] || kill -s "$pending" "$BASHPID"
    return "$status"
}

# The bootstrap itself may be read from a pipe; prompts belong to the terminal.
run_installer() (
    if [[ ! -t 0 ]] && ( : </dev/tty ) 2>/dev/null; then
        exec bash "$source/scripts/install.sh" "${installer_args[@]}" </dev/tty
    else
        exec bash "$source/scripts/install.sh" "${installer_args[@]}"
    fi
)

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

# Keep in sync with install.sh: what was typed before a question is on screen must not answer it.
discard_typed_input() {
    [[ -t 0 ]] || return 0
    local python _
    if python=$(type -P python3); then
        "$python" -I -B -c 'import sys, termios; termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)' \
            2>/dev/null && return 0
    fi
    while read -r -t 0 2>/dev/null; do
        read -r -n 1 -t 0.05 _ 2>/dev/null || break
    done
    return 0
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
        if [[ -t 0 ]]; then
            discard_typed_input
        else
            { discard_typed_input </dev/tty; } 2>/dev/null || true
        fi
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
        ! -e $source/.git/info/grafts && ! -L $source/.git/info/grafts &&
        ! -e $source/.git/info/attributes && ! -L $source/.git/info/attributes ]] ||
        fail 'La ruta de descarga existe y no es una copia Git compatible.' \
            'The download path exists and is not a supported Git checkout.'
    keys=$(isolated_git config --file "$config" --no-includes --name-only --list 2>/dev/null) ||
        fail 'No se pudo leer la configuración local de Git.' 'Could not read the local Git configuration.'
    while IFS= read -r key; do
        case $key in
            ''|core.repositoryformatversion|core.bare|core.logallrefupdates|core.precomposeunicode|\
            core.filemode|core.autocrlf|core.eol|core.ignorecase|core.symlinks|core.safecrlf|\
            core.hookspath|core.fsmonitor|extensions.objectformat|extensions.refstorage|\
            remote.origin.url|remote.origin.fetch|user.name|user.email|pull.ff|pull.rebase|\
            branch.?*.remote|branch.?*.merge|branch.?*.rebase) ;;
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

# Only trusted local tools run until the published digest (and available signature) passes.
download() {
    curl --disable --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
        --tlsv1.2 --output "$2" "$1"
}

# Same rules as `swayshellctl update`: only stable or main, and stable when nothing is set.
update_channel() {
    type -P python3 >/dev/null || fail 'Falta python3. Instálalo antes de continuar.' \
        'python3 is missing. Install it before continuing.'
    python3 -I - "${XDG_CONFIG_HOME:-}" "$HOME" <<'CHANNEL' ||
import json
from pathlib import Path
import sys

base = Path(sys.argv[1])
if not base.is_absolute():
    base = Path(sys.argv[2]) / ".config"
path = base / "swayshell/config.json"
try:
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    channel = data.get("updateChannel", "stable")
except (OSError, ValueError, AttributeError):
    raise SystemExit(1)
if channel not in ("stable", "main"):
    raise SystemExit(1)
print(channel)
CHANNEL
        fail 'La configuración de swayshell no tiene un canal válido: usa stable o main.' \
            'The swayshell configuration does not have a valid channel: use stable or main.'
}

# Both are X.Y.Z without leading zeros: compare by length, then as text.
version_greater() {
    local -a left right
    local index
    IFS=. read -r -a left <<< "$1"
    IFS=. read -r -a right <<< "$2"
    for index in 0 1 2; do
        if (( ${#left[index]} != ${#right[index]} )); then
            (( ${#left[index]} > ${#right[index]} ))
            return
        fi
        if [[ ${left[index]} != "${right[index]}" ]]; then
            [[ ${left[index]} > ${right[index]} ]]
            return
        fi
    done
    return 1
}

# Stable: the highest published vX.Y.Z; never past it, never to main. Same rule as
# `swayshellctl update` (lib/swayshell/shell_update.py): the highest tag is taken first and, if it
# does not point to a commit, it stops with an error; neither one settles for an older release than
# the one published.
update_stable() {
    local tags ref tag release='' target status release_ref=refs/swayshell/release
    tags=$(source_git ls-remote --tags --refs "$origin" 'refs/tags/v*') ||
        fail 'No se pudieron consultar los releases publicados.' 'Could not query the published releases.'
    while IFS=$'\t' read -r _ ref; do
        tag=${ref#refs/tags/}
        [[ $tag =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || continue
        if [[ -z $release ]] || version_greater "${tag#v}" "${release#v}"; then release=$tag; fi
    done <<< "$tags"
    [[ -n $release ]] || fail 'No hay tags estables vX.Y.Z publicados. No se ha actualizado.' \
        'No stable vX.Y.Z tags are published. Nothing was updated.'
    # A private ref, forced: a release rewritten upstream is replaced, the next fetch knows what is
    # already here, and a tag of the same name in the checkout is never overwritten.
    source_git fetch --no-tags --no-recurse-submodules "$origin" "+refs/tags/$release:$release_ref" ||
        fail "No se pudo traer el release $release." "Could not fetch the $release release."
    target=$(source_git rev-parse --verify --quiet "$release_ref^{commit}") ||
        fail "El tag $release no es un commit." "The $release tag is not a commit."
    # 0: fast-forward; 1: not an ancestor (go on to tell ahead from diverged); 128: a fatal Git error.
    status=0
    source_git merge-base --is-ancestor HEAD "$target" || status=$?
    if (( status == 0 )); then
        merge_source "$target"
        return
    fi
    (( status == 1 )) || fail 'Git falló al comparar la copia con el último release.' \
        'Git failed while comparing the checkout with the latest release.'
    if [[ $(source_git rev-parse --is-shallow-repository) == true ]]; then
        # A shallow copy hides its own history, so it cannot tell "ahead" from "diverged". Complete it from
        # main and the release: that reaches HEAD only if HEAD is part of the published history. After a
        # rewritten main, HEAD stays shallow, the walk below finds nothing and it fails as diverged.
        # No cheaper check exists: the server cannot see what the copy hides, so a shallow copy that is
        # not a plain fast-forward needs this history (the release ref above avoids sending it twice).
        source_git fetch --unshallow --no-tags --no-recurse-submodules "$origin" \
            refs/heads/main "+refs/tags/$release:$release_ref" ||
            fail 'No se pudo traer la historia publicada para comparar la copia.' \
                'Could not fetch the published history to compare the checkout.'
    fi
    # 0: ahead; 1: not an ancestor; 128: Git's status for any fatal error. In a complete copy that is a
    # real failure (such as a damaged object), not a divergence; only a copy that is still shallow
    # (main was rewritten) lacks the history for the walk.
    status=0
    source_git merge-base --is-ancestor "$target" HEAD || status=$?
    if (( status == 0 )); then
        say $'Ya estás por delante del último release estable; la copia no cambia. Para seguir el desarrollo, usa updateChannel main.\n' \
            $'You are already ahead of the latest stable release; the checkout is unchanged. To follow development, use updateChannel main.\n' >&2
    elif (( status == 128 )) && [[ $(source_git rev-parse --is-shallow-repository) != true ]]; then
        fail 'Git falló al comparar la copia con el último release.' \
            'Git failed while comparing the checkout with the latest release.'
    else
        fail 'La rama local no se puede actualizar por avance rápido al último release.' \
            'The local branch cannot be fast-forwarded to the latest release.'
    fi
}

# The main channel: fast-forward to main of the origin.
update_main() {
    local status
    source_git fetch --no-tags --no-recurse-submodules "$origin" refs/heads/main ||
        fail 'No se pudo traer main del origen.' 'Could not fetch main from the origin.'
    # 0: fast-forward; 1: not an ancestor (diverged); anything else (128 is Git's status for any fatal
    # error, such as a damaged object) is a Git failure, not a divergence.
    status=0
    source_git merge-base --is-ancestor HEAD FETCH_HEAD || status=$?
    (( status == 0 || status == 1 )) || fail 'Git falló al comparar la copia con main.' \
        'Git failed while comparing the checkout with main.'
    (( status == 0 )) || fail 'La rama local no se puede actualizar por avance rápido al origin.' \
        'The local branch cannot be fast-forwarded to origin.'
    merge_source FETCH_HEAD
}

# Downloads the release tarball and its digest list into $work, then checks the published signature
# (if any). It uses main's variables: base, archive, work, allow_unsigned and require_signature.
fetch_release() {
    download "$base/$archive" "$work/$archive"
    download "$base/SHA256SUMS" "$work/SHA256SUMS"
    # A failed transfer is distinct from an absent signature: query the status explicitly.
    local signature status verifier missing='' verified=false published=false
    for signature in minisig asc; do
        status=$(curl --disable --silent --show-error --location --proto '=https' --proto-redir '=https' \
            --tlsv1.2 --output "$work/SHA256SUMS.$signature" --write-out '%{http_code}' \
            "$base/SHA256SUMS.$signature") || exit 1
        case $status in
            404) continue ;;
            200) ;;
            *) fail 'No se pudo comprobar la firma.' 'Could not check the signature.' ;;
        esac
        published=true
        verifier=gpg
        [[ $signature != minisig ]] || verifier=minisign
        # A format without its verifier or trusted key is noted and left to the other one: one verified
        # signature is enough, but every one that can be checked must pass (set -e stops on failure).
        if ! type -P "$verifier" >/dev/null; then
            missing+=" $verifier"
            continue
        fi
        if [[ $signature == minisig ]]; then
            if [[ -z ${SWAYSHELL_MINISIGN_KEY:-} ]]; then
                missing+=' SWAYSHELL_MINISIGN_KEY'
                continue
            fi
            minisign -Vm "$work/SHA256SUMS" -x "$work/SHA256SUMS.minisig" -P "$SWAYSHELL_MINISIGN_KEY"
        else
            if [[ ${SWAYSHELL_GPG_KEYRING:-} != /* || ! -f $SWAYSHELL_GPG_KEYRING ]]; then
                missing+=' SWAYSHELL_GPG_KEYRING'
                continue
            fi
            gpg --batch --no-options --no-auto-key-retrieve --no-default-keyring --keyring "$SWAYSHELL_GPG_KEYRING" \
                --verify "$work/SHA256SUMS.asc" "$work/SHA256SUMS"
        fi
        verified=true
    done
    missing=${missing# }
    if $require_signature && ! $verified; then
        fail "Se exige una firma verificable; no hay ninguna disponible.${missing:+ Falta: $missing.}" \
            "A verifiable signature is required; none is available.${missing:+ Missing: $missing.}"
    fi
    if ! $verified; then
        if $published; then
            $allow_unsigned || fail \
                "Firma publicada: falta lo necesario para verificarla ($missing). Instala el verificador y configura su clave pública de confianza, o usa --allow-unsigned explícitamente." \
                "Published signature: what is needed to verify it is missing ($missing). Install the verifier and configure its trusted public key, or explicitly use --allow-unsigned."
            say $'Firma omitida con --allow-unsigned.\n' $'Signature skipped with --allow-unsigned.\n' >&2
        fi
        say $'SHA256SUMS del mismo origen solo detecta corrupción; no autentica el release.\n' \
            $'SHA256SUMS from the same origin only detects corruption; it does not authenticate the release.\n' >&2
    fi
}

main() {
    local yes=false dry_run=false source git_bin argument updating=false channel
    local release=${SWAYSHELL_RELEASE:-} base archive digest extra name actual
    local allow_unsigned=false require_signature=false local_files=false from_file='' sums_file='' status
    # release_only names what was asked for that only the release flow honors (a published release or a
    # local file); remote_only, what only a download honors, so a local file refuses it.
    local -a installer_args=() release_only=() remote_only=()
    [[ -z $release ]] || { release_only+=(SWAYSHELL_RELEASE); remote_only+=(SWAYSHELL_RELEASE); }
    while (( $# )); do
        argument=$1
        shift
        case $argument in
            --yes) yes=true; installer_args+=(--yes) ;;
            --dry-run) dry_run=true; installer_args+=(--dry-run) ;;
            --allow-unsigned) allow_unsigned=true; release_only+=("$argument"); remote_only+=("$argument") ;;
            --require-signature) require_signature=true; release_only+=("$argument"); remote_only+=("$argument") ;;
            --release) (( $# )) || fail 'Falta la etiqueta.' 'Missing release tag.'
                release=$1; release_only+=("$argument"); remote_only+=("$argument"); shift ;;
            --from-file) (( $# )) || fail 'Falta la ruta del tarball.' 'Missing tarball path.'
                from_file=$1; local_files=true; release_only+=("$argument"); shift ;;
            --sums) (( $# )) || fail 'Falta la ruta de SHA256SUMS.' 'Missing SHA256SUMS path.'
                sums_file=$1; local_files=true; release_only+=("$argument"); shift ;;
            *) fail 'Uso: bootstrap.sh [--release ETIQUETA | --from-file TARBALL --sums SHA256SUMS] [--yes] [--dry-run] [--require-signature] [--allow-unsigned]' \
                'Usage: bootstrap.sh [--release TAG | --from-file TARBALL --sums SHA256SUMS] [--yes] [--dry-run] [--require-signature] [--allow-unsigned]' ;;
        esac
    done
    # A local file and its digest list go together, and nothing is downloaded or signature-checked for them.
    if $local_files; then
        [[ -n $from_file && -n $sums_file ]] || fail 'Usa --from-file y --sums juntos, cada uno con una ruta.' \
            'Use --from-file and --sums together, each with a path.'
        if (( ${#remote_only[@]} )); then
            fail "Con --from-file no se descarga nada ni se comprueban firmas; no se admite: ${remote_only[*]}." \
                "With --from-file nothing is downloaded and no signature is checked; not supported: ${remote_only[*]}."
        fi
    fi
    while [[ ${HOME:-} == */ ]]; do HOME=${HOME%/}; done
    [[ -n ${HOME:-} && $HOME == /* ]] || fail 'HOME debe ser una ruta absoluta distinta de /.' 'HOME must be an absolute path other than /.'
    [[ -d $HOME ]] || fail 'HOME debe existir y ser un directorio.' 'HOME must exist and be a directory.'
    source=$HOME/.local/share/swayshell-src
    # Resolve parents even when the final destination does not yet exist.
    local parent=$HOME/.local/share suffix=
    while [[ ! -e $parent && ! -L $parent ]]; do
        [[ -n $parent && $parent != / ]] ||
            fail 'No se pudo resolver el directorio padre de HOME.' 'Could not resolve the HOME parent directory.'
        suffix=/${parent##*/}$suffix; parent=${parent%/*}
    done
    parent=$(cd -- "$parent" && pwd -P) || exit 1
    local expected_home
    expected_home=$(cd -- "$HOME" && pwd -P) || exit 1
    [[ $parent$suffix == "$expected_home" || $parent$suffix == "$expected_home"/* ]] ||
        fail 'Destino fuera de HOME.' 'Destination outside HOME.'
    [[ ! -L $source ]] || fail 'Destino enlazado no admitido.' 'Linked destination is unsupported.'
    if [[ -e $source/.git || -L $source/.git ]]; then updating=true; fi
    if $updating; then
        # Updating a checkout cannot go to a release or verify it: refuse rather than ignore the request.
        (( ! ${#release_only[@]} )) || fail \
            "$source ya contiene una copia Git, que el bootstrap solo actualiza por avance rápido según el canal, sin verificar releases ni firmas. No se admite aquí: ${release_only[*]}. Vuelve a ejecutarlo sin ello para actualizar la copia; para instalar un release, mueve antes la copia a otra ruta." \
            "$source already contains a Git checkout, which the bootstrap only updates by fast-forwarding along the channel, without verifying releases or signatures. Not supported here: ${release_only[*]}. Run it again without that to update the checkout; to install a release, move the checkout elsewhere first."
        if ! git_bin=$(type -P git); then install_git; fi
        if [[ -n $git_bin ]]; then
            [[ $git_bin == /* ]] || git_bin=$PWD/$git_bin
            check_source
        fi
        # Read it before fetching: a bad setting must not fall through to main. A dry run reads and
        # validates it too, so it names where the update would go (it reads the file; it does not query).
        channel=$(update_channel)
        if $dry_run; then
            if [[ $channel == stable ]]; then
                say "Se actualizaría la copia Git existente en $source por avance rápido hasta el release estable publicado más alto (canal stable), sin pasar a main. Una copia que ya va por delante de ese release no cambia, y una desviada se detiene sin actualizarse."$'\n' \
                    "The existing Git checkout at $source would be fast-forwarded to the highest published stable release (stable channel), never to main. A checkout already ahead of that release is left unchanged, and a diverged one stops without being updated."$'\n'
            else
                say "Se actualizaría la copia Git existente en $source por avance rápido hasta main de $origin (canal main)."$'\n' \
                    "The existing Git checkout at $source would be fast-forwarded to main of $origin (main channel)."$'\n'
            fi
            return
        fi
        if [[ $channel == stable ]]; then
            update_stable
        else
            update_main
        fi
        run_installer
        return
    fi
    if $local_files; then
        [[ -f $from_file && ! -L $from_file && -f $sums_file && ! -L $sums_file ]] ||
            fail 'El tarball y SHA256SUMS deben ser archivos regulares, no enlaces.' \
                'The tarball and SHA256SUMS must be regular files, not links.'
        archive=${from_file##*/}
        [[ $archive =~ ^swayshell-[a-zA-Z0-9][a-zA-Z0-9._-]*\.tar\.gz$ ]] ||
            fail 'El tarball debe llamarse swayshell-ETIQUETA.tar.gz.' \
                'The tarball must be named swayshell-TAG.tar.gz.'
    fi
    if $dry_run; then
        if $local_files; then
            say "Se verificaría $archive contra $sums_file y se prepararía $source, sin descargar nada." \
                "$archive would be verified against $sums_file and prepared at $source, without downloading anything."
        else
            say "Se verificaría un release etiquetado y se prepararía $source desde $origin." \
                "A tagged release would be verified and prepared at $source from $origin."
        fi
        printf '\n'
        return
    fi
    if ! $local_files; then
        [[ $release =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ && $release != main && $release != HEAD &&
            $release != latest ]] || fail 'Indica una etiqueta con --release.' 'Specify a tag with --release.'
    fi
    type -P python3 >/dev/null || fail 'Falta python3. Instálalo antes de continuar.' \
        'python3 is missing. Install it before continuing.'
    if ! $local_files; then
        base=${origin%.git}/releases/download/$release
        archive=swayshell-$release.tar.gz
    fi
    mkdir -p -- "${source%/*}"
    work=$(mktemp -d -- "${source%/*}/.swayshell-release.XXXXXXXX")
    trap 'rm -rf -- "$work"' EXIT
    if $local_files; then
        # Work on private copies: what is checked below is exactly what is extracted, even if the
        # originals change in between. Nothing is downloaded and no signature is looked up.
        cp -- "$from_file" "$work/$archive"
        cp -- "$sums_file" "$work/SHA256SUMS"
        say $'SHA256SUMS del mismo medio solo detecta corrupción; no autentica el release.\n' \
            $'SHA256SUMS from the same medium only detects corruption; it does not authenticate the release.\n' >&2
    else
        fetch_release
    fi
    digest=
    while read -r actual name extra || [[ -n $actual$name$extra ]]; do
        if [[ $name == "$archive" || $name == "*$archive" ]]; then
            [[ -z $digest ]] || fail 'SHA-256 duplicado para el release.' 'Duplicate release SHA-256 digest.'
            [[ -z $extra && $actual =~ ^[[:xdigit:]]{64}$ ]] ||
                fail 'SHA-256 malformado para el release.' 'Malformed release SHA-256 digest.'
            digest=$actual
        fi
    done < "$work/SHA256SUMS"
    [[ -n $digest ]] || fail 'Falta SHA-256 del release.' 'Release SHA-256 is missing.'
    (cd -- "$work" && printf '%s  %s\n' "$digest" "$archive" | sha256sum --check --status) ||
        fail 'SHA-256 no coincide.' 'SHA-256 mismatch.'
    # Validate every member before extraction; releases contain only regular files/directories.
    if python3 -I - "$work/$archive" "$work/tree" "$source" <<'ARCHIVE'
from pathlib import Path, PurePosixPath
import filecmp
import sys
import tarfile

with tarfile.open(sys.argv[1], "r:gz") as archive:
    members = archive.getmembers()
    for member in members:
        path = PurePosixPath(member.name)
        if (path.is_absolute() or ".." in path.parts or not path.parts
                or path.parts[0] != "swayshell" or not (member.isfile() or member.isdir())):
            raise SystemExit(65)
    # The type/path validation above also covers early 3.11 versions without filters.
    options = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
    archive.extractall(sys.argv[2], members=members, **options)
tree = Path(sys.argv[2]) / "swayshell"
if not (tree / "scripts/install.sh").is_file():
    raise SystemExit(66)
def identical(left, right):
    if left.is_symlink() or not left.is_dir():
        return False
    # The file mode is part of the content: the same bytes with another mode (an executable bit)
    # are another release.
    if left.stat().st_mode & 0o7777 != right.stat().st_mode & 0o7777:
        return False
    names = {path.name for path in left.iterdir() if path.name != "__pycache__"}
    if names != {path.name for path in right.iterdir()}:
        return False
    for name in names:
        old, new = left / name, right / name
        if old.is_symlink():
            return False
        if new.is_dir():
            if not identical(old, new):
                return False
        elif (not old.is_file() or old.stat().st_mode & 0o7777 != new.stat().st_mode & 0o7777
                or not filecmp.cmp(old, new, shallow=False)):
            return False
    return True
if identical(Path(sys.argv[3]), tree):
    (tree.parent / "unchanged").touch()
ARCHIVE
    then
        :
    else
        status=$?
        case $status in
            65) fail 'Archivo de release inseguro.' 'Unsafe release archive.' ;;
            66) fail 'Falta el instalador del release.' 'Missing release installer.' ;;
            *) fail 'No se pudo extraer el release.' 'Could not extract the release.' ;;
        esac
    fi
    mkdir -p -- "${source%/*}"
    # Keep replacements and preserved user data on the same filesystem.
    # Repeated installation of identical contents does not replace the tree.
    local previous='' stamp counter=0
    if [[ -f $work/tree/unchanged ]]; then
        :
    else
        if [[ -e $source ]]; then
            stamp=$(date -u +%Y%m%dT%H%M%SZ)
            previous=$source.previous.$stamp
            while [[ -e $previous || -L $previous ]]; do
                (( counter += 1 ))
                previous=$source.previous.$stamp.$counter
            done
            mv -- "$source" "$previous"
            say "Copia anterior conservada en $previous." "Previous copy preserved at $previous." >&2
            printf '\n' >&2
        fi
        if ! mv -- "$work/tree/swayshell" "$source"; then
            if [[ -n $previous ]]; then mv -- "$previous" "$source"; fi
            fail 'No se pudo publicar el release.' 'Could not publish the release.'
        fi
    fi
    run_installer
}

main "$@"
