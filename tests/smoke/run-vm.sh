#!/usr/bin/env bash
set -euo pipefail
umask 077

clean=false
if [[ $# == 1 && $1 == --clean ]]; then
    clean=true
elif (( $# != 0 )); then
    printf 'Uso: %s [--clean]\n' "$0" >&2
    exit 2
fi

vm=${FEDORA_VM:-/home/gsus/vms/fedora/fedora-vm}
smoke_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
stage=$(mktemp -d -- "$smoke_dir/.swayshell-smoke.XXXXXXXX")
trap 'rm -r -- "$stage"' EXIT

stage_name=${stage##*/}
# OpenSSH encodes remote arguments as a command string. Pass only validated tokens.
[[ $stage_name =~ ^\.swayshell-smoke\.[A-Za-z0-9]{8}$ ]] || exit 1
install -m 600 -- "$smoke_dir/shell.qml" "$smoke_dir/ExternalProbe.qml" "$stage/"
mkdir -m 700 -- "$stage/core"
install -m 600 -- "$smoke_dir/core/qmldir" "$smoke_dir/core/Theme.qml" "$stage/core/"
"$vm" push "$stage"

"$vm" ssh bash -s -- "$stage_name" "$clean" <<'GUEST'
set -euo pipefail
umask 077

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

[[ $# == 2 && $1 =~ ^\.swayshell-smoke\.[A-Za-z0-9]{8}$ &&
   ( $2 == true || $2 == false ) ]] || exit 1
[[ $(id -u) != 0 ]] || fail 'La prueba requiere el usuario de Sway.'
run_dir=$HOME/$1
clean=$2
[[ -d $run_dir && ! -L $run_dir && -O $run_dir ]] ||
    fail 'El directorio recibido no pertenece al usuario de la prueba.'

unit=${1#.}.service
log=$run_dir/renderer.log
started=false
finish() {
    local status=$?

    if [[ $started == true ]] && { [[ $clean == true ]] || (( status != 0 )); }; then
        if ! systemctl --user stop "$unit"; then
            printf 'No se pudo detener la prueba. Directorio en la VM: %s\n' "$run_dir" >&2
            exit 1
        fi
    fi
    if [[ $clean == true ]]; then
        [[ -d $run_dir && ! -L $run_dir && -O $run_dir ]] ||
            fail 'El directorio de la prueba cambió antes de la limpieza.'
        rm -r --one-file-system -- "$run_dir" || exit 1
        printf 'Copia de la prueba eliminada en la VM.\n'
    elif (( status != 0 )) && [[ -f $log ]]; then
        printf 'Registro en la VM: %s\n' "$log" >&2
    fi
    exit "$status"
}
trap finish EXIT

session=$(loginctl show-seat seat0 --property=ActiveSession --value)
[[ -n $session ]] || fail 'No hay sesión activa en seat0.'
# Con kmscon la sesión no tiene /dev/tty1 como TTY: vale también el terminal virtual 1.
[[ ( $(loginctl show-session "$session" --property=TTY --value) == tty1 ||
     $(loginctl show-session "$session" --property=VTNr --value) == 1 ) &&
   $(loginctl show-session "$session" --property=User --value) == "$(id -u)" ]] ||
    fail 'Inicia Sway en tty1 (o en el terminal virtual 1) con el mismo usuario que usa fedora-vm ssh.'
# La sesión del terminal virtual 1 tiene que ser la de Sway: un proceso sway del usuario en su ámbito.
scope=$(loginctl show-session "$session" --property=Scope --value)
[[ $scope =~ ^[A-Za-z0-9_.@:-]+\.scope$ ]] || fail 'No se pudo determinar el ámbito de la sesión.'
mapfile -t sway_pids < <(pgrep -u "$(id -u)" -x sway || true)
session_has_sway=false
for sway_pid in "${sway_pids[@]}"; do
    # Comparación literal de cada línea con el final «/ámbito»: el punto del nombre no es un comodín.
    while IFS= read -r cgroup_line; do
        if [[ $cgroup_line == *"/$scope" ]]; then session_has_sway=true; fi
    done < <(cat "/proc/$sway_pid/cgroup" 2>/dev/null || true)
done
[[ $session_has_sway == true ]] || fail 'La sesión activa de seat0 no es una sesión de Sway.'
XDG_RUNTIME_DIR=$(loginctl show-user "$(id -u)" --property=RuntimePath --value)
[[ $XDG_RUNTIME_DIR == /* && -d $XDG_RUNTIME_DIR && -O $XDG_RUNTIME_DIR ]] ||
    fail 'No se pudo determinar XDG_RUNTIME_DIR de la sesión.'
export XDG_RUNTIME_DIR
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"

shopt -s nullglob
sway_sockets=()
for socket in "$XDG_RUNTIME_DIR"/sway-ipc."$(id -u)".*.sock; do
    if [[ -S $socket && ! -L $socket && -O $socket ]] &&
       timeout 1s swaymsg -s "$socket" -t get_version >/dev/null 2>&1; then
        sway_sockets+=("$socket")
    fi
done
wayland_sockets=()
for socket in "$XDG_RUNTIME_DIR"/wayland-*; do
    if [[ -S $socket && ! -L $socket && -O $socket ]]; then
        wayland_sockets+=("$socket")
    fi
done
(( ${#sway_sockets[@]} == 1 && ${#wayland_sockets[@]} == 1 )) ||
    fail 'Se requiere un único socket Sway activo y un único socket Wayland del usuario.'
export SWAYSOCK=${sway_sockets[0]}
export WAYLAND_DISPLAY=${wayland_sockets[0]##*/}
printf 'Sesión %s (tty1), Wayland %s\n' "$session" "$WAYLAND_DISPLAY"

# La única operación privilegiada es la instalación de los paquetes oficiales.
sudo -n /usr/bin/dnf -y --repo=fedora --repo=updates \
    --setopt=fedora.gpgcheck=1 --setopt=updates.gpgcheck=1 install quickshell grim
rpm -q quickshell grim
qs --version
expected_version='0.2.1^git20260209.dacfa9d' # Compilación de referencia del README.
if ! installed_version=$(rpm -q --queryformat '%{VERSION}\n' quickshell) ||
   [[ $installed_version != "$expected_version" ]]; then
    printf 'Aviso: Quickshell instalado (%s) difiere de la referencia del README (%s).\n' \
        "${installed_version:-desconocido}" "$expected_version" >&2
fi

qml=$run_dir/shell.qml
shot=$run_dir/panel.png
install -m 600 -- /dev/null "$log"

ipc() {
    timeout 2s qs ipc -p "$qml" call smoke "$@"
}

systemd-run --user --unit="$unit" --collect \
    --property=NoNewPrivileges=yes --property=UMask=0077 \
    --property="StandardOutput=append:$log" --property=StandardError=inherit \
    --setenv="XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR" --setenv="SWAYSOCK=$SWAYSOCK" \
    --setenv="WAYLAND_DISPLAY=$WAYLAND_DISPLAY" --setenv=QT_QPA_PLATFORM=wayland \
    --setenv=QSG_INFO=1 '--setenv=QT_LOGGING_RULES=qt.scenegraph.general=true;qt.rhi.*=true' \
    /usr/bin/qs --no-color -p "$qml"

started=true

ready=false
for ((attempt = 0; attempt < 25; attempt++)); do
    if [[ $(ipc ready 2>/dev/null) == true ]]; then
        ready=true
        break
    fi
    sleep 0.2
done
[[ $ready == true ]] || fail 'Falló la prueba de IPC, carga de qs.core o espacios de trabajo.'

ipc open
[[ $(ipc isOpen) == true ]] || fail 'El panel no se abrió por IPC.'
sleep 0.5
timeout 5s grim "$shot"
ipc close
[[ $(ipc isOpen) == false ]] || fail 'El panel sigue abierto.'

if ! LC_ALL=C grep -Ei -- 'GL_RENDERER|graphics device|graphics backend|rhi backend|software rendering|software rasterizer|llvmpipe|softpipe|virgl|renderer:' "$log"; then
    printf 'Qt no informó del renderer. Registro en la VM: %s\n' "$log" >&2
fi
if [[ $clean == false ]]; then
    printf 'Captura en la VM: %s\n' "$shot"
    printf 'Registro en la VM: %s\n' "$log"
    printf 'IPC dentro de tty1: qs ipc -p "%s" call smoke open\n' "$qml"
    printf 'Para detener la prueba en la VM: systemctl --user stop %s\n' "$unit"
fi
GUEST
