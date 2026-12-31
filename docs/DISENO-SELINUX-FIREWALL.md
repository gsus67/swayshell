# Diseño de la interfaz de SELinux y su convivencia con el cortafuegos (issue #150)

Documento de diseño para incorporar la gestión de **SELinux** en swayshell y
unificar su convivencia visual y operativa con el panel existente del
**cortafuegos (`firewalld` y `ufw`)** sobre Fedora y Sway.

> Alcance: este documento define únicamente el diseño de experiencia de usuario,
> pantallas, estados, sistema visual, arquitectura de componentes y plan de
> entrega. No introduce código QML ni Python.

---

## 0. Contrato de diseño y restricciones inviolables

Todo componente derivado de este diseño cumple sin excepciones las reglas del
proyecto (`AGENTS.md`) y los requisitos del issue #150:

| Restricción | Aplicación concreta en el diseño |
| --- | --- |
| **Nunca desactivar SELinux** | El modo (`Enforcing`, `Permissive`, `Disabled`) es de **solo lectura**. La interfaz nunca ofrece desactivar SELinux, nunca edita `/etc/selinux/config` para bajar protección ni ofrece pasar a `Permissive`. Si el equipo ya se encuentra en `Permissive`, la única acción disponible sobre el modo es **Volver a Enforcing** (`pkexec /usr/sbin/setenforce 1`, gramática y comprobaciones en 2.4.1), previa confirmación y Polkit. |
| **Nunca desactivar el cortafuegos (`firewalld` ni `ufw`)** | La interfaz **no ofrece desactivar ni detener** ninguno de los dos motores: ni interruptor, ni botón, ni atajo, ni entrada de menú. Si el motor está activo se muestra como estado protegido de solo lectura; solo si está detenido se ofrece el botón seguro **Activar cortafuegos**. Las acciones de apagado que existían ya están **retiradas del código**: `argv_set_enabled` (`lib/swayshell/firewall.py:636-644`) y `set_enabled` (`lib/swayshell/firewalld_dbus.py:338-343`) solo admiten `True`, y la vista solo ofrece la activación (`shell/core/FirewallView.qml:1419-1426`). No deben volver a introducirse (véase 2.5 y 5.1). |
| **Nunca desactivar Polkit ni ejecutar como `root`** | Toda escritura se solicita mediante Polkit (`pkexec` dentro de `systemd-run --user` o D-Bus con autorización interactiva), conservando `NoNewPrivileges=yes` en `systemd/swayshell.service`. Los helpers rechazan ejecutarse con `UID 0`. **La interfaz (ventana, tema, lecturas y vistas previas) corre siempre como el usuario de la sesión, sin privilegios.** Abrir la ventana y las lecturas normales no piden contraseña. Una consulta que necesite privilegios (la acción **Autorizar consulta**) y toda escritura (orden con `pkexec` o llamada D-Bus de `firewalld` con autorización interactiva) solicitan Polkit solo para esa orden o llamada, por separado y tras confirmar; es Polkit quien eleva únicamente esa orden o llamada y la interfaz nunca se eleva. |
| **Solo herramientas oficiales de Fedora** | Únicamente binarios en rutas absolutas de los paquetes oficiales de Fedora: `sestatus`, `getenforce`, `getsebool`, `setsebool`, `semanage`, `restorecon`, `matchpathcon`, `setenforce`, `sealert` (`setroubleshoot-server`), `firewall-cmd`, `ufw`, `pkexec`, `systemd-run`, `env` (paquete `coreutils`, ruta fija `/usr/bin/env`; se antepone a `pkexec` para fijar el idioma de `ufw` cuando falta `systemd-run`: `lib/swayshell/firewall.py:42,794`), `ss`, `journalctl` y `foot` (`ss` y `journalctl` se ejecutan desde las rutas absolutas fijas `/usr/bin/ss`, `/usr/sbin/ss` y `/usr/bin/journalctl`, sin buscarlos nunca en `PATH`: `lib/swayshell/firewall.py:47-48,1658-1673`), más `gdbus` (paquete `glib2`, solo como transporte alternativo de las llamadas D-Bus de `firewalld` cuando `Gio` no está disponible: `lib/swayshell/firewalld_dbus.py:18,297-318`), más `systemctl`, que **se ejecuta para lectura** (`is-active`, `lib/swayshell/firewall.py:1745-1750,2174,2410`, e `is-enabled`, `lib/swayshell/firewall.py:1759-1792`) y, como única escritura, `systemctl --user stop` de la unidad transitoria propia que agotó su plazo o cuya orden se cortó (`lib/swayshell/privileged_unit.py:36-45`, ejecutado en `lib/swayshell/firewall.py:819-835`), más `sudo` y `sudoedit` (paquete `sudo`), que **solo aparecen como texto** en el aviso de arranque (`sudo systemctl enable|unmask`, `sudoedit /etc/ufw/ufw.conf`) y nunca se ejecutan; las órdenes `enable` y `unmask` del aviso se muestran como texto para el usuario. Toda herramienta que la interfaz ejecute o muestre como comando exacto debe estar en esta lista y en `APPROVED_PROGRAM_PATHS`. Sin repositorios externos ni descargas. |
| **Sin sondeos al arrancar** | No se ejecuta ningún comando, lector ni consulta D-Bus de SELinux o cortafuegos al iniciar sesión o arrancar swayshell. Toda lectura se dispara bajo demanda al abrir la ventana, cambiar de sección o pulsar **Actualizar**. |
| **Sin telemetría ni conexiones externas** | Todo el flujo es estrictamente local. Ningún dato de alertas, políticas o reglas sale del equipo. |
| **Solo Fedora y Sway** | Sin texto, rutas ni dependencias de otras distribuciones ni de otros escritorios. |

### Inspiración visual y decisiones de descarte

La composición toma inspiración estructural de consolas administrativas limpias
(cabecera con píldora de estado, navegación lateral clara, tarjetas con borde
fino, filtros rápidos y filas con interruptores legibles), pero **descarta
explícitamente** cualquier patrón incompatible con swayshell y Fedora:

- **Descartado:** selector de modo `Enforcing | Permissive | Disabled` o
  interruptor maestro de apagado. El estado de SELinux se presenta como
  información de solo lectura.
- **Descartado:** porcentajes inventados («94 % protegido») o gráficas de
  actividad en tiempo real. Añaden ruido, exigen sondeos continuos y confunden
  al usuario; se sustituyen por contadores reales bajo demanda (política activa,
  booleanos activos —y modificados solo si se ha autorizado esa consulta— y
  avisos recientes).
- **Descartado:** carga de módulos de política personalizados (`.pp` /
  `semodule -i`) desde la interfaz gráfica. Queda fuera del alcance inicial por
  riesgo y complejidad.
- **Descartado:** botones «Aplicar solución» en un solo clic. Toda sugerencia
  de `setroubleshoot` valida primero el comando contra una lista blanca segura,
  muestra el comando exacto en lenguaje llano y exige confirmación y Polkit.
- **Descartado:** colores fijos o diseño exclusivo en modo oscuro. Toda la
  interfaz se vincula a `Theme.*` para adaptarse a los cuatro temas de swayshell
  (`retro-terminal`, `cielo`, `crystalshell`, `eleven`) en modo claro y oscuro,
  con la única excepción acotada de los tres colores de estado
  (`Theme.statusGood`, `Theme.statusWarn` y `Theme.statusBad`) de 4.1.
- **Adoptado del tema:** las maquetas HTML solo ilustran la composición; sus
  colores no se copian. Cada superficie, borde y texto de la interfaz real, y
  los estados que no son los tres colores de semáforo, salen de `Theme.*` y
  cambian al instante al cambiar el tema de swayshell, sin hojas de estilo
  propias. Los tres colores de estado (verde, amarillo y rojo) son la excepción
  acotada de 4.1: no cambian con el tema, solo de luminosidad entre modo oscuro
  y claro.

---

## 1. Principios de UX

1. **Bonita, serena y fácil de escanear.**
   Una ventana de seguridad no debe intimidar con muros de texto técnico. Cada
   pantalla sigue una jerarquía constante:
   - *Arriba:* tira de estado compacta con la información esencial de un vistazo.
   - *Centro:* una sola tarea principal por sección (buscar un booleano, revisar
     una regla local, entender un aviso o abrir un puerto).
   - *Debajo / plegable:* detalles técnicos avanzados solo para quien los pida.

2. **Lenguaje llano primero; término técnico como apoyo.**
   SELinux usa nombres crípticos (`httpd_can_network_connect`, `Enforcing`,
   `fcontext`, `AVC`). La interfaz traduce cada concepto a frases claras en
   español (e inglés en `i18n/en.json`), manteniendo el identificador técnico en
   segundo plano (`Theme.muted`, `Theme.labelFontSize`) para que quien siga
   documentación de Fedora pueda reconocerlo al instante:
   - `Enforcing` -> **Protección activa (`Enforcing`)** — *Bloquea y registra accesos no permitidos.*
   - `Permissive` -> **Solo registro (`Permissive`)** — *Registra avisos sin bloquear accesos.*
   - `Disabled` -> **Desactivado (`Disabled`)** — *SELinux no está cargado en el núcleo.*
   - `httpd_can_network_connect` -> **Permitir al servidor web abrir conexiones de red** (`httpd_can_network_connect`).

3. **Lecturas sin fricción; escrituras transparentes.**
   - Abrir la ventana o cambiar de sección **nunca** dispara una ventana de
     contraseña de Polkit por sorpresa. Si una consulta concreta requiere
     permisos elevados (por ejemplo listar `semanage` cuando el almacén local
     está restringido a `root`), se muestra una tarjeta explícita con el botón
     **Autorizar consulta**.
   - **Todo cambio de estado** pasa por la misma tarjeta de confirmación
     inline, situada en la parte superior del contenido (como ya hace
     `FirewallView.qml`), que muestra:
     1. Qué va a cambiar y qué implica, en lenguaje llano.
     2. El **comando exacto** que se ejecutará (seleccionable y copiable).
     3. La duración del cambio cuando aplica (**Hasta reiniciar** frente a
        **Permanente**).
     4. Botones `Cancelar` (con foco inicial) y `Confirmar`, seguidos del
        diálogo nativo de Polkit (`PolkitPromptWindow`).

4. **Por defecto, foco en lo que el usuario ha tocado.**
   Las políticas de Fedora tienen miles de reglas de contexto de archivos y
   cientos de booleanos. Mostrar 10 000 líneas rompe la usabilidad:
   - En **Contextos** se muestran por defecto las **reglas locales** (`-C`), con
     un comprobador rápido de ruta y buscador sobre el catálogo estándar cuando
     hace falta.
   - En **Booleanos** un buscador instantáneo y filtros por tema (`Cambios guardados`,
     disponible tras la consulta autorizada, sin los cambios temporales; `Web`,
     `Contenedores`, `Red`, `Archivos`, `SSH`, `Virtualización`) acotan la lista en segundos.
   - Las reglas de fábrica en SELinux y Cortafuegos llevan la marca
     **Sistema / Por defecto** y son de solo lectura.

5. **Convivencia natural entre SELinux y Cortafuegos.**
   Para el usuario, «proteger el equipo» es un único concepto mental, aunque
   SELinux controle qué pueden hacer los procesos y `firewalld` controle el
   tráfico de red. Ambos comparten una sola ventana (**Seguridad**), idéntica
   gramática visual y enlaces cruzados no intrusivos (por ejemplo, al etiquetar
   el puerto `2222/tcp` en SELinux, ofrecer saltar a Cortafuegos con `2222/tcp`
   pre-rellenado, sin aplicar nada automáticamente).

6. **Accesible y operable con teclado.**
   Toda acción funciona con `Tab`, flechas, `Intro`, `Espacio` y `Esc`:
   - `Esc` cancela una confirmación abierta; si no hay confirmación, cierra la
     ventana.
   - Clic fuera del marco cierra la ventana (excepto mientras Polkit o la
     terminal de respaldo están pidiendo autenticación).
   - Todos los controles exponen `Accessible.role`, `Accessible.name` y estado
     comprobable, reutilizando `ListRow`, `IconButton` y `ConfirmationButtons`.

---

## 2. Mapa de pantallas y wireframes ASCII

### 2.0 Convivencia con el cortafuegos y navegación

La ventana anterior `FirewallWindow.qml` (cuyo título ya era `SwayShell Security`)
evolucionó hacia **`SecurityWindow.qml`**, una ventana unificada con dos áreas
hermanas —**SELinux** y **Cortafuegos**— accesibles desde:

- **Inicio -> Sistema -> Seguridad**:
  - `SELinux` -> abre `SecurityWindow` en `selinux-summary`.
  - `Cortafuegos` -> abre `SecurityWindow` en `firewall`.
  - `Discos` -> mantiene su submenú actual (las reglas creadas por *Reparar
    iconos y miniaturas* quedan visibles en *SELinux -> Contextos -> Archivos*).
  - `Inicio de sesión automático` -> mantiene su vista actual (`SecurityPage.qml`).
- **IPC (`swayshell`)**:
  - `swayshell open selinux` -> abre en `selinux-summary`.
  - `swayshell open firewall` -> mantiene compatibilidad exacta y abre en `firewall`.
  - `swayshell open security` -> abre en la última sección visitada de la sesión (por defecto `selinux-summary`).

```text
Inicio -> Sistema -> Seguridad
  |
  +--> [SELinux] --------+
  |                      v
  +--> [Cortafuegos] --> +----------------------------------------------------+
                         |            Ventana unificada: Seguridad            |
                         +----------------------------------------------------+
                         |  SELINUX                  |  CORTAFUEGOS           |
                         |  1. Resumen (solo lect.)  |  5. Cortafuegos        |
                         |  2. Booleanos             |     - Reglas           |
                         |  3. Contextos             |     - Zonas            |
                         |     - Archivos            |     - Conexiones       |
                         |     - Puertos  <--enlace-->     - Registros        |
                         |  4. Avisos (sealert)      |                        |
                         +---------------------------+------------------------+
```

**Disposición adaptable según el ancho de pantalla:**
- **Ancho >= 820 px** (marco centrado de hasta `920 px`, dejando `4 * Theme.spacing`
  de margen respecto al borde de la pantalla): barra lateral izquierda fija de
  `196 px` con dos grupos (`SELINUX` y `CORTAFUEGOS`) y área principal con
  desplazamiento (`StableFlickable` + `ThemedScrollBar`).
- **Ancho < 820 px** (por ejemplo pantallas compactas o divisores pequeños): la
  barra lateral se pliega automáticamente en una fila `Flow` de pestañas
  superiores con `IconButton`, conservando el mismo contenido y sin recortes.

---

### 2.1 Pantalla: SELinux — Resumen de estado

Consulta bajo demanda al abrir: `sestatus`, `getenforce`, `getsebool -a` y
recuento de avisos si `sealert` está disponible sin pedir contraseña. Es una
pantalla de solo lectura cuya única excepción de escritura es el botón
`[Volver a Enforcing]`. La tarjeta **Dominios permisivos** es la excepción a la
consulta al abrir, no a «solo lectura», porque no escribe nada: **no lee al
abrir ni con un temporizador**, solo cuando se pide y con autorización. Muestra
«Aún no se han comprobado los dominios permisivos.» y un botón `[Comprobar
dominios permisivos (autorización)]`. El botón enseña primero la orden exacta
(`/usr/bin/pkexec /usr/sbin/semanage permissive -l`, o `/usr/bin/semanage` si es
la ruta oficial que hay en la máquina, según `SEMANAGE_PATHS`; la acción
`list-permissive` del puente) y solo la lanza tras confirmar; el resultado se valida (lista cerrada de
nombres de dominio y de tipo `builtin`/`custom`, con tope de tamaño) y cualquier
otra orden o un fallo se muestra como error de lectura
(`selinux.permissive_read_failed`; un plazo vencido o una salida demasiado grande
conservan su texto, `selinux.timeout` y `selinux.output_too_large`), nunca como
«Ningún dominio es permisivo.»; lo mismo vale para la vista previa de la orden.
La tarjeta no añade ni quita dominios. El
resultado **se olvida** al cerrar la ventana, al pulsar `[Actualizar]`, al volver
a Enforcing y cada vez que se vuelve a leer el resumen (lista, orden y error; lo
hace `SelinuxService.refresh()`), así que al reabrir hay que volver a comprobar y
no se enseña un resultado antiguo sin edad; mientras el proceso de una lectura
anterior siga vivo no se acepta otra. Cerrar la ventana no mata la lectura (su
aviso de Polkit vive en una unidad de `systemd-run --user` que matar el proceso
no detiene): descarta su respuesta y el servicio sigue ocupado hasta que el
proceso termina solo (95 s como máximo, el peor caso del ayudante: 75 s de la
orden más la parada de su unidad; a los 105 s, el plazo de la interfaz, esta lo
corta sin avisar).

