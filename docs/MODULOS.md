Consulta la [política de confianza de módulos externos](MODULOS-EXTERNOS.md) antes de instalarlos.

# Crear un módulo

Crea un directorio `<id>` en `shell/modules/` para distribuir el módulo con la
barra, o en `${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/modules/` para usarlo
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

`defaultSection` admite `left`, `center-left`, `center`, `center-right` y `right`. Se usa cuando el módulo
está habilitado y no figura en el layout. `settings` acepta `bool`, `int`
y `string`; los enteros admiten `min` y `max`. Las cadenas admiten hasta 256
caracteres imprimibles. Si el módulo usa red, declara `network: true` y
`defaultEnabled: false`. El usuario puede activarlo explícitamente.

`kind` es opcional y admite `"module"` (por defecto) o `"driver"`. Solo clasifica
el elemento en `swayshellctl module info`, en `list --json` y en la ventana de
instalación; un controlador se instala, autoriza y activa igual que un módulo.
Cualquier otro valor se rechaza al validar.

`packages` admite dos listas de nombres de paquetes RPM, `required` y
`optional`. La CLI omite el módulo si está habilitado y falta un paquete
requerido. Informa de los paquetes ausentes para que el usuario decida si
instalarlos desde los repositorios oficiales. La ventana «Instalar módulos y
controladores», en cambio, instala los `required` que faltan al instalar o activar
el módulo, tras enumerarlos en su confirmación; el sistema puede pedir la
contraseña, y si no se completa ofrece «Reintentar» (ver
[Módulos externos](MODULOS-EXTERNOS.md#instalar-desde-la-ventana-gráfica)).
`required` admite como máximo 100 nombres. La ventana no instala paquetes del
kernel (`kernel`, `kernel-*`): si el módulo requiere alguno, o uno que no está en
los repositorios oficiales, no instala ninguno y lo nombra.

Los manifiestos usan siempre los nombres de Fedora. En Arch la CLI consulta
`pacman` y traduce los que allí se llaman distinto: `python3` (`python`),
`python3-gobject-base` (`python-gobject`) y `NetworkManager` (`networkmanager`).
`bluez` equivale allí a dos paquetes, `bluez` (el demonio) y `bluez-utils`
(`bluetoothctl`), y hacen falta ambos. Los demás nombres se consultan tal cual.
Los avisos y la información del módulo muestran los nombres de la distribución en
uso.

## Crear e instalar un módulo

1. Ejecuta `swayshellctl module new saludo` para crear `saludo/` en tu
   directorio actual, con `module.json`, `Widget.qml` y un README.
2. Edita el manifiesto y el QML. Comprueba ambos con
   `swayshellctl module validate saludo`.
3. Sube el contenido de `saludo/` a un repositorio Git, con `module.json`
   en la raíz.
4. Instala el módulo usando la URL HTTPS del repositorio. Añade `--enable`
   para solicitar autorización explícita y activarlo al terminar.

   ```sh
   swayshellctl module install https://github.com/TU_USUARIO/saludo.git --enable
   ```

Los módulos externos se instalan en
`${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/modules/<id>` con la CLI y los
permisos de tu usuario. Para instalar y probar una carpeta local, puedes usar
el ejemplo incluido.

```sh
bin/swayshellctl module install examples/modules/taskbar
bin/swayshellctl module trust taskbar
swayshellctl enable taskbar
bin/swayshellctl module remove taskbar
```

- `module install <url-https|dir> [--enable] [--yes]` aplica las mismas
  comprobaciones que `module validate`, incluidos el manifiesto, los archivos
  que referencia y los límites de tamaño y profundidad. Muestra el ID, el
  origen y los permisos declarados antes de copiar. Para Git, usa una URL
  HTTPS directa, sin credenciales, consulta, fragmento ni redirecciones.
  La CLI hace una clonación superficial, muestra el commit abreviado y guarda
  la URL y el commit completo en `.source.json`. La copia instalada excluye
  `.git`.
- `module scan <url-https|dir>` lista, como una línea JSON, los módulos y
  controladores que contiene un origen (`path`, `id`, `name`, `kind`, `network`,
  `packages`, `permissions`, `sha256`) sin ejecutar su código ni seguir enlaces
  simbólicos. Recorre hasta 4 niveles, 2000 carpetas y 50 módulos; si alcanza un
  límite marca `truncated`. Cada candidato inválido aparece con su `error`.
  `module install --path SUBCARPETA` instala solo ese módulo del origen y
  `module update` vuelve a usar la misma subcarpeta.
- `module install --sha256 HASH` aborta, antes de publicar, si el contenido
  preparado no coincide con el SHA-256 revisado; `module trust <id> --sha256 HASH`
  aborta igual si el contenido cambió, pero nunca sustituye la respuesta de la
  persona. `module install --no-overwrite` se niega a reemplazar un módulo ya
  instalado. La ventana gráfica («Instalar módulos y controladores» en el menú de
  inicio) usa ambas opciones: «Instalar» instala, autoriza y activa. Si el origen
  no es el repositorio oficial, antes sale una ventana de Sí o No y sin «Sí» no
  se instala nada; no hace falta terminal ni teclear el ID. «Autorizar», para un
  módulo ya instalado, abre la misma ventana. Para instalar y autorizar no usa
  `pkexec` ni `sudo`; el paso aparte «Permisos del dispositivo» de un controlador
  sí usa `pkexec`.
- `module update [id] [--yes]` consulta el repositorio de cada módulo
  instalado desde Git, o solo el del ID indicado. Muestra el commit anterior
  y el nuevo antes de reemplazar el módulo de forma atómica. Conserva su
  configuración. Los cambios se cargan al aplicar la configuración o al
  reiniciar la barra. Si cambia el contenido, se revoca la confianza y queda
  desactivado hasta repetir `module trust <id>` y activarlo.
- La instalación y la actualización piden confirmación `[S/n]`. Intro
  acepta. Sin terminal, usa `--yes` para aceptar de forma explícita. Al instalar
  con `--enable --window` desde un origen no oficial, la ventana de Sí o No es la
  única pregunta, salvo que se reemplace un módulo.
- `module trust <id> [--window]` muestra las declaraciones y el SHA-256, advierte
  del riesgo real y exige escribir el ID en una terminal; Intro o una entrada sin
  terminal no autorizan. Con `--window` pregunta Sí o No en una ventana, sin
  terminal ni teclear el ID, y solo «Sí» autoriza. No activa el módulo. Lee la
  [política completa](MODULOS-EXTERNOS.md).
- `module remove <id>` solo elimina módulos locales instalados por el usuario
  (rechaza módulos incluidos en `shell/modules/`), pide confirmación `[S/n]`,
  lo desactiva y limpia sus referencias en la configuración si estaba activo, y
  borra únicamente su carpeta.
- `module remove --window <id>` es lo que usa el menú Inicio: pregunta en una
  ventana **Sí**/**No** y, si el módulo es uno incluido, lo desactiva en vez de
  borrarlo.

### Ejemplo de barra de tareas (`examples/modules/taskbar/`)

El repositorio incluye un módulo externo mínimo en `examples/modules/taskbar/`
(`module.json` y `Widget.qml`) que obtiene las ventanas abiertas en Sway mediante
`services.windows` (`WindowService.qml` en `shell/core/`). Cada ventana tiene
un botón con icono para enfocarla. El título aparece al pasar el puntero y
sirve como nombre accesible.

Admite tres ajustes en `config.json`:

- `max-items`: número máximo de botones de ventana (entero 1–20, defecto `6`).
- `max-chars`: longitud máxima del título al pasar el puntero (entero 4–64,
  defecto `20`).
- `current-screen`: limita las ventanas a la pantalla de la barra cuando el
  compositor informa su salida (booleano, defecto `true`).

### Barra de tareas integrada

**Inicio → Apariencia → Barra → Barra de tareas** activa el módulo `tasks`,
desactivado por defecto. Se coloca en la sección izquierda y admite el mismo
editor de grupos que los demás módulos. No cambia la barra al estar desactivado.
Muestra un botón por ventana de Sway, incluidas las flotantes y XWayland, y las
aplicaciones ancladas de Inicio primero, mientras no reordenes los iconos
[arrastrándolos](#reordenar-con-el-ratón). Clic enfoca la ventana o lanza el
anclado; clic central cierra esa ventana; clic derecho ancla o desancla si existe
una entrada en el catálogo. Con las ventanas agrupadas (`taskbarGrouping`
`combined`, el valor por defecto), un clic en un botón con varias ventanas de la
misma aplicación abre un panel con una tarjeta por ventana para elegir cuál: queda
abierto hasta elegir, pulsar Esc, hacer clic fuera o volver a pulsar el icono
(también se cierra si cambia el número de iconos, p. ej. al abrirse otra
aplicación), y admite flechas, Tab, Intro y Espacio. Si la aplicación está en el catálogo, el clic central abre otra ventana en
lugar de cerrarlas; si no, las cierra. Para cerrarlas está el menú. La
aplicación decide si admite otra ventana. Los anclados se comparten con Inicio y
persisten en su archivo privado de preferencias. Al pasar el puntero por un icono,
un aviso muestra una tarjeta por ventana (hasta cinco): icono, título como texto
plano en hasta dos líneas, botón ✕ y su imagen. El shell solo captura pantallas
enteras: de una ventana que no está a la vista enseña la última imagen que tomó
mientras lo estaba (solo en memoria, tras un cambio de foco o de disposición;
nunca con la sesión bloqueada ni con un aviso o el menú de un icono abiertos),
marcada con un pequeño reloj, o el icono si nunca la vio. Antes y después de
cada captura, `pgrep` comprueba que `swaylock` no esté en marcha: sin `pgrep`, o
si no responde, no se guardan miniaturas. `"bar": {"thumbnails": false}`
desactiva las imágenes.
Un clic en la tarjeta enfoca la ventana; ✕ la cierra sin enfocarla.
El indicador distingue ventanas abiertas, activas y urgentes;
el icono procede de la entrada de aplicación y del tema de iconos, con respaldo
genérico. La rueda permite recorrer los botones que excedan `max-items`
(1–20, defecto 8), también en barras verticales.

`TaskbarService` usa Sway IPC y `ApplicationService` para lanzar y anclar;
`Widget.qml` conserva el contrato `BarModule` y las medidas y colores de `Theme`.
El servicio se carga únicamente al activar el módulo o el [Dock](#dock).

El tema Eleven cambia la presentación de la barra de tareas sin añadir ni quitar
funciones (ver [Tema `eleven`](TEMAS.md#barra-de-tareas-y-reloj)).

Con Eleven, el reloj (`clock`) usa dos líneas en barras horizontales cuyos
botones miden al menos 30 px. La segunda línea muestra la fecha numérica aunque
`show-date` sea `false`; con `true`, el día de la semana y el mes abreviados.
Con Eleven y CrystalShell, su panel muestra además el historial de
notificaciones y «No molestar», si el servicio de notificaciones está activo:
Eleven los pone sobre el calendario y CrystalShell debajo, en una tarjeta aparte
(ver [Notificaciones](NOTIFICACIONES.md#no-molestar-e-historial-eleven-y-crystalshell)).

El ajuste `use-12-hour` (`false` por defecto) cambia el reloj de 24 h a 12 h en
la barra, en el historial de notificaciones y en la fecha de actualización de la
información del equipo. Se elige con «24 h / 12 h» en la pantalla de Zona
horaria, o con:

```sh
swayshellctl apply --setting clock use-12-hour true
```

El ajuste `show-week-numbers` (`false` por defecto) añade al calendario el número
de semana ISO 8601. Solo afecta a Eleven y CrystalShell (ver
[Calendario](TEMAS.md#calendario)):

```sh
swayshellctl apply --setting clock show-week-numbers true
```

## Posición y orden

Cada módulo admite `section` (`left`, `center-left`, `center`, `center-right`, `right`) y `order` (entero
entre 0 y 2147483647) en su entrada de `modules` de `config.json`:

```json
{"modules": {"clock": {"section": "center", "order": 0},
             "workspaces": {"section": "center", "order": 1}}}
```

Ambos campos son opcionales. Si el módulo figura en las islas y no tiene
ajustes de posición, conserva su sitio. En otro caso se usa
`defaultSection` del manifiesto. Al declarar `layout`, sus secciones omitidas
se consideran vacías. Una instalación nueva empieza con `startmenu` y `workspaces` a la izquierda,
`brightness`, `nightlight` y `clock` en el centro, y `cpu`, `memory`,
`bluetooth`, `network`, `audio` y `battery` a la derecha en ese orden. La barra
inicial tiene fondo opaco para mantener el contraste sobre cualquier escritorio.
El brillo y la batería se ocultan y liberan su espacio si sysfs no detecta un
dispositivo utilizable. Los demás módulos (`gpu`, `temperature`, `vpn`,
`quicksettings`, `tasks`, `tray`, `power` y `systemmenu`) siguen desactivados por
defecto. Los archivos de
configuración existentes conservan sus posiciones y ajustes. Si un archivo
existente omite `layout`, mantiene la base original con `workspaces` a la
izquierda y `clock` en el centro. Los módulos sin posición se añaden por ID
a su sección predeterminada.

Cada submenú de [Inicio](STARTMENU.md) muestra su título y, al escribir, la búsqueda recorre todo el árbol y muestra la ruta de cada resultado.

Con el tema `eleven`, Inicio activa el **diseño Eleven**: búsqueda con lupa,
anclados paginados, recomendaciones con subtítulo en dos columnas, categorías
plegadas en «Más opciones» y pie con avatar y energía. Reutiliza el mismo
catálogo, buscador, lanzador, submenús y confirmaciones.
Las categorías conservan Actualizar y Sistema, incluido el acceso a las acciones
de seguridad. Suspender e Hibernar aparecen en el desplegable mientras no se
han comprobado (Hibernar se consulta cada vez que se pulsa el botón de energía y
sale atenuada mientras dura; la presencia de `systemctl`, de la que depende
Suspender, se comprueba una sola vez) y desaparecen solo si esa comprobación
concluye que el servicio no las permite; si falla o agota el tiempo, cuentan como
no disponibles. Un clic derecho en una aplicación (también en búsqueda o Todas las
aplicaciones) permite anclarla o desanclarla. Las recomendaciones priorizan las
aplicaciones abiertas recientemente y completan el espacio con el catálogo.
Escape conserva su función de cancelar, borrar, volver o cerrar; Tab recorre
controles y las flechas y Enter permiten seleccionarlos y activarlos. El avatar
abre Sistema. Los anclados y recientes se guardan como identificadores del catálogo
en `${XDG_CONFIG_HOME:-~/.config}/swayshell/startmenu/applications.json`, con
archivo privado y escritura atómica. Si falta, se lee la ruta anterior bajo
`${XDG_STATE_HOME:-~/.local/state}` y la siguiente modificación guarda los datos
en la ruta de configuración. Cambiar de tema restaura la vista habitual
sin reiniciar ni perder los anclados.

El orden es ascendente. Se permiten órdenes iguales: se desempata por el
índice original de la sección y luego por ID, sin depender del orden de
descubrimiento. Un ajuste de posición extrae el módulo a su propia isla;
las islas restantes conservan sus miembros adyacentes. Un `section` sin `order`
que cambia de sección coloca el módulo al final de la sección destino, en su
propia isla y sin partir las ajenas. Los extremos se alinean con los bordes
y el centro conserva el punto medio de la barra. Las secciones intermedias
se centran en el espacio libre entre el extremo de su lado y el centro.
Cada sección muestra los módulos que caben en su ancho disponible, en orden
de izquierda a derecha. Puede quedar vacía si el primero es demasiado ancho.

```sh
bin/swayshellctl move clock center
bin/swayshellctl move workspaces center --after clock
bin/swayshellctl move workspaces center-left
bin/swayshellctl move audio center-right
bin/swayshellctl move clock right --before audio
bin/swayshellctl move clock left --index 0
bin/swayshellctl move cpu right --after audio --new-island
bin/swayshellctl list --json
```

`move` guarda y aplica en una transacción. Sin opción añade al final en una
isla nueva. Con `--before`/`--after` el módulo entra en la isla de la
referencia, y con `--index` (desde cero, hasta la longitud de la sección tras
retirar el módulo) en la isla del módulo anterior a esa posición. Ejemplo:
con `right: [["audio","network"],["battery"]]`,
`move cpu right --after audio` produce `[["audio","cpu","network"],["battery"]]`.
`--new-island` crea una isla propia junto a la de la referencia (antes o
después de ella, sin partirla); con `--index` exige un límite entre islas.
`--group` mueve la isla completa del módulo indicado, conserva el orden de
sus miembros y la coloca como unidad junto a la referencia o al final.
Las islas del destino y del origen conservan sus demás miembros. `--before` y
`--after` exigen otro ID conocido en la sección destino; las tres opciones son
excluyentes. El resultado se escribe en `layout` y se eliminan los ajustes
`section`/`order` de todos los módulos (el nuevo `layout` ya los incorpora);
solo se listan los módulos que lo necesitan: los que siguen en su sección por
defecto no se congelan. No activa módulos ni cambia sus ajustes. `list` muestra
sección, `index` y orden. El índice coincide con `move --index` e incluye
los módulos desactivados y los configurados cuyo manifiesto es inválido.
`--json` incluye los campos `section`, `index` y `order`.

IDs desconocidos, secciones inválidas, booleanos o cadenas en `order` e índices
fuera de rango se rechazan antes de publicar. Un fallo conserva configuración
y estado anteriores; el consumidor QML comprueba también los campos de posición.
Tras editar JSON manualmente, ejecuta `bin/swayshellctl apply`.

### Editar grupos con clics

Abre **Inicio → Módulos → Grupos de módulos**. Los bloques Izquierda, Centro y Derecha muestran
sus grupos con un chip por módulo. Las posiciones intermedias configuradas
se muestran dentro del bloque Centro. Los chips atenuados permiten preparar la
posición de módulos desactivados o no disponibles. Para colocar la barra al
estilo Eleven en un solo paso, usa la
[disposición Eleven](TEMAS.md#disposición-eleven).

- Pulsa un chip para cambiar su orden, moverlo a otro bloque, unirlo a un grupo
  existente o separarlo en un grupo propio.
- Pulsa el icono del grupo para mover todos sus módulos juntos dentro de la
  misma sección o a cualquiera de las demás.
- Pulsa **Nuevo grupo** en el bloque de destino y elige el primer módulo.
  El grupo de origen desaparece cuando queda vacío.
- La barra se actualiza al guardar cada cambio. **Mostrar como gotas** permite
  ver las separaciones entre grupos. En estilo Plano se ve el nuevo orden
  dentro de una franja continua.
- **Restaurar** recupera el orden y los grupos anteriores a la primera
  edición de esa visita. Si otra operación cambió la distribución, el editor
  carga la versión actual para evitar sobrescribir esos cambios.

El guardado valida los IDs, las secciones y los grupos antes de escribir.
La publicación atómica conserva la configuración y el estado anteriores
si falla el cambio. También se pueden declarar los grupos por sección:

```json
{"bar": {"style": "gotas", "left": [["startmenu"], ["workspaces"]], "center": [["clock"]], "right": [["audio", "network"]]}}
```

Elige un formato por archivo, las listas de `bar` o el objeto `layout`. Las listas
por sección en `bar` prevalecen sobre `bar.groups`. El editor guarda en
`layout` y conserva los ajustes y el estado de activación de los módulos.

### Reordenar con el ratón

Con `bar.dragReorder` activo (booleano, `true` por defecto) los módulos se
reordenan arrastrándolos directamente en la barra, y los iconos de la
[barra de tareas](#barra-de-tareas-integrada) y del [dock](#dock), dentro de
su lista.

#### Iconos de la barra de tareas y del dock

- Mantén pulsado el botón izquierdo sobre un icono y muévelo más de 6 px. El
  icono sigue al cursor, los demás le hacen sitio y al soltarlo se queda en esa
  posición. Valen los anclados y los que no lo están, en listas horizontales y
  verticales.
- El icono solo se mueve dentro de la parte visible de su lista: si lo sueltas
  fuera, queda en el extremo más cercano. La lista que no cabe se desplaza con
  la rueda o el touchpad, no arrastrándola.
- Sin arrastrar: en el menú del clic derecho, **Mover antes** y **Mover
  después** mueven el icono un puesto.
- El orden de los anclados se guarda con los anclados, así que también cambia
  en Inicio. El de los demás iconos dura mientras sigan abiertos y
  `swayshell.service` siga en marcha.
- `Escape` no cancela este arrastre: para dejar el orden como estaba, suelta el
  icono en su sitio.
- El módulo `tasks` ya no se arrastra desde los iconos. Para moverlo usa el
  editor de grupos, `swayshellctl move` o, en estilo **Gotas**, la zona libre
  del borde de su gota.

#### Módulos

- Mantén pulsado el botón izquierdo sobre un módulo y muévelo. Por debajo de
  6 px un clic abre el panel. Al alcanzar el umbral empieza el
  arrastre, se cierra el panel abierto y el módulo original se atenúa.
- En estilo **Gotas**, arrastra la zona libre de un borde lateral para mover
  la gota entera, también entre secciones. Si la sueltas sobre otra gota,
  la mitad del destino indica si queda antes o después. Cada gota conserva
  sus módulos y el orden interno, incluidos los que están ocultos.
- Un fantasma semitransparente sigue al cursor y una línea del color de acento
  marca dónde caerá. Tiene prioridad la sección cuyos módulos están debajo
  del cursor. En los huecos, se elige la sección más cercana según la posición
  real de cada una, incluidas las vacías. Entre los módulos visibles, el
  destino es antes del primero cuyo centro queda a la derecha del cursor, o
  al final. En una sección sin módulos visibles, se inserta antes del primer
  módulo del layout, o en una isla nueva si la sección está vacía. La línea
  desaparece si en ese destino el módulo quedaría oculto por falta de espacio.
- Al soltar, la barra ejecuta `swayshellctl move` con una lista fija de
  argumentos. Usa `--group` para guardar el movimiento de la gota completa. Los IDs
  deben cumplir `^[a-z][a-z0-9-]{0,63}$` y existir en `resolved.json`; soltar el
  módulo donde ya está no ejecuta nada. El CLI valida de nuevo, escribe
  `config.json` y publica `resolved.json`, que la barra recarga en caliente.
- `Escape` cancela el arrastre de un módulo (la barra solicita el teclado solo
  mientras dura, o mientras está abierto el menú de un icono; el dock, solo con
  su menú abierto). Una recarga del estado o la desaparición del módulo también
  cancela el arrastre. Con `"dragReorder": false` se desactivan los dos
  arrastres, el de módulos y el de iconos.
- Si falla el guardado aparece un aviso en la barra. El diario de
  `swayshell.service` incluye el mensaje de la CLI.

La unidad `systemd/swayshell.service` añade `%E/swayshell` a `ReadWritePaths` para
que el proceso hijo pueda escribir `config.json` pese a `ProtectSystem=strict`.
Los directorios `%E/swayshell/app` y `%E/swayshell/modules` están en `ReadOnlyPaths`.
Si ya instalaste la unidad, vuelve a ejecutar `scripts/install.sh` para
actualizarla. La lógica pura está en `shell/core/DragModel.js`, el controlador
y el fantasma en `shell/core/BarDrag.qml` y el detector de pulsación en
`shell/core/DragSource.qml`.

Si `config.json` es un enlace simbólico, la CLI escribe en el directorio del
destino real para poder crear el archivo temporal y reemplazar el destino
atómicamente. Consulta la ruta con
`readlink -f "${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/config.json"`.
Si el destino queda fuera de la ruta escribible de la unidad, añade su
directorio a un archivo de ajustes con `systemctl --user edit swayshell.service`.

```ini
[Service]
ReadWritePaths="/ruta/absoluta/al/directorio-del-config"
```

Reinicia la unidad con `bin/swayshellctl restart` para aplicar el ajuste.

## Espacios de trabajo

El módulo `workspaces` muestra siempre los botones del 1 al 5, aunque todavía
no existan en Sway. El ajuste entero `count` cambia este rango fijo: su valor
predeterminado es 5 y admite de 1 a 10. Por ejemplo, en `config.json`:

```json
{"modules": {"workspaces": {"settings": {"count": 7}}}}
```

Cada barra muestra solo los workspaces de su pantalla: el rango fijo y, después,
los existentes fuera del rango (incluidos los que solo tienen nombre).
Las áreas en uso (con ventanas) llevan el número con la tinta normal de la barra y
una línea debajo; las vacías, existan o no, el número atenuado. El área actual se
resalta con su número sobre un cuadrado de acento o un relleno y no lleva esa línea. Una urgente
toma la tinta de aviso: si tiene ventanas y no es la actual, cambia la línea por
una doble; si es la actual, cambia el cuadrado o el relleno por un borde de acento.
El lector de pantalla describe cada área como actual o en uso y añade que es
urgente cuando lo es; de una vacía sin más no dice nada.
Los workspaces con nombre como `2: web` ocupan el botón fijo de su número.
El clic activa el workspace existente o crea el número ausente mediante el
IPC de I3/Quickshell, sin ejecutar comandos de shell.

## Dock

El Dock es opcional y no es un módulo: no ocupa una sección de la barra. Está
apagado por defecto y funciona en todos los temas, con o sin el módulo `tasks`.

```sh
swayshellctl appearance dock.enabled true      # true o false; apagado por defecto
swayshellctl appearance dock.position left     # top, right, bottom (por defecto) o left
swayshellctl appearance dock.autohide true     # true o false; apagado por defecto
```

Se guarda en `config.json` como
`"dock": {"enabled": false, "position": "bottom", "autohide": false}` y aparece
en `swayshellctl list --settings`. Un archivo sin `dock` sigue siendo válido.

Con `dock.enabled` en `true` aparece una superficie en cada pantalla, centrada en
el borde elegido, con las aplicaciones ancladas primero y después las abiertas,
mientras no reordenes los iconos
[arrastrándolos](#reordenar-con-el-ratón).
Reserva su espacio, así que no tapa las ventanas en mosaico; la pantalla completa
lo cubre. Las acciones son las de la [barra de tareas](#barra-de-tareas-integrada):
clic enfoca o lanza, clic central cierra y clic derecho abre el menú, que se
despliega alejándose del borde. Un clic en un grupo de varias ventanas abre su
panel de tarjetas para elegir una, y el clic central abre otra, como en la barra de tareas. Al pasar el puntero aparece el mismo aviso
de tarjetas que en la barra de tareas (un clic enfoca la ventana y ✕ la cierra),
y el indicador junto al borde distingue ventanas abiertas, activas y
urgentes. Si no caben todas, la rueda recorre el resto. Sin ancladas ni ventanas
abiertas, el Dock no se muestra.

Dock y barra de tareas comparten los anclados (también con Inicio) y la
agrupación de ventanas; pueden estar activos a la vez.

Solo con el tema `crystalshell`, los iconos se amplían al pasar el puntero: el
que está debajo pasa de 32 a 44 px y los vecinos crecen menos cuanto más lejos
están, hasta dos casillas. Solo crece el dibujo: las casillas, las zonas de clic
y la superficie del Dock no cambian de tamaño. `panels.animation false` la
desactiva.

Con `dock.autohide` en `true` el Dock no reserva espacio y las ventanas usan todo
el que queda libre. Oculto no se dibuja y solo una franja fina en su borde recibe
el puntero; el resto de clics llega a la aplicación de debajo. Aparece al tocar
esa franja y se oculta, sin animación, poco después de que el puntero salga. No
se oculta con el puntero encima ni con el menú abierto. El cambio se aplica en
vivo. Límites:

- Si comparte borde con la barra, la franja queda junto a la barra y no en el
  borde físico de la pantalla.
- Entre dos monitores contiguos, el borde interior no frena el puntero: hay que
  detenerlo sobre la franja.
- Las ventanas a pantalla completa cubren el Dock, también su franja.

**Volver a una versión anterior:** esa versión rechaza `dock` como campo
desconocido. La barra arranca con el estado restaurado, pero los cambios por
CLI fallan hasta que borres la clave `dock` de `config.json`.

## Panel de Ajustes

`settings` ya no es un módulo de la barra (está retirado y no se puede
activar): Ajustes es una página del menú de inicio. Se abre desde **Inicio →
Sistema → Ajustes**, desde **Ajustes** en el menú del sistema de CrystalShell o
buscando «ajustes», «tamaño del texto», «apagar pantalla» o «recargar Sway» en
el buscador de Inicio. La página se crea al abrirla, no al arrancar el shell.
Tiene dos pestañas:

- **Pantalla** elige tras cuánto tiempo de inactividad se apaga la pantalla, o
  que no se apague nunca, y el tamaño del texto de la interfaz (100 %, 115 %,
  130 % o 150 %; véase `docs/TEMAS.md`, «Tamaño del texto»). Elegir un tamaño
  no cierra el panel.
- **Sway** tiene el botón **Recargar configuración de Sway**. Antes de recargar
  comprueba con `sway --validate` los archivos que leería la recarga, como se
  explica en
  [Acerca de y atajos](#acerca-de-y-atajos). Si hay errores no
  recarga y muestra las líneas que Sway rechaza (como máximo 20). Si Sway no
  puede arrancar para comprobarlos, recarga sin validar y lo avisa. La recarga
  solo se hace al pulsar el botón: cambiar un archivo no recarga nada. Cerrar el
  panel no interrumpe la recarga: si al terminar la pestaña no está a la vista,
  el resultado queda en la pestaña hasta la siguiente recarga y se envía como
  notificación del escritorio, que solo aparece si está instalado `notify-send`
  y las notificaciones están activas. Reiniciar el shell sí corta una recarga en
  curso, y puede no saberse si Sway llegó a recargar; también borra el resultado.

La lista de módulos y la zona horaria no se repiten aquí porque Inicio ya las
tiene: **Inicio → Módulos** muestra el estado configurado de cada módulo,
incluidos los desactivados (si falta un paquete requerido o hay un error de
configuración, la fila muestra el motivo aunque el interruptor esté activo), y
**Inicio → Actualizar → Zona horaria** busca en la lista de
`timedatectl list-timezones` y hace la confirmación y la autenticación en un
terminal flotante. **Inicio → Módulos** lee con `swayshellctl list --settings`
y guarda ejecutando `swayshellctl apply` con las opciones `--enable` y
`--disable` en una unidad transitoria de systemd del usuario. La CLI valida la
configuración, conserva los demás ajustes y publica el nuevo estado de la barra.

Los ajustes de paleta, acento, estilo y transparencia están en
[Inicio → Apariencia](STARTMENU.md#apariencia).

## Estilo de barra

`bar.style` admite `auto` (según el tema), `plano` (valor de fábrica) y `gotas`. `plano` dibuja una
franja continua de borde a borde. `gotas` dibuja pastillas redondeadas
separadas y aplica `bar.margin` alrededor de la barra.

```json
{"bar": {"style": "gotas", "background": {"mode": "glass", "color": "auto"}, "groups": [["cpu", "memory"], ["audio", "network"]]}}
```

En `gotas`, cada lista de `bar.groups` reúne sus módulos en una pastilla por
sección. Los módulos conservan su sección y el orden relativo dentro de la
pastilla, que se coloca en el primer hueco ocupado por uno de sus miembros.
Los módulos que quedan fuera de la lista aparecen en pastillas individuales.
Si omites `bar.groups`, se usan los grupos declarados por sección. En una
configuración con `layout`, un `bar.groups` vacío separa todos los módulos.
Cada ID puede aparecer una sola vez. Al editar mediante el panel se guardan
las posiciones y los grupos juntos en `layout`.

`bar.background.mode` admite `auto` (según el tema), `transparent`, `glass`
y `solid`. Con `panels.background.mode` en `auto`, el menú y los paneles siguen
el modo efectivo de la barra.

`bar.background.transparency` y `panels.background.transparency` guardan
porcentajes independientes en `config.json`. Admiten un entero de 0 a 100
o `"auto"`. En la barra, Auto pide el 40 % en modo cristal y el 70 % en modo
transparente; en los paneles, el 20 % y el 28 %. Con el tema `crystalshell`,
Auto pide el 16 % en cristal, tanto en la barra como en los paneles. El nivel
pedido se recorta, tanto en la barra como en los paneles, según el tema y su
modo claro u oscuro, hasta donde el texto y los acentos conservan un contraste
de 4,5:1 sobre un fondo blanco o negro, sin contar con ningún desenfoque. En los
temas incluidos ese tope queda entre el 2 y el 12 % en los paneles y entre el 2
y el 24 % en la barra. Los máximos fijos del código (25 % y 32 % en los
paneles, 80 % y 100 % en la barra, para cristal y transparente) quedan por
encima de todos esos topes y no se alcanzan, de modo que cristal y transparente
permiten el mismo máximo: solo cambia el nivel que pide Auto. El deslizador
refleja ese tope y, si el tema no admite ninguna transparencia, queda
desactivado con una nota que lo explica. El modo sólido conserva los fondos
opacos. El ajuste
afecta a fondos de barra, paneles, tarjetas y botones. El texto, los iconos
y los bordes conservan su opacidad. En los paneles de brillo, Bluetooth,
red, audio, CPU, GPU y memoria, los controles usan un relleno más tenue
para conservar la transparencia al superponerse al fondo.

```sh
swayshellctl appearance background.transparency 60
swayshellctl appearance panels.background.transparency auto
```

`panels.animation` (`true` por defecto) activa la
[entrada y salida de paneles y Dock](TEMAS.md#entrada-y-salida-de-paneles-y-dock)
de los temas `eleven` y `crystalshell`, y, en todos los temas, el fundido del
aviso de miniaturas de la barra de tareas y el Dock.

Al cambiar de modo se conserva el porcentaje guardado y se aplica el límite
del nuevo modo. Los ajustes antiguos de `bar.panelOpacity` siguen sirviendo
como valor inicial en modos translúcidos mientras no se guarde un nivel para
los paneles.

`bar.background.color` admite `auto` (el color `base` del tema), `black` o
`#RRGGBB`. En `plano` el fondo y el color se aplican a la franja completa; en
`gotas` la franja de la barra permanece transparente y el fondo y el color se
aplican a cada pastilla. Consulta el
[tema común](DISENO.md#tema-común) para editar el color base y el acento.

`bar.look` ajusta la densidad y los controles. `swayshell` (predeterminado)
atenúa el número de los espacios de trabajo vacíos, marca el activo con un cuadrado de acento y
usa una celda de 27 px para iconos con texto cuando la barra mide 26 px.
`catppuccin` dimensiona los controles según la altura de la barra.
Un nombre de apariencia desconocido usa `swayshell`.

`bar.height` tiene un valor inicial de 26 px (rango 24–96), y `bar.margin`
de 4 px (rango 0–48). La altura con la que se dibuja la barra es `bar.height`
multiplicada por el tamaño del texto de la interfaz (`textScale`, 100 % por
defecto; con 150 % una barra de 26 px mide 39 px), con 96 px como máximo.
En Catppuccin las medidas de los controles se derivan de esa altura (`h`):
botones de `max(16, h-4)` px, celda de icono 4 px más pequeña que el botón
(`max(12, botón-4)`), tinta del glifo al 78 % de esa celda (mínimo 10 px),
texto de `max(10, 0,48·h)` px, relleno de control `spacing/2` y esquinas
cuadradas. Con la altura por defecto (26 px, con el texto al 100 %) salen
botones de 22 px, celdas de 18 px e iconos de 14 px; con otra altura las cifras
cambian en proporción. Los paneles conservan sus controles de 28 px (iconos de
16 px en una celda de 20 px).
La excepción es el tema Eleven con `swayshell`, que escala letra e iconos de la
barra con su altura (ver [Tema `eleven`](TEMAS.md#tema-eleven)).

`IconButton` tiene la propiedad `compact` (por defecto `false`): `false` es el
control de panel (28 px de alto, celda de 20 px); `true` es el control del
tamaño de la barra descrito arriba. `BarModule` y el selector de áreas de
trabajo usan `compact: true`; un widget que dibuje su propio botón dentro de la
barra debe hacer lo mismo para que icono y altura sigan `bar.height`.
Además admite `iconSize` (0, el predeterminado, usa la medida del tema),
`detail` (segunda línea bajo la etiqueta; la letra se limita al 40 % de la
altura de los controles de la barra) y `externalSurface` (el fondo lo pinta
quien usa el control y la tinta sigue siendo la normal).

Un control `compact` bajo el puntero o con el foco se pinta sobre el relleno
`barHover`. Conserva allí su tinta de estado (aviso, crítico, urgente o acento)
o la atenuada (`muted`, que no es un estado) si esta mantiene 4,5:1 sobre ese
relleno, sobre un fondo negro y sobre uno blanco (`Theme.barHoverFits`). Si no,
usa la tinta normal de la barra, que siempre lo cumple, y dibuja bajo el texto
una marca cuya forma distingue el estado sin depender del color: línea simple
para aviso y urgente (que toma la tinta de aviso), línea doble para crítico y un
punto para el acento de un estado vivo (el túnel activo de `vpn`). Un área de
trabajo urgente es la excepción: usa la línea doble, para no confundirse con la
línea de «en uso». La forma no
se deduce del color: cada módulo fija junto a su tinta el estado que significa
(`stateKind`: `warning`, `critical` o `accent`; vacío si no hay estado). Ni la
tinta atenuada (`muted`) ni el acento fijo que solo identifica el botón de
inicio y el menú del sistema son un estado: no llevan marca, y bajo el puntero o
el foco el texto toma la tinta normal de la barra si su tinta no se lee sobre
ese relleno. Una tinta transparente (`Theme.clear`, la del glifo genérico que
oculta Ajustes rápidos al mostrar sus iconos de estado) no tiene nada que leer:
se conserva transparente bajo el puntero y el foco. Cada línea de la marca mide
1 px de grosor y el punto 3×3 px a 100 % del tamaño del texto
(2 px y 5×5 px con 150 %); queda dentro del botón y bajo el texto y el
icono (pegada al borde inferior en la barra más baja). En los controles de
panel, un chip con relleno de acento (el editor de la disposición de la barra)
dibuja el foco con un borde del color de su tinta (`focusRing`), para
distinguirlo del puntero.

Después de editar `config.json`, ejecuta `swayshellctl apply`: el cambio se
publica en `resolved.json` y se aplica en caliente. Los cambios de disposición
cierran el panel abierto. La CLI valida `bar.look` y `bar.style` antes de publicar.

Los paneles desplegables conservan el color RGB del tema. `bar.panelOpacity`
fija la opacidad de su fondo entre `0.0` y `1.0` (predeterminado `1.0`).

Las configuraciones anteriores siguen aceptando `style: "flat"` y
`style: "islands"`, así como `bar.opacity` y `bar.color` (`#RRGGBB` o
`#RRGGBBAA`). Para elegir el fondo de forma explícita, usa `bar.background`.

## Iconos y fuentes en Fedora

`JetBrainsMono Nerd Font` es la fuente de texto predeterminada de los temas
`retro-terminal` y `cielo`, pero ningún paquete de los repositorios oficiales de
Fedora la proporciona y el instalador no la ofrece. Si no la instalas por tu
cuenta, el texto se dibuja con otra fuente del sistema. Para usar la que ofrece
el instalador, elige la familia NF de `cascadia-mono-nf-fonts` (`Cascadia Mono NF`;
`fc-list : family` muestra el nombre exacto) en **Inicio → Apariencia → Fuentes**. El valor `font` de `config.json`
queda vacío al elegir **Auto**, que recupera la fuente del tema.

`bar.iconSet` admite `"auto"` (valor por defecto), `"unicode"` y `"nerd"`.
`auto` usa Nerd si hay una familia Nerd instalada y, si no, Unicode; `nerd`
también cae a Unicode si falta una fuente compatible.

```json
{"bar": {"iconSet": "nerd", "iconFont": "CaskaydiaMono NF"}}
```

`bar.iconFont` selecciona una familia exacta instalada, no una ruta de archivo:
hasta 64 letras, dígitos, espacios o guiones; vacío (por defecto) elige la
primera familia instalada con `Nerd Font` en el nombre o, si no hay, terminada
en `NF`/`NFM`/`NFP` (con un estilo opcional, como `Hack NF Semibold`). La cadena
validada llega a `Theme.iconFont`; el tema puede seguir proporcionando
`iconFont` cuando la barra no fija ninguno. Para ver las familias instaladas:
`fc-list : family`; Cascadia Mono NF suele anunciar `CaskaydiaMono NF`.

`Icons` consulta `Qt.fontFamilies()`: acepta la preferida solo si existe y su
nombre contiene las palabras `Nerd Font` o termina en ` NF`, ` NFM` o ` NFP`,
seguido opcionalmente de palabras de estilo como `NF Semibold` o `NFM Light Italic`.
La detección distingue mayúsculas. Sin una familia preferida compatible,
busca primero una familia con `Nerd Font` y después una
terminada en `NF`. Una fuente normal como DejaVu Sans no habilita glifos
privados. Los glifos Nerd son los codepoints de Nerd Fonts v3 (Font Awesome 4 y
Material Design); `tests/unit/test_icons.py` comprueba sus rangos. Si no hay
ninguna fuente compatible, `useNerd` es falso y tanto los glifos como su fuente
vuelven a Unicode. La tabla usa símbolos con presentación de texto y
etiquetas cortas como `BT`, `V0`–`V3` para volumen y `B1`–`B3` para batería.
La prueba localiza las familias con `fc-list` y comprueba los símbolos con
`fc-query` en DejaVu Sans y Noto Sans Symbols 2, según estén instaladas.
La fuente elegida es `DejaVu Sans`, después
`Noto Sans Symbols 2` y por último sans-serif; si ninguna está presente, Qt
resuelve cada glifo con sus fuentes de sustitución. El nombre de familia no
permite certificar fuentes modificadas o incompletas.

Todos los glifos están en `shell/core/Icons.qml`, con las mismas claves en
ambas tablas. Hay glifos para los niveles del altavoz y para el micrófono.
Red distingue Ethernet, intensidad Wi-Fi, desconexión (también un
equipo solo con Ethernet sin cable), radio apagada y ausencia de Wi-Fi y de
puerto Ethernet. Batería usa cinco niveles (10/30/60/90 %) y carga.
Brillo usa un sol con tres niveles (hasta 33 %, hasta 66 % y por encima).
CPU, memoria, GPU, temperatura, brillo, Bluetooth, luz nocturna y energía usan
el mismo tratamiento óptico y los colores del tema.
Con Nerd Font, CPU es un procesador con patillas en los cuatro lados
(`nf-fa-microchip`, U+F2DB), memoria es un módulo de RAM (`nf-md-chip`,
U+F061A) y GPU es una tarjeta de expansión (`nf-md-expansion_card`, U+F08AE);
los tres se distinguen a 16-18 px. En Unicode: `▣` CPU, `▥` memoria y `◫` GPU.

`IconGlyph` mide la tinta con `TextMetrics.tightBoundingRect` y la centra en
su celda. Los paneles usan tinta de 16 px en una celda de 20 px. En la barra,
`compact` usa las medidas de `bar.look`. Cambiar de nivel deja la etiqueta
en la misma posición. Para nuevos módulos usa `Icons.glyph(nombre)` y
la propiedad `icon` de `BarModule` o `IconButton`, sin incrustar glifos en etiquetas.

Unicode usa símbolos estándar y fuentes alternativas de Qt. En Fedora:

```sh
sudo dnf install google-noto-sans-symbols-2-fonts google-noto-color-emoji-fonts dejavu-sans-fonts
```

## Widget y panel

### Menú del sistema (solo CrystalShell)

`systemmenu` es un menú compacto con icono propio, junto al botón de Inicio.
Solo se muestra con el tema `crystalshell`; con los demás no ocupa sitio aunque
esté activado. La [disposición Crystal](TEMAS.md#disposición-crystal) lo
enciende, o se activa con `bin/swayshellctl enable systemmenu`. Contiene:

- **Acerca de este equipo**: la información del equipo, dentro del mismo panel;
- **Ajustes**: abre Inicio en su página **Ajustes** (se oculta si `startmenu`
  está apagado);
- **Administrador de tareas**: abre el monitor del sistema, como en Inicio;
- las acciones de sesión y energía del módulo `power`, con las mismas
  confirmaciones.

Escape cierra el panel, salvo en **Acerca de este equipo**, donde vuelve al
menú, y durante una confirmación, que la cancela.

### Monitorización (opcional)

`cpu` y `memory` vienen activados en `config.default.json` y ocupan la sección
derecha de una instalación nueva. `gpu` y `temperature` están desactivados por
defecto. Cada uno se habilita o se desactiva por separado, se añade a la sección
derecha y abre su propio panel al hacer clic:

```sh
bin/swayshellctl enable gpu
bin/swayshellctl enable temperature
bin/swayshellctl disable cpu         # memory se quita igual
```

Los cuatro aceptan `interval`: segundos enteros entre 1 y 10, con defecto 2.
Por ejemplo:

```json
{"modules": {"cpu": {"enabled": true, "settings": {"interval": 3}}}}
```

`gpu` acepta además `nvidia`: booleano, con defecto `false`. Declara que el
equipo tiene una GPU NVIDIA con `/usr/bin/nvidia-smi` y que quieres sus
lecturas; swayshell no ejecuta nada para averiguarlo. Actívalo con:

```sh
bin/swayshellctl apply --setting gpu nvidia true
```

El esquema del manifiesto usa la validación habitual de ajustes
(`config.py` y resolución del manifiesto): un tipo distinto del declarado o un
valor fuera de rango dejan el módulo afectado con error. Después de editar,
ejecuta `bin/swayshellctl apply`.

- `cpu`: la barra muestra el icono y el porcentaje total por diferencia entre
  muestras de `/proc/stat`, sin contar guest dos veces. El panel muestra cada núcleo y la carga de 1, 5 y
  15 minutos de `/proc/loadavg`. Espera dos muestras válidas para mostrarse;
  iowait puede disminuir: su delta se limita a [0, total]. Las muestras con
  delta total inválido conservan el último porcentaje; los núcleos nuevos
  necesitan una nueva pareja.
- `memory` muestra el icono y el porcentaje de RAM usada en la barra. El panel
  detalla la RAM usada y total en GiB. Calcula el uso como `MemTotal - MemAvailable`.
  El panel añade disponible, libre, buffers, caché y swap usada/total. Lee
  `/proc/meminfo`; una swap total de cero significa que no hay swap.
- `gpu`: solo con `nvidia: true`, NVIDIA usa un único `Process` compartido con
  argumentos fijos:
  `/usr/bin/nvidia-smi --query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits`.
  Limita stdout y stderr a un presupuesto conservador de 16 KiB, descarta
  stderr, cierra stdin y cancela a los 1,5 segundos. No solapa consultas.
  No comprueba antes que el ejecutable exista. Si `nvidia-smi` no puede
  arrancar (no está o no es ejecutable), Quickshell escribe un solo WARN
  (`Process failed to start`) y no hay más intentos hasta desactivar y volver a
  activar `nvidia` o reiniciar el shell. Un código de salida distinto de cero, un
  tiempo de espera agotado o una salida inválida retrasa el siguiente intento 30,
  60, 120, 240 y como máximo 300 segundos; un éxito, o desactivar y volver a
  activar `nvidia`, reinicia ese backoff. No registra un WARN por muestra.
  Desactivar y volver a activar `nvidia` son estos dos comandos (repetir solo el
  segundo con el ajuste ya activo no reintenta nada):

  ```sh
  bin/swayshellctl apply --setting gpu nvidia false
  bin/swayshellctl apply --setting gpu nvidia true
  ```

  Sin `nvidia: true` nunca se ejecuta `nvidia-smi`, tampoco al arrancar, y un
  equipo cuya única GPU sea NVIDIA oculta el módulo si el controlador no expone
  `gpu_busy_percent`.
  Consultar NVIDIA puede despertar una dGPU, y muestrearla puede impedir que se
  suspenda. Se aplica una espera mínima global
  de 5 segundos entre lanzamientos (con la tolerancia de los tics que se
  describe más abajo), incluso con sysfs disponible y ajustes de
  1–4 segundos; sysfs conserva el intervalo configurado. Las consultas salen
  con el muestreo, en el primer tic en que ya ha pasado la espera (5
  segundos, o el intervalo configurado si es mayor): con tics puntuales, con 1
  segundo se separan 5, con 2 o 3 segundos, 6, y con 4 segundos, 8. Solo los
  tics del muestreo tienen una tolerancia del 10 % de esa espera (500 ms con
  5 segundos, 1 s con 10): un tic que llega algo antes, porque el temporizador
  se desvía, ya consulta; por eso con 1 segundo un tic a los 4,5 s consulta, y
  uno a los 4,4 s espera al siguiente. Cualquier otra petición (p. ej. volver a
  activar `nvidia`) exige la espera entera: desactivar y volver a activar
  `nvidia` no salta ese mínimo. Esta es la política mínima de consumo,
  independiente de la visibilidad del widget o panel.
  El mínimo y el backoff se miden con un reloj monótono: cambiar la hora del
  sistema no los acorta ni los alarga, y el tiempo en suspensión no cuenta.
  El servicio solo existe mientras el módulo GPU está habilitado; al
  deshabilitarlo y habilitarlo de nuevo se crea otro, que empieza de cero.
  Si NVIDIA no está declarada o no da lecturas válidas, busca `gpu_busy_percent` bajo
  `/sys/class/drm/cardN/device` (AMD/Intel cuando el controlador lo expone).
  Solo crea lectores para nombres `^card[0-9]+$` con directorio `device/`;
  excluye conectores como `card0-HDMI-A-1`. Lee
  VRAM en `mem_info_vram_used`/`mem_info_vram_total` y temperatura hwmon.
  La barra muestra el icono y el mayor porcentaje de uso entre las GPU detectadas.
  El panel detalla el uso de cada una.
  Las métricas opcionales ausentes se muestran como «—».
- `temperature`: máximo de los sensores CPU `coretemp`, `k10temp` o
  `zenpower` en `/sys/class/hwmon/*/temp*_input`. Descarta lecturas no
  numéricas, cero, negativas o mayores de 150 °C. El panel muestra cada
  sensor. A partir de 75 °C usa `Theme.warning` y de 90 °C `Theme.critical`
  (si el tema no define `critical`, este toma el color del texto del tema).
  Usa los colores del tema. Bajo
  el puntero o el foco conserva ese color si mantiene 4,5:1 sobre el relleno
  que toma el control; si no, usa la tinta normal y dibuja bajo el texto una
  línea simple (aviso) o doble (crítico).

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
pruebas Node se ejecutan también desde `python3 -m unittest discover -s tests/unit -t .`.

### Batería, brillo, Bluetooth, luz nocturna y energía (opcionales)

`battery`, `brightness`, `bluetooth` y `nightlight` vienen activados en
`config.default.json`; `power` está desactivado por defecto y se añade a la
derecha al habilitarlo. Sus servicios se comparten
entre pantallas y los widgets se ocultan con `available=false` si falta su
herramienta o hardware. Las configuraciones que habilitan explícitamente
`power` conservan el widget. El [menú de inicio](STARTMENU.md) carga también
el servicio de energía para la categoría Sistema.

Las esperas de reintento de Bluetooth, luz nocturna, brillo y perfiles de
energía no avanzan mientras el equipo está suspendido: al reanudar se cumple lo
que quedaba.

```sh
bin/swayshellctl enable battery brightness bluetooth nightlight power
```

`battery` y `brightness` aceptan `interval`: segundos enteros de 1 a 300;
`battery` acepta además `show-percent` (booleano, defecto `true`) para mostrar u ocultar el porcentaje junto al icono en la barra (con Eleven y CrystalShell, en el botón de [Ajustes rápidos](TEMAS.md#sin-iconos-repetidos));
`bluetooth`, de 5 a 300. El defecto es 10. `nightlight` acepta `temperature`: kelvin enteros de
2500 a 6500, defecto 4500. El esquema del manifiesto y la resolución habitual
de `config.py` rechazan booleanos, cadenas numéricas y valores fuera de rango;
solo queda desactivado el módulo con ajustes inválidos. `power` no muestrea.

- `battery` lee exclusivamente directorios `^BAT[0-9]+$` de
  `/sys/class/power_supply`. El widget muestra el glifo según el nivel de carga
  (cinco niveles), la variante de carga cuando está cargando o conectada y
  `Theme.critical` cuando descarga por debajo del 15 %. Muestra el porcentaje
  junto al icono cuando `show-percent` está activo (predeterminado `true`) y se
  oculta si el equipo no tiene batería. El panel compacto resume porcentaje,
  estado y tiempo restante con `energy_now` y `power_now` (o `charge_now`,
  `charge_full` y `current_now`, sin mezclar unidades), incluye el interruptor
  para mostrar el porcentaje en la barra y ofrece los modos Ahorro,
  Equilibrado y Rendimiento. Mientras dura la primera lectura los tres botones
  están deshabilitados, sin aviso. Si falta el servicio de perfiles de energía
  o no responde, siguen deshabilitados y aparece un aviso. Si el servicio
  está disponible, se habilitan los modos que ofrece. El servicio D-Bus lo
  presta `tuned-ppd` o `power-profiles-daemon`. Al arrancar no se ejecuta nada:
  la primera comprobación y lectura ocurren al abrir el panel. Con
  `/usr/bin/powerprofilesctl` la lista y los cambios pasan por él; sin ese
  comando se leen y escriben en el servicio D-Bus con `/usr/bin/busctl`. Tras
  cada cambio se vuelve a leer el valor real; si el cambio se
  rechaza o no queda aplicado, el panel lo dice. El aviso se quita si la
  primera lectura que responde muestra activo el modo pedido; si, ya leído el
  modo tras el rechazo, se detecta otro cambio hecho desde fuera; al volver a
  abrir el panel, y al pulsar un modo disponible. Solo mientras el panel está
  abierto, `/usr/bin/gdbus monitor` escucha las señales del servicio y cada
  cambio hecho desde fuera se vuelve a leer; al cerrarlo, el proceso termina.
  Si el modo activo no es ninguno de los tres (`unknown` en `tuned-ppd`), no se
  marca ninguno hasta que vuelve a serlo.
  Sin métricas opcionales válidas muestra «—»; el widget usa la primera batería.
- `brightness` lee `/sys/class/backlight/*/{brightness,max_brightness}`.
  El panel muestra la cabecera **Brillo** sobre un deslizador del 1 al 100 %. Aplica el valor al soltarlo
  o al usar el teclado. La rueda sobre el widget ajusta el brillo en pasos de
  5 %. Ambos controles usan la primera fuente válida y pasan el nombre
  validado y el valor como argumentos separados a `/usr/bin/brightnessctl`.
  Sin ejecutable, el deslizador queda en modo de lectura; el primer intento de
  escritura lo comprueba y muestra que falta `brightnessctl` (sin espera de
  reintento). Si falla una escritura por otra causa (permisos), recupera el valor
  de sysfs y respeta la espera antes de reintentar.
  Sin retroiluminación disponible, el widget queda oculto.
- `bluetooth` usa `/usr/bin/bluetoothctl` (paquete opcional `bluez`) y consultas
  fijas `show`, `devices`, `devices Paired` y `devices Connected`. Solo ofrece
  conectar/desconectar MAC mayúsculas validadas y presentes en la lista de
  emparejados. El interruptor ejecuta `power on` o `power off`. «Olvidar»
  ejecuta `remove` sobre un equipo emparejado, solo tras confirmarlo. Los nombres
  externos se sanean y se muestran como texto plano.
  «Buscar equipos» y «Emparejar» usan `shell/core/bluetooth_helper.py`, que habla
  con BlueZ por D-Bus (`python3-gobject-base`, paquete opcional: sin él no se
  puede buscar ni emparejar, y el panel dice que no se ha podido completar; lo
  demás sigue funcionando) y solo se ejecuta cuando el usuario lo pide.
  La búsqueda termina a los 30 segundos, al pulsar «Detener la búsqueda»
  o al cerrar el panel. El emparejamiento tiene un límite de 60 segundos (más
  hasta 20 para volver a encontrar el equipo) y se cancela al cerrar. Una vez
  emparejado, el intento de conexión dura hasta 15 segundos más y termina solo,
  aunque se cierre el panel. Con varios adaptadores, la búsqueda y el
  emparejamiento usan el mismo controlador que lee `bluetoothctl show`. Si ese
  controlador cambia, ambos se detienen y se releen las listas; hasta que esa
  lectura funciona no se puede buscar, conectar, olvidar ni cambiar el encendido.
  Apagar el adaptador también detiene la búsqueda y el emparejamiento. En los dos
  casos, si así se corta uno de ellos, o seguía en pantalla el aviso de su fallo,
  el panel dice que el adaptador ha cambiado o que el Bluetooth está apagado. El
  aviso de un fallo se mantiene aunque después no se pueda leer el estado. Cuando
  el adaptador vuelve a leerse encendido, tras estar apagado u oculto o tras una
  lectura fallida (también durante una búsqueda o un emparejamiento), se retiran
  los avisos de que no hay adaptador, de que el servicio no responde y de que el
  Bluetooth está apagado. Excepción: si la lectura fallida no ocultó el
  adaptador, un aviso de esos que llegue mientras la siguiente lectura está en
  curso es más reciente que ella y se conserva. El ayudante registra un agente de
  emparejamiento propio que solo responde por el equipo elegido y no confirma
  ninguna pregunta por su cuenta: el código se confirma o se rechaza en el panel,
  o se escribe el PIN o el código que muestre el equipo. Un equipo sin pantalla
  ni teclado (auriculares, altavoces, muchos ratones) puede emparejarse sin ninguna pregunta al pulsar
  «Emparejar» (modo «Just Works»), sin protección frente a un intermediario.
  Rechaza las autorizaciones de servicio. En cuanto BlueZ empareja, el panel lo
  da por emparejado; después marca el equipo como de confianza e intenta
  conectarlo, y un fallo en esos dos pasos no anula el emparejamiento. Cuando el
  ayudante de emparejamiento termina, por cualquier causa, se releen los equipos
  sin esperar el reintento de una lectura fallida. Todo se maneja con el teclado.
  En ajustes rápidos, «Gestionar dispositivos Bluetooth» abre los mismos
  controles cuando el módulo `bluetooth` está apagado y el adaptador encendido.
  No ejecuta nada al arrancar: el widget se muestra mientras el módulo esté
  habilitado y no se comprueba `bluetoothctl` ni se lee `show` hasta que se abre un
  panel (el suyo o el de controles) o se pide una acción. Con un panel abierto,
  cada intervalo consulta solo `show`; abrir el panel o completar una acción
  refresca los dispositivos. Si falta `bluetoothctl`, el widget se oculta en
  cuanto una lectura lo comprueba y no se reintenta. Si la lectura falla (por
  ejemplo, sin controlador), el widget se oculta y se reintenta él solo, sin
  necesidad de abrir el panel, con espera creciente de 30 a 300 segundos
  (backoff); reaparece en cuanto una lectura funciona. Sin fallo previo ni
  panel abierto no se ejecuta nada. Los errores de acción muestran un mensaje y
  conservan el último estado.
- `nightlight` permite ajustar la temperatura de 2500 a 6500 K en su panel.
  El ajuste se aplica al soltar el deslizador o al moverlo con el teclado
  y dura mientras el servicio esté cargado. El interruptor alterna un único
  proceso propio: prefiere `/usr/bin/wlsunset`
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
- `power` ofrece Bloquear, que activa la pantalla de bloqueo nativa de swayshell
  (`LockScreen.qml` mediante `WlSessionLock` / `ext-session-lock`). El shell
  conserva `NoNewPrivileges=yes`; la contraseña se verifica en un ayudante
  aparte, `unix_chkpwd` (en `/usr/bin` o `/usr/sbin`), lanzado en una unidad
  transitoria del gestor de usuario con `systemd-run --user --pipe --quiet
  --collect --wait`, enviando la clave por `stdin` terminada en NUL (`\0`) y
  cerrando `stdin` (solo cuentas locales gestionadas por `pam_unix`), con pausa
  de 2 segundos tras cada intento fallido. La presencia de `systemd-run` y
  `unix_chkpwd` se comprueba en el primer bloqueo, no al arrancar; la única
  excepción es que el shell arranque con un bloqueo pendiente de recuperar, que
  bloquea enseguida y las comprueba entonces. Tampoco se ejecuta `id -un` al
  arrancar: lo lanza el bloqueo (también el de recuperación) antes de esas
  comprobaciones, y como prima sobre `$USER` y `$LOGNAME`, mientras esa consulta
  está pendiente no se verifica la contraseña: se descarta lo escrito, sin
  guardarlo, y se avisa («Comprobando el usuario; vuelve a escribir la
  contraseña», `lock.username_pending`). Tiene un plazo de 2 segundos: vencido,
  se le envía SIGKILL si ya tiene pid (si no, se cancela su arranque), se ignora
  su salida tardía y la verificación recurre a `$USER`/`$LOGNAME`; no se recurre
  a `swaylock` por eso. El bloqueo nativo espera la respuesta de las
  comprobaciones de `systemd-run` y `unix_chkpwd` como máximo 2 segundos. Si
  falta alguna de las dos o no responde a tiempo, el shell no está disponible o
  Sway rechaza `WlSessionLock`, recurre a `swaylock -f` en una unidad
  transitoria de systemd de usuario (necesita `swaylock`, `pgrep`, `systemd-run`
  y el entorno de sesión) y termina correctamente si `swaylock` ya está activo
  para ese usuario. Si el motivo era una herramienta ausente o el plazo y ese
  respaldo falla o no termina en 3 segundos, toma el bloqueo nativo (si Sway lo
  rechaza también y `swaylock` vuelve a fallar, la sesión queda sin bloquear y
  el shell avisa); sin `systemd-run` o `unix_chkpwd` esa pantalla no puede
  verificar la contraseña (ver [Diseño](DISENO.md)). Fondos y el instalador
  gestionan el listener de `swayidle` en el bloque de Sway. El módulo también
  ofrece Suspender (`/usr/bin/systemctl suspend`), Reiniciar
  (`/usr/bin/systemctl reboot`) y Apagar (`/usr/bin/systemctl poweroff`). Cerrar
  sesión usa `I3.dispatch("exit")` de Quickshell. La unidad de usuario pasa a
  Quickshell el socket de Sway como `I3SOCK`.
- Hibernar está disponible si `CanHibernate` de logind devuelve `yes` y existe
  `/usr/bin/busctl`. Si no lo está, el panel de energía (también el del
  [menú del sistema](#menú-del-sistema-solo-crystalshell)) y el desplegable del
  botón de energía de los diseños Eleven y Crystal ocultan la acción; en la lista
  [Energía](STARTMENU.md#energía) del menú de Inicio la fila permanece visible y
  atenuada. Si falta `/usr/bin/systemctl`, ese desplegable también oculta
  Suspender, mientras que el panel y la lista la muestran desactivada. Mientras
  una de las dos comprobaciones (`CanHibernate` para Hibernar, la presencia de
  `/usr/bin/systemctl` para Suspender) siga sin hacerse, el desplegable no oculta
  esa acción: sale atenuada hasta que llega la respuesta, y solo desaparece si
  concluye que no está disponible (un fallo o un tiempo agotado de la consulta
  cuenta como no disponible). Hibernar también desaparece en cuanto se sabe que
  falta `/usr/bin/busctl`, aunque la consulta de `CanHibernate` no haya
  terminado. Esa consulta se hace cada vez que se pulsa el botón de energía
  (también en Primeros pasos, porque es una acción del usuario) y, mientras dura,
  Hibernar vuelve a contar como sin comprobar aunque una consulta anterior
  dijera que no; Suspender no se vuelve a comprobar, porque `systemctl` se
  busca una sola vez.
  El desplegable conserva sus seis elementos: la respuesta solo muestra u oculta
  esas dos, sin recrear el menú abierto ni perder la selección del teclado. El
  servicio no consulta `CanHibernate` al arrancar: solo al abrir el panel de
  energía, el menú del sistema, el menú de Inicio o ese botón, salvo en Primeros
  pasos, donde el menú espera a que pases de sección, busques o elijas una fila
  que lo requiera (véase [Energía](STARTMENU.md#energía)); si el botón ya
  consultó, esa primera apertura no repite la consulta. Solicita `Hibernate` a
  logind mediante `/usr/bin/busctl`. Salvo Bloquear, cada acción exige pulsar
  Confirmar entre 400 ms y 5 segundos después de elegirla. Ambos plazos los miden
  temporizadores, así que atrasar el reloj no los alarga; además, Confirmar no
  ejecuta nada si según el reloj del sistema ya pasaron los 5 segundos (por
  ejemplo, al reanudar tras una suspensión). Cancelar recibe el foco inicial.
  Cancelar o cerrar el panel elimina la confirmación.

Las lecturas sysfs usan `FileView` sin procesos; fuentes inválidas se reintentan
cada 30 segundos sin avisos repetidos. Los ejecutables se comprueban una sola
vez por vida del servicio, salvo que la comprobación tarde más de 1,5 segundos
(el sistema muy cargado) o la maten con una señal: eso no decide nada, la orden
en curso termina con error, quien solo espera la comprobación recibe la señal
`probeEnded()` (y deja de esperar: Luz nocturna descarta el arranque pendiente,
la lectura de atajos avisa de que no está disponible y el sondeo de gamma libera
los controles) y se vuelve a comprobar la próxima vez, en vez de dar el
ejecutable por ausente hasta reiniciar el shell. Una orden pedida mientras la
comprobación vencida aún se cierra espera una comprobación nueva. El servicio de
perfiles de energía también oye `probeEnded()` (`failPoll()`): el panel muestra
«no disponible» en vez de dejar los botones desactivados sin mensaje. Las
operaciones cortas cierran stdin, descartan stderr, limitan la salida total a
64 KiB conservadores y tienen un tiempo límite de 15 segundos mediante `Timer`;
no se solapan. El proceso persistente de luz
nocturna limita su salida a 16 KiB y termina si supera ese presupuesto.
Los argumentos son listas, sin intérprete shell. Los parsers y las listas
permitidas residen en `HardwareModel.js`; sus fixtures Node, pruebas de
configuración y pruebas QML con sysfs sintético corren con unittest.

### Teclado (opcional, `keyboard`)

`keyboard` («Teclado») viene desactivado (sección derecha, sin red); se activa
con `swayshellctl enable keyboard`. El widget no consulta nada: se suscribe a los
eventos de Sway y muestra la distribución de teclado en el tooltip a partir del
primer cambio de distribución (`xkb_layout`) o de mapa de teclado (`xkb_keymap`,
por ejemplo al recargar la configuración) que Sway anuncia (antes, el tooltip no
la indica). El clic izquierdo abre el panel, que lee la distribución activa al
abrirse y cuando Sway emite un evento `output` o `input`, y el botón «Cambiar»
pasa a la siguiente. Usa `status` y `layout-next` del `display_cli.py` del módulo
de pantallas, aunque `display` esté desactivado.

### Pantallas (opcional, `display`)

`display` («Pantallas») viene activado en la configuración inicial
(`config/config.default.json`), aunque su manifiesto declare
`defaultEnabled: false` (sección derecha, sin red). El clic izquierdo abre el
panel; el derecho y la rueda no hacen nada.

El panel lee el estado al abrirse y vuelve a leerlo cuando Sway emite un evento
`output` o `input`; no hay lecturas periódicas. Es una sola vista: la fila de
botones numerados de los monitores («1: eDP-1»), que también alcanza las
pantallas apagadas; el lienzo de la disposición; lo del monitor elegido y, al
final, «Identificar» y «Escenas». El monitor elegido es el que se agarra en el
lienzo o el que se pulsa en esa fila. De él se enseñan el nombre, el fabricante y
el modelo como texto plano y el botón de encender o apagar (nunca el último
encendido: el botón no se puede pulsar y se dice por qué, y el CLI también lo
rechaza), y una fila por ajuste con su valor actual: resolución, frecuencia,
escala (1, 1.2, 1.5 y 2) y orientación (0°, 90°, 180° y 270°, con un icono cada
una). La lista de opciones de una fila solo se despliega al pulsarla (una a la
vez; Esc o elegir una opción la pliega), la resolución y la frecuencia salen solo
de entre los modos que anuncia Sway, con la resolución preferida del monitor y la
frecuencia más alta de la resolución en uso marcadas como recomendadas, y una fila
sin nada que elegir solo dice el valor. Debajo van el brillo y la sincronización
adaptable (VRR), que solo se ofrece si Sway informa de cómo la tiene la
pantalla: si no lo dice, o si responde que no la admite, el botón no se puede
pulsar, se explica en un texto y no hay error ni se finge un cambio. De un
monitor apagado solo se ofrece encenderlo.
Todo lo que pueda dejar una pantalla sin imagen (modo, escala, sincronización
adaptable, encendido y apagado, giro y posición) pasa por la confirmación con
cuenta atrás de 15 s, vuelve a lo anterior si se cancela o se agota, y se guarda
al confirmar. Con dos o más
encendidas, el lienzo dibuja cada una como un rectángulo a escala de su tamaño
lógico (con escala y giro ya aplicados), que enseña solo su número (el mismo que
«Identificar»; el nombre va en la fila de botones y en el nombre accesible). Se coloca
arrastrándolo con el ratón, o con las flechas del teclado cuando el lienzo tiene
el foco: un contorno con el color de acento muestra dónde quedará al soltar. La
geometría (`Geometry.js`, funciones puras con pruebas) lo imanta a los lados de
las demás sin huecos ni solapes, lo alinea con sus bordes y su centro, y no deja
que una pantalla que estaba unida quede aislada; cada movimiento pasa por la
misma confirmación con cuenta atrás de 15 s que el resto de cambios. El botón
«Identificar» muestra durante 3 s un número grande en cada pantalla, el del
rectángulo de ese monitor, con `shell/core/IdentifyWindows.qml`, que el panel
carga solo mientras se pide; no lee nada nuevo. El panel mide como mucho 520 px de
alto; si no cabe, se desplaza, y muestra la pregunta de confirmación y lo que
tenga el foco del teclado.

Todo pasa por `display_cli.py` (solo biblioteca estándar), que ejecuta
`/usr/bin/swaymsg` con listas de argumentos, sin shell, con plazo de 5 s y
nunca como administrador. `status` devuelve cada salida, también las apagadas,
con `name`, `make`, `model`, `serial`, `active`, `power`, `mode`, `scale` (con
dos decimales, para mostrarla), `exact_scale` (con seis, para reponerla), `x`,
`y`, `width`, `height` (tamaño lógico, ya con la escala y el giro), `transform`
(rotación), `vrr` (`true` o `false` si Sway informa de la sincronización adaptable de
una pantalla encendida y `null` si no lo hace) y `modes`; `active` indica que la pantalla está
encendida en Sway y `power`, que además da imagen (una activa puede no darla:
apagada con `output … power off`, o porque la gráfica no admite su
configuración). De una apagada Sway no describe modo, escala, posición, tamaño
ni rotación (`""` o `null`). Las salidas que no son de escritorio (visores) se
omiten.

Además de `status` y `layout-next`, el CLI cambia las pantallas en vivo (el
panel usa `scale`, `mode`, `move`, `rotate`, `enable`, `disable`, `vrr`, `apply` para
deshacer y, si se cierra entretanto, `restore` para deshacer o `apply-save` para
deshacer y guardar):

| Orden | Efecto |
|---|---|
| `mode NOMBRE WxH@Hz` | Modo, entre los que anuncia la pantalla. |
| `scale NOMBRE N` | Escala de 0,5 a 4 con dos decimales como máximo. |
| `position NOMBRE X Y` | Posición absoluta de esa sola pantalla en el escritorio, con números enteros, sin tocar las demás. |
| `move NOMBRE X Y` | Lleva la pantalla a `X Y` y deja todas las encendidas sin huecos y empezando en `0 0`: la relación entre ellas solo se conserva si la posición pedida no deja huecos; si los deja, se cierran. La usa el lienzo del panel. |
| `transform NOMBRE VALOR` | `normal`, `90`, `180`, `270`, `flipped`, `flipped-90`, `flipped-180` o `flipped-270`. |
| `enable NOMBRE` / `disable NOMBRE` | Enciende o apaga la pantalla. Al encender, si Sway la pone donde ya hay otra, le busca sitio pegada a las demás y sin solapes; `enable` no cambia la posición de las demás ni cierra sus huecos. Una pantalla activa sin imagen cuenta como recién encendida (si ya duplicaba a otra, lo sigue haciendo). `disable` no apaga la última encendida: responde `display.error_last_output` y no cambia nada. |
| `vrr NOMBRE on\|off` | Sincronización adaptable, solo si `status` informa de ella para esa pantalla. Si la pantalla no la tiene, o al pedir `on` sigue sin activarla con todo lo demás (imagen, modo y las otras pantallas) como se pidió, responde `{"ok": true, "unsupported": true}` sin error y la deja como estaba. Una pantalla apagada responde `display.error_unknown_output` (no `unsupported`), y cualquier otro fallo, de otra pantalla o de otro campo, o una lectura que no sale, es un error normal (`display.error_not_applied`, etc.). El panel anota como no compatible solo el `unsupported` y vuelve a probar el monitor al reconectarlo o al reiniciar la shell. |
| `rotate NOMBRE GRADOS` | `0`, `90`, `180` o `270`, conservando el volteo que tenga. |
| `apply JSON` | Aplica una disposición completa. |
| `restore JSON` | Como `apply`, pero omite las pantallas ausentes o apagadas y aplica el resto. |
| `apply-save JSON` | Aplica como `restore` y, solo si se cumple, guarda como `save`. Si una pantalla presente ya no anuncia el modo pedido, aplica el resto, no guarda y responde `display.error_unreverted`. |
| `scenes` | Escenas guardadas: `{"ok": true, "scenes": [{"name", "missing", "lit"}], "monitors": [...]}`. `scenes` va por orden alfabético. `monitors` son las identidades (`name`, `make`, `model`, `serial`, saneadas igual que las de `status` y en el mismo orden) de las pantallas con las que se calculó la lista, y `null` sin Sway: el panel compara ese conjunto con el suyo para saber si lo leído vale para ahora. `missing` es verdadero si falta alguno de sus monitores encendidos y `null` si no se pudo consultar a Sway (la lista y el borrado siguen funcionando sin él). `lit` son los monitores (`name` con el conector de ahora, `make`, `model`, `serial`) que la escena deja encendidos, y también `null` sin Sway: el panel pregunta por uno de ellos y no recupera la escena sin esa lista; sin ella lo avisa bajo la fila (`display.scene_unknown_note`). |
| `scene-save NOMBRE [replace]` | Guarda la disposición actual (monitores encendidos y apagados, con modo, escala, giro, posición y sincronización adaptable) con ese nombre; si ya existía (se comprueba en el archivo, con el cerrojo de pantallas tomado) falla con `display.error_scene_exists` y no toca nada, salvo que se añada `replace`, que la sustituye. Como `save`, no guarda si una pantalla encendida no da imagen (`display.error_no_image`). |
| `scene-delete NOMBRE` | Borra la escena; si no existe, responde `display.error_scene_unknown`. |
| `scene-apply NOMBRE` | Aplica la escena con la misma validación, comprobación y vuelta atrás que `apply`, solo en las pantallas que difieren; un monitor encendido que no es de la escena se apaga (así no queda encima de otro); si ya está todo igual responde `{"ok": true, "unchanged": true}`. Si falta algún monitor encendido de la escena responde `display.error_scene_missing` sin ordenar nada. |
| `brightness` | Brillo de cada pantalla encendida: `{"ok": true, "brightness": [{"name", "kind", "state", "percent", "ref"}]}`. `kind` es `backlight` (portátil, `brightnessctl`) o `ddc` (externa, `ddcutil`); `state` es `ok`, `missing` (falta la herramienta), `denied` (el usuario no puede abrir los `/dev/i2c-*` de la tarjeta de vídeo, los únicos para los que `ddcutil` instala permiso —los de cualquier ancestro PCI de clase `0x03*`, como su regla `udev`—, o no puede abrir el bus concreto de ese monitor, comprobado tras `ddcutil detect`), `no_bus` (el equipo no tiene ningún `/dev/i2c-*`), `unsupported` (hay buses i2c pero ninguno de vídeo, el bus del monitor no es de vídeo, `ddcutil` no encuentra la pantalla, esta no da el brillo por DDC/CI —`getvcp 10` responde `Unsupported feature code`—, o es un panel interno sin retroiluminación propia o sin ninguna en `/sys/class/backlight`) o `error` (la herramienta falló o agotó su plazo: `ddcutil detect`, `ddcutil getvcp` o `brightnessctl`; un fallo pasajero de DDC/CI no es que el monitor carezca de control, y el panel lo dice con `display.brightness_read_error`); `percent` es `null` salvo en `ok`; `ref` es el dispositivo o el bus que luego recibe `brightness-set`. |
| `brightness-set backlight\|ddc REF PORCENTAJE` | Fija el brillo (1 a 100) con el `ref` leído por `brightness`, validado antes de lanzar el programa. En `ddc` exige además que el bus sea de la tarjeta de vídeo (la misma comprobación de sysfs que `brightness`) y lo rechaza con `display.error_brightness` si no lo es, para que un usuario con acceso a todos los `/dev/i2c-*` no haga escribir a `ddcutil` en un bus SMBus; relee el máximo de la pantalla y escribe la proporción (nunca 0: el mínimo es 1). Responde `{"ok": true, "percent": N}`. |

`mode`, `scale`, `position`, `move`, `rotate`, `enable`, `disable` y `vrr` admiten un último argumento opcional con el
monitor que se mostraba, tal como lo da `status`
(`{"make":"…","model":"…","serial":"…"}`, con los tres campos). El panel lo manda
siempre: si en el conector hay ya otro monitor, la orden responde
`display.error_unknown_output` y no cambia nada.

El brillo se consulta solo cuando el panel recibe las pantallas por primera
vez y cuando cambia el conjunto de pantallas encendidas, nunca al arrancar la
shell ni en cada evento de Sway. `brightnessctl` y `ddcutil` (paquetes de
Fedora; `ddcutil` es opcional en el instalador) se ejecutan sin shell, con
plazo y sin permisos de administrador: la shell no cambia grupos ni reglas
`udev`. Si el usuario no puede acceder a los `/dev/i2c-*` de la tarjeta de vídeo
o falta una herramienta, el control de brillo de esa pantalla se muestra
desactivado con la razón. Tras instalar `ddcutil` hay que reiniciar el equipo: su
`modules-load.d` (`i2c-dev`) y su regla `udev` de `uaccess` solo se aplican al
reiniciar. Cada panel interno (eDP, LVDS, DSI) usa la retroiluminación que el
núcleo cuelga de su conector (`/sys/class/backlight`); solo con un único panel
y ninguna retroiluminación ligada a un conector (a ninguno, ni siquiera al de
una pantalla apagada) vale la predeterminada de `brightnessctl`. Si alguna está
ligada a otro conector, o hay varios paneles, el que no tiene la suya queda sin
control (`unsupported`), nunca comparte la de otro. Si `/sys/class/backlight` está
vacío, los paneles internos quedan en `unsupported` sin ejecutar `brightnessctl`
(que sin dispositivo sale con error). Las lecturas y las escrituras no se
solapan en el mismo bus: una escritura pedida durante una lectura espera a que
acabe. Una escritura correcta no repite la lectura (la lectura incluye
`ddcutil detect`, que puede tardar hasta 20 s, y retrasaría los ajustes
seguidos): el panel muestra el porcentaje real que la propia escritura
devuelve. Solo se vuelve a leer si la escritura falla o si se pidió una lectura
mientras se escribía. Las escrituras del control son de una en una: si se mueve
mientras se escribe, solo se envía el último valor. La lectura se repite si
cambia el conjunto de pantallas encendidas o el monitor (fabricante, modelo o
serie) de un conector. Si la propia lectura falla (código de salida distinto de
0 o respuesta que no es JSON), el panel dice que no pudo leer el brillo
(`display.brightness_read_error`) en vez de afirmar que el monitor no tiene
control. Lo mismo ocurre monitor a monitor con el estado `error`: si
`ddcutil detect` falla o agota sus 20 s, o falla `ddcutil getvcp` (o
`brightnessctl`), ese monitor no sale como `unsupported`; solo sale así si
`getvcp 10` (sin `--brief`, que escribe `VCP 10 ERR` ante cualquier error)
responde `Unsupported feature code`, y cualquier otra respuesta que no sea una
lectura es `error`. `brightness-set` da por fallida toda escritura (`setvcp`)
que sale con error, diga lo que diga. El fallo de una
escritura sale solo bajo el monitor afectado, no bajo los demás.

Sway solo admite posiciones `X Y` absolutas, así que `move` y `rotate` las
calculan con el tamaño lógico de las pantallas encendidas y fijan la posición de
todas: sin huecos y empezando en `0 0` (Xwayland puede fallar con coordenadas
negativas, y un monitor llevado a la izquierda o encima de los demás las
produciría). `move` conserva la relación entre las pantallas, y solo desplaza
el conjunto, cuando la posición pedida no deja huecos; si los deja (por ejemplo,
`move DP-2 3000 0` con DP-1 en `0 0` y 1920 de ancho), los cierra y DP-2 queda en
`1920 0`. Si ya está todo donde se pide, no ordena nada y responde
`{"ok": true, "unchanged": true}`. Toda la disposición se aplica y se
comprueba como un solo cambio: si algo falla, vuelven todas las pantallas.

Cuando `scale`, `mode` o `rotate` cambian el tamaño lógico de una pantalla y hay
otra encendida, se fija también la posición de todas: cada vecina se vuelve a pegar
por el mismo lado a la que tocaba, las que se pisarían o quedarían sueltas van al
hueco libre más cercano y las superpuestas a propósito (las espejadas, por ejemplo)
siguen así. `rotate` lo hace aunque el tamaño no cambie, como a media vuelta, para
que ninguna quede unida solo por una esquina. `scale` y `mode` usan el tamaño que
Sway informa tras el cambio; si no se cumple la recolocación, se restaura todo.

Al recolocar, las pantallas que ya estaban superpuestas se mueven juntas y
conservan su desfase, aunque para ello el grupo no quede pegado por el mismo lado
que antes. Si con ese desfase una acabaría pisando a otra del grupo a la que no
pisaba, se coloca aparte.

`apply` recibe una lista JSON de objetos con `name` y al menos otro campo entre
`active`, `mode`, `scale` (número), `transform`, `vrr` (booleano), `x` e `y` (estos
dos, juntos); con `"active": false` no admite más campos y no se acepta si dejara
todas las pantallas apagadas. `scale` va de 0,5 a 4, con dos
decimales como máximo o como múltiplo de 1/120, que es a lo que la ajusta Sway y
lo que da `exact_scale`. Las pantallas que no figuran no reciben ninguna orden y
deben conservar el encendido, la imagen y el modo. Su posición puede cambiar:
Sway recoloca las que no tienen una fija al encender, apagar o escalar otra. Por
ejemplo:
`[{"name":"eDP-1","active":false},{"name":"DP-1","active":true,"scale":1.25,"x":0,"y":0}]`.

En `apply`, `restore` y `apply-save`, una entrada sin `x` e `y` (y sin `"active": false`) es
de una pantalla cuyo sitio se desconoce: si pisa a otra o no comparte borde con
ninguna, se lleva al hueco libre más cercano. Una entrada sin `transform` puede
seguir duplicando exactamente a otra, pero no empezar a hacerlo. Con varias
entradas sin posición, primero se quedan las que ya están bien y ninguna de las
demás ocupa su sitio. Si otras entradas piden posición, solo se
mueven las pantallas sin ella, y las demás quedan como estén, aunque alguna esté
suelta. Si ninguna la pide, las vecinas lo siguen siendo aunque cambie un tamaño y
después se unen todas entre sí: la que quedara suelta, o unida solo por una
esquina, se acerca hasta compartir borde, sin crear solapes (las que ya se
superponen siguen así), y se quitan los huecos. Cuando cambia la posición de unas
respecto a otras, se fija la posición de todas; si no, no se mueve ninguna.

El CLI valida cada argumento antes de usarlo: el nombre debe cumplir
`^[A-Za-z0-9._:-]{1,40}$` y existir en Sway; salvo `enable`, `disable` o una
entrada con `active`, la pantalla debe estar encendida. No se admiten campos
desconocidos ni repetidos, y una sola entrada no válida impide todo el cambio.

`restore` y `apply-save` validan igual la lista, pero no la rechazan porque las
pantallas hayan cambiado desde que se calculó: con los cambios ya en cola, leen las
que hay y omiten la que no está, la apagada cuya entrada no lleva `active` y, de la
que ya no anuncia el modo pedido, solo el modo. En ese último caso, si la pantalla no
está ya en ese modo, `apply-save` no guarda.

Nunca se apaga la última pantalla con imagen: se rechaza antes de tocar nada y,
justo antes de cada apagado, se comprueba que dé imagen otra que no se vaya a
apagar. Una activa apagada con `output … power off` no cuenta. Si hay que
encender la sustituta, ninguna se apaga hasta que las pedidas estén encendidas.
Los cambios de pantallas se hacen de uno en uno. Sway responde antes de
aplicarlos, así que el CLI espera 0,1 s y relee `get_outputs` (hasta cinco
veces, separadas 0,2 s) para comprobar que los ha aplicado y que dan imagen las
pantallas que se encienden y las que ya la daban y no se apagan, aunque no
figuren en la petición. Estas últimas deben además conservar su modo, salvo que
se pida otro: si la gráfica no admite la combinación, Sway responde bien pero
puede dejar una sin imagen o cambiarle el modo. Cualquier cambio de modo no
pedido cuenta, también si Sway lo sube al liberarse recursos gráficos. `enable`
(o `"active": true`) sobre una activa sin imagen vuelve a enviar `enable`; si
sigue sin ella, por ejemplo tras un `power off`, es un fallo. Si un comando
falla o el resultado no coincide, restaura los ajustes de las pantallas tocadas
(un modo personalizado, con `--custom`) y la posición de las que estaban
encendidas. Si tampoco puede comprobar la restauración, incluidos la imagen y el
modo de las que daban imagen, devuelve `display.error_restore`.

El panel no ofrece cambiar de modo si la pantalla usa uno que no anuncia, porque
no podría restaurarlo.

Un cambio de escala, modo, posición o giro pide confirmación durante 15 s. Si se
cancela, se agota el plazo o se cierra el panel antes, vuelve lo anterior: las
posiciones y giros de todas las pantallas encendidas y la escala o el modo
cambiados. Al confirmarlo, el panel guarda la disposición con `save` y muestra
sus avisos. Al cerrarse, repone con `restore` o `apply-save`: aunque no haya
llegado a releer que una pantalla se ha desconectado o apagado, el resto vuelve a
lo anterior.

Mientras un cambio siga sin deshacerse porque la restauración ha fallado, el panel
no ofrece cambios nuevos: avisa y solo ofrece «Reintentar deshacer el cambio».
Cerrar el panel también lo reintenta. Un cambio que falla y que la CLI ya ha
repuesto no se vuelve a deshacer.

Si no se pueden releer las pantallas después de una orden, el panel lo avisa y
ofrece «Volver a leer las pantallas»; hasta que una lectura salga bien no admite
cambios, no guarda y no olvida lo que tenía confirmado.

Si una pantalla se desconecta antes de deshacer su cambio, el panel recuerda lo
que tenía y lo repone cuando vuelve a su conector. Si entretanto se confirma otro
cambio, ya no repone su posición, porque manda la disposición nueva; lo demás lo
repone antes de guardar, aunque ya coincida, para que la CLI le busque sitio como
se ha descrito arriba, y si eso falla no guarda (`display.error_unreverted`):
el guardado queda esperando y se hace cuando la reposición sale bien o ya no
queda nada sin deshacer; otra orden entretanto, como cambiar la distribución del
teclado, no lo olvida. Si mientras se repone una pantalla vuelve otra con algo
debido, esa también se repone antes de guardar. Si vuelve una pantalla mientras otra retiene el guardado
porque ya no anuncia su modo, se repone enseguida, sin esperar a que la otra lo
suelte. Si el panel se cierra entretanto, repone y guarda con
`apply-save`, que no guarda si la reposición falla o si una pantalla presente ya no
anuncia el modo que hay que reponer; una pantalla que ya no está no cuenta como
fallo: se guarda el resto y `outputs.conf` conserva su línea anterior.
Lo pendiente se pierde si el panel se cierra con la pantalla todavía desconectada.

Lo pendiente es de un monitor (marca, modelo y número de serie) en un conector:
solo se repone si ese monitor está en ese mismo conector. Si aparece en otro no se
le repone nada, y lo pendiente sigue esperando en el anterior. Si en ese conector
aparece otro monitor, al nuevo no se le repone nada y lo pendiente espera a que
vuelva el suyo. Dos monitores que anuncien esos tres datos iguales no se
distinguen.

Esos tres datos viajan con cada cambio y con la orden de reponer, y la CLI los
compara con lo que hay en el conector, por si el panel no llegó a releerlo:
`mode`, `scale`, `position`, `move` y `rotate` no cambian nada, `restore` y `apply-save`
omiten esa pantalla y reponen el resto, y `apply` rechaza la orden entera. Al
guardar, la línea del monitor anterior se conserva si estaba guardada por marca,
modelo y número de serie; la guardada por conector pasa a describir el monitor que
lo ocupa.

Si durante la confirmación aparece otro monitor en el conector de la pantalla por
la que se pregunta, la pregunta se cierra sin guardar: al monitor nuevo no se le
repone nada, las demás pantallas vuelven a las posiciones y giros anteriores, y lo
de la pantalla sustituida se repone cuando está en su conector. Si la orden del
cambio aún se está ejecutando, la pregunta no llega a salir y eso se hace cuando
termina, aunque para entonces el monitor anterior ya haya vuelto.

Si una pantalla vuelve sin anunciar el modo que hay que reponer, el panel repone lo
demás, avisa y no guarda: su modo actual nadie lo ha confirmado. Se guarda cuando se
cambia algo en esa pantalla y se conserva, cuando vuelve a anunciar el modo anterior y
se repone, o cuando se desconecta. Cerrar el panel antes deja la disposición sin
guardar. Mientras tanto, la pregunta de un cambio en otra pantalla no ofrece guardar:
dice que aún no se guardará.

Al cerrarse la pregunta, el teclado vuelve al control que la abrió, y si la
pantalla que tenía el teclado se desconecta, pasa a la primera que quede. Pedir
el lado que la pantalla ya ocupa no pregunta nada. El panel tampoco ofrece
cambiar la escala si la actual está fuera de 0,5 a 4.

Esos cambios son en vivo: se pierden al recargar la configuración de Sway o al
cerrar la sesión si no se guardan con `save`. Si `swaymsg` falta, falla o
devuelve algo que no es JSON, el CLI imprime
`{"ok": false, "error": "display.error_*"}` y sale con código distinto de cero;
el panel muestra el texto traducido de esa clave. No usa red ni registra nada, y
solo `save` y `apply-save` (outputs.conf) y `scene-save` y `scene-delete` (el archivo de
escenas) escriben un archivo.

#### Escenas

`scene-save` guarda en `${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/display-scenes.json`
(permisos `0600`, escritura atómica, como máximo 16 escenas y 64 KiB) la disposición
de todas las pantallas. Cada monitor se identifica por marca, modelo y serie, y por
el nombre del conector solo si la serie no sirve (como en `outputs.conf`), de modo
que la escena sigue valiendo si el monitor cambia de puerto. El nombre tiene de 1 a
40 caracteres, empieza por letra o dígito y solo admite letras (categorías Unicode L),
dígitos decimales (Nd, no «½», «①» ni «²»), espacios y `. ( ) + -`, más las marcas
combinantes (categoría M) que van detrás de una letra o un dígito («हिन्दी»; nunca al
principio ni tras un espacio o un signo) y los unidores de ancho cero U+200C y U+200D
solo entre dos letras o dígitos (con sus marcas: «می‌خواهم», «क्‍ष»), nunca al principio, al
final ni dobles; las letras y marcas sin glifo (los rellenos Hangul U+115F, U+1160, U+3164 y
U+FFA0, U+034F, los selectores de variación, el relleno khitan U+16FE4…) no cuentan, así que un nombre
siempre tiene una letra o un dígito visible: nunca es una ruta ni lleva «_». Como mucho van 4 marcas
combinantes seguidas por letra o dígito (caben el vietnamita, el tailandés, el hebreo con puntos o el
hindi; el texto «zalgo» no), las que envuelven (categoría Me) cuentan igual, y el único espacio es el
ASCII, suelto: ni dos seguidos ni al final, y los signos son solo `. ( ) + -` ASCII (no los
de ancho completo ni otras rayas). Se normaliza a NFC antes de validarlo y compararlo, de
modo que «Café» escrito con la «é» compuesta (é) o con la tilde combinante (e + ◌́) es la misma escena (un archivo con
un nombre sin normalizar se rechaza). El archivo se lee de forma estricta: si no es válido
(JSON mal formado, claves repetidas, valores fuera de rango, una pantalla sin `active`
booleano, una escena sin ninguna pantalla encendida, un enlace simbólico), todas las órdenes responden
`display.error_scenes_file` y no lo tocan. Un modo que la pantalla no anuncia no
se guarda. Al desinstalar no se toca: el desinstalador no conoce `display-scenes.json`
(solo retira lo que instaló: bloques, enlaces, unidades, el tema de Foot y el
controlador de programas de Windows), así que las escenas se conservan, igual que `outputs.conf`.

`scene-apply` reconoce los monitores de la escena aunque cambien de conector. Si
la clave guardada ya no aparece (pasa al conectar o desconectar un gemelo idéntico, con la
misma marca, modelo y serie, que cambia la clave de ambos), reconoce el monitor por su mismo
conector o por su marca, modelo y serie si solo hay un candidato; entre candidatos ambiguos
no elige ni asigna un monitor a dos entradas, y lo da por ausente. Si
falta alguno que estaba encendido, no ordena nada; uno apagado en la escena que no
está conectado no cuenta. Si todos están, aplica como `apply` solo en las pantallas
que difieren y apaga los monitores encendidos que no son de la escena (si ya está todo
como la escena, responde `unchanged` sin ordenar nada),
de modo que se comprueba que quede alguna pantalla encendida y con imagen y, si algo
falla, se repone lo anterior. El panel tiene al final una sección
«Escenas», plegada al abrir: al desplegarla lista las escenas y deja guardar la actual
con un nombre, recuperar una (con la misma pregunta con cuenta atrás de 15 s y vuelta
atrás que el resto de cambios de disposición, y con el guardado de `outputs.conf` si se
conserva) y borrarla. El botón de recuperar sale desactivado cuando falta un monitor de la escena
(aviso `display.scene_missing_note` bajo la fila) y cuando no se pudieron leer las
pantallas (si el CLI sí las leyó y vio que faltaba un monitor, el aviso de monitor
ausente; si no, `display.scene_unknown_note`). El verbo `scenes` devuelve, junto a la
lista, los monitores con los que la calculó (`monitors`: conector, marca, modelo y serie,
saneados igual que los de `status`, o `null` si no pudo leer las pantallas). Mientras esos
monitores no son los que tiene el panel, el botón espera desactivado, conservando el
teclado y sin mostrar aviso, y el panel vuelve a leer las escenas cuando recibe las
pantallas. La pregunta de la cuenta atrás va por un monitor que la
escena deja encendido, no por uno que apague. El campo del nombre no limita la longitud: el CLI
cuenta los 40 caracteres (puntos de código tras NFC) y su error se muestra. Borrar pide confirmación («¿Borrar la escena…?»)
y guardar con un nombre que ya existe pregunta antes de sustituirla: no lo decide la
lista del panel, que puede estar desfasada, sino el CLI, que responde
`display.error_scene_exists` si el nombre existe en el archivo; el panel pregunta al
recibir ese error (y relee la lista) y, si el usuario confirma, repite con `replace`. Si
mientras se guarda se escribe otro nombre, el campo no se vacía ni se pregunta por el
anterior. Solo las lee al
desplegar la sección, cada vez que cambia lo leído de las pantallas con ella desplegada
y tras guardar o borrar: al abrir el panel no lanza ninguna orden más. Si la lectura
falla se muestra el error (no «No hay escenas guardadas»): el del CLI si trae clave, y
`display.error_scenes_read` si su salida no se interpreta. «No hay escenas guardadas» solo
sale tras una lectura terminada, no mientras corre la primera; igual que «No se encontraron
pantallas» solo sale tras una lectura buena de las pantallas. La lista
solo se rehace si ha cambiado, para que los botones no pierdan el foco del teclado, y
si se rehace con la pregunta de borrar abierta, el teclado vuelve a su «Cancelar».

#### Guardar la disposición

`display_cli.py save` (lo que ejecuta el panel al confirmar) escribe el estado
actual de las pantallas conectadas en
`${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/outputs.conf`, dentro de su bloque
`# BEGIN swayshell outputs` … `# END swayshell outputs`:

```
# BEGIN swayshell outputs
output "Marca Modelo 1234" enable mode 1920x1080@60Hz scale 1 transform normal position 0 0
output "HDMI-A-1" disable
exec_always --no-startup-id ~/.local/bin/swayshellctl display-rescue
# END swayshell outputs
```

Cada pantalla se identifica por «marca modelo serie», así que su ajuste la sigue
a cualquier conector. Se usa el nombre del conector si falta la serie, si la
comparten dos pantallas conectadas o si el texto no puede escribirse tal cual en
la configuración (o pasa de los 127 bytes que Sway compara). Si Sway informa de la
sincronización adaptable de una pantalla encendida, su línea lleva además
`adaptive_sync on` o `adaptive_sync off`; si no lo informa, no se escribe. Las líneas de
pantallas que no están conectadas se conservan
(hasta 32; si sobran, se descartan primero las guardadas por conector y después
las más antiguas), igual que todo lo escrito fuera del bloque; dentro de él no
añadas nada, porque se reescribe. Nunca se escriben líneas `bg`: el fondo sigue
en la configuración de Sway.

No se guarda nada si alguna pantalla encendida no da imagen o si no hay ninguna.
`outputs.conf` no se comprueba suelto, porque puede usar variables definidas en
la configuración que lo incluye. Antes de escribir, `sway --validate` comprueba
una copia de esa configuración que incluye una copia del contenido nuevo: si no
pasa o no se puede comprobar, `outputs.conf` no se toca. Esto requiere que el
`include` con su ruta completa esté escrito en el archivo que lee la recarga; si
llega a través de otro archivo o de un patrón, solo hay la comprobación
posterior. El archivo se escribe de forma atómica, con el mismo cerrojo que los
demás cambios de la configuración de Sway, y se comprueba la configuración ya con
él en su sitio; si esta comprobación no pasa, vuelve el contenido anterior. Un
corte de luz o un `SIGKILL` durante ella deja escrito un archivo que solo ha
pasado la comprobación de las copias, si la hubo. No se recarga Sway: lo guardado
es lo que ya se ve. Si Sway no puede arrancar para comprobarlo, se guarda y se
avisa (`display.warn_unchecked`). Tampoco se guarda si con las líneas nuevas el
archivo pasara de 64 KiB (`display.error_outputs_file`).

Al arrancar, Sway da preferencia a una línea `output` con «marca modelo serie»
sobre la del nombre del conector, pero al recargar con la pantalla conectada una
línea posterior por conector sustituye a la anterior. Por eso el bloque lleva
primero las líneas por conector. Si tu configuración tiene líneas `output`
propias que sitúan, ajustan, encienden o apagan pantallas, `save` guarda
igualmente y avisa
(`display.warn_user_outputs`): revísalas, porque pueden cambiar el resultado al
recargar. No cuentan las que no cambian posición, modo, escala, giro ni
encendido (fondo, energía, `adaptive_sync`, `allow_tearing`, `hdr`,
`max_render_time`…).

Para buscarlas se siguen los `include` y las variables definidas con `set`, pero
no se ejecuta ningún comando: lo que solo llega por un `include` dinámico
(`$(…)`), o por un archivo que no se puede leer, queda sin revisar. De cada línea
o variable, ya con las variables sustituidas, se revisan hasta 8 KiB; lo que
pasa de ahí tampoco se revisa. Se revisa hasta 1 MiB de configuración y 64
archivos, contando el principal: los incluidos que no caben quedan sin revisar
y, si el archivo principal pasa de 1 MiB, no se guarda nada
(`display.error_config_too_large`). Los avisos llegan juntos en la lista
`warnings` de la respuesta.

Con una pantalla guardada como apagada, el bloque lleva además
`swayshellctl display-rescue`: al cargar la configuración, si todas las
pantallas conectadas han quedado apagadas (por ejemplo, el portátil sin su
monitor externo), las enciende. Solo actúa al cargar o recargar la
configuración: si desconectas la única pantalla encendida con la sesión abierta,
recarga Sway para recuperar la otra.

El instalador incluye `outputs.conf` en el bloque gestionado, después de
`keybindings.conf`, y lo crea vacío si falta; en una instalación anterior basta
con volver a ejecutarlo (mientras tanto `save` responde
`display.error_not_included`). Al desinstalar se retira la inclusión y se
conserva el archivo.

### VPN WireGuard (opcional)

Activa **VPN** en **Módulos** para mostrar el candado en la barra. El
candado cerrado indica que al menos un túnel WireGuard está activo en
NetworkManager y ha recibido tráfico. Si la interfaz está levantada pero
todavía no ha llegado nada del otro extremo, la barra muestra un tercer
estado, **VPN conectando / sin respuesta**, con otro icono y el color de
aviso. Un perfil sin `PersistentKeepalive` puede seguir así hasta que algo
envíe datos por el túnel.

El estado se consulta al abrir el panel, al pulsar **Actualizar** y
después de una acción en el panel. Mientras un túnel activo siga sin
respuesta, se vuelve a comprobar de forma acotada: cinco veces cada 2 s y
tres más cada 15 s. Esa serie termina aunque cierres el panel y después se
detiene, hasta que lo abras de nuevo, pulses **Actualizar** o hagas otra
acción en él. Al arrancar no se programa ninguna comprobación. Una vez
detenida la serie, el candado conserva el último estado consultado.

Los interruptores conectan y desconectan los perfiles de NetworkManager y
guardan la elección en su autoconexión: al iniciar, cada túnel cuyo
interruptor hayas usado queda como lo dejaste. Los perfiles creados con
otras herramientas o importados antes conservan su autoconexión hasta que
uses su interruptor. Un perfil que importes ahora queda desconectado hasta
que lo enciendas; si no se puede desconectar, el panel lo avisa. Si no se
puede guardar la elección, intenta desconectarlo igualmente y avisa de que
al iniciar puede no quedar así.
Si NetworkManager tarda más de 18 segundos en importar, el panel informa del
fallo aunque el perfil puede haber quedado añadido, con la autoconexión
activada: si aparece en la lista, apaga su interruptor (si ya está apagado,
enciéndelo y apágalo) para guardar que quede desconectado.

Para importar uno, pulsa **Importar .conf**, introduce su ruta absoluta o
usa **Elegir archivo…** para buscarlo en el selector del sistema, que solo
rellena la ruta, y confirma con **Importar .conf**. Usa un archivo regular
de menos de 64 KiB, sin enlaces simbólicos, con un nombre de interfaz
válido como `wg0.conf`. swayshell entrega el archivo a NetworkManager, que
gestiona las claves.

**Eliminar** borra un perfil desconectado de NetworkManager tras confirmarlo;
no se puede deshacer. Desconecta el túnel antes: los perfiles activos o con
nombre duplicado no muestran el botón. La confirmación se descarta si el
estado de los túneles se actualiza mientras está abierta. Si NetworkManager
tarda o informa de un fallo pero el perfil ya no existe, se da por eliminado.

Si faltan dependencias, **Instalar soporte WireGuard** abre una terminal
flotante en las distribuciones compatibles. La terminal muestra el
comando de los repositorios oficiales y pide confirmación antes de
ejecutarlo.

### Máquina virtual de Windows

No es un módulo: son filas de Inicio para una herramienta bajo demanda, para
programas de Windows que no funcionan con Wine. **Instalar → Herramientas →
Windows** la crea con Podman sin root y FreeRDP; después la misma fila la abre,
el submenú ofrece detenerla y repararla y **Eliminar → Herramientas** la quita.
El disco y la contraseña solo se borran con una segunda confirmación. Requiere
x86_64 y `/dev/kvm`; la licencia de Windows corre por tu cuenta. Detalles y
límites en [STARTMENU.md](STARTMENU.md#máquina-virtual-de-windows).

### Ajustes rápidos (opcional)

Activa `quicksettings` con `bin/swayshellctl enable quicksettings`. El icono
abre un panel anclado a la barra con Wi-Fi, Bluetooth, luz nocturna, controles
de audio (volumen y silencio de salida y entrada, dispositivos de salida y
micrófonos con sus puertos físicos, **Otras salidas** y **Otras entradas** para
las que requieren cambiar el perfil de la tarjeta, y fuentes de audio por
aplicación hasta 150 %), brillo y batería.
`python3-gobject-base` es opcional: solo lo usan la búsqueda y el emparejamiento
Bluetooth, y sin él el resto del panel funciona igual.
Los controles aparecen según las herramientas y el hardware disponibles. El
icono se oculta si faltan todos los controles. La luz nocturna requiere una
salida con control gamma Wayland. El panel funciona aunque los módulos
individuales estén desactivados. Debajo de los interruptores lista las redes Wi-Fi
(hasta ocho) y los dispositivos Bluetooth emparejados (cada lista se ve entera y
solo se desplaza el panel; Intro o un clic conecta un perfil guardado, abre el
formulario de una red nueva compatible o (des)conecta el dispositivo, y la fila
enfocada se resalta). Cada lista aparece mientras el módulo suelto (`network` o `bluetooth`)
está apagado, con cualquier tema incluido el clásico, y no se muestra con ese
módulo visible en la barra para no duplicarlo. Con Eleven y CrystalShell, la barra
oculta los botones sueltos de red, Bluetooth, audio y batería que este ya muestra. Con
esos dos temas (Eleven y CrystalShell), siempre que `network` no tenga botón en
la barra de esa pantalla y este botón (`quicksettings`) esté en ella, la lista
Wi-Fi aparece también con `network` activo y el panel enlaza el de `network`; con
esos mismos temas y `battery` en esa situación, enlaza el de `battery`
([Sin iconos repetidos](TEMAS.md#sin-iconos-repetidos)). El panel solo pide
los dispositivos Bluetooth cuando esa lista puede mostrarse. Las acciones de sesión
están en la categoría Sistema del menú de inicio. Con los temas Eleven y
CrystalShell, el panel usa mosaicos (tres columnas en Eleven y dos en CrystalShell) y el botón muestra el
estado de red, Bluetooth, volumen y batería; ver
[Ajustes rápidos en Eleven](TEMAS.md#ajustes-rápidos) y el
[tema CrystalShell](TEMAS.md#tema-crystalshell).

### Bandeja del sistema (opcional, `tray`)

Actívala con `swayshellctl enable tray`; también la activa la
[Disposición Eleven](TEMAS.md#disposición-eleven). La barra muestra un cheurón
**Mostrar iconos ocultos** solo cuando alguna aplicación publica un icono en la
bandeja (protocolo StatusNotifierItem) o hay módulos guardados en la flecha, y
lo marca en color de aviso si una aplicación pide atención. El cheurón abre una
rejilla con los iconos y, debajo, esos módulos.

- **Clic izquierdo** activa la aplicación y cierra el panel. Si el icono solo
  ofrece menú, lo abre.
- **Clic central** ejecuta la acción secundaria de la aplicación.
- **Clic derecho** abre el menú de la aplicación dentro del mismo panel. Los
  submenús sustituyen la vista y **Volver** regresa al nivel anterior.

Con el teclado: **Tab** y las **flechas** recorren iconos y entradas, **Intro**
o **Espacio** los accionan, **Menú** o **Mayús+F10** abren el menú del icono,
**Retroceso** vuelve atrás y **Escape** cierra el panel.

Límites: la rueda sobre un icono no hace nada, los iconos no se pueden fijar en
la barra y el clic derecho no tiene efecto en las aplicaciones que no publican
su menú por `dbusmenu`. Mientras el módulo está desactivado, swayshell no
registra la bandeja.

#### Módulos en la flecha

Cualquier módulo de la barra (salvo la propia bandeja) puede guardarse en la
flecha cuando la barra se queda corta, y volver a su sitio al sacarlo:

```sh
swayshellctl overflow add cpu     # activa tray si estaba desactivado
swayshellctl overflow remove cpu  # vuelve a su posición en la barra
swayshellctl overflow list
```

También desde el editor de la barra del menú Inicio: elige un módulo y pulsa
**Mover a la flecha** o **Sacar de la flecha**; su ficha indica que está en la
flecha.

Dentro del panel el módulo conserva su icono, su estado y su clic; si tiene
panel propio, se abre bajo el cheurón, igual que con un atajo que abra ese
módulo. **Tab** y las **flechas** siguen desde los iconos hasta los módulos, e
**Intro** los acciona. La lista se guarda en `bar.overflow` de `config.json`, y
cada módulo mantiene su posición en `layout`. Si desactivas `tray`, los módulos
guardados vuelven a verse en la barra sin borrar la lista. Los que no tienen
posición explícita quedan antes del cheurón, que cierra su sección seguido solo
de los ajustes rápidos.

### Acerca de y atajos

`about` ya no es un módulo de la barra (está retirado y no se puede activar).
Su panel se abre desde **Inicio → Sistema → Atajos** y desde **Acerca de este
equipo** en el menú del sistema de CrystalShell.

- **Información del sistema** muestra sistema operativo, kernel, host, tiempo
  encendido, CPU, GPU, memoria, disco raíz, resolución, intérprete de comandos,
  compositor y paquetes instalados cuando se detectan. Las secciones se pueden
  recorrer con la rueda o las flechas y muestran barras de uso de CPU, memoria
  y disco. Con `fastfetch` instalado, el panel también lo puede abrir en un
  terminal flotante (`app_id` `swayshell-system-information`).
- **Atajos**, también disponible desde **Inicio → Sistema**, permite editar
  un atajo por fila. Elige los modificadores y pulsa una tecla, o escribe la
  combinación, por ejemplo `Super+Shift+T`. Confirma con Intro o con el botón.
  Si la combinación ya existe en el mismo modo, el editor pide confirmación.
  **Restaurar valor predeterminado** recupera la combinación de la configuración
  base de Sway. Esc cancela la edición.
- **Abrir menú de inicio** agrupa Super izquierda y derecha en **Super (sola)**.
  Pulsa y suelta cualquiera de las dos teclas. Al editar la fila, la nueva
  combinación sustituye ambas y ejecuta la acción al soltarla. Al restaurarla
  se recuperan las dos teclas Super.
- El instalador propone **Super+E** para Archivos y **Ctrl+Mayús+Esc** para el
  administrador de tareas. Ambos aparecen en el editor cuando están activos.
  Las acciones conocidas muestran su nombre traducido. Los demás atajos
  muestran su comando original como texto secundario.
- La lista parte de la configuración activa de Sway. Lee los `include` de
  archivos regulares, patrones glob y variables sencillas, de forma recursiva
  y en orden. Las inclusiones dinámicas con sustitución de comandos quedan
  fuera del editor. Los `bindcode` se muestran en modo de solo lectura.
- Sway puede consumir una tecla que tenga un atajo sin modificadores y
  ejecutar su acción antes de entregarla al panel. Intro y Esc se reservan
  para el editor. La entrada admite teclas sueltas que se puedan convertir a
  un símbolo de Sway, como letras, números y teclas de función.

El instalador añade la inclusión de
`${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/keybindings.conf` al final del
archivo principal de Sway, dentro del bloque gestionado, y crea el archivo
vacío si falta. Conserva los bindings del usuario antes de ese bloque, incluidos
los de otros archivos. Vuelve a ejecutar el instalador si has colocado bindings
después del bloque. Al desinstalar se retira la inclusión y se conserva el
archivo con las reasignaciones. El editor comprueba primero las reglas nuevas en
copias temporales con `sway --validate`, así que un texto rechazado no llega a
escribirse. Después escribe el archivo, vuelve a comprobar la configuración y
solo entonces ejecuta `swaymsg reload`, que responde éxito aunque el archivo
tenga errores. Si la comprobación encuentra errores (también en archivos
incluidos), falta `sway`, no termina a tiempo o falla la recarga, restaura el
archivo anterior y muestra el motivo. La comprobación usa el backend `headless`
y el renderizador `pixman`, sin acceder a la GPU ni a la sesión. Si aun así Sway
no puede arrancar, no culpa a la configuración: la aplica sin validar y avisa.
Guardar, comprobar, restaurar y recargar lo hace un proceso aparte
(`shell/core/save_keybindings.py`), que recibe el texto por su entrada estándar:
cerrar el panel no lo detiene, y en ese caso los avisos y los fallos llegan como
notificación del escritorio (si está instalado `notify-send`); un guardado
correcto no notifica nada. Si la sesión termina durante la comprobación restaura
el archivo anterior. Si el archivo cambió desde que se leyó o durante la
comprobación, no lo pisa y lo avisa.

Un solo proceso escribe y recarga la configuración de Sway cada vez: el editor de
atajos, el de fondos y el botón de recarga de Ajustes esperan hasta 10 segundos a
que termine el anterior y, si no, no guardan ni recargan nada. Se comprueban los
archivos que leería la recarga: con `sway -c`, el archivo indicado; si no, el
primero de las rutas habituales. Además, el editor de fondos, el apagado de
pantalla y el instalador comprueban el archivo de Sway que escriben, aunque la
recarga no lo lea: con `sway -c otro`, un error en ese archivo también la
detiene.

Ante `SIGTERM`, `SIGHUP` o `SIGINT` entre una escritura y su comprobación se
restauran los archivos anteriores; si llega cuando ya están comprobados, se
atiende al terminar la operación. `SIGKILL` o un corte de luz no se pueden
atender: en ese intervalo puede quedar el archivo nuevo sin comprobar y algún
temporal `.swayshell-*` junto a él, que se puede borrar. Si ocurre, ejecuta
`sway --validate`. La configuración principal de Sway y la de bloqueo tienen
copias (`*.swayshell.bak` y `*.swayshell-wallpaper.bak`); `keybindings.conf` y
`outputs.conf` no tienen copia, así que hay que corregir o borrar en ellos las
líneas que se señalen.

### Audio y red (opcionales)

`audio` y `network` vienen activados en `config.default.json` y ocupan la
sección derecha de una instalación nueva. Se quitan y se vuelven a poner así:

```sh
bin/swayshellctl disable audio network
bin/swayshellctl enable audio network
```

Ambos usan el mismo contrato `BarModule`/`PanelHost` que `clock`: clic en el
widget abre el desplegable anclado a ese icono, sin lanzar otra aplicación.
Los servicios viven una sola vez en el Scope raíz y se comparten entre las
pantallas y el panel; no se crean procesos por widget. Se detienen o descargan
al desactivar el módulo.

`audio` usa `Quickshell.Services.Pipewire` mediante `qs.core/AudioService.qml`,
con las APIs de Quickshell **0.2.1** (`preferredDefaultAudioSink`,
`preferredDefaultAudioSource`, `PwNodeType.AudioOutStream` y `PwObjectTracker`).
Sigue el sink y el source predeterminados durante cambios de dispositivo y
enlaza los dispositivos de audio y flujos de reproducción activos. El panel se
organiza en tres secciones: **Salida** (volumen de 0 a 100 %, silencio y lista
de dispositivos de salida para elegir el predeterminado), **Entrada** (volumen
de entrada de 0 a 100 %, silencio y lista de micrófonos para elegir el
predeterminado) y **Fuentes** (una fila por flujo de aplicación con su nombre,
icono de tema con respaldo genérico, silencio y volumen propio hasta 150 %).
En la barra el widget muestra solo el icono, sin texto; la rueda cambia la
salida en pasos de 5 puntos, con máximo 100 %, y el clic central alterna el
silencio. El icono se ve siempre, con cualquier tema: sin salida de audio
(ninguna, o solo el dispositivo ficticio `auto_null` que PipeWire pone cuando no
hay otro) muestra el de salida ausente (la X) y «Sin dispositivo»; el
micrófono ficticio se trata igual. Ese dispositivo no aparece en las listas de
salidas y entradas de ningún panel, y el clic central y la rueda no actúan sobre él.

El panel de audio y el de ajustes rápidos también permiten elegir el puerto
físico. Bajo cada dispositivo con varios puertos (por ejemplo, altavoz y
auriculares) aparece una fila por puerto; en **Otras salidas** y **Otras
entradas** figuran los puertos que requieren cambiar el perfil de la tarjeta
(HDMI, por ejemplo), y al elegirlos se cambia el perfil y se usa el nuevo
dispositivo; el perfil se decide al ejecutar la petición, y si para entonces el
puerto ya tiene dispositivo, se usa sin cambiarlo. Si el perfil activo ya
incluye el puerto pero su dispositivo aún no está, se conserva el perfil y se
espera al dispositivo; cuando aparece y se usa, antes de la lista final se espera
también a las salidas y entradas de ese perfil, en ambas direcciones, aunque no
se haya pedido cambiarlo. Al cambiarlo se prefiere el perfil que mantiene los
puertos enchufados de la otra dirección (al elegir una salida, los micrófonos).
Si el perfil activo tiene esa otra dirección pero sin nada enchufado, o si
ningún perfil candidato puede conservar ninguno de los puertos enchufados, se
prefiere uno que aporte algún puerto enchufado; si ningún perfil aporta un
puerto enchufado, se prefiere conservar la otra dirección. Si el perfil activo
no la tiene, se prefiere uno sin nada enchufado en ella. Los puertos de un
dispositivo sin nada enchufado se marcan como no conectados. En **Otras
salidas** y **Otras entradas** no aparecen los puertos sin nada enchufado ni los
que solo tienen perfiles no disponibles. Si un cambio de perfil ha retirado el
dispositivo de un puerto que ya se había elegido en la lista, se vuelve al
perfil que lo tiene aunque el puerto figure sin enchufar, y un perfil no
disponible solo se usa cuando no queda otro. La dirección de un puerto sale de su
nombre (`virtual-surround-7.1` es una salida); si el nombre no la indica, es la
única que ofrecen todos sus perfiles y, si ofrecen ambas, se admite en las dos
mientras ningún dispositivo lo tenga: en cuanto uno lo tiene, su dirección es la
de ese dispositivo y no se ofrece en la contraria. Si se cambia el perfil y el
puerto no llega a usarse, tenga o no dirección conocida (el dispositivo no
aparece, aparece en la otra dirección, el cambio sigue fallando o `pactl` falla
después), se vuelve al perfil anterior y se avisa del fallo, salvo que la
tarjeta haya desaparecido. Si el perfil activo que declaraba la tarjeta no era
ninguno de los suyos, no hay perfil anterior al que volver y solo se avisa.
Un fallo puntual de `pactl` (se niega, no responde a
tiempo o devuelve algo ilegible) no descarta una petición que lleva tarjeta: se
sigue con ella y se vuelve a intentar. El cambio de perfil se reintenta también
si `pactl` no se puede ejecutar. Cada espera hace como máximo 15 intentos, y
todas las de una petición comparten un plazo de 15 segundos, contado desde que
empieza: pasado ese plazo no empieza ningún intento ni ningún cambio de puerto
o de predeterminado. La vuelta al perfil
anterior queda fuera del plazo, porque empieza cuando la espera se rinde, y se
intenta como máximo 3 veces.
Tras pedir un cambio de perfil, antes de la lista final se espera, dentro del
mismo plazo, a que la tarjeta declare activo el perfil que quedó puesto (el
nuevo, o el anterior si se restauró) y tenga las salidas y entradas de ese
perfil, porque se crean una a una; los dispositivos que el perfil anterior aún
no ha retirado no cuentan. También se espera si la restauración falla o no hay
perfil anterior. Si no consta cuál quedó puesto, se espera al perfil que declare
la tarjeta: `pactl` rechazó el cambio o no respondió a tiempo (y pudo
aplicarlo) sin que después aceptara una restauración, también porque la rechazó
o no había perfil anterior; o no respondió a tiempo a la restauración y pudo
aplicarla. A las salidas y entradas de ambas direcciones se espera
también cuando se usa el puerto sin haber pedido un cambio de perfil, porque su
dispositivo aún no estaba. La lista final se lee al menos una vez y se
reintenta mientras falle y quede plazo; su fallo no cambia el resultado de un
cambio. Si no se pueden leer los dispositivos, los paneles conservan la lista
que tenían; si solo fallan las tarjetas, actualizan los dispositivos y conservan
las otras salidas y entradas que ya conocían. En ambos casos avisan de que la
lista puede no estar al día, salvo que haya otra petición en espera que vaya a
leerla de nuevo.
Las fuentes «monitor» de una salida no cuentan como entradas, se reconozcan por
su clase o solo por el sufijo `.monitor` de su nombre.
La API de PipeWire de Quickshell no
expone puertos, así que
`lib/swayshell/audio_ports.py` llama a `/usr/bin/pactl` (paquete `libpulse` en
Arch, `pulseaudio-utils` en Fedora) con argumentos separados, sin shell, y solo
con nombres presentes en el listado actual. Se consulta al abrir el panel y tras
cada cambio, nunca al arrancar ni periódicamente. Los puertos elegidos mientras
`pactl` trabaja quedan en cola, uno por dirección, y por cada dirección gana el
último clic, sea en un puerto o en un dispositivo. Un dispositivo se usa al
instante; si hay un cambio de perfil en marcha, se vuelve a aplicar cuando
termina. Si entonces todavía no está, se aplica en cuanto PipeWire lo anuncia,
y los paneles solo avisan de que ha desaparecido si pasan unos segundos sin que
vuelva y no hay otro cambio de perfil en marcha. Si PipeWire aún no anuncia el
dispositivo de un puerto que `pactl` ya lista, el predeterminado se fija con
`pactl`. Sin `pactl`, el panel conserva
la lista de dispositivos. Cuando los puertos no se pueden leer o cambiar, o el
dispositivo elegido desaparece así, el aviso se mantiene hasta la siguiente
petición; no se avisa del fallo de una petición a la que sustituye otra que
aún espera. Las filas de dispositivo y de puerto se recorren con **Tab** y se
eligen con **Intro** o **Espacio**. Cuando cambian las listas, la fila de
dispositivo, puerto o aplicación (o su control) que tenía el foco del teclado lo
conserva; si lo enfocado ya no está, el foco pasa a la primera fila de esa lista
(si era un puerto, al primero que le quede a su dispositivo), y al panel si no
queda ninguna.

Si no hay salida, la barra muestra solo
el icono de bocina tachada. El servicio se carga de forma diferida para que la
ausencia del plugin QML no impida arrancar la barra.

`network` requiere `/usr/bin/nmcli` y NetworkManager en ejecución. No usa
`Quickshell.Networking`. `qs.core/NetworkService.qml` mantiene un único
`Process` de nmcli con lista de argumentos, entorno de salida `LC_ALL=C.UTF-8`
(mensajes sin traducir, con `LANGUAGE=C`, y nombres de red en UTF-8), un tiempo
límite de 15 segundos (35 al activar un alta Wi-Fi) y un máximo conservador de
128 KiB sumando stdout y stderr (512 KiB al leer los SSID de los perfiles
guardados). No muestra ni registra stderr ni respuestas de activación. Las
consultas usan `nmcli --terse --escape yes`. En la salida tabular, el parser
`NetworkModel.js` respeta los escapes de dos puntos y barras invertidas y
descarta filas malformadas; `device show` y `connection show` de un perfil usan
el modo multilínea, sin escapes, y cada línea se separa por el primer `:`. Si un
perfil guarda algún servidor DNS que no sea una dirección IPv4 simple, el panel
no marca ninguna opción de DNS ni muestra una lista parcial. Los nombres se
muestran con `Theme.plainText` y texto plano.

El widget distingue Ethernet, Wi-Fi por intensidad y desconexión. La cabecera
del panel muestra el SSID cuando está disponible, el estado de la conexión y
los controles para abrir el QR, medir la conexión, buscar redes y conmutar la
radio Wi-Fi. En equipos solo con Ethernet, la primera vista es Cableado.
NetworkManager se consulta cada 60 segundos sin forzar escaneos.

Si falla puntualmente una consulta del estado de la red en cualquier refresco (el
periódico, el del arranque o al activar el módulo, «Buscar redes» o el que sigue a
una acción), ya sea por un código de error distinto de 8 y 127, una respuesta
de estado o de radio que no se entiende, el tiempo límite o una respuesta
demasiado grande, el panel conserva los datos que ya tenía, avisa y lo vuelve a
intentar en el siguiente refresco periódico. Si falla así la consulta del estado
general sin que NetworkManager conste como disponible (en la primera consulta o
después de una ausencia), el estado queda como desconocido.
Las excepciones son las consultas de los SSID de los perfiles guardados y de los
detalles de la conexión: si fallan, el refresco sigue con los SSID ya conocidos o
deja los detalles vacíos, y solo avisa si fue por tiempo límite o por tamaño. La
lectura IPv4 de un perfil va aparte: tras un código de error puntual se reintenta
una vez al momento y solo avisa si también falla el reintento. No hay reintento,
y avisa al momento, si el perfil ya no está en la lista, o si la lectura falló
por tiempo límite o por tamaño. Solo dos códigos significan ausencia: 8
(NetworkManager no está en marcha) y 127 (no hay `nmcli`). Con ellos se borran
los datos y el estado pasa a «NetworkManager no disponible».

Una acción que llega a empezar retira el aviso anterior, para mostrar su propio
resultado. El aviso que deja una acción (por ejemplo, `network.action_failed`,
el IPv4 sin guardar o sin reaplicar, el de un alta Wi-Fi o el de su propio tiempo
límite o tamaño) no lo cambia ninguna consulta posterior que falle, ya sea por un
código de error, por el tiempo límite o por una respuesta demasiado grande, para
que no se pierda el resultado de la acción: dura hasta la siguiente acción o
hasta el siguiente refresco, que lo retira al empezar; el refresco inmediato que
sigue a un fallo de DNS global o de IPv4 lo conserva. Tampoco lo cambia la
limpieza que sigue a un hotspot que no se pudo activar (el borrado de su
perfil), aunque agote el tiempo límite o el tamaño. La ausencia, la descubra la
consulta que la descubra, sustituye al aviso que hubiera, salvo al de que no se
pudo reaplicar el IPv4 y
al que dejó un alta Wi-Fi (por ejemplo, contraseña errónea o perfil temporal sin
borrar); con ellos el estado sí pasa a «NetworkManager no disponible». El aviso
de que no se pudo leer el IPv4 sustituye a los de lectura fallida, de tiempo
límite y de respuesta demasiado grande que dejó otra consulta.

La rejilla muestra la dirección y la puerta de enlace de la interfaz activa de
la pestaña, con la otra conexión activa como respaldo: las IPv4 o, si faltan,
las IPv6. El `ping` local usa solo la puerta de enlace IPv4. Toma los contadores de la interfaz
de `/proc/net/dev` y calcula las tasas a partir de dos muestras. Mientras el
panel está abierto y hay puerta de enlace, lanza un `ping` periódico de un
paquete cada dos segundos contra la puerta de enlace sin solapar sondas y
mantiene una ventana deslizante de hasta 20 muestras para calcular la media de
latencia y el porcentaje de pérdida locales; al cerrarse el panel o cambiar de
enlace detiene las sondas y reinicia la ventana. El servidor público de pruebas
de velocidad (host indicado en `SpeedModel.js`) solo se consulta al pulsar el
botón de medir o «Medir otra vez», cuando se abre la pantalla completa del test.
La ventana del test usa los colores, las formas y la transparencia de los
paneles del tema activo.

El test de velocidad (`shell/core/SpeedTest.qml`, lógica pura en
`shell/core/SpeedModel.js` y pantalla completa en `shell/core/SpeedTestWindow.qml`)
usa `/usr/bin/curl` sobre IPv4 (con `-q`,
`-4`, `--noproxy '*'`, `--proto =https`, `--interface if!<interfaz>` con nombre
de interfaz validado, argumentos en lista sin shell, límite de salida y tiempo
máximo por fase de 30 s, cancelable con `Escape`, «Cerrar», al cerrar el panel
o al cambiar de conexión):

- **Rutas del servidor**. Consulta exclusivamente `/__down?bytes=N` y
  `/__up` en el host definido por `BASE_URL` en `shell/core/SpeedModel.js`.
- **Datos enviados al servidor de pruebas**. Se envían peticiones HTTPS GET a `/__down` y
  cuerpos sintéticos de relleno (ceros `0` generados en memoria con
  `Content-Length` exacto por stdin) en las subidas POST a `/__up`.
  El servidor recibe tu dirección IP pública y las cabeceras estándar de la
  petición HTTP/TLS. Las peticiones no incluyen archivos ni datos personales locales.
- **Latencia sin carga**: 1 petición de calentamiento y 20 GET a
  `/__down?bytes=0` reutilizando conexión; cada muestra usa
  `time_starttransfer - time_appconnect` y se presenta su mediana (P50) y
  jitter (media de diferencias absolutas consecutivas).
- **Datos del servidor**. «Ubicación» muestra el código del centro de datos.
  «Tu red» muestra el número de sistema autónomo (ASN) de tu red con el prefijo
  `AS` y «Tu IP» muestra la dirección que vio el servidor. Estos datos llegan
  en las cabeceras de la primera respuesta de latencia sin carga. `curl` indica
  la versión HTTP negociada. Los datos se muestran como texto plano.
- **Descarga y subida por rampa**: descarga con tamaños `100 kB ×10` (primera
  de calentamiento descartable), `1 MB ×8`, `10 MB ×6`, `25 MB ×4` y `50 MB ×3`.
  La subida usa `100 kB ×8`, `1 MB ×6`, `10 MB ×4`, `25 MB ×4` y `50 MB ×3`.
  Si alguna petición medida dura al menos 1000 ms, la dirección termina al
  completar ese tamaño. Si un escalón falla por HTTP o `curl` y no completa
  ninguna petición medida, la rampa termina y se oculta esa fila cuando hay
  peticiones completadas en escalones anteriores. El recuento por tamaño
  incluye todos los éxitos después del calentamiento. Cada P90, por tamaño o
  global, usa solo transferencias de al menos 10 ms. La duración de descarga
  es `time_total - time_starttransfer` y la de subida es
  `time_total - time_pretransfer`. La ventana muestra los valores en Mbps
  (`1 Mbps = 1e6 bit/s`).
  Si el servidor responde con HTTP 429 o 403, «Mediciones por tamaño» muestra
  un aviso de límite temporal por IP o de tamaño bloqueado, respectivamente.
- **Latencia con carga**: durante descarga y subida se lanza una petición
  concurrente a `/__down?bytes=0` cada 400 ms en un proceso `curl` separado
  para calcular la mediana y el jitter bajo carga en cada dirección.
- **Pérdida de paquetes**: no se mide en el test de velocidad porque requiere
  tráfico UDP/TURN que `curl` sobre HTTPS no realiza; no se muestra ningún valor
  inventado. Los valores sin datos aparecen como «—» atenuados.

**Proveedor DNS** está encima de las pestañas. Permite aplicar DHCP, los
servidores `1.1.1.1, 1.0.0.1` o `8.8.8.8, 8.8.4.4`, o DNS personalizado (hasta cuatro
IPv4) a los perfiles guardados de Wi-Fi y Cableado. Resalta el proveedor cuando
todos esos perfiles tienen la misma configuración DNS. Excluye el hotspot de
swayshell. La aplicación global actualiza los perfiles guardados y reactiva los
que están en uso. Las dos opciones públicas muestran solo su etiqueta.

- **Wi-Fi** muestra las redes conocidas con los perfiles conectados primero.
  Usa el UUID para distinguir perfiles con el mismo nombre y añade señal y
  candado cuando dispone de los datos de la red. Selecciona una fila para
  configurar el perfil y usa «Conectar» para activarlo. Si hay un dispositivo
  Wi-Fi sin perfil activo ni guardado, el formulario IPv4 se muestra
  deshabilitado e indica que primero hay que conectarse. La lista muestra como
  mucho 64 redes guardadas, sin dejar nunca fuera las conectadas; las que están
  al alcance entran antes que las demás. El DNS global actúa sobre un máximo de
  64 perfiles de Wi-Fi y 64 de Cableado, con los conectados incluidos.
- **Redes disponibles** lista las redes al alcance que aún no tienen perfil. Se
  puede conectar a las abiertas y a las WPA/WPA2/WPA3 Personal con Intro o
  Espacio, sin ratón; Esc cierra el formulario. Las de empresa (802.1X), WEP,
  OWE, las ocultas y las que tienen un nombre que empieza por `-` no se pueden
  añadir desde la barra. La contraseña se pasa a `nmcli` por stdin
  (`passwd-file /dev/stdin`), nunca como argumento, y la guarda NetworkManager
  en el perfil. El perfil se crea solo en memoria (`save no`) con un nombre
  temporal `swayshell-join-…`; únicamente tras la primera conexión correcta toma
  el nombre de la red, activa la autoconexión y se guarda en disco. Si algo falla
  (por ejemplo, contraseña errónea o plazo superado), el perfil se borra y el
  aviso indica el motivo; uno temporal que haya quedado sin usar (cierre forzado
  durante el alta) se borra en una lectura posterior, pasados tres minutos. Para
  no duplicar redes guardadas, la barra compara el SSID de cada perfil, no su
  nombre, y los compara todos aunque la lista muestre menos. Si NetworkManager o
  `nmcli` dejan de estar disponibles, o `nmcli` supera el límite de salida, el
  aviso lo dice así y no culpa a la contraseña, la señal ni los permisos. Si el
  perfil temporal no se puede borrar, o tras conectar no se puede
  guardar, el formulario mantiene el aviso hasta que se cierra; un perfil temporal
  que no está conectado no cuenta como red guardada. Los ajustes rápidos ofrecen lo
  mismo en su lista de redes. Fuera del formulario, muestran el texto de aviso de
  red del panel solo si NetworkManager consta como disponible y se ha leído un
  adaptador Wi-Fi, o si el aviso lo dejó un alta Wi-Fi (ese se mantiene aunque la
  red desaparezca). En los demás casos no muestran aviso de red: sin `nmcli` o sin
  NetworkManager, si falla la primera lectura (o la primera tras una ausencia)
  antes de conocer los dispositivos, y en equipos sin Wi-Fi (por ejemplo, solo
  Ethernet); el aviso se ve entonces en el panel de red. No presentan una lectura
  fallida como un cambio de Wi-Fi fallido.
- **Hotspot** muestra su estado, un interruptor y «Editar ajustes». Si la radio
  ya se usa para conectarse a una red Wi-Fi, avisa de que iniciar el hotspot
  desconectará esa red. Crea el perfil en memoria `swayshell-hotspot`, con IPv4
  compartida y WPA2, y lo borra al apagarlo. El SSID admite 1–32 bytes y la
  contraseña 8–63 caracteres ASCII imprimibles. NetworkManager recibe la PSK
  por stdin (`passwd-file /dev/stdin`) con `psk-flags=2`. La contraseña está
  oculta inicialmente. El QR en la cabecera y el botón «Copiar» verifican la
  identidad del hotspot activo y usan las credenciales de esta sesión. Envían
  los datos por stdin a `qrencode` (SVG por stdout) y a
  `wl-copy --sensitive`, respectivamente. El indicador de copia sensible
  depende del gestor de historial. Al activarse el hotspot (y ser compartible)
  el QR se abre solo, grande y listo para escanear (`WIFI:T:WPA;S:…;P:…;;`);
  se cierra al apagarlo y el botón QR de la cabecera lo oculta o lo muestra.
  Se dibuja en negro sobre una tarjeta blanca con margen (quiet zone), tanto
  en tema claro como oscuro, y el panel del hotspot sigue visible debajo. Sin
  `qrencode` muestra un aviso con el nombre de la red y la contraseña de esta
  sesión para compartirlos a mano; no se instala nada desde el panel (el
  instalador ofrece `qrencode` y `wl-clipboard` con confirmación). La
  contraseña no se escribe en logs ni en disco.
- **Cableado** muestra el perfil, el dispositivo y el estado de Ethernet.
  Usa el mismo formulario IPv4 que Wi-Fi.

**Configuración IPv4** (`shell/ui/Ipv4Form.qml`) carga el método guardado y
muestra su estado. En modo Manual permite editar IP/prefijo, puerta de enlace y
DNS. El formulario solo guarda los grupos editados. Los perfiles inactivos
utilizan los cambios en su próxima conexión. Para un perfil activo, la shell
verifica UUID, interfaz y ruta de la conexión antes de ejecutar
`nmcli device reapply`. Si falla, vuelve a verificar la identidad antes de
reactivar ese perfil en la misma interfaz.

```qml
import qs.core

BarModule {
    icon: Icons.glyph("application")
    tooltip: "Saludo"
}
```

Los únicos imports de swayshell permitidos para un módulo son `qs.core` y
`qs.ui`. Usa `QtQuick` para sus componentes visuales. `BarModule` recibe
`settings`, `screen` y `services`. Su widget estándar toma `icon`, `tooltip`
(descripción accesible) y `visualState` (`active` o `warning`). Opcionalmente
`iconSource` (imagen local que sustituye al glifo cuando ya ha cargado; hasta entonces se ve el glifo) e `iconTone`
(`dark` o `light`, para teñir una imagen monocroma con el color del indicador).
`contentColor` fija la tinta del texto y del icono (por defecto, la de la
barra). Hay dos excepciones. Con `visualState` `warning` la tinta es la de
aviso, sea cual sea `contentColor`. Con `active` en el aspecto `catppuccin`, el
relleno es de acento, con su propia tinta y texto en negrita. En el aspecto
`swayshell`, el predeterminado, `active` no cambia nada: sus controles son
planos y solo los espacios de trabajo marcan el activo, con un cuadrado.
Si un módulo usa `contentColor` para señalar un estado (por ejemplo
`Theme.warning` o `Theme.critical`), debe fijar junto a ella `stateKind`:
`warning`, `critical` o `accent` (un estado vivo). Vacío, el valor por defecto,
significa que no hay estado. Bajo el puntero o el foco, donde la tinta no se
lee sobre el relleno que toma el control, el texto, el glifo y la imagen con
`iconTone` toman la tinta normal de la barra. El estado se muestra entonces con
una marca bajo ellos: una línea (`stateKind` `warning`), dos (`critical`) o un
punto (`accent`). Solo un módulo con panel (`hasPanel`) tiene puntero y foco.
Sin panel no entra con el tabulador, no responde al puntero y no hay marca ni
cambio de tinta. `visualState` `warning` no necesita `stateKind`: usa la tinta
de aviso y la marca de una línea, como `stateKind` `warning`. Con `active` en
`catppuccin` no fijes `stateKind`: el relleno de acento sustituye la tinta del
estado y no hay marca, tampoco bajo el puntero o el foco. Sin `stateKind` ni
`visualState` `warning` no hay marca: la tinta se sustituye por la normal de la
barra donde no se lee, sin distinguir el estado.
También ofrece `barPosition` (`top`, `bottom`, `left` o `right`), útil para
abrir menús alejándose de la barra, `barMargin`, el margen en píxeles entre la
barra y el borde de la pantalla, y `detailText`, una segunda línea que
acompaña a `text` en barras horizontales cuando el widget muestra texto.
Los módulos nuevos muestran solo su icono en la barra, también si dibujan
su propio botón. La barra muestra texto en el reloj, los espacios de trabajo,
los porcentajes de `cpu`, `memory` y `gpu`, y el porcentaje de `battery`
cuando su ajuste `show-percent` está activado (defecto `true`). Muestra los demás valores y estados
al abrir el panel. Incluye una descripción
accesible y, cuando ayude a identificar el control, un tooltip.
Usa `available: false` para ocultarlo cuando su función no esté disponible.
`replaces` (lista de ids de módulos, vacía por defecto) declara los módulos cuyo
estado ya muestra este botón: mientras el botón está en la barra de una pantalla,
la barra no muestra esos módulos en ella, sin cambiar la configuración, y sus
paneles se abren anclados a este botón. Si el botón no cabría en la barra o está
en la flecha de la bandeja, no se oculta ninguno; un módulo que falla sigue
mostrando su aviso.
Un widget personalizado define sus dimensiones implícitas. `Theme` expone
los colores, la fuente y el espaciado.

Para abrir un panel, añade `"panel": "Panel.qml"` al manifiesto. El botón
estándar emite `togglePanel()`; un widget con interacción propia puede emitir
la misma señal. `Panel.qml` tiene una raíz `Item` con dimensiones implícitas
y propiedades `required property var settings`, `screen` y `services`.
`PanelHost` controla el posicionamiento, el cierre y el foco. Con
[animación de salida](TEMAS.md#entrada-y-salida-de-paneles-y-dock), un panel
cerrado sigue cargado hasta 150 ms, sin teclado ni ratón.

Encima del contenido, `PanelHost` añade una franja con un botón × a la derecha
que cierra el panel, así que no tapa sus controles. Su altura es la de una fila
(`Theme.rowHeight`) más el grosor del borde o el margen del radio del tema, y se
suma a la `implicitHeight` del panel. Tres miembros opcionales de la raíz de
`Panel.qml` cambian ese comportamiento:

- `readonly property bool ownsCloseButton: true`: no hay franja ni botón ×
  de `PanelHost`. El panel dibuja el suyo (por ejemplo `CloseButton`, de
  `qs.ui`) y para cerrarse declara `signal closeRequested()` y la emite;
  `PanelHost` cierra el panel al recibirla.
- `property Item hostCloseButton: null`: recibe el botón × de la franja, para
  darle el foco desde el último control con
  `hostCloseButton.forceActiveFocus(Qt.TabFocusReason)`.
- `function tabFromClose(back: bool): void`: se llama al pulsar Tab (`back`
  falso) o Mayús+Tab (`back` verdadero) con la × enfocada; el panel pone el foco
  en su primer o último control, respectivamente. Solo la necesita un panel que
  mueve el foco de Tab por su cuenta: sin ella se sigue el orden de Tab de Qt.

Para mostrar texto externo usa `Text.PlainText` y pásalo por
`Theme.plainText(texto, límite)`. `IconButton` y `ListRow` ya lo hacen.
El QML del usuario se ejecuta con sus permisos en el proceso de Quickshell.
Instala únicamente módulos de confianza. Si un widget no se puede cargar o
su raíz incumple el contrato de `BarModule`, `ModuleHost` muestra un aviso
en su lugar y los demás módulos siguen funcionando. Para comandos locales usa
`Command` con un ejecutable de su
lista permitida y un elemento por argumento. El tiempo y el volumen de
salida están limitados. Trata la salida recibida como datos externos.

Ejecuta `bin/swayshellctl list` para comprobar el manifiesto y
`bin/swayshellctl enable saludo` para aplicar y probar el módulo.

### Límite de Quickshell

Los imports directos de `Quickshell*` viven en `shell/shell.qml` y en estos
archivos de `shell/core`. Los módulos consumen sus propiedades, métodos y
señales mediante `qs.core` o `services`.

- `PanelHost.qml`, `LockScreen.qml`, `SpeedTestWindow.qml` y `BarDrag.qml` integran las ventanas, el bloqueo de sesión y el arrastre con el compositor.
- `Command.qml`, `LocalRunner.qml`, `SpeedTest.qml` e `Icons.qml` encapsulan procesos locales, mediciones y glifos.
- `I18n.qml` y `Theme.qml` cargan los catálogos y los datos del tema.
- `AudioService.qml`, `CpuService.qml`, `GpuService.qml`, `MemoryService.qml`,
  `NetworkService.qml`, `NightlightService.qml`, `PowerProfilesService.qml`,
  `SensorSource.qml` y
  `SysfsService.qml` integran los dispositivos y las lecturas del sistema.
- `ApplicationService.qml` consulta el catálogo, lanza aplicaciones y guarda las
  preferencias de Inicio y del Dock de una en una, en el orden en que se piden. Un
  refresco pedido mientras otro lee se hace al terminar ese, también si vence el
  plazo; tras un error, `failed` se mantiene hasta que una lectura termina bien.
  `loaded` pasa a verdadero con la primera lectura correcta y ya no vuelve a
  falso: hasta entonces nada dice qué hay instalado.
- `ConfigurationService.qml` lee la configuración y comparte el borrador de módulos.
- `ConfigurationWriterService.qml` ejecuta el guardado en una unidad de usuario.
- `MaintenanceService.qml` consulta las capacidades y abre el terminal con el adaptador de mantenimiento.
- `WindowsVmState.qml` mira si existe el estado de una instalación de la máquina de Windows.
- `KeybindingsService.qml` lee los atajos de Sway y guarda las reasignaciones.
- `SystemInfoService.qml` consulta la información local y abre fastfetch.
- `WorkspaceService.qml` publica datos de espacios de trabajo y encapsula su activación por IPC.
- `WindowService.qml` publica las ventanas abiertas vía `ToplevelManager` de Wayland/Sway y encapsula su activación.

## Traducir textos y añadir un idioma

Los catálogos [es.json](../i18n/es.json) y [en.json](../i18n/en.json) son objetos
JSON planos de clave y texto. Añade cada mensaje primero a `es.json`. La versión
inglesa usa la misma clave y recurre al español cuando falta la traducción.
Usa claves estables y conserva los nombres de los parámetros entre idiomas.

En QML, importa `qs.core` y usa `I18n.t("clock.today")` en las propiedades
visibles y accesibles. Para interpolar un valor, usa parámetros con nombre, por
ejemplo `I18n.t("module.load_error", {name: nombre})`. El catálogo sustituye
`{name}` y permite que cada idioma lo coloque donde corresponda. En Python se
usa `t("module.load_error", name=nombre)`. En un manifiesto, el campo opcional
`nameKey` usa `module.<id>.name` para traducir `name` en la CLI y en los avisos
de carga. El campo `name` sirve como texto de respaldo.

Para añadir otro idioma, crea `i18n/<idioma>.json`, añade el código a `LANGUAGES`
en `lib/swayshell/i18n.py` y a la lista de `language()` en
`shell/core/Resolved.js`. QML usa el mismo código para los nombres de meses
y días. Ejecuta `bin/swayshellctl set lang <idioma>` y
`python3 -m unittest tests.unit.test_i18n` para verificar la selección y las claves.

## Estado, aplicación y límites de fase 1

`apply` exige confirmación si el IPC responde. Si existe `SWAYSOCK` o la
unidad está activa y el IPC no responde, falla antes de escribir. Usa la ruta
de instalación `app/shell/shell.qml` cuando apunta a este árbol, conservando
el enlace de instalación igual que la unidad. Sin sesión ni servicio se
puede generar el estado fuera de línea. La unidad ejecuta
`apply --if-missing` antes de arrancar: genera `resolved.json` si falta, no es
válido o tiene algún módulo externo (su código se comprueba en cada arranque),
sin esperar un IPC que todavía no existe; no permite preparar con el servicio
activo. Ese arranque puede modificar la configuración de Sway para añadir los
atajos nuevos: si usa la base de swayshell y no se cambió ni añadió ningún
atajo, los escribe una vez y, si hay sesión, la recarga. Si el archivo está
en solo lectura no se modifica: se avisa y el shell arranca igual.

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
  un sandbox. Los externos requieren `module trust <id>` antes de activarlos.
  Los errores de carga se aíslan; los errores de bindings y bucles que
  bloquean el proceso no. Instala solo módulos de confianza.
- **9:** cada cambio en la configuración resuelta recrea los widgets de todas las pantallas
  y puede perder su estado local, aunque solo cambie un módulo.
- **13:** `restart` devuelve el resultado de systemd sin comprobar que el
  IPC vuelva a responder.

La integración en VM sigue siendo necesaria para validar la unidad
endurecida, el arranque sin estado, el IPC vía enlace de instalación, los
paneles y la visibilidad basada en `wanted`.
