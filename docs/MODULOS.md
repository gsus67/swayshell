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

Los paneles desplegables conservan el color RGB del tema con un fondo opaco
por defecto (100 %), independientemente del alfa de `base` y de `bar.opacity`.
`bar.panelOpacity` fija directamente la opacidad de su fondo entre `0.0` y `1.0`
(defecto `1.0`), sin alterar el contenido. Por ejemplo, `panelOpacity: 0.5`
da un 50 % de opacidad incluso si el tema contiene un canal alfa:

```json
{"bar": {"style": "flat", "opacity": 0.5, "color": "#112233", "panelOpacity": 1.0}}
```

Los booleanos, cadenas numéricas, valores fuera de rango y colores mal
formados causan un error en español al aplicar la configuración. Si un
`resolved.json` antiguo omite estos campos, se usan los valores por defecto;
si contiene valores inválidos para ellos, el consumidor también vuelve al
defecto de cada campo sin descartar el resto del estado.

## Iconos y fuentes en Fedora

`bar.iconSet` admite `"unicode"` (predeterminado) o `"nerd"`; se valida al
aplicar y al leer el estado, igual que `bar.style`. Un estado antiguo sin
este campo usa Unicode; un valor desconocido se rechaza.

```json
{"bar": {"iconSet": "unicode"}}
```

Todos los glifos de la shell están en `shell/core/Icons.qml`. Unicode usa
símbolos estándar (altavoces, candado, barras de señal y flechas) y funciona
con paquetes oficiales de Fedora 45:

```sh
sudo dnf install google-noto-sans-symbols-2-fonts google-noto-color-emoji-fonts dejavu-sans-fonts
```

