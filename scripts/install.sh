#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
case ${XDG_CONFIG_HOME:-} in
    /*) config_home=$XDG_CONFIG_HOME ;;
    *) config_home=$HOME/.config ;;
esac
config_dir=$config_home/swayshell
app=$config_dir/app
unit_dir=$config_home/systemd/user
legacy_unit=sway-bar.service
unit=swayshell.service

if [[ ( -e $app || -L $app ) && ! $app -ef $root ]]; then
    printf 'El enlace de instalación ya existe y apunta a otra ubicación: %s\n' "$app" >&2
    exit 1
fi

# Prepare the runtime and migrate any legacy config before creating its destination.
"$root/bin/swayshellctl" apply --if-missing
install -d -m 700 -- "$config_dir" "$unit_dir"
if [[ ! -e $app ]]; then
    ln -s -- "$root" "$app"
fi

installed_units=$(systemctl --user list-unit-files --no-legend --no-pager)
if [[ -e $unit_dir/$legacy_unit || -L $unit_dir/$legacy_unit ||
      $installed_units =~ (^|$'\n')"$legacy_unit"[[:blank:]] ]]; then
    systemctl --user disable --now "$legacy_unit"
    rm -f -- "$unit_dir/$legacy_unit"
    printf 'Unidad anterior deshabilitada: %s\n' "$legacy_unit" >&2
fi

install -m 644 -- "$root/systemd/$unit" "$unit_dir/$unit"
systemctl --user import-environment WAYLAND_DISPLAY SWAYSOCK
systemctl --user daemon-reload
systemctl --user enable --now "$unit"
