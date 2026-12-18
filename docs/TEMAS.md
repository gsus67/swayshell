# Temas de swayshell

Un tema de swayshell es un único archivo JSON de datos puros. Nunca ejecuta
código ni comandos, se valida con rangos y enumeraciones estrictos, debe ser un
archivo regular menor de 64 KiB (sin enlaces simbólicos en el archivo final) y
cualquier clave desconocida se ignora.

## Ubicaciones y prioridad

swayshell busca el tema por su nombre (`[a-z0-9-]{1,40}`) en este orden:

1. `${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/themes/<nombre>.json` (temas del usuario; tiene prioridad).
2. `themes/<nombre>.json` (temas empaquetados con swayshell).

Temas incluidos:

- `retro-terminal` (Retro terminal, predeterminado)
- `cielo` (tema claro-oscuro de superficies planas con acento azul, interruptores redondeados y tarjetas)
- `eleven` (Eleven, tema claro de superficies planas con acento azul, interruptores redondeados y tarjetas; activa también el diseño Eleven de Inicio, los paneles flotantes, la barra de tareas y el reloj, los mosaicos de Ajustes rápidos, las notificaciones y el calendario; ver [Tema `eleven`](#tema-eleven))
- `crystalshell` (CrystalShell, tema claro-oscuro con acento azul, esquinas amplias, interruptores redondeados y tarjetas; ver [Tema `crystalshell`](#tema-crystalshell))

Si el tema configurado en `config.json` no existe, es un enlace simbólico (se
rechaza con `O_NOFOLLOW`), supera los 64 KiB, tiene un nombre inválido o falla
la validación, swayshell registra un aviso y usa Cielo. Un archivo seleccionado
para Cielo que falle la validación da paso a la versión empaquetada.

## Cómo instalar y activar un tema

1. Copia el archivo JSON en tu directorio de temas de usuario:

   ```sh
   mkdir -p ~/.config/swayshell/themes
   cp mi-tema.json ~/.config/swayshell/themes/mi-tema.json
   ```

2. Lista los temas detectados (el activo aparece marcado con `*`) y activa el elegido:

   ```sh
   swayshellctl appearance theme
   swayshellctl appearance theme cielo
   swayshellctl appearance theme mi-tema
   ```

También puedes elegirlo en **Inicio → Apariencia → Tema → Paleta**, o
editar `theme.name` en `~/.config/swayshell/config.json` y aplicar los cambios:

```json
{
  "theme": {
    "source": "swayshell",
    "name": "cielo"
  }
}
```

```sh
swayshellctl apply
```

### Relación con `theme.source` y `palette.json`

- `theme.name` elige el archivo de tema base. Las configuraciones guardadas como
  `"catppuccin-mocha"` se leen como `"retro-terminal"`.
- `theme.source` se configura únicamente en `config.json` o mediante
  `swayshellctl appearance theme.source <swayshell|builtin>` (no aparece en el
  menú Apariencia) y conserva su comportamiento:
  - `"swayshell"` (predeterminado): `${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/palette.json` sigue sobreescribiendo colores, fuentes y `shape` encima del tema activo.
  - `"builtin"`: ignora `palette.json` y usa directamente el tema seleccionado en `theme.name`.
- `bar.panelMode` usa la paleta principal con `"dark"` y el bloque `light` con
  `"light"`. Con `"auto"` usa la preferencia `panelMode` del tema.
- `panels.background.mode` controla la transparencia del menú y los paneles.
  Con `"auto"` o cuando falta la opción, sigue el modo de la barra.

## Diseño Eleven de Inicio

El nombre activo `theme.name: "eleven"` selecciona el diseño Eleven del menú.
La selección responde al cambio de tema en caliente; todos los demás nombres
conservan la presentación habitual, sin añadir campos al esquema del tema.
La paleta y el acento siguen sus reglas de prioridad habituales.

Inicio muestra búsqueda redondeada, aplicaciones ancladas en páginas de tres
filas, recomendaciones en dos columnas con subtítulo, las categorías plegadas en
«Más opciones» y un pie con avatar de inicial y menú de energía. El detalle
está en [Menú de inicio](STARTMENU.md#diseño-eleven).
El botón de la barra usa el acento y reserva al menos 44 px de ancho para el clic
(en barras verticales esa dimensión sigue el eje de la barra).

## Esquema completo

### Paleta principal (obligatoria)

| Clave | Tipo / formato | Notas |
| --- | --- | --- |
| `base` | `#RRGGBB` o `#AARRGGBB` | Color de fondo principal |
| `surface` | `#RRGGBB` | Color de superficie y tarjetas |
| `text` | `#RRGGBB` | Texto principal |
| `muted` | `#RRGGBB` | Texto secundario |
| `accent` | `#RRGGBB` | Color de acento predeterminado |
| `warning` | `#RRGGBB` | Avisos |
| `critical` | `#RRGGBB` | Errores y alertas críticas |

### Bloque `light` (opcional)

Objeto con cualquiera de las siete claves de color de la paleta principal para
el modo claro (`bar.panelMode: "light"`). Los campos omitidos heredan la paleta
clara predeterminada.

### Bloque `namedAccents` (opcional)

Objeto de hasta 32 acentos con nombre (`[a-z][a-z0-9-]{0,31}`, excepto `"auto"`).
Cada entrada es un par `[colorOscuro, colorClaro]` en formato `#RRGGBB`:

```json
"namedAccents": {
  "blue": ["#4cc2ff", "#0067c0"],
  "green": ["#6ccb5f", "#0f7b0f"]
}
```

### Bloque `shape` (opcional)

| Clave | Tipo / rango | Defecto |
| --- | --- | --- |
| `switch` | `"square"` o `"pill"` | `"square"` |
| `controlRadius` | Entero `0`–`24` px | `radius` del tema (`0`) |
| `panelRadius` | Entero `0`–`32` px | `radius` del tema (`0`) |
| `borderWidth` | Entero `0`–`3` px | `1` |
| `rowStyle` | `"flat"` o `"card"` | `"flat"` |

### Claves opcionales adicionales

| Clave | Tipo / rango | Efecto |
| --- | --- | --- |
| `font` | Cadena `[A-Za-z0-9 -]{0,64}` | Familia de texto. `JetBrainsMono Nerd Font` es el valor predeterminado y `font` en `config.json` tiene prioridad |
| `iconFont` | Cadena `[A-Za-z0-9 -]{0,64}` | Familia Nerd para iconos (`""` = detección automática; `bar.iconFont` tiene prioridad) |
| `radius` | Entero `0`–`48` px | Radio general por defecto |
| `spacing` | Entero `2`–`24` px | Espaciado base de paneles y controles |
| `barStyle` | `"plano"` o `"gotas"` | Estilo de barra si `bar.style` falta o vale `"auto"` |
| `barBackgroundMode` | `"solid"`, `"glass"` o `"transparent"` | Modo de la barra con `bar.background.mode: "auto"`. Usa `"solid"` si el tema omite esta clave |
| `panelMode` | `"dark"` o `"light"` | Paleta usada con `bar.panelMode: "auto"`. Usa `"dark"` si el tema omite esta clave |
| `barHeight` | Entero `24`–`96` px | Altura de barra predeterminada si `config.json` no define `bar.height` |
| `panelOpacity` | Número finito `0.0`–`1.0` | Multiplicador del alfa de los paneles cuando `config.json` omite `bar.panelOpacity` |

## Ejemplo completo

```json
{
  "base": "#202020",
  "surface": "#2d2d2d",
  "text": "#ffffff",
  "muted": "#a1a1a1",
  "accent": "#0078d4",
  "warning": "#ffb900",
  "critical": "#e81123",
  "radius": 8,
  "spacing": 8,
  "font": "JetBrainsMono Nerd Font",
  "iconFont": "",
  "barStyle": "plano",
  "barBackgroundMode": "glass",
  "barHeight": 28,
  "panelMode": "dark",
  "panelOpacity": 0.96,
  "shape": {
    "switch": "pill",
    "controlRadius": 4,
    "panelRadius": 8,
    "borderWidth": 1,
    "rowStyle": "card"
  },
  "light": {
    "base": "#f3f3f3",
    "surface": "#ffffff",
    "text": "#1b1b1b",
    "muted": "#5d5d5d",
    "accent": "#0067c0",
    "warning": "#9d5d00",
    "critical": "#c42b1c"
  },
  "namedAccents": {
    "blue": ["#4cc2ff", "#0067c0"],
    "green": ["#6ccb5f", "#0f7b0f"],
    "orange": ["#f7630c", "#b44000"],
    "pink": ["#f468a2", "#c30052"],
    "purple": ["#b146c2", "#744da9"]
  }
}
```

## Cambio en caliente

Al cambiar de tema, los bordes de Sway se actualizan sin recargar y los iconos siguen el modo (Papirus-Dark en oscuro, Papirus en claro), salvo que hayas elegido otro tema de iconos. Los `client.*` que redefinas después del bloque gestionado se respetan. (Excepción: con un include dinámico en el config solo se comprueban los client.* del archivo principal.)

Excepción: si Papirus no tiene carpetas de color, no hay forma de distinguir tu elección de la de swayshell, así que `Papirus` o `Papirus-Dark` puestos a mano se consideran de swayshell y siguen el modo.

## Entrada y salida de paneles y Dock

Solo en `eleven` y `crystalshell`, los paneles (Inicio incluido) y el Dock
aparecen con un fundido y un desplazamiento de 12 px desde su borde, en 150 ms.
El Dock lo hace al mostrarse y cada vez que vuelve si se oculta solo.

Los paneles se cierran igual, al revés. Durante esos 150 ms ya cuentan como
cerrados (`swayshellctl` lo ve así) y no reciben teclado ni ratón; si se vuelve a
abrir el mismo, la animación se invierte sin desaparecer. Abrir otro panel o
cambiar la disposición lo quita al instante. El Dock se oculta sin animación.

El desenfoque del panel no se desplaza: se ve en la posición final desde que
empieza la entrada hasta que termina la salida.

La misma opción gobierna la [ampliación de iconos del Dock](MODULOS.md#dock) de
`crystalshell`.

Está activado por defecto y se guarda en `panels.animation`:

```sh
swayshellctl appearance panels.animation false   # o true
```

Una versión anterior rechaza este campo: borra `panels.animation` de
`config.json` antes de volver atrás.

## Vista de tareas

Solo en `eleven` y `crystalshell`, `swayshellctl task-view` (o **Super+Tab**, si
la combinación estaba libre al instalar o actualizar) abre un panel centrado con
las ventanas abiertas, agrupadas por espacio de trabajo y con las apartadas al
final. Cada ventana muestra su icono y su título; no hay miniaturas. Un clic la
enfoca y cierra el panel. Con el teclado: flechas o Tab para elegir, Intro para
enfocar y Escape para cerrar. Repetir la orden también lo cierra.

## Terminal `foot`

La terminal que se abre con el atajo del compositor (`set $term foot`) sigue el
tema activo igual que las terminales flotantes internas. Al aplicar un tema
(`swayshellctl apply`, `swayshellctl appearance theme …`, o al cambiar el acento,
el modo de panel o la fuente) se regeneran, con el mismo mecanismo que los
colores de Sway, estos archivos:

| Archivo | Contenido |
| --- | --- |
| `~/.config/foot/swayshell-theme.ini` | Fragmento generado con la familia de la `font` configurada (Ajustes, `config.json`) si existe, y si no la del tema —igual que `configuredFont` en `shell/core/Theme.qml`—, a `pixelsize=14`, un punto por encima de los `13` de `Theme.bodyFontSize` que usan las terminales flotantes temáticas y el texto de la interfaz; `pad` igual al `spacing` del tema, `alpha=1.0` (fondo opaco), cursor con la tinta contrastante sobre el acento y los 16 colores ANSI derivados de la paleta |
| `~/.config/foot/foot.ini` | Solo se crea si no existe: el *stub* generado (dos comentarios, uno de ellos el de cabecera `# Generated by swayshell...`, y una línea `include=` con la **ruta absoluta** del fragmento). Lo que escribas debajo del `include` manda sobre el tema |

Los 16 colores ANSI usan la misma asignación que las terminales temáticas de
`shell/core/ThemedTerminal.js`: `regular0=base`, `regular1=critical`,
`regular2=accent`, `regular3=warning`, `regular4-6=accent`, `regular7=text`;
`bright0=muted` y el resto repite los `regular`. El cursor usa la tinta
contrastante sobre el acento (como `accentText` en `shell/core/Theme.qml`) y el
fondo queda siempre opaco (`alpha=1.0`), sea cual sea la transparencia del panel.

**Se respeta la configuración propia**: si ya existe un `~/.config/foot/foot.ini`
tuyo, nunca se sobrescribe ni se elimina al aplicar un tema y el tema no se
aplica allí (se avisa por la salida de error, solo la primera vez y cuando el
tema cambia, no en cada aplicación: «foot: se conserva tu
`~/.config/foot/foot.ini` y el tema no se aplica para no pisarlo»). La única
excepción es la desinstalación, que solo le quita la línea `include=` del tema
(ver Desinstalación). Para aplicar el tema sobre tu configuración, añade a tu
`foot.ini` una línea `include=/ruta/a/swayshell-theme.ini`; las líneas escritas
después del `include` mandan sobre el tema, así que colócalo al principio para
conservar tus propios ajustes.

**Si no tenías `foot.ini`, el stub sustituye al del sistema**: foot lee un
único archivo de configuración, el primero que encuentra entre
`~/.config/foot/foot.ini`, los de `XDG_CONFIG_DIRS` y el
`/etc/xdg/foot/foot.ini` del sistema. Al crear el stub, ese archivo del sistema
deja de leerse y sus valores (tipografía, espaciado, etc.) no se mezclan con el
tema. Si quieres conservarlos, copia el `/etc/xdg/foot/foot.ini` del sistema a
tu `~/.config/foot/foot.ini` y añade la línea `include=` del fragmento al
principio: conviven tus ajustes y el tema.

Ambos archivos se escriben de forma atómica con permisos `0644` y sin invocar
ningún shell. foot solo lee su configuración al arrancar: las terminales ya
abiertas conservan sus colores hasta que las reinicies. Con una ruta explícita
(`sway-autostart.py --colors-only /ruta/al/config`, para instalaciones o
pruebas sobre otra configuración) no se toca `~/.config/foot` en absoluto.

**Desinstalación**: `scripts/install.sh --uninstall` retira
`swayshell-theme.ini` y, solo cuando su contenido es **exactamente** el stub
generado, también el `foot.ini`. Si añadiste tus propios ajustes al stub, ese
`foot.ini` se conserva y solo pierde la línea `include=` del tema —el resto
del archivo, también los bytes que no son UTF-8, se conserva sin cambios,
salvo que la última línea queda terminada en salto de línea si venía sin él—
(se avisa con «Se conserva tu …/foot.ini con tus ajustes; solo se ha quitado
la línea `include=` del tema de foot»); un `foot.ini` tuyo que nunca llevó el
`include` no se toca. Si no se puede editar el archivo, se informa por la
salida de error y la desinstalación termina con error, sin tocarlo.

## Tema `eleven`

`eleven` es un tema **claro** (`panelMode: "light"`) de superficies planas con
tarjetas y controles redondeados. Su paleta es original del autor del proyecto
(gsus67). `eleven-horizon.png` es un fondo original del mismo autor y se distribuye
bajo la misma licencia del proyecto (archivo `LICENSE`); su procedencia consta en
`assets/wallpapers/CREDITS`.

### Barra y fuente

- El tema fija `barHeight: 48` y `barStyle: "plano"`. **Si ya usabas Eleven sin
  una altura propia (`bar.height` en `config.json`), la barra crece.** Para
  conservar la anterior, define `"bar": {"height": 26}`.
- Usa `font: "sans-serif"`, la fuente proporcional del sistema. La fuente
  elegida en `config.json` manda sobre la del tema. Las terminales no admiten
  letra proporcional y siguen con `JetBrainsMono Nerd Font`.
- Los iconos de la barra usan su propia familia, así que la fuente del texto no
  les afecta.
- Solo en Eleven y con `bar.look: "swayshell"` (el predeterminado), la letra y
  los iconos de la barra se escalan con la altura: a 48 px la letra mide 15 px y
  el dibujo del icono 20 px; a 26 px las medidas son las de los demás temas. Con
  `catppuccin` las medidas son las mismas en todos los temas. La excepción son
  los iconos de la barra de tareas y la letra del reloj de dos líneas (ver abajo).

### Barra de tareas y reloj

Solo con Eleven, con cualquier `bar.look`:

- la [barra de tareas](MODULOS.md#barra-de-tareas-integrada) muestra iconos de
  hasta 24 px; la ventana activa tiene un fondo suave y neutro y una pastilla de
  16x3 px en el color de acento (de aviso si es urgente), y las demás ventanas
  abiertas una de 6x3 px;
- esos iconos no miden lo mismo que los demás iconos de la barra: con
  `swayshell` son de 24 px frente a 20 con una barra de 48, y de 18 frente a 13
  con una de 26; con `catppuccin`, de 24 frente a 31 a 48, y de 14 (igual) a 26;
- en una barra vertical estrecha, el hueco de cada botón no supera el ancho de
  la barra;
- su menú contextual se abre separado 12 px del botón, alejándose de la barra;
- el reloj muestra la hora y la fecha en dos líneas cuando la barra es
  horizontal y sus botones miden al menos 30 px. Con `show-date` la fecha lleva
  el día de la semana y el mes abreviados; sin él, es la fecha numérica.

### Disposición Eleven

Elegir el tema `eleven` (desde **Inicio → Apariencia** o con
`swayshellctl appearance theme eleven`) aplica esta disposición, sin pedir
confirmación:

- si la [disposición Crystal](#disposición-crystal) estaba aplicada, primero la
  deshace, de modo que el orden queda como el de Eleven;
- si la disposición Eleven ya estaba aplicada, no cambia la barra ni sustituye
  la copia con la que se deshace;
- salir del tema no la deshace: usa `undo`.

Para elegir el tema sin mover la barra:

```bash
swayshellctl appearance theme eleven --keep-layout
```

También se aplica aparte, con cualquier tema, desde **Inicio → Apariencia →
Disposición Eleven** (pide confirmación) o desde la terminal:

```bash
swayshellctl eleven-layout apply
swayshellctl eleven-layout undo
```

`apply` cambia solo la barra:

- posición inferior, sin margen, y fondo automático en modo y color;
- todos los módulos ordenados como en Windows 11, cada uno por separado:

  | Sección | Orden |
  |---|---|
  | Izquierda | `cpu`, `memory`, `gpu`, `temperature`, `workspaces` |
  | Centro | `startmenu`, `tasks` |
  | Derecha | `vpn`, `bluetooth`, `nightlight`, `display`, `brightness`, `audio`, `network`, `battery`, `tray`, `quicksettings`, `clock`, `power` |

- los módulos que no salen en la tabla (los instalados por ti) a la izquierda,
  después de los anteriores, conservando su orden y los grupos entre ellos. Las
  posiciones intermedias quedan vacías y se quita `bar.groups`.

**Activa la barra de tareas (`tasks`), los ajustes rápidos (`quicksettings`) y
la bandeja del sistema (`tray`)**, que de fábrica están desactivados. No toca el
tema, el estilo, la altura, el acento ni la posición del menú. Si ya habías
aplicado la disposición antes de que incluyera la bandeja, actívala con
`swayshellctl enable tray` en lugar de repetir `apply`, que sustituiría la copia
con la que se deshace; `undo` con esa copia antigua deja `tray` desactivado.

**Apaga los módulos sueltos que el panel de ajustes rápidos ya integra**: `network`
(Wi-Fi), `bluetooth`, `nightlight` (luz nocturna) y `audio` (sonido). Con el tema
Eleven, ese panel muestra sus mosaicos y, debajo, la lista de redes Wi-Fi y de
dispositivos Bluetooth emparejados; mantener también los módulos sueltos duplicaba
los controles. Esas listas no dependen del tema sino del módulo suelto: cada una
aparece solo mientras su módulo (`network` o `bluetooth`) está apagado, también con
el tema clásico, donde el panel las muestra con el mismo foco de teclado que con
los mosaicos; con el módulo suelto activo no se listan, para no duplicarlo. No
apaga `battery` (es la única interfaz de los perfiles de energía) ni
`brightness`.

**Si ya habías aplicado la disposición antes de este cambio**, elegir de nuevo el
tema no quita los módulos duplicados, porque la disposición ya está aplicada y su
copia se conserva. Aplica solo ese paso, sin repetir `apply` ni tocar el resto de
la barra:

```bash
swayshellctl eleven-layout tiles
```

Hace lo mismo que `swayshellctl disable network bluetooth nightlight audio`
(puedes usar este comando, o `disable <módulo>` solo para los que quieras apagar),
y además guarda en la copia el interruptor anterior de los que tuvieran
`enabled: true` explícito, para que `undo` los devuelva. Falla sin cambiar nada si
no hay una disposición aplicada. Para volver a verlos en la barra:
`swayshellctl enable <módulo>`.

Con `eleven-layout tiles` y `crystal-layout tiles`, `undo` solo restaura los
módulos sueltos que tenían `enabled: true` explícito antes de ejecutar `tiles`
(según la copia). Un módulo suelto que ya tenía `enabled: false` explícito antes de
`tiles` no queda en la copia, y `undo` lo deja en su valor por defecto del módulo,
no en `false`. Ese efecto no requiere haber ejecutado `tiles`: ocurre con cualquier
copia que no registrara ese interruptor, por ejemplo una guardada por una versión
anterior; `undo` borra siempre el `enabled` de los módulos que la disposición
toca y solo repone el que la copia recuerda.

Una copia escrita por una versión intermedia puede recordar también `enabled: true`
para `battery` y `brightness`, que esa versión dejó apagados en la configuración.
`undo` (y `tiles`) los vuelve a activar si siguen en `enabled: false`, y avisa de
cuáles ha reactivado; si ya estaban activos o sin interruptor no los toca.
Limitación conocida: si la configuración original no tenía un `enabled` explícito
en `battery` o `brightness` (nunca se guardó ese valor), la copia intermedia
tampoco lo recuerda, y `undo` los deja en `enabled: false`, porque el código no
puede distinguir «no estaba» de «estaba apagado».

`undo`, o **Deshacer disposición Eleven** (sin confirmación), recupera esas
claves de la barra y el estado de los siete módulos tal como estaban antes del
último `apply` que cambió algo. Los cambios posteriores de tema y de otros
módulos se conservan. La copia se guarda en
`~/.local/state/swayshell/eleven-layout.json` y se borra al deshacer.

El centro dispone de menos sitio cuanto más largo sea el lado más ocupado de la
barra: en pantallas estrechas conviene desactivar o mover módulos del lado más ocupado.

### Menú y paneles flotantes

Con Eleven (y con CrystalShell, ver su sección), el menú de Inicio y los paneles flotan:

- se centran en horizontal sobre la pantalla, en lugar de seguir al botón que
  los abre; con la barra a la izquierda o a la derecha se centran en vertical;
- quedan separados 12 px de la barra, con cualquier `bar.style`;
- tienen un borde neutro de 1 px (sin el color de acento), sombra suave y las
  esquinas redondeadas del tema.

El ajuste **Posición menú** se conserva: `button` deja Inicio junto a la barra y
`center` lo pone en el centro de la pantalla. Con `button` y la barra arriba o
abajo, Inicio no se centra como los demás paneles: se ancla a la esquina izquierda
de la pantalla (abajo con la barra abajo, arriba con la barra arriba), a 12 px
del borde, sin alinearse con el botón. Con la barra a la izquierda o a la
derecha se centra en vertical como los paneles.

### Paleta

Paleta del tema (modo claro):

| Clave del tema | Valor | Uso |
| --- | --- | --- |
| `base` | `#f3f3f3` | fondo de ventana |
| `surface` | `#ffffff` | fondo más claro (tarjetas) |
| `text` | `#1b1b1b` | texto principal |
| `muted` | `#626c78` | texto secundario |
| `accent` | `#0067c0` | acento |
| `warning` | `#805b00` | amarillo |
| `critical` | `#b42318` | rojo |

- El bloque `light` repite la misma paleta porque el tema solo define modo
  claro: el tema se ve igual con `bar.panelMode` en `"light"` o en `"dark"`.
- `namedAccents` recoge los ocho tonos del tema (azul, marrón, cian, verde,
  magenta, naranja, rojo y amarillo). Cada par `[colorOscuro, colorClaro]` repite
  el mismo valor, por el motivo anterior. Los nombres de acento pertenecen a
  cada tema: si cambias a un tema que no los define, el acento vuelve a `auto`.
- Los demás niveles de superficie y de texto del tema no tienen clave
  equivalente en el esquema y no se usan. Tampoco hay campo para el color del
  botón de inicio del tema (`#0078d4`), así que no se asigna.
- Todos los colores de texto del tema superan el contraste 4,5:1 sobre `base`
  y `surface` (ver `tests/unit/test_theme.py`).

### Ajustes rápidos

Con Eleven, el panel de Ajustes rápidos cambia sus interruptores por
mosaicos en tres columnas (CrystalShell usa los mismos en dos; ver
[su sección](#tema-crystalshell)): **Wi-Fi**, **Bluetooth**, **Luz nocturna**,
**Sonido** (silencia la salida y muestra el volumen), **Micrófono** (lo
silencia) y **No molestar** (ver
[Notificaciones](NOTIFICACIONES.md#no-molestar-e-historial-eleven-y-crystalshell)).
Debajo quedan los deslizadores de volumen y brillo y, a continuación, las
salidas, la entrada, las fuentes de audio, la batería y los avisos de siempre.

Cada mosaico y control aparece solo si el equipo lo tiene: sin adaptador Wi-Fi
no hay mosaico Wi-Fi, sin salida de audio no hay mosaico de sonido, la luz
nocturna requiere control gamma y «No molestar» requiere el servicio de
notificaciones.

Con el teclado:

- **Tab** recorre los controles y el panel se desplaza hasta el enfocado;
- las **flechas** se mueven entre mosaicos (en los deslizadores siguen
  cambiando el valor);
- **Espacio** o **Intro** accionan el mosaico;
- **Escape** cierra el panel.

El botón de la barra reúne los iconos de red, volumen y batería disponibles; la
batería baja sin cargador se marca en rojo. Si no hay ninguno de los tres,
muestra el icono genérico. Los módulos `network`, `audio` y `battery` siguen
activos: si prefieres un solo botón, desactívalos con
`swayshellctl disable <módulo>`.

### Iconos ocultos

Con el módulo `tray` activo, el cheurón junto a Ajustes rápidos aparece cuando
hay iconos de bandeja o [módulos en la flecha](MODULOS.md#módulos-en-la-flecha)
y abre un panel centrado como los demás de Eleven, con la rejilla de iconos, sus
menús y esos módulos. Los clics, el teclado y los límites están en
[Bandeja del sistema](MODULOS.md#bandeja-del-sistema-opcional-tray).

### Centro de notificaciones

Con Eleven y CrystalShell, el panel del reloj se ensancha y muestra el historial
de avisos agrupado por aplicación (grupos plegables, cada uno con su botón de
borrado), el interruptor **No molestar** y el botón para borrarlo todo (Eleven
sobre el calendario y CrystalShell debajo). Mientras «No molestar» está activo, el reloj de la barra muestra una
campana tachada. Sin el servicio de notificaciones, el panel contiene solo el
calendario. Los límites y la privacidad del historial están en
[Notificaciones](NOTIFICACIONES.md#no-molestar-e-historial-eleven-y-crystalshell).

Con Eleven, los avisos emergentes salen abajo a la derecha, sin tapar la barra
(con la barra inferior quedan sobre el reloj), a la misma distancia del borde que
los paneles flotantes y con su misma sombra. CrystalShell los mantiene arriba a
la derecha.

### Calendario

Con Eleven y CrystalShell, el panel del reloj tiene su propio calendario. De
arriba abajo:

- la fecha larga de hoy;
- el mes mostrado, con los botones **Hoy**, anterior y siguiente;
- los días de la semana, que empieza en lunes en todos los idiomas;
- seis filas de días, para que el panel no cambie de alto al cambiar de mes. Los
  días de otros meses se ven atenuados y hoy va dentro de un círculo del color
  de acento.

Los botones se accionan con ratón, **Espacio** o **Intro**. Con el ajuste
[`show-week-numbers`](MODULOS.md) del módulo `clock` aparece a la izquierda el
número de semana ISO 8601: la semana pertenece al año de su jueves.

### Fondo `assets/wallpapers/eleven-horizon.png`

El esquema de un tema no incluye fondos, así que el fondo del tema Eleven
(`assets/wallpapers/eleven-horizon.png`, 2560x1440) se empaqueta junto al resto
de fondos y se documenta su procedencia en `assets/wallpapers/CREDITS`. Para
usarlo, elígelo en **Inicio → Apariencia → Fondos**, donde aparecen los fondos
empaquetados junto a los de tus carpetas de imágenes.

## Tema `crystalshell`

Se elige en **Inicio → Apariencia → Tema** o con
`swayshellctl appearance theme crystalshell`. Define la paleta, las formas, la
altura de la barra, unos paneles flotantes, un
[diseño propio de Inicio](STARTMENU.md#diseño-crystal) y los Ajustes rápidos en
mosaicos, sin cambiar la distribución interna de los demás paneles.

- Inicio y los paneles flotan a 8 px de la barra, con sombra y borde neutro.
  Se abren centrados sobre el control que los llama (en barras laterales, a su
  altura) y, si caben, dejan al menos 8 px con los bordes de la pantalla a lo
  largo de la barra; si no, se centran. Con Inicio en el centro de la pantalla,
  sigue ahí.
- En modo cristal, el desenfoque se recoge un poco hacia dentro para que no
  asome por las esquinas redondeadas.

- Modo oscuro de forma predeterminada; `bar.panelMode: "light"` usa la paleta
  clara.
- Fuente `sans-serif`, radio 14, radio de controles 10, radio de paneles 16,
  borde de 1 px, interruptores redondeados y filas en tarjeta.
- `barHeight: 30` y `barStyle: "plano"`. **Si no tienes una altura propia
  (`bar.height` en `config.json`), la barra crece de 26 a 30 px.** Para
  conservar la anterior, añade `"bar": {"height": 26}`.
- El fondo automático de la barra es de cristal (`barBackgroundMode: "glass"`),
  pero solo se aplica con `bar.background.mode: "auto"`. Con cualquier otro
  valor manda el tuyo: la configuración predeterminada trae `solid` y las
  antiguas pueden tener `transparent`. Para ver el cristal, ejecuta
  `swayshellctl appearance background.mode auto`.
- La transparencia automática en cristal es del 16 % en la barra y en los
  paneles (otros temas usan 40 % y 20 %), para que el texto siga legible sin
  desenfoque. Con `panels.background.mode: "auto"`, los paneles siguen a la
  barra. Si fijas un porcentaje, manda el tuyo.
- El botón de Inicio usa el color de acento y mide al menos 40 px de ancho.
- Ajustes rápidos muestra en un solo botón los iconos de red, volumen y batería
  disponibles; si no hay ninguno, conserva su icono general.
- El panel de Ajustes rápidos muestra los mismos seis
  [mosaicos que Eleven](#ajustes-rápidos) en dos columnas, con el icono en un
  círculo que toma el color de acento cuando está activo. Volumen y brillo van
  en sendas tarjetas. Las flechas, **Tab**, **Espacio**, **Intro** y **Escape**
  funcionan igual, y un mosaico sin su hardware o servicio no deja hueco.
- El panel del reloj muestra el [calendario](#calendario) y, debajo, el
  [centro de notificaciones](#centro-de-notificaciones) de Eleven, cada uno en
  su tarjeta. **No molestar** silencia los avisos no críticos, desde ese panel o
  desde su mosaico.
- Elegir el tema aplica su disposición de la barra (ver «Disposición Eleven»); con `--keep-layout` no se toca. Alternar entre Eleven y Crystal descarta los cambios manuales de orden hechos después de aplicar la disposición.

| Clave del tema | Oscuro | Claro | Uso |
| --- | --- | --- | --- |
| `base` | `#1b1d24` | `#eef0f5` | fondo de ventana |
| `surface` | `#2b2e38` | `#ffffff` | tarjetas |
| `text` | `#f3f4f8` | `#1d2029` | texto principal |
| `muted` | `#aab0bf` | `#4a5163` | texto secundario |
| `accent` | `#8fb4ff` | `#304c9e` | acento |
| `warning` | `#f0c36a` | `#654700` | amarillo |
| `critical` | `#ff9d96` | `#9a1f19` | rojo |

Estos colores y los acentos con nombre alcanzan al menos 4,5:1 sobre `base` y
`surface` opacos, y sobre `base` con el cristal automático encima de un fondo
blanco o negro puro. Un color o un porcentaje de transparencia elegidos a mano y
el modo `transparent` quedan fuera de esa medida.

### Disposición Crystal

Elegir el tema `crystalshell` (desde **Inicio → Apariencia** o con
`swayshellctl appearance theme crystalshell`) aplica esta disposición, dock
incluido, sin pedir confirmación:

- si la [disposición Eleven](#disposición-eleven) estaba aplicada, primero la
  deshace, de modo que el orden queda como el de Crystal;
- si la disposición Crystal ya estaba aplicada, no la repite ni sustituye la
  copia con la que se deshace;
- salir del tema no la deshace: usa `undo`.

Con `swayshellctl appearance theme crystalshell --keep-layout` se elige el tema
sin mover la barra ni encender el dock. La disposición también se aplica aparte,
con cualquier tema, desde **Inicio → Apariencia → Disposición Crystal** (pide
confirmación) o desde la terminal:

```bash
swayshellctl crystal-layout apply
swayshellctl crystal-layout undo
```

`apply` cambia solo la barra, el dock y ocho módulos:

- barra arriba, sin margen, y fondo automático en modo y color;
- todos los módulos ordenados como en macOS, cada uno por separado, con el
  [menú del sistema](MODULOS.md#menú-del-sistema-solo-crystalshell)
  (`systemmenu`) y el de sesión (`power`) junto a Inicio y el reloj en el extremo
  derecho:

  | Sección | Orden |
  |---|---|
  | Izquierda | `startmenu`, `systemmenu`, `power`, `workspaces`, `tasks` |
  | Derecha | `cpu`, `memory`, `gpu`, `temperature`, `nightlight`, `vpn`, `bluetooth`, `display`, `brightness`, `audio`, `battery`, `network`, `tray`, `quicksettings`, `clock` |

- los módulos que no salen en la tabla (los instalados por ti) a la derecha,
  antes de los anteriores, conservando su orden y los grupos entre ellos. El
  centro queda vacío y se quita `bar.groups`;
- **enciende el dock** abajo (`dock.enabled` y `dock.position`), el **menú del
  sistema** (`systemmenu`), los **ajustes rápidos** (`quicksettings`) y la
  **bandeja** (`tray`);
- **apaga la barra de tareas** (`tasks`), porque el dock la sustituye. Si la
  vuelves a encender, aparece junto a los espacios de trabajo;
- **apaga los módulos sueltos que los ajustes rápidos ya integran**: `network`
  (Wi-Fi), `bluetooth`, `nightlight` y `audio`. No apaga `battery` ni
  `brightness`. Si ya habías aplicado la disposición antes de este cambio, aplica
  solo este paso con `swayshellctl crystal-layout tiles` (sin repetir `apply`; ver
  [Disposición Eleven](#disposición-eleven)); falla sin cambiar nada si no hay una
  disposición aplicada.

No toca el tema, el estilo, la altura, el acento, `dock.autohide` ni la
posición del menú.

`undo`, o **Deshacer disposición Crystal** (sin confirmación), recupera esas
claves de la barra, del dock y de los ocho módulos tal como estaban antes del
último `apply` que cambió algo. Los cambios posteriores de tema y de otros
módulos se conservan. La copia se guarda en
`~/.local/state/swayshell/crystal-layout.json` y se borra al deshacer. Si ya
habías aplicado la disposición antes de que incluyera el menú del sistema,
actívalo con `swayshellctl enable systemmenu`.

Mientras exista la copia de la [disposición Eleven](#disposición-eleven),
`crystal-layout` se niega a aplicar, a deshacer y también a ejecutar `tiles`
(que reescribe la copia de Crystal con lo que la configuración dice ahora, cambios
de Eleven incluidos): ejecuta antes `swayshellctl eleven-layout undo`. Así las dos
se deshacen siempre en orden, con Eleven encima de Crystal.

### Fondo `assets/wallpapers/crystalshell-1.png`

Fondo abstracto original de 2560×1440 (degradado con láminas translúcidas),
dibujado por `scripts/make-crystal-wallpaper.py` y sin metadatos. Elegir el tema
no lo pone: se elige en **Inicio → Apariencia → Fondos**. Su procedencia está en
`assets/wallpapers/CREDITS`.

## Límites

Un tema controla **colores, formas (`shape`), fuentes, radios, espaciado y
valores por defecto de estilo/altura/opacidad**. Un tema **no** cambia la
distribución interna de los paneles, el comportamiento de los módulos ni el
diseño de la interfaz en QML, y nunca ejecuta código ni scripts. La excepción
son los nombres `eleven` y `crystalshell`, que seleccionan presentaciones
incluidas en swayshell; el JSON del tema sigue sin cambiar la distribución ni
ejecutar código.
