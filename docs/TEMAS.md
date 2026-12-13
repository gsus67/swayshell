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

- `catppuccin-mocha` (predeterminado)
- `cielo` (tema claro-oscuro de superficies planas con acento azul, interruptores redondeados y tarjetas)

Si el tema configurado en `config.json` no existe, es un enlace simbólico (se
rechaza con `O_NOFOLLOW`), supera los 64 KiB, tiene un nombre inválido o falla
la validación, swayshell registra un aviso y usa el tema empaquetado
predeterminado (`catppuccin-mocha`). En particular, si un tema de usuario es un
enlace simbólico, se rechaza con `O_NOFOLLOW` y se usa el tema empaquetado.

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

También puedes elegirlo en la interfaz desde **Inicio → Apariencia → Tema**, o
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

- `theme.name` elige el archivo de tema base (por defecto `"catppuccin-mocha"`).
- `theme.source` conserva su comportamiento:
  - `"swayshell"` (predeterminado): `${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/palette.json` sigue sobreescribiendo colores, fuentes y `shape` encima del tema activo.
  - `"builtin"`: ignora `palette.json` y usa directamente el tema seleccionado en `theme.name`.
- `bar.panelMode` (`"dark"` o `"light"`) alterna entre la paleta principal del tema y su bloque `light`. Un solo archivo JSON cubre ambos modos.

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
| `font` | Cadena `[A-Za-z0-9 -]{0,64}` | Familia tipográfica principal (vacío = `monospace`) |
| `iconFont` | Cadena `[A-Za-z0-9 -]{0,64}` | Familia Nerd para iconos (`""` = detección automática; `bar.iconFont` tiene prioridad) |
| `radius` | Entero `0`–`48` px | Radio general por defecto |
| `spacing` | Entero `2`–`24` px | Espaciado base de paneles y controles |
| `barStyle` | `"plano"` o `"gotas"` | Estilo de barra predeterminado si `config.json` no define `bar.style` |
| `barHeight` | Entero `24`–`96` px | Altura de barra predeterminada si `config.json` no define `bar.height` |
| `panelOpacity` | Número finito `0.0`–`1.0` | Opacidad de paneles si `config.json` no define `bar.panelOpacity` (en modo oscuro multiplica el alfa de `bar.background.mode`: `solid` `1.0`, `glass` `0.6`, `transparent` `0.3`; en modo claro los paneles permanecen opacos con alfa `1.0`) |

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
  "font": "Noto Sans",
  "iconFont": "",
  "barStyle": "plano",
  "barHeight": 28,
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

## Límites

Un tema controla **colores, formas (`shape`), fuentes, radios, espaciado y
valores por defecto de estilo/altura/opacidad**. Un tema **no** cambia la
distribución interna de los paneles, el comportamiento de los módulos ni el
diseño de la interfaz en QML, y nunca ejecuta código ni scripts.