La lectura pide un aviso de Polkit y la ventana nunca abre dos a la vez, con un
único criterio para todo lo que puede abrir uno (un cambio, una lectura con
autorización, una terminal que pide la contraseña de sudo): espera mientras
**otro** servicio de la ventana tiene un aviso abierto (SELinux, contextos, el
cortafuegos y la terminal que instala un paquete), aunque un clic fuera haya
cerrado la ventana y se vuelva a abrir. Del cortafuegos solo cuentan
`status-auth`, los cambios y la terminal de la contraseña; las lecturas de
estado, conexiones y registros no piden Polkit y no cuentan. Las terminales que
instalan un paquete (cortafuegos y Avisos) también esperan. Mientras se lee
(`permissiveLoading`): la página «Resumen» queda bloqueada (no se puede elegir
otra), `[Actualizar]` queda desactivado y `open selinux` no vuelve a leer el
resumen (eso descartaría la lectura con su aviso abierto). Mientras el proceso de
una lectura descartada no ha terminado (`permissiveRunning`) el resumen sigue
usable y puede leerse otra vez (eso no abre ningún aviso), pero `[Comprobar
dominios permisivos (autorización)]` y `[Volver a Enforcing]` quedan
desactivados (el texto dice «Aún termina una lectura anterior»). En los dos
casos los demás cambios de la ventana (booleanos, contextos, puertos, soluciones
de Avisos, cortafuegos y las terminales de instalación) tampoco empiezan, pero
sus recargas sin Polkit (la lista de booleanos) siguen disponibles: solo las
frena el propio servicio de la página. La ventana cede el teclado a Polkit en
cualquier página mientras trabaje algún servicio que pueda pedir autorización
(SELinux, contextos, la lectura de dominios permisivos y el cortafuegos; de este
último, fuera de su página, solo mientras puede pedirla), también al reabrirla en
otra página. Solo cubre los avisos de esta ventana: otros programas del sistema
pueden abrir los suyos.

```text
+----------------------------------------------------------------------------------+
| [Escudo] Seguridad                         [Actualizar]  [x Cerrar]              |
|          SELinux activo (Enforcing) · Politica targeted                          |
+--------------------+-------------------------------------------------------------+
| SELINUX            |  +-------------------------------------------------------+  |
| > [o] Resumen      |  | ESTADO DE SELINUX                                     |  |
|   [=] Booleanos    |  |  [(*) Proteccion activa: Enforcing]                   |  |
|   [#] Contextos    |  |  Politica cargada: targeted   Configuracion: enforcing|  |
|   [!] Avisos  (3)  |  |  SELinux protege aplicaciones y archivos del sistema. |  |
|                    |  |  Esta interfaz no permite desactivarlo.               |  |
| CORTAFUEGOS        |  +-------------------------------------------------------+  |
|   [*] Cortafuegos  |  +-------------------------------------------------------+  |
|       Activo       |  | DOMINIOS PERMISIVOS                                   |  |
|       Zona: public |  |  Aun no se han comprobado los dominios permisivos.    |  |
|                    |  |  [Comprobar dominios permisivos (autorizacion)]       |  |
|                    |  +-------------------------------------------------------+  |
|                    |                                                             |
|                    |  +-------------------------+ +---------------------------+  |
|                    |  | POLITICA Y BOOLEANOS    | | AVISOS RECIENTES          |  |
|                    |  |  Politica: targeted     | |  [!] 3 avisos registrados |  |
|                    |  |  148 activos de 342     | |  Ultimo: hace 12 min      |  |
|                    |  |  [Ver booleanos ->]     | |  [Revisar avisos ->]      |  |
|                    |  +-------------------------+ +---------------------------+  |
|                    |                                                             |
|                    |  +-------------------------------------------------------+  |
|                    |  | ULTIMAS DENEGACIONES (SETROUBLESHOOT)     [Ver todas] |  |
|                    |  |  [!] Aviso · nginx intento escribir en /var/www/cache |  |
|                    |  |      Hace 12 min · Solucion sugerida     [Revisar ->] |  |
|                    |  |  [i] Aviso · sshd en puerto no estandar 2222/tcp      |  |
|                    |  |      Hace 2 h · Etiqueta de puerto       [Revisar ->] |  |
|                    |  +-------------------------------------------------------+  |
+--------------------+-------------------------------------------------------------+
```

**Variante cuando SELinux está en `Permissive`:**
La tarjeta superior cambia el borde a `Theme.statusWarn`, muestra la píldora
`[!] Solo registro: Permissive` y ofrece un único botón seguro:
`[Volver a Enforcing]` (que abre la confirmación con el comando exacto
`setenforce 1`). Nunca existe botón inverso hacia `Permissive` ni `Disabled`.

**Variante cuando SELinux está en `Disabled`:**
Borde `Theme.statusBad`, píldora `[x] Desactivado: Disabled`, texto explicativo
de que el núcleo arrancó sin SELinux y que esta ventana no modifica parámetros
de arranque ni `/etc/selinux/config`. Las pestañas `Booleanos`, `Contextos` y
`Avisos` muestran el estado vacío informativo correspondiente.

---

### 2.2 Pantalla: SELinux — Booleanos

Carga inicial sin privilegios con `getsebool -a` + catálogo local de
descripciones en lenguaje llano (`i18n/es.json` y `i18n/en.json`). Los cambios
usan `setsebool` (temporal) o `setsebool -P` (permanente) tras confirmación.

```text
+----------------------------------------------------------------------------------+
| [Escudo] Seguridad                         [Actualizar]  [x Cerrar]              |
|          SELinux · Booleanos (148 activos de 342)                                |
+--------------------+-------------------------------------------------------------+
| SELINUX            |  +-------------------------------------------------------+  |
|   [o] Resumen      |  | BOOLEANOS DE SELINUX                                  |  |
| > [=] Booleanos    |  |  [Buscar por servicio, permiso o nombre...         ]  |  |
|   [#] Contextos    |  |  [Todos] [Cambios guardados*] [Web] [Contenedores]    |  |
|   [!] Avisos  (3)  |  |  [Red] [Archivos] [SSH] [Virtualizacion]              |  |
|                    |  +-------------------------------------------------------+  |
| CORTAFUEGOS        |                                                             |
|   [*] Cortafuegos  |  [Tarjeta de confirmacion aqui cuando hay un cambio]        |
|       Activo       |                                                             |
|       Zona: public |  +-------------------------------------------------------+  |
|                    |  | RESULTADOS (mostrando 5 de 342)                       |  |
|                    |  |                                                       |  |
|                    |  |  Permitir al servidor web conectar a la red    [ ON ] |  |
|                    |  |  httpd_can_network_connect                            |  |
|                    |  |  ---------------------------------------------------  |  |
|                    |  |  Permitir al servidor web leer carpetas home   [OFF ] |  |
|                    |  |  httpd_enable_homedirs                                |  |
|                    |  |  ---------------------------------------------------  |  |
|                    |  |  Permitir acceso USB a maquinas virtuales      [ ON ] |  |
|                    |  |  virt_use_usb                                         |  |
|                    |  |  ---------------------------------------------------  |  |
|                    |  |  Permitir contenedores gestionar cgroups       [OFF ] |  |
|                    |  |  container_manage_cgroup                              |  |
|                    |  |  ---------------------------------------------------  |  |
|                    |  |  Permitir inicio de sesion sysadm por SSH      [OFF ] |  |
|                    |  |  ssh_sysadm_login                                     |  |
|                    |  |                                                       |  |
|                    |  |  [i] Descripciones del catalogo local. Persistencia   |  |
|                    |  |      y cambios locales: sin consultar.                |  |
|                    |  |      [Cargar personalizaciones completas (Polkit)]    |  |
|                    |  +-------------------------------------------------------+  |
+--------------------+-------------------------------------------------------------+
```

**Comportamiento de interacción:**
- Pulsar cualquier fila (`ListRow`) o su interruptor **no ejecuta** `setsebool`
  al instante: arma la tarjeta de confirmación con el comando exacto, el
  selector `Hasta reiniciar` (`setsebool <nombre> on/off`) vs `Permanente`
  (`setsebool -P <nombre> on/off`), y vuelve el interruptor al estado real del
  sistema si el usuario cancela.
- **Información de persistencia solo con fuente autorizada.** La carga inicial
  (`getsebool -a`) solo aporta el nombre y el valor actual (`on`/`off`); por eso
  las filas no muestran etiquetas «Permanente», «Cambio guardado» ni «Sin cambio guardado»
  mientras no se haya consultado la fuente real. Esa información solo aparece
  si se obtiene con una herramienta autorizada de solo lectura
  (`semanage boolean -l -C`, que puede requerir autorización): hasta entonces
  el pie de la tarjeta indica «Persistencia y cambios locales: sin consultar» y
  el botón **Cargar personalizaciones completas (Polkit)**. Tras cargarla, cada
  fila añade junto al nombre técnico `Cambio guardado` o `Sin cambio guardado`,
  y las etiquetas se descartan al pulsar **Actualizar**. `semanage boolean -l -C`
  solo lista los cambios guardados en la política (`-P`): un cambio temporal
  («Hasta reiniciar») no aparece, y la nota, la confirmación y el mensaje de
  lista vacía lo dicen. Nunca se infieren ni se inventan.
- El filtro **Cambios guardados** (`*` en el esquema: sin consultar hasta tener
  esa consulta) se completa tras consultar `semanage boolean -l -C`; si aún no
  se ha cargado, pulsar la píldora informa de que no se ha consultado (nunca
  muestra «0» ni una lista vacía) y abre la tarjeta de confirmación de la
  lectura (`chooseCategory("modified")`): solo muestra la orden exacta, y la
  lectura sigue sin hacerse hasta pulsar **Confirmar**. Esa misma tarjeta se abre
  con el botón **Cargar personalizaciones completas (Polkit)**; hay, pues, dos
  formas de pedirla y ninguna lee sin confirmación. Mientras la tarjeta está
  abierta no se puede armar un cambio de booleano. La búsqueda
  mira el nombre técnico y la descripción en lenguaje claro (sin distinguir
  mayúsculas ni acentos); el catálogo de descripciones es una lista cerrada
  de booleanos conocidos (`selinux.booldesc_<nombre>`, en es y en en), y un
  booleano sin descripción muestra su nombre técnico.

---

### 2.3 Pantalla: SELinux — Contextos (Archivos y Puertos)

Sub-navegación superior con dos pestañas (`Archivos` y `Puertos`). Por defecto
lista solo las **reglas locales** (`-C`) para mantener la pantalla limpia y
segura.

#### Sub-pestaña A: Contextos de archivos (`semanage fcontext` + `restorecon`)

```text
+----------------------------------------------------------------------------------+
| [Escudo] Seguridad                         [Actualizar]  [x Cerrar]              |
|          SELinux · Contextos de archivos y puertos                               |
+--------------------+-------------------------------------------------------------+
| SELINUX            |  [ Archivos ]  [ Puertos ]                                  |
|   [o] Resumen      |                                                             |
|   [=] Booleanos    |  +-------------------------------------------------------+  |
| > [#] Contextos    |  | COMPROBAR ETIQUETA DE UNA RUTA (SOLO LECTURA)         |  |
|   [!] Avisos  (3)  |  |  [/srv/mi-web                          ] [Comprobar]  |  |
|                    |  |  Etiqueta actual:   unconfined_u:object_r:var_t:s0    |  |
| CORTAFUEGOS        |  |  Esperada politica: system_u:object_r:httpd_sys_...   |  |
|   [*] Cortafuegos  |  +-------------------------------------------------------+  |
|       Activo       |                                                             |
|       Zona: public |  +-------------------------------------------------------+  |
|                    |  | REGLAS LOCALES DE ARCHIVOS (2)       [+ Nueva regla]  |  |
|                    |  |  +-- formulario desplegable al pulsar + Nueva regla + |  |
|                    |  |  | Ruta o patron: [/srv/web(/.*)?                 ] | |  |
|                    |  |  | Tipo SELinux:  [httpd_sys_rw_content_t      v ] | |  |
|                    |  |  | [x] Aplicar etiquetas al guardar (restorecon -R) | |  |
|                    |  |  | Ruta a reetiquetar: [/srv/web                  ] | |  |
|                    |  |  |                               [Revisar cambio ->]| |  |
|                    |  |  +--------------------------------------------------+ |  |
|                    |  |                                                       |  |
|                    |  |  +--------------------------------------------------+ |  |
|                    |  |  | LOCAL   /mnt/Juegos(/.*)?                        | |  |
|                    |  |  | Tipo: user_home_t · Todos los archivos  [Quitar] | |  |
|                    |  |  +--------------------------------------------------+ |  |
|                    |  |  +--------------------------------------------------+ |  |
|                    |  |  | LOCAL   /srv/web(/.*)?                           | |  |
|                    |  |  | Tipo: httpd_sys_rw_content_t            [Quitar] | |  |
|                    |  |  +--------------------------------------------------+ |  |
|                    |  +-------------------------------------------------------+  |
+--------------------+-------------------------------------------------------------+
```

**Guardas de seguridad obligatorias para contextos de archivos:**
- El campo de ruta y el de tipo aplican la **gramática estricta de 2.4.1**
  (rechazo por defecto): ruta absoluta sin metacaracteres salvo el sufijo
  `(/.*)?`, sin `..`, estrictamente por debajo de una raíz permitida explícita
  (`/srv`, `/mnt`, `/media`, `/var/www`, `/home`) y tipo de la lista cerrada. El
  **validador puro** rechaza además rutas relativas, caracteres de control y
  raíces críticas del sistema (`/`, `/etc`, `/usr`, `/bin`, `/sbin`, `/lib`,
  `/lib64`, `/boot`, `/dev`, `/proc`, `/sys`, `/run`). El selector `Tipo SELinux`
  solo ofrece los tipos de la lista cerrada.
- Las **comprobaciones previas** (capa separada de 2.4.1, que sí observa el
  sistema) rechazan enlaces simbólicos en la ruta de destino, comprueban antes de
  ejecutar `semanage fcontext -a` los conflictos con reglas o equivalencias
  locales existentes (mismo principio documentado en `docs/STARTMENU.md` para
  `/mnt/<nombre>`) y comprueban antes de `restorecon -R`, en `/proc/self/mounts`,
  que no existan sistemas de archivos montados dentro de la carpeta objetivo.
- El botón `[Quitar]` solo aparece en reglas locales (`-C`); las reglas del
  sistema son de solo lectura. Ejecuta `semanage fcontext -d <patrón>` y, después,
  `restorecon -R <ruta base>` como **segundo paso de la misma tarjeta**, sin
  «paso siguiente» ni `followUp` aparte (gramática y reversión en 2.4.1): si el
  primero falla, el segundo no se ejecuta; si la carpeta ya no existe, solo se
  ejecuta la baja de la regla; si el segundo falla, la baja sigue aplicada y la
  tarjeta ofrece reintentar solo el reetiquetado (3.2, «Cambio parcial»).

#### Sub-pestaña B: Contextos de puertos (`semanage port`)

```text
+----------------------------------------------------------------------------------+
| [Escudo] Seguridad                         [Actualizar]  [x Cerrar]              |
|          SELinux · Contextos de archivos y puertos                               |
+--------------------+-------------------------------------------------------------+
| SELINUX            |  [ Archivos ]  [ Puertos ]                                  |
|   [o] Resumen      |                                                             |
|   [=] Booleanos    |  +-------------------------------------------------------+  |
| > [#] Contextos    |  | ETIQUETAS LOCALES DE PUERTOS (1)  [+ Etiquetar puerto]|  |
|   [!] Avisos  (3)  |  |  +-- formulario desplegable ------------------------+ |  |
|                    |  |  | Puerto o rango: [2222       ]  [TCP] [UDP]       | |  |
| CORTAFUEGOS        |  |  | Tipo SELinux:   [ssh_port_t                  v ] | |  |
|   [*] Cortafuegos  |  |  | Solo tipos de la lista cerrada (ver 2.4.1)       | |  |
|       Activo       |  |  |                               [Revisar cambio ->]| |  |
|       Zona: public |  |  +--------------------------------------------------+ |  |
|                    |  |                                                       |  |
|                    |  |  +--------------------------------------------------+ |  |
|                    |  |  | LOCAL · TCP   2222 -> ssh_port_t                 | |  |
|                    |  |  | [Abrir 2222/tcp en Cortafuegos ->]      [Quitar] | |  |
|                    |  |  +--------------------------------------------------+ |  |
|                    |  +-------------------------------------------------------+  |
|                    |                                                             |
|                    |  +-------------------------------------------------------+  |
|                    |  | PUERTOS DE LA POLITICA (SOLO LECTURA)                 |  |
|                    |  |  [Filtrar por puerto o tipo (ej. 443, http)...     ]  |  |
|                    |  |  SISTEMA · TCP  http_port_t   80, 443, 8008, 8080...  |  |
|                    |  |  SISTEMA · TCP  ssh_port_t    22                      |  |
|                    |  +-------------------------------------------------------+  |
+--------------------+-------------------------------------------------------------+
```

