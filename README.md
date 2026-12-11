# swayshell

Barra de Sway basada en Quickshell para Fedora 45. La fase 1 ofrece espacios de
trabajo por pantalla, reloj y calendario. La configuración se valida en Python
y Quickshell observa el estado resuelto para aplicar cambios en vivo.

## Instalar y actualizar

Ejecuta `scripts/install.sh` desde una terminal de Sway al instalar y después
de actualizar el repositorio local. El instalador comprueba las dependencias, enlaza
`swayshellctl` en `~/.local/bin` y configura el arranque automático al iniciar
sesión en Sway. Cierra antes cualquier instancia iniciada manualmente.
Desde una sesión de Sway activa, también inicia o reinicia el servicio al instalar.
Consulta los paquetes oficiales de Fedora, `--dry-run`, `--uninstall` y la
recuperación en [la guía de instalación](docs/INSTALACION.md).

**Cambio incompatible de IPC.** El destino `swaybar` pasó a llamarse
`swayshell`. Actualiza las llamadas de tus scripts y atajos a
`quickshell ipc … call swayshell …`. El alias obsoleto `sway-barctl` se
mantiene para los comandos de la CLI.

## Arranque manual en Sway

Desde la raíz del repositorio, con Quickshell y Python 3 instalados:

```sh
bin/swayshellctl doctor
bin/swayshellctl apply --if-missing
quickshell -p "$PWD/shell/shell.qml"
```

Pulsa el reloj para abrir el calendario y Esc o fuera del panel para cerrarlo.
También puedes abrirlo desde la misma sesión con
`quickshell ipc -p "$PWD/shell/shell.qml" call swayshell open clock`.

## Configuración

La CLI lee `${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/config.json` o usa
[los valores por defecto](config/config.default.json). La CLI y la preparación
del arranque copian la configuración y los módulos de `sway-bar` si el directorio
`swayshell` aún no existe. El aviso aparece en stderr y el directorio original se
conserva. Si `config.json` es un enlace válido, se copian sus datos a un archivo
privado. Un enlace roto detiene la migración e indica qué archivo corregir.
`sway-barctl` sigue funcionando como alias obsoleto de `swayshellctl`.

El formato es JSON estricto. Cada sección de `layout` contiene listas de IDs,
una por isla. Este ejemplo coloca los espacios de trabajo a la izquierda y el
reloj a la derecha:

```json
{
  "version": 1,
  "lang": "es",
  "bar": {"position": "top", "height": 26, "margin": 4},
  "layout": {"left": [["workspaces"]], "center": [], "right": [["clock"]]},
  "modules": {"clock": {"enabled": true, "settings": {"show-date": true}}}
}
```

- `bin/swayshellctl list [--json]` muestra el estado, la sección, el índice, el orden y los paquetes de cada módulo.
- `bin/swayshellctl move <id> <left|center-left|center|center-right|right> [--before ID|--after ID|--index N] [--new-island]`
  guarda y aplica su posición; sin opción lo añade al final. El índice empieza
  en cero e incluye módulos desactivados y módulos configurados con un manifiesto inválido.
  No cambia la activación ni los ajustes.
- `bin/swayshellctl enable <id> [<id> ...]` y `disable <id> [<id> ...]` guardan los cambios y los aplican juntos.
- `bin/swayshellctl set lang en` cambia la interfaz y la CLI a inglés.
  Ejecuta `bin/swayshellctl set lang es` para volver a español, el idioma
  predeterminado. La CLI rechaza otros valores de `set lang`. Si el archivo de
  configuración contiene un idioma inválido o falta una traducción, se usa el
  español.
- `bin/swayshellctl apply` valida la configuración y publica
  `${XDG_STATE_HOME:-$HOME/.local/state}/swayshell/resolved.json` con permisos
  `0600`. Si la instancia responde por IPC antes del cambio, la CLI espera
  hasta cinco segundos a que confirme la revisión y restaura el estado
  anterior si vence el plazo. Una configuración inválida conserva la última
  publicación. Si se interrumpe una publicación con Ctrl+C, se restauran los
  archivos previos. La CLI informa de los paquetes que falten.
- `bin/swayshellctl restart` reinicia la unidad systemd del usuario.

También puedes fijar posiciones parciales con
`"modules": {"clock": {"section": "center", "order": 0}}`: ambos campos son
opcionales, el orden admite enteros no negativos y los empates se resuelven de
forma determinista. Los módulos restantes conservan su posición o sección del
manifiesto. El reloj está centrado por defecto y el centro admite varios módulos.

El estilo predefinido `bar.look: "omarchy"` muestra una barra transparente y monoespaciada.
Cuando omites `bar.look` y configuras `bar.style`, `bar.color` o `bar.opacity`,
se aplica Catppuccin para conservar esos ajustes. También puedes elegir
`bar.look: "catppuccin"` explícitamente.
Aplica los cambios con `swayshellctl apply`.

Los módulos también se reordenan con el ratón: mantén pulsado uno y arrástralo
(umbral de 6 px). Un clic corto sigue abriendo el panel. Un fantasma
semitransparente y una línea indican en cuál de las cinco secciones caerá.
Al soltar, la barra ejecuta `swayshellctl move` con argumentos fijos. `Escape`
cancela. Se desactiva con `"bar": {"dragReorder": false}` (por defecto `true`).
La unidad systemd permite escribir en el directorio de configuración para
guardar `config.json`. Los subdirectorios `app` y `modules` se montan en modo
de solo lectura dentro del servicio. Ejecuta `scripts/install.sh` después de
actualizar para aplicar los cambios a la unidad.
Detalles en [docs/MODULOS.md](docs/MODULOS.md#reordenar-con-el-ratón).

Consulta [cómo crear un módulo](docs/MODULOS.md) y el
[diseño de la barra](docs/DISENO.md).

## Pruebas

Ejecuta `python -m unittest` desde la raíz. La prueba de humo de fase 0
queda en [tests/smoke/](tests/smoke/). En Sway, comprueba la activación y
desactivación en vivo, la selección de espacios por pantalla y el cierre del
calendario con Esc y con clic fuera.
