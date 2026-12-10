# sway-bar

Barra de Sway basada en Quickshell para Fedora 45. La fase 1 ofrece espacios de
trabajo por pantalla, reloj y calendario. La configuración se valida en Python
y Quickshell observa el estado resuelto para aplicar cambios en vivo.

## Arranque manual en Sway

Desde la raíz del repositorio, con Quickshell y Python 3 instalados:

```sh
bin/sway-barctl doctor
bin/sway-barctl apply
quickshell -p "$PWD/shell/shell.qml"
```

Pulsa el reloj para abrir el calendario y Esc o fuera del panel para cerrarlo.
También puedes abrirlo desde la misma sesión con
`quickshell ipc -p "$PWD/shell/shell.qml" call swaybar open clock`.

## Configuración

La CLI lee `${XDG_CONFIG_HOME:-$HOME/.config}/sway-bar/config.json` o usa
[los valores por defecto](config/config.default.json). El formato es JSON
estricto. Cada sección del layout contiene listas de IDs, una por isla. Este
ejemplo coloca los espacios de trabajo a la izquierda y el reloj a la derecha:

```json
{
  "version": 1,
  "bar": {"position": "top", "height": 34, "margin": 8},
  "layout": {"left": [["workspaces"]], "center": [], "right": [["clock"]]},
  "modules": {"clock": {"enabled": true, "settings": {"show-date": true}}}
}
```

- `bin/sway-barctl list [--json]` muestra el estado de cada módulo y los paquetes que falten.
- `bin/sway-barctl enable <id> [<id> ...]` y `disable <id> [<id> ...]` guardan los cambios y los aplican juntos.
- `bin/sway-barctl apply` valida la configuración y publica
  `${XDG_STATE_HOME:-$HOME/.local/state}/sway-bar/resolved.json` con permisos
  `0600`. Si la instancia responde por IPC antes del cambio, la CLI espera
  hasta cinco segundos a que confirme la revisión y restaura el estado
  anterior si vence el plazo. Una configuración inválida conserva la última
  publicación. La CLI solo informa de los paquetes que falten.
- `bin/sway-barctl restart` reinicia la unidad systemd del usuario.

Consulta [cómo crear un módulo](docs/MODULOS.md) y el
[diseño de la barra](docs/DISENO.md).

## Servicio de usuario

Para usar la unidad desde este checkout, crea un enlace al repositorio bajo
el directorio XDG de configuración y copia la unidad de usuario. Ejecuta
estos comandos desde una terminal de Sway:

```sh
config_home=${XDG_CONFIG_HOME:-$HOME/.config}
install -d -m 700 "$config_home/sway-bar" "$config_home/systemd/user"
ln -s "$PWD" "$config_home/sway-bar/app"
install -m 644 systemd/sway-bar.service "$config_home/systemd/user/sway-bar.service"
bin/sway-barctl apply
systemctl --user import-environment WAYLAND_DISPLAY SWAYSOCK
systemctl --user daemon-reload
systemctl --user enable --now sway-bar.service
```

La unidad se vincula a `sway-session.target`. Cierra cualquier instancia que
hayas iniciado manualmente antes de arrancar el servicio.

## Pruebas

Ejecuta `python -m unittest` desde la raíz. La prueba de humo de fase 0
queda en [tests/smoke/](tests/smoke/). En Sway, comprueba la activación y
desactivación en vivo, la selección de espacios por pantalla y el cierre del
calendario con Esc y con clic fuera.
