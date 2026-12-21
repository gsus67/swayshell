# SELinux

## Backend de solo lectura (resumen y booleanos)

`lib/swayshell/selinux.py` lee el estado de SELinux como usuario normal. El puente
`shell/core/selinux_cli.py` lo expone en JSON con dos subcomandos de lectura, `summary` y
`booleans`, y con las acciones de escritura de un booleano descritas en «Cambiar un
booleano (backend)»; cualquier otro argumento se rechaza. La interfaz (véase «Interfaz»)
solo usa `summary` y el módulo no puede cambiar el modo: no existe ninguna función ni argv
que lo modifique, y SELinux nunca se desactiva desde swayshell.

### Qué ejecuta

Una lista cerrada de binarios oficiales de Fedora, buscados por ruta absoluta en
`/usr/sbin` y `/usr/bin` (nunca por `PATH`): `sestatus`, `getenforce` y `getsebool` para
leer, y `setsebool` y `pkexec` solo para «Cambiar un booleano (backend)».
La búsqueda y las lecturas se hacen solo cuando se pide la información; importar el
módulo o arrancar la sesión no ejecuta nada (regla 2 de `AGENTS.md`).

Cada orden se lanza sin shell, con argv fijo (`getenforce`, `sestatus`,
`getsebool -a`), sin entrada, con un entorno mínimo (`LC_ALL=C` y `LANG=C`, sin heredar
el del usuario), con un tiempo límite de 10 s y con la salida acotada a 256 KiB. Si la
salida supera el límite se rechaza entera, nunca se trunca ni se analiza a medias.

### Resultado

`read_summary()` devuelve `status` (`ok`, `unavailable` o `error`), `mode`
(`enforcing`, `permissive`, `disabled` o `unknown`), `policy` (política cargada, vacía
si no se conoce o si SELinux está desactivado), `configMode` (modo de arranque
configurado, si `sestatus` lo da) y `binaries` (cuáles de los tres existen). El modo sale
de `getenforce`; `sestatus` aporta la política y sirve de respaldo.

`read_booleans()` devuelve `booleans`, una lista ordenada por nombre de `{name, value}`
con `value` igual a `on` o `off`, más `total`, `enabled` y `skipped` (líneas
descartadas). Solo es el valor actual: la persistencia («permanente», «modificado») no
se infiere porque `getsebool -a` no la da.

Si falta `getenforce` y `sestatus`, o falta `getsebool`, el estado es `unavailable` con
la clave `selinux.unavailable`, sin excepción. Si `getsebool` falla porque el núcleo
arrancó sin SELinux, `read_booleans()` lo indica con el estado `disabled`, pero solo si
`getenforce` existe y responde `Disabled`; sin `getenforce` (aunque haya `sestatus`) ese
fallo se informa como error `selinux.read_failed`.

### Análisis estricto

- `getenforce` solo se acepta si es exactamente `Enforcing`, `Permissive` o `Disabled`.
- De `sestatus` solo se leen cuatro claves (`SELinux status`, `Loaded policy name`,
  `Current mode`, `Mode from config file`) y sus valores se validan; el resto se ignora.
- De `getsebool -a` solo se acepta la forma exacta `nombre --> on` o `nombre --> off`,
  con nombre `^[A-Za-z][A-Za-z0-9_]{0,127}$`. Una línea con caracteres de control, un
  nombre inválido, otra forma o un nombre repetido se descarta entera: nunca se
  «repara» un nombre quitándole caracteres. Más de 2048 booleanos se rechaza.
- Con UID 0 se rechaza con `selinux.root_unsupported`: la interfaz nunca corre como root.

Los fallos (tiempo agotado, salida demasiado grande, binario que no arranca o que
falla) devuelven una clave `selinux.*` presente en `i18n/es.json` y `i18n/en.json`.

### Cambiar un booleano (backend)

Solo backend y línea de órdenes; todavía no hay botones. Es la única escritura del módulo
y nunca desactiva SELinux ni toca el modo (no existe `setenforce`). La interfaz no se
eleva: el proceso corre siempre como usuario normal y solo el comando `setsebool` pasa por
`pkexec` (Polkit pide la autorización).

- `validate_boolean(nombre, valor, nombres_conocidos)`, función pura (sin entrada ni salida):
  el nombre debe ser **igual literalmente** a uno de la lista de `getsebool -a` leída en esa
  misma consulta (sin patrones ni normalización) y el valor es solo `on` u `off` (se
  rechazan `1`, `0`, `true`, mayúsculas, espacios y vacío). La forma
  `^[A-Za-z][A-Za-z0-9_]{0,127}$` solo es una comprobación del token. Rechazo por defecto.