El nombre actual es
[`google-noto-sans-symbols-2-fonts`](https://packages.fedoraproject.org/pkgs/google-noto-fonts/google-noto-sans-symbols-2-fonts/)
(no el antiguo `google-noto-sans-symbols2-fonts`);
[`google-noto-color-emoji-fonts`](https://packages.fedoraproject.org/pkgs/google-noto-emoji-fonts/google-noto-color-emoji-fonts/)
aporta los emoji. Qt usa el fallback de fuentes del sistema si falta un glifo.

El set `nerd` es opcional para quienes ya tengan una Nerd Font instalada;
no hay un paquete Nerd Font en los repositorios oficiales de Fedora 45 que
se requiera instalar para esta barra. En una instalación limitada a paquetes
oficiales usa `unicode`. Al elegir `nerd` se detecta una familia instalada cuyo
nombre contenga `Nerd Font`; si no existe, se vuelve automáticamente a Unicode.

El tema JSON admite `"iconFont": "Noto Sans Symbols 2"` o la familia exacta de
una Nerd Font instalada, por ejemplo `"Symbols Nerd Font Mono"`. Se comprueba
que la familia exista antes de usarla. `Icons.iconFont` se aplica solo a los
glifos; los textos conservan `Theme.fontFamily`. Para módulos nuevos usa
`Icons.glyph(nombre)` y la propiedad `icon` de `BarModule` o `IconButton`.

## Widget y panel

### Monitorización (opcional)

`cpu`, `memory`, `gpu` y `temperature` están desactivados por defecto. Cada
uno se habilita por separado, se añade a la sección derecha y abre su propio
panel al hacer clic:

```sh
bin/sway-barctl enable cpu
bin/sway-barctl enable memory
bin/sway-barctl enable gpu
bin/sway-barctl enable temperature
```

Los cuatro aceptan `interval`: segundos enteros entre 1 y 10, con defecto 2.
Por ejemplo:

```json
{"modules": {"cpu": {"enabled": true, "settings": {"interval": 3}}}}
```

El esquema del manifiesto usa la validación habitual de ajustes enteros
(`config.py` y resolución del manifiesto); booleanos, cadenas y valores fuera
de rango dejan el módulo afectado con error. Después de editar, ejecuta
`bin/sway-barctl apply`.

- `cpu`: porcentaje total por diferencia entre muestras de `/proc/stat`, sin
  contar guest dos veces. El panel muestra cada núcleo y la carga de 1, 5 y
  15 minutos de `/proc/loadavg`. Espera dos muestras válidas para mostrarse;
  iowait puede disminuir: su delta se limita a [0, total]. Las muestras con
  delta total inválido conservan el último porcentaje; los núcleos nuevos
  necesitan una nueva pareja.
- `memory`: RAM usada/total/porcentaje; usada es `MemTotal - MemAvailable`.
  El panel añade disponible, libre, buffers, caché y swap usada/total. Lee
  `/proc/meminfo`; una swap total de cero significa que no hay swap.
- `gpu`: NVIDIA usa un único `Process` compartido con argumentos fijos:
  `/usr/bin/nvidia-smi --query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits`.
  Limita stdout y stderr a un presupuesto conservador de 16 KiB, descarta
  stderr, cierra stdin y cancela a los 1,5 segundos. No solapa consultas.
  Comprueba una vez que el ejecutable existe. Un fallo, timeout o salida
  inválida retrasa el siguiente intento 30, 60, 120, 240 y como máximo 300
  segundos; un éxito reinicia ese backoff. No registra un WARN por muestra.
  Consultar NVIDIA puede despertar una dGPU. Se aplica un mínimo global de
  5 segundos entre lanzamientos, incluso con sysfs disponible y ajustes de
  1–4 segundos; sysfs conserva el intervalo configurado. Esta es la política
  mínima de consumo, independiente de la visibilidad del widget o panel.
  El servicio solo existe mientras el módulo GPU está habilitado.
  Si NVIDIA no da lecturas válidas, busca `gpu_busy_percent` bajo
  `/sys/class/drm/cardN/device` (AMD/Intel cuando el controlador lo expone).
  Solo crea lectores para nombres `^card[0-9]+$` con directorio `device/`;
  excluye conectores como `card0-HDMI-A-1`. Lee
  VRAM en `mem_info_vram_used`/`mem_info_vram_total` y temperatura hwmon.
  El widget muestra el máximo uso entre GPUs; el panel detalla cada una.
  Las métricas opcionales ausentes se muestran como «—».
- `temperature`: máximo de los sensores CPU `coretemp`, `k10temp` o
  `zenpower` en `/sys/class/hwmon/*/temp*_input`. Descarta lecturas no
  numéricas, cero, negativas o mayores de 150 °C. El panel muestra cada
  sensor. A partir de 75 °C usa `Theme.warning` y de 90 °C `Theme.critical`
  (fallback a warning si el tema no define critical); solo colores del tema.

Las lecturas proc/sysfs usan `FileView`, sin procesos. El descubrimiento con
`FolderListModel` sigue los enlaces a directorios de `/sys/class/hwmon`:
las regresiones lo comprueban con enlaces sintéticos y con los enlaces reales
presentes en el sistema de prueba; no hace falta un proceso `ls`/`find`.
Los servicios se crean una sola vez en la raíz, se comparten entre pantallas y se descargan al
deshabilitar cada módulo: no quedan temporizadores ni procesos de muestreo.
Sin fuente válida, por ejemplo una VM sin GPU ni sensores CPU, el módulo
queda `available=false` y se oculta sin afectar a los demás. Las cadenas
externas se muestran como texto plano con `Theme.plainText`.
Los parsers puros están en `shell/core/MonitorModel.js`; sus fixtures y
pruebas Node se ejecutan también desde `python3 -m unittest discover -s tests/unit`.

### Batería, brillo, Bluetooth, luz nocturna y energía (opcionales)

`battery`, `brightness`, `bluetooth`, `nightlight` y `power` están desactivados
por defecto y se añaden a la derecha al habilitarlos. Sus servicios se comparten
entre pantallas, solo existen con el módulo activo y se descargan al desactivarlo.
Se ocultan con `available=false` si falta su herramienta o hardware.

```sh
bin/sway-barctl enable battery brightness bluetooth nightlight power
```

`battery` y `brightness` aceptan `interval`: segundos enteros de 1 a 300;
`bluetooth`, de 5 a 300. El defecto es 10. `nightlight` acepta `temperature`: kelvin enteros de
2500 a 6500, defecto 4500. El esquema del manifiesto y la resolución habitual
de `config.py` rechazan booleanos, cadenas numéricas y valores fuera de rango;
solo queda desactivado el módulo con ajustes inválidos. `power` no muestrea.

- `battery` lee exclusivamente directorios `^BAT[0-9]+$` de
  `/sys/class/power_supply`. El widget muestra porcentaje e icono de carga;
  el panel detalla cada batería, estado y tiempo restante con `energy_now`
  y `power_now`. Para estimar la carga restante usa además `energy_full`.
  Como alternativa usa `charge_now`, `charge_full` y `current_now`, también
  para el porcentaje cuando falta `capacity`. Nunca mezcla ambas unidades.
  Sin métricas opcionales válidas muestra «—»; el widget usa la primera batería.
- `brightness` lee `/sys/class/backlight/*/{brightness,max_brightness}`.
  La rueda y los botones del panel cambian la primera fuente válida en pasos
  de 5 % con `/usr/bin/brightnessctl --device NOMBRE --min-value=1 set 5%+` o `5%-`.
  El nombre se valida y se transmite como un argumento. Sin brightnessctl
  conserva la lectura. Los errores de escritura se muestran en el panel durante
  la espera antes de reintentar. No modifica permisos del dispositivo.
- `bluetooth` usa `/usr/bin/bluetoothctl` y consultas fijas `show`, `devices`,
  `devices Paired` y `devices Connected`. Solo ofrece conectar/desconectar MAC
  mayúsculas validadas y presentes en la lista de emparejados. El interruptor
  ejecuta `power on` o `power off`. No busca ni empareja dispositivos nuevos,
  no gestiona PIN y muestra nombres externos saneados como texto plano.
  Cada intervalo consulta solo `show`; abrir el panel o completar una acción
  refresca los dispositivos. Sin controlador queda oculto. Los errores de sondeo
  usan backoff de 30 a 300 segundos; los de acción muestran un mensaje y
  conservan el último estado.
- `nightlight` alterna un único proceso propio: prefiere `/usr/bin/wlsunset`
  y usa `/usr/bin/gammastep` como alternativa. Ambos se comprueban una vez.
  wlsunset exige temperatura diurna mayor que la nocturna: usa una diferencia
  de 1 K, siempre entre 2500 y 6500 K. gammastep mantiene ambos extremos en
  la temperatura elegida, sin transición. No lee ubicación ni mata procesos
  ajenos. Al desactivar o descargar el módulo termina su propio proceso.
  Un bloqueo exclusivo con `flock` en `XDG_RUNTIME_DIR` impide iniciar otra
  instancia propia si sobrevive una anterior. Cambiar la temperatura reinicia
  el proceso propio activo. Se usa `wlsunset -d 0` para la duración de transición;
  su funcionamiento real no se ha verificado en un compositor con salida gamma.
  Un fallo retrasa el próximo arranque entre 30 y 300 segundos.
- `power` ofrece Bloquear (`/usr/bin/loginctl lock-session`), Suspender
  (`/usr/bin/systemctl suspend`), Reiniciar (`/usr/bin/systemctl reboot`),
  Apagar (`/usr/bin/systemctl poweroff`) y Salir de sesión
  (`/usr/bin/swaymsg exit`). Reiniciar, apagar y salir requieren un segundo
  clic sobre la misma acción entre 400 ms y 5 segundos, comprobado por el
  servicio; cancelar o cerrar el panel
  elimina la confirmación. La autorización del sistema sigue aplicándose.

Las lecturas sysfs usan `FileView` sin procesos; fuentes inválidas se reintentan
cada 30 segundos sin avisos repetidos. Los ejecutables se comprueban una sola
vez por vida del servicio. Las operaciones cortas cierran stdin, descartan
stderr, limitan la salida total a 64 KiB conservadores y tienen timeout de
15 segundos mediante `Timer`; no se solapan. El proceso persistente de luz
nocturna limita su salida a 16 KiB y termina si supera ese presupuesto.
Los argumentos son listas, sin intérprete shell. Los parsers y las listas
permitidas residen en `HardwareModel.js`; sus fixtures Node, pruebas de
configuración y pruebas QML con sysfs sintético corren con unittest.

### Audio y red (opcionales)

`audio` y `network` vienen desactivados tanto en sus manifiestos como en
`config.default.json`. Se incorporan a la sección derecha al activarlos:

```sh
bin/sway-barctl enable audio network
bin/sway-barctl disable audio network
```

Ambos usan el mismo contrato `BarModule`/`PanelHost` que `clock`: clic en el
widget abre el desplegable anclado a ese icono, sin lanzar otra aplicación.
Los servicios viven una sola vez en el Scope raíz y se comparten entre las
pantallas y el panel; no se crean procesos por widget. Se detienen o descargan
al desactivar el módulo.

`audio` usa `Quickshell.Services.Pipewire` mediante `qs.core/AudioService.qml`,
con las APIs de Quickshell **0.2.1** (`preferredDefaultAudioSink`,
`preferredDefaultAudioSource` y `PwObjectTracker`). Sigue el sink y source
predeterminados durante cambios de dispositivo. El panel permite elegir
salida y micrófono, ajustar sus volúmenes entre 0 y 100 % y silenciarlos por
separado. La rueda sobre el widget cambia la salida en pasos de 5 puntos,
con máximo 100 %; clic central alterna mute. No ejecuta comandos externos.
Sin PipeWire o dispositivos de audio queda `available=false`. El servicio
se carga de forma diferida para que la ausencia del plugin QML no impida
arrancar la barra.

`network` requiere `/usr/bin/nmcli` y NetworkManager en ejecución. No usa
`Quickshell.Networking`. `qs.core/NetworkService.qml` mantiene un único
`Process` con lista de argumentos, entorno de salida `LC_ALL=C`, stdin cerrado,
timeout de 15 segundos y límite conservador de salida de 128 KiB sumando stdout
y stderr. No muestra ni registra stderr ni respuestas de activación. Las
consultas usan `nmcli --terse --escape yes`; el parser `NetworkModel.js`
respeta los escapes de dos puntos y barras invertidas y descarta filas
malformadas. Los nombres se muestran con `Theme.plainText` y texto plano.

El widget distingue Ethernet, Wi-Fi por intensidad y desconexión. El panel
muestra dispositivos, estado, SSID, señal y candado. Sin dispositivo Wi-Fi
muestra «Sin Wi-Fi» y oculta controles, redes y perfiles Wi-Fi, conservando
los dispositivos Ethernet visibles. Con dispositivo Wi-Fi permite activar o
desactivar Wi-Fi y refrescar con búsqueda manual. Mientras está habilitado,
consulta cada 60 segundos sin forzar escaneos; no solapa procesos ni acumula
consultas. Sin nmcli o NetworkManager queda `available=false` y vuelve a
comprobar en el próximo intervalo.

**Conexión limitada a perfiles Wi-Fi ya guardados:** el panel los enumera
separadamente por su nombre de perfil (que puede diferir del SSID) y activa
solo UUIDs validados y presentes en esa lista. No solicita, transmite, escribe
ni registra contraseñas. Configura redes nuevas y credenciales fuera de la
barra. Si falta una clave o permiso, la activación falla con un aviso genérico;
no se abre un diálogo de contraseñas desde la barra.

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
