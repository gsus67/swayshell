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
El botón de la barra usa el acento y reserva al menos 44 px de ancho para el
clic (44 px a 100 %, y crece con el tamaño del texto; en barras verticales esa
dimensión sigue el eje de la barra).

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
| `font` | Cadena `[A-Za-z0-9 -]{0,64}` | Familia de texto. `JetBrainsMono Nerd Font` es el valor predeterminado (no está en los repositorios oficiales de Fedora: sin ella se usa otra fuente del sistema, véase [Iconos y fuentes en Fedora](MODULOS.md#iconos-y-fuentes-en-fedora)) y `font` en `config.json` tiene prioridad |
| `iconFont` | Cadena `[A-Za-z0-9 -]{0,64}` | Familia Nerd para iconos (`""` = detección automática; `bar.iconFont` tiene prioridad) |
| `radius` | Entero `0`–`48` px | Radio general por defecto |
| `spacing` | Entero `2`–`24` px | Espaciado base de paneles y controles |
| `barStyle` | `"plano"` o `"gotas"` | Estilo de barra si `bar.style` falta o vale `"auto"` |
| `barBackgroundMode` | `"solid"`, `"glass"` o `"transparent"` | Modo de la barra con `bar.background.mode: "auto"`. Usa `"solid"` si el tema omite esta clave |
| `panelMode` | `"dark"` o `"light"` | Paleta usada con `bar.panelMode: "auto"`. Usa `"dark"` si el tema omite esta clave |
| `barHeight` | Entero `24`–`96` px | Altura de barra predeterminada si `config.json` no define `bar.height` |
| `panelOpacity` | Número finito `0.0`–`1.0` | Multiplicador del alfa de los paneles cuando `config.json` omite `bar.panelOpacity` |
| `wallpaper` | Nombre de archivo `png`, `jpg` o `jpeg` | [Fondo predeterminado](#fondo-predeterminado-de-cada-tema) del tema, entre los de `assets/wallpapers` |

## Ejemplo completo

```json
{
  "base": "#202020",
  "surface": "#2d2d2d",
  "text": "#ffffff",
  "muted": "#a1a1a1",
  "accent": "#3b9eea",
  "warning": "#ffb900",
  "critical": "#ff6b6b",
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
    "orange": ["#f96f1c", "#b44000"],
    "pink": ["#f76998", "#c30052"],
    "purple": ["#ca70e1", "#882e9e"]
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

La misma opción gobierna la [ampliación de iconos del Dock](MODULOS.md#dock) de
`crystalshell`.

En cambio, el fundido del aviso de miniaturas de la barra de tareas y el Dock
usa `panels.animation` en todos los temas.

Está activado por defecto y se guarda en `panels.animation`:

```sh
swayshellctl appearance panels.animation false   # o true
```

Una versión anterior rechaza este campo: borra `panels.animation` de
`config.json` antes de volver atrás.

## Tamaño del texto

Inicio → Sistema → Ajustes → Pantalla → «Tamaño del texto de la interfaz» (o
`swayshellctl appearance textScale 130`) escala el texto de swayshell al 100 % (por defecto),
115 %, 130 % o 150 %. Los paneles y los menús se dimensionan desde el texto,
así que crecen con él. La barra también crece: su altura es `bar.height` al
100 % y, con más texto, `bar.height` multiplicada por el porcentaje (con 96
como máximo), y el texto de la barra sigue a esa altura, así que no se corta.
`bar.height` en `config.json` no cambia: solo cambia la altura con la que se
dibuja la barra, y por eso elegir un tamaño en Ajustes no cierra el panel de Inicio. El
cambio se aplica al instante, sin reiniciar, en todos los temas, y «Por defecto»
(`100`) lo restaura. Con `bar.look: "swayshell"` (el predeterminado), los
tamaños fijos de la barra crecen con el mismo porcentaje en todos los temas:
los huecos y los iconos de los controles, la marca y el hueco de los espacios
de trabajo y el relleno de la barra (con 150 %, un espacio de trabajo pasa de
19 a 29 px de paso). En todos los aspectos crecen además los anchos mínimos de
los botones de Inicio (con Eleven y Crystal), del menú del sistema (con
Crystal) y de Ajustes rápidos, la marca de estado de los botones (1 px de
grosor a 100 %; véase [Estilo de barra](MODULOS.md#estilo-de-barra)) y el
hueco mínimo entre las secciones de la barra (`spacing`). En Eleven los huecos
y los iconos de los controles crecen también con su altura, que ya incluye el
porcentaje: se aplica el mayor de los dos factores, nunca los dos
multiplicados; el relleno de la barra y la píldora y los márgenes de la barra
de tareas siguen solo el tamaño del texto. A 100 % no cambia ninguna medida,
con ninguna altura de barra. Con `catppuccin` el texto y los iconos se derivan
de la altura de la barra, que ya crece, y el relleno (la mitad de `spacing`,
4 px en los temas incluidos, y nunca menos de 2 px), el espaciado entre
controles (la mitad del relleno, 2 px en los temas incluidos) y el margen
vertical de los controles y de sus iconos (4 px) siguen el tamaño del texto
(6 px, 3 px y 6 px con 150 %). También crece el texto de las terminales
flotantes temáticas (el administrador de tareas y la información del sistema,
entre otras): usan
`Theme.bodyFontSize` como `pixelsize` de `foot`, de 13 a 20 píxeles. El
porcentaje de batería de la barra de Eleven y Crystal sigue a la altura de la
barra, que sí crece.

La terminal que se abre con el atajo del compositor (`foot`, véase «Terminal
`foot`») y la ventana del instalador siguen el mismo valor: `foot` pasa de 14 a
16, 18 y 21 píxeles con 115, 130 y 150 %, y el instalador, que lee `textScale`
de `config.json`, escala sus textos, botones y tamaño de ventana (sin pasar del
tamaño de la pantalla más pequeña). Si `config.json` no declara `textScale`
(una primera instalación, por ejemplo), `foot` conserva `pixelsize=14` y el
instalador se ve como siempre.

Con el mismo valor se fija el factor de texto de las aplicaciones GTK
(`text-scaling-factor` de `org.gnome.desktop.interface`, con el mismo mecanismo
que el tema GTK), pero solo mientras `config.json` declara `textScale`: la
primera vez que lo cambias (también con «Por defecto», que escribe 100 y deja el
factor en 1.00) o si ya lo escribiste a mano. Mientras `config.json` no lo
declara, swayshell no toca ese ajuste y conserva el valor de accesibilidad que
ya tuvieras en `gsettings`. No hay un mecanismo equivalente para las
aplicaciones Qt: las aplicaciones Qt conservan su tamaño. No se añade ninguna
comprobación al arrancar. Se guarda en `textScale` (entero; una versión anterior
rechaza este campo: bórralo de `config.json` antes de volver atrás). Un valor no
válido en `resolved.json` se ignora con un aviso y se usa 100, sin descartar el
resto.

La ventana de autenticación de Polkit (`swayshell-polkit.service`) es un proceso
aparte, con su propio canal de seguridad que no lee la configuración de la
interfaz: conserva siempre el tamaño del 100 %.

**Desinstalación**: `scripts/install.sh --uninstall` no toca `gsettings`, así que
el `text-scaling-factor` que fijó swayshell (por ejemplo 1.50) se queda como
estaba. Para llevarlo a 1.00 o al valor del sistema (no al que tenías antes de
usar esta función), elige «Por defecto» antes de desinstalar (fija 1.00) o,
después, ejecuta
`gsettings reset org.gnome.desktop.interface text-scaling-factor` (valor por
defecto del esquema).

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
(`swayshellctl apply`, `swayshellctl appearance theme …`, o al cambiar el
acento, el modo de panel, la fuente o el tamaño del texto) se regeneran, con el
mismo mecanismo que los colores de Sway, estos archivos:

| Archivo | Contenido |
| --- | --- |
| `~/.config/foot/swayshell-theme.ini` | Fragmento generado con la familia de la `font` configurada (Ajustes, `config.json`) si existe, y si no la del tema —igual que `configuredFont` en `shell/core/Theme.qml`—, a `pixelsize=14`, un punto por encima de los `13` de `Theme.bodyFontSize` (al 100 %; con el tamaño del texto de la interfaz llega a `20` con 150 %) que usan las terminales flotantes temáticas y el texto de la interfaz; con `textScale` declarado en `config.json` el tamaño sigue al texto (`16`, `18` y `21` con 115, 130 y 150 %) y sin declararlo se queda en `14`; `pad` igual al `spacing` del tema, `alpha=1.0` (fondo opaco), cursor con la tinta contrastante sobre el acento y los 16 colores ANSI derivados de la paleta |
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

**Desinstalación**: `scripts/install.sh --uninstall` retira `swayshell-theme.ini` solo si es
el generado; uno personalizado se conserva y se avisa. Retira `foot.ini` solo si su contenido
es **exactamente** el stub generado. Si tiene tus ajustes, se conserva y solo pierde la línea
`include=` del tema; se avisa con «Se conserva tu …/foot.ini con tus ajustes; solo se ha
quitado la línea `include=` del tema de foot». El resto del archivo no cambia, tampoco los
bytes que no son UTF-8, salvo que la última línea acaba en salto de línea si venía sin él.
Un `foot.ini` tuyo que nunca llevó el `include` no se toca.

Si no se puede editar `foot.ini`, se informa por la salida de error y la desinstalación
termina con error. Se conservan `foot.ini` y el tema de foot, así el `include=` no apunta a
un tema borrado. Antes ya se ha retirado lo que corresponde de las unidades, los bloques de
Sway y del perfil de inicio y los enlaces `app`, `cli` y `keys`. Corrige el problema y repite
`--uninstall`.

Un `foot.ini` que es un enlace simbólico (por ejemplo a tus dotfiles) nunca se toca. Si el
tema ya no existe y el enlace, legible, conserva su línea `include=`, se avisa por la salida
de error («Tu …/foot.ini es un enlace simbólico y no se ha tocado…») para que la quites a
mano. No hay aviso si el enlace no contiene esa línea, si se conserva un tema personalizado
o si el enlace está roto o no se puede leer. El `--dry-run` no muestra ese aviso: anuncia
foot con un texto general.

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
  hasta 24 px (a 100 % del tamaño del texto; el tope crece con él); la ventana
  activa tiene un fondo suave y neutro y una pastilla de 16x3 px en el color de
  acento (de aviso si es urgente), y las demás ventanas abiertas una de 6x3 px
  (medidas a 100 %:
  los márgenes del fondo y la pastilla crecen solo con el tamaño del texto);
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

Elegir el tema `eleven` (desde **Inicio → Apariencia**, con
`swayshellctl appearance theme eleven` o con
`swayshellctl apply --appearance theme eleven`) aplica esta disposición, sin
pedir confirmación:

- si la [disposición Crystal](#disposición-crystal) estaba aplicada, primero la
  deshace, de modo que el orden queda como el de Eleven;
- si `eleven` ya es el tema en uso y la disposición está aplicada, no cambia la
  barra ni sustituye la copia con la que se deshace;
- si vuelves a `eleven` desde otro tema y la copia sigue ahí (por ejemplo, tras
  usar `--keep-layout`), ordena la barra de nuevo y conserva esa copia;
- elegir un tema que no trae disposición la quita, igual que `undo`.

Lo que indiques en el mismo comando con `--appearance`, `--enable` o `--disable`
manda sobre la disposición:

```bash
swayshellctl apply --appearance theme eleven --appearance position top
```

Para elegir el tema sin mover la barra:

```bash
swayshellctl appearance theme eleven --keep-layout
swayshellctl apply --appearance theme eleven --keep-layout
```

Una copia para deshacer dañada o ilegible no impide cambiar de tema: se avisa
por la salida de errores y la copia se conserva. Al elegir `eleven` con la copia
de Crystal dañada, Eleven se aplica encima. Como las copias solo se deshacen en
orden (primero la de Eleven), con la copia de Eleven dañada elegir
`crystalshell` cambia el tema sin mover la barra. Al elegir un tema sin
disposición, la copia dañada y las que queden debajo se conservan sin deshacer.

Con el tema `eleven` aplicado también está en **Inicio → Apariencia →
Disposición** (aplicar pide confirmación); desde la terminal funciona con
cualquier tema:

```bash
swayshellctl eleven-layout apply
swayshellctl eleven-layout undo
```

`apply` cambia solo la barra:

- posición inferior, sin margen, y fondo automático en modo y color;
- todos los módulos, cada uno por separado: monitores a la izquierda, Inicio y
  tareas en el centro, esquina de la bandeja a la derecha:

  | Sección | Orden |
  |---|---|
  | Izquierda | `cpu`, `memory`, `gpu`, `temperature`, `workspaces` |
  | Centro | `startmenu`, `tasks` |
  | Derecha | `vpn`, `bluetooth`, `nightlight`, `display`, `brightness`, `audio`, `network`, `battery`, `tray`, `quicksettings`, `clock`, `power` |

- los módulos que no salen en la tabla (los instalados por ti) a la izquierda,
  después de los anteriores, conservando su orden y los grupos entre ellos. Las
  posiciones intermedias quedan vacías y se quita `bar.groups`.

**Activa la barra de tareas (`tasks`), los ajustes rápidos (`quicksettings`) y
la bandeja del sistema (`tray`)**, que de fábrica están desactivados.

No toca el
tema, el estilo, la altura, el acento ni la posición del menú. Si ya habías
aplicado la disposición antes de que incluyera la bandeja, actívala con
`swayshellctl enable tray`. Repetir `apply` también la activa, vuelve a ordenar la
barra y conserva la copia anterior; `undo` con esa copia antigua deja `tray`
desactivado.

**Apaga los módulos sueltos que el panel de ajustes rápidos ya integra**: `network`
(Wi-Fi), `bluetooth`, `nightlight` (luz nocturna) y `audio` (sonido). Con el tema
Eleven, ese panel muestra sus mosaicos y, debajo, la lista de redes Wi-Fi y de
dispositivos Bluetooth emparejados; mantener también los módulos sueltos duplicaba
los controles. La lista de cada uno aparece mientras su módulo (`network` o
`bluetooth`) está apagado, también con el tema clásico, donde el panel las muestra
con el mismo foco de teclado que con los mosaicos; con el módulo suelto visible en
la barra no se listan, para no duplicarlo. No apaga `battery` (su panel es la única
interfaz de los perfiles de energía; la barra oculta su botón mientras los ajustes
rápidos muestran la batería, ver [Ajustes rápidos](#ajustes-rápidos)) ni
`brightness`.

**Si ya habías aplicado la disposición antes de este cambio**, elegir de nuevo el
tema en uso no quita los módulos duplicados, porque la disposición ya está aplicada y su
copia se conserva. Aplica solo ese paso, sin repetir `apply` ni tocar el resto de
la barra:

```bash
swayshellctl eleven-layout tiles
```

Hace lo mismo que `swayshellctl disable network bluetooth nightlight audio`
(puedes usar este comando, o `disable <módulo>` solo para los que quieras apagar),
y además guarda en la copia el interruptor original de cada uno de esos módulos
sueltos: `enabled: true`, `enabled: false` o ninguno (un módulo sin interruptor
queda anotado como tal en la copia). `undo` devuelve exactamente ese estado, sea
cual sea, también el `enabled: false` explícito, y quita el `enabled` de los que no
lo tenían. Si la copia ya recuerda un módulo, `tiles` no lo vuelve a anotar, así que
repetirlo no toma por original el `enabled: false` que escribió una ejecución
anterior. Falla sin cambiar nada si no hay una disposición aplicada. Para volver a
verlos: `swayshellctl enable <módulo>` los activa de nuevo, pero mientras el botón de
Ajustes rápidos sustituya a uno, la barra no lo dibuja (su icono está en el botón; ver
[Sin iconos repetidos](#sin-iconos-repetidos)). La barra solo lo recupera cuando ese botón
deja de sustituirlo (otro tema, o `quicksettings` quitado o guardado en la flecha).

Una copia guardada por una versión que no registraba esos interruptores se completa
con `tiles` a partir de la configuración actual: lo que tengan ahí (`true` o
`false` explícito, o ninguno) pasa a ser lo que `undo` devuelve. Si todos están ya
apagados, `tiles` no cambia la configuración pero sí completa la copia.

`battery` y `brightness` ya no son módulos sueltos de este paso: `apply` y `tiles`
no los tocan. Una copia escrita por una versión intermedia puede recordar
`enabled: true` para ellos, porque esa versión los dejó apagados en la
configuración. `undo` (y `tiles`) los vuelve a activar si siguen en
`enabled: false`, y avisa de cuáles ha reactivado; si ya estaban activos o sin
interruptor no los toca.

`undo`, o **Quitar disposición Eleven** (sin confirmación), recupera esas
claves de la barra y el estado de los siete módulos tal como estaban antes del
último `apply` que cambió algo. Los cambios posteriores de tema y de otros
módulos se conservan. La copia se guarda en
`~/.local/state/swayshell/eleven-layout.json` y se borra al deshacer.

El centro dispone de menos sitio cuanto más largo sea el lado más ocupado de la
barra: en pantallas estrechas conviene desactivar o mover módulos del lado más ocupado.

### Menú y paneles flotantes

Con Eleven (y con CrystalShell, ver su sección), el menú de Inicio y los paneles flotan:

- se abren junto al módulo que los llama: centrados sobre él (en barras
  laterales, a su altura) y, si caben, a 12 px como mínimo de los bordes de la
  pantalla a lo largo de la barra; si no, se centran;
- quedan separados 12 px de la barra, con cualquier `bar.style`;
- tienen un borde neutro de 1 px (sin el color de acento), sombra suave y las
  esquinas redondeadas del tema.

El ajuste **Posición menú** se conserva: `button` (el predeterminado) abre
Inicio junto al botón de Inicio, y `center` lo pone en el centro de la pantalla.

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
**Sonido** (silencia la salida y muestra el volumen) y **Micrófono** (lo
silencia). **No molestar** no tiene mosaico aquí: su interruptor está en el
centro de notificaciones del panel del reloj (ver
[Notificaciones](NOTIFICACIONES.md#no-molestar-e-historial-eleven-y-crystalshell)).
Debajo quedan los deslizadores de volumen y brillo y, a continuación, las
salidas, la entrada, las fuentes de audio, la batería y los avisos de siempre.

Cada mosaico y control aparece solo si el equipo lo tiene: sin adaptador Wi-Fi
no hay mosaico Wi-Fi, sin salida de audio no hay mosaico de sonido, la luz
nocturna requiere control gamma.

Con el teclado:

- **Tab** recorre los controles y el panel se desplaza hasta el enfocado;
- las **flechas** se mueven entre mosaicos (en los deslizadores siguen
  cambiando el valor);
- **Espacio** o **Intro** accionan el mosaico;
- **Escape** cierra el panel.

El botón de la barra reúne los iconos de red, Bluetooth, volumen y batería
disponibles, en ese orden, con la misma condición que su módulo suelto (el de
volumen sigue ahí sin dispositivo de salida, con el icono de salida ausente); la
batería baja sin cargador se marca en rojo. Si no hay ninguno de los cuatro,
muestra el icono genérico. **No molestar** no tiene módulo propio: está en
su mosaico y en el centro de notificaciones.

Un clic en un icono abre directamente lo suyo (red, Bluetooth, audio, pantallas
o batería). Si ese módulo está apagado, se abre el panel de Ajustes rápidos en esa
parte. En el resto del botón, el clic abre Ajustes rápidos.

#### Sin iconos repetidos

Con Eleven o CrystalShell, mientras este botón está en la barra, los módulos
sueltos `network`, `bluetooth`, `audio` y `battery` cuyo icono ya muestra no aparecen, sin
huecos. No se cambia la configuración: al elegir otro tema, o si quitas
`quicksettings`, vuelven a la barra al momento. Se decide en cada pantalla, según
cómo quedaría la barra con esos módulos ya ocultos: si el botón no cabría en ella
(por ejemplo, en una sección central porque otra ganaría sitio) o está guardado en
la flecha de la bandeja, no se oculta nada.

- Con otro tema, el botón dibuja la tira de iconos solo mientras declara algún módulo
  como suyo, y solo con los iconos de esos módulos: los demás siguen en la barra y no
  se repiten. Sin ninguno, vuelve el icono genérico. Lo declarado sale solo del estado
  del propio botón (la bandeja y la disposición), nunca de lo que la barra le asigna:
  así su ancho no depende de la respuesta de la barra y no puede entrar en un bucle de
  quitar y devolver módulos. Son dos casos: un módulo guardado en la flecha de la
  bandeja y un módulo suelto (`network`, `bluetooth`, `audio` o `battery`) que apagó
  la disposición. El segundo es el de la disposición Eleven o Crystal aplicada desde
  la terminal con otro tema (por ejemplo `swayshellctl eleven-layout apply` o
  `crystal-layout apply` con `cielo` o `retro-terminal` en uso): apaga `network`,
  `bluetooth` y `audio`, que no están en la barra ni en la bandeja, y el botón
  conserva su estado (red, Bluetooth y volumen) en lugar de quedarse con el icono
  genérico. Para saber qué apagó la disposición, el shell lee la copia que esta guarda
  para deshacerla (`eleven-layout.json` o `crystal-layout.json` en
  `~/.local/state/swayshell/`): un módulo suelto que apagaste tú antes de aplicar la
  disposición (por ejemplo la batería) no reaparece como icono, ni siquiera con otro
  tema. La copia solo guarda su estado en ese momento: uno que reactivas después y
  vuelves a apagar sí se muestra, como uno que apagó la disposición. Un módulo
  suelto que sigue encendido conserva su botón y no se repite aquí. Con el módulo
  apagado por la disposición pero sin nada que mostrar (sin servicio de red, sin
  adaptador Bluetooth, sin servicio de audio), tampoco se declara y vuelve el icono
  genérico; el audio, en cambio, se muestra aunque no haya dispositivo de salida
  (con el icono de salida ausente) cuando lo apagó la disposición o lo lleva el botón.
- Los paneles de los módulos sin botón propio en la barra (ocultos por este o
  recortados por falta de sitio) siguen abriéndose con sus atajos y órdenes,
  anclados a este botón; los de los módulos guardados en la bandeja, a la flecha.
  Si en la barra no hay ningún botón visible que pueda abrirlo (tampoco este ni la
  flecha), el panel se abre igualmente, al final de la barra; así se abren también
  los paneles de los módulos ocultos porque no tienen nada que mostrar.
- El panel de Ajustes rápidos tiene una fila **Red** (punto de acceso, cable y
  DNS) y la fila de la batería (perfiles de energía) abre su panel, ambas solo
  mientras el módulo no tiene botón propio en la barra de esa pantalla y este
  botón está en ella. Con el Bluetooth en ese caso (suelto y activado, pero sin botón
  en la barra porque este lo sustituye) el panel muestra la lista de dispositivos y
  la gestión (olvidar, buscar y emparejar), como con el módulo suelto apagado; si el
  módulo conserva su botón, no se repiten.
- La rueda y el clic central sobre el botón cambian y silencian el volumen.
- El porcentaje de batería se escribe en el botón, junto a su icono, mientras el
  ajuste «Mostrar % en la barra» (`show-percent`) del módulo `battery` está
  activado; en una barra vertical no se escribe, como en el módulo suelto.
  Excepción: con `battery` guardado en la bandeja (en la flecha), el botón no
  escribe el porcentaje aunque `show-percent` esté activado.

### Iconos ocultos

Con el módulo `tray` activo, el cheurón junto a Ajustes rápidos aparece cuando
hay iconos de bandeja o [módulos en la flecha](MODULOS.md#módulos-en-la-flecha)
y abre un panel junto al cheurón, como los demás de Eleven, con la rejilla de iconos, sus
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

### Fondo predeterminado de cada tema

La clave opcional `wallpaper` de un tema nombra un fondo empaquetado en
`assets/wallpapers` (solo el nombre del archivo: `png`, `jpg` o `jpeg`):

| Tema | Fondo |
| --- | --- |
| `eleven` | `eleven-horizon.png` |
| `crystalshell` | `crystalshell-1.png` |
| `cielo` | `swayshell-aurora-fiordo.jpeg` |
| `retro-terminal` | `swayshell-maple-1.png` |

Al cambiar de tema, el fondo predeterminado del bloque gestionado de Sway pasa a
ser el suyo. Un fondo elegido por ti (en **Inicio → Apariencia → Fondos** o en tu
configuración de Sway) tiene prioridad y no se sustituye. Un tema sin la clave, o
cuyo archivo no existe, usa `swayshell-maple-1.png`. La procedencia de cada
imagen está en `assets/wallpapers/CREDITS`.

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
- La transparencia automática en cristal pide el 16 % en la barra y en los
  paneles (otros temas piden 40 % y 20 %), para que el texto siga legible sobre
  cualquier fondo. Ese valor es el que se pide: se recorta al tope de contraste
  de cada tema (ver «Contraste» más abajo), así que en un tema con tintas poco
  contrastadas el porcentaje real es menor. Con `panels.background.mode: "auto"`,
  los paneles siguen a la barra. Si fijas un porcentaje, manda el tuyo, también
  recortado a ese tope.
- El botón de Inicio usa el color de acento y mide al menos 40 px de ancho.
- Ajustes rápidos muestra en un solo botón los iconos de red, Bluetooth, volumen y
  batería disponibles; si no hay ninguno, conserva su icono general. Los módulos sueltos
  con esos iconos no se repiten a su lado (ver
  [Sin iconos repetidos](#sin-iconos-repetidos)). Como en la barra de Eleven, un clic
  en un icono abre directamente lo suyo.
- El panel de Ajustes rápidos muestra los mismos seis
  [mosaicos que Eleven](#ajustes-rápidos) en dos columnas, con el icono en un
  círculo que toma el color de acento cuando está activo. Volumen, micrófono,
  brillo y las listas de redes Wi-Fi y dispositivos Bluetooth, cuando aparecen,
  van en sendas tarjetas. Las flechas, **Tab**, **Espacio**, **Intro** y
  **Escape** funcionan igual, y un mosaico sin su hardware o servicio no deja
  hueco.
- El panel del reloj muestra el [calendario](#calendario) y, debajo, el
  [centro de notificaciones](#centro-de-notificaciones) de Eleven, cada uno en
  su tarjeta. **No molestar** silencia los avisos no críticos, desde ese panel o
  desde su mosaico.
- Elegir el tema aplica su disposición de la barra (ver «Disposición Crystal»); con `--keep-layout` no se toca. Alternar entre Eleven y Crystal descarta los cambios manuales de orden hechos después de aplicar la disposición.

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
`surface` opacos y sobre el cristal de los paneles encima de un fondo blanco o
negro puro. Para que se cumpla con cualquier porcentaje, la transparencia de los
paneles y la de la barra (modos `glass` y `transparent`) no pasa del límite que
cada tema aguanta con esa medida, en claro y en oscuro, sin contar con ningún
desenfoque: el deslizador de **Apariencia → Paneles** y el de **Barra** muestran
ese tope en lugar de los máximos fijos (25 % y 32 % en los paneles, 80 % y 100 %
en la barra). En los temas incluidos el tope queda entre el 2 y el 12 % en los
paneles y entre el 2 y el 24 % en la barra, muy por debajo de esos máximos, que
por eso no se alcanzan y dejan cristal y transparente con el mismo tope. Si un
tema no admitiera ninguna transparencia (tope 0), el deslizador quedaría
desactivado y una nota explicaría el motivo. Un color de fondo elegido a mano queda fuera de esa medida.

### Disposición Crystal

Elegir el tema `crystalshell` (desde **Inicio → Apariencia**, con
`swayshellctl appearance theme crystalshell` o con
`swayshellctl apply --appearance theme crystalshell`) aplica esta disposición,
dock incluido, sin pedir confirmación:

- si la [disposición Eleven](#disposición-eleven) estaba aplicada, primero la
  deshace, de modo que el orden queda como el de Crystal. Si la copia de Eleven
  está dañada o no se puede leer, avisa, la conserva y cambia solo el tema;
- si `crystalshell` ya es el tema en uso y la disposición está aplicada, no la
  repite ni sustituye la copia con la que se deshace;
- si vuelves a `crystalshell` desde otro tema y la copia sigue ahí, ordena la
  barra de nuevo y conserva esa copia;
- elegir un tema que no trae disposición la quita, igual que `undo`. Si una
  copia está dañada, avisa y la conserva, junto con las que queden debajo.

Como en [Eleven](#disposición-eleven), `--appearance`, `--enable` y `--disable`
del mismo comando mandan sobre la disposición.

Con `--keep-layout` (en `swayshellctl appearance theme crystalshell` o en
`swayshellctl apply --appearance theme crystalshell`) se elige el tema sin mover
la barra ni encender el dock. Con el tema `crystalshell` aplicado la
disposición también está en **Inicio → Apariencia → Disposición** (aplicar pide
confirmación); desde la terminal funciona con cualquier tema:

```bash
swayshellctl crystal-layout apply
swayshellctl crystal-layout undo
```

`apply` cambia solo la barra, el dock y ocho módulos:

- barra arriba, sin margen, y fondo automático en modo y color;
- todos los módulos, cada uno por separado, con el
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
  disposición aplicada. El botón suelto de `battery` sigue configurado, pero no se
  dibuja junto al de ajustes rápidos ([Sin iconos repetidos](#sin-iconos-repetidos)).

No toca el tema, el estilo, la altura, el acento, `dock.autohide` ni la
posición del menú.

`undo`, o **Quitar disposición Crystal** (sin confirmación), recupera esas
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
dibujado por `scripts/make-crystal-wallpaper.py` y sin metadatos. Es el
[fondo predeterminado](#fondo-predeterminado-de-cada-tema) de este tema. Su
procedencia está en `assets/wallpapers/CREDITS`.

## Límites

Un tema controla **colores, formas (`shape`), fuentes, radios, espaciado y
valores por defecto de estilo/altura/opacidad**. Un tema **no** cambia la
distribución interna de los paneles, el comportamiento de los módulos ni el
diseño de la interfaz en QML, y nunca ejecuta código ni scripts. La excepción
son los nombres `eleven` y `crystalshell`, que seleccionan presentaciones
incluidas en swayshell; el JSON del tema sigue sin cambiar la distribución ni
ejecutar código.
