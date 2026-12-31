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
    PanelShadow.qml
    LockScreen.qml
    LockBox.qml
    BarModule.qml
    Command.qml
  ui/
    qmldir
  modules/<id>/
    module.json
    Widget.qml
    Panel.qml
themes/
  cielo.json
  crystalshell.json
  eleven.json
  retro-terminal.json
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
`set lang`, `appearance`, `apply`, `files`, `lock`, `doctor` y `restart`. `doctor` comprueba el paquete, la sesión, la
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
`"retro-terminal"`), desde **Inicio → Apariencia → Tema → Paleta** o mediante
`swayshellctl appearance theme [nombre]`. Consulta el esquema completo y cómo
instalar temas propios en [docs/TEMAS.md](TEMAS.md).

Con `"theme": {"source": "swayshell"}` (predeterminado), crea
`${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/palette.json`. Basta con añadir
los campos que quieras cambiar. Al aplicar el tema se regenera también el
tema de la terminal `foot` (`~/.config/foot/swayshell-theme.ini` y, solo si no
existe, un `~/.config/foot/foot.ini` con `include=`); si ya tienes un
`foot.ini` propio nunca se toca. Detalles en [docs/TEMAS.md](TEMAS.md).

```json
{"base": "#202632", "text": "#f5f0eb", "accent": "#a6e3a1", "font": "JetBrainsMono Nerd Font"}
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
Con `"theme": {"source": "builtin"}` se usa directamente la paleta del tema
seleccionado. Retro terminal usa `#e6000000` como base y `#141414` como superficie.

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

Para ajustar el origen del tema, edita `theme.source` en `config.json` o usa
`swayshellctl appearance theme.source builtin` para seleccionar directamente la
paleta del tema activo.

`bar.panelMode` selecciona la paleta `dark`, `light` o la preferida por el tema
con `auto`. La barra usa `bar.background.mode`. En modo oscuro, sus valores
`solid`, `glass` y `transparent` usan un alfa de `1.0`, `0.5` y `0.0`,
respectivamente. En modo claro la barra usa alfa `1.0`.

`panels.background.mode` ajusta los paneles y menús. `auto` sigue el modo de
la barra y usa `solid` si falta `bar.background`. Los paneles multiplican
el alfa de la tabla por `bar.panelOpacity`.

| Modo | Alfa oscuro | Alfa claro |
| --- | --- | --- |
| `solid` | 1.0 | 1.0 |
| `glass` | 0.6 | 0.92 |
| `transparent` | 0.3 | 0.86 |

