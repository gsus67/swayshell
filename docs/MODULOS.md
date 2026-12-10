# Crear un módulo

Crea un directorio `<id>` en `shell/modules/` para distribuir el módulo con la
barra, o en `${XDG_CONFIG_HOME:-$HOME/.config}/sway-bar/modules/` para usarlo
solo en tu sesión. El ID empieza por una letra minúscula y admite hasta 64
letras minúsculas, dígitos y guiones. Debe coincidir con el nombre del directorio
y ser único entre ambos árboles. Los manifiestos y archivos QML se guardan en
el propio directorio del módulo.

## Manifiesto

Un módulo local mínimo puede declarar este `module.json`:

```json
{
  "schema": 1,
  "id": "saludo",
  "name": "Saludo",
  "widget": "Widget.qml",
  "network": false,
  "defaultEnabled": false,
  "defaultSection": "right",
  "settings": {
    "label": {"type": "string", "default": "Hola"}
  }
}
```

`defaultSection` admite `left`, `center` y `right`. Se usa cuando el módulo
está habilitado y no figura en el layout. `settings` acepta `bool`, `int`
y `string`; los enteros admiten `min` y `max`. Las cadenas admiten hasta 256
caracteres imprimibles. Si el módulo usa red, declara `network: true` y
`defaultEnabled: false`. El usuario puede activarlo explícitamente.

`packages` admite dos listas de nombres de paquetes RPM, `required` y
`optional`. La CLI omite el módulo si está habilitado y falta un paquete
requerido. Informa de los paquetes ausentes para que el usuario decida si
instalarlos desde los repositorios oficiales.

## Espacios de trabajo

El módulo `workspaces` muestra siempre los botones del 1 al 5, aunque todavía
no existan en Sway. El ajuste entero `count` cambia este rango fijo: su valor
predeterminado es 5 y admite de 1 a 10. Por ejemplo, en `config.json`:

```json
{"modules": {"workspaces": {"settings": {"count": 7}}}}
```

Cada barra muestra el rango fijo y, después, los workspaces existentes fuera
del rango (incluidos los que solo tienen nombre), de todas las pantallas.
Los existentes se muestran con opacidad completa y los vacíos, aún inexistentes,
atenuados; el activo se resalta y se conserva el aviso de urgencia.
Los workspaces con nombre como `2: web` ocupan el botón fijo de su número.
El clic activa el workspace existente o crea el número ausente mediante el
IPC de I3/Quickshell, sin ejecutar comandos de shell.

## Estilo de barra

El ajuste `bar.style` admite `islands` (predeterminado) y `flat`:

```json
{"bar": {"style": "flat"}}
```

`islands` conserva las pastillas flotantes, el margen exterior `bar.margin`
y el radio del tema. `flat` muestra una franja continua de borde a borde,
con un único fondo, sin radios ni márgenes exteriores; agrupa los módulos de
cada sección sin islas separadas. En este estilo se ignora `bar.margin`,
pero se conserva su valor para volver a `islands`. Los paneles se pegan al
borde interior de la barra (debajo si está arriba, encima si está abajo).
`bar.height`, la posición y las tres secciones se mantienen en ambos estilos.

Después de editar `config.json`, ejecuta `sway-barctl apply`: el cambio se
publica en `resolved.json` y se aplica en caliente, cerrando cualquier panel
abierto. Un estilo desconocido causa el error `bar.style: debe ser islands o flat`
y no se publica. Las configuraciones sin `bar.style` usan `islands`.

`bar.opacity` controla solo el fondo: las píldoras en `islands` y la franja
completa en `flat`. Admite números entre `0.0` y `1.0`, ambos incluidos, y su
defecto es `1.0` en ambos estilos. Con `0` el fondo es totalmente transparente;
los widgets siguen visibles y clicables, con el texto y los iconos sin cambios
de opacidad. La visibilidad lógica de la barra no depende de este ajuste.

`bar.color` es opcional y admite exclusivamente cadenas `"#RRGGBB"` o
`"#RRGGBBAA"` (hexadecimal sin distinguir mayúsculas). Si se omite, se usa el
fondo del tema actual. El canal alfa `AA` se multiplica por `bar.opacity`;
por ejemplo, `"#11223380"` con `opacity: 0.5` da aproximadamente un 25 % de
opacidad de fondo. El color del tema y los paneles no se tiñen con `bar.color`.

Los paneles desplegables conservan el fondo del tema, incluido su canal alfa.
`bar.panelOpacity` permite cambiar solo la opacidad de su fondo, entre `0.0`
y `1.0` (defecto `1.0`), multiplicando el alfa del tema sin alterar su contenido.
Con el tema Catppuccin Mocha (`base: "#e61e1e2e"` en formato QML `#AARRGGBB`),
el fondo tiene aproximadamente un 90 % de opacidad por defecto y un 45 % con
`panelOpacity: 0.5`:

```json
{"bar": {"style": "flat", "opacity": 0.5, "color": "#112233", "panelOpacity": 1.0}}
```

Los booleanos, cadenas numéricas, valores fuera de rango y colores mal
formados causan un error en español al aplicar la configuración. Si un
`resolved.json` antiguo omite estos campos, se usan los valores por defecto;
si contiene valores inválidos para ellos, el consumidor también vuelve al
defecto de cada campo sin descartar el resto del estado.

