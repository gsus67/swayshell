# SELinux

## Backend de solo lectura (resumen y booleanos)

`lib/swayshell/selinux.py` lee el estado de SELinux como usuario normal. El puente
`shell/core/selinux_cli.py` lo expone en JSON con dos subcomandos de lectura, `summary` y
`booleans`, y con las acciones de escritura de un booleano descritas en «Cambiar un
booleano (backend)»; cualquier otro argumento se rechaza. La interfaz (véase «Interfaz»)
usa `summary`, `preview-list-permissive` y `list-permissive` en la página Resumen (véase
«Dominios permisivos (`list-permissive`)») y `booleans`, `preview-boolean` y `set-boolean`
en la de Booleanos. El único cambio de modo posible es el regreso a `enforcing` desde
`permissive` (véase «Avisos de denegaciones: acciones»): no existe ninguna función ni argv
que lleve a `permissive` o a `disabled`, y SELinux nunca se desactiva desde swayshell.

### Qué ejecuta

Una lista cerrada de binarios oficiales de Fedora, buscados por ruta absoluta en
`/usr/sbin` y `/usr/bin` (nunca por `PATH`): `sestatus`, `getenforce` y `getsebool` para
leer. Las escrituras pasan por `pkexec`; sus programas, y `matchpathcon` y `sealert`, se
describen en los apartados de cada función.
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

La interfaz es la página Booleanos (véase «Interfaz»); también se puede usar desde la línea
de órdenes. Este cambio nunca desactiva SELinux
ni toca el modo (las demás escrituras del módulo se describen más abajo). La interfaz no se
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
  `root_unsupported` y `read_failed`), `boolean_unchanged` (un cambio de sesión a un valor
  que el booleano ya tiene) y `boolean_session_only` (guardar uno que solo puede durar hasta
  reiniciar). El éxito devuelve `selinux.boolean_applied`.

#### Booleanos delicados

La lista cerrada `DELICATE_BOOLEANS` recoge los que necesitan un aviso propio al ponerlos en
`on`; ponerlos en `off` no avisa ni se restringe.

Criterio de la lista (solo crece con un cambio revisado): un booleano es delicado cuando
activarlo afecta a todo el sistema, no a un servicio, de una de estas cuatro maneras: quita el
camino de vuelta (`secure_mode_policyload`, `secure_mode_insmod`), rompe programas con los
que cuenta el propietario (`deny_execmem`, `deny_ptrace`, `secure_mode`), relaja una
protección que comparten todos los programas (módulos del núcleo, memoria ejecutable, zona
baja de memoria por debajo de `vm.mmap_min_addr`) o relaja el confinamiento de las sesiones
de inicio de sesión (`ssh_sysadm_login`, `xdm_sysadm_login`). Los booleanos de un solo servicio
(`httpd_*`, `samba_*`…) no se listan: la página ya muestra lo que hace cada uno.

| Booleano | `warningKey` (`selinux.warn.*`) | ¿Se guarda con `-P`? |
| --- | --- | --- |
| `secure_mode_policyload` | `policyload` | No |
| `secure_mode_insmod` | `insmod` | No |
| `secure_mode` | `secure_mode` | Sí |
| `deny_execmem` | `deny_execmem` | Sí |
| `domain_kernel_load_modules` | `kernel_modules` | Sí |
| `selinuxuser_execheap` | `exec_heap` | Sí |
| `selinuxuser_execmod`, `selinuxuser_execstack` | `exec_memory` | Sí |
| `deny_ptrace` | `ptrace` | Sí |
| `mmap_low_allowed` | `mmap_low` | Sí |
| `ssh_sysadm_login` | `ssh_sysadm_login` | Sí |
| `xdm_sysadm_login` | `xdm_sysadm_login` | Sí |

Cada aviso describe solo lo que permite ese booleano: `ssh_sysadm_login` abre únicamente
SSH y `xdm_sysadm_login` únicamente el inicio de sesión gráfico, así que cada uno tiene su
clave. Los avisos `exec_memory` y `exec_heap` describen lo que permite el booleano al
ponerlo en `on`, no el cambio respecto a lo que el sistema traía. Comprobado en una máquina
virtual con Fedora 45 y `selinux-policy-targeted` 45.23-1.fc45: de serie
`selinuxuser_execmod=on`, `selinuxuser_execstack=on` y `selinuxuser_execheap=off`. Con
`execmod` y `execstack` el aviso también sale al volver a `on`, el valor que ya traían, y su
texto («algunas políticas lo traen activo de serie») admite que depende de la versión de la
política sin afirmar que ponerlo en `on` degrade un estado normal. `selinuxuser_execheap`
tiene su propia clave porque esa frase, propia de `exec_memory`, no le vale: su texto no
habla de un valor de serie.

`preview-boolean` añade `warningKey` solo cuando corresponde (`boolean_warning`); el servicio
QML no admite la vista previa si su clave no es exactamente la que corresponde al booleano y
al valor pedidos (`warningByBoolean`, la misma tabla que `DELICATE_BOOLEANS`): ni la clave de
otro aviso, ni la ausencia de la clave cuando el booleano la exige, ni una clave al poner `off`
o en un booleano no delicado. Lo mismo vale para la vista previa de una sugerencia de
alerta. Para los dos sin `-P` (`session_only`), `build_set_boolean` rechaza el cambio
permanente con `selinux.boolean_session_only`, así que no llega a `set-boolean` ni a la
terminal: guardados, el arranque siguiente quedaría sin poder cargar política (ni cambiar
booleanos o el modo) o sin cargar módulos del núcleo. `preview-apply-alert-fix` tampoco
ofrece como reversión de un cambio permanente el regreso a uno de esos valores, ni ninguna
reversión tras activar `secure_mode_policyload` (bloquea los booleanos y no se puede
desactivar sin reiniciar); `set-boolean` marca esos casos con `canRevert: false` y la página
de booleanos no ofrece «Revertir».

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

El resultado es JSON con `ok`, `messageKey`, `command` (la vista previa),
`previousValue` (el valor leído **antes** de aplicar, para ofrecer la reversión: el mismo
`setsebool` con el valor contrario y el mismo `-P`, siempre como acción nueva con su
propia confirmación; sin `-P` el cambio ya se pierde al reiniciar), `warningKey` (solo en
`preview-boolean` y `preview-apply-alert-fix`, y solo si el booleano es delicado, véase
arriba) y `canRevert`. `canRevert` aparece únicamente como `false` en `set-boolean` (y en
`apply-alert-fix`, que pasa por él) cuando la reversión no se puede ofrecer (la vuelta al
valor anterior guardada con `-P` sería rechazada por `selinux.boolean_session_only`, o
`secure_mode_policyload` bloquea los booleanos y no se puede desactivar sin reiniciar). Solo la
página de booleanos lo lee: entonces descarta `previousValue` y no muestra «Revertir». La página de
avisos no lee `canRevert`: omite «Revertir» porque `preview-apply-alert-fix` ya devuelve
`revert: null` según `can_revert_boolean`. En los demás cambios «Revertir» se ofrece con
`previousValue`.

Tres detalles de ejecución:

- **Transporte con `systemd-run`.** `swayshell.service` tiene `NoNewPrivileges=yes`, que
  impide el `pkexec` (setuid) lanzado directamente desde el servicio. Si existe
  `/usr/bin/systemd-run` (ruta absoluta, como el cortafuegos), el argv validado se lleva dentro de
  una unidad de usuario transitoria: `systemd-run --user --pipe --quiet --collect --wait
  --expand-environment=no -p Type=exec --unit=swayshell-priv-<16 hex>.service
  -p RuntimeMaxSec=<plazo + 5> -p TimeoutStopSec=5 --setenv=… -- <argv validado>`. El
  envoltorio es solo transporte: la vista previa (`command`) sigue siendo `shlex.join` del argv validado
  `[pkexec, setsebool, …]` y lo que se ejecuta es exactamente ese argv tras `--`, sin
  añadir ni quitar nada. Sin `systemd-run` (y en `--terminal`) se ejecuta el argv tal cual.
  El propio cliente `systemd-run --user` necesita `XDG_RUNTIME_DIR` y
  `DBUS_SESSION_BUS_ADDRESS` para llegar al bus de usuario; con solo `LC_ALL` y `LANG`
  fallaría siempre desde `swayshell.service` (`selinux.apply_failed`). Por eso solo el
  argv envuelto se lanza con `COMMAND_ENV` más esas dos variables, tomadas del mismo
  entorno que las `--setenv` y únicamente si existen y no están vacías (no se inventa
  ninguna). Las lecturas (`sestatus`, `getenforce`, `getsebool`) y el argv sin envolver
  siguen con el entorno mínimo `LC_ALL=C`, `LANG=C`. La unidad fija además el idioma con
  `--setenv=LC_ALL=C`, `--setenv=LANG=C` y `--setenv=LANGUAGE=` (vacío): `gettext` (`semanage`
  es Python) lee `LANGUAGE` antes que `LC_ALL` y `pkexec` lo conserva, así que sin vaciarlo la
  salida llegaría en el idioma de la sesión y los analizadores, que solo entienden los
  encabezados en inglés, la rechazarían.
- **Tiempo agotado.** Al vencer el límite se mata el proceso (si no se puede, por
  `PermissionError` o porque ya terminó, no se propaga ningún error y la espera tiene un
  tope). El resultado es `selinux.timeout` con `command` y `previousValue`, y su mensaje
  dice **resultado incierto**: el cambio pudo aplicarse o aplicarse todavía, y hay que
  comprobar el valor actual antes de repetirlo.
- **Orden cortada.** Si la orden se detiene antes de terminar por otra causa (su salida
  supera el límite, una señal termina el cliente o falla la lectura de un proceso ya
  arrancado), tampoco se sabe qué
  llegó a hacer: el resultado es `selinux.interrupted`, igual de **incierto** que el
  tiempo agotado y tratado igual por la interfaz. Nunca se informa como fallo seguro. Lo
  mismo vale si, durante un cambio (booleano, contexto, puerto, reetiquetado, modo o
  corrección de un aviso), el puente muere, responde algo ilegible o falla por dentro:
  `selinux.interrupted`. `selinux.timeout` queda para un plazo que venció de verdad. En
  una lectura no hay cambio en duda y se mantienen `selinux.output_too_large` y
  `selinux.read_failed`.
