# Estado, conexiones y registros del cortafuegos

## Lectura del estado de firewalld

El estado prefiere el bus de sistema D-Bus, como usuario normal, con destino
`org.fedoraproject.FirewallD1` y objeto `/org/fedoraproject/FirewallD1`.
Sin privilegios (`status`, `read_status(privileged=False)`) consulta únicamente
`getDefaultZone` en la interfaz raíz y `getActiveZones` y `getZones` en
`org.fedoraproject.FirewallD1.zone`. Conserva la zona predeterminada en `zone`
y los nombres de las zonas activas. Devuelve `rules=[]`, políticas vacías,
`rulesLoaded=false` y `needsAuth=true` mientras el servicio esté activo.

En una VM Fedora 45, las consultas de detalle runtime, incluido
`getZoneSettings2`, requieren `org.fedoraproject.FirewallD1.config.info`, igual
que `getServices`, `getPorts`, `getForwardPorts`, `getRichRules`, `getInterfaces`,
`getSources`, `getProtocols`, `getSourcePorts`, `getIcmpBlocks` y `getLogDenied`.
Llamarlas sin indicadores interactivos también puede disparar el agente Polkit.
Por eso solo se leen detalles con `privileged=True`, tras «Cargar reglas» /
`status-auth` o al verificar una acción explícita sobre reglas. El cliente
conserva sus métodos de consulta; no se utilizan en la apertura del panel.
Las pruebas simulan las respuestas y no necesitan ese sistema.

El diccionario de `getZoneSettings2` usa claves con guion bajo (`icmp_blocks`,
`source_ports`, `forward_ports`, `icmp_block_inversion`, `rules_str`), no los
nombres que imprime `firewall-cmd`. firewalld envía siempre `target`,
`masquerade`, `forward` e `icmp_block_inversion`: si falta alguna, la respuesta
no se da por buena y la lectura pasa a `firewall-cmd`. Las listas vacías no
vienen en el diccionario, así que su ausencia significa que no hay entradas.
`ingress_priority` y `egress_priority` deben ser números enteros y solo se
muestran cuando no valen 0, su valor por defecto. `short`, `description` y
`version` describen la zona y no se listan como reglas.

La lectura de estas claves por D-Bus con una sesión autorizada todavía no se ha
comprobado en Fedora: las pruebas usan respuestas simuladas. La incidencia #286
queda pendiente de esa comprobación.

Antes de cada lectura o escritura dirigida a firewalld se consulta
`org.freedesktop.DBus.NameHasOwner`, mediante Gio o gdbus. Esta consulta no
activa servicios. Si el nombre no tiene dueño, se devuelve el estado inactivo
con las reglas cargadas y vacías, sin llamar siquiera a `getDefaultZone`.
Solo la acción explícita de encendido usa `StartUnit` para iniciar el servicio.

Se usa Gio/GLib cuando PyGObject está disponible. En caso contrario se busca
`/usr/bin/gdbus` o `/bin/gdbus` y se ejecuta `gdbus call --system`, sin shell,
con destino, objeto, interfaces y métodos fijos. Los argumentos de datos se
codifican como cadenas GVariant; su respuesta se analiza como datos, sin ejecutarla.
No se añaden dependencias. Cada consulta Gio tiene un plazo de 3 segundos, incluida
la conexión; gdbus usa un plazo de 3 segundos y el proceso se limita a 4 segundos. La
única excepción es `getZoneSettings2` cuando puede pedir la contraseña: 45 s para toda
una lectura con privilegios (el proceso gdbus no pasa de ese tope) y 45 s en la
comprobación de zona de una acción confirmada, véase «Lecturas que piden la
contraseña». Las respuestas de texto se limitan a 1 MiB al analizarlas.

Si D-Bus no está disponible, deniega el acceso, agota el plazo o devuelve una
respuesta inválida, se intenta la lectura existente mediante `firewall-cmd` (salvo si
vence `getZoneSettings2` con privilegios: véase «Lecturas que piden la contraseña»).
El respaldo sin privilegios solo consulta `--state`, `--get-default-zone`,
`--get-zones` y `--get-active-zones`; tampoco ejecuta `--list-all` ni
`--list-all-zones`. Si tampoco se consigue leer el estado, `detail` distingue servicio D-Bus
ausente, permiso denegado y timeout. Una lectura CLI de detalle correcta sustituye el
error D-Bus. Se conserva la estructura JSON, las zonas predeterminada y activas,
el orden de las reglas y los metadatos de reglas del sistema. El nuevo cliente
D-Bus no activa la autorización interactiva en estas consultas; aun así, en las
lecturas de detalle firewalld puede pedir la contraseña a Polkit (véase «Lecturas
que piden la contraseña»).

### Lecturas que piden la contraseña

