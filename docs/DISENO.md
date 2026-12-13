# Diseño de swayshell

La barra usa Quickshell sobre Sway. La distribución objetivo es Fedora 45
con el paquete oficial de Quickshell. La barra y los paneles usan controles
planos, tipografía monoespaciada y bordes finos del color de acento.

## Estructura

```text
bin/swayshellctl
lib/swayshell/
i18n/
  es.json
  en.json
shell/
  shell.qml
  core/
    qmldir
    I18n.qml
    Theme.qml
    ModuleHost.qml
    PanelHost.qml
    BarModule.qml
    Command.qml
  ui/
    qmldir
  modules/<id>/
    module.json
    Widget.qml
    Panel.qml
themes/
  catppuccin-mocha.json
  cielo.json
config/config.default.json
systemd/swayshell.service
scripts/install.sh
tests/
  unit/
  fixtures/
  smoke/
```

La interfaz se implementa íntegramente en Quickshell/QML. `shell.qml` monta las
islas y organiza las ventanas. Los módulos de barra importan exclusivamente
`qs.core` y `qs.ui`. `qs.core` es la única capa que encapsula `Quickshell.*` y
los módulos usan los tipos que expone, como `Command`, `Theme` y `BarModule`.
`BarModule` define el contrato de un módulo. Si un módulo necesita APIs de
Quickshell como PipeWire o Bluetooth, `qs.core` las expone mediante sus propios tipos.
Cada uno declara sus metadatos en `module.json`. `ModuleHost` carga cada widget
mediante su propio `Loader` y `PanelHost` carga el panel del módulo bajo demanda.
En caso de error se omite la instancia fallida y las demás siguen activas.

## Configuración y control

`~/.config/swayshell/config.json` admite los grupos de islas
`layout.left`, `layout.center-left`, `layout.center`, `layout.center-right` y
`layout.right`. Cada grupo es una lista
ordenada de islas y cada isla enumera sus módulos por ID. La clave
`modules.<id>.enabled` controla la participación de un módulo. El archivo
`config/config.default.json` aporta los valores iniciales. La barra carece de
módulo de actualizaciones.

`bin/swayshellctl` es una herramienta de gestión externa a la interfaz.
Usa la biblioteca estándar de Python y pone la validación
y gestión de archivos en `lib/swayshell/`. Expone `list`, `move`, `enable`, `disable`,
`set lang`, `appearance`, `apply`, `doctor` y `restart`. `doctor` comprueba el paquete, la sesión, la
configuración y el IPC. `restart` reinicia el servicio systemd del usuario.

`apply` serializa cambios, valida el candidato y conserva la última copia
válida. Publica mediante reemplazo atómico en el mismo directorio. La barra
confirma por IPC que ha activado esa revisión de la configuración. Si no
responde dentro de 5 s, la CLI restaura atómicamente la copia anterior y
solicita que la barra vuelva a cargarla. Si era la primera aplicación, recupera
el estado con los valores por defecto.

La CLI y el singleton `I18n` comparten los catálogos JSON de `i18n/`.
La configuración resuelta incluye `lang`, que la barra observa para actualizar
los textos y el calendario. Los estados escritos por versiones anteriores
usan español, igual que una clave de idioma inválida.

## Tema común

Cada tema se define en un único archivo JSON en `themes/<nombre>.json` o en
`${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/themes/<nombre>.json` (con prioridad
para el del usuario) y se selecciona con `theme.name` (por defecto
`"catppuccin-mocha"`), desde **Inicio → Apariencia → Tema** o mediante
`swayshellctl appearance theme [nombre]`. Consulta el esquema completo y cómo
instalar temas propios en [docs/TEMAS.md](TEMAS.md).

Con `"theme": {"source": "swayshell"}` (predeterminado), crea
`${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/palette.json`. Basta con añadir
los campos que quieras cambiar.

```json
{"base": "#202632", "text": "#f5f0eb", "accent": "#a6e3a1", "font": "monospace"}
```