## Widget y panel

```qml
import qs.core

BarModule {
    text: settings.label
}
```

Los únicos imports de sway-bar permitidos para un módulo son `qs.core` y
`qs.ui`. Usa `QtQuick` para sus componentes visuales. `BarModule` recibe
`settings`, `screen` y `services`. Su widget estándar toma `text`, `icon`,
`tooltip` (descripción accesible) y `visualState` (`active` o `warning`).
Usa `available: false` para ocultarlo cuando su función no esté disponible.
Un widget personalizado define sus dimensiones implícitas. `Theme` expone
los colores, la fuente y el espaciado.

Para abrir un panel, añade `"panel": "Panel.qml"` al manifiesto. El botón
estándar emite `togglePanel()`; un widget con interacción propia puede emitir
la misma señal. `Panel.qml` tiene una raíz `Item` con dimensiones implícitas
y propiedades `required property var settings`, `screen` y `services`.
`PanelHost` controla el posicionamiento, el cierre y el foco.

Para mostrar texto externo usa `Text.PlainText` y pásalo por
`Theme.plainText(texto, límite)`. `IconButton` y `ListRow` ya lo hacen.
El QML del usuario se ejecuta con sus permisos en el proceso de Quickshell.
Instala únicamente módulos de confianza. El cargador aísla errores de carga
de cada módulo. Los procesos y temporizadores compartidos se declaran en el
`Scope` raíz. Para comandos locales usa `Command` con un ejecutable de su
lista permitida y un elemento por argumento. El tiempo y el volumen de
salida están limitados. Trata la salida recibida como datos externos.

Ejecuta `bin/sway-barctl list` para comprobar el manifiesto y
`bin/sway-barctl enable saludo` para aplicar y probar el módulo.

## Estado, aplicación y límites de fase 1

`apply` exige confirmación si el IPC responde. Si existe `SWAYSOCK` o la
unidad está activa y el IPC no responde, falla antes de escribir. Usa la ruta
de instalación `app/shell/shell.qml` cuando apunta a este árbol, conservando
el enlace de instalación igual que la unidad. Sin sesión ni servicio se
puede generar el estado fuera de línea. La unidad ejecuta
`apply --if-missing` antes de arrancar: solo genera `resolved.json` ausente,
sin esperar un IPC que todavía no existe; no permite preparar con el servicio
activo. No modifica la configuración del usuario durante ese arranque.

Ante un fallo o SIGTERM/SIGHUP, la CLI intenta restaurar ambos archivos a sus
bytes anteriores, incluso si falla la primera restauración. Si la barra
estaba activa, espera también la confirmación de la revisión anterior e
informa si la recuperación queda incompleta. No genera un estado alternativo
con módulos por defecto. Las escrituras sincronizan archivo y directorio;
un `config.json` enlazado se escribe en su destino sin reemplazar el enlace.
Un enlace roto o circular se rechaza. No se puede recuperar ante SIGKILL o
una caída entre la publicación de los dos archivos: no hay journal transaccional.

Los directorios ajenos, raíces enlazadas y módulos duplicados aparecen en
el informe como errores; un ID duplicado queda desactivado en ambos árboles.
Un ajuste incompatible con el esquema solo desactiva el módulo afectado.
El shell descarta islas que no sean listas, IDs ausentes o repetidos y
widgets que no usen una URL local `file:///`; un panel inválido se elimina.
Un estado con estructura global o barra inválidas conserva el último válido.

`PanelHost` mantiene `Exclusive`: es el patrón comprobado en la VM Sway para
que los campos de texto reciban teclado. No se deduce si un panel necesita
texto inspeccionando sus hijos: puede crear campos dinámicamente. Sigue
pendiente una declaración explícita para usar `OnDemand` en paneles sin
texto. Un panel bloqueado en Ready puede retener el teclado (hallazgo 14).

Pendientes del informe de revisión independiente:

- **6:** el IPC de revisión no comunica el motivo de rechazo del estado;
  la CLI detecta el fallo mediante el tiempo de espera de confirmación.
- **7:** `Command` todavía limita en el core a `/usr/bin/uptime`, sin
  validar sus argumentos. Mover una lista al módulo requiere definir y
  revisar su contrato y no aporta un aislamiento de seguridad real. Ningún
  módulo de fase 1 usa `Command`. También quedan pendientes el error de
  arranque sin `exited` y el cómputo conservador de bytes UTF-16 (cuatro por
  unidad), que puede cortar antes del límite anunciado.
- **8:** el QML local es código de confianza con acceso a Process, FileView,
  red y los servicios compartidos; `network`, paquetes y `Command` no son
  un sandbox. No hay aviso adicional de confianza al activar desde la CLI.
  Los errores de carga se aíslan; los errores de bindings y bucles que
  bloquean el proceso no. Instala solo módulos de confianza.
- **9:** cada cambio de runtime recrea los widgets de todas las pantallas
  y puede perder su estado local, aunque solo cambie un módulo.
- **13:** `restart` devuelve el resultado de systemd sin comprobar que el
  IPC vuelva a responder.

La integración en VM sigue siendo necesaria para validar la unidad
endurecida, el arranque sin estado, el IPC vía enlace de instalación, los
paneles y la visibilidad basada en `wanted`.