En modo claro, la superficie aporta más color al mezclarse con el fondo para
mantener legible el texto del tema. `Theme.surfaceGlass` usa el alfa del panel
y `Theme.accentGlass` lo ajusta para destacar los controles seleccionados.
Puedes cambiar los modos por separado con `swayshellctl appearance background.mode auto`
y `swayshellctl appearance panels.background.mode glass`.
`bar.accent` admite `auto` (el acento de la paleta), el nombre de un acento del
tema activo o un color `#RRGGBB`. Los nombres dependen del tema: `retro-terminal`
y `cielo` definen `blue`, `green`, `orange`, `pink` y `purple`, y `crystalshell`
y `eleven` definen `blue`, `brown`, `cyan`, `green`, `magenta`, `orange`, `red` y
`yellow` (véase [`namedAccents`](TEMAS.md#bloque-namedaccents-opcional)). Los
nombres tienen un tono por modo. Un nombre que el tema no define genera un aviso
y usa el predeterminado.
Tras editar `config.json`, ejecuta `swayshellctl apply`. También puedes
guardar el modo y el acento desde Apariencia o con
`swayshellctl appearance panelMode light` y `swayshellctl appearance accent blue`.

Los paneles desplazables muestran `ThemedScrollBar` con el acento del tema mientras el contenido desborda y reservan espacio para la barra solo cuando es visible.

La instalación escribe los colores `client.*` en el bloque gestionado de la
configuración personal de Sway. `swayshellctl apply` refresca ese bloque y
envía los colores a la sesión abierta sin recargar, salvo los `client.*` que
redefinas después del bloque. El borde enfocado usa el acento y el urgente usa
`critical`. `swaymsg reload` solo hace falta para recuperar los colores
anteriores tras desinstalar. En Sway, Cristal se distingue de Transparente por su tinte más opaco.

- `Theme` lee la paleta de fábrica y observa las paletas activas con `FileView`.
- Al cambiar los colores efectivos o el modo claro/oscuro, Quickshell envía la paleta RGB y el modo a
  `scripts/gtk-appearance.py` en una unidad transitoria del usuario. El helper
  sustituye el bloque CSS gestionado de GTK 3 y GTK 4 de forma atómica y guarda
  la primera copia de los archivos preexistentes. También selecciona Papirus-Dark
  en modo oscuro o Papirus en modo claro en los ajustes de GTK, cuando están
  disponibles.
- El CSS gestionado solo usa las variables `@swayshell_*` y `alpha()` de ellas,
  sin colores fijos, y cubre Thunar entero: barra de ruta, botones, campos, panel
  lateral, menús, barras de desplazamiento, descripciones, pestañas, barra de
  estado y cabeceras de listas. En GTK 4 define además los colores con nombre de
  libadwaita a partir de la misma paleta, para Nautilus. El helper escribe `gtk-application-prefer-dark-theme`
  en los `settings.ini` de GTK 3 y 4 y usa `gsettings` para aplicar `prefer-dark`
  o `prefer-light`. En esos `settings.ini` escribe además
  `gtk-decoration-layout=menu:close`, el botón de cerrar de las barras propias de
  GTK, solo si el archivo no declara ya una disposición.
  Un quinto argumento opcional, el factor de texto (`1.00` a
  `1.50`, validado antes de cualquier efecto), fija además el
  `text-scaling-factor` de `org.gnome.desktop.interface`; swayshell solo lo
  pasa cuando `config.json` declara `textScale`, y sin él no toca ese ajuste.
  El mismo valor hace crecer la altura de la barra (`Resolved.js`), el tamaño de
  `foot` en el tema generado (`lib/swayshell/foot_theme.py`) y la ventana del
  instalador (`catalog.json`).
  El portal de ajustes de GTK publica esta preferencia cuando está activo. Thunar
  puede requerir un reinicio para releer `settings.ini`.
- El lector de paleta valida los colores y los ajustes de `palette.json`.
- El resolvedor de módulos coloca las pastillas en las secciones que ya usa el arrastre.
- El script de Sway valida cada RGB antes de escribir comandos en el bloque que retira el instalador.

Fondos del menú de inicio delega la validación de imágenes, las copias de
seguridad, las escrituras atómicas y los comandos de Sway y respaldo en swaylock al
helper Python. Los cambios se ejecutan en un servicio transitorio del
usuario para conservar la protección de escritura de la unidad de
Quickshell. El instalador conserva los fondos y el listener de bloqueo
(`swayidle` → `swayshellctl lock`) del bloque gestionado al reconstruirlo.

`swayshellctl lock` usa `swaylock` por defecto cuando están disponibles sus
requisitos. Bloquear desde el menú de Inicio o el panel `power` activa el bloqueo
nativo sin consultar `lock.backend`, con `swaylock` como respaldo. El ajuste de
usuario en `$XDG_CONFIG_HOME/swayshell/config.json` es
`"lock": {"backend": "swaylock"}`; para elegir el bloqueo nativo se usa
`"lock": {"backend": "quickshell"}`. Solo se aceptan esos dos valores. Si falta
el ajuste o el archivo es ilegible o inválido, se usa `swaylock`; si faltan sus
requisitos (`swaylock`, `pgrep`, `systemd-run` o el entorno de sesión), se
intenta el bloqueo nativo. Un fallo al ejecutar swaylock se comunica como error.
La inactividad y el apagado de pantallas siguen delegados en `swayidle`, cuyo
listener invoca el mismo comando y respeta la selección en cada bloqueo.
El listener gestionado lleva además `before-sleep` con ese comando: logind avisa
(`PrepareForSleep`) antes de suspender, hibernar o cerrar la tapa y, con `-w`,
`swayidle` mantiene el inhibidor de retraso hasta que el comando termina, es decir,
hasta que la sesión está bloqueada (`swayshellctl lock` solo retorna entonces). El
límite: logind no espera más de `InhibitDelayMaxSec` (5 s por defecto; swayshell no
toca la configuración del sistema) y el bloqueo puede tardar más (hasta 12 s por
IPC, 3 s de confirmación y luego el respaldo con swaylock): pasado ese plazo logind
duerme el equipo sin esperar. Las líneas escritas por versiones anteriores, sin
`before-sleep`, se reconocen como propias y se migran al instalar o actualizar, al
aplicar un fondo y al refrescar el listener (el `swayidle` en marcha se relanza); un
listener de `swayidle` del usuario se respeta tal cual y es él quien debe añadir
`before-sleep`. Sin `swayidle` (es opcional) no hay listener: Suspender y Hibernar
del menú de energía bloquean primero, esperan a que la sesión conste bloqueada y,
si no lo consigue en 15 s, no duermen el equipo y lo avisan; suspender con la tapa
o con `systemctl` no queda cubierto sin ese listener.
Los ejecutables se resuelven a rutas absolutas y se ejecutan con listas de
argumentos, sin construir órdenes de shell con el ajuste de usuario.

La pantalla de bloqueo nativa vive en `shell/core/LockScreen.qml`,
`shell/core/LockAuth.js` y `shell/core/LockBox.qml`, encapsulando
`Quickshell.Wayland` (`WlSessionLock` / `WlSessionLockSurface`) dentro de
`qs.core`. Crea una superficie opaca por pantalla con el fondo actual (o el
color base del tema si no hay imagen) desenfocado con `MultiEffect` a resolución
reducida y ligeramente oscurecido, y muestra la caja de contraseña con el tema
(`Theme.panelBackground`, `Theme.surfaceGlass`, borde y tipografía) y foco solo
en la pantalla activa. El shell conserva `NoNewPrivileges=yes`; la clave se
verifica en un ayudante aparte de una unidad transitoria del gestor de usuario
(`systemd-run --user --pipe --quiet --collect --wait -- <unix_chkpwd> <usuario>
nonull`, buscando `unix_chkpwd` en `/usr/bin` y `/usr/sbin`); este diseño cubre
solo cuentas locales (`pam_unix`). Al arrancar el shell no se comprueba (con
`/usr/bin/test -x`) ninguna de las dos herramientas: se hace en el primer
bloqueo, que espera la respuesta antes de tomar `WlSessionLock`. La única
excepción es un arranque con un bloqueo pendiente de recuperar (el marcador
descrito más abajo): ese bloqueo se pide enseguida y comprueba las herramientas
entonces. Si ya consta que falta una, no espera a la otra (`lockStep` en
`LockAuth.js`). Tampoco se ejecuta `id -un` al arrancar: lo lanza `lock()`
(también el bloqueo de recuperación), antes de esas comprobaciones, y se relanza
en cada `lock()` mientras no haya dado el nombre. Como prima sobre `$USER` y
`$LOGNAME`, mientras esa consulta cuenta como pendiente no se verifica ninguna
contraseña: se descarta lo escrito, sin guardarlo, y se avisa con
`lock.username_pending` («Comprobando el usuario; vuelve a escribir la
contraseña»). La consulta tiene el mismo plazo de 2 segundos
(`TOOLS_TIMEOUT_MS`): vencido, se envía SIGKILL a `id -un` si ya tiene pid (si
no, se cancela su arranque), su salida tardía se ignora (y no se relanza
mientras siga vivo) y la verificación recurre a `$USER`/`$LOGNAME`, de modo que
un `id -un` colgado (NSS/sssd) no impide verificar la contraseña.

Si falta `systemd-run` o `unix_chkpwd`, o no responden en 2 segundos
(`TOOLS_TIMEOUT_MS`), el shell intenta el respaldo con `swaylock`, que necesita
`swaylock`, `pgrep`, `systemd-run` y el entorno de sesión (`WAYLAND_DISPLAY` y
`SWAYSOCK`). Si el respaldo falla, sea por el motivo que sea, o no termina en 3
segundos, se detiene y el shell toma el bloqueo nativo. La única forma de que la
sesión quede sin bloquear es que Sway rechace también ese bloqueo nativo y el
respaldo, que se reintenta una vez, vuelva a fallar; el shell avisa entonces del
fallo. Detener el respaldo es matar su proceso: la unidad transitoria que lanza
`swaylock`, que le sobreviviría, comprueba antes con `lib/swayshell/lock_exec.py` que
ese proceso siga vivo, así que no arranca `swaylock` tarde. Cuando de verdad falta
`systemd-run` o `unix_chkpwd`, esa pantalla no puede verificar la contraseña y muestra
un aviso; para salir, desde una TTY instala lo que falte y reinicia el servicio
(`systemctl --user restart swayshell`), que recupera el bloqueo y vuelve a comprobar
las herramientas.

`IpcHandler` expone `lock()` e `isLocked()` en el destino `swayshell`.
`isLocked()` devuelve la propiedad `locked` de `WlSessionLock`, que el shell
activa al pedir el bloqueo nativo y vuelve a `false` si Sway lo rechaza; no
espera a que el compositor lo confirme. Cuando se usa el backend nativo, los
puntos de entrada comprueban `isLocked()` hasta unos 3 segundos (paran en cuanto
es verdadero), medidos con un reloj: 2 del plazo de la comprobación de
herramientas y 1 de margen, para no lanzar `swaylock` mientras el shell todavía
la espera o lanza su respaldo. Cada consulta se acota a lo que queda del plazo,
con un mínimo de 0,1 segundos, así que el total no supera el plazo más ese
mínimo (sin contar lo que cuesta lanzar y terminar cada consulta). Recurren a
`swaylock` cuando el shell no está disponible o sigue siendo falso. Si el shell
cae o se reinicia con la sesión bloqueada, un marcador privado en
`$XDG_RUNTIME_DIR` asociado a la sesión activa de Sway permite al nuevo shell
detectar el bloqueo y volver a mostrarlo automáticamente (y, si el servicio está
detenido, puede invocarse `swayshellctl lock` desde una TTY con `WAYLAND_DISPLAY`
y `SWAYSOCK`).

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

Para la accesibilidad de la ventana de Seguridad, cada control se alcanza con Tab y
se activa con Intro o Espacio. Si el rótulo de un botón se repite, su nombre
accesible dice sobre qué actúa (`description` en `IconButton`, con
`accessibleNameLimit` mayor si el nombre puede ser largo). Una elección entre
varias publica `checkable` y `checked`, porque `highlighted` solo cambia el aspecto,
y su grupo tiene nombre; además marca `groupChoice` para que la opción actual no se
atenúe aunque no se pueda pulsar (una casilla o un conmutador no lo lleva y se atenúa
cuando no se puede usar). Un campo no válido explica el motivo real, y los títulos
usan `Accessible.Heading` y no se recortan con puntos suspensivos. En Cortafuegos,
al cerrar una confirmación el foco vuelve a quien la pidió o, si ese control ya no
está, a **Recargar**.

## Seguridad

- Dependencias de los repositorios oficiales de Fedora. La barra y su servicio
  se ejecutan con los permisos del usuario. El backend comunica al menú si una
  dependencia admite instalación. El adaptador DNF limita los componentes y
  revalida sus argumentos tras la confirmación en foot. El instalador también
  ejecuta la operación de paquetes en foot. `sudo` se invoca dentro del terminal.
- **Este equipo** abre el explorador elegido (Thunar por defecto, o Nautilus) con
  el URI fijo `computer:///`, mediante `gtk-appearance.py files`, en una unidad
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
- La pantalla de bloqueo usa el protocolo Wayland `ext-session-lock` mediante
  `WlSessionLock`: si el cliente termina de forma inesperada, el compositor
  mantiene el bloqueo. El shell conserva `NoNewPrivileges=yes` en
  `systemd/swayshell.service`; la comprobación de la contraseña queda separada del
  shell en una unidad transitoria del gestor de usuario
  (`systemd-run --user --pipe --quiet --collect --wait`) que ejecuta `unix_chkpwd`
  para cuentas locales (`pam_unix`). La clave se envía únicamente por `stdin`
  terminada en `\0` y se cierra `stdin` al instante: nunca viaja en `argv`, el
  entorno, archivos ni registros. El búfer se limpia en éxito, fallo y error de
  arranque; cada intento fallido impone una pausa de 2 segundos antes de aceptar
  otro intento y cualquier error o ausencia de `systemd-run`/`unix_chkpwd` muestra
  un aviso sin desbloquear jamás la sesión. Si esa ausencia, o el plazo de
  2 segundos de su comprobación, se detecta antes de bloquear, se intenta primero
  `swaylock` y el bloqueo nativo queda como último recurso cuando el respaldo no
  puede actuar: la sesión solo queda sin bloquear si Sway rechaza también ese
  bloqueo nativo y el respaldo vuelve a fallar. Tras una caída o reinicio del shell
  con la sesión bloqueada, la nueva instancia detecta el marcador de sesión en
  `$XDG_RUNTIME_DIR` y vuelve a tomar el bloqueo (o puede ejecutarse
  `swayshellctl lock` desde una TTY si el servicio no se reinicia).
- Los comandos privilegiados del gestor de cortafuegos (`pkexec`) también se
  lanzan mediante `systemd-run --user --pipe --quiet --collect --wait` con listas
  de argumentos validadas y sin intérprete de shell para salir del cgroup y de
  `NoNewPrivileges=yes` del shell. Si la autorización no llega (por ejemplo, sin
  agente de polkit disponible), se informa claramente sin instalar paquetes.
- La shell trae su propio agente de polkit nativo (`Quickshell.Services.Polkit`:
  `PolkitAgent`/`AuthFlow`), así que las acciones que piden autorización (por
  ejemplo montar un disco desde el gestor de archivos) muestran la ventana de
  contraseña del propio shell con el tema de swayshell: mensaje de la acción,
  identidad que autentica, campo de contraseña con eco oculto y botones
  Autenticar/Cancelar (`Esc` cancela, un fallo de contraseña permite reintentar).
  La contraseña solo vive en el campo y se entrega una única vez a
  `AuthFlow.submit`; se borra al autenticar, al cancelar, al terminar la
  petición y al destruir la ventana, y nunca se registra, se guarda ni viaja por
  otro sitio. Solo se tramita una petición a la vez y mientras la ventana está
  abierta mantiene el foco de teclado exclusivo en la capa `overlay`: no queda
  bajo otras ventanas y un clic fuera no la cierra ni le roba el foco (a
  diferencia del diálogo del cortafuegos). El registro es a prueba de fallos:
  si la sesión ya tiene otro agente de polkit se deja ese agente en su sitio, se
  informa del fallo de registro una sola vez y la shell sigue funcionando.
  El fallo también puede deberse a que la sesión no esté disponible; no se
  atribuye automáticamente a otro agente. Durante el bloqueo se cancelan las
  peticiones activas y nuevas, incluidas las que esperan en la cola nativa.
  El agente no cambia `NoNewPrivileges=yes` ni los permisos de la unidad de
  systemd (`systemd/swayshell.service`), no ejecuta intérpretes de shell y
  delega la verificación de la contraseña en el helper de polkit del sistema.
  Para mantener ese endurecimiento, el helper debe estar disponible mediante
  el socket del sistema `/run/polkit/agent-helper.socket`; el registro nativo
  también requiere que la biblioteca pueda identificar la sesión gráfica.