Los colores admitidos son `base`, `surface`, `text`, `muted`, `accent`,
`warning` y `critical`. Usa seis dígitos hexadecimales en formato `#RRGGBB`.
También puedes definir `font` e `iconFont` (nombres de familia con letras ASCII,
dígitos, espacios o guiones, hasta 64 caracteres), `radius` (0–48 px) y
`spacing` (2–24 px). `bar.iconFont` tiene prioridad sobre `iconFont` de la
paleta. Al editar o retirar el archivo, la barra y los paneles se actualizan
en vivo. Los campos ausentes o inválidos usan la paleta de fábrica. Si ya
tenías `theme.json`, puedes renombrarlo a `palette.json`. Se sigue leyendo
`theme.json` cuando el archivo nuevo falta o está vacío.
Con `"theme": {"source": "builtin"}` se usa directamente la paleta de fábrica,
cuyo fondo por defecto es negro puro (`base` `#e6000000`, `surface` `#141414`).

El objeto opcional `shape` (en el JSON del tema o en `palette.json`) controla
las formas de los controles y los paneles. Solo acepta datos literales; cualquier
clave ausente, fuera de rango o con tipo incorrecto se ignora y usa el valor por
defecto:

| Clave JSON | Propiedad en `Theme` | Valores / rango | Defecto |
| --- | --- | --- | --- |
| `shape.switch` | `Theme.switchShape` | `"square"` o `"pill"` | `"square"` |
| `shape.controlRadius` | `Theme.controlRadius` | Entero `0`–`24` px | `Theme.radius` |
| `shape.panelRadius` | `Theme.panelRadius` | Entero `0`–`32` px | `Theme.radius` |
| `shape.borderWidth` | `Theme.borderWidth` | Entero `0`–`3` px | `1` |
| `shape.rowStyle` | `Theme.rowStyle` | `"flat"` o `"card"` | `"flat"` |

En **Apariencia → Origen del tema**, elige **Fichero de swayshell** o
**Predeterminada**. También puedes usar `swayshellctl appearance theme.source builtin`
para seleccionar la paleta de fábrica. El antiguo nombre `"catppuccin-mocha"`
usa la paleta propia.

`bar.panelMode` selecciona la paleta base `dark` (predeterminada) o `light`.
En modo claro, tanto la barra como los paneles quedan opacos (alfa `1.0`).
En modo oscuro, `bar.background.mode` (`solid` por defecto, `glass` o
`transparent`) se aplica a la barra y a los paneles: la barra usa alfa `1.0`
(`solid`), `0.5` (`glass`) o `0.0` (`transparent`), y los paneles usan en
`Theme.panelBackground` (`Theme.panelAlpha`) alfa `1.0` (`solid`), `0.6`
(`glass`) o `0.3` (`transparent`), siempre multiplicado por `bar.panelOpacity`
(si `bar.background` falta, los paneles usan directamente `bar.panelOpacity`).
Las superficies y botones seleccionados de los paneles derivan de `Theme.panelAlpha` mediante `Theme.surfaceGlass` (alfa `panelAlpha`) y `Theme.accentGlass` (alfa `1` si `panelAlpha >= 1`, `0` si `<= 0` y `0.35 + panelAlpha / 3` en el resto: `0.55` en `glass`, `0.45` en `transparent`).
`bar.accent` admite `auto` (el acento de la paleta), `blue`, `green`, `orange`,
`pink`, `purple` o un color `#RRGGBB`. Los nombres tienen un tono por modo.
Un valor inválido genera un aviso y usa el predeterminado.
Tras editar `config.json`, ejecuta `swayshellctl apply`. También puedes
guardar el modo y el acento desde Apariencia o con
`swayshellctl appearance panelMode light` y `swayshellctl appearance accent blue`.

Los paneles desplazables muestran `ThemedScrollBar` con el acento del tema mientras el contenido desborda y reservan espacio para la barra solo cuando es visible.

La instalación escribe los colores `client.*` en el bloque gestionado de la
configuración personal de Sway. Después de cambiar la apariencia, ejecuta
`swayshellctl apply` para refrescar ese bloque. El borde enfocado usa el
acento y el urgente usa `critical`. Ejecuta `swaymsg reload` para leer los
colores actualizados o para recuperar los anteriores tras desinstalar.

- `Theme` lee la paleta de fábrica y observa las paletas activas con `FileView`.
- Al cambiar los colores efectivos, Quickshell envía la paleta RGB a
  `scripts/gtk-appearance.py` en una unidad transitoria del usuario. El helper
  sustituye el bloque CSS gestionado de GTK 3 y GTK 4 de forma atómica y guarda
  la primera copia de los archivos preexistentes. También selecciona Papirus-Dark
  en los ajustes de GTK cuando está disponible.