- `build_set_boolean(nombre, valor, persistente, nombres_conocidos, binarios)` devuelve el
  argv exacto `[pkexec, setsebool, (-P,) nombre, valor]` con las rutas absolutas detectadas
  (`/usr/bin/pkexec`, `/usr/sbin/setsebool` o `/usr/bin/setsebool`). `persistente` debe ser
  un `bool` real; `-P` es el único indicador y solo se añade si es `True`. Si falta
  `pkexec` o `setsebool`, o si su ruta no es exactamente una de esas rutas oficiales
  (por ejemplo `/tmp/x`), se rechaza con `selinux.privilege_unavailable`.
- `preview_command(argv)` es `shlex.join` del **mismo** argv que se ejecuta (el
  entrecomillado es solo de visualización; el argv no lleva comillas).
- Errores (`SelinuxError` con clave `selinux.*`): `boolean_invalid`, `boolean_unknown`,
  `privilege_unavailable`, `apply_failed` (además de `action_invalid`, `timeout`,
  `root_unsupported` y `read_failed`) y `boolean_unchanged` (un cambio de sesión a un valor
  que el booleano ya tiene). El éxito devuelve `selinux.boolean_applied`.

Acciones del puente (`selinux_cli.py`), con lista blanca estricta de acción y número de
argumentos (cualquier otra cosa da `selinux.action_invalid`; con UID 0, `selinux.root_unsupported`):

- `preview-boolean <nombre> <on|off> <session|permanent>`: solo muestra la vista previa.
  No ejecuta nada con privilegios; únicamente lee `getsebool -a` para validar.
- `set-boolean <nombre> <on|off> <session|permanent>`: vuelve a leer `getsebool -a`, valida
  de nuevo justo antes y ejecuta el argv de `pkexec setsebool` con un límite de 75 s
  (`session`) o 160 s (`permanent`, que añade `-P`). El límite se aplica también cuando se
  inyecta otro ejecutor.
- `--terminal <idioma> set-boolean …`: lo mismo en una terminal para que el agente de
  texto de Polkit pida la contraseña; imprime el comando y el mensaje traducido. El idioma
  debe ser un código conocido (`es` o `en`); cualquier otro devuelve 2 sin ejecutar nada.
  Aquí no se usa `systemd-run`: el agente necesita la terminal de control.

El resultado es JSON con `ok`, `messageKey`, `command` (la vista previa) y
`previousValue` (el valor leído **antes** de aplicar, para ofrecer la reversión: el mismo
`setsebool` con el valor contrario y el mismo `-P`, siempre como acción nueva con su
propia confirmación; sin `-P` el cambio ya se pierde al reiniciar).

Tres detalles de ejecución:

- **Transporte con `systemd-run`.** `swayshell.service` tiene `NoNewPrivileges=yes`, que
  impide el `pkexec` (setuid) lanzado directamente desde el servicio. Si existe
  `/usr/bin/systemd-run` (ruta absoluta, como el cortafuegos), el argv validado se lleva dentro de
  una unidad de usuario transitoria: `systemd-run --user --pipe --quiet --collect --wait
  --expand-environment=no -p Type=exec --setenv=… -- <argv validado>`. El envoltorio es solo
  transporte: la vista previa (`command`) sigue siendo `shlex.join` del argv validado
  `[pkexec, setsebool, …]` y lo que se ejecuta es exactamente ese argv tras `--`, sin
  añadir ni quitar nada. Sin `systemd-run` (y en `--terminal`) se ejecuta el argv tal cual.
  El propio cliente `systemd-run --user` necesita `XDG_RUNTIME_DIR` y
  `DBUS_SESSION_BUS_ADDRESS` para llegar al bus de usuario; con solo `LC_ALL` y `LANG`
  fallaría siempre desde `swayshell.service` (`selinux.apply_failed`). Por eso solo el
  argv envuelto se lanza con `COMMAND_ENV` más esas dos variables, tomadas del mismo
  entorno que las `--setenv` y únicamente si existen y no están vacías (no se inventa
  ninguna). Las lecturas (`sestatus`, `getenforce`, `getsebool`) y el argv sin envolver
  siguen con el entorno mínimo `LC_ALL=C`, `LANG=C`.