- **Parada de la unidad (#288).** Matar al cliente `systemd-run` no termina la unidad: el
  `pkexec` seguiría vivo y podría aplicar el cambio después. Por eso cada unidad tiene un
  nombre único (`swayshell-priv-<16 hex>.service`), `RuntimeMaxSec` igual al plazo más 5 s
  y `TimeoutStopSec=5`. El puente ejecuta `/usr/bin/systemctl --user stop <unidad>` solo
  cuando sigue vivo y la orden se corta: vence su propio plazo, la salida supera el límite,
  una señal termina al cliente `systemd-run` o falla la lectura. Si lo que muere es el propio
  puente (la interfaz lo mata al vencer su plazo, que es más largo, o se cierra el shell),
  nadie pide la parada y solo queda `RuntimeMaxSec` como tope de la unidad; además el cliente
  `systemd-run` envuelto no se ata al puente (lleva el entorno propio, sin `die_with_parent`,
  `lib/swayshell/selinux.py:270-273`) y sobrevive a su muerte. Si la parada falla, la unidad y
  el motivo quedan en el diario del sistema. El gestor de usuario no tiene privilegios:
  la parada alcanza lo que corre como el usuario (la unidad que espera la autorización),
  pero **no está comprobado que detenga una orden que ya corre como `root`**, y no se
  relaja Polkit ni se ejecuta nada como `root` para conseguirlo. Tampoco está comprobado
  que no la interrumpa a medias: tras un plazo agotado hay que revisar el estado real.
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
**SELinux › Resumen**, **Booleanos**, **Contextos** y **Avisos**, y **Cortafuegos**
(`FirewallView.qml`). Sustituye a la antigua ventana
solo del cortafuegos y mantiene su propiedad `firewall`, la señal `closed()` y
`openOn(pantalla)`; el segundo argumento elige la página: `openOn(pantalla, "selinux")`
o `"firewall"` (la predeterminada, también sin segundo argumento). La ventana posee la
superficie, las páginas y los servicios; su contenido (barra lateral, pestañas, páginas
y teclado) es `shell/core/SecurityWindowBody.qml`, que no es una ventana y por eso se
prueba por separado.

- Se abre desde el menú de inicio (Seguridad › SELinux o Cortafuegos) o con
  `qs ipc call swayshell open selinux`. La búsqueda global del menú encuentra la entrada
  SELinux también por lo que muestra la ventana (booleanos, contextos, puertos, avisos,
  `setroubleshoot`, en español e inglés); buscar «puertos» encuentra además Cortafuegos.
  `open firewall` conserva su significado; `open security` vuelve a la última sección
  visitada en la sesión (SELinux la primera vez; `openModule()` usa `lastPage`, que
  actualizan `openOn` y `selectPage`). Se ignora mientras la sesión está bloqueada y la
  ventana se cierra al bloquear la pantalla.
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
  cortafuegos: la selección y la visibilidad de la de SELinux nunca dependen del estado del
  cortafuegos. El teclado sí: mientras trabaja cualquier servicio de la ventana, esta lo cede en
  todas las páginas (`keyboardReleased`) para no tapar su aviso de Polkit.
- Teclado: Tab recorre la barra lateral y la página; las flechas arriba y abajo cambian
  de sección y se detienen en los extremos, Intro o Espacio la eligen y Esc cierra (o
  cancela la confirmación abierta en la página). Un clic fuera la cierra. Si `openOn` o
  `selectPage` cambian la página con la ventana abierta, el foco pasa a la entrada de la
  página mostrada, y al salir de una página se cancela su confirmación pendiente. Mientras
  se aplica un cambio de booleano o su terminal pide la clave, la página de booleanos tampoco
  cede la selección (como la del cortafuegos).
- Accesibilidad: los títulos de las páginas son encabezados y, como la política y las
  reglas de puertos, se parten en líneas en vez de recortarse. Cada grupo de opciones tiene
  nombre; los botones repetidos (**Quitar** de una regla de puerto; **Detalles**,
  **Aplicar** y **Copiar** de una sugerencia) dicen sobre qué actúan. Un campo no válido
  muestra debajo el motivo, que es también su descripción accesible. El título y los
  grupos de la barra lateral son también encabezados, y sus entradas se parten en líneas.
- `shell/core/SelinuxService.qml` ejecuta `python3 core/selinux_cli.py summary` solo
  cuando se abre o se cambia a la página de SELinux (o con «Volver a leer»); nunca al
  arrancar la sesión ni al abrir otra página (regla 2). Una respuesta que no tenga
  exactamente la forma del puente (JSON, `ok` booleano, modo conocido, política con el
  formato aceptado, hasta 4096 caracteres) se descarta y se muestra como «No se pudo
  leer el estado de SELinux»; si el puente no responde en 15 s, como tiempo agotado.
  Una respuesta de error solo puede traer una clave de la lista blanca
  `selinux.read_failed`, `selinux.timeout`, `selinux.output_too_large`,
  `selinux.root_unsupported`, `selinux.action_invalid`, `selinux.unavailable`,
  `selinux.boolean_invalid`, `selinux.boolean_unknown`, `selinux.privilege_unavailable`,
  `selinux.apply_failed`, `selinux.boolean_unchanged`, `selinux.boolean_session_only`, las
  de contextos y puertos (`selinux.path_invalid`, `selinux.path_too_long`, `selinux.type_invalid`,
  `selinux.port_invalid`, `selinux.home_type_refused`, `selinux.home_scan_refused`,
  `selinux.context_failed`,
  `selinux.relabel_failed`, `selinux.port_failed`, `selinux.path_symlink`), la de los
  dominios permisivos (`selinux.permissive_read_failed`), la de los cambios guardados de
  los booleanos (`selinux.boolean_local_read_failed`), las de las alertas y el modo
  (`selinux.alerts_missing`, `selinux.alerts_unreadable`,
  `selinux.alert_not_applicable`, `selinux.enforcing_unchanged`, `selinux.mode_failed`),
  las ocho `selinux.preflight.*` y `selinux.interrupted` (las 38 del `ERROR_KEYS` del
  backend; una prueba compara ambas listas); cualquier otra (desconocida, de un texto que
  no es un error, o que no es una cadena) se muestra como `selinux.read_failed`. La misma
  lista la aplica el puente (`error_key()` en `lib/swayshell/selinux.py`, usada por
  `selinux_cli.py`) antes de imprimir el JSON. Tras un tiempo agotado el servicio mata el
  proceso auxiliar, descarta cualquier respuesta tardía y no admite otra lectura hasta que
  el proceso termina; si el
  intérprete no puede arrancar, la lectura acaba como `selinux.read_failed`.
- `shell/core/SelinuxSummaryView.qml` muestra el estado en una tarjeta: **Enforcing**
  (borde verde), **Permissive** (borde amarillo y la pastilla «Solo registro») y
  **Disabled** (borde rojo; explica que la ventana no modifica el arranque). Sin
  herramientas o con un error se muestra el mensaje de la clave `selinux.*`. Con
  SELinux activo figura siempre «Esta interfaz no permite desactivarlo». Solo usa los
  colores de estado de `Theme`. El botón «Comprobar dominios permisivos (autorización)»
  solo lee y «Volver a Enforcing» es el único que cambia algo (véanse «Dominios permisivos
  (`list-permissive`)» y «Avisos de denegaciones: acciones»). El control de actualizar
  vuelve a leer el estado y está desactivado mientras se lee o el proceso auxiliar sigue
  vivo, y también mientras se leen los dominios permisivos (volver a leer el resumen
  terminaría esa lectura, con su aviso de Polkit abierto, sin decir por qué). Mientras
  se vuelve a leer sobre un estado ya mostrado, solo se atenúa el fondo de la tarjeta
  (el texto conserva todo su contraste) y aparece «Leyendo el estado de SELinux…» (el
  estado puede estar desfasado).
- Un control desactivado solo por ahora (`IconButton` con `interactive: false`) conserva
  el foco y el rol de botón y expone «No disponible ahora» como descripción accesible;
  las etiquetas que nunca son un control (reloj de la barra, aviso del módulo) usan
  `staticDisplay` y siguen siendo texto sin foco.

### Booleanos (`SelinuxBooleansView.qml`)

Se llega desde el botón «Ver booleanos» del Resumen o desde la barra lateral (SELinux ›
Booleanos). La lista (`booleans`) se lee solo al abrir la página o con «Volver a leer»;
nunca al arrancar la sesión (regla 2). Muestra el campo de búsqueda, los filtros por
grupo (web, contenedores, virtualización, SSH, archivos, red y otros, deducidos solo del
nombre técnico; solo salen los grupos con algún booleano) y una fila con interruptor por
booleano, con el nombre técnico como etiqueta. La lista se corta a 50 filas y «Mostrar
más» añade otras 50, para que una política con miles de booleanos no construya miles de
filas.

- Pulsar un interruptor **nunca** ejecuta `setsebool`: abre la tarjeta de confirmación
  con la orden exacta (la que devuelve `preview-boolean`, lista para copiar) y el
  selector «Hasta reiniciar» / «Permanente». Cambiar la duración pide otra vista previa y
  descarta la anterior. «Confirmar» solo se habilita cuando la vista previa en pantalla es
  exactamente el cambio pendiente (`previewMatches`: mismo nombre, valor y duración, y una
  orden que cumple la forma `pkexec setsebool [-P] nombre valor`); el servicio también lo
  comprueba antes de lanzar `set-boolean`.
- Al activar un booleano delicado (véase «Booleanos delicados»), la tarjeta muestra además
  su aviso. Con «Permanente» en los que solo duran hasta reiniciar no hay orden que
  confirmar: sale el motivo y se puede elegir «Hasta reiniciar». La tarjeta de la página de
  avisos muestra el mismo aviso al aplicar, seguir o deshacer un cambio de booleano.
- **Cancelar** (botón, Esc, otra página, un cambio ajeno o una lista que deja de ser válida)
  vacía el cambio pendiente y el interruptor vuelve al valor real que informa SELinux.
- La interfaz no se eleva: solo `set-boolean` (el puente) lanza `pkexec setsebool`, y
  Polkit pide la autorización. Mientras un cambio se aplica, ningún otro interruptor
  funciona y la ventana no cede la página. Tras aplicar, bien o mal, la lista se lee de
  nuevo: lo que se muestra es lo que tiene el sistema.
- El resultado usa las claves `selinux.*` del puente: éxito (`selinux.boolean_applied`,
  con «Revertir {nombre} a {valor}», que arma el cambio contrario con la misma duración) o
  el error propio (por ejemplo `selinux.boolean_unchanged`, `selinux.privilege_unavailable`
  o `selinux.timeout` y `selinux.interrupted`, que avisan de que el cambio pudo aplicarse). Solo tras
  `selinux.apply_failed` (el puente no distingue una autorización denegada de una orden que
  falla) aparece «Reintentar en una terminal»; no aparece con los demás errores. Ese botón
  no lanza nada: vuelve a armar la confirmación con una vista previa nueva
  (`preview-boolean`) que muestra la orden exacta y una nota de que se abrirá una terminal;
  solo «Confirmar» ejecuta el mismo cambio con `--terminal`, y únicamente si la vista
  previa coincide con el cambio.
- No se infiere si un valor es persistente: la lista solo sabe el valor en ejecución, y una
  nota lo dice. El filtro «Cambios guardados», las marcas «Cambio guardado»/«Sin cambio
  guardado» y la lectura con `semanage` se describen en «Cambios guardados de los booleanos
  (`list-local-booleans`)».
  Cada booleano conocido muestra una descripción en lenguaje claro
  (`selinux.booldesc_<nombre>`, lista cerrada en `SelinuxBooleans.js` con los mismos
  nombres en `i18n/es.json` e `i18n/en.json`) y su nombre técnico como detalle; uno sin
  descripción muestra solo el nombre técnico. El buscador mira ambos textos, sin
  distinguir mayúsculas ni acentos.
- Teclado y accesibilidad: cada interruptor es una fila enfocable con el nombre del
  booleano; la confirmación recibe el foco al abrirse y Esc la cancela antes de cerrar la
  ventana. El marco de la ventana no pasa de 760 px (ni del 85 % de la altura) y el
  contenido se desplaza dentro; al mover el foco con Tab, la fila enfocada se desplaza a la
  vista. Al abrir la confirmación la página sube al principio para mostrar la tarjeta, y
  al cancelar o aplicar vuelve a la posición anterior (no si se cancela al cambiar de
  página) y el foco regresa al interruptor de origen. Los botones de duración y de
  filtro informan su estado marcado a los lectores de pantalla
  (`Accessible.checked`). Los textos están en `i18n/es.json` y `i18n/en.json` con las
  mismas claves.

La página de booleanos no toca el modo. El servicio solo puede pedir el regreso a
`enforcing` desde `permissive` (`setenforce 1`); no tiene ninguna forma de pasar a
`permissive` ni de desactivar SELinux.

Pruebas: `tests/unit/test_security_window.py` ejecuta quickshell sin pantalla (falla si
no está instalado): vista con los tres modos, sin herramientas, con error y con salidas
inválidas o claves fuera de la lista; indicador de lectura sobre un estado ya mostrado;
tiempo agotado real con un auxiliar lento, fallo de arranque y doble `refresh()`; la
ventana (solo refresca el servicio de su página, bloqueo mientras el cortafuegos trabaja,
`open security` tras visitar el cortafuegos); y el contenido a 640, 819, 820 y 1280 px, las
flechas, Esc, el foco y la confirmación al salir del cortafuegos. La página de booleanos
tiene su propia prueba de ejecución con el servicio real y un auxiliar que nunca
responde: el interruptor vuelve al valor real al cancelar (botón o señal de la tarjeta),
`applyBoolean` rechaza una vista previa que no es la del cambio (otra duración, otro nombre,
una orden con `;`), se aplica exactamente lo previsto, el resultado y «Revertir», el
reintento en terminal (solo tras `selinux.apply_failed`, con vista previa y
confirmación), el estado marcado de los
botones, la altura máxima del marco, el desplazamiento con Tab y el foco al cancelar o
aplicar, las
claves de error (la desconocida pasa a `selinux.read_failed`), la búsqueda, los filtros, el
corte a 50 filas y que una lista que se pierde cancela la confirmación. Otra prueba
comprueba que `errorKeys` cubre todas las claves de `ERROR_KEYS` del backend y que ninguna
falta en `i18n`. El `PanelWindow` no
arranca sin Wayland: la prueba cambia solo el componente de la superficie por un `Item` e
instancia `SecurityWindowBody` aparte. Para el IPC también `tests/unit/test_startmenu.py`
y `tests/unit/test_selinux.py` (lista blanca de claves del puente).

## Contextos de archivos y etiquetas de puertos (backend, PR 5a)

Solo backend y puente: la interfaz llega en el PR 5b. Cambian la política local de
esta máquina, nunca el modo de SELinux, y se piden siempre con una orden exacta que la
interfaz muestra antes de ejecutarla (diseño: `docs/DISENO-SELINUX-FIREWALL.md`, 2.3,
2.4.1, 2.5 y 3.2).

### Qué se puede pedir (gramática cerrada)

- **Regla de contexto de archivos:** una ruta absoluta con el sufijo opcional `(/.*)?`
  (una sola vez, al final) y un tipo de la lista cerrada `httpd_sys_content_t`,
  `httpd_sys_rw_content_t`, `httpd_cache_t`, `samba_share_t`, `public_content_t`,
  `public_content_rw_t`, `user_home_t`, `container_file_t`, `virt_image_t`.
- **Raíces permitidas**, comparadas por componentes: `/srv`, `/mnt`, `/media`,
  `/var/www` y `/home`. La ruta debe quedar estrictamente dentro (una raíz sola, `/srvx`
  o `/var/wwwx` se rechazan). Cada componente usa `[A-Za-z0-9._@+-]` (1 a 255
  caracteres), la ruta tiene como mucho 4096 (y, al crear la regla, la expresión que
  recibe `semanage`, con cada `.` escapado, como mucho 512) y no se admiten `..`, `//`, `/` final,
  espacios, metacaracteres, un `+` justo detrás de un `.` (`.+` es un comodín que casa
  también con `/`: `/srv/.+` etiquetaría todo `/srv`) ni caracteres no ASCII. Nada se
  normaliza: lo que no encaja se rechaza con `selinux.path_invalid`, salvo una expresión de
  más de 512, que se rechaza con `selinux.path_too_long`.
- **Carpetas personales:** ni una carpeta personal entera ni nada oculto dentro de ella
  admite una regla con ningún tipo de la lista, `user_home_t` incluido: ni
  `/home/ana` ni `/home/ana(/.*)?`, ni carpetas ocultas y lo que contienen
  (`/home/ana/.ssh`, `/home/ana/.config/app`) ni archivos ocultos sueltos
  (`/home/ana/.netrc`). Esas rutas tienen etiquetas propias (`ssh_home_t` para las claves
  SSH, `gpg_secret_t` para las GPG) y una regla sobre ellas, o sobre la carpeta personal que
  las contiene, las cambiaría en el `restorecon -R` posterior, con lo que se quitaría esa
  protección y podría romperse el acceso por clave pública. Una carpeta personal ya tiene su
  etiqueta normal y no necesita regla. Se rechaza con `selinux.home_type_refused`, también
  en las soluciones sugeridas por las alertas. Una carpeta concreta y visible
  (`/home/ana/web`) sí se admite. Una regla así que ya exista se puede quitar, pero no se
  ofrece reponerla. La confirmación de cada regla dice quién gana acceso. Sobre el contenido
  personal, que incluye las claves SSH y GPG, mandan los booleanos de los servicios: el
  servidor web lo lee con `httpd_read_user_content`, aunque `httpd_enable_homedirs` esté
  desactivado, y Samba, con `samba_enable_home_dirs`, lo lee, cambia y borra. Esto se sabe
  de cómo es la política; no se ha comprobado sobre un equipo real.
  Dentro de `/home` basta la ruta: `/home/<nombre>` se toma por una carpeta personal y
  cualquier parte oculta se rechaza. Además, al previsualizar, aplicar o revisar una regla
  (nunca al arrancar) el ayudante consulta las cuentas del equipo (todas las de la base del
  sistema, también las de servicio como `ftp` o un usuario `git` con carpeta en `/srv/git`
  y `root`, sin las reservadas `nobody` y sin asignar; no hay umbral de uid ni se lee
  ningún archivo salvo esa base, y los árboles web cuyo dueño es `root` o `apache` no se
  confunden con una carpeta personal porque solo cuenta la carpeta que es la carpeta
  personal de su dueño) y rechaza, con el mismo `selinux.home_type_refused` y con cualquier
  tipo, la carpeta personal de cualquiera de ellas aunque esté anidada (`/home/dominio/ana`) o fuera
  de `/home` (`/srv/ana`), lo oculto que haya dentro de ella y, con `(/.*)?`, una carpeta que
  la contenga (`/srv/grupo(/.*)?` si `/srv/grupo/ana` es una carpeta personal). Las cuentas
  que el sistema no enumera (un servicio de directorio) se reconocen también por el nombre
  que sugiere cada carpeta de la ruta (`ana`, `ana@dominio`, `dominio\ana`) y por quién es el
  dueño de la carpeta, que se preguntan una a una. La ruta y cada carpeta personal se
  comparan tal como están escritas y también con sus enlaces resueltos (`realpath`), de modo
  que `/home` enlazada a `/var/home` no permite saltarse la comprobación. Con `(/.*)?`, si la
  carpeta de la regla existe, el ayudante recorre además lo que hay debajo (sin seguir
  enlaces), pregunta a quién pertenece cada carpeta y rechaza la regla si esta alcanza la
  carpeta personal de su dueño o algo oculto en ella, aunque la carpeta recorrida sea otra de
  esa cuenta (así se reconoce `/srv/grupo/ana` aunque el servicio de directorio no
  enumere a `ana`); el recorrido se detiene en la primera carpeta personal que encuentra,
  porque basta una para rechazar; falla cerrado: si alguna carpeta no se puede leer o
  desaparece mientras se recorre (solo la base puede no existir, y entonces no hay nada
  debajo), si hay más de 20000 carpetas (solo se cuentan carpetas, no archivos) o si el árbol
  tiene más de 16 niveles, la regla se rechaza con `selinux.home_scan_refused`, que dice que
  no se pudieron comprobar las carpetas y no que la ruta sea una carpeta personal. Una baja
  nunca se limita por ese recorrido: la regla antigua se quita y no se ofrece reponerla.
  Sin `(/.*)?` no se recorre nada. En la lista de alertas esa
  consulta se hace una sola vez por actualización de la lista. La interfaz no lee las cuentas,
  así que su filtro solo aplica lo que dice la ruta: si la carpeta es el hogar de una cuenta,
  el rechazo llega al previsualizar y se muestra con su texto en español e inglés. Límites
  que quedan: una cuenta que el sistema ni enumera ni reconoce por ese nombre ni por el dueño
  de su carpeta (por ejemplo, con otro nombre de cuenta y la carpeta aún sin crear) pasa por
  una carpeta visible cualquiera; una carpeta personal que se crea o se asigna después de
  escribir la regla no se ve (se mira al actuar el usuario, no después); el recorrido no
  entra en enlaces ni en carpetas que no existen aún; y una regla
  sobre una carpeta visible con sus subcarpetas (`/home/ana/docs(/.*)?`) abarca también lo
  oculto que haya dentro (`/home/ana/docs/.git`). Revisa la ruta antes de confirmar.
- **`+` y `.` en el patrón de una regla:** `semanage` lee el patrón como expresión
  regular. Un `+` en el patrón (alta y baja de regla) se **rechaza**: `/srv/c++`
  etiquetaría `/srv/cc` y `/srv/my+dir` etiquetaría `/srv/mydir`, no la carpeta elegida.
  En la ruta de un reetiquetado (`restorecon`, que la toma literal) el `+` sigue siendo
  un carácter del nombre. Un `.` sí se admite (`.config`, `v1.2`, `sitio.example.com`):
  la interfaz maneja la ruta literal y solo la orden de `semanage` lleva cada `.`
  escapado como `\.` (`/srv/a.b(/.*)?` se envía como `/srv/a\.b(/.*)?`), de modo que
  no etiqueta `/srv/axb` ni `/srv/a/b`. `restorecon`, la vista previa del reetiquetado y
  la reversión usan la ruta literal, y la baja busca la regla tal como `semanage` la
  guardó (con `\.`).
- **Etiqueta de puerto:** protocolo `tcp` o `udp` (minúsculas), puerto `1`–`65535` o un
  rango `a-b` con `a < b` (sin ceros a la izquierda ni signos) y un tipo de `ssh_port_t`,
  `http_port_t`, `dns_port_t`, `smtp_port_t`, `vnc_port_t`, `syncthing_port_t`.
- **Reetiquetado:** `restorecon` sobre una ruta sin sufijo, `recursive` (`-R`) o
  `single`. Nunca lleva `-v`: con `-v` `restorecon` escribe una línea por archivo y, en
  una carpeta grande, la salida superaría el límite de 256 KiB y el proceso se mataría a
  medias. Si va unido a una regla, la ruta debe estar dentro de la base de la regla.
  El único indicador es `-R`; no se usa `-x` (no cruzar a otro sistema de archivos) a
  propósito: en btrfs, el sistema de archivos por defecto de Fedora, cada subvolumen
  anidado tiene su propio `st_dev` y no aparece en `/proc/self/mounts`, así que `-x` haría
  que `restorecon` se saltara esos subvolúmenes sin avisar (por ejemplo, uno creado por
  el usuario en `/srv` o `/home`, o el almacenamiento btrfs de `podman` sin privilegios en
  `~/.local/share/containers`) y devolviera éxito mientras la confirmación promete
  reetiquetar todo lo que hay dentro. La comprobación previa no detecta esos subvolúmenes.
- **Ventana entre la comprobación y `restorecon`:** la comprobación (enlaces y montajes
  bajo la ruta) y la orden no son atómicas. El orden ya era este y una prueba lo fija: el
  modo se lee primero; el recorrido de la ruta y la lectura de los montajes van los
  últimos, justo antes de lanzar la orden, y otra vez antes del reetiquetado de una regla
  recién aplicada o quitada y del de una sugerencia de Avisos que añade una regla. La
  ventana se estrecha, no se cierra. **Riesgo residual:** en el tiempo que `pkexec` tarda
  en autenticar y arrancar `restorecon`, quien pueda escribir en una carpeta superior de
  la ruta podría sustituir un componente por un enlace simbólico, o montar algo dentro
  de la carpeta, y `restorecon` lo recorrería. `restorecon` no tiene opción para rechazar
  enlaces en la ruta que recibe; aplica la etiqueta que la política da al archivo real al
  que llega, nunca una elegida por el usuario, así que lo peor es que archivos fuera de la
  carpeta pedida recuperen su etiqueta por defecto.

### Órdenes

Todas son argv (nunca una shell). Las que cambian algo llevan `pkexec` con la ruta
absoluta del programa oficial; `systemd-run --user` solo es el transporte: lleva dentro
ese `pkexec` ya completo (el servicio tiene `NoNewPrivileges`), no lo sustituye ni
elude a Polkit.

| Acción | Orden |
|---|---|
| `set-context` | `semanage fcontext -a -t TIPO REGEX` y, si se pide, `restorecon -R RUTA` |
| `remove-context` | `semanage fcontext -d REGEX` y `restorecon -R BASE` (dos pasos) |
| `set-port` | `semanage port -a -t TIPO -p PROTO PUERTO` |
| `remove-port` | `semanage port -d -p PROTO PUERTO` |
| `relabel` | `restorecon [-R] RUTA` |
| `list-local-ports` | `semanage port -l -C` (lectura privilegiada explícita) |
| `list-policy-ports` | `semanage port -l` (lectura privilegiada explícita) |
| `list-permissive` | `semanage permissive -l` (lectura privilegiada explícita) |
| `list-local-booleans` | `semanage boolean -l -C` (lectura privilegiada explícita) |

`REGEX` es el patrón con cada `.` escapado como `\.` (`fcontext_regex` en
`lib/swayshell/selinux.py`); el resto, incluido el sufijo `(/.*)?`, va tal cual.

Las vistas previas (`preview-context`, `preview-port`, `preview-relabel`,
`preview-remove-context`, `preview-remove-port`, `preview-list-local-ports`,
`preview-list-policy-ports`, `preview-list-permissive`, `preview-list-local-booleans`) no
ejecutan nada con privilegios y devuelven `command` (los pasos, uno por línea, con `shlex.join`),
`commands`, y los datos para revertir (`revert`, `revertCommands`). La orden de la
vista previa es exactamente la que se ejecuta. El resultado de un cambio trae la
misma forma más la clave de resultado: `selinux.context_applied`,
`selinux.context_relabeled`, `selinux.context_removed`,
`selinux.context_removed_relabeled`, `selinux.relabel_applied`, `selinux.port_applied`
o `selinux.port_removed`.

### Pasos separados y cambio parcial

`set-context` con reetiquetado y `remove-context` son dos pasos validados por separado.
Si el primero falla, el segundo no se ejecuta (`partial: false`). Si el primero se
aplica y el segundo falla, el resultado trae `partial: true`, la clave del fallo,
`retry` (`{"action": "relabel", "path", "scope": "recursive"}`) y `revert` (en el alta
`{"action": "remove-context", "pattern"}` y nada más, porque esa acción recibe solo el
patrón y decide ella si la carpeta existe; `revertCommands` del alta trae el
`restorecon -R` solo si existe, pero la interfaz debe pedir de nuevo
`preview-remove-context` antes de revertir y mostrar esa vista previa; en la baja
`set-context` con el tipo que tenía, si sigue en la lista cerrada, y con `relabelPath` =
la base si la carpeta existe): la regla ya está puesta (o ya quitada) y no se oculta. Si
el **primer** paso agota su plazo, no se sabe si se aplicó: el resultado es
`partial: true` con `command` y `retry` con la misma acción, que es segura porque la
comprobación previa rechaza el duplicado (alta) o la regla ya ausente (baja). Si había
segundo paso, trae además `relabelRetry` (el mismo reetiquetado recursivo): si el primero
sí se aplicó, repetir la acción se rechaza y el `restorecon -R` que no llegó a correr
solo se reintenta con él. Los plazos son 160 s para una regla y 300 s para un
reetiquetado; el servicio de la interfaz (PR 5b) debe esperar algo más que su plazo.
Un tiempo agotado es `selinux.timeout` («resultado incierto»): el proceso hijo se mata y, si
no se puede matar, no se espera sin límite; además se pide parar la unidad transitoria
(véase «Parada de la unidad»). Una orden cortada antes de terminar es
`selinux.interrupted` y se trata igual.

La salida de los pasos de `restorecon` se vacía y se descarta (no se acumula, no tiene
límite y nunca mata el proceso); la salida de `semanage` sí tiene límite de 256 KiB.

### Comprobaciones previas (`lib/swayshell/selinux_preflight.py`)

Una segunda capa, aparte de los validadores puros, que solo puede rechazar más y que se
repite justo antes de cada paso, porque el sistema pudo cambiar. Nada se ejecuta al
importar ni al arrancar. Solo lee lo que un usuario puede leer y el único programa que
lanza es `getenforce`:

- **Reglas de archivos:** de `file_contexts.local`, `file_contexts.subs` y
  `file_contexts.subs_dist` en `/etc/selinux/POLÍTICA/contexts/files/`, con POLÍTICA =
  `SELINUXTYPE` de `/etc/selinux/config`. Un archivo ausente es «sin reglas»; uno
  ilegible o con otra forma es `selinux.preflight.read_failed` (también un
  `SELINUXTYPE` fuera de la lista cerrada, sin contar comillas ni comentario al final, y
  una regla local de más de 4096 caracteres). El conflicto cubre el mismo patrón (con o
  sin `(/.*)?`), una regla con sufijo que ya cubre la ruta, una regla por debajo (la
  regla es una expresión regular sobre la ruta entera y `.` casa con cualquier
  carácter, también `/`: una regla existente `/srv/w.b` etiqueta `/srv/web`, `/srv/a.b`
  también `/srv/a/b` y `/srv/.+` todo lo que cuelga de `/srv`; dos rutas coinciden si
  algún archivo casa con ambas, y «debajo de» es el sufijo `(/.*)?`. Se decide con un
  producto de autómatas lineales sobre la ruta completa (búsqueda en anchura, sin motor
  de expresiones regulares), así que `w.b` y `we+b`, `v1.2` y `v.12` o `/srv/.+` y
  `/srv/x/y` chocan aunque ninguno case con el otro; una ruta con más de dos `+` en un
  componente, con un `+` que no repite nada o que sigue a un `/`, con un `\` que no
  escapa un `.`, o demasiado larga para el autómata, se da por coincidente. El patrón
  nuevo se compara tal como lo recibe `semanage` (con `\.`), así que `/srv/a.b` no choca
  con una regla `/srv/axb`; las reglas con `+` o con `.` sin escapar solo se leen aquí,
  de reglas ya existentes. Una regla que no es una ruta simple se acota por su comienzo
  literal, que termina antes del componente donde deja de serlo y, si ese componente
  empieza por un cuantificador (`*`, `?`, `{`), también antes del nombre anterior: el
  cuantificador actúa sobre la `/` previa y puede quitarla, así que `/srv/web/*x` casa
  también con `/srv/webx`; si no queda ningún nombre, choca con todo) y una
  base igual o bajo el **origen** de una equivalencia de `subs`/`subs_dist` (con el sufijo
  `(/.*)?`, también un origen que quede debajo de la base); el destino se
  ignora, como hace `semanage`.
- **Reglas de puertos:** decisión: `semanage port -l` y `-l -C` fallan sin privilegios
  porque el almacén de la política (`/var/lib/selinux`) es de root, así que el preflight
  no puede basarse en leerlo como usuario. La interfaz pide las reglas con las acciones
  privilegiadas explícitas `list-local-ports` y `list-policy-ports` (una autorización de
  Polkit cada una, orden visible) y las pasa como argumentos JSON finales (listas de
  `{type, protocol, port}`, validadas de nuevo, como mucho 1024 reglas y 96 KiB cada
  una): el alta (`preview-port`, `set-port`) necesita la local y la de la política, en
  ese orden; la baja (`preview-remove-port`, `remove-port`), solo la local. Lo mismo vale
  para una sugerencia de puerto de una alerta (`preview-apply-alert-fix`,
  `apply-alert-fix`). De la política se envían solo las reglas que comparten algún puerto
  con el nuevo (como mucho 256). Sin las listas necesarias el cambio se rechaza
  (`selinux.preflight.ports_not_loaded`): no se cuenta con que `semanage` rechace un
  duplicado, porque puede modificar la regla existente. Aplicar **no** vuelve a listar,
  para no pedir otra autorización. Las reglas `sctp` y `dccp` se ignoran.
  - El alta es un conflicto si una regla local del mismo protocolo comparte algún puerto
    con la nueva, si la política tiene ese mismo puerto o rango, o si una regla de la
    política comparte algún puerto y su tipo no es uno de los genéricos
    (`reserved_port_t`, `hi_reserved_port_t`, `unreserved_port_t`, `ephemeral_port_t`),
    cuyos rangos cubren los puertos que nadie más tiene.
  - La baja exige una regla local con exactamente ese puerto o rango.
- **Montajes:** `/proc/self/mounts`.

- `selinux.preflight.disabled`: SELinux está desactivado.
- `selinux.preflight.symlink`: algún componente de la ruta es un enlace simbólico (aunque
  sea `/home` o `/srv`).
- `selinux.preflight.path_missing`: la ruta a reetiquetar no existe.
- `selinux.preflight.nested_mount`: hay algo montado dentro de una ruta que se reetiqueta
  con `-R`.
- `selinux.preflight.conflict`: ya hay una regla local con el mismo patrón, con un
  ascendiente con sufijo `(/.*)?` que ya cubre la ruta o por debajo de ella (la nueva la
  ocultaría), la base es igual o está bajo el origen de una equivalencia (con el sufijo
  `(/.*)?`, también si el origen está debajo de la base), o el puerto o
  rango choca con una regla local o de la política (ver «Reglas de puertos»).
- `selinux.preflight.ports_not_loaded`: falta la lista de reglas de puertos que la
  comprobación necesita.
- `selinux.preflight.rule_missing`: la baja pide una regla local que no existe (de
  archivos, solo las de «all files»).
- `selinux.preflight.read_failed`: una lectura falló, venció el plazo, se cortó la
  salida o una línea no se pudo interpretar; si no se puede observar el sistema, el
  cambio no sigue.

La reversión solo se ofrece si el tipo que tenía la regla está en la lista cerrada.

### Puente

`selinux_cli.py` añade las acciones de la tabla y de las vistas previas, con su número
exacto de argumentos (cualquier otro es `selinux.action_invalid`; los JSON de reglas de
puertos son los únicos argumentos opcionales: `set-port` y `preview-port` necesitan los
dos, y con menos responden `selinux.preflight.ports_not_loaded`; si alguno no es una
lista exacta, se rechaza antes de ejecutar nada). El modo terminal admite
`set-boolean`, `set-context`, `set-port`, `relabel`, `remove-context` y `remove-port`,
imprime todos los pasos y luego el mensaje traducido; rechaza las lecturas (`list-*` y
`check-label`), las vistas previas, un idioma que no sea `es` o `en`, la ausencia de
terminal y a root.

### Pruebas

`tests/unit/test_selinux.py` (validadores, constructores, ejecución con un ejecutor
inyectado, plazos, paso 2 que no corre, cambio parcial, puente) y
`tests/unit/test_selinux_preflight.py` (las lecturas, con `run`, `lstat`, `read_text` y
`read_mounts` inyectados).

## Interfaz de contextos y puertos (PR 5b)

Página «Contextos» de la ventana de Seguridad (SELinux › Contextos), con dos pestañas:
Archivos y Puertos. La forman `SelinuxContextsView.qml` (la vista),
`SelinuxContextsService.qml` (el servicio, aparte de `SelinuxService.qml`) y
`SelinuxContexts.js` (las reglas que la interfaz repite del backend para validar antes
de pedir nada y para comparar la vista previa). La ventana la registra en `pages`
(`contexts`), la guarda en `lastPage` y, mientras se aplica un cambio, no cede la página
ni da el teclado (Polkit lo necesita). Nada se lee al abrirla: no hay lectura inicial.

### Formularios y confirmación

- **Archivos**: añadir una regla (ruta, «Incluir todo lo que hay dentro», uno de los 9
  tipos y, si se quiere, reetiquetar al guardar), quitar una regla por su patrón exacto y
  reetiquetar una ruta (recursivo o solo ella). La interfaz solo aplica la gramática
  cerrada del backend: un campo con texto que el puente rechazaría se marca como no
  válido y su botón no se habilita. Si la ruta ya se escribe con el sufijo `(/.*)?`, se
  usa tal cual y no se le añade otro: «Incluir todo lo que hay dentro» se muestra
  marcado pero desactivado (conserva el foco y expone «No disponible ahora») y una nota
  explica por qué; si la ruta no es válida no se fija nada: la opción vuelve a lo que
  eligió el usuario, queda libre y sin nota, y solo se muestra el error del campo. Al
  reetiquetar al guardar, la ruta de reetiquetado es la carpeta base sin el sufijo.
- **Puertos**: añadir una regla (TCP o UDP, puerto o rango, uno de los 6 tipos) y quitar
  una regla de la lista cargada. La lista de reglas locales no se lee sola: el paso
  explícito «Cargar personalizaciones completas (autorización)» pide la vista previa de
  `list-local-ports` y, solo si se confirma, lo ejecuta con Polkit. La lista cargada se
  pasa como argumento JSON de `set-port` y `remove-port`, tanto en la vista previa como
  al aplicar; el alta añade después las reglas de la política que comparten algún puerto
  (hay que cargar también «los puertos de la política»). Sin las listas necesarias, el
  alta y la baja se rechazan con `selinux.preflight.ports_not_loaded`. Hay búsqueda y
  «Limpiar búsqueda»; la lista se corta a 50 filas y «Mostrar más» añade otras 50.
- Ningún formulario ejecuta nada: «Revisar cambio» abre la tarjeta de confirmación con la
  orden exacta que devuelve la vista previa (`preview-set-context`, `preview-remove-port`,
  etc.), lista para copiar, y la nota de que el sistema pedirá autorización. «Confirmar»
  solo se habilita si la vista previa en pantalla es exactamente el cambio pendiente
  (`previewMatches`: mismo patrón, tipo y ruta, y órdenes con la forma
  `pkexec semanage|restorecon …` que corresponde a ese cambio); el servicio lo comprueba
  de nuevo antes de lanzar la acción. La interfaz nunca se eleva ni ejecuta `pkexec`:
  solo el puente lo hace. No hay forma de desactivar SELinux.

### Plazos, parcial, reintento y reversión

- Plazos del lado de QML: 160 s por regla y 300 s por reetiquetado (los de `semanage` y
  `restorecon` del backend), más 30 s de margen (incluidos los 20 s que puede tardar el
  auxiliar tras vencer el plazo: 5 s para recoger al cliente cortado, hasta 10 s para
  parar la unidad y 5 s para recoger esa orden). Cada plan lee antes el modo con
  `getenforce` (hasta 10 s): el margen incluye la primera lectura y una acción de dos
  pasos suma además la segunda, y la eliminación de una regla con reetiquetado una más
  (190 s una regla, 330 s un reetiquetado, 500 s una regla con reetiquetado y 510 s su
  eliminación; 200 s eliminar una regla sin carpeta que reetiquetar). La carga de puertos
  espera 105 s y el arreglo de una alerta con regla de archivos 505 s.
  `tests/unit/test_selinux_deadlines.py` suma el peor caso de cada petición a partir de
  las órdenes que el código ejecuta. Si vence el plazo, el resultado es parcial: el
  cambio pudo aplicarse y se ofrece reintentarlo.
- Un resultado parcial (`partial`) muestra su aviso y, según lo que devuelva el puente,
  «Intentarlo de nuevo» (`retry`) o «Reetiquetar de nuevo» (`relabelRetry`: la regla ya
  está y falta el reetiquetado). Ninguno ejecuta nada: arman la confirmación y piden otra
  vista previa.
- «Deshacer este cambio» usa `revert`/`relabelPath` del resultado y también pasa por una
  vista previa nueva (deshacer una regla de archivos pide `preview-remove-context`).
  Deshacer un cambio de puertos necesita las listas cargadas (la local y, si la
  reversión vuelve a añadir la regla, también la de la política) y, si faltan, lo
  explica. Un reetiquetado no tiene reversión.
- Límite al quitar un puerto: la reversión pasa la misma comprobación que un alta, así
  que volver a añadir la regla quitada se rechaza (`selinux.preflight.conflict`) si la
  política usa ese mismo puerto o rango, o uno que lo solape con un tipo no genérico, o
  si otra regla local comparte algún puerto (por ejemplo, una local `ssh_port_t` en
  8080/tcp sobre `http_cache_port_t`). La confirmación de la baja lo avisa antes; no lo
  calcula, porque una regla local puede ocultar la de la política para el mismo puerto.
- Un plazo agotado sin respuesta (o de una sola orden del puente: `set-port`,
  `remove-port`, `relabel`), un puente que termina con salida anómala (cierre brusco,
  código distinto de 0) o una respuesta ilegible o de otra forma no son un fallo simple:
  el cambio pudo aplicarse. El mensaje es `selinux.timeout`
  solo si venció un plazo y `selinux.interrupted` en los demás casos. Se trata como
  incierto (`markUncertain`): resultado parcial con la misma acción para reintentar, se
  borran las listas de puertos cargadas y se conserva la reversión. Añadir o quitar un
  puerto pide cargarlas de nuevo (`selinux.ctx_retry_ports_note`) y su botón no se
  habilita hasta entonces. Si el cambio tenía reetiquetado (regla con ruta o baja de dos
  pasos), también se ofrece «Reetiquetar de nuevo». La lectura de reglas
  (`list-local-ports`) no cambia nada y sigue siendo un fallo simple.
- Un `relabelRetry` solo se acepta si su ruta es la base de la regla o está por debajo
  (`retryMatches`): una ruta ajena, un prefijo textual (`/srv/webextra`) o un ascendiente
  se descartan.
- El resultado usa las claves de `errorKeys` (las mismas 38 que `ERROR_KEYS`) o la de
  éxito exacta de la acción; cualquier otra pasa a la clave genérica de la acción. Los
  textos están en `i18n/es.json` y `i18n/en.json` con las mismas claves.

### Reintento en una terminal

- Tras un fallo del propio comando (`selinux.context_failed`, `selinux.relabel_failed`,
  `selinux.port_failed` o `selinux.privilege_unavailable`) aparece «Reintentar en una
  terminal». No aparece tras un éxito, un resultado parcial o incierto, un rechazo previo
  ni al leer las reglas. El botón solo arma la confirmación: pide una vista previa nueva
  (con las listas de puertos cargadas, si la acción las lleva) y una nota de que se abrirá
  una terminal.
- Solo «Confirmar», con la vista previa en pantalla igual al cambio
  (`previewMatches`), llama a `retryInTerminal`: `systemd-run --user` con la terminal
  del tema y `selinux_cli.py --terminal <idioma> <acción> …`, con las mismas
  claves de texto que los booleanos (`selinux.retry_terminal`, `selinux.terminal_note`).
  Se ejecuta como el usuario y no se eleva: la autorización la pide el puente en la
  terminal. Mientras está abierta, la ventana se oculta, no cede la página y se rechaza
  cualquier otra acción.
- Al cerrarse, la página no supone qué pasó (`selinux.ctx_terminal_done`). Si el cambio
  era de puertos, el aviso es `selinux.ctx_terminal_done_ports` y además se borran las
  listas cargadas (la local y la de la política): hay que volver a cargar la local para
  quitar una regla, y las dos para añadirla.

### Acceso directo a Cortafuegos

Cada regla de puerto con un puerto único muestra «Abrir N/proto en Cortafuegos». Solo
cambia a esa página y rellena el formulario de puerto (`prefillPort`); no confirma nada
ni llama a una acción del cortafuegos: la zona y la orden exacta se revisan y confirman
allí. Los rangos no tienen enlace.

### Qué no hace todavía

- Las lecturas de solo lectura (reglas locales de archivos, etiqueta de una ruta y puertos
  de la política) se añaden en el PR 5c, más abajo.

### Pruebas

`tests/unit/test_security_window.py` (quickshell sin pantalla): navegación y bloqueo de la
página, vista previa obligatoria antes de aplicar, rechazo de una vista previa que no es
la del cambio, reglas de puertos como argumentos finales, plazos de 160 y 300 s,
reversión, reintentos (también tras un plazo agotado y con la ruta de reetiquetado
comprobada), reintento en terminal, enlace a Cortafuegos, claves de error, paridad de
`i18n` y que las vistas nuevas solo usan colores del tema.

## Lecturas de contextos y puertos (PR 5c)

Cubre los tres huecos de `docs/DISENO-SELINUX-FIREWALL.md` (§2.3). Las tres lecturas se
ejecutan solo con una acción explícita del usuario: abrir la página no lee nada.

### Reglas locales de archivos (`list-file-rules`)

Lee sin privilegios `file_contexts.local` de la política activa
(`/etc/selinux/POLÍTICA/contexts/files/`, con POLÍTICA = `SELINUXTYPE` de
`/etc/selinux/config`, la misma que usa la comprobación previa; no se fija `targeted`) con
el mismo lector y el mismo analizador que la comprobación previa (`read_local_rule_list` y
`_local_rule_lines` en `selinux_preflight.py`) y devuelve cada regla como patrón, tipo de
archivo y contexto. No ejecuta ningún programa.

- Límites: 512 reglas, 512 caracteres (puntos de código) por patrón y 256 por contexto;
  pasarse de uno responde `selinux.output_too_large` y no se recorta nada. Una línea con
  otra forma, un patrón que no empieza por `/`, un carácter de control o un contexto fuera
  de la gramática de SELinux responde `selinux.preflight.read_failed`. La interfaz exige lo
  mismo de cada regla (`validFileRules`: patrón que empieza por `/`, imprimible, hasta 512
  caracteres contados por punto de código, no por unidad UTF-16) y rechaza la lista entera
  si una no lo cumple. Si el archivo no existe, la lista está vacía.
- `fileType` es `all` o el indicador de la regla (`--`, `-d`, ...).
- Tamaño máximo de la respuesta: el ayudante imprime el JSON con `ensure_ascii`, así que un
  carácter fuera del plano básico ocupa 12 (dos escapes `\uXXXX`). La interfaz calcula su
  límite (`fileRulesResponseLimit` en `SelinuxContexts.js`) con las mismas cotas, 512 ×
  ((512 + 256) × 12 + 64) + 1024 = 4752384 caracteres, y no con un número redondo que una
  lista válida pueda superar; las pruebas imprimen la peor lista posible y comprueban que
  cabe.
- La interfaz muestra «Cargar reglas», una búsqueda y «Mostrar más».

### Etiqueta de una ruta (`check-label`)

Ejecuta `matchpathcon` (paquete oficial de Fedora `libselinux-utils`, ruta absoluta de
una lista cerrada, sin `PATH`) como el usuario, dos veces y siempre con `-N` (contextos
sin traducir): `-N -n RUTA` para la etiqueta que debería tener y `-N -V RUTA` para
compararla con la actual.

- La ruta se valida igual que en las demás acciones (`validate_path`: bajo una raíz
  permitida, sin `..` ni patrones, por lo que nunca empieza por `-`). Antes de ejecutar
  nada se rechaza una ruta o unos argumentos incorrectos.
- Ningún enlace simbólico en la ruta: `matchpathcon -V` resuelve la ruta real antes de leer
  la etiqueta del disco y la regla, mientras que `-n` y el `should be` de `-V` buscan la
  ruta tal como se escribió; con un enlace en cualquier carpeta de la ruta (por ejemplo
  `/srv/www` → `/data/www`) la interfaz mostraría `match` con una etiqueta esperada que no
  es la que `restorecon` aplicaría. Por eso, antes de ejecutar nada, se lee cada componente
  de la ruta sin seguir enlaces (`lstat`, el mismo lector inyectable de la comprobación
  previa: `check_no_link` en `selinux_preflight.py`) y, si alguno es un enlace, se responde
  `selinux.path_symlink` («usa la ruta real») sin ejecutar `matchpathcon`. Un componente
  que no existe termina el recorrido sin error (el resultado es `unknown`, como antes) y
  uno que no se puede leer es `selinux.read_failed`. La interfaz muestra el mensaje como
  cualquier otro error de la comprobación.
- Resultado: `match`, `mismatch` o `unknown` (la etiqueta del disco no se pudo leer, por
  ejemplo porque la ruta no existe o no se puede leer), con la etiqueta esperada y, solo en
  `mismatch`, la actual. En `match` no se devuelve la etiqueta actual: `matchpathcon -V`
  compara sin el usuario SELinux, así que la del disco puede diferir de la esperada en ese
  campo; la interfaz solo pinta la esperada. Cada ejecución tiene un plazo de 10 s y una
  salida limitada a 4096 bytes.
- La línea de `-V` solo puede ser una de cuatro formas exactas (las de `matchpathcon.c` de
  libselinux), cada una con su código de salida: `RUTA verified.` con código 0 (`match`) y,
  con código 1, `RUTA has context ACTUAL, should be ESPERADA` (`mismatch`),
  `actual context unknown: MOTIVO, should be ESPERADA` y `RUTA error: MOTIVO` (ruta
  inexistente o ilegible, `ENOENT` o `EACCES`; las dos últimas son `unknown`). El motivo
  debe ser texto imprimible de hasta 128 caracteres; la `ESPERADA` de la línea debe ser la
  de `-n`, y una etiqueta actual igual a la esperada no es un `mismatch`. Un código distinto
  de 0 y 1, `verified` con código 1, cualquier otra forma con código 0, un plazo agotado, una
  salida cortada o un fallo al lanzar el programa son `selinux.read_failed`,
  `selinux.timeout` o `selinux.output_too_large`; nunca un resultado.
- La interfaz solo muestra el resultado, y también el fallo, de la ruta escrita: una
  respuesta que llega después de cambiar el campo se ignora y un mensaje de error deja de
  verse al editar la ruta (`labelMessagePath`).
- Se añade `matchpathcon` a `scripts/install.sh` (paquete `libselinux-utils`) y a la
  lista de programas aprobados de `tests/unit/test_project_rules.py`.

### Puertos de la política (`list-policy-ports`)

`semanage port -l` necesita privilegios, así que usa el patrón explícito de
`list-local-ports`: `preview-list-policy-ports` muestra la orden exacta, el usuario
confirma y solo entonces se ejecuta `pkexec semanage port -l` con Polkit. La interfaz
no se eleva nunca ni lo hace por su cuenta.

- La interfaz muestra una fila por puerto o rango (`tipo`, protocolo, puerto), no una fila
  por tipo con todos sus puertos agrupados como sugiere `docs/DISENO-SELINUX-FIREWALL.md`
  (§2.3): `semanage port -l` agrupa por tipo y aquí se desagrupa para poder buscar y
  mostrar de forma acotada. Es una diferencia deliberada con el diseño.
- Hasta 4096 reglas; el resultado se guarda aparte de las reglas locales
  (`policyPorts` frente a `localPorts`), de modo que no las sustituye ni las mezcla. El
  límite de la respuesta (`policyPortsResponseLimit` en `SelinuxContexts.js`) sale de las
  mismas cotas, con 12 caracteres por carácter del tipo como en las reglas de archivos:
  4096 × (128 × 12 + 128) + 1024 = 6816768; la peor lista válida (4096 reglas con el tipo
  más largo) ya superaba los 524288 que se aceptaban antes.
- Plazo de 75 s más margen (105 s en la interfaz). Si falla, se usa la clave de error
  `selinux.preflight.read_failed`.
- La interfaz muestra la nota, «Cargar puertos de la política», búsqueda y «Mostrar más».
  La lista se usa además para comprobar cada puerto que se añade (ver «Reglas de
  puertos»). Al añadir un puerto desde la página se conserva y se actualiza, como la local;
  al quitarlo se descarta (la local se conserva actualizada). Las dos se descartan tras un
  resultado incierto, un intento en la terminal o un cambio de puerto lanzado desde Avisos.

### Dominios permisivos (`list-permissive`)

`semanage permissive -l` también lee el almacén de la política, que solo puede leer root, así
que usa el mismo patrón explícito: `preview-list-permissive` muestra la orden exacta, el
usuario confirma en la tarjeta de la página «Resumen» y solo entonces se ejecuta
`pkexec semanage permissive -l` con Polkit. Nada lo lee al abrir ni por sondeo, y la
interfaz no añade ni quita nunca un dominio permisivo.

- El resultado es una lista de `{name, kind}` (`kind`: `builtin` o `custom`, según el
  encabezado de la salida). Hasta 1024 dominios; más es `selinux.output_too_large`.
- La tarjeta del resumen enseña el resultado: el aviso con el número de dominios
  (`selinux.permissive_warning`, que recuerda que SELinux solo registra sus infracciones aunque
  esté en Enforcing) y la lista, cada dominio con su origen (`selinux.permissive_kind_builtin`:
  incluido en la política; `selinux.permissive_kind_custom`: personalizado), o
  `selinux.permissive_none` si la lectura fue correcta y no hay ninguno. Los textos existen en
  español y en inglés con las mismas claves.
- Una lectura que falla, que se interrumpe o cuya salida no se entiende es
  `selinux.permissive_read_failed` y nunca se muestra como «ninguno»; solo una lista vacía y
  correcta dice que no hay dominios permisivos. Las claves que el puente puede responder a esta
  lectura son seis: `selinux.root_unsupported` (se ejecuta como root: `_require_user`),
  `selinux.privilege_unavailable` (falta `pkexec` o `semanage` en rutas oficiales:
  `_privileged_tools`), `selinux.timeout`, `selinux.output_too_large`,
  `selinux.permissive_read_failed` (la orden falló o se cortó, o su salida no se entiende:
  `list_permissive` y `parse_permissive_domains`) y `selinux.read_failed` (cualquier excepción
  inesperada o clave desconocida en `main` de `selinux_cli.py`). La interfaz (`failPermissive`)
  deja pasar tal cual `selinux.root_unsupported`, `selinux.privilege_unavailable`, `selinux.timeout` y
  `selinux.output_too_large`, que son causas que la persona puede reconocer y atender; cualquier
  otra clave (por ejemplo `selinux.read_failed`) se muestra como `selinux.permissive_read_failed`.
  Lo mismo vale para la vista previa de la orden (`failPermissivePreview`, también cuando vence su
  plazo de 30 s): las dos usan la misma traducción (`permissiveReadFailureKey`). El texto de
  `selinux.permissive_read_failed` recoge solo las causas que quedan, y es neutro porque la vista
  previa de la orden también lo usa y no pide autorización: salida no entendida y autorización no
  concedida, esta última solo «si se pedía».
- La espera entre servicios la aplican las vistas, no el servicio: `armPermissive` y `confirmRead`
  (`SelinuxSummaryView.qml`) esperan mientras `windowWorking` dice que **otro** servicio de la
  ventana tiene un aviso de Polkit abierto. Si el servicio de SELinux está ocupado con algo que no es la
  vuelta a Enforcing (un booleano, una solución de Avisos o su terminal; por ejemplo, tras cerrar la ventana
  y abrir de nuevo el Resumen), la página muestra el mismo aviso de espera (`otherOperation`), una sola vez
  aunque coincida con `windowWorking`; la vuelta a Enforcing en curso ya lo dice en su propia línea.
  `requestPermissivePreview` y `loadPermissive`
  (`SelinuxService.qml`) solo miran su propio servicio (otra lectura o vista previa de dominios,
  un cambio, una solución o su terminal) y no saben nada del cortafuegos ni de contextos.
- Plazo de 75 s en el puente y 105 s en la interfaz (`permissiveTimeoutMs`); la vista
  previa tiene 30 s. Cerrar la ventana (`stopReads`) detiene la vista previa, pero no mata
  la lectura: se descarta su respuesta (`permissiveDiscarded`) y el servicio sigue ocupado
  hasta que el proceso termina solo (95 s como máximo, el peor caso del ayudante: 75 s de
  la orden más la parada de su unidad; a los 105 s, el plazo de la interfaz, esta lo corta
  sin avisar). El aviso de Polkit vive en una unidad de `systemd-run --user` que matar el
  proceso no detiene, y si se soltara antes la ventana reabierta podría abrir un segundo aviso.
- Si la ventana se cierra mientras `pkexec` espera la autorización, la unidad no se detiene al
  cerrarla: termina solo al cumplirse su propio límite. Mientras el puente siga vivo (cerrar la
  ventana no lo mata), su plazo de 75 s corta la orden y pide la parada de la unidad. Si lo que
  desaparece es el propio puente (se cierra el shell, o la interfaz lo corta a los 105 s), nadie
  pide la parada: queda solo `RuntimeMaxSec` (75 s + 5 s = 80 s, `privileged_unit.unit_flags`), porque
  `wrap_privileged` lanza el cliente `systemd-run` con su entorno propio, sin `die_with_parent`
  (`lib/swayshell/selinux.py`, `run_argv`), y sobrevive a la muerte de su padre. Hasta entonces
  `pkexec` sigue esperando y, si la autorización se concede en ese intervalo, la orden de solo
  lectura se ejecuta y su salida se descarta.
- La lista leída no se conserva: se olvida (con su lectura, su vista previa y la tarjeta de
  confirmación abierta) al cerrar la ventana, al pulsar Actualizar, al volver a Enforcing y
  cada vez que el resumen se vuelve a leer (`open selinux` con la ventana ya abierta o al elegir
  la página); lo hace `SelinuxService.refresh()`, así que ninguna lectura del resumen puede
  dejarla. Si la lectura sigue en marcha no se mata: se descarta su resultado y la ventana la
  sigue contando como ocupada hasta que termina. Leerla otra vez pide de nuevo la autorización.
- Un solo aviso de Polkit a la vez dentro de la ventana, con un único criterio para todo lo que
  puede abrir uno (un cambio, una lectura con autorización o una terminal que pide la contraseña
  de sudo): espera mientras **otro** servicio de la ventana tiene un aviso abierto, sea cual sea la
  página que se vea. Su propio servicio ya lo cuenta el `busy` de cada vista; lo de los demás
  se lo pasa la ventana como `windowWorking`. Quienes tienen un aviso son: el servicio de SELinux
  (un booleano, una solución, el regreso a Enforcing, su terminal y la lectura de dominios
  permisivos), el de contextos (cambios y su terminal), el cortafuegos (`firewallAuthorizing`:
  `status-auth`, los cambios y su terminal; las lecturas de estado, conexiones y registros no
  piden Polkit y no cuentan) y la terminal que instala el paquete de Avisos
  (`installTerminalRunning`). Cada página espera a los demás: resumen y booleanos a
  `otherServicesWorking` (contextos, cortafuegos, terminal de instalación); contextos a
  `contextsBlocked` y cortafuegos a `firewallBlocked` (además, a SELinux); Avisos a
  `alertsBlocked` (cortafuegos y terminal de instalación; sus soluciones corren en SELinux y
  contextos y las cubre su propio `busy`). Incluye las terminales que instalan un paquete
  (`openTerminal` del cortafuegos y el botón de Avisos): esperan a todo lo anterior y a la
  lectura de dominios permisivos (`permissiveBusy`). Esto se mantiene aunque un clic fuera
  cierre la ventana mientras esos servicios aplican (el clic solo se ignora mientras una
  terminal pide la contraseña) y `open ...` la vuelva a abrir. Lo que no pide autorización no
  espera a los demás: la recarga de la lista de booleanos (`getsebool`, como el usuario) solo
  la frena el servicio de su propia página (`ownBusy`), no `windowWorking` ni `permissiveBusy`.
  Mientras los controles de una página esperan por esa causa, la página lo dice con un aviso
  visible (`AuthorizationNotice`, clave `security.authorization_wait`): «Hay otra operación de
  esta ventana en curso que puede estar esperando una autorización…». Lo muestran el resumen
  (por `windowWorking` u `otherOperation`; su propia lectura ya tiene estado), los booleanos, Avisos, contextos y
  el cortafuegos (por `permissiveBusy` o `windowWorking`) y la tarjeta del paquete que falta,
  junto al botón de su terminal (`terminalBlocked`). Un control desactivado nunca queda sin motivo.
- La lectura de dominios permisivos tiene dos estados, y cada uno cierra cosas distintas:
  - mientras se lee (`permissiveLoading`) su aviso está abierto: la página «Resumen» queda
    bloqueada (no se puede elegir otra página, `pageLocked`), «Actualizar» queda desactivado y
    `open selinux` con la ventana abierta en esta página no vuelve a leer el resumen, porque eso
    descartaría la lectura con su aviso abierto;
  - mientras el proceso de una lectura descartada no ha terminado (`permissiveRunning`) el
    resumen **sigue usable** y puede leerse otra vez (`SelinuxService.refresh()` no abre ningún
    aviso nuevo), pero no empieza nada que pida autorización: «Comprobar dominios permisivos» y
    «Volver a Enforcing» quedan desactivados (el primero dice «Aún termina una lectura anterior»,
    no «sin leer»), la confirmación abierta tampoco puede ejecutarse y los demás cambios de la
    ventana esperan, porque el aviso de Polkit de esa lectura puede seguir abierto.
  En ambos estados los demás cambios de la ventana no empiezan: los de SELinux (booleanos y
  soluciones de Avisos) los rechaza `SelinuxService`, y los de contextos, puertos, soluciones de
  puerto de Avisos, cortafuegos y las terminales de instalación los desactivan sus vistas
  (`permissiveBusy`, que fija la ventana). Al terminar la lectura todo vuelve.
- El teclado (`keyboardReleased`) lo cede la ventana en cualquier página mientras trabaje algún
  servicio que pueda pedir autorización: SELinux, contextos, la lectura de dominios permisivos
  (incluido el proceso de una lectura descartada) y el cortafuegos. Del cortafuegos cuenta todo
  (`firewallWorking`) solo en su propia página, donde sus lecturas están a la vista y la página
  queda bloqueada; en las demás solo mientras puede pedir autorización (`firewallAuthorizing`),
  porque sus lecturas de estado, conexiones y registros no piden Polkit. Así, al reabrir la
  ventana en otra página mientras un servicio aplica un cambio con Polkit, su aviso no queda
  tapado. Solo cubre los avisos de esta ventana: otros programas del sistema pueden abrir avisos
  propios.
- No pasa por el asistente de terminal. Pruebas: `tests/unit/test_selinux_permissive.py` y las
  pruebas QML de `tests/unit/test_security_window.py` (traducción de claves, lista y vista previa).

### Cambios guardados de los booleanos (`list-local-booleans`)

`semanage boolean -l -C` lee el almacén de la política, que solo puede leer root, así que usa
el mismo patrón explícito que los dominios permisivos: `preview-list-local-booleans` muestra la
orden exacta, el usuario la confirma en la página «Booleanos» (la tarjeta se abre con el botón
«Cargar personalizaciones completas (Polkit)» o con el filtro «Cambios guardados» si aún no se
leyó; en ambos casos hace falta pulsar «Confirmar») y solo entonces se ejecuta
`pkexec semanage boolean -l -C` con Polkit. Nada lo lee al abrir ni por sondeo, y la interfaz
no cambia ningún booleano con esta lectura.

- El resultado es la lista ordenada de nombres (`names`) de los booleanos con una personalización
  guardada en el almacén de la política (`setsebool -P` o `semanage boolean -m`; también sale
  la guardada con el mismo valor que el de serie). Hasta 2048; más es
  `selinux.output_too_large`. Un nombre que no cumple el formato de un booleano hace fallar toda
  la lectura (`selinux.boolean_local_read_failed`).
- `semanage boolean -l -C` solo lista los cambios guardados en el almacén de la política (los hechos
  con `-P`, «Permanente»). Un cambio temporal («Hasta reiniciar», `setsebool` sin `-P`) no aparece:
  por eso las marcas se llaman «Cambio guardado» y «Sin cambio guardado» (nunca «Por defecto») y la
  nota, la confirmación y el mensaje de lista vacía dicen que los cambios temporales no se incluyen.
- Tras la lectura, cada fila añade junto al nombre técnico «Cambio guardado» o «Sin cambio
  guardado», el filtro «Cambios guardados» muestra solo los de la lista y una nota dice cuántos hay;
  la nota y la píldora cuentan los mismos: los nombres de la lectura que están en la lista. Antes de
  la lectura el filtro no afirma nada: ni «0» ni una lista vacía, solo que no se ha consultado. Una
  lista vacía y correcta dice que ninguno tiene un cambio guardado (`selinux.booleans_local_none`).
- Mientras la tarjeta de confirmación de la lectura está abierta no se puede armar un cambio de
  booleano (`canChange`, `arm()`): habría dos tarjetas a la vez.
- Una lectura que falla, se interrumpe o cuya salida no se entiende es
  `selinux.boolean_local_read_failed` y nunca se muestra como «ninguno». La interfaz
  (`localBooleansReadFailureKey`) deja pasar tal cual `selinux.root_unsupported`,
  `selinux.privilege_unavailable`, `selinux.timeout` y `selinux.output_too_large`; cualquier otra
  clave se muestra como `selinux.boolean_local_read_failed`. Lo mismo vale para la vista previa.
- Las marcas se descartan al volver a cargar los booleanos, al refrescar el resumen y al cerrar la
  ventana (`forgetLocalBooleans`), y la tarjeta de confirmación se cancela al salir de la página,
  con Esc o si cambia el estado. Una lectura descartada no se mata: el servicio sigue ocupado hasta
  que su proceso termina.
- Un solo aviso de Polkit a la vez: esta lectura espera mientras un cambio, una acción, la terminal
  o la lectura de dominios permisivos tienen el suyo, y todos ellos esperan mientras esta lo tiene
  (`localBooleansLoading`, `localBooleansRunning`, incluidos en `permissiveBusy` de la ventana).
- Plazo de 75 s en el puente y 105 s en la interfaz (`localBooleansTimeoutMs`); la vista previa, 30 s.
- No pasa por el asistente de terminal. Pruebas: `tests/unit/test_selinux_local_booleans.py`.

### Plazos de la interfaz

`list-file-rules` y `check-label` se ejecutan como el usuario con su propio proceso y plazo
(30 s) en `SelinuxContextsService.qml`, de uno en uno y separados del proceso de cambios.
Un plazo agotado se muestra con `selinux.timeout`.

### Pruebas de las lecturas

`tests/unit/test_selinux.py` (`ReadOnlyContextTests` y el puente): reglas, etiquetas
coincidentes, distintas y desconocidas, rechazo de rutas y argumentos, que nada se
ejecute con privilegios y que el asistente de terminal no las acepte.
`tests/unit/test_security_window.py` (quickshell sin pantalla): nada se lee al abrir,
una lectura a la vez, resultado solo para la ruta escrita, respuestas incorrectas,
límites, plazo agotado, vista previa y confirmación de los puertos y que se guardan aparte
de las reglas locales.

## Avisos de denegaciones: adaptador (PR 6a)

`lib/swayshell/selinux_alerts.py` es un módulo **puro**: no ejecuta nada, no lee archivos,
no usa la red ni el reloj. Convierte la salida de texto de `sealert` en avisos tipados y
clasifica sus sugerencias. Nunca produce un `argv`: solo campos tipados que el validador
de `selinux.py` (`validate_boolean`, `validate_relabel`, `validate_file_context`,
`validate_port`) vuelve a comprobar antes de construir nada.

### API

- `parse_sealert_output(text)` → `{ok, status, messageKey, alerts, total, truncated}`.
  Entrada que no es `str` (`selinux.alert.input_invalid`), de más de 4 MiB
  (`input_too_large`) o sin ninguna cabecera reconocible (`output_unrecognized`) da
  `ok: false`. Texto vacío da `ok: true` y cero avisos. Los avisos salen del más reciente al
  más antiguo por `lastSeen` (su inicio `AAAA-MM-DD HH:MM:SS` o `AAAA-MM-DDTHH:MM:SS` en hora
  local, con el nombre de la zona para distinguir la hora de verano de la de invierno, también en
  la hora repetida de otoño; el orden usa las reglas de la zona horaria del sistema, `TZ` o
  `/etc/localtime`, no solo los nombres de zona; un aviso cuya fecha falta o no es real, como
  `2026-99-99 99:99:99`, va al final; con fechas iguales se conserva el orden de `sealert`);
  pasados 200 se descartan los más antiguos **de lo leído** (si la salida se cortó en el límite,
  los posteriores al corte no se ven), y `id` es el índice en esa respuesta ya ordenada. `count`,
  `firstSeen` y `lastSeen` son la última línea con ese nombre tras `Additional Information`, así
  que un campo con un salto de línea no puede anteponer las suyas a las reales. Máximo 200
  avisos, 16 bloques de complemento y 20 sugerencias por aviso. `truncated: true` indica que
  falta algo: `more_alerts` (hay más avisos, o una cabecera que no se ha podido leer) o
  `more_suggestions` (sugerencias o bloques de más, o una orden o línea continuada demasiado
  larga). `parse_sealert_output(text, cut=True)` es para una salida que se leyó solo hasta el
  límite de 4 MiB: descarta el aviso que quedó abierto al final, conserva los completos y
  devuelve `truncated: true` con `more_alerts`; sin ningún aviso completo da `input_too_large`.
- Cada aviso trae `id`, `source`, `permission`, `class`, `target`, `count`, `firstSeen`,
  `lastSeen`, `plugin`, `confidence`, `advice`, `suggestions` y `labelRule` (alguna línea
  del aviso anterior a `Additional Information`, sin contar la cabecera, menciona
  `fcontext` en su forma compactada, también partida entre líneas continuadas). Si `count`, `firstSeen`,
  `lastSeen`, `plugin` o
  `confidence` faltan o no son válidos, quedan en `None`; `source`, `permission`, `class`
  y `target` son texto (`target` puede ser `""`). Sin bloques de complemento, `advice` es
  `""` y `suggestions` es `[]`.
- Toda línea `SELinux is preventing …` cierra el aviso anterior. Se reconocen los accesos
  sobre un objeto (también varios, entre comillas) y las capacidades. Con un objeto
  `labeled TIPO` o un proceso, `target` sale de `Target Objects`.
- Las líneas solo terminan en LF: quien lea la salida de `sealert` no debe convertir los
  CR. Lo que se muestra va sin secuencias ANSI ni caracteres de control o invisibles; en
  una orden, cada uno queda marcado con U+FFFD (también CR, tabulador y espacios
  Unicode), así que pasa a `advanced`.
- Una línea terminada en barra invertida se une con la siguiente. Después de `Do`, una
  orden sin prefijo se reconoce por el programa o por su forma, aunque no sea aplicable.
- `adapt_suggestion(line)` → `{kind, fields, normalizations, reason, original, copyable}`; en
  una sugerencia `safe`, la operación va en `fields["operation"]`. `copyable` es `false` si
  `original` puede no ser la orden tal como llegó: caracteres quitados o marcados, texto
  recortado o líneas unidas por una barra invertida.
- `classify_alert_suggestions(alert, validators=None)` aplica el adaptador a cada
  sugerencia y pasa las seguras por los validadores. `validators` es un diccionario
  `{"known_names": [...]}` con los booleanos conocidos (ver `read_booleans`); sin él, un
  booleano nunca se acepta.

### Clases y reglas

`kind` es `safe`, `advanced` o `discarded`. Solo se reconocen `setsebool`,
`restorecon`, `semanage fcontext -a` y `semanage port -a`, con la forma exacta que
admite el validador. No se usa `shlex` ni un intérprete: un tokenizador cerrado acepta
espacios simples y caracteres `[A-Za-z0-9._/@+:=-]`; las comillas solo se quitan si
rodean un argumento entero. Se admite un único prefijo `# ` o `$ `. Operadores de shell,
sustituciones, redirecciones, comodines, rutas con `~`, líneas de más de 1024
caracteres y cualquier carácter de control o de formato invisible pasan a `advanced`
con una clave `selinux.alert.reason_*` (nunca texto libre).

`setenforce` y `fcontext` se buscan en una forma compactada del texto tal como llega,
antes de limpiarlo: solo letras y dígitos ASCII, sin distinguir mayúsculas. Como una
secuencia de escape lleva letras y dígitos propios, tras un ESC o un carácter C1 se admite
además saltarlos. Así no ocultan la palabra las comillas, las barras invertidas, los
espacios, las secuencias de escape, los caracteres invisibles ni las continuaciones. Es
deliberadamente conservador: un texto como `set enforce` o `of context` también cuenta.
Con `setenforce`, la sugerencia se descarta (`discarded`, `original` vacío) y la línea no
llega ni a `advice` ni a `suggestions`, para que no pueda copiarse. Las expansiones (como
`set${x}enforce`) y los escapes dentro de `$'…'` no se pueden enumerar: quedan como
`advanced`, solo texto. El mismo límite vale para `fcontext`: con `semanage fcon${x}text …`
o `semanage $'\x66context' …` la regla de etiqueta no se detecta (`labelRule` es `false`);
esa sugerencia queda como `advanced`, pero un `restorecon` del mismo aviso puede salir
`safe`. Si alguna línea del aviso anterior a `Additional Information`, sin
contar la cabecera, menciona `fcontext` en esa forma (aunque esa
sugerencia se rechace o quede fuera del límite), un `restorecon` sugerido nunca es `safe`
(`reason_companion`): no se toma de `sealert`, porque el flujo añade su propio
`restorecon -R`, derivado del patrón. Un nombre de booleano fuera de `known_names` da
`reason_boolean_unknown`. Un `setsebool -P` que active un booleano que solo puede durar
hasta reiniciar (véase «Booleanos delicados») da `reason_session_only`: `advanced` y
además no copiable. Una regla sobre una carpeta personal entera
o sobre algo oculto en ella, con cualquier tipo (ver **Carpetas personales**), da `reason_home`;
si no se pudieron comprobar las carpetas que hay debajo (ilegibles, desaparecidas o demasiadas),
da `reason_home_scan` (`selinux.home_scan_refused`). Una regla cuya expresión pase de 512
caracteres da `reason_path_too_long` (`selinux.path_too_long`).

Las correcciones del adaptador (prefijo, ruta del programa, comillas, `1`/`0` a
`on`/`off`, `-v`) se devuelven como claves `selinux.alert.norm_*` en `normalizations`,
para que la interfaz las muestre antes de confirmar.

Las claves nuevas (`selinux.alert.*`, es y en) no forman parte de `ERROR_KEYS` ni de
`APPLIED_KEYS`: el adaptador no ejecuta cambios.

### Pruebas del adaptador

`tests/unit/test_selinux_alerts.py`: aceptación y rechazo de cada regla del adaptador
(incluidos los límites 1024/1025), tres avisos de ejemplo, límites de entrada, entrada
hostil y aleatoria (`random.Random` con semilla fija), integración con los
validadores, que el módulo solo importe `re` y `selinux` y no haga E/S, y la paridad de
las claves en `i18n/es.json` y `i18n/en.json`.

## Avisos de denegaciones: acciones (PR 6b)

Backend de los avisos en `selinux.py`, `selinux_cli.py` y `SelinuxService.qml`. La página
de la interfaz se describe en «Página de avisos (PR 6c)».

### Acciones del puente

| Acción | Qué hace | Polkit |
| --- | --- | --- |
| `alerts` | `sealert -l '*'` como el usuario (y `getsebool -a` si hay avisos); clasifica cada sugerencia | No |
| `preview-apply-alert-fix <true\|false> <sugerencia> [<locales> <política>]` | Comandos exactos de una sugerencia `safe`; si es un booleano delicado añade `warningKey` | No |
| `apply-alert-fix <true\|false> <sugerencia> [<locales> <política>]` | Aplica esa sugerencia; en un booleano puede devolver `canRevert: false` (la página de avisos lo ignora: usa el `revert` de la vista previa) | Sí |
| `preview-set-enforcing` | Comando para volver a `enforcing` | No |
| `set-enforcing` | `pkexec setenforce 1`, solo desde `permissive` | Sí |

El primer argumento de las dos acciones de corrección es el `labelRule` del aviso.
`<locales>` y `<política>` son los JSON de «Reglas de puertos»: van los dos o ninguno, y
una sugerencia de puerto los necesita.

### Reglas

- Nada lee avisos al arrancar ni al abrir la ventana: `loadAlerts()` solo se llama tras
  una confirmación explícita.
- `sealert` se ejecuta sin shell ni pty, con 60 s de límite y 4 MiB de salida (unos 2 900
  avisos reales). La salida no traduce los finales de línea: una orden con CR queda como
  `advanced`, solo texto. Si pasa de 4 MiB, se detiene `sealert`, se conservan los avisos
  completos de lo leído, ordenados del más reciente al más antiguo (los posteriores al corte
  no se ven) y se marca `truncated` (el aviso cortado en el límite se descarta). El analizador
  recorre la salida línea a línea (sin construir la lista de líneas) y solo guarda los 200 más
  recientes: además del texto de la salida, la memoria que usa no crece con el número de líneas
  ni de avisos, solo con lo que cada aviso en curso guarda de sí mismo (campos, consejos y
  órdenes de ese aviso). Una prueba acota el tiempo y la memoria con una salida de líneas muy
  cortas y con líneas continuadas con barra invertida. El peor tiempo de análisis es el de
  4 MiB de líneas muy cortas, unos 3,8 s en la máquina de desarrollo, y una prueba lo acota
  (10 s). El peor caso de la consulta suma 60 s de `sealert`, esos 3,8 s, hasta 10 s de
  `getsebool` (`TIMEOUT_SECONDS`) y la clasificación, unos 75 s, dentro de los 90 s del plazo
  de `SelinuxService.qml` (`alertsTimeoutMs`).
- Solo si hay avisos se ejecuta después `getsebool -a`, también sin privilegios, para saber
  qué booleanos existen.
- `sealert` muere con el puente que lo lanzó (señal de muerte del padre del núcleo): cancelar
  la lectura no deja un proceso huérfano sin límite de tiempo.
- Sin `sealert` no se ejecuta nada y la respuesta `selinux.alerts_missing` lleva el
  paquete `setroubleshoot-server`. La interfaz muestra su propia orden de instalación.
- La sugerencia se vuelve a adaptar y validar al previsualizar y al aplicar. El `argv`
  se construye desde los campos tipados; el texto de `sealert` nunca se ejecuta. Si no es
  `safe`: `selinux.alert_not_applicable`.
- Cada corrección usa el mismo cambio validado que las demás páginas (booleano,
  `restorecon`, contexto de archivo con su reetiquetado, o puerto).
- `set-enforcing` lee el modo justo antes: desde `enforcing` responde
  `selinux.enforcing_unchanged` y con SELinux desactivado no hace nada. No existe ninguna
  acción que lleve a `permissive` o a `disabled`.
- El servicio solo aplica la petición cuyos comandos exactos están previsualizados. Estas
  dos acciones no ofrecen el reintento en terminal.
- La confirmación de una corrección se retira cuando la lista de avisos se vacía o se
  sustituye; la del regreso a `enforcing`, cuando el modo deja de ser `permissive`.
- Si una corrección queda a medias, o no se sabe si se aplicó (plazo agotado del puente o de
  la interfaz, respuesta ilegible), el servicio marca `actionPartial`, conserva la reversión
  y deja en `actionRetry` y `actionRelabelRetry` las peticiones que se pueden repetir desde
  los contextos de archivos (vacías para un booleano o el modo). Del puente solo se aceptan
  las de la misma regla.

Pruebas: `tests/unit/test_selinux.py` (backend y puente) y
`tests/unit/test_security_window.py` (servicio QML).

## Página de avisos (PR 6c)

Página «Avisos» de la ventana de Seguridad (`SelinuxAlertsView.qml`), que se abre con
`openOn(pantalla, "alerts")` o desde la barra lateral. Una vez leídos, la entrada muestra
cuántos hay.

- Abrir la página no lee nada. «Leer los avisos…» muestra los comandos exactos
  (`sealert -l '*'` y, si hay avisos, `getsebool -a`) y solo al confirmar se ejecutan, como
  el usuario. Se puede cancelar. Cerrar la ventana (también con Esc) termina las lecturas en
  curso; un cambio en marcha no se interrumpe.
- Si una lectura cancelada aún no ha terminado, la confirmación sigue abierta y lo dice.
- Si falta `setroubleshoot-server`, una tarjeta muestra la orden de `dnf` y puede abrir
  una terminal con ella escrita; no se ejecuta hasta que el usuario pulsa Intro. Si la
  terminal no llega a abrirse o la orden falla, la tarjeta se queda y lo indica.
- La clave se pide primero con `sudo -v`, que no ejecuta ninguna orden. Cancelar en esa
  terminal (cambiar o no confirmar la orden, Ctrl+C al pedir la clave o cerrar la ventana
  en cualquiera de esos momentos) deja la tarjeta sin ningún aviso. Interrumpir (Ctrl+C o
  cerrar la ventana) con la orden en marcha la deja con el aviso de que la instalación
  puede haber quedado a medias, salvo que la última orden termine bien: entonces se da por
  hecha. Antes de cada orden el programa comprueba si ha habido una interrupción y, si la
  hubo, no la empieza. Entre esa comprobación y el arranque de `sudo` queda un instante en el
  que una interrupción no lo impide: `sudo` puede arrancar y, si la última orden termina bien,
  el programa devuelve 0 y la tarjeta no avisa de nada. Si `sudoers` no conserva la
  credencial, `sudo` vuelve a pedir la clave al ejecutar la orden, y una interrupción ahí ya
  cuenta como con la orden en marcha.
- Si la ventana se reabre mientras una lectura detenida del estado o de los booleanos aún
  no ha terminado, se lanza otra al terminar esa. La espera tiene el mismo límite de tiempo
  que la lectura.
- Filtros «Todos» y «Con solución aplicable», y búsqueda por programa o ruta. Sin
  coincidencias se muestra el término buscado y «Limpiar filtro».
- Un aviso sin proceso o sin destino conocidos lleva un título alternativo.
- Una sugerencia segura se aplica con «Revisar y aplicar…», tras ver los comandos exactos.
  Una avanzada es de solo lectura, con «Copiar comando» solo si el texto mostrado es la
  orden tal como llegó (si no, lo dice una nota); se copia sin el prefijo `# ` o `$ `.
  Una descartada no se muestra.
- El texto de `sealert` se pinta siempre como texto plano.
- Tras aplicar, la tarjeta de resultado ofrece deshacer o reintentar cuando el servicio lo
  permite, cada uno con su propia confirmación. Deshacer una regla de puerto pide leer
  antes las reglas locales en la página de contextos.
- Aplicar una solución que añade un puerto pide leer antes en la página de contextos las
  reglas locales y las de la política: la comprobación las necesita.
- La tarjeta solo sigue la petición lanzada desde Avisos, también tras cerrar y reabrir la
  ventana; un cambio hecho después en otra página no aparece en ella. También informa de que
  se cerró la terminal de reintento, como aviso y no como error. Volver a Enforcing conserva
  el deshacer del arreglo anterior.
- Al terminar o cancelar, el foco pasa al resultado o a un control visible.
- Una solución de puerto descarta las listas de puertos ya cargadas al empezar y al
  terminar (también una lectura en curso): hay que volver a leerlas.
- La vista previa de una solución de puerto se calcula con las listas de puertos de la página
  de contextos. Si esas listas cambian (la local o la de la política se leen, se descartan o
  se actualizan), la ventana descarta la vista previa. Con la tarjeta de confirmación abierta,
  la vista de Avisos la vuelve a pedir con las listas nuevas, también si estaba rechazada, de
  modo que la tarjeta nunca queda sin pasos, sin carga y sin motivo con «Aplicar» desactivado.
  Una solución que ya se está aplicando, las de booleanos y la vuelta a Enforcing no se tocan.
- Mientras se aplica un cambio, o se leen los dominios permisivos del resumen, la página no
  cede la selección ni retiene el teclado, para que Polkit pueda pedir la autorización. En esos
  dos casos «Volver a Enforcing», «Actualizar» y los demás cambios quedan desactivados, y
  `open selinux` no vuelve a leer el resumen (véase «Dominios permisivos (`list-permissive`)»).
- El resumen ofrece «Volver a Enforcing» solo en modo permisivo, con confirmación. El
  cambio dura solo hasta reiniciar (`setenforce` no toca la configuración de arranque):
  si `configMode` es `permissive`, la confirmación (`selinux.enforcing_confirm_restart`) y
  el resultado (`selinux.enforcing_applied_until_restart`) avisan de que el equipo volverá
  a `permissive` al encenderse; si es `disabled`, la confirmación
  (`selinux.enforcing_confirm_disabled`) y el resultado (`selinux.enforcing_applied_disabled`)
  avisan de que arrancará con SELinux desactivado. Esa clave la elige la interfaz a partir
  de `configMode`; el ayudante sigue respondiendo `selinux.enforcing_applied`.

Pruebas: `tests/unit/test_security_window.py` (vista, ventana y teclado) y
`tests/unit/test_startmenu_maintenance.py` (orden de instalación).