- El CSS gestionado solo usa las variables `@swayshell_*` y `alpha()` de ellas,
  sin colores fijos, y cubre Thunar entero: barra de ruta, botones, campos, panel
  lateral, menús, barras de desplazamiento, descripciones, pestañas, barra de
  estado y cabeceras de listas. Según la luminosidad del color base, el helper
  escribe `gtk-application-prefer-dark-theme` en los `settings.ini` y ejecuta
  `gsettings set org.gnome.desktop.interface color-scheme` (si falta, se omite).
- El lector de paleta valida los colores y los ajustes de `palette.json`.
- El resolvedor de módulos coloca las pastillas en las secciones que ya usa el arrastre.
- El script de Sway valida cada RGB antes de escribir comandos en el bloque que retira el instalador.

Fondos del menú de inicio delega la validación de imágenes, las copias de
seguridad, las escrituras atómicas y los comandos de Sway y swaylock al
helper Python. Los cambios se ejecutan en un servicio transitorio del
usuario para conservar la protección de escritura de la unidad de
Quickshell. El instalador conserva los fondos y el listener de bloqueo
del bloque gestionado al reconstruirlo.

Importa `qs.core` y, si necesitas controles compartidos, `qs.ui`. Un widget que
extiende `BarModule` hereda el estilo de la barra. Usa `IconButton` para botones,
`ListRow` para etiquetas, valores e interruptores, y `ThemedSlider` para niveles.
En las filas conmutables el área de clic incluye el interruptor. `PanelHost`
dibuja el fondo y el borde del panel. El contenido del panel debe dejar un margen
`Theme.spacing` y puede usar `Theme.surface` para resaltar una selección.

Vincula el texto normal a `Theme.text`, `Theme.fontFamily` y `Theme.bodyFontSize`.
Para etiquetas secundarias usa `Theme.muted`, `Theme.labelFontSize` y
`Font.AllUppercase`. Para elementos activos usa `Theme.accent` y
`Theme.accentText`. Si dibujas un control propio, sus bordes y esquinas usan
`Theme.borderWidth`, `Theme.accent` y `Theme.controlRadius` (o `Theme.panelRadius`
en el marco del panel y `Theme.switchShape` en interruptores). Obtén los glifos mediante
`Icons.glyph()` y muestra traducciones con `I18n.t()`.

## Seguridad

- Dependencias de los repositorios oficiales de Fedora. La barra y su servicio
  se ejecutan con los permisos del usuario. El backend comunica al menú si una
  dependencia admite instalación. El adaptador DNF limita los componentes y
  revalida sus argumentos tras la confirmación en foot. El instalador también
  ejecuta la operación de paquetes en foot. `sudo` se invoca dentro del terminal.
- **Este equipo** abre Thunar con el URI fijo `computer:///` en una unidad
  transitoria del usuario cuando se activa desde Inicio.
- `Command.qml` usa ejecutables de una lista cerrada y argumentos separados en
  una lista, sin intérprete de shell. Aplica un tiempo límite y un límite de bytes
  durante la lectura de stdout y stderr. Al alcanzar un límite, termina el
  proceso y descarta cualquier resultado parcial.
- Los widgets muestran texto externo con `Text.PlainText`, limitan su longitud y
  filtran caracteres de control. El layout selecciona IDs registrados. Las
  rutas QML se resuelven dentro del árbol de módulos y se rechazan saltos de
  directorio y enlaces simbólicos.
- La barra opera localmente por defecto, mediante los sockets de la sesión.
  Los archivos de configuración y de ejecución carecen de credenciales.
  Configuración, temporales y copias se crean con permisos `0600` en directorios
  privados `0700`.
- Los paneles emergentes se dibujan como un `Item` dentro de una capa de fondo
  temporal (`PanelWindow`) que ocupa toda la pantalla y solicita foco de teclado
  exclusivo mientras está visible, así también funciona por IPC sin un evento de
  entrada previo. La capa reenvía las teclas al contenido y captura el clic
  exterior, mientras que el panel absorbe los clics interiores. Escape o el clic
  exterior cierran la capa y liberan el teclado.