**Quitar una etiqueta local de puerto:** `[Quitar]` solo aparece en reglas
locales (`-C`) y abre la confirmación de `pkexec /usr/sbin/semanage port -d -p
<proto> <puerto>` (gramática, comprobación previa de que la regla es local y
reversión en 2.4.1).

**Enlace cruzado con Cortafuegos:**
Al pulsar `[Abrir 2222/tcp en Cortafuegos ->]`, la ventana cambia a la sección
**Cortafuegos**, abre el formulario `+ Nueva regla` en modo puerto y rellena
`2222` + `TCP`. El usuario revisa la zona, confirma la acción tal como la
muestra la vista previa de 3.1 (en `firewalld`, la llamada D-Bus `addPort` al
estado en ejecución y, si elige **Permanente**, además el `argv` `pkexec
/usr/bin/firewall-cmd --permanent --zone=<zona> --add-port=2222/tcp`; en `ufw`,
el `argv` `pkexec /usr/sbin/ufw allow 2222/tcp`) y autoriza con Polkit; nunca se
abre un puerto automáticamente.
*Implementado en el PR 5b:* el enlace solo se muestra para un puerto único (los
rangos no lo tienen), cambia de página y rellena el formulario
(`FirewallView.prefillPort`); no confirma ni llama a ninguna acción del cortafuegos.

---

### 2.4 Pantalla: SELinux — Avisos de denegaciones (`setroubleshoot` / `sealert`)

Consulta bajo demanda mediante `/usr/bin/sealert` (paquete oficial
`setroubleshoot-server`).

```text
+----------------------------------------------------------------------------------+
| [Escudo] Seguridad                         [Actualizar]  [x Cerrar]              |
|          SELinux · 3 avisos de denegacion recientes                              |
+--------------------+-------------------------------------------------------------+
| SELINUX            |  +-------------------------------------------------------+  |
|   [o] Resumen      |  | AVISOS DE DENEGACION (SETROUBLESHOOT)                 |  |
|   [=] Booleanos    |  |  [Todos (3)] [Con solucion aplicable (2)]             |  |
|   [#] Contextos    |  |  [Buscar por programa o ruta...                    ]  |  |
| > [!] Avisos  (3)  |  +-------------------------------------------------------+  |
|                    |                                                             |
| CORTAFUEGOS        |  +-------------------------------------------------------+  |
|   [*] Cortafuegos  |  | [!] AVISO  nginx intento escribir en /var/www/cache   |  |
|       Activo       |  |     Hace 12 min · 4 veces · Permiso: write (dir)      |  |
|       Zona: public |  |                                                       |  |
|                    |  |  ACCION SUGERIDA (confianza alta)                     |  |
|                    |  |  Cambiar la etiqueta de /var/www/cache para permitir  |  |
|                    |  |  escritura al servidor web y reaplicarla.             |  |
|                    |  |  > semanage fcontext -a -t httpd_sys_rw_content_t \   |  |
|                    |  |      '/var/www/cache(/.*)?'                           |  |
|                    |  |  > restorecon -R /var/www/cache                       |  |
|                    |  |  [Ver detalles tecnicos v]    [Revisar y aplicar...]  |  |
|                    |  +-------------------------------------------------------+  |
|                    |                                                             |
|                    |  +-------------------------------------------------------+  |
|                    |  | [!] AVISO  app-local intento una accion sin solucion  |  |
|                    |  |            automatica sencilla                        |  |
|                    |  |     Ayer · 1 vez · Permiso: execmem (process)         |  |
|                    |  |                                                       |  |
|                    |  |  SUGERENCIA AVANZADA (SOLO LECTURA)                   |  |
|                    |  |  Esta solucion compilaria un modulo de politica local.|  |
|                    |  |  Revisala con cuidado antes de ejecutarla a mano:     |  |
|                    |  |  +--------------------------------------------------+ |  |
|                    |  |  | ausearch -c 'app-local' --raw | audit2allow ...  | |  |
|                    |  |  +--------------------------------------------------+ |  |
|                    |  |  [Ver detalles tecnicos v]         [Copiar comando]   |  |
|                    |  +-------------------------------------------------------+  |
+--------------------+-------------------------------------------------------------+
```

**Clasificación estricta de soluciones sugeridas por `sealert`:**
- **Aplicables con confirmación y Polkit (lista blanca cerrada):**
  1. `setsebool -P <booleano> <on|off>` (booleano y valor según la gramática 2.4.1).
  2. `restorecon [-R] <ruta>` (ruta según la gramática 2.4.1; el `-v` que
     pueda traer una sugerencia no pasa al `argv`, véase 2.4.1).
  3. `semanage fcontext -a -t <tipo> <patron>` seguido de `restorecon` (tipo de lista cerrada y patrón según 2.4.1).
  4. `semanage port -a -t <tipo> -p <tcp|udp> <puerto>` (tipo de lista cerrada, protocolo y puerto según 2.4.1).
  Las sugerencias de `sealert` no se ejecutan ni se copian al `argv`: primero las
  analiza el adaptador de 2.4.2 (normalización cerrada de `1`/`0`, rutas de
  binarios y comillas) que produce campos tipados, y solo después el validador
  de 2.4.1 construye el `argv`. Una sugerencia que el adaptador no reconozca
  **exactamente** o que el validador rechace se trata como avanzada de solo
  lectura (rechazo por defecto); no existe «aplicar de todos modos».
  Las sugerencias del wireframe anterior son el texto original de `sealert`
  (con comillas simples y sin ruta absoluta); la tarjeta de confirmación de 3.1
  muestra siempre el `argv` ya validado, con rutas absolutas, `pkexec` y el valor
  normalizado.
- **Solo lectura con botón Copiar (nunca ejecutables desde botón):**
  - Cualquier sugerencia que use `audit2allow`, `semodule`, tuberías, redirecciones o comandos fuera de la lista blanca.
  - Una sugerencia de `sealert` que use `setenforce` (con `0`, `1` o cualquier argumento) se **descarta**: ni se muestra ni se ofrece copiarla. `setenforce 1` solo existe en el botón **Volver a Enforcing** del Resumen (2.4.1), nunca como sugerencia.

#### 2.4.1 Gramática estricta de la lista blanca (rechazo por defecto)

Es la **única** definición de entrada válida para toda escritura de SELinux,
venga del formulario, de una sugerencia de `sealert` (ya convertida a campos
tipados por el adaptador de 2.4.2) o de la CLI (`selinux_cli.py`). Cubre **todas**
las escrituras: `setsebool`, `semanage fcontext -a`/`-d`, `semanage port
-a`/`-d`, `restorecon` y `setenforce 1`.

**Dos capas separadas:**
1. **Validador puro** (`lib/swayshell/selinux.py`): funciones sin entrada/salida
   (no leen el sistema de archivos, no consultan `/proc`, no ejecutan
   subprocesos, no leen reloj ni entorno) que devuelven el `argv` o lanzan
   `SelinuxError`. Reciben como parámetros los datos del sistema ya obtenidos
   (por ejemplo `known_names` de `getsebool -a`, las rutas absolutas de los
   binarios detectados y, si procede, la lista de reglas locales leída antes).
   **Todo lo que no encaje exactamente se rechaza**, sin normalizar, recortar ni
   «corregir» la entrada. No se usan expresiones regulares para decidir
   permisos: las regex solo comprueban la forma de un token ya aislado; la
   autorización sale de listas cerradas.