- **Tiempo agotado.** Al vencer el límite se mata el proceso (si no se puede, por
  `PermissionError` o porque ya terminó, no se propaga ningún error y la espera tiene un
  tope). El resultado es `selinux.timeout` con `command` y `previousValue`, y su mensaje
  avisa de que el cambio **pudo aplicarse**: hay que comprobar el valor actual antes de repetirlo.
- **Sin cambio.** Solo con ámbito `session`: si el valor pedido ya es el actual
  (`previousValue`), no se ejecuta nada y `preview-boolean` y `set-boolean` devuelven
  `selinux.boolean_unchanged` (con `previousValue` y sin `command`). `getsebool -a` informa
  únicamente del valor en ejecución, no del persistente, así que con ámbito `permanent`
  nunca se corta: se muestra la vista previa y `set-boolean` ejecuta siempre `setsebool -P`
  (así se puede persistir un valor que ya está activo en ejecución).

### Pruebas

`tests/unit/test_selinux.py` usa salidas simuladas de los tres binarios (modos
`Enforcing`, `Permissive` y `Disabled`, listas normales, vacías, mal formadas, con
nombres inválidos, con caracteres de control y enormes), UID 0, binarios ausentes, tiempo
agotado y comprueba que importar el módulo no lanza ningún proceso. Para el cambio de un
booleano comprueba, sin subprocesos reales, que el validador puro rechaza todo lo que no
sea un nombre listado con `on` u `off`, que el argv es exactamente
`[pkexec, setsebool, -P, nombre, valor]` (con y sin `-P`), que la vista previa es
`shlex.join` del mismo argv, los límites de 75 s y 160 s (también con un ejecutor
inyectado), que lo ejecutado con `systemd-run` envuelve exactamente ese argv, que un
`pkexec` o `setsebool` fuera de las rutas oficiales se rechaza, que un proceso que no se
puede matar sigue dando un tiempo agotado, que el argv envuelto (y solo ese) lleva
`XDG_RUNTIME_DIR` y `DBUS_SESSION_BUS_ADDRESS` en el entorno real de `Popen` sin inventarlas
si faltan, que un cambio de sesión a un valor que el booleano ya tiene no ejecuta nada y uno
permanente sí, que el puente rechaza acciones y argumentos fuera de la lista blanca, idiomas
desconocidos y el UID 0, y que `set-boolean` no ejecuta nada con privilegios si la
validación falla. Las pruebas de las funciones puras sustituyen `subprocess`, `os` y `open`
por trampas que fallan si se usan.

## Interfaz (ventana de Seguridad)

`shell/core/SecurityWindow.qml` es la ventana de Seguridad: una barra lateral con
**SELinux › Resumen** y **Cortafuegos** (la vista del cortafuegos de siempre,
`FirewallView.qml`, sin cambios de comportamiento). Sustituye a la antigua ventana
solo del cortafuegos y mantiene su propiedad `firewall`, la señal `closed()` y
`openOn(pantalla)`; el segundo argumento elige la página: `openOn(pantalla, "selinux")`
o `"firewall"` (la predeterminada, también sin segundo argumento). La ventana posee la
superficie, las páginas y los servicios; su contenido (barra lateral, pestañas, páginas
y teclado) es `shell/core/SecurityWindowBody.qml`, que no es una ventana y por eso se
prueba por separado.

- Se abre desde el menú de inicio (Seguridad › SELinux o Cortafuegos) o con
  `qs ipc call swayshell open selinux`. `open firewall` conserva su significado;
  `open security` vuelve a la última sección visitada en la sesión (SELinux la primera
  vez; `openModule()` usa `lastPage`, que actualizan `openOn` y `selectPage`). Se ignora
  mientras la sesión está bloqueada y la ventana se cierra al bloquear la pantalla.
- Distribución: marco centrado de hasta 920 px con una barra lateral de 196 px y los
  encabezados de grupo SELINUX y CORTAFUEGOS. Por debajo de 820 px de ancho la barra
  lateral se sustituye por pestañas (`IconButton` en un `Flow`, sin recortes) con el
  mismo contenido.
- Mientras el cortafuegos trabaja (`busy`) o la terminal pide la clave
  (`terminalRunning`), la página del cortafuegos no cede la selección: `selectPage`,
  la barra lateral, las pestañas y `openOn` no cambian de página (las otras entradas se
  atenúan), para no perder de vista la operación o el aviso de autorización (polkit) en
  curso. Las entradas atenuadas siguen siendo enfocables y activables para un lector de
  pantalla y lo describen como «No disponible ahora». El bloqueo solo vale con la ventana
  abierta: un clic fuera la cierra aunque el cortafuegos trabaje (solo la terminal con la
  clave lo impide) y entonces `open selinux` muestra SELinux. Solo afecta a la página del
  cortafuegos: la de SELinux nunca depende del estado del cortafuegos (ni su teclado ni su
  visibilidad).