Las lecturas de detalle (`privileged=True`: `getZoneSettings2`, `firewall-cmd
--list-all-zones`, `--list-all` y `--permanent --list-all-zones`) pueden abrir el
diálogo de Polkit, así que tienen tiempo para escribir la contraseña (#294): 45 s
(`READ_PRIVILEGED_TIMEOUT_SECONDS`), como la lectura con `pkexec`, y no los 8 s de
`DBUS_READ_SECONDS` ni los 5 s que tenían antes. Solo esas lecturas se amplían: el
resto de consultas D-Bus conserva su plazo de 3 segundos. Si el plazo vence mientras
el diálogo sigue abierto, la lectura no se da por fallida: se devuelve `ok=false`,
`needsAuth=true`, `rulesLoaded=false` y `firewall.timeout`, igual que cuando falla la
orden con `pkexec`, para poder pedir la autorización de nuevo. Eso vale para
cualquier vencimiento durante el bucle de zonas (la llamada a `getZoneSettings2` y la
comprobación previa de que firewalld sigue en el bus) y para el plazo comprobado al
terminar el bucle; ninguno pasa a `firewall-cmd`, que abriría un segundo diálogo para
la misma contraseña. Si vence la lectura de la configuración permanente, las reglas
en ejecución se conservan y `permanentLoaded` queda en `false`.

La comprobación del destino que una acción confirmada hace antes de cambiar nada
(`set-zone`, `set-enabled`, `set-interface` y «Guardar permanente») puede abrir el mismo
diálogo y espera los mismos 45 s; en «Guardar permanente» es un solo plazo para todas las
zonas.

Si la lectura sin privilegios requiere autorización, las filas de reglas y las
políticas Entrada/Salida muestran «Requiere autorización (pulsa Cargar reglas)».
Sin permiso para cambiar el cortafuegos (UFW sin `pkexec`; el botón no existe) muestran
en su lugar «Requiere autorización de administrador; desde aquí no se pueden cargar las
reglas», y la tarjeta de ayuda dice que la autorización no se puede pedir desde aquí; el
motivo (no se encontró `pkexec`) lo da el aviso aparte `firewall.pkexec_missing`.
«Consultando estado del cortafuegos…» solo aparece durante la consulta.
El botón «Cargar reglas» permite solicitar la autorización explícitamente: está en
una tarjeta propia, con su texto de ayuda, justo debajo de los recuadros
Entrada/Salida y encima de las pestañas, visible en todas ellas mientras haga falta
autorizar. Solo sale con permiso para cambiar el cortafuegos, no se puede pulsar
mientras se confirma otra acción y no se lee nada al arrancar: la autorización se pide
únicamente al pulsarlo. La tarjeta de reglas sigue el botón de reglas avanzadas y,
con la autorización pendiente, solo se abre sola si hay filas que mostrar (las
políticas de entrada, salida y reenvío que UFW devuelve sin autorización).
También se puede abrir la ventana directamente mediante
`qs ipc call swayshell open firewall`; se usa la pantalla enfocada y se ignora
la petición mientras la sesión está bloqueada. El cortafuegos es una página de la
ventana de Seguridad (`shell/core/SecurityWindow.qml`, con SELinux en la barra
lateral; véase `docs/SELINUX.md`); `open firewall` la abre en esta página.

Pruebas simuladas de ambos transportes, del respaldo y de equivalencia JSON:
`python3 -m unittest discover -s tests/unit -t . -p 'test_firewal*.py'`.

### Entradas no reconocidas

Leer y escribir se validan por separado. Se muestran en solo lectura y con la
marca «No reconocida»:

- un servicio o un puerto que la validación de escritura no acepta;
- una clave de `getZoneSettings2` que el panel no conoce, como `clave: valor`
  (con guiones en lugar de guiones bajos; si viene vacía no se lista);
- un valor de `getZoneSettings2` con espacios, o vacío, dentro de una lista, y
  un `target` vacío;
- una línea de `firewall-cmd --list-all-zones` que no se entiende;
- una línea de `ufw status verbose` que no se entiende, incluidos un estado o
  una política predeterminada desconocidos.

En los listados de `firewall-cmd`, una línea sin sangría solo abre una zona si es
un nombre de zona válido, solo o seguido de `(default)` o `(active)`, y va
seguida de la primera clave de la zona (`target`; en `--get-active-zones`,
`interfaces` o `sources`). Cualquier otra se muestra como no reconocida. En
`--list-all-zones` y `--list-all`, una cabecera con `(default)` o `(active)` sigue
abriendo su zona aunque otra línea sin sangría la separe de `target`. En
`--get-active-zones` no: una zona predeterminada sin interfaces ni orígenes puede
aparecer sola, y la zona es la de la línea inmediatamente anterior a la clave. Las
líneas que no pertenecen a ninguna zona, como las de una cabecera no válida, se
muestran sin zona. Al compararlas con la configuración permanente, una cabecera
no válida es la misma con `(default)` o `(active)` que sin ellos.

Con un estado de UFW desconocido se conserva el de sus archivos de
configuración. Las líneas `Logging` y `New profiles` de UFW son conocidas y no
se listan.

Los textos leídos se muestran sin secuencias de escape de terminal (con lo que
llevan dentro, como el título de una secuencia OSC), sin caracteres de control y
sin caracteres invisibles (controles bidireccionales, de ancho cero y de formato,
y separadores de línea y de párrafo), que podrían hacer que una regla se lea
distinta de lo que es. También se quitan los caracteres de uso privado (como el
icono de una fuente), los sin asignar y los sustitutos (categorías Unicode `Co`,
`Cn` y `Cs`). Lo mismo vale para el texto de la actividad (conexiones y
registros). Un comentario de UFW que solo tiene caracteres invisibles o una
secuencia de escape sin terminar se muestra vacío, pero sigue contando como
comentario: su regla no se puede quitar ni se funde con la misma regla sin
comentario, y dos comentarios que solo se distinguen por esos caracteres siguen
siendo dos reglas. Una secuencia de cadena (OSC, DCS, APC…) sin terminar se
lleva el resto del campo; ese campo lleva la marca «Recortada». Cada campo
admite hasta 2048 caracteres; uno más largo se corta, termina en «…», lleva la
marca «Recortada» y no se puede quitar. Las dos configuraciones se comparan con
el texto completo, no con el recortado.

Con una entrada no reconocida o recortada, la lista se señala como incompleta en
el panel y en el listado de la terminal. Los dos listan también lo que solo está
en la configuración permanente: servicios, puertos y entradas no reconocidas. El
listado de la terminal muestra además el comentario de las reglas de UFW y quita
los mismos caracteres invisibles que el panel.

## Cambios que dejan de filtrar el tráfico entrante

Dos cambios dejan una red sin filtrado de entrada, equivalen a apagar el cortafuegos y el
panel **no los ofrece ni los acepta** (#467): poner en `Permitir` la política por defecto del
tráfico **entrante** de `ufw` (`ufw default allow incoming`) y elegir como zona
predeterminada o para una interfaz de firewalld la zona `trusted` o cualquier zona con
destino (`target`) `ACCEPT` **sin una regla final comprobada que rechace el resto** (véase
más abajo «Zonas con `ACCEPT` que sí filtran»). (Permitir el tráfico saliente, que es el valor habitual, no es
ningún riesgo y sigue ofreciéndose.)

- En la ventana, esas opciones no salen entre los botones y nada las arma. Si el estado ya
  es así (se puso desde fuera del panel), se conserva visible como estado actual y encima
  aparece un aviso que empieza por «PELIGRO» (`firewall.warn_open_policy`,
  `firewall.warn_open_default_zone`, `firewall.warn_open_interface_state` o
  `firewall.warn_open_active_zone`, con el nombre de la interfaz o de la zona) que dice que el
  equipo no filtra la entrada y qué hacer. La ventana mira lo mismo que el backend: la zona
  predeterminada y **todas** las zonas activas (también una ligada a un origen, sin interfaz).
  Una zona en uso cuyo destino no se pudo leer sale con `firewall.warn_unknown_state_zone`.
- En el backend (`lib/swayshell/firewall.py`), `validate_ufw_policy` y `validate_filtering_zone`
  las rechazan con `firewall.policy_open_refused` y `firewall.zone_open_refused` antes de
  ejecutar nada, también para `set-interface`, `--runtime` o `--permanent`. La vista previa
  rechaza igual las políticas de `ufw`, pero de una zona solo rechaza `trusted`, por su
  nombre: no llama a `getZoneSettings2`, para no abrir Polkit antes de que la persona
  confirme. El backend falla cerrado: el destino de la zona se lee en ejecución con
  `getZoneSettings2` (no de los ficheros de zona, que el usuario no puede leer en
  `/etc/firewalld`), y se rechaza `ACCEPT`, `trusted` y también un destino desconocido o que no se
  pudo leer (`firewall.zone_target_unknown`). El paso `pkexec --permanent` lo vuelve a
  comprobar, y la capa D-Bus (`set_default_zone`, `change_zone_of_interface`) rechaza `trusted`.
- La ventana tampoco arma una zona de destino desconocido y lo comprueba otra vez al confirmar.
  «Guardar permanente» (`--runtime-to-permanent`) se rechaza (`firewall.save_open_refused`)
  mientras la zona predeterminada o una zona activa acepte todo el tráfico entrante, porque
  guardaría ese estado; su destino se lee de `firewalld` justo antes, no de los ficheros de zona.
  El mensaje nombra la zona (`messageZone`): `firewall.save_open_refused` si acepta todo y
  `firewall.save_unknown_refused` si no se pudo leer su destino. Sin `python-gi` ni `gdbus`, o con
  el bus del sistema inaccesible, no se puede comprobar ninguna zona: se rechaza con
  `firewall.zone_target_unknown` (solo con `firewalld` apagado no hay nada que leer y lo dice
  `firewall-cmd`).

Siguen pidiendo una confirmación reforzada los cambios que cortan el acceso, no los que dejan
de filtrar: bloquear todo el tráfico saliente, quitar la regla de `ssh` y mover a una zona
que lo cierra todo (`drop`, `block`, destino `DROP` o `REJECT`). También la pide abrir un rango
de más de 1024 puertos (`1-65535`, `1-1025`, `8000-9100`…): el aviso dice cuántos puertos abre
y que cualquier servicio que escuche en ellos quedará accesible desde la red (#471); un puerto
suelto o un rango de 1024 o menos no. El límite es `widePortRangeLimit` de
`shell/core/FirewallView.qml`. Vale para `firewalld` y `ufw`, en ejecución y permanente; la orden
admite un solo rango, pero nada impide abrir varios rangos pequeños en órdenes sucesivas (cada una
se confirma). Esa confirmación:

- añade a la pregunta un texto explícito que empieza por «PELIGRO» (`firewall.warn_block_outgoing`,
  `firewall.warn_remove_ssh`, `firewall.warn_wide_port_range`, `firewall.warn_closed_zone` o
  `firewall.warn_closed_interface`);
- muestra una casilla «Entiendo el riesgo y quiero continuar» (`firewall.risk_acknowledge`).
  Mientras no se marque, `Confirmar` no hace nada. La marca vale solo para esa acción
  concreta: cambiar la
  duración no la quita, pero cancelar, confirmar o elegir otra acción la borra y la siguiente
  vez se vuelve a pedir. Con el teclado, la casilla entra en el ciclo de `Tab`
  (`Cancelar`, `Confirmar`, casilla), `Mayús+Tab` lo recorre al revés, `↑` llega a ella desde
  los botones y `Espacio` o `Intro` (también el del teclado numérico) la marcan o la desmarcan
  (mantener la tecla pulsada no la cambia una y otra vez).

Siguen valiendo la vista previa del comando exacto y Polkit.

### Zonas con `ACCEPT` que sí filtran

`nm-shared` (compartir conexión de NetworkManager) y `libvirt` usan el destino `ACCEPT` pero
acaban con una regla enriquecida `reject` incondicional de prioridad 32767, así que filtran. El
backend (`rich_rules_reject_the_rest`, `lib/swayshell/firewall.py`) solo trata como filtrante una
zona `ACCEPT` si en ejecución (`rules_str` de `getZoneSettings2`) hay una regla final
`reject`/`drop` **sin condiciones** (sin familia, origen, servicio, puerto, etc., ni límite de
frecuencia) y ninguna regla `accept` que no limite el tráfico se evalúa antes (solo con prioridad 0
en ambas firewalld evalúa antes la denegación; con otra prioridad igual, antes la aceptación).
Un `accept` no limita si no tiene condiciones (la familia no cuenta como condición) o si el valor de
las que tiene no deja tráfico fuera: una dirección `/0` o ilegible, una dirección o un conjunto
invertidos (`NOT`, `invert`), un protocolo entero (`tcp`, `udp`, etc.; solo limitan `ah`, `esp`,
`gre`, `icmp`, `icmpv6`, `igmp` e `ipv6-icmp`), un `source-port`, un nombre vacío o un puerto o
rango de más de 1024 puertos. Basta con que una condición limite. Además, los puertos que abren las
reglas `accept` limitadas solo por puerto se suman entre todas, por puerto y protocolo (el mismo en
TCP y en UDP cuenta dos veces): si pasan de 1024, la zona se trata como abierta. También se suman las direcciones: si las reglas `accept` limitadas solo por dirección
cubren juntas todo IPv4 o todo IPv6, la zona se trata como abierta; y si las direcciones de las
reglas `accept` con puerto lo cubren juntas, sus puertos cuentan en aquella suma como abiertos a
cualquiera.
Límite conocido: no se leen las entradas de un conjunto (`ipset`) ni los puertos de un servicio
(`service name=`). Un `accept` limitado por un conjunto sin invertir o por un servicio cuenta como
limitado y no suma direcciones ni puertos, aunque el conjunto abarque todas las direcciones o el
servicio abra rangos amplios: conviene revisar el contenido de ambos.
Si no se puede comprobar (reglas ilegibles, sin permiso o una regla que no se entiende), la zona
se trata como abierta: se falla cerrado. La carga útil lleva `activeZones` y `rejectingZones`;
las reglas solo se leen en el paso con autorización (la lectura sin privilegios no llama a
`getZoneSettings2`, que puede abrir Polkit), así que hasta entonces una zona como `nm-shared`
sale como abierta.

### Límite conocido del guardado permanente

Con «Permanente» (`--permanent`) el paso con `pkexec` valida la zona con el destino **en
ejecución**, no con el guardado en `/etc/firewalld`, que solo lee root: leerlo exigiría una
segunda autorización de Polkit. Si la configuración guardada no se recargó, el destino
guardado puede ser otro. El riesgo se decide siempre con el destino en ejecución.

## Zona predeterminada y encendido de firewalld

La confirmación de cambio de zona advierte en español e inglés de que puede
interrumpir una conexión remota. Tras confirmar se valida el nombre y se llama
`setDefaultZone(zone)` en la interfaz raíz de firewalld por D-Bus, con Polkit.
La zona predeterminada es persistente según la API de firewalld; no usa el
selector de duración de las reglas.

Solo existe el encendido: llama exclusivamente a `StartUnit` en
`org.freedesktop.systemd1.Manager`, objeto `/org/freedesktop/systemd1`, destino
`org.freedesktop.systemd1`, con los argumentos fijos `firewalld.service` y
`replace`. Se permite autorización interactiva mediante Polkit. Este método
cambia el estado actual del servicio, sin cambiar su habilitación al arrancar.
SwayShell no ofrece apagar ni detener el cortafuegos, ni en firewalld ni en UFW:
`StopUnit` no figura entre los métodos permitidos, `ufw disable` no se construye,
la acción `set-enabled` solo admite `on` y no hay interruptor de apagado. Con el
cortafuegos activo la tarjeta de estado es de solo lectura; el botón «Activar
cortafuegos» solo aparece cuando está detenido. UFW usa
`pkexec /usr/sbin/ufw --force enable` para encender.
Las capacidades `canSetZone` y `canSetEnabled` de firewalld no dependen de pkexec;
la escritura permanente de reglas mantiene su capacidad independiente.

Como el encendido no habilita el servicio, cada lectura de estado consulta sin
privilegios `systemctl is-enabled firewalld.service` (o `ufw.service`), solo al
usar la ventana, nunca al arrancar el escritorio, y la devuelve en `bootState`:
`enabled`; `disabled` (incluye `enabled-runtime`, `linked` y `linked-runtime`,
que el siguiente arranque no inicia); `masked`; `masked_runtime` (solo
firewalld: `masked-runtime`, enmascarada hasta reiniciar); `conf_disabled`; o
`unknown` si no hay `systemctl` o la respuesta es otra (con UFW, también
`masked-runtime`: `ufw enable` no pasa por la unidad y el reinicio quita esa
máscara). Con UFW no basta con la unidad:
`ufw.service` no carga reglas si no queda `ENABLED=yes` (o `YES`). `ufw-init`
carga con la shell, con `set -e`, primero `/etc/default/ufw` y después
`/etc/ufw/ufw.conf`, así que cuentan los dos (manda el segundo) y una línea que
falle aborta la carga. SwayShell no ejecuta ni imita la shell: solo entiende los
dos archivos si todas sus líneas son vacías, comentarios o `NOMBRE=valor`, sin
espacios alrededor, con el valor sin comillas o entre comillas completas y sin
expansiones. Cualquier otra cosa deja el resultado sin determinar: un comentario
tras el valor, `ENABLED = yes`, `export`, `unset`, `;`, `$`, `\`, bloques como
`if`, el retorno de carro de un archivo CRLF, un byte nulo, un espacio duro, un
salto de página o asignar un nombre que no sea de UFW. Solo se aceptan los
nombres que UFW define en esos dos archivos (lista cerrada: `ENABLED`,
`LOGLEVEL`, `IPV6`, `DEFAULT_INPUT_POLICY`, `DEFAULT_OUTPUT_POLICY`,
`DEFAULT_FORWARD_POLICY`, `DEFAULT_APPLICATION_POLICY`, `MANAGE_BUILTINS`,
`IPT_SYSCTL`, `IPT_MODULES` e `IPT_MODULES_EXTRA`, en mayúsculas): la shell da
un significado especial a muchos otros (`UID`, `PATH`, `IFS`, `DATA_DIR`, de
donde `ufw-init-functions` carga `ufw.conf`, `EXECIGNORE`, `FUNCNEST`,
`GLOBIGNORE`, `BASH_ENV`, `LD_PRELOAD`…) y asignarlos hace fallar `ufw-init` o
estropea las órdenes que ejecuta después.

Si ambos se entienden y no queda `ENABLED=yes` (también con `ufw.conf` o
`/etc/default/ufw` vacíos: `ufw-init` aborta sin cargar reglas),
`bootConfOff` es verdadero, sea cual sea el estado de la unidad, y con la unidad
habilitada `bootState` es `conf_disabled`. Si alguno no se puede leer o
entender, `bootConfOff` es falso y con la unidad habilitada `bootState` es
`unknown`. Las políticas predeterminadas tampoco se toman de un
`/etc/default/ufw` que no se entienda.

Que no se sepa si arranca con el equipo no es que esté apagado, ni lo contrario:
`active` (si está encendido ahora) y la elección del motor no dependen de esa
lectura estricta, que decide `bootState`, `bootConfOff` y `bootConfFixable`, y
también si hace falta autorización y si las reglas están cargadas
(`needsAuth`, `rulesLoaded`); las políticas predeterminadas tampoco salen de un
`/etc/default/ufw` que no se entienda. `active` es lo que
lee UFW por su cuenta, también cuando los dos archivos se entienden (un
`ENABLED=Yes` está encendido para UFW aunque no cargue reglas al arrancar):
de `/etc/default/ufw` y después de
`/etc/ufw/ufw.conf`, las líneas que empiezan por `NOMBRE=valor` o
`NOMBRE="valor"` (no con comillas simples al principio del valor), con el nombre
y el valor en minúsculas y las comillas, dobles y simples, quitadas de los dos
extremos del valor (`ENABLED=yes'` y `ENABLED="yes'` valen `yes`), y manda la
última. UFW lee los archivos como texto con saltos de línea universales: acaban
una línea el salto de línea, CRLF y un retorno de carro suelto (`ENABLED=no`
seguido de un CR y de `ENABLED=yes` son dos líneas, y vale `yes`); el salto de
página, el tabulador vertical y los separadores Unicode no la acaban.

Con `ufw.conf` ilegible, la lectura no dice nada y `active` es falso, salvo que
`ufw status` no responda sin privilegios y `systemctl is-active ufw.service`
diga `active` (solo al usar la ventana). Con `ufw.conf` legible, aunque la
lectura estricta no lo entienda, la unidad no decide `active`: `ufw.service`
sigue activa (`RemainAfterExit`) con `ENABLED=no` y no dice si el cortafuegos
está encendido. Solo la elección del motor, con los dos cortafuegos instalados
y firewalld parado, consulta `systemctl is-active ufw.service` antes de leer
los archivos. Cada consulta lee `/etc/ufw/ufw.conf` y `/etc/default/ufw` una sola
vez, a lo sumo: el motor, `bootState`, `bootConfOff` y `active` salen de la
misma copia, aunque los archivos cambien mientras tanto.

La tarjeta de estado muestra el resultado; salvo con `enabled`, la tarjeta y la
salida de la terminal advierten de que el cortafuegos puede quedar apagado tras
reiniciar. Con UFW, si además de la unidad falla `ENABLED=yes`, se muestran los
dos avisos. La confirmación de activar los repite, salvo el de `ufw.conf`
cuando activar ya escribe `ENABLED=yes` (`bootConfFixable`): `ufw enable` lo
escribe si UFW, con la lectura de arriba de los dos archivos, no lee `yes`, y
solo entonces. Es el caso de un `ENABLED=no`, de un `ENABLED='Yes'` (con comillas
simples UFW no lo lee), de una línea `ENABLED=` vacía, de un `ufw.conf` vacío o
sin línea `ENABLED`, salvo con `/etc/default/ufw` vacío, donde `ufw-init` aborta
y escribir la línea no lo arregla (`bootConfFixable` es falso), y salvo con un
`ufw.conf` sin línea `ENABLED=` cuya última línea no acaba en salto de línea (ni
LF ni CR): UFW añade `ENABLED=yes` al final tal cual, la pega a esa última línea y
el archivo sigue roto aunque se active una y otra vez (`bootConfFixable` es
falso). En los demás casos el aviso pide editar la línea a
`ENABLED=yes`: UFW da por habilitado un `ENABLED=Yes`, o un `yes` de
`/etc/default/ufw` que un `ENABLED='no'` de `ufw.conf` no tapa para UFW, así que
`sudo ufw enable` no escribe nada.
Con `disabled`, `masked` y `masked_runtime` se indica la orden para la unidad.
SwayShell no ejecuta ninguna de esas órdenes ni edita el archivo. Una unidad
enmascarada no se inicia nunca (con `masked_runtime`, hasta reiniciar), y el
aviso lo dice así, no como una posibilidad. Con `firewalld` enmascarado
(`masked` o `masked_runtime`) y detenido el aviso dice además que no se puede
activar, porque systemd rechaza arrancar una unidad enmascarada: `canSetEnabled`
es falso y la ventana no ofrece activar hasta que se desenmascare (con
`masked_runtime`, `systemctl unmask --runtime`).

Después de cada intento de cambio de zona o encendido se relee el estado básico
sin privilegios, sin cargar reglas ni exigirlas para verificar el cambio. Para el
encendido se conserva la consulta mediante la CLI de estado. Una respuesta de
systemd solo confirma
que se ha encolado un trabajo: si el estado leído aún no coincide, se muestra
un resultado incierto y el usuario puede actualizar para ver su finalización.
Una lectura fallida tampoco confirma éxito. Las cancelaciones y denegaciones
no provocan otra escritura ni cambios optimistas en la interfaz. Ante un fallo
ambiguo se muestra el estado observado y un aviso, sin reintentar la escritura
ni recurrir a pkexec. Si falta D-Bus o Polkit se informa del fallo.

Estas operaciones solo se ejecutan por una acción explícita del usuario.
Las actualizaciones de SwayShell no desactivan el cortafuegos; este cambio
no modifica el actualizador. Las pruebas simulan éxito, denegación, cancelación,
respuesta ambigua, trabajo aún pendiente, validación y lectura posterior.

## Zona de cada interfaz de red

En la pestaña Zonas, debajo de la zona predeterminada, se elige una interfaz y la zona
cuyas reglas se le aplican. Solo existe con firewalld activo. La lista reúne las
interfaces de `/sys/class/net` (sin `lo`) y las que firewalld ya tiene en una zona activa,
con los datos de `getActiveZones`, o de `firewall-cmd --get-active-zones` si D-Bus no
responde; no necesita autorización. Una interfaz sin zona propia se muestra con la zona
predeterminada. Un nombre terminado en `+` en una zona es un comodín de firewalld: la zona
vale para las interfaces que empiezan así. Si las asignaciones que coinciden con una
interfaz, exactas o por comodín, son de zonas distintas, la zona se muestra como no
determinada: una asignación exacta no siempre gana, porque firewalld aplica la primera
regla según la prioridad y el nombre de la zona. En ese caso, asignarle una zona no se da
por confirmado. «Cargar reglas» por `firewall-cmd` usa `--list-all-zones`, que incluye las
zonas sin conexiones activas. No se sondea: los datos llegan con cada lectura del estado.

La ventana dice que la interfaz «usa» una zona, no que esté asignada a ella: si
NetworkManager la añade con la zona vacía, firewalld la registra en la predeterminada y
`getActiveZones` no la distingue de una asignada expresamente. Elegir esa misma zona
**Hasta reiniciar** no cambia nada.

Al confirmar se elige la duración y se valida la petición: el nombre de la interfaz admite
de 1 a 15 letras ASCII, dígitos o `_ . @ -`, sin empezar por punto, guion o arroba, y nunca
`lo` ni `..`; la zona pasa la misma validación que la predeterminada. Los argumentos se
envían por separado, sin shell.

- **Hasta reiniciar** (valor predeterminado): llama a `changeZoneOfInterface(zona, interfaz)` en
  `org.fedoraproject.FirewallD1.zone` por D-Bus, como usuario y con Polkit, que puede pedir
  autorización. No pasa por `pkexec` ni actualiza la conexión de NetworkManager.
- **Permanente**: hace la misma llamada y, solo si su resultado es claro, ejecuta
  `pkexec firewall-cmd --permanent --zone=ZONA --change-interface=INTERFAZ`. Que la
  interfaz ya estuviera en esa zona no impide guardarla. Si NetworkManager gestiona la
  interfaz, `firewall-cmd` fija la zona en su conexión actual, no en la configuración de
  zonas de firewalld: queda en ese perfil, y otra conexión de la misma interfaz (por
  ejemplo, otra red Wi-Fi) usa la suya.

La zona que la interfaz ya usa se puede volver a elegir, por ejemplo para reintentar el
guardado permanente; la confirmación dice que ya la usa.

Después se relee el estado sin privilegios. Si el cambio se ve ahora pero no se pudo
guardar, se avisa de que ha quedado a medias; una respuesta ambigua no se reintenta. No
hay deshacer: para volver atrás se asigna la zona anterior. Cambiar la zona puede
interrumpir una conexión remota, y la confirmación lo advierte. Cuando NetworkManager
gestiona la interfaz, un cambio **Hasta reiniciar** puede perderse al reconectar, porque
se vuelve a aplicar la zona guardada en la conexión.

Las pruebas (`tests/unit/test_firewall_interfaces.py`) simulan la lectura, la validación,
la vista previa, el éxito, la aplicación parcial y los fallos, sin tocar el cortafuegos.

## Duración por regla: runtime y permanente

Al confirmar cada alta o baja de un puerto o servicio de firewalld se elige
«Hasta reiniciar» (valor predeterminado) o «Permanente». La primera opción solo
modifica runtime: dura hasta reiniciar firewalld o recargar su configuración.
La segunda aplica la misma operación a runtime y a la configuración permanente
de esa regla y zona, sin copiar las demás reglas ni recargar firewalld.
La CLI admite `--runtime` o `--permanent` como último argumento de estas cuatro
acciones; omitirlo conserva el comportamiento runtime anterior. UFW conserva
su comportamiento y no muestra este selector.

Runtime utiliza D-Bus como usuario normal: `addPort(zone, port, protocol, 0)`,
`removePort(zone, port, protocol)`, `addService(zone, service, 0)` y
`removeService(zone, service)` en `org.fedoraproject.FirewallD1.zone`.
Gio permite autorización interactiva y gdbus usa `--interactive`; Polkit
solicita autorización con la identidad del usuario. Para la parte permanente
se conserva la ruta existente de `pkexec firewall-cmd`, con `--permanent`,
`--zone=...` y únicamente `--add-port=...`, `--remove-port=...`,
`--add-service=...` o `--remove-service=...`, sin intérprete de comandos.
Los puertos, protocolos, servicios y zonas se validan antes de escribir y
se vuelven a validar en el límite de la operación permanente. Una zona omitida
se resuelve mediante `getDefaultZone` y también se valida.

Después de cada intento se relee el estado real, incluida la zona modificada
aunque no esté activa. Esa verificación explícita lee los detalles runtime con
`privileged=True`; la verificación de una regla temporal no lee configuración
permanente. La lectura sin privilegios no consulta la configuración
permanente. Esta solo se lee en la carga autorizada («Cargar reglas» /
`status-auth`) o tras una acción con `--permanent`, mediante una consulta a
`firewall-cmd --permanent --list-all-zones`, además de la lectura runtime.
El JSON conserva `rules` como reglas runtime y añade `permanentRules` y
`permanentLoaded`; los puertos y servicios comparables llevan indicadores
`runtime` y `permanent`. La UI usa esta instantánea para mostrar reglas solo
temporales, solo permanentes (no activas), o presentes en ambas configuraciones.
Una lectura permanente fallida se muestra como desconocida, nunca como vacía.
El selector conserva «Hasta reiniciar» como valor predeterminado, también cuando
no se pudo leer la configuración permanente; «Permanente» requiere elegirlo
explícitamente. «Guardar permanente» no aparece marcado por defecto.
Las reglas del sistema conservan su protección frente al borrado.

La denegación o cancelación runtime impide la escritura permanente. Un timeout, NoReply o
respuesta inválida nunca provoca un reintento de runtime ni una escritura permanente: se
releen ambas configuraciones y se avisa de resultado incierto o parcial según lo
observado. Las respuestas definitivas «ya existe» o «no existe» permiten completar la
parte permanente de una operación idempotente. Si solo se aplicó una parte se avisa en
español e inglés y se muestran las reglas reales. Si alguna lectura falla no se anuncia
éxito. No se deshace runtime automáticamente; el usuario puede revisar el estado antes de
reintentar. Cada escritura tiene un plazo de 60 segundos, pero el auxiliar hace más que
escribir: detecta qué cortafuegos hay en uso (hasta 21 s: tres órdenes de 5 s y 2 s para
recoger cada una si vence), llama a D-Bus, lee el estado antes y después del cambio (cada
lectura pregunta además si el motor arranca al iniciar: `systemctl is-enabled`, hasta 5 s
con los 2 s para recoger la orden) y, si una orden con privilegios vence, tarda 14 s más
(2 s para recoger al cliente cortado, hasta 10 s para parar la unidad y 2 s para recoger
esa orden). La interfaz mata al auxiliar al vencer su plazo, y entonces ya no puede pedir
esa parada; por eso espera lo que suman, una tras otra, todas las órdenes del camino más
lento (las lecturas con privilegios, que pueden abrir el diálogo de Polkit, esperan hasta
45 s a la contraseña: ver «Lecturas que piden la contraseña»): 353 s para un cambio con
privilegios que no es permanente (una regla en ejecución) y 474 s para uno permanente, más
3 s para arrancar el auxiliar: 356 y 477 segundos en la interfaz. La lectura que pide
autorización (`status-auth`) ejecuta también una orden con privilegios y espera lo mismo
que ese cambio (356 s); cualquier otra lectura no cambia nada y conserva 30 s.
`tests/unit/test_firewall_deadlines.py` suma ese peor caso a partir de las constantes y de
las órdenes que el código ejecuta de verdad.

Matar al cliente `systemd-run` no termina la unidad que lleva el `pkexec` (#288).
Cada unidad tiene un nombre único (`swayshell-priv-<16 hex>.service`),
`RuntimeMaxSec` igual al plazo más 5 segundos y `TimeoutStopSec=5`. El auxiliar
ejecuta `/usr/bin/systemctl --user stop <unidad>` solo cuando sigue vivo y la
orden se corta: vence su propio plazo de escritura, una señal termina al cliente
`systemd-run` o falla la lectura del proceso ya arrancado. Si lo que muere es el
propio auxiliar (la interfaz lo mata al vencer su plazo, que es más largo, o se
cierra el shell), nadie pide la parada: el cliente `systemd-run` muere con él,
pero la unidad sigue y solo queda `RuntimeMaxSec` como tope. La parada la pide
el gestor de usuario,
sin privilegios: alcanza lo que corre como el usuario, pero no está comprobado que
detenga una orden que ya corre como `root` (ni que no la deje a medias). Si la parada
falla, la unidad y el motivo quedan en el diario del sistema. Sin `systemd-run`, si el
proceso privilegiado rechaza la señal, el auxiliar deja de esperarlo pasados 2 segundos.
Una señal que termina el cliente `systemd-run` tampoco hace que la orden se dé por fallida:
un cambio se anuncia como no confirmado y, si era la escritura permanente de una regla, vale
la misma excepción que sigue. Si es el proceso auxiliar el que muere, responde algo ilegible
o falla por dentro durante un cambio, la interfaz lo anuncia como no confirmado, relee el
estado y mantiene el aviso tras la relectura.

Por eso un cambio que agota el plazo nunca se da por fallido: se muestra «resultado
incierto», se relee el estado y el aviso se mantiene tras la relectura, salvo que la
relectura confirme la regla en ejecución y permanente. Esa excepción es solo para añadir
o quitar una regla con persistencia: si ambas lecturas muestran el cambio pedido, se
anuncia como hecho aunque la escritura permanente agotara su plazo. Si el plazo que
vence es el de la interfaz, no hay excepción: se mata el proceso auxiliar,
`RuntimeMaxSec` queda como tope de la unidad, el estado se relee cuando el auxiliar ha
salido y el aviso se mantiene.

«Guardar permanente» continúa como acción avanzada con su confirmación global
existente: copia toda la configuración runtime, incluidas otras reglas. No se
utiliza para la persistencia de una regla individual.

Las pruebas simulan las cuatro operaciones, éxito, aplicación parcial,
denegación, fallos ambiguos, configuración solo permanente, validación y lectura
posterior, sin modificar el cortafuegos del equipo.

## Vista previa exacta antes de confirmar

Toda confirmación de un cambio privilegiado (reglas, política, zona, zona de una
interfaz, «Guardar permanente» y «Activar cortafuegos») usa la tarjeta `CommandConfirmationCard`
(`shell/core`), construida sobre `SecurityCard` (solo tokens de `Theme`). Antes
de poder pulsar «Confirmar» la tarjeta muestra lo que se va a ejecutar, sin
cambiar nada de lo que se ejecuta:

- **Comando de terminal** (`pkexec …`): el argv exacto, entrecomillado para
  `sh`, en un cuadro seleccionable. Aparece el botón «Copiar» y solo copia ese
  texto. En «Detalles técnicos» se ve el envoltorio real de `systemd-run`; los
  valores de las variables de sesión (`--setenv=DISPLAY=…`) se ocultan con «…»
  a propósito, para no mostrar datos de la sesión, y también la parte aleatoria
  del nombre de la unidad (`--unit=swayshell-priv-….service`), que cambia en cada
  ejecución. La tarjeta lo dice (texto `security.details_masked`, es/en) cuando se
  han ocultado valores; al ejecutar se usan los valores reales y el paso informa
  de ello con `detailsMasked`.
- **Llamada D-Bus**: bus, destino, objeto, interfaz y método, parámetros y firma
  reales, con la indicación de que Polkit pedirá autorización. No hay cuadro de
  comando ni «Copiar», porque no existe ningún comando que copiar; «Detalles
  técnicos» muestra solo como información la orden `gdbus` equivalente que se
  usa si Gio no está disponible; usa el mismo `gdbus` que elige el cliente
  (`firewalld_dbus.gdbus_executable()`, el primero existente y ejecutable de
  `GDBUS_PATHS`) y, si no hay ninguno, la tarjeta lo indica sin inventar una ruta
  (`fallbackAvailable: false`). «Activar cortafuegos» en firewalld es
  `org.freedesktop.systemd1.Manager.StartUnit('firewalld.service', 'replace')`
  y se presenta así, sin comando.
- Una regla de firewalld «Permanente» muestra, en el orden en que se ejecutan, la
  llamada D-Bus de runtime y después el comando `pkexec firewall-cmd --permanent …`;
  «Copiar» solo copia el comando de terminal, no la llamada D-Bus, que se ejecuta
  aparte; la tarjeta lo indica con una nota bajo la vista previa
  (`security.copy_partial`, es/en).

La vista previa la construye Python a partir de los mismos datos ya validados y
de los mismos constructores que ejecutan la acción: `preview_command()` (argv),
`preview_dbus()` y `firewalld_dbus.preview_call()` (llamada), reunidas en
`preview_action()`. QML nunca compone un comando. Se expone en modo de solo
lectura con `firewall_cli.py preview <backend> <zona predeterminada> <acción>
[argumentos…]`; el backend y la zona los aporta el servicio con el estado que ya
tiene, de modo que la vista previa no sondea nada, no ejecuta nada y no usa
privilegios. Se solicita solo al abrir la confirmación (o al cambiar su
alcance) y nunca al arrancar. Mientras carga, si falla o si no hay pasos, el
botón «Confirmar» queda bloqueado (fallo cerrado) y no se ofrece «Copiar». Al
confirmar, `FirewallView.confirmPending()` compara los argumentos de la acción
que se va a ejecutar (`actionArgs`) con los previsualizados (`previewArgs`); si
no coinciden no ejecuta nada y vuelve a pedir la vista previa, de modo que lo que
se ejecuta es exactamente lo que se mostró.

`MissingPackageCard` sustituye el aviso de paquete ausente: muestra el comando
que la persona puede ejecutar por su cuenta y, si hay terminal, un botón para
abrirla; no instala nada. Los iconos `shield`, `port` y `copy` de `Icons.qml`
sirven a estas tarjetas.

Las pruebas (`tests/unit/test_firewall_preview.py`, `test_security_cards.py` y la
prueba QML de `FirewallView`) comparan carácter a carácter la vista previa con el
argv y los argumentos D-Bus que recibe el ejecutor simulado, comprueban que la
activación de firewalld muestra `StartUnit` sin cuadro de comando ni «Copiar» y
que no hay colores fijos en los QML nuevos.

## Reintento en terminal

Si falta el agente de Polkit, **Recargar** o el cambio se repiten en una terminal
con `firewall_cli.py --terminal <idioma> <acción> [argumentos…]`. Antes de
detectar o ejecutar nada comprueba el idioma (`es` o `en`), que la acción sea
`status-auth` o uno de los cambios de la ventana (nunca una vista previa ni otra
lectura), su número de argumentos, que ninguno sea una opción salvo el
`--runtime`/`--permanent` final de las acciones que lo admiten y que
`set-enabled` solo reciba `on`. Si el cambio no es la lectura `status-auth`, detecta
después el backend y exige además lo que la ventana envía a ese backend:
`set-policy` y `remove-rule` solo con `ufw`; `set-zone`, `set-interface`,
`remove-port`, `remove-service` y `save-permanent` solo con firewalld; con firewalld,
`add-port`, `add-service`, `remove-port`, `remove-service` y `set-interface` solo con el
`--runtime`/`--permanent` final, y con `ufw` ni zona ni `--runtime`/`--permanent` en
`add-port` o `add-service`. Sin backend, el propio cambio informa de que no hay
cortafuegos compatible. Si algo no encaja, muestra «La acción solicitada no es
válida» y termina con código 2; sin terminal, como `root` o con menos de
dos argumentos (idioma y acción) termina igual, sin mensaje. `remove-port` y
`remove-service` exigen siempre la zona, como la ventana. Los valores (puerto,
zona, servicio, interfaz) los valida después el backend, como desde la ventana.

Cuando falla, la terminal muestra el mensaje traducido, la segunda causa si la
hay (por ejemplo, al guardar la parte permanente) y la salida del comando que
falló, en una sola línea, sin caracteres de control y recortada a 140 caracteres.
Los textos fijos en inglés del cliente D-Bus no se imprimen. La ventana muestra lo
mismo bajo el mensaje de error (también al fallar la lectura privilegiada de `ufw`),
porque el puente `firewall_cli.py` le entrega la segunda causa aparte (`causeKey`, una
clave del catálogo que la ventana traduce) y en `detail` solo lo que dijo el comando,
sin esa clave ni los textos fijos en inglés de D-Bus. Ese texto es la salida de error
del comando o, si está vacía, la estándar; no incluye «timeout» ni el texto en inglés
de un `OSError` cuando el comando no pudo arrancar. Si `status-auth` no llega a leer
las reglas, termina con código 1 y lo dice.

## Conexiones y registros

Las pestañas Conexiones y Registros consultan datos reales como usuario normal.
No cambian el cortafuegos, no solicitan autenticación y no ejecutan operaciones
con privilegios. Se actualizan al abrir la pestaña y con el botón Actualizar;
la instantánea anterior se retira al recargar y se limpian los avisos anteriores.
Si hay un error, timeout, fallo del proceso o JSON inválido, queda vacía y se
muestra el error de la consulta.

Conexiones ejecuta `ss -H -tunap`. Muestra hasta 100 sockets TCP/UDP en
escucha o establecidos (incluidos los UDP `UNCONN`, sockets ligados a un puerto),
con protocolo, estado, dirección local, dirección remota y proceso cuando sea
visible para el usuario. Omite líneas malformadas, protocolos ajenos y estados
transitorios. Se priorizan las conexiones establecidas antes de limitar las filas;
un aviso indica si la lista se ha truncado. Se aceptan direcciones y comodines
con ámbito de interfaz (`addr%dev`, `*%dev`). La lista tiene altura acotada y
desplazamiento vertical. Un socket visible no implica que una regla permita su tráfico.

Registros ejecuta `journalctl -u firewalld -n 100 --no-pager -o short`.
Son las últimas 100 líneas del diario de esa unidad, no un historial universal
de paquetes ni los registros de otros motores. El diario puede estar vacío o
ser inaccesible; la interfaz distingue falta de permisos, herramienta ausente
y fallo de consulta. Si journalctl advierte de visibilidad parcial, se muestra
el aviso incluso cuando devuelve algunas entradas con éxito.

Ninguna de estas pestañas llama a D-Bus ni a `getLogDenied`.

Ambos ejecutables se buscan solo en rutas absolutas fijas (`/usr/bin/ss`,
`/usr/sbin/ss` y `/usr/bin/journalctl`), nunca en `PATH`, de modo que un programa
del mismo nombre en otra carpeta no los sustituye; si no existe ninguno, la
pestaña indica que la herramienta falta. Se usan únicamente argumentos fijos,
sin intérprete de comandos.
Cada consulta tiene un plazo de 8 segundos. El análisis de conexiones examina
hasta 1 048 576 caracteres y 10 000 líneas antes de ordenar y devolver hasta
100 filas; alcanzar los límites de entrada también activa el aviso de truncamiento.
Los campos tienen hasta 512 caracteres y las líneas del diario hasta 1024.
Se eliminan escapes de terminal y caracteres de control; se conserva literalmente
el texto entre `<` y `>` y QML muestra los datos con `Text.PlainText`.

Las pruebas usan salidas simuladas, sin ejecutar estas consultas ni tocar
firewalld: `python3 -m unittest discover -s tests/unit -t . -p 'test_firewall.py'`.

## Teclado y accesibilidad

Tab recorre los controles de la página. Las pestañas, la duración, las zonas, las
interfaces, el tipo de regla, el protocolo y el servicio publican cuál está elegido, y
cada grupo de opciones tiene nombre. Los botones de política dicen si son de entrada o de
salida, y cada **Quitar** dice qué regla quita. La lista de conexiones y
registros toma el foco cuando no cabe entera y se desplaza con las flechas, AvPág, RePág, Inicio y Fin. Al cancelar o
confirmar, el foco vuelve al control que pidió la confirmación. Si ese control desaparece,
también al rehacerse las listas después del cambio, pasa al botón **Recargar**; si antes
se ha llevado el foco a otro sitio, no se mueve. Los títulos y los nombres de los campos
de la confirmación se parten en líneas en vez de recortarse.