2. **Comprobaciones previas** (`lib/swayshell/selinux_preflight.py`, capa
   distinta): lo que exige observar el sistema —enlaces simbólicos en la ruta
   (`os.lstat` por componente), conflictos con reglas locales de archivos,
   montajes anidados (`/proc/self/mounts`), existencia previa de la regla que se
   va a quitar y modo actual (`getenforce`)—. Se ejecutan **solo después** de que
   el validador acepte, antes de mostrar la confirmación y de nuevo justo antes
   de lanzar el proceso privilegiado (el sistema puede haber cambiado entre
   ambos momentos). Un fallo bloquea la acción con una clave
   `selinux.preflight.*` propia, distinta de los errores de validación, sin tocar
   nada. Ninguna comprobación previa puede ampliar lo que el validador admite. La
   consulta de cuentas de las carpetas personales (`refuse_account_homes`, tabla de
   2.4.1, fila **Carpetas personales**) también es de esta capa: lee la base de
   cuentas del sistema y el dueño de las carpetas de la ruta (`SystemAccounts`),
   solo al previsualizar, aplicar o revisar una regla de archivo (nunca al
   arrancar), y solo puede rechazar más, nunca admitir más; el validador puro y
   `build_set_file_context` no leen nada.
   **Solo lee lo que un usuario puede leer** (el único programa que ejecuta es
   `getenforce`); `semanage fcontext -l -C` y `semanage port -l -C` fallan sin
   privilegios porque el almacén de la política (`/var/lib/selinux`) es de root,
   así que no son una base posible de una comprobación sin Polkit:
   - **Archivos:** las reglas locales y las equivalencias salen de los archivos
     que `semanage` mantiene legibles, `file_contexts.local`, `file_contexts.subs`
     y `file_contexts.subs_dist`, en `contexts/files/` de la política activa
     (`/etc/selinux/<política>/`, con `<política>` = `SELINUXTYPE` de
     `/etc/selinux/config`, validada contra `targeted`, `minimum` o `mls`). Los
     lectores son inyectables en las pruebas, son de solo lectura y acotados, y un
     archivo ausente es «sin reglas»; uno ilegible o con otra forma es
     `selinux.preflight.read_failed` (se rechaza, no se repara); lo mismo vale
     para `SELINUXTYPE` entre comillas o con comentario al final (se quitan
     antes de compararlo con la lista cerrada) y para una regla local de más de
     4096 caracteres. Se rechazan: el mismo patrón (con o sin `(/.*)?`), una
     regla con sufijo que cubre la ruta nueva, una regla por debajo de la nueva
     (una regla es una expresión regular sobre la **ruta entera**, y `.` casa
     con cualquier carácter, también con `/`: `/srv/w.b` etiqueta `/srv/web` y
     `/srv/a.b` etiqueta también `/srv/a/b`, y `/srv/.+` todo lo que cuelga de
     `/srv` a cualquier profundidad; dos rutas coinciden si algún archivo casa
     con ambas, y «debajo de» es el sufijo `(/.*)?`, un `/` final seguido de
     cualquier cosa. Se decide sin motor de expresiones regulares con el
     producto de dos autómatas lineales sobre la ruta completa —con `/` como
     literal, `.` como cualquier carácter, `\.` como un punto literal, `+` como
     sufijo del átomo anterior, búsqueda en anchura
     (cola `deque` con `popleft`) sobre pares de estados, a lo sumo 256×256—,
     así `w.b` y `we+b`, `v1.2` y `v.12`, o `/srv/.+` y `/srv/x/y` coinciden
     aunque ninguno case con el otro; una ruta con más de dos `+` en un
     componente, con un `+` que no repite nada, que sigue a un `/` o a otro
     `+`, con un `\` que no escapa un `.`, o demasiado larga para el autómata,
     no se evalúa y se da por coincidente; las rutas sin `.`, `+` ni `\` se
     comparan como texto sin límite. El patrón **nuevo** se compara tal como lo
     recibe `semanage` (con cada `.` escapado), así que `/srv/a.b` no choca con
     una regla `/srv/axb`; el `+` y el `.` sin escapar solo se leen aquí de reglas
     que ya existen. Una regla que no es una ruta simple se acota por su
     comienzo literal, que termina antes del componente donde deja de serlo y,
     si ese componente empieza por un cuantificador (`*`, `?`, `{`), también
     antes del nombre anterior (el cuantificador actúa sobre la `/` previa y
     puede quitarla: `/srv/web/*x` casa con `/srv/webx`); sin nombre que
     quede, choca con todo),
     y una equivalencia (`subs` o `subs_dist`) cuya ruta base sea igual al
     **origen** o esté debajo de él (lo único que valida `semanage`: una ruta
     que empieza por `origen/`) y, con el sufijo `(/.*)?`, también aquella cuyo
     origen quede debajo de la ruta base (lo que hay bajo él se etiqueta por la
     equivalencia y no por la regla nueva). El destino se ignora (con `/var/home /home` o
     `/etc/extensions/* /` no se bloquearía todo `/home` ni todas las rutas), y
     el origen se corta en su primer componente que no es un nombre plano (`*`).
   - **Puertos:** no hay archivo legible, así que las reglas se piden con dos
     acciones **explícitas y privilegiadas**, `list-local-ports`
     (`pkexec semanage port -l -C`) y `list-policy-ports` (`pkexec semanage
     port -l`) —igual que `list-permissive` (`pkexec semanage permissive -l`,
     la lista de dominios permisivos de la pantalla Resumen, con su
     `preview-list-permissive` y un plazo propio de 105 s en la interfaz)—,
     con el mismo transporte `systemd-run --user`, `argv` validado,
     plazo de 75 s y claves de error propias. Son lecturas: nunca se lanzan
     solas ni al abrir la ventana, y su orden exacto se muestra como en
     cualquier acción privilegiada. La interfaz pasa el resultado (listas de
     `{type, protocol, port}`) como parámetros JSON finales: el alta
     (`preview-port`/`set-port`) lleva la local y, de la política, las reglas
     que comparten algún puerto con el nuevo (como mucho 256); la baja
     (`preview-remove-port`/`remove-port`), solo la local. El puente las vuelve
     a validar (`decode_local_ports`: forma exacta, tipos y puertos con la
     gramática de la fila **Puerto**, tope de reglas y de tamaño). **Aplicar no
     vuelve a listar** (no hay otra confirmación de Polkit). Sin las listas
     necesarias se rechaza (`selinux.preflight.ports_not_loaded`): no se cuenta
     con que `semanage` rechace un duplicado, porque puede modificar la regla
     existente. El alta es un conflicto si una regla local del mismo protocolo
     comparte algún puerto con la nueva, si la política tiene ese mismo puerto
     o rango, o si una regla de la política comparte algún puerto y su tipo no
     es uno de los genéricos (`reserved_port_t`, `hi_reserved_port_t`,
     `unreserved_port_t`, `ephemeral_port_t`). La baja exige una regla local
     con exactamente ese puerto o rango. Las reglas `sctp` y `dccp` de las
     listas se ignoran: ninguna acción las toca y no deben bloquear las de
     `tcp` y `udp`.

| Operación | Gramática admitida (todo lo demás se rechaza) |
| --- | --- |
| **Booleano** (`setsebool [-P]`) | El nombre debe aparecer **literalmente** en la lista devuelta por `getsebool -a` en esa misma consulta (igualdad exacta, sin patrones). El valor es solo `on` u `off` (se rechazan `1`, `0`, `true`, mayúsculas y vacío). Los indicadores son únicamente `-P` o ninguno. |
| **Etiqueta de archivos** (`semanage fcontext -a -t`) | **Tipo:** elemento de una lista cerrada de tipos de contenido definida como constante en `lib/swayshell/selinux.py`, inicialmente `httpd_sys_content_t`, `httpd_sys_rw_content_t`, `httpd_cache_t`, `samba_share_t`, `public_content_t`, `public_content_rw_t`, `user_home_t`, `container_file_t` y `virt_image_t`; no basta con que acabe en `_t` ni con que el tipo exista en la política. **Patrón:** ruta absoluta formada por componentes `[A-Za-z0-9._@+-]{1,255}` separados por `/`, con el único metacaracter permitido el sufijo estándar `(/.*)?` al final; sin `..`, sin componentes `.` ni vacíos (`//`), sin un `+` justo detrás de un `.` (`.+` casa también con `/`), sin espacios, comillas, `*`, `?`, `[`, `]`, `{`, `}`, `\|`, `^`, `$`, `\`, caracteres de control ni nuevas líneas, con un máximo de 4096 caracteres la ruta y, al crear la regla, de 512 la expresión que recibe `semanage` (con cada `.` escapado). **Sin `+` en ningún componente del patrón:** `semanage` lo lee como expresión regular y `+` repite el carácter anterior (`/srv/c++` etiquetaría `/srv/cc`, `/srv/my+dir` etiquetaría `/srv/mydir` y `/srv/+x` etiquetaría `/srv/x`, nunca la carpeta elegida); el `+` sí sigue siendo válido en la ruta de `restorecon` (literal) y se entiende en las reglas ya existentes que lee la comprobación previa. **El `.` sí se admite** (`.config`, `v1.2`, `sitio.example.com`) y no se rechaza: la interfaz maneja la ruta literal y solo el `argv` de `semanage` lleva cada `.` escapado como `\.` (`fcontext_regex`: `/srv/a.b(/.*)?` se envía como `/srv/a\.b(/.*)?`; el sufijo va tal cual), porque un `.` sin escapar casa con cualquier carácter, `/` incluido, y `/srv/a.b` etiquetaría también `/srv/axb` y `/srv/a/b`. `restorecon`, la vista previa del reetiquetado, la comprobación previa del recorrido y la reversión usan la ruta literal; el `argv` mostrado en la vista previa es el escapado, el que se ejecuta. |
| **Reetiquetado** (`restorecon [-R]`) | Ruta absoluta con la misma gramática de componentes, **sin** sufijo ni metacaracteres. El único indicador admitido es `-R`. **Sin `-x`, a propósito** (`restorecon -x` no baja a un directorio con otro `st_dev`): en btrfs, el sistema de archivos por defecto de Fedora, cada subvolumen anidado tiene su propio `st_dev` y no figura en `/proc/self/mounts`, así que con `-x` `restorecon` se saltaría esos subvolúmenes (uno creado por el usuario en `/srv` o `/home`, el almacenamiento btrfs de `podman` sin privilegios) sin avisar y devolvería éxito mientras la confirmación promete reetiquetar «todo lo que hay dentro»; la comprobación previa no los detecta. **Ventana entre la comprobación y la orden:** no son atómicas. El orden ya era este y una prueba (`tests/unit/test_selinux.py`) lo fija: el modo se lee primero, y el recorrido de la ruta y la lectura de montajes van los últimos, justo antes de lanzar la orden (y otra vez antes del reetiquetado de una regla recién aplicada o quitada, y del que lanza una sugerencia de Avisos). Se estrecha, no se cierra. Riesgo residual: mientras `pkexec` autentica y arranca `restorecon`, quien pueda escribir en una carpeta superior podría cambiar un componente por un enlace simbólico, y un montaje que aparezca dentro de la carpeta sí se recorrería; `restorecon` no tiene opción para rechazar enlaces y aplica la etiqueta que la política da al archivo real, nunca una elegida por el usuario, así que lo peor es que archivos fuera de la carpeta recuperen su etiqueta por defecto. **Sin `-v`**: con `-v` `restorecon` escribe una línea por archivo cambiado, y en una carpeta grande la salida superaría `OUTPUT_LIMIT` (256 KiB) y el proceso se mataría a medias. Al reetiquetar, la salida se vacía y se descarta (`discard`, sin límite y sin matar el proceso), de modo que la vista previa y lo ejecutado son exactamente el mismo `argv`. |
| **Raíces permitidas** (fcontext y restorecon) | Lista explícita y cerrada: `/srv`, `/mnt`, `/media`, `/var/www` y `/home`. La ruta debe quedar **por debajo** de una raíz, comparando por componentes, no por texto: `/srv/web` es válida; `/srv` (igualdad con la raíz), `/srvx/web`, `/srv/../etc` y cualquier ruta fuera de la lista se rechazan. Las raíces críticas de 2.3 se rechazan además como comprobación redundante, nunca como sustituto de la lista de raíces permitidas. |
| **Carpetas personales** (alta de regla) | La ruta se valida también contra `/home`, con cualquier tipo: se rechaza (`selinux.home_type_refused`) cualquier tipo de la lista, `user_home_t` incluido, sobre cualquier ruta de `/home` con un componente que empiece por `.` (la carpeta oculta y lo que contiene, y también un archivo oculto suelto, como `/home/ana/.netrc`), con o sin `(/.*)?`: esas rutas tienen etiquetas propias (`ssh_home_t`, `gpg_secret_t`) y la regla las sustituiría en el siguiente `restorecon`. Sobre `/home/<usuario>` entero (con o sin `(/.*)?`) se rechaza también todo tipo, `user_home_t` incluido: la carpeta contiene `.ssh` y `.gnupg`, y el `restorecon -R` que sigue a la regla les cambiaría `ssh_home_t` y `gpg_secret_t` por el tipo de la regla (y con un tipo de servicio, además, dejaría entrar a ese servicio); una carpeta personal ya tiene su etiqueta normal y no necesita regla. La baja no se limita, para poder quitar reglas antiguas, y esa baja no ofrece reponerlas. La confirmación dice quién gana acceso con cada tipo (conocido por la política, no comprobado en un equipo real). **Cuentas reales:** además de la ruta (dentro de `/home`, `/home/<nombre>` se toma por una carpeta personal y toda parte oculta se rechaza), al previsualizar, aplicar o revisar la regla (nunca al arrancar) la capa 2 consulta las cuentas del equipo, todas las de la base del sistema, también las de servicio (`ftp`, un usuario `git` con carpeta en `/srv/git`) y `root`, sin `nobody` ni los ids sin asignar (sin umbral de uid: no se lee `/etc/login.defs` ni otro archivo que la base; un árbol web cuyo dueño es `root` o `apache` no es una carpeta personal porque solo cuenta la carpeta que es la carpeta personal de su dueño), y rechaza con el mismo `selinux.home_type_refused` y con cualquier tipo la carpeta personal de cualquiera de ellas aunque esté anidada (`/home/dominio/ana`) o fuera de `/home` (`/srv/ana`), lo oculto que haya dentro de ella y, con `(/.*)?`, la carpeta que la contenga (`/srv/grupo(/.*)?` si `/srv/grupo/ana` es una carpeta personal): su `restorecon -R` alcanzaría las carpetas `.ssh` y `.gnupg` de esa cuenta y sustituiría `ssh_home_t` y `gpg_secret_t` (riesgo de seguridad). Las cuentas se obtienen de la base del sistema (`getpwall`) y, para las que un servicio de directorio no enumera, por el nombre que sugiere cada carpeta de la ruta (`ana`, `ana@dominio`, `dominio\ana`; `getpwnam`) y por el dueño de la carpeta (`getpwuid`), siempre en esa acción y nunca al arrancar. La ruta y cada carpeta personal se comparan tal como están escritas y con sus enlaces resueltos (`os.path.realpath`; `/home` puede ser un enlace a `/var/home`). Con `(/.*)?`, si la carpeta de la regla existe, `SystemAccounts.homes_below` recorre además las carpetas que hay debajo (`os.scandir`, sin seguir enlaces, hasta 20000 carpetas —los archivos no se cuentan— y 16 niveles; se detiene en la primera carpeta personal que encuentra), pregunta el dueño de cada una (`getpwuid` sobre su uid) y rechaza la regla si esta alcanza la carpeta personal de su dueño o algo oculto en ella, aunque la carpeta recorrida sea otra de esa cuenta (así se reconoce `/srv/grupo/ana` aunque un servicio de directorio no enumere a `ana`); falla cerrado: una carpeta ilegible o que desaparece durante el recorrido, superar un límite o no poder resolver la base rechaza con `selinux.home_scan_refused` (que dice que no se pudieron comprobar las carpetas, no que la ruta sea una carpeta personal; en una baja solo implica no ofrecer reponer la regla); una base inexistente o que no es una carpeta no tiene nada debajo, y sin `(/.*)?` no se recorre nada. `list_alerts` comparte una sola instantánea de las cuentas (`AccountsSnapshot`) entre todas sus sugerencias, de modo que las carpetas personales se calculan una vez por llamada y solo si alguna sugerencia de regla de archivo lo necesita. El filtro de la interfaz (`SelinuxContexts.js`) no puede saberlo sin consultar las cuentas, así que solo aplica lo que dice la ruta; el rechazo del ayudante llega al previsualizar y se muestra con su texto en español e inglés. **Límites que quedan:** una cuenta que el sistema ni enumera ni reconoce por ese nombre ni por el dueño de su carpeta (otro nombre de cuenta y la carpeta aún sin crear) pasa por una carpeta visible cualquiera; una carpeta personal que se crea o se asigna después de escribir la regla no se ve (se comprueba al actuar el usuario); y `/home/ana/docs(/.*)?` abarca también las subcarpetas ocultas. |
| **Puerto** (`semanage port -a -t -p`) | **Protocolo:** solo `tcp` o `udp` (minúsculas). **Puerto:** entero decimal de 1 a 65535 sin signo ni ceros a la izquierda, o rango `N-M` con 1 ≤ N < M ≤ 65535. **Tipo:** elemento de una lista cerrada, inicialmente `ssh_port_t`, `http_port_t`, `dns_port_t`, `smtp_port_t`, `vnc_port_t` y `syncthing_port_t`. |
| **Quitar etiqueta de archivos** (`semanage fcontext -d`) | `argv` = `[pkexec, semanage, "fcontext", "-d", <expresión>]`. Un único indicador `-d` y un único argumento posicional: la **expresión** del patrón, con exactamente la gramática del patrón de `semanage fcontext -a` (misma ruta absoluta, sin `+`, mismo sufijo `(/.*)?` opcional, mismas raíces permitidas) y con cada `.` escapado como `\.` igual que en el alta. Sin `-t`, sin `-a`, sin `-D` (borrado total de reglas locales), sin `-m` ni ningún otro indicador. Que el patrón exista como regla **local** es una comprobación previa (lectura de `file_contexts.local`, igualdad exacta de cadena con la expresión escapada, tal como `semanage` la guardó; véase la capa 2), no del validador. En una tarjeta son dos pasos: `semanage fcontext -d <patrón>` y `restorecon -R <ruta base>`; si el primero falla no se ejecuta el segundo, y si la carpeta ya no existe solo se ejecuta el primero. |
| **Quitar etiqueta de puerto** (`semanage port -d`) | `argv` = `[pkexec, semanage, "port", "-d", "-p", <tcp\|udp>, <puerto>]`. Protocolo y puerto o rango con la gramática de la fila **Puerto**; sin `-t`, sin `-a`, sin `-D`, sin `-m`. Que el par protocolo/puerto exista como regla **local** es una comprobación previa contra las reglas que la acción `list-local-ports` devolvió a la interfaz (igualdad exacta; véase la capa 2), no del validador y no una lectura de `semanage port -l -C` como usuario. Sin esos datos se rechaza (`selinux.preflight.ports_not_loaded`). |
| **Volver a Enforcing** (`setenforce 1`) | `argv` = `[pkexec, setenforce, "1"]`: exactamente un argumento posicional cuyo valor es la cadena literal `1`. Se rechazan `0`, `Enforcing`, `enforcing`, `Permissive`, `permissive`, `Disabled`, `-1`, `01`, `1 ` (con espacio), vacío, cualquier indicador y cualquier argumento adicional. `validate_set_enforcing()` no recibe ningún parámetro de usuario: el valor `1` es una constante del módulo. Que el modo actual sea `Permissive` es una comprobación previa (`getenforce`): con `Enforcing` no hay nada que hacer y con `Disabled` el botón no existe. `setenforce 1` dura solo hasta reiniciar: si `configMode` es `permissive`, la confirmación (`selinux.enforcing_confirm_restart`) y el resultado (`selinux.enforcing_applied_until_restart`, que elige la interfaz; el ayudante responde `selinux.enforcing_applied`) avisan de que el equipo volverá a `permissive` al encenderse; si es `disabled`, la confirmación (`selinux.enforcing_confirm_disabled`) y el resultado (`selinux.enforcing_applied_disabled`) avisan de que arrancará con SELinux desactivado. |
| **Reglas comunes** | Un solo valor por argumento (el `argv` nunca se concatena en una cadena); sin ejecutar en un intérprete de shell; el `argv` lo construye únicamente el validador, con `pkexec` como primer elemento y rutas absolutas de binarios oficiales; la vista previa se obtiene del mismo `argv` con `shlex.join` (el entrecomillado es solo de visualización, para que **Copiar** sea seguro en un intérprete; el `argv` ejecutado no contiene comillas); la lista de tipos solo se amplía mediante un PR que la modifique. |

**Reversión de cada operación** (siempre es una acción nueva, con su propia
confirmación, vista previa y Polkit; nunca automática):

| Operación aplicada | Reversión ofrecida | Notas |
| --- | --- | --- |
| `setsebool [-P] <b> <v>` | Mismo `setsebool` con el valor contrario y el mismo `-P`, usando el valor leído de `getsebool` **antes** de aplicar | Sin `-P` el cambio ya se pierde al reiniciar. |
| `semanage fcontext -a` | `semanage fcontext -d <mismo patrón>` y después `restorecon -R <ruta base>` si la carpeta existe (cada paso con su `argv` validado) | `-d` no reetiqueta archivos: el `restorecon` posterior devuelve los archivos a la política vigente. El dato tipado (`revert`) es solo `{"action": "remove-context", "pattern"}`: `remove-context` decide por sí mismo si hay carpeta que reetiquetar, así que la interfaz pide de nuevo su vista previa antes de revertir y muestra esa, no `revertCommands`. |
| `semanage port -a` | `semanage port -d -p <proto> <puerto>` | Sin pasos adicionales. |
| `semanage fcontext -d` / `port -d` | Volver a añadir la regla con `-a`, con el tipo anotado antes de quitarla (de `file_contexts.local` para archivos; de las reglas pasadas por la interfaz para puertos) | El tipo se vuelve a validar contra la lista cerrada; si ya no está en ella, o abriría una carpeta personal (fila **Carpetas personales**), no se ofrece. En archivos, la reversión (`relabelPath` = la base) añade el `restorecon -R <base>` si la carpeta existe, como la del alta. |
| `restorecon [-R]` | Ninguna automática: solo aplica la política vigente y no guarda las etiquetas anteriores | Para volver atrás se quita la regla que causó el cambio (fila de `fcontext`) y se repite `restorecon`. |
| `setenforce 1` | **Ninguna** desde la interfaz | Volver a `Permissive` está prohibido por diseño (no se ofrece nunca); quien lo necesite lo hace fuera de swayshell, bajo su responsabilidad. |

Si una operación de dos pasos queda a medias (`fcontext -a` aplicado y
`restorecon` fallido), la reversión (`fcontext -d`) y el reintento
(`restorecon`) se muestran como comandos exactos con la misma tarjeta (véase 3.2,
«Cambio parcial»). Lo mismo vale para quitar una regla (`fcontext -d` aplicado y
`restorecon` fallido: queda el reintento solo del reetiquetado). Si el **primer**
paso agota su plazo, no se sabe si se aplicó: el resultado es también parcial y
el reintento repite la misma acción, segura porque la comprobación previa rechaza
entonces el duplicado (alta) o la regla ya ausente (baja). Si la operación tenía
segundo paso, el resultado trae también `relabelRetry` (el reetiquetado
recursivo): si el primer paso sí se aplicó, repetir la acción se rechaza y el
`restorecon -R` pendiente solo se puede reintentar con él.

**Pruebas negativas del validador puro** (en `tests/unit/test_selinux.py`, cada
caso debe lanzar `SelinuxError` y **no** invocar ningún subproceso **ni acceder
al sistema de archivos**; la prueba lo impone sustituyendo `subprocess`, `os` y
`open` por trampas que fallan si se usan):
- Booleano: nombre que no figura en `known_names` aunque cumpla la forma;
  valor `1`, `0`, `true`, `ON`, `On` o vacío (el validador **no** normaliza);
  nombre con espacios, `=`, `;`, `\n` o prefijo `-`; indicadores como `-N` o
  `--help`.
- fcontext `-a`: tipo `shadow_t` o `etc_t` (acaban en `_t` pero no están en la
  lista); tipo con mayúsculas o con `:`; patrón relativo; patrón con `..`, `//`,
  `/./`, `*`, `[a-z]`, `.+` (solo, o dentro de un componente: `/srv/.+`,
  `/srv/a.+`, `/srv/..+`, porque `.` casa también con `/`), cualquier `+`
  (`/srv/c++`, `/srv/my+dir`, `/srv/+x`: en la expresión de `semanage` repite el
  carácter anterior), `|`, `(/.*)*`,
  `(/.*)?/x` o `(/.*)?` en medio;
  ruta igual a una raíz (`/srv`), raíz con prefijo parecido (`/srvx/a`), `/etc/x`,
  `/usr/x`, `/home/../etc`; ruta de más de 4096 caracteres; salto de línea o
  carácter de control. Con cualquier tipo de la lista, `user_home_t` incluido, también
  `/home/ana`, `/home/ana(/.*)?`, `/home/ana/.ssh`, `/home/ana/.config/app(/.*)?` y
  `/home/ana/docs/.git(/.*)?` (`selinux.home_type_refused`).
  Estos casos literales (incluidos `(/.*)*`, `[a-z]`, `08080`, `9000-8000`,
  `unreserved_port_t`, `/home/../etc` y `/usr/x`) están todos en las pruebas.
- fcontext `-d` y port `-d`: indicadores `-D`, `-a`, `-t`, `-m` o repetidos;
  patrón o puerto fuera de la gramática de la operación `-a`; más de un
  argumento posicional.
- restorecon: cualquier metacaracter, el sufijo `(/.*)?`, indicadores `-v`,
  `-F`, `-i`, `-n` o repetidos.
- Puerto: protocolo `sctp`, `TCP`, `tcp,udp` o vacío; puerto `0`, `65536`,
  `-1`, `08080`, `80a`, rango invertido `9000-8000` o con extremo fuera de
  1-65535; tipo `unreserved_port_t` o `port_t` fuera de la lista.
- `setenforce`: no existe parámetro de usuario; la prueba comprueba que el único
  `argv` posible termina en la constante `1` y que ningún camino del módulo
  construye `0`, `Permissive` ni `Disabled`.

**Pruebas negativas de las comprobaciones previas** (en
`tests/unit/test_selinux_preflight.py`, con directorios temporales y ejecutor
inyectado y lectores de archivos inyectados; cada caso lanza una clave
`selinux.preflight.*` y no muta nada): ruta que atraviesa un enlace simbólico;
conflicto con una regla local existente (mismo patrón con o sin `(/.*)?`,
ascendiente con sufijo, regla por debajo, componente con `.` o `+` como
expresión regular, base igual o bajo el origen de una equivalencia de `subs` y
`subs_dist` con el `subs_dist` real de Fedora, sin bloquear `/home` ni
`/mnt`); montaje anidado dentro de la carpeta de `restorecon -R`; regla a
quitar que no figura en `file_contexts.local` o en las reglas de puertos pasadas
(por ejemplo, una regla del sistema); alta o baja de puerto sin las listas
necesarias; puertos y rangos que se solapan con reglas locales o de la
política; reglas `sctp`/`dccp` que no bloquean;
`setenforce 1` con el
modo en `Enforcing` o `Disabled`; cambio del sistema entre la confirmación y la
ejecución (la segunda comprobación bloquea).

#### 2.4.2 Análisis de sugerencias de `sealert` (adaptador, fuera del validador)

`sealert` redacta sus soluciones para personas: suele usar `1`/`0` en
booleanos, nombres de binario sueltos o con `/sbin/…`, y rutas entre comillas
simples (`'/var/www/cache(/.*)?'`). El validador de 2.4.1 rechaza todo eso, por
lo que la traducción vive en un **adaptador** propio
(`lib/swayshell/selinux_alerts.py`) que solo produce **campos tipados**
(operación, booleano, valor, tipo, patrón, ruta, protocolo, puerto, indicadores)
y nunca un `argv` ni una cadena ejecutable. El `argv` lo construye después el
validador, que vuelve a comprobar cada campo desde cero.

**Reglas del adaptador** (cualquier incumplimiento = sugerencia avanzada de solo
lectura, con el motivo en «Ver detalles técnicos»):
1. **Una sola orden por sugerencia**, de hasta 1024 caracteres, sin caracteres
   de control ni saltos de línea (la continuación `\` + salto no se admite).
   El único recorte permitido es un prefijo `# ` o `$ ` inicial (indicador de
   `sealert`).
2. **Troceado cerrado**, sin intérprete de shell ni `shlex`: los argumentos se
   separan por un único espacio; un argumento puede ir completo entre comillas
   simples o dobles; **des-comillado** solo si las comillas abren y cierran el
   argumento entero, no hay otras comillas dentro y el contenido no incluye
   `$`, `` ` `` ni `\`. Fuera de comillas un argumento solo admite
   `[A-Za-z0-9._/@+:=-]`; `|`, `;`, `&`, `<`, `>`, `(`, `)`, `*`, `?`, `$`,
   `` ` `` y `\` fuera de comillas rechazan la sugerencia entera. El contenido
   ya des-comillado se entrega tal cual al validador, que aplica la gramática
   sin más correcciones.
3. **Programa**: el primer argumento debe ser exactamente `setsebool`,
   `restorecon` o `semanage`, o su ruta absoluta `/usr/sbin/<nombre>`,
   `/sbin/<nombre>` o `/usr/bin/<nombre>`. Cualquier otra ruta (`/tmp/…`,
   relativa, con `~`, otro directorio) o nombre (`Setsebool`, `setenforce`,
   `audit2allow`) se rechaza. El texto de `sealert` se **descarta** y se usa la
   ruta absoluta del binario detectado por `selinux.py` (normalización de
   `/sbin` y `/usr/sbin`: la ejecución siempre usa la ruta detectada).
4. **Booleanos**: valor `1` → `on`, `0` → `off`; `on` y `off` se aceptan tal
   cual; cualquier otro (`true`, `yes`, `ON`, vacío, `1;`) se rechaza. Forma
   única `setsebool [-P] <booleano> <valor>`; se rechaza `-P` repetido, el
   booleano con `=` y varios pares booleano/valor. El nombre se valida contra
   `getsebool -a` en el validador, no aquí.
5. **`restorecon`**: indicadores `-R` y `-v` sueltos, cada uno como mucho una vez,
   en cualquier orden; el adaptador **descarta `-v`** y solo conserva `-R`
   (el validador de 2.4.1 no admite `-v`; se muestra como normalización «`-v`
   retirado»); agrupados (`-Rv`), `-F`, `-i`, `-n` o cualquier otro se
   rechazan. Un único argumento de ruta.
6. **`semanage fcontext`**: solo la forma `fcontext -a -t <tipo> <patrón>`, en ese
   orden; `-d`, `-m`, `-D`, `-e` y cualquier otro indicador se rechazan. Un
   `restorecon` que acompañe a la sugerencia **no se toma de `sealert`**: el
   flujo añade su propio `restorecon -R` derivado del patrón (2.3) y la línea de
   `sealert` solo se muestra como información.
7. **`semanage port`**: solo la forma `port -a -t <tipo> -p <tcp|udp> <puerto>`;
   marcadores como `PORT_TYPE` o listas `a,b` se rechazan porque no están en la
   lista cerrada ni cumplen la gramática de puerto.
8. **Límites**: como máximo 20 sugerencias por aviso y 200 avisos por consulta;
   los avisos van del más reciente al más antiguo por `lastSeen` y el resto (los más
   antiguos **de lo leído**; la salida de `sealert` se lee hasta 4 MiB y lo posterior al
   corte no se ve) se ignora y se indica «hay más avisos» sin ejecutarlos.
9. **Rechazo por defecto**: lo que no coincide con ninguna de las cuatro formas
   anteriores (incluido todo `setenforce`, `semodule`, `audit2allow`,
   tuberías, redirecciones, `;`, `&&`, `$(...)` o argumentos extra) no genera
   campos tipados y se muestra solo como texto copiable (o se descarta, en el
   caso de `setenforce`, según 2.4).

La confirmación muestra el `argv` ya validado y, en «Ver detalles técnicos», el
texto original de `sealert` junto con las normalizaciones aplicadas (por ejemplo,
«`1` → `on`», «`/sbin/restorecon` → `/usr/sbin/restorecon`», «comillas
retiradas»).

**Pruebas del adaptador** (en `tests/unit/test_selinux_alerts.py`, con fixtures de
salida de `sealert` y sin subprocesos): aceptación de `setsebool -P b 1` →
campos `b`/`on`; `setsebool b 0` → `off`; `/sbin/restorecon -v '/srv/web'` y
`/usr/sbin/semanage fcontext -a -t httpd_sys_rw_content_t '/srv/web(/.*)?'` →
campos tipados correctos; rechazo de `setsebool -P b true`, `/tmp/semanage …`,
`restorecon -Rv /srv/web`, comilla sin cerrar, comillas dentro del argumento,
`'$(id)'`, `;` y `|` fuera de comillas, `PORT_TYPE`, `setenforce 0`, `semodule -i`,
una sugerencia con más de 1024 caracteres y varias órdenes en una línea. Además,
una prueba de integración con el validador comprueba que todo campo aceptado por
el adaptador pero rechazado por el validador (por ejemplo, un tipo fuera de la
lista) queda como avanzada de solo lectura y nunca produce `argv`.

---

### 2.5 Pantalla: Cortafuegos (`firewalld` y `ufw`) con el mismo estilo

Reutiliza la arquitectura actual de `FirewallView.qml`, `FirewallService.qml`,
`lib/swayshell/firewall.py` y `lib/swayshell/firewalld_dbus.py`, adaptada a la
ventana unificada y alineada con la regla 3 (`AGENTS.md`): **no hay ninguna
acción que permita desactivar `firewalld` o `ufw`**. La vista cubre
los dos motores con las mismas garantías (`BACKENDS = ("firewalld", "ufw")` en
`lib/swayshell/firewall.py:56`); el wireframe siguiente muestra `firewalld` y las
diferencias de `ufw` se describen justo después. En ninguno de los dos hay
interruptor, botón, atajo ni entrada de menú para apagar: el control de estado
queda como indicador de solo lectura.

```text
+----------------------------------------------------------------------------------+
| [Escudo] Seguridad                         [Actualizar]  [x Cerrar]              |
|          Cortafuegos activo (firewalld) · Zona predeterminada: public            |
+--------------------+-------------------------------------------------------------+
| SELINUX            |  +-------------------------------------------------------+  |
|   [o] Resumen      |  | ESTADO DEL CORTAFUEGOS (FIREWALLD)                    |  |
|   [=] Booleanos    |  |  [(*) Activo · Protegiendo la red]   Zona: public     |  |
|   [#] Contextos    |  |  Entrada no autorizada: Rechazar   Salida: Permitir   |  |
|   [!] Avisos  (3)  |  +-------------------------------------------------------+  |
|                    |                                                             |
| CORTAFUEGOS        |  [ Reglas ]  [ Zonas ]  [ Conexiones ]  [ Registros ]       |
| > [*] Cortafuegos  |                                                             |
|       Activo       |  [Tarjeta de confirmacion con comando exacto aqui]          |
|       Zona: public |                                                             |
|                    |  +-------------------------------------------------------+  |
|                    |  | REGLAS DE ENTRADA (ZONA: public)     [+ Nueva regla]  |  |
|                    |  |  +-- formulario desplegable ------------------------+ |  |
|                    |  |  | [Puerto o rango] [Servicio comun]                | |  |
|                    |  |  | [8080 o 8000-8010     ] [TCP] [UDP] [+ Abrir]    | |  |
|                    |  |  | [i] Si un servicio confinado usa un puerto no    | |  |
|                    |  |  |     estandar, revisa tambien SELinux -> Puertos. | |  |
|                    |  |  +--------------------------------------------------+ |  |
|                    |  |                                                       |  |
|                    |  |  [v Guardar reglas temporales como permanentes]       |  |
|                    |  |                                                       |  |
|                    |  |  [*] SSH         22/tcp     Permitido          [ ON ] |  |
|                    |  |  [*] HTTP        80/tcp     Sin permiso        [OFF ] |  |
|                    |  |  [*] HTTPS       443/tcp    Sin permiso        [OFF ] |  |
|                    |  |  [*] WireGuard   51820/udp  Sin permiso        [OFF ] |  |
|                    |  |  [*] Syncthing   22000/tcp  Sin permiso        [OFF ] |  |
|                    |  |                                                       |  |
|                    |  |  [Todas las reglas y detalles v]                      |  |
|                    |  +-------------------------------------------------------+  |
+--------------------+-------------------------------------------------------------+
```

**Si `firewalld` está detenido (estado inactivo):**
La tarjeta de estado cambia el borde a `Theme.statusWarn`, muestra
`[!] Inactivo · El cortafuegos no esta protegiendo el equipo` y ofrece un único
botón `[Activar cortafuegos]`. La activación de `firewalld` se hace con la
llamada D-Bus de systemd `StartUnit` (`lib/swayshell/firewalld_dbus.py:28,338-343`),
que **no es un `argv`** (la interfaz no ejecuta `systemctl` para mutar servicios
del sistema: esa herramienta figura para lectura y para parar su propia unidad de
usuario al agotar un plazo o cortarse la orden). Su confirmación
muestra, por tanto, la **llamada D-Bus real** con el formato de 3.1
(`org.freedesktop.systemd1.Manager.StartUnit` con los parámetros
`('firewalld.service', 'replace')`), sin caja de comando ni botón **Copiar**, y
la explicación en lenguaje llano de que se activará el servicio del cortafuegos
con autorización de Polkit. Una vez activo, el botón desaparece y no existe
opción de desactivación.

**Variante `ufw`:**
- Mismo diseño de tarjeta de estado, reglas, conexiones y registros; la pestaña
  **Zonas** no existe (`ufw` no tiene zonas; en `FirewallView.qml` solo se
  muestra con `backend === "firewalld"`) y en su lugar se muestran las políticas
  de entrada, salida y enrutado (`argv_set_policy`).
- **Estado protegido:** si `ufw` está activo se muestra como estado de solo
  lectura, sin interruptor. `ufw disable` y `argv_set_enabled(..., False)`
  **no pueden construirse ni invocarse** desde ninguna capa.
- **Si `ufw` está detenido:** la tarjeta pasa a `Theme.statusWarn` y ofrece un único
  botón `[Activar cortafuegos]`. Su confirmación muestra el comando exacto,
  generado del mismo `argv` que se ejecuta (`argv_set_enabled` con `True`,
  `lib/swayshell/firewall.py:636-644`) y con `ufw` y `pkexec` en la lista de
  herramientas permitidas: `pkexec /usr/sbin/ufw --force enable` (ruta absoluta
  tal como la resuelve el detector de binarios). El envoltorio
  `systemd-run --user …` que añade `wrap_privileged_argv` es común a todas las
  mutaciones y se muestra solo en «Ver detalles técnicos» (3.1).
- Las reglas (`argv_add_port`, `argv_remove_port`, `argv_add_service`,
  `argv_remove_ufw_rule`, `argv_set_policy`) y el reflejo de estado posterior a
  cada escritura siguen las mismas reglas de confirmación de 3.1; su vista previa
  es el `argv` con `pkexec` en primer lugar (por ejemplo
  `pkexec /usr/sbin/ufw allow 2222/tcp`).

**Acción de apagado retirada:** el código ya no permite apagar ninguno de los
dos motores y la sección debe conservarlo así. `argv_set_enabled` solo construye
la activación de `ufw` (`lib/swayshell/firewall.py:636-644`); `set_enabled` solo
llama a `StartUnit` (`lib/swayshell/firewalld_dbus.py:338-343`), y ni `METHODS`
ni `WRITE_METHODS` (`lib/swayshell/firewalld_dbus.py:24-47`) incluyen métodos de
parada. La vista solo arma la confirmación `activate`
(`shell/core/FirewallView.qml:1419-1426`) y el servicio solo envía
`set-enabled on` (`shell/core/FirewallService.qml:215-219`), el único valor que
acepta el backend (`lib/swayshell/firewall.py:2642,2713,2820`). Las pruebas
de `tests/unit/test_firewall.py` y `tests/unit/test_firewalld_dbus.py` comprueban
que la API de apagado lanza `FirewallError` y que no reaparecen las cadenas ni
los métodos retirados.

**Sub-pestañas heredadas con el mismo estilo visual:**
- **Zonas:** píldoras `IconButton` para cambiar la zona predeterminada (`public`,
  `home`, `work`, `drop`, etc.) con advertencia de que puede cortar conexiones
  remotas y vista previa de la llamada D-Bus real
  `org.fedoraproject.FirewallD1.setDefaultZone` con el parámetro `('<zona>')`
  (`lib/swayshell/firewalld_dbus.py:27,334-336`), sin `argv` ni botón **Copiar**.
  Debajo se asigna la zona de cada interfaz de red (ver
  `docs/FIREWALL.md`, «Zona de cada interfaz de red»).
- **Conexiones:** instantánea de solo lectura (`ss`, hasta 100 filas).
- **Registros:** instantánea de solo lectura del diario de `firewalld` (`journalctl`).

---

## 3. Estados vacíos, errores, carga y confirmaciones

### 3.1 Tarjeta universal de confirmación con comando exacto y Polkit

Todas las mutaciones de SELinux y Cortafuegos usan el mismo componente
compartido (`CommandConfirmationCard.qml`), anclado en la parte superior del
área visible (haciendo `scroller.contentY = 0` al abrirse, igual que ya hacía
la ventana anterior, `FirewallWindow.qml`):

```text
+---------------------------------------------------------------+
| [!] Confirmar cambio en SELinux                               |
|                                                               |
| Vas a permitir que el servidor web abra conexiones de red.    |
| Se pedira tu contrasena mediante Polkit.                      |
|                                                               |
| Comando exacto que se ejecutara:                              |
| +-----------------------------------------------------------+ |
| | pkexec /usr/sbin/setsebool -P httpd_can_network_connect on| |
| +-----------------------------------------------------------+ |
|                                                [Copiar]       |
| Alcance:  [ Hasta reiniciar ]  [(*) Permanente ]              |
|                                                               |
|                                    [ Cancelar ] [ Confirmar ] |
+---------------------------------------------------------------+
```

**Reglas del flujo de confirmación y ejecución:**
1. **Foco seguro:** `ConfirmationButtons` coloca el foco inicial en **Cancelar**,
   ignora repeticiones de teclado (`isAutoRepeat`), aplica la guarda de 400 ms al
   cerrarse y cancela con `Esc`.
2. **Vista previa exacta y fiel, con un único formato:** la vista previa se genera
   en Python desde los mismos datos validados que se van a ejecutar (nunca una
   cadena construida a mano en QML que pueda divergir) y es de dos tipos, según
   lo que ejecute el backend de esa acción:
   - **`argv` privilegiado** (SELinux, `ufw` y las escrituras permanentes de
     `firewalld`): la caja muestra `shlex.join` del `argv` que devuelve el
     constructor, **siempre con `pkexec` como primer elemento** y rutas absolutas
     de binarios de la lista permitida, igual en todos los ejemplos del documento
     (`pkexec /usr/sbin/setsebool -P …`, `pkexec /usr/sbin/ufw --force enable`,
     `pkexec /usr/bin/firewall-cmd --permanent …`). El envoltorio común
     `systemd-run --user --pipe --quiet --collect --wait
     --expand-environment=no -p Type=exec --unit=swayshell-priv-….service
     -p RuntimeMaxSec=<segundos> -p TimeoutStopSec=5 --setenv=… -- …` que añade
     `wrap_privileged_argv` (`lib/swayshell/firewall.py:785-816`) no ensucia la
     caja: se muestra completo en «Ver detalles técnicos», con los valores de las
     variables `--setenv=` de la sesión (salvo `LANG=C`, `LC_ALL=C` y `LANGUAGE=` vacío, que se muestran tal cual) sustituidos
     por `…`, igual que la parte aleatoria del nombre de la unidad, que cambia en
     cada ejecución (`RuntimeMaxSec` es el plazo de la orden más 5 segundos,
     `lib/swayshell/privileged_unit.py:29-33`). Lleva botón
     **Copiar** (copia la caja, es decir, `pkexec …`). Si la confirmación
     incluye además una llamada D-Bus (regla permanente de `firewalld`), **Copiar**
     copia todos los pasos en orden de ejecución: el comando `gdbus` real de cada
     llamada D-Bus y después el comando `pkexec`; solo si un paso no tiene comando
     (sin `gdbus`) avisa de que la copia no lo incluye.
   - **Llamada D-Bus** (todas las acciones de `firewalld` sobre el estado en
     ejecución y su activación): la caja muestra el bus (`system`), destino, ruta
     de objeto, `interfaz.método` y los parámetros con su firma, tal como los
     envía `FirewalldClient._call` (`lib/swayshell/firewalld_dbus.py:255-329`),
     generados por `preview_call(method, args)` desde la misma tabla `METHODS` y
     los mismos argumentos ya validados. Sola no lleva **Copiar** (la llamada no es un
     comando de terminal; solo se copia su equivalente `gdbus` junto a un paso
     `pkexec`, como se dijo arriba) y nunca se inventa un `firewall-cmd` equivalente. Se
     indica que la llamada pide autorización interactiva de Polkit
     (`ALLOW_INTERACTIVE_AUTHORIZATION`), sin `pkexec`. Si `Gio` no está
     disponible, el cliente usa `/usr/bin/gdbus call --system --interactive …`
     con exactamente la misma llamada lógica; el detalle técnico lo indica.

   Tabla de lo que muestra la vista previa en cada acción de Cortafuegos
   (todas las líneas verificadas en `lib/swayshell/firewall.py` y
   `lib/swayshell/firewalld_dbus.py`):

   | Acción | Motor | Vista previa |
   | --- | --- | --- |
   | Abrir puerto, estado en ejecución | `firewalld` | D-Bus `org.fedoraproject.FirewallD1.zone.addPort`, parámetros `('<zona>', '<puerto>', '<proto>', 0)`, firma `(sssi)` (`firewalld_dbus.py:35,375-376`) |
   | Quitar puerto, estado en ejecución | `firewalld` | D-Bus `…zone.removePort`, `('<zona>', '<puerto>', '<proto>')`, firma `(sss)` (`:36,378-379`) |
   | Abrir servicio, estado en ejecución | `firewalld` | D-Bus `…zone.addService`, `('<zona>', '<servicio>', 0)`, firma `(ssi)` (`:37,386-387`) |
   | Quitar servicio, estado en ejecución | `firewalld` | D-Bus `…zone.removeService`, `('<zona>', '<servicio>')`, firma `(ss)` (`:38,389-390`) |
   | Alcance **Permanente** de las cuatro anteriores | `firewalld` | Además de la llamada D-Bus, un segundo paso con `argv`: `pkexec /usr/bin/firewall-cmd --permanent --zone=<zona> --add-port=<puerto>/<proto>` (o `--remove-port=`, `--add-service=`, `--remove-service=`) (`firewall.py:725-734`). Ambos pasos se muestran en la misma tarjeta, en orden. |
   | Guardar reglas temporales como permanentes | `firewalld` | `pkexec /usr/bin/firewall-cmd --runtime-to-permanent` (`firewall.py:754-757`) |
   | Cambiar zona predeterminada | `firewalld` | D-Bus `org.fedoraproject.FirewallD1.setDefaultZone`, `('<zona>')`, firma `(s)` (`firewalld_dbus.py:27,334-336`) |
   | Activar cortafuegos | `firewalld` | D-Bus `org.freedesktop.systemd1.Manager.StartUnit` en `org.freedesktop.systemd1`, `/org/freedesktop/systemd1`, `('firewalld.service', 'replace')`, firma `(ss)` (`:28,338-343`) |
   | Asignar interfaz a una zona | `firewalld` | D-Bus `org.fedoraproject.FirewallD1.zone.changeZoneOfInterface`, `('<zona>', '<interfaz>')`, firma `(ss)` (`firewalld_dbus.py:30,348-350`). Con **Permanente**, un segundo paso: `pkexec /usr/bin/firewall-cmd --permanent --zone=<zona> --change-interface=<interfaz>` (`firewall.py:737-751`) |
   | Abrir/quitar puerto o servicio | `ufw` | `pkexec /usr/sbin/ufw allow <puerto>[/<proto>]`, `pkexec /usr/sbin/ufw --force delete allow <destino>` (`firewall.py:661-703`) |
   | Cambiar política | `ufw` | `pkexec /usr/sbin/ufw default <política> <dirección>` (`firewall.py:647-651`) |
   | Quitar regla | `ufw` | `pkexec /usr/sbin/ufw --force delete <acción> [out] <destino>` (`firewall.py:716-722`) |
   | Activar cortafuegos | `ufw` | `pkexec /usr/sbin/ufw --force enable` (`firewall.py:636-644`) |

   Cuando la acción no indica zona (`zone == ""`), el backend resuelve la zona
   leyendo `getDefaultZone` antes de escribir (`firewall.py:2442-2446`); la
   vista previa muestra esa zona ya resuelta, no un valor vacío. La ventana real
   envía siempre la zona (la de la regla o la predeterminada que leyó), así que
   esa resolución solo se usa al invocar el ayudante sin zona.

   Servicios y puertos: `COMMON_SERVICES` (`lib/swayshell/firewall.py`) lista
   todos los puertos reales de cada servicio de `firewalld` (Samba, VNC,
   Syncthing, mDNS…), con su destino cuando lo limita, y la lista muestra
   exactamente eso. En `ufw` los servicios de un solo puerto se ofrecen tal
   cual y, de los que tienen varios, solo DNS y VNC (`5900:5903/tcp`), que una
   sola regla abre entera; los demás (Samba, Syncthing, mDNS) no tienen entrada
   para `ufw` y `argv_add_service` los rechaza. Todos los `argv` privilegiados
   salen con `LC_ALL=C`, `LANG=C` y `LANGUAGE=` vacío (`ufw` es Python y
   `gettext` mira `LANGUAGE` antes que `LC_ALL`; `pkexec` lo conserva): dentro
   de la unidad transitoria de `systemd-run` (`--setenv=`), o antepuestos con
   `/usr/bin/env` cuando no existe, siempre antes de `pkexec`
   (`lib/swayshell/firewall.py:42-45,785-801`); la lectura sin privilegios
   (`run_argv`) hace lo mismo con su entorno.
   La tarjeta de confirmación exige la casilla de reconocimiento para bloquear o
   rechazar el saliente de `ufw`, quitar `ssh`, `22/tcp` o un rango de puertos
   que lo contenga (`20:25/tcp`), y mandar una zona o una interfaz a una zona
   cerrada (`drop`, `block`, o destino `DROP`/`%%REJECT%%`). Lo que deja el
   equipo sin filtrar la entrada (política entrante `allow` de `ufw`, zona
   `trusted` o destino `ACCEPT`, `zoneTargets`) no se ofrece ni se acepta (#467):
   la vista no lo arma y el backend lo rechaza (`validate_ufw_policy`,
   `validate_filtering_zone`); el estado existente se muestra con aviso. La rama de
   `isSshRemoval` que reconoce una regla rica de `firewalld` que acepta `ssh` es
   preventiva: hoy las reglas ricas se listan siempre como no quitables
   (`removable: False`) y la ventana no tiene ninguna orden para quitarlas, así
   que esa casilla no se puede mostrar; queda para el día en que exista la orden.
   El destino de cada zona es el que informa `firewalld` (línea `target:` de
   `--list-all-zones` o clave `target` de `getZoneSettings2`); el de una zona que
   no listó se lee de su archivo. En la lectura autorizada por D-Bus se pide, con
   la autorización ya concedida, el destino de todas las zonas (las que no están
   activas ni se pidieron solo aportan su destino, no sus reglas). Si `firewalld`
   no da el de una de ellas (`failed`), esa zona queda desconocida y la lectura
   sigue con la siguiente. En una lectura el error nunca se clasifica como
   `cancelled` ni `invalid_zone` (solo en una escritura): un diálogo cerrado llega
   como `denied`. Si se deniega la autorización o se agota el plazo, en ese bucle
   se conservan las reglas ya leídas, se deja el resto de zonas como desconocidas
   y no se abre otro diálogo ni se usa `firewall-cmd`, tampoco para la lectura
   permanente (`permanentLoaded` queda en `false`). Si `firewalld` se detiene
   (`inactive`), se muestra el cortafuegos detenido; si deja de responder
   (`unavailable`), se descarta lo leído y se recurre a `firewall-cmd` con
   privilegios, que puede llegar a `pkexec` (`lib/swayshell/firewall.py:2112-2134,2148-2165,2219-2220`).
   Un plazo agotado en la lectura de las reglas sí descarta lo leído y muestra de
   nuevo la petición de autorización. En Fedora
   `/etc/firewalld` es `0750 root`: sin privilegios no se puede leer, y entonces
   el destino queda desconocido (nunca pasa a ser el del paquete, que el
   administrador pudo cambiar) y la pregunta de confirmación lo avisa, sin casilla
   (`lib/swayshell/firewall.py:1116-1145`). `zoneTargets` es el destino en
   ejecución: con la opción «Permanente», el destino guardado puede ser otro si
   la configuración no se recargó, y la casilla se decide con el destino en
   ejecución (límite conocido).
3. **Ejecución privilegiada sin romper el endurecimiento:**
   - El proceso del shell mantiene `NoNewPrivileges=yes` en `systemd/swayshell.service`.
   - Los comandos `argv` privilegiados se ejecutan sin intérprete de shell mediante
     `systemd-run --user --pipe --quiet --collect --wait --expand-environment=no`
     envolviendo `pkexec` (las llamadas D-Bus de `firewalld` no pasan por
     `pkexec`: piden autorización interactiva a Polkit en la propia llamada).
   - El agente nativo `PolkitAgentController` / `PolkitPromptWindow` presenta la
     ventana de contraseña con el tema activo, en capa `WlrLayer.Overlay` y foco
     exclusivo.
4. **Respaldo sin agente Polkit:** si la sesión no tiene agente de Polkit
   disponible (`polkit_agent_missing`), se muestra el aviso en `Theme.statusWarn` y
   el botón **Autenticar en terminal**, que oculta temporalmente
   `SecurityWindow`, lanza el helper en una terminal flotante `foot`
   (`ThemedTerminal.js`) con `--terminal` y recarga el estado automáticamente al
   cerrarse.
   *Contextos y puertos (PR 5b):* tras un fallo del propio comando se ofrece el
   mismo botón con las claves `selinux.retry_terminal` y `selinux.terminal_note`.
   Solo arma la confirmación con una vista previa nueva; `Confirmar` lanza
   `systemd-run --user` con `--terminal`. Un plazo agotado sin respuesta no es un
   fallo simple sino un resultado incierto: borra la lista de puertos cargada y
   ofrece reintentar (y reetiquetar de nuevo, si lo había), nunca ese botón.
5. **Post-confirmación:** tras cualquier escritura, el servicio vuelve a
   consultar la fuente real del sistema (`sestatus`, `getsebool`, `semanage`,
   `firewall-cmd`) para reflejar siempre el estado verdadero, nunca un estado
   optimista inventado.

### 3.2 Tabla de estados de carga, vacíos y errores

| Categoría | Caso concreto | Comportamiento visual y mensaje en lenguaje llano |
| --- | --- | --- |
| **Carga** | Apertura de ventana / cambio de pestaña | Subtítulo en `Theme.accent` («Leyendo el estado de SELinux…» / «Consultando estado del cortafuegos…»). Controles de escritura deshabilitados (`Theme.disabledControlOpacity`). Sin congelar el cierre (`Esc` y `Cerrar` terminan el subproceso limpio). |
| **Carga** | Operación privilegiada en curso | Subtítulo «Aplicando cambio…» mientras Polkit y el comando terminan. Límites de tiempo (`deadline`): 30 s lectura, 75 s mutación con Polkit en SELinux y 60 s en el cortafuegos (una escritura de `firewalld` o de `ufw`, también la permanente), 160 s operación permanente de SELinux (`setsebool -P`, `semanage`) y 300 s `restorecon`. La interfaz espera además el margen de sus lecturas y la parada de la unidad (plazos exactos en `docs/SELINUX.md` y `docs/FIREWALL.md`). |
| **Vacío positivo** | Sin avisos de denegación (`sealert`) | Icono `apply` en `Theme.accent`: «No hay denegaciones recientes de SELinux. Todo funciona con normalidad.» |
| **Vacío neutro** | Sin reglas locales de archivos o puertos (`-C`) | Texto en `Theme.muted`: «No has añadido reglas locales. Se aplican las reglas predeterminadas de Fedora.» + botón `+ Nueva regla`. |
| **Vacío neutro** | Búsqueda o filtro sin coincidencias | Texto en `Theme.muted`: «Ningún elemento coincide con «…».» + botón `Limpiar filtro`. |
| **Vacío neutro** | Sin reglas personalizadas en Cortafuegos / sin conexiones o registros | Mensajes ya existentes en `i18n/es.json` (`firewall.no_rules`, `firewall.connections_empty`, `firewall.logs_empty`). |
| **Estado especial** | SELinux en `Permissive` | Tarjeta con borde `Theme.statusWarn`: explica que solo registra y no bloquea, con botón único **Volver a Enforcing** (`setenforce 1`). |
| **Estado especial** | SELinux en `Disabled` | Tarjeta con borde `Theme.statusBad`: explica que SELinux no está activo en el núcleo; deshabilita mutaciones sin ofrecer editar configuración de arranque. |
| **Paquete ausente** | Falta `semanage` (`policycoreutils-python-utils`) | Tarjeta `MissingPackageCard` con borde `Theme.statusWarn`, explicación en lenguaje llano, caja de solo lectura `sudo dnf install policycoreutils-python-utils` y botón **Abrir terminal** (nunca instala por su cuenta). |
| **Paquete ausente** | Falta `sealert` (`setroubleshoot-server`) | Misma tarjeta `MissingPackageCard` con `sudo dnf install setroubleshoot-server` y botón **Abrir terminal**. Resumen y Booleanos siguen funcionando sin degradarse. |
| **Paquete ausente** | Falta `firewalld` (`firewall-cmd`) | Reutiliza la tarjeta existente (`backend === "none"`) con `sudo dnf install firewalld && sudo systemctl enable --now firewalld` y botón **Abrir terminal** (los comandos `sudo dnf install ...` y `sudo systemctl enable --now ...` son texto de ayuda que el usuario copia a mano: la interfaz nunca los ejecuta). |
| **Autorización lectura** | `semanage` o `sealert` requiere permisos para listar | Nunca lanza Polkit al abrir. Muestra tarjeta con icono `locked`, explicación y botón **Autorizar consulta**. |
| **Autorización cancelada** | El usuario pulsa Cancelar en Polkit | Aviso breve en `Theme.muted` («Autorización cancelada. No se ha cambiado nada.»). El control conserva el estado real del sistema. |
| **Sin agente Polkit** | `pkexec` no encuentra agente activo | Aviso en `Theme.statusWarn` + botón **Autenticar en terminal** (`foot`). |
| **Conflicto / seguridad** | Regla `fcontext` solapada o montaje anidado antes de `restorecon -R` | Se detiene antes de tocar nada, muestra las reglas o montajes detectados en `Theme.statusWarn` y no modifica ningún archivo. |
| **Cambio parcial** | Falló `restorecon` tras añadir `fcontext`, o difieren runtime y permanente en `firewalld` | Aviso en `Theme.statusWarn` indicando qué parte sí se aplicó y ofreciendo la vista previa exacta (3.1) para reintentar o revertir; los `argv` de reintento y reversión de SELinux salen del validador (tabla de reversión de 2.4.1) y, en `firewalld`, la reversión es la llamada inversa (`removePort`, `removeService`) o `--remove-*` con `--permanent`. |
| **Tiempo agotado u orden cortada** | Vence el plazo del auxiliar, o la orden se corta (una señal termina al cliente `systemd-run`, falla la lectura o, en SELinux, la salida es demasiado grande) | El auxiliar termina el proceso hijo y pide `systemctl --user stop` de la unidad transitoria propia (nombre único y `RuntimeMaxSec`). Si el auxiliar no termina y vence el `deadline` de la interfaz (más largo que el suyo), esta lo mata y no se pide ninguna parada: solo queda `RuntimeMaxSec` como tope de la unidad (lo mismo si el auxiliar muere de otro modo). En ambos casos se libera `busy` y se muestra error en `Theme.statusWarn`. Si era un cambio, el texto es «resultado incierto» y el cortafuegos relee el estado él solo; no se afirma que se haya detenido una orden que ya corre como `root`. Se puede reintentar con **Actualizar**. |
| **Usuario `root`** | Helper invocado con `UID 0` | Rechazo inmediato con mensaje claro (`security.root_unsupported`: «Abre esta interfaz como usuario normal.»). |

---

## 4. Paleta, tipografía, iconos y componentes de swayshell

### 4.1 Paleta semántica (`shell/core/Theme.qml`)

Ningún archivo QML de Seguridad declara colores fijos salvo los tres tokens de
estado de 4.1. Toda superficie, borde, texto y
estado semántico usa los tokens de `Theme.qml`, garantizando compatibilidad
automática con los cuatro temas (`themes/retro-terminal.json`,
`themes/cielo.json`, `themes/crystalshell.json`, `themes/eleven.json`) en modo
oscuro y claro y con `panels.background.mode` (`solid`, `glass`, `transparent`):

| Rol visual | Token de `Theme.qml` | Uso en Seguridad (SELinux + Cortafuegos) |
| --- | --- | --- |
| Fondo de ventana | `Theme.panelBackground` | Marco principal de `SecurityWindow.qml`. |
| Fondo de tarjetas | `Theme.surfaceGlass` | Tarjetas de estado, formularios, alertas y filtros (`Card`). |
| Fondo de controles internos | `Theme.controlFill(item)` / `Theme.panelInsetSurface` | Cajas de comando, filas de regla y campos dentro de tarjetas. |
| Acento / activo | `Theme.accent` y `Theme.accentGlass` | Pestaña activa, interruptores activados y foco de teclado. |
| Correcto / protegido (verde) | `Theme.statusGood` (token nuevo, verde fijo) | Estado `Enforcing`, Cortafuegos activo, reglas de fábrica sanas y confirmaciones de éxito. |
| Texto sobre acento | `Theme.accentText` / `Theme.controlAccentText(item)` | Etiquetas sobre botones o píldoras resaltadas (contraste garantizado). |
| Texto principal | `Theme.text` | Títulos, descripciones en lenguaje llano y comandos exactos. |
| Texto secundario | `Theme.muted` | Nombres técnicos (`httpd_can_network_connect`), fechas, subtítulos, etiquetas de sección y reglas de fábrica. |
| Advertencia / regular (amarillo) | `Theme.statusWarn` (token nuevo, amarillo fijo) | Estado `Permissive`, Cortafuegos inactivo, alertas de `setroubleshoot`, bordes de `CommandConfirmationCard` y paquetes ausentes. |
| Crítico / desprotegido (rojo) | `Theme.statusBad` (token nuevo, rojo fijo) | Estado `Disabled` de SELinux o error grave de estado. |
| Borde de tarjetas | `Theme.muted` (opaco, 1 px) | Separa cada tarjeta del fondo con un contraste de al menos 3:1 frente a `surface` y `base` en todos los temas y modos (también cuando ambos casi coinciden, como en Eleven). |
| Controles deshabilitados | `Theme.disabledControlOpacity` (`0.55`) | Botones e interruptores durante carga, lectura o modo `Disabled`. Nunca el texto de una tarjeta: durante una relectura solo se atenúa su fondo y una nota lo indica: «Leyendo el estado de SELinux…» en el resumen y «Leyendo los booleanos de SELinux…» en Booleanos. |

**Semáforo de estado (colores fijos, no temáticos).** Los estados de
seguridad usan los colores clásicos de un cortafuegos y no cambian de tono con
el tema: **verde** es lo que está bien, **amarillo** lo regular y **rojo** lo
grave, siempre. Un rojo que por estética del tema saliera rosa, naranja o azul
confundiría, así que estos tres colores quedan fuera de la paleta temática.
Solo cambian de luminosidad para mantener el contraste (relación de
contraste mínima de 4.5 frente a la superficie, como el umbral de
`shell/core/Theme.qml:72`): cada token tiene dos tintas literales, una oscura
y otra clara, y `Theme.qml` elige la que mejor contrasta con la superficie
realmente pintada (`Theme.surface`), no según el modo oscuro o claro, porque un
tema, la paleta o la paleta del usuario pueden pintar una superficie clara en
modo oscuro o al revés. Cada píldora lleva
además icono y texto (`Enforcing`, `Permissive`, `Disabled`), para no depender
solo del color. Se definen como tres tokens propios en `Theme.qml`,
`Theme.statusGood`, `Theme.statusWarn` y `Theme.statusBad`, con un par de
tintas constante que no lee temas ni paletas (la superficie solo decide cuál de
las dos se usa) y que los archivos `themes/*.json` no pueden sobrescribir.
Dos tintas no cubren cualquier superficie: el contraste de 4.5 está garantizado
solo en los temas incluidos (en modo oscuro y claro); en una superficie
personalizada puede no cumplirse (los grises entre aproximadamente `#343434` y
`#d8d8d8` y las superficies de color no quedan garantizados). El resto de la
interfaz (superficies, bordes, texto, acento, foco) sigue el tema como se describe arriba. Esta es la única excepción a «sin
colores fijos» y se limita a esos tres tokens, en una PR previa y pequeña
(PR 0 de 5.2).

### 4.2 Tipografía, radios y ritmo espacial

Se reutilizan exactamente las métricas de `Theme.qml` y el patrón de
`FirewallView.qml`:

- **Familia:** `Theme.fontFamily` (`JetBrainsMono Nerd Font` por defecto en
  `retro-terminal` y `cielo`; `sans-serif` en `crystalshell` y `eleven`, o la
  fuente elegida por el usuario en **Apariencia -> Fuentes**).
- **Jerarquía tipográfica:**
  - Título de ventana: `Theme.bodyFontSize + 5` (18 px), `font.bold: true`.
  - Encabezados de tarjeta (`SectionHeading`): `Theme.labelFontSize` (11 px),
    `font.bold: true`, `Font.AllUppercase`, `Theme.muted`.
  - Cuerpo, descripciones de booleanos, alertas y comandos: `Theme.bodyFontSize` (13 px), `Text.PlainText` siempre (previniendo inyección de texto enriquecido) y filtrado con `Theme.plainText(...)`.
  - Metadatos (nombre técnico de booleano, zona, alcance, hora): `Theme.labelFontSize` (11 px), `Theme.muted`.
- **Forma y espaciado:**
  - Marco de ventana: `Theme.panelRadius`, `Theme.borderWidth`, borde `Theme.accent`.
  - Tarjetas, campos, botones y cajas de comando: `Theme.controlRadius`, `Theme.borderWidth`.
  - Interruptores (`ListRow`): respetan automáticamente `Theme.switchShape` (`"square"` en `retro-terminal`, `"pill"` en `cielo`, `crystalshell` y `eleven`) y `Theme.rowStyle` (`"flat"` o `"card"`).
  - Márgenes y separación: `Theme.spacing`, `Theme.menuRowSpacing`, `Theme.rowHeight`.

### 4.3 Iconografía (`shell/core/Icons.qml`)

Se mantiene la regla de `Icons.qml`: glifos Nerd Fonts v3 escritos con escapes
auditables (`\uF...` / pares sustitutos) y alternativa Unicode con selector
textual `\uFE0E`.

**Glifos ya existentes que se reutilizan directamente:**

| Clave en `Icons.qml` | Uso en la interfaz |
| --- | --- |
| `firewall` | Sección Cortafuegos y filas de servicios de red. |
| `locked` | Entrada Seguridad en el menú de inicio y acciones que piden Polkit. |
| `warning` | Tarjeta de confirmación, avisos de `setroubleshoot` y paquetes ausentes. |
| `update` | Botón **Actualizar** de la cabecera. |
| `discard` | Botón **Cerrar** y acción de cancelar/limpiar filtro. |
| `apply` | Estado protegido sin avisos y guardar reglas permanentes. |
| `install` | Botones `+ Nueva regla` y `+ Etiquetar puerto`. |
| `trash` | Quitar regla local en SELinux o Cortafuegos. |
| `folder` | Contextos de archivos y comprobador de ruta. |
| `module-toggle` | Sección Booleanos. |
| `notifications` | Sección Avisos de denegación. |
| `terminal` / glifo de terminal ya definido en `shell/core/Icons.qml:56,100` | Botón **Abrir terminal** y **Autenticar en terminal**. |
| `about` | Sección Resumen y detalles técnicos desplegables. |

**Glifos nuevos recomendados en `Icons.qml` (solo 3 incorporaciones mínimas):**

| Nueva clave | Nerd Font (escape) | Alternativa Unicode | Uso |
| --- | --- | --- | --- |
| `shield` | `"\uF132"` (FA shield, ya usado en `signal`) | `"🛡\uFE0E"` | Cabecera de Seguridad y entrada SELinux. |
| `port` | `"\uF0E8"` (FA sitemap / red) | `"⇄\uFE0E"` | Sub-pestaña Contextos de puertos. |
| `copy` | `"\uF0C5"` (FA copy) | `"❐\uFE0E"` | Botón **Copiar comando** en confirmaciones y alertas avanzadas. |

### 4.4 Componentes existentes de swayshell que se reutilizan

| Archivo existente | Qué se reutiliza exactamente |
| --- | --- |
| `shell/ui/IconButton.qml` | Navegación lateral/pestañas, filtros por categoría, acciones de cabecera y botones de confirmación/terminal. |
| `shell/ui/ListRow.qml` | Filas de booleanos y de servicios del cortafuegos (título en lenguaje llano, `contextLabel` para el nombre técnico o puerto, `detail` para el estado y `switchVisible` con foco de teclado). |
| `shell/ui/IconGlyph.qml` | Iconos monocromáticos adaptados a `Theme.accent` / `Theme.statusWarn` / `Theme.muted`. |
| `shell/ui/ThemedField.qml` | Buscador de booleanos, buscador de avisos, entrada de ruta/patrón y campo de puerto/rango con validación visual (`invalid`). |
| `shell/ui/ConfirmationButtons.qml` | Pareja `Cancelar` / `Confirmar` con foco inicial seguro en `Cancelar`, guarda de 400 ms y protección ante repetición de teclas. |
| `shell/ui/StableFlickable.qml` + `shell/ui/ThemedScrollBar.qml` | Desplazamiento vertical del área principal y listas largas sin saltos de posición. |
| `shell/ui/PlainToolTip.qml` | Ayuda breve al pasar el cursor sobre insignias de persistencia o botones deshabilitados. |
| `shell/core/Clipboard.qml` | Botón **Copiar comando** en confirmaciones y sugerencias avanzadas de `sealert`. |
| `shell/core/PolkitAgentController.qml` + `PolkitPromptWindow.qml` | Diálogo nativo de contraseña de Polkit al confirmar cualquier escritura. |
| `shell/core/ThemedTerminal.js` + `shell/core/terminal_prompt.py` | Respaldo en `foot` cuando falta el agente Polkit o falta un paquete oficial (`policycoreutils-python-utils`, `setroubleshoot-server`, `firewalld`). |
| `shell/core/FirewallService.qml` + `FirewallView.qml` | Base directa de la sección Cortafuegos (conservando validaciones, zonas, servicios, puertos, conexiones y registros). |
| `lib/swayshell/firewall.py` + `lib/swayshell/firewalld_dbus.py` | Validación de puertos/rangos, `wrap_privileged_argv` (`systemd-run --user` + `pkexec`), detección de agente Polkit ausente y cliente D-Bus de `firewalld`. |

---

## 5. Componentes a crear y orden de entrega en PRs pequeños

### 5.1 Inventario de archivos nuevos y cambios previstos

#### Capa Python (`lib/swayshell/` y `shell/core/`)
- **Nuevo `lib/swayshell/selinux.py`**:
  - Detección de binarios oficiales por ruta absoluta (`/usr/sbin/` y `/usr/bin/`):
    `sestatus`, `getenforce`, `getsebool`, `setsebool`, `semanage`,
    `restorecon`, `matchpathcon`, `setenforce`, `sealert`, `pkexec`,
    `systemd-run`, `foot`.
  - Lecturas sin privilegios: `read_summary()`, `read_booleans()`,
    `check_path_context(path)`.
  - Lecturas que pueden requerir Polkit (`needsAuth`): `list_local_booleans()`,
    `read_fcontexts()`, `read_ports()`.
  - **Validadores puros** y constructores de `argv` (sin shell, **sin entrada/salida**:
    no tocan el sistema de archivos, `/proc`, subprocesos ni entorno; reciben los
    datos del sistema como parámetros):
    - Todos implementan la gramática estricta de 2.4.1 con **rechazo por
      defecto**; ninguno acepta un valor solo porque cumpla una regex ni
      normaliza la entrada (la única normalización es la del adaptador de 2.4.2).
    - `validate_boolean(name, value, known_names)` (nombre presente en la lista
      `known_names` obtenida de `getsebool -a` en esa consulta y valor
      `on`/`off`; la forma `^[A-Za-z][A-Za-z0-9_]{0,127}$` es solo una
      comprobación de forma del token).
    - `validate_file_type(type_name)` y `validate_port_type(type_name)`
      (pertenencia a las listas cerradas de tipos de contenido y de tipos de
      puerto; nunca solo `*_t`).
    - `validate_path(path)`, `validate_file_pattern(pattern)`,
      `validate_file_context(pattern, type_name)`,
      `validate_remove_file_context(pattern)` y `validate_relabel(path,
      recursive)` (ruta absoluta con el único metacaracter `(/.*)?` en fcontext,
      sin `..`, estrictamente por debajo de una raíz permitida comparada por
      componentes y sin raíces críticas; todo por comparación de cadenas).
    - `build_set_file_context`, `build_remove_file_context`, `build_restorecon`
      (solo `-R`, sin `-v`), `build_set_port`, `build_remove_port` y
      `build_list_local_ports`: `argv` con la gramática de 2.4.1.
      `decode_local_ports(text)` valida de nuevo las reglas que la interfaz
      devuelve (JSON exacto de `{type, protocol, port}`, con topes de tamaño y
      de número de reglas).
    - **`validate_port_input` y `validate_protocol` de `lib/swayshell/firewall.py`
      no se reutilizan**, a diferencia de lo previsto al diseñar: la primera
      devuelve tuplas numéricas (`(inicio, fin)`) y la segunda normaliza a
      minúsculas y acepta `udp`/`tcp` más protocolos del cortafuegos; ambas
      lanzan `FirewallError` con claves `firewall.*`. Eso incumple el rechazo por
      defecto sin normalizar de 2.4.1 (`TCP` debe rechazarse), exige conservar
      la cadena exacta que acaba en el `argv` y mezcla los errores de las dos
      secciones. Por eso `selinux.py` tiene `validate_protocol` y
      `validate_port_spec` propios (cadena exacta `N` o `N-M`, 1-65535, sin signo
      ni ceros a la izquierda, `N < M`, solo `tcp`/`udp` en minúsculas) con
      claves `selinux.port_invalid`/`selinux.type_invalid`. La coincidencia de
      las dos gramáticas sobre los casos comunes la fijan las pruebas, no el
      código compartido.
    - `preview_command(argv)` devolviendo `shlex.join` del mismo `argv` que se
      ejecutará (solo visualización).
    - `build_set_enforcing()` (constante `1`, sin parámetros: nunca `0` ni edición
      de `disabled`).
  - **Comprobaciones previas** (capa separada, `lib/swayshell/selinux_preflight.py`,
    única con acceso al sistema): enlaces simbólicos por componente (`os.lstat`),
    conflictos y existencia de la regla a quitar con las reglas locales de
    archivos (lectura de `file_contexts.local`, `.subs` y `.subs_dist` de la
    política de `/etc/selinux/config`, con lectores inyectables), reglas de
    puertos locales y de la política recibidas como parámetros
    (`list_local_ports` y `list_policy_ports` las obtienen con `pkexec semanage
    port -l -C` y `-l`; `check_port_add`/`check_port_remove` no ejecutan
    `semanage`), montajes anidados (`/proc/self/mounts`) y modo actual
    (`getenforce`, el único programa que lanza). Funciones: `check_mode`,
    `check_file_context_add`, `check_file_context_remove`, `check_port_add`,
    `check_port_remove`, `check_relabel` y `parse_local_ports`. Se ejecutan tras
    el validador, antes de la confirmación y otra vez justo antes de ejecutar;
    claves `selinux.preflight.*`.
- **Nuevo `lib/swayshell/selinux_alerts.py`**:
  - Consulta bajo demanda a `sealert`, parseo defensivo y sanitización de
    campos (`CONTROL_CHARS_RE`, límites de longitud).
  - **Adaptador de sugerencias** de 2.4.2 (normalización cerrada `1`/`0` →
    `on`/`off`, `/sbin` y `/usr/sbin` → ruta detectada, des-comillado de
    argumento completo) que produce campos tipados, nunca un `argv`; clasifica en
    lista blanca segura (`setsebool`, `restorecon`, `semanage fcontext`,
    `semanage port`) frente a sugerencias avanzadas de solo lectura
    (`audit2allow`, `semodule`, etc.) con **rechazo por defecto**; descarta
    `setenforce`.
- **Nuevo `shell/core/selinux_cli.py`**:
  - Puente JSON CLI análogo a `shell/core/firewall_cli.py` (rechaza `UID 0`,
    expone `summary`, `booleans`, `preview-boolean`/`set-boolean`,
    `preview-context`/`set-context` (`semanage fcontext -a` + `restorecon -R`),
    `preview-remove-context`/`remove-context` (`semanage fcontext -d` +
    `restorecon -R`), `preview-port`/`set-port`, `preview-remove-port`/
    `remove-port`, `preview-relabel`/`relabel`, `preview-list-local-ports`/
    `list-local-ports`, `preview-list-policy-ports`/`list-policy-ports` y
    `preview-list-permissive`/`list-permissive` (`semanage permissive -l`)
    (lecturas privilegiadas explícitas), `list-file-rules` y `check-label`
    (lecturas como el usuario) y `--terminal`; después vendrán `alerts`,
    `apply-alert-fix` y `set-enforcing` (solo `setenforce 1`).
- **Modificación en `lib/swayshell/firewall.py` y `lib/swayshell/firewalld_dbus.py`**:
  - Exponer `preview_command(argv)` en `firewall.py` sobre el `argv` real
    (`pkexec` + `firewall-cmd` en las escrituras permanentes y `--runtime-to-permanent`;
    `pkexec` + `ufw` en `ufw`), y `preview_call(method, args)` en
    `firewalld_dbus.py` sobre la llamada D-Bus real (método, interfaz, destino,
    ruta, parámetros y firma de `METHODS`) para las acciones de `firewalld` sobre
    el estado en ejecución, el cambio de zona y la activación (`StartUnit`). Las
    dos salen de los mismos datos validados que se ejecutan; nunca se compone un
    `firewall-cmd` equivalente a una llamada D-Bus.
  - Mantener retirada toda acción de desactivar el cortafuegos: solo existe la
    activación (`StartUnit` en `firewalld`,
    `lib/swayshell/firewalld_dbus.py:338-343`; `pkexec /usr/sbin/ufw --force
    enable` en `ufw`, `lib/swayshell/firewall.py:636-644`) cuando el servicio
    está detenido. Las pruebas de `tests/unit/` deben seguir demostrando que no
    existe ningún `argv` de apagado, que `METHODS` y `WRITE_METHODS` no incluyen
    métodos de parada y que `set-enabled off` se rechaza.

#### Capa QML (`shell/ui/` y `shell/core/`)
- **Nuevos componentes reutilizables** (los tres están en `shell/core/` y se registran en `shell/core/qmldir`; en `shell/ui/qmldir` solo se añadió `SecurityPage.qml`):
  - `SecurityCard.qml`: tarjeta estándar (`Card` + `SectionHeading` extraídos de `FirewallView.qml`).
  - `CommandConfirmationCard.qml`: tarjeta universal de confirmación con resumen llano, caja de vista previa exacta seleccionable (`argv` con `pkexec` y botón **Copiar**, o llamada D-Bus sin **Copiar**, según 3.1), selector de alcance opcional (`Hasta reiniciar` / `Permanente`) y `ConfirmationButtons`.
  - `MissingPackageCard.qml`: tarjeta uniforme para herramientas oficiales ausentes (`policycoreutils-python-utils`, `setroubleshoot-server`, `firewalld`) con comando `sudo dnf install ...` y botón **Abrir terminal**.
- **Nuevos servicios y vistas en `shell/core/`** (registrados en `shell/core/qmldir`):
  - `SelinuxService.qml`: servicio QML análogo a `FirewallService.qml` (procesos bajo demanda, `deadline`, `needsAuth`, `authRetry`, respaldo en terminal `foot`, cero sondeos en `Component.onCompleted`).
  - `SecurityWindow.qml`: ventana unificada en `WlrLayer.Overlay` con barra lateral adaptable (o pestañas en ancho reducido), cabecera compartida y gestión de `initialSection` + enlace cruzado SELinux <-> Cortafuegos.
  - `SelinuxSummaryView.qml`: pantalla de resumen de estado de solo lectura,
    salvo `[Volver a Enforcing]` y la lectura explícita (con vista previa,
    confirmación y autorización) de los dominios permisivos, que se olvida al
    cerrar, al pulsar Actualizar, al volver a Enforcing y cada vez que se
    vuelve a leer el resumen (`SelinuxService.refresh()`).
  - `SelinuxBooleansView.qml`: buscador, filtros por categoría e interruptores de booleanos.
  - `SelinuxContextsView.qml`: sub-pestañas Archivos y Puertos + comprobador de ruta.
  - `SelinuxAlertsView.qml`: lista de avisos de `setroubleshoot`, detalles desplegables y soluciones sugeridas.
- **Modificaciones en archivos existentes**:
  - `shell/core/FirewallView.qml`: adoptar `SecurityCard`, `CommandConfirmationCard` y `MissingPackageCard`; mantener la vista sin interruptor ni confirmación de apagado (`firewalld` y `ufw`); aceptar `prefillPort(port, protocol)` desde SELinux.
  - `shell/core/FirewallWindow.qml` (ya no existe): la sustituyen `SecurityWindow.qml` y `SecurityWindowBody.qml`, que mantienen el IPC `swayshell open firewall`.
  - `shell/core/Icons.qml`: añadir `shield`, `port` y `copy`.
  - `shell/shell.qml`: instanciar `SecurityWindow`, añadir IPC `open("selinux")` y `open("security")`, cerrar la ventana en `sessionLockScreen.onLockRequested`.
  - `shell/modules/startmenu/Panel.qml`: añadir entrada `SELinux` junto a `Cortafuegos` en `pages.security` con palabras clave de búsqueda (`SELinux booleanos booleans contextos contexts puertos ports avisos alerts setroubleshoot`, en español e inglés).
  - `i18n/es.json` y `i18n/en.json`: claves `security.*`, `selinux.*` y descripciones curadas de booleanos frecuentes.
  - `tests/unit/test_project_rules.py`: añadir las rutas absolutas oficiales de SELinux a `APPROVED_PROGRAM_PATHS` en la misma PR donde se introduzca el backend Python.

### 5.2 Orden de entrega en PRs pequeños

Cada PR es autocontenida, deja la CI en verde y puede revisarse de forma
independiente comprobando las reglas 1, 2, 3 y 9 de `AGENTS.md`:

| Orden | PR | Alcance concreto | Pruebas y criterios de aceptación |
| --- | --- | --- | --- |
| **PR 0** | **Tokens de estado fijos** | Añadir a `shell/core/Theme.qml` `statusGood`, `statusWarn` y `statusBad` como constantes (verde, amarillo y rojo clásicos, con valor oscuro y claro) que no leen `themes/*.json` ni `livePalette`. | Prueba de que los tres tokens son idénticos en los cuatro temas, de que ninguna paleta de usuario los sobrescribe y de que la relación de contraste frente a la superficie es de al menos 4.5 (como el umbral de `shell/core/Theme.qml:72`) en oscuro y claro; sin otros colores fijos en los QML de Seguridad. |
| **PR 1** | **Componentes compartidos y endurecimiento de Cortafuegos** | Crear `SecurityCard.qml`, `CommandConfirmationCard.qml` y `MissingPackageCard.qml`. Adaptar `FirewallView.qml` y `lib/swayshell/firewall.py` para mostrar antes de confirmar la vista previa exacta de 3.1 (el `argv` con `pkexec` o, en `firewalld`, la llamada D-Bus real con método y parámetros) y `lib/swayshell/firewalld_dbus.py` para `preview_call`, y **mantener retirada la opción de desactivar `firewalld` y `ufw`**. Añadir `shield`, `port` y `copy` en `Icons.qml`. | Pruebas unitarias de `preview_command` y `preview_call` (la vista previa coincide carácter a carácter con el `argv` o con los argumentos de la llamada D-Bus que recibe el ejecutor de prueba); prueba de que no existe `argv` de apagado (`disable`/`stop`) ni acción `set-enabled off` en ninguno de los dos motores, de que `StopUnit` no figura en `METHODS` ni en `WRITE_METHODS` y de que la activación de `firewalld` muestra la llamada D-Bus `StartUnit` sin caja de comando ni **Copiar**; prueba de que las cadenas de apagado siguen ausentes, con paridad es/en; pruebas QML de `CommandConfirmationCard` y `FirewallView`; `test_project_rules.py` en verde. |
| **PR 2** | **Backend Python SELinux (solo lectura: resumen y booleanos)** | Crear `lib/swayshell/selinux.py` (lecturas `sestatus`, `getenforce`, `getsebool -a` y catálogo curado) y `shell/core/selinux_cli.py`. Registrar las rutas absolutas oficiales de SELinux en `tests/unit/test_project_rules.py`. | `tests/unit/test_selinux.py` con fixtures de `Enforcing`, `Permissive`, `Disabled`, `getsebool -a`, `UID 0`, caracteres de control y binarios ausentes; sin sondeos al importar. |
| **PR 3** | **Ventana unificada `SecurityWindow.qml` y Resumen SELinux** | Crear `SelinuxService.qml`, `SecurityWindow.qml` y `SelinuxSummaryView.qml`. Integrar en `shell/shell.qml` (IPC `selinux`, `firewall`, `security` y cierre al bloquear pantalla) y añadir `SELinux` en `Inicio -> Sistema -> Seguridad`. | Pruebas de navegación lateral/adaptable, compatibilidad hacia atrás de `swayshell open firewall`, ausencia de sondeos al arrancar y modo solo lectura (con `setenforce 1` solo desde `Permissive`: constante `1` en el validador y comprobación previa de `getenforce`, sin reversión ofrecida). |
| **PR 4** | **SELinux · Booleanos (búsqueda, filtros y escritura)** | Añadir validadores y `argv` de `setsebool [-P]` en `lib/swayshell/selinux.py`, soporte `needsAuth` para `semanage boolean -l -C` y la vista `SelinuxBooleansView.qml` con confirmación de comando exacto y Polkit (más respaldo en `foot`). | Pruebas unitarias de la gramática 2.4.1 para booleanos (pertenencia a `getsebool -a`, solo `on`/`off`, casos negativos) y `argv` (`-P` vs temporal), pruebas QML de búsqueda/filtros/cancelación y reversión del interruptor si Polkit se cancela. |
| **PR 5** | **SELinux · Contextos de archivos y puertos** | Añadir comprobación de ruta (`matchpathcon`), gestión de reglas locales `semanage fcontext -a`/`-d` + `restorecon` (con guardas de rutas críticas en el validador puro) y `semanage port -a`/`-d`, la capa `lib/swayshell/selinux_preflight.py` (enlaces, conflictos, montajes anidados y existencia local de la regla a quitar, leída de los archivos de la política), más `SelinuxContextsView.qml` y el enlace cruzado hacia Cortafuegos. | Pruebas unitarias exhaustivas de rechazo del validador puro (gramática 2.4.1, sin subprocesos ni sistema de archivos) de tipos fuera de la lista cerrada, patrones con metacaracteres o `..`, rutas iguales a una raíz o fuera de las raíces permitidas, indicadores de `-d` no admitidos, protocolos distintos de `tcp`/`udp` y puertos fuera de 1-65535; pruebas aparte de `test_selinux_preflight.py` para enlaces, conflictos, montajes anidados y reglas ausentes de `file_contexts.local` o de las reglas de puertos pasadas; pruebas de las reversiones de la tabla de 2.4.1; prueba del salto pre-rellenado hacia Cortafuegos sin mutación automática. |
| **PR 6** | **SELinux · Avisos (`setroubleshoot` / `sealert`)** | Crear `lib/swayshell/selinux_alerts.py` (parser defensivo, adaptador de 2.4.2 con rechazo por defecto y lista blanca estricta de soluciones) y `SelinuxAlertsView.qml`, incluyendo `MissingPackageCard` cuando falta `setroubleshoot-server`. | Pruebas unitarias con salidas reales/fixtures de `sealert` (`test_selinux_alerts.py`): normalización de `1`/`0`, `/sbin/…` y comillas según 2.4.2; solo las soluciones que el adaptador reconoce y cumplen exactamente la gramática 2.4.1 habilitan confirmación con la vista previa `pkexec …` (las demás, aunque tengan forma válida, quedan solo copiables); `audit2allow`/`semodule` quedan solo copiables y todo `setenforce` se descarta. |
| **PR 7** | **Pulido multi-tema, accesibilidad y documentación** | Revisión visual y de contraste en los 4 temas (`retro-terminal`, `cielo`, `crystalshell`, `eleven`) en modo oscuro y claro y modos `solid`/`glass`/`transparent`; completar `i18n/es.json` y `i18n/en.json`; actualizar `docs/STARTMENU.md` y `docs/DISENO.md`. | Smoke tests y revisión de accesibilidad con teclado (`Tab`, flechas, `Esc`); verificación completa de `tests/unit/test_project_rules.py` y suite completa de pruebas. |