- Teclado: Tab recorre la barra lateral y la página; las flechas arriba y abajo cambian
  de sección y se detienen en los extremos, Intro o Espacio la eligen y Esc cierra (o
  cancela la confirmación abierta, solo en la página del cortafuegos). Un clic fuera la
  cierra. Si `openOn` o `selectPage` cambian la página con la ventana abierta, el foco
  pasa a la entrada de la página mostrada, y al salir de la página del cortafuegos se
  cancela su confirmación pendiente.
- `shell/core/SelinuxService.qml` ejecuta `python3 core/selinux_cli.py summary` solo
  cuando se abre o se cambia a la página de SELinux (o con «Volver a leer»); nunca al
  arrancar la sesión ni al abrir otra página (regla 2). Una respuesta que no tenga
  exactamente la forma del puente (JSON, `ok` booleano, modo conocido, política con el
  formato aceptado, hasta 4096 caracteres) se descarta y se muestra como «No se pudo
  leer el estado de SELinux»; si el puente no responde en 15 s, como tiempo agotado.
  Una respuesta de error solo puede traer una clave de la lista blanca
  `selinux.read_failed`, `selinux.timeout`, `selinux.output_too_large`,
  `selinux.root_unsupported`, `selinux.action_invalid` y `selinux.unavailable`; cualquier
  otra (desconocida, de un texto que no es un error, o que no es una cadena) se muestra
  como `selinux.read_failed`. La misma lista la aplica el puente (`error_key()` en
  `lib/swayshell/selinux.py`, usada por `selinux_cli.py`) antes de imprimir el JSON.
  Tras un tiempo agotado el servicio mata el proceso auxiliar, descarta cualquier
  respuesta tardía y no admite otra lectura hasta que el proceso termina; si el
  intérprete no puede arrancar, la lectura acaba como `selinux.read_failed`.
- `shell/core/SelinuxSummaryView.qml` muestra el estado en una tarjeta: **Enforcing**
  (borde verde), **Permissive** (borde amarillo y la pastilla «Solo registro») y
  **Disabled** (borde rojo; explica que la ventana no modifica el arranque). Sin
  herramientas o con un error se muestra el mensaje de la clave `selinux.*`. Con
  SELinux activo figura siempre «Esta interfaz no permite desactivarlo». Solo usa los
  colores de estado de `Theme` y no hay ningún botón que escriba: el único control
  vuelve a leer el estado y está desactivado mientras se lee o el proceso auxiliar sigue
  vivo. Mientras se vuelve a leer sobre un estado ya mostrado, la tarjeta se atenúa y
  aparece «Leyendo el estado de SELinux…» (el estado puede estar desfasado).
- Un control desactivado solo por ahora (`IconButton` con `interactive: false`) conserva
  el foco y el rol de botón y expone «No disponible ahora» como descripción accesible;
  las etiquetas que nunca son un control (reloj de la barra, aviso del módulo) usan
  `staticDisplay` y siguen siendo texto sin foco.

La interfaz de esta etapa es solo de lectura: no hay `setenforce`, `pkexec` ni botones de
escritura (el backend de booleanos aún no tiene interfaz).

Pruebas: `tests/unit/test_security_window.py` ejecuta quickshell sin pantalla (falla si
no está instalado): vista con los tres modos, sin herramientas, con error y con salidas
inválidas o claves fuera de la lista; indicador de lectura sobre un estado ya mostrado;
tiempo agotado real con un auxiliar lento, fallo de arranque y doble `refresh()`; la
ventana (solo refresca el servicio de su página, bloqueo mientras el cortafuegos trabaja,
`open security` tras visitar el cortafuegos); y el contenido a 640, 819, 820 y 1280 px, las
flechas, Esc, el foco y la confirmación al salir del cortafuegos. El `PanelWindow` no
arranca sin Wayland: la prueba cambia solo el componente de la superficie por un `Item` e
instancia `SecurityWindowBody` aparte. Para el IPC también `tests/unit/test_startmenu.py`
y `tests/unit/test_selinux.py` (lista blanca de claves del puente).
