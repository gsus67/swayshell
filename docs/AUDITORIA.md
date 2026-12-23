# Auditoría de seguridad de swayshell

Fecha: 2026-12-14. Revisión: `531cb0aca247162ee4df97bd23d8417fde79cf67`.
Alcance: árbol local, lectura de código, analizadores locales y pruebas aisladas con temporales. No se instalaron paquetes, no se elevaron privilegios y no se alteraron servicios, red ni configuración personal. El único archivo creado en el proyecto es este informe.

Actualización del 2026-12-19, por lectura del árbol actual y sin volver a ejecutar las pruebas: se renovaron las citas a `maintenance.py`, el estado de C02, la tabla de tamaños y el control de VPN (eliminar perfiles y selector de archivos). El 2026-12-20 se renovaron otra vez las citas y el tamaño de `maintenance.py`. El 2026-12-22, también por lectura y sin volver a ejecutar pruebas ni analizadores, se anotó el estado de los hallazgos y del plan (salvo sus puntos 10 y 11), se revisaron «No confirmado» y los controles verificados, y se renovaron las citas. Las citas `archivo:línea` de todo el informe y la tabla de tamaños se comprobaron contra el commit `abf0b50` de `main`, que es el código al que se refieren los estados actuales; un cambio posterior puede desplazarlas. La evidencia y el impacto de cada hallazgo, los bloques P1–P5 y los resultados de analizadores y pruebas siguen describiendo la revisión indicada arriba.

Las severidades califican el impacto condicionado por las precondiciones descritas. «Confirmado» acredita el comportamiento observado, no una explotación remota ni un incidente. No se confirmó ningún hallazgo crítico. Las pruebas con dobles sustituyen procesos externos: verifican decisiones del programa, no el comportamiento real del sistema operativo.

## Confirmado

### C01 — Alta (corregido en parte): ejecución de scripts descargados sin autenticidad independiente

- Ubicación: `docs/INSTALACION.md:9`, `docs/INSTALACION.md:54`, `scripts/bootstrap.sh:205`, `scripts/bootstrap.sh:282`; `shell/modules/startmenu/maintenance.py:2607` y `shell/modules/startmenu/maintenance.py:2618`.
- Estado actual: la documentación ya no usa una tubería. La instalación rápida clona y ejecuta `main` sin verificación (`docs/INSTALACION.md:9`); la verificada comprueba SHA-256 (`docs/INSTALACION.md:54`). Una instalación nueva con el bootstrap exige una publicación etiquetada (`scripts/bootstrap.sh:219`) y compara su SHA-256 (`scripts/bootstrap.sh:282`); una firma publicada se verifica y, sin verificador, falla salvo que se pase `--allow-unsigned` sin `--require-signature` (`scripts/bootstrap.sh:245`); la falta de firma solo detiene con `--require-signature` (`scripts/bootstrap.sh:261`). Una copia existente sigue `main` sin verificación (`scripts/bootstrap.sh:205`). El instalador de scripts aún muestra el resumen (`shell/modules/startmenu/maintenance.py:2607`), confirma y ejecuta (`shell/modules/startmenu/maintenance.py:2618`) sin compararlo con uno esperado. La evidencia y el impacto siguientes describen la revisión auditada.
- Evidencia: `rg -n 'curl.*\||\|.*bash' scripts/bootstrap.sh scripts/install.sh docs/INSTALACION.md` encuentra la tubería de descarga y ejecución en la documentación, no dentro de los dos scripts. El bootstrap descarga `main` y ejecuta su instalador sin verificar una firma. El instalador de scripts calcula y muestra SHA-256, pero no lo compara con un valor esperado. La prueba P2 devuelve `status=0, bash_called=True` para contenido arbitrario aprobado mediante un doble de confirmación.
- Precondición e impacto: compromiso del origen autorizado o de su contenido servido; ejecución con permisos del usuario después de la confirmación prevista. TLS y la confirmación existen; un resumen calculado sobre lo recién descargado no autentica el contenido. No se comprobó una elusión de TLS ni de la confirmación.
- Corrección pequeña pendiente: exigir versión y resumen esperados en el catálogo para cada instalador remoto; ofrecer verificación también en la instalación rápida y al actualizar una copia existente.

### C02 — Media (corregido en parte): el fallo de firma de un paquete no detenía el flujo local

- Ubicación: `shell/modules/startmenu/maintenance.py:2563`, `shell/modules/startmenu/maintenance.py:2569`, `shell/modules/startmenu/maintenance.py:2585`.
- Estado actual: la falta de `rpm` (`shell/modules/startmenu/maintenance.py:2551`), un retorno distinto de cero de `rpm -K` (`shell/modules/startmenu/maintenance.py:2569`) y una salida sin `signatures OK`, que es lo que imprime `rpm -K` para un RPM sin firma (solo `digests OK`; `shell/modules/startmenu/maintenance.py:2573`), detienen el flujo antes de confirmar e instalar. La comprobación se basa en el formato documentado de `rpm -K`, sin probar contra un RPM real en este equipo. Sigue pendiente comprobar la identidad de la clave y un resumen o versión esperados. La evidencia y el impacto siguientes describen la revisión auditada.
- Evidencia: el retorno de `rpm -K` solo se imprime. P3 simula retorno 1 de esa comprobación y observa `signature_rejected=True, privileged_install_reached=True, status=0`.
- Precondición e impacto: paquete descargado que no supera esa comprobación y posterior consentimiento del usuario. El programa llega a invocar el gestor privilegiado; **no está probado que el gestor real acepte el paquete**, pues conserva sus propias políticas. Tampoco hay comparación del resumen impreso con uno esperado.
- Corrección pequeña pendiente: comprobar identidad de la clave permitida y versión o resumen esperado.

### C03 — Media (corregido en parte): no existe una política de actualización estable verificada

- Ubicación: `lib/swayshell/shell_update.py:322`, `lib/swayshell/shell_update.py:445`, `lib/swayshell/shell_update.py:471`, `scripts/bootstrap.sh:205`.
- Estado actual: el actualizador admite una lista cerrada de canales, `stable` o `main`, con `stable` por defecto (`lib/swayshell/shell_update.py:322`, `lib/swayshell/shell_update.py:445`), y muestra el canal antes de confirmar (`lib/swayshell/shell_update.py:457`). `stable` elige la etiqueta semántica más alta (`lib/swayshell/shell_update.py:471`) y la resuelve a un commit, sin verificar firma (`lib/swayshell/shell_update.py:479`). El bootstrap sobre una copia existente sigue `main` (`scripts/bootstrap.sh:205`). La evidencia y el impacto siguientes describen la revisión auditada.
- Evidencia: `rg -n 'stable|main|verify|rollback|flock' scripts/bootstrap.sh lib/swayshell/shell_update.py`. El bootstrap exige `main`; el actualizador acepta el upstream `refs/heads/...` configurado, consulta su commit y exige avance rápido. `rev-parse --verify` comprueba que el objeto es un commit, no una firma ni su aprobación como versión estable. No se selecciona una publicación estable autenticada.
- Impacto: una instalación ordinaria sigue desarrollo; cambiar el upstream puede seleccionar otra rama del mismo origen admitido. No se afirmó que exista actualmente una rama estable remota ni que se pueda cambiar el origen validado.
- Corrección pequeña pendiente: verificar la firma de la versión estable y aplicar la política de canal también en el bootstrap.

### C04 — Media (corregido): fallo de aplicación sin restauración del checkout

- Ubicación: `lib/swayshell/shell_update.py:526`, `lib/swayshell/shell_update.py:530`, `lib/swayshell/shell_update.py:544`, `lib/swayshell/shell_update.py:391`.
- Estado actual: se guarda un punto de recuperación antes de integrar (`lib/swayshell/shell_update.py:526`); un fallo de merge, apply, comprobación de salud o restart (`lib/swayshell/shell_update.py:530`) restaura revisión y estado publicado, verifica y reinicia (`lib/swayshell/shell_update.py:544`). Esa restauración (`lib/swayshell/shell_update.py:557`) incluye las unidades systemd de usuario instaladas (`lib/swayshell/shell_update.py:568`). La restauración usa `reset --keep` (`lib/swayshell/shell_update.py:417`) y toda la actualización va bajo bloqueo (`lib/swayshell/shell_update.py:352`). La evidencia y el impacto siguientes describen la revisión auditada.
- Evidencia: P1 crea dos repositorios temporales usando la infraestructura de pruebas existente, simula fallo de `apply` y obtiene `apply_failure_status=1, head_still_new=True`. La nueva revisión permanece instalada; `restart` no llega a ejecutarse.
- Impacto: código instalado nuevo y estado anterior o parcialmente aplicado; disponibilidad y recuperación manual. La prueba no demuestra que toda escritura de configuración sea irreversible.
- Corrección pequeña: aplicada según la lectura del código; no se ejecutaron sus pruebas en esta actualización.

### C05 — Media (corregido, sin aislamiento): módulos externos ejecutan código con autoridad del proceso

- Ubicación: `lib/swayshell/manifest.py:170`, `shell/core/ModuleHost.qml:48`, `shell/core/PanelHost.qml:31`, `bin/swayshellctl:1094`.
- Estado actual: los módulos externos se registran sin confianza y desactivados (`lib/swayshell/manifest.py:170`) y ambos anfitriones rechazan cargarlos así (`shell/core/ModuleHost.qml:48`, `shell/core/PanelHost.qml:31`). `module trust` muestra el SHA-256 (`bin/swayshellctl:1106`), exige terminal (`bin/swayshellctl:1108`) y pide escribir el identificador (`bin/swayshellctl:1112`). Un módulo aceptado sigue sin aislamiento, con `network: false` o sin él (`docs/MODULOS.md:1633-1635`). La evidencia y el impacto siguientes describen la revisión auditada.
- Evidencia: P4 valida un manifiesto `network: false`, activado por defecto, cuyo QML contiene un `Process`; resultado `process_qml_network_false_accepted=True`. Los hosts cargan directamente el QML y entregan servicios compartidos completos. La documentación de módulos reconoce acceso a procesos, archivos, red y servicios; no son permisos impuestos por un aislamiento.
- Impacto y límite: instalar/activar un módulo malicioso concede ejecución como usuario, dentro de las restricciones efectivas del servicio. Puede afectar también al proceso que aloja el bloqueo. Esto es un límite de confianza documentado, **no un escape demostrado ni un fallo de autenticación reproducido**. El contrato visual se valida después de instanciar el QML.
- Corrección pequeña: aviso y aceptación aplicados. Una frontera fuerte requiere proceso separado e interfaz limitada y merece otro PR.

### C06 — Baja (corregido en parte): los directorios padre enlazados redirigen la instalación

- Ubicación: `scripts/install.sh:114`, `scripts/install.sh:152`, `scripts/install.sh:154`, `scripts/install.sh:1095`.
- Estado actual: antes de crear directorios (`scripts/install.sh:158`, `scripts/install.sh:1096`) se rechazan los destinos que resuelven fuera de `HOME` (`scripts/install.sh:152`) y se muestra el destino real de los enlazados (`scripts/install.sh:154`); los enlaces dentro de `HOME` se admiten. Sin traductor Python la comprobación de destinos se omite (`scripts/install.sh:116`). Sigue pendiente rechazar padres ajenos o escribibles por terceros. La evidencia y el impacto siguientes describen la revisión auditada.
- Evidencia: P5 ejecuta únicamente la función `ensure_directory` extraída del archivo, en un temporal con `config` enlazado a `outside`; resultado `writes_through_parent_symlink=True`. `[[ -d ... ]]` acepta el directorio enlazado. Las comprobaciones de propiedad del enlace final `app` no validan todos los padres.
- Impacto: escritura en un destino diferente del aparente, con permisos del usuario. Una configuración enlazada puede ser deliberada; no se demostró escalada de privilegios ni capacidad de otro usuario para cambiar esos padres.
- Corrección pequeña pendiente: comprobar propietario y permisos de los padres antes de instalar.

### C07 — Baja (corregido en parte): desinstalación por nombre o heurística puede borrar archivos ajenos

- Ubicación: `scripts/install.sh:915`, `scripts/install.sh:922`, `scripts/install.sh:973`, `scripts/install.sh:1173`, `scripts/install.sh:1339`.
- Estado actual: el tema y el fragmento de Foot se comparan byte a byte antes de borrarse (`scripts/install.sh:915`, `scripts/install.sh:922`, `scripts/install.sh:1201`). Al desinstalar, `swayshell-polkit.service` y `swayshell.service` se quitan si son una versión publicada por el proyecto sin editar; las editadas, enlazadas o no reconocidas solo si el enlace `app` apunta a este repositorio (`scripts/install.sh:1043`), y en otro caso se conservan con aviso (`scripts/install.sh:1178`, `scripts/install.sh:1187`). La unidad antigua solo se migra si se acredita propiedad o es un enlace roto (`scripts/install.sh:1339`); en otro caso se conserva con aviso (`scripts/install.sh:1357`). Si el usuario editó o enlazó una unidad que se va a retirar o reemplazar, antes se guarda una copia (`scripts/install.sh:1024`): al desinstalar (`scripts/install.sh:1077`), al migrar la antigua (`scripts/install.sh:1346`) y al instalar (`scripts/install.sh:1364`). Para migrar la antigua y aceptar la principal al instalar, la identificación de versiones anteriores sigue dependiendo de dos líneas de texto (`scripts/install.sh:973`). La evidencia y el impacto siguientes describen la revisión auditada.
- Evidencia: `nl -ba scripts/install.sh | sed -n '519,532p;608,620p;697,717p'`. El fragmento de tema se borra si es archivo regular no enlazado, sin comparar contenido ni acreditar origen. La migración elimina la unidad antigua por nombre; no aplica `owns_unit` a esa unidad. La identificación de versiones anteriores de la unidad actual depende de dos líneas de texto.
- Precondición e impacto: el usuario reutilizó esos nombres o personalizó el fragmento; pérdida de configuración o parada de un servicio que no pertenece a la instalación. No se ejecutó ninguna desinstalación real.
- Corrección pequeña pendiente: verificar un marcador y el contenido esperado de la unidad anterior antes de migrarla.

### C08 — Media (corregido): el rechazo de root llega después de ejecutar código

- Ubicación: `scripts/install.sh:2`, `scripts/install.sh:12`, `scripts/bootstrap.sh:2`.
- Estado actual: instalador y bootstrap comprueban EUID al inicio con un mensaje literal (`scripts/install.sh:2`, `scripts/bootstrap.sh:2`); el instalador localiza el traductor Python después (`scripts/install.sh:12`). La evidencia y el impacto siguientes describen la revisión auditada.
- Evidencia: `nl -ba scripts/install.sh | sed -n '5,12p;45,65p'`. Antes de comprobar EUID se localiza `python3` por PATH y se ejecuta. Al rechazar root se llama a `fail`, que traduce el mensaje mediante Python importando código de `root/lib`. El rechazo no es una barrera anterior a la ejecución.
- Precondición e impacto: ejecución accidental como root de una copia o PATH manipulados; el mensaje de rechazo puede llegar después de ejecutar código privilegiado. Ejecutar una copia shell hostil ya implica confianza; no se atribuye aquí una escalada accesible a un usuario sin esa invocación privilegiada. El bootstrap sí comprueba EUID antes de localizar Git.
- Corrección pequeña: aplicada según la lectura del código.

### C09 — Media (corregido): una etiqueta omite verificaciones previas a integrar

- Ubicación: `.github/workflows/unit.yml:17`, `.github/workflows/osv.yml:19`, `.github/workflows/codeql.yml:19`.
- Estado actual: los tres trabajos ya no condicionan su ejecución a la ausencia de `patch`. La evidencia y el impacto siguientes describen la revisión auditada.
- Evidencia: `rg -n 'if:|patch|permissions:|uses:' .github/workflows/*.yml`. Los tres trabajos condicionan toda su ejecución a la ausencia de `patch`. Se aplica a cualquier modificación del PR; no hay filtro por alcance de archivos. El análisis de secretos, las reglas Python y ShellCheck del flujo de seguridad permanecen activos.
- Impacto: cambios de código etiquetados pueden llegar a revisión sin esas regresiones ni esos dos análisis. El push a `main` los ejecuta después. No se consultaron las reglas remotas de protección de rama: no se afirma que un usuario sin permisos pueda etiquetar o integrar.
- Corrección pequeña: aplicada según la lectura de los flujos.

### C10 — Baja (corregido en parte): dependencia del analizador Python sin fijar

- Ubicación: `.github/workflows/security.yml:39`.
- Estado actual: `ruff` se instala con versión fija, sin resumen (`.github/workflows/security.yml:39`). La evidencia y el impacto siguientes describen la revisión auditada.
- Evidencia: `sed -n '36,40p' .github/workflows/security.yml`: la instalación de `ruff` no fija versión ni resumen. Todas las referencias `uses:` observadas sí están fijadas a identificadores de 40 caracteres hexadecimales.
- Impacto: resultados y cadena de suministro del analizador cambian sin revisión del repositorio; no se confirmó compromiso de ninguna dependencia.
- Corrección pequeña pendiente: fijar los hashes del analizador en un archivo de requisitos mínimo, actualizado mediante PR.

## No confirmado

Estos puntos requieren validación adicional. La severidad es potencial y no incrementa el recuento de defectos confirmados.

| Hipótesis | Severidad potencial | Archivo:línea y evidencia disponible | Validación pendiente y corrección pequeña si se confirma |
| --- | --- | --- | --- |
| Dos actualizaciones intercalan merge, apply y restart | media | `lib/swayshell/shell_update.py:352`: hay un bloqueo `flock` para toda la actualización, además de las revalidaciones (`lib/swayshell/shell_update.py:521`, `lib/swayshell/shell_update.py:524`). No alcanza a Git ejecutado aparte ni al bootstrap. | Prueba concurrente con barreras, incluida una operación externa sobre el checkout. No se reprodujo corrupción. |
| Carrera de sustitución de directorios al copiar módulos | media | `lib/swayshell/manifest.py:196`, `lib/swayshell/manifest.py:213`: recorrido por rutas; `O_NOFOLLOW` protege el archivo final, no fija cada padre. Existen comprobaciones de contención y rechazo de enlaces. | Intentar intercambio concurrente del directorio fuente en un temporal; si se reproduce, recorrer por descriptores con apertura sin seguimiento. No se demostró traversal estático. |
| Desbloqueo ante caída del proceso o comportamiento del compositor | alta | `shell/core/LockScreen.qml:625`, `systemd/swayshell.service:15`: hay bloqueo de sesión y reinicio; las pruebas locales no equivalen a una sesión real. | VM con varios monitores, caída de autenticador, caída del proceso, suspensión y reinicio. Mantener bloqueo seguro en el compositor y un autenticador independiente del QML externo. |
| Inyección en firewall, VPN, SSH o DNS | alta | `lib/swayshell/firewall.py:193`, `lib/swayshell/vpn.py:145`, `shell/modules/startmenu/maintenance.py:512` (estado), `shell/modules/startmenu/maintenance.py:572` (argv), `shell/core/NetworkModel.js:177`: validación y argv separados. | No se identificó una cadena que atraviese estas defensas. Ampliar regresiones con opciones, controles y nombres ambiguos; no introducir shell para estos datos. |
| Borrado fuera del plan de limpieza por carrera | alta | `shell/modules/startmenu/cleanup.py:377`, `shell/modules/startmenu/cleanup.py:644`: revalidación, descriptores e identidades; en limpieza del sistema la herramienta privilegiada vuelve a recorrer destinos. | Prueba adversarial entre revalidación y ejecución privilegiada, en entorno desechable. Preferir objetivos inmutables o validar dentro del componente privilegiado. No se ejecutó limpieza real. |
| Instalar un paquete con firma inválida pese a la política del gestor | alta | `shell/modules/startmenu/maintenance.py:2569`: un retorno distinto de cero de `rpm -K` o la ausencia de `signatures OK` (`shell/modules/startmenu/maintenance.py:2573`) ya detienen el flujo; no se exige una clave concreta (`shell/modules/startmenu/maintenance.py:2563`). | Paquete de prueba y configuración de firmas en VM. Comprobar la identidad de la clave como propone C02; no afirmar aceptación por el gestor sin esa prueba. |

## Controles verificados y cobertura por área

- **Bootstrap e instalación:** `set -euo pipefail`, umask 077, rechazo de root, Git aislado de configuración global, origen exacto, TLS obligatorio, hooks desactivados, avance rápido y rechazo de cambios locales (`scripts/bootstrap.sh:25`, `scripts/bootstrap.sh:136`, `scripts/bootstrap.sh:206`). No hay tubería de descarga/ejecución dentro de los scripts revisados. La simulación retorna antes de actualizar o descargar en `scripts/bootstrap.sh:201` y `scripts/bootstrap.sh:213`, y antes de ejecutar el gestor en `scripts/install.sh:405`; sale antes de crear enlaces/unidades en `scripts/install.sh:1263`. Esto no significa que una simulación no ejecute sondas, traductor o lecturas. No se ejecutó el instalador completo contra el sistema.
- **Actualización:** binario Git absoluto, origen único, configuración admitida por lista, limpieza del checkout, rechazo de cambios ocultos y submódulos, previsualización en repositorio temporal, confirmación y descarga del mismo identificador visto (`lib/swayshell/shell_update.py:29`, `lib/swayshell/shell_update.py:158`, `lib/swayshell/shell_update.py:461`, `lib/swayshell/shell_update.py:514`). Hay además canal (C03), restauración (C04) y bloqueo; estas defensas no sustituyen la verificación de firma.
- **Traversal de módulos:** `_qml` restringe a un nombre QML simple y rechaza enlaces/salidas del directorio (`lib/swayshell/manifest.py:46`). El árbol rechaza enlaces, archivos especiales y excesos de tamaño, profundidad y número (`lib/swayshell/manifest.py:213`); se revalida la copia (`lib/swayshell/manifest.py:480`) y se publica por renombrado (`lib/swayshell/manifest.py:494`). No se encontró bypass estático con `../` ni enlace final. Una declaración de red no limita el código QML (C05).
- **Contraseñas y bloqueo:** `LockAuth.js:37` construye argv solo con runner, helper y usuario; `LockAuth.js:62` consume una carga terminada en NUL una sola vez; `LockScreen.qml:591` la envía por stdin y cierra la entrada. `LockBox.qml:113` limpia el campo antes de emitir. No se encontró contraseña colocada expresamente en argv, entorno o registros en este flujo. No se inspeccionó memoria de procesos ni se usaron contraseñas reales. Las cadenas administradas no garantizan borrado físico de memoria.
- **Fallos de autenticación:** `LockAuth.js:78` solo acepta salida normal y código cero. `LockScreen.qml:606` rechaza timeout antes del veredicto y `LockScreen.qml:618` desbloquea únicamente en la rama de éxito; fallos de arranque mantienen el bloqueo (`LockScreen.qml:302`). Esto acredita lógica local, no garantía ante fallos del compositor.
- **Servicio y privilegios:** `systemd/swayshell.service:17` aplica `NoNewPrivileges`, sistema de archivos protegido, temporales privados y umask 0077; app y módulos figuran como solo lectura. Se permiten escrituras de configuración, estado, caché y runtime. `lib/swayshell/firewall.py:424`, `shell/core/MaintenanceService.qml:73` y `LockAuth.js:44` usan unidades transitorias del usuario para ejecutar fuera de ese confinamiento. Es una vía explícita de diseño: no equivale a root automático; las operaciones administrativas aún pasan por autorización. No se halló una regla local de elevación sin contraseña en los archivos revisados.
- **Firewall:** puertos, protocolos, zonas, políticas y servicios se validan antes de crear argv; `pkexec` apunta a herramientas del sistema (`lib/swayshell/firewall.py:300`) y parte de las escrituras de firewalld va por D-Bus/Polkit (`lib/swayshell/firewall.py:5`). No se encontró interpolación de datos en un shell. No se modificaron reglas reales ni se probó el agente de autorización.
- **VPN:** `lib/swayshell/vpn.py:145` limita la acción a conectar, desconectar o eliminar, selecciona el perfil con `id` y verifica el tipo; elimina por UUID (`lib/swayshell/vpn.py:121`), solo perfiles de nombre único (`lib/swayshell/vpn.py:298`) e inactivos (`lib/swayshell/vpn.py:302`), y el panel pide confirmación antes (`shell/modules/vpn/Panel.qml`). La importación abre cada componente sin seguir enlaces y limita tamaño (`lib/swayshell/vpn.py:243`); el selector de archivos solo rellena la ruta, rechaza direcciones que no son locales y la importación sigue pidiendo pulsar el botón. Las claves pasan por una tubería al importador, sin copiar el perfil en un temporal de texto. No se activó una conexión real ni se comprobó política de rutas/DNS de perfiles importados.
- **SSH:** unidades y acciones están predefinidas; se muestra aviso y se confirma/revalida (`shell/modules/startmenu/maintenance.py:512`, `shell/modules/startmenu/maintenance.py:572`, `shell/modules/startmenu/maintenance.py:2942`). Desactivar incluye `sshd.socket` salvo que systemd indique que no existe. No se cambió la configuración del servidor. Una lectura fallida del estado no autoriza a activar, ni antes del aviso ni al revalidar; el menú la muestra como estado desconocido (`shell/modules/startmenu/maintenance.py:611`).
- **DNS:** `NetworkModel.js:155` restringe DNS personalizado a hasta cuatro direcciones IPv4; `NetworkModel.js:177` valida UUID y construye argv; `NetworkService.qml:116` invoca ruta absoluta. No se encontró inyección. Los campos modificados son IPv4: no se acredita ausencia de DNS IPv6 ni cifrado DNS. Un modo IPv4 no debe presentarse como garantía de privacidad de todo el tráfico.
- **Instaladores:** distinguir los scripts sin resumen esperado (C01), la comprobación de firma sin clave esperada (C02) y los artefactos que sí comparan digest (`shell/modules/startmenu/maintenance.py:791`, `shell/modules/startmenu/maintenance.py:819`). No se generaliza un defecto a todos los instaladores.
- **EXE:** `run-exe.sh:56` valida archivo y extensión, usa arrays y separadores de opción; `run-exe.sh:91` ejecuta el programa con autoridad del usuario. Es ejecución intencional, no aislamiento de aplicaciones desconocidas. Sus registros son privados, con límite de número (`run-exe.sh:49`); no se garantiza que la salida de una aplicación nunca contenga información privada. La extracción de iconos sí tiene namespace sin red, límites y entrada de solo lectura (`exe_thumbnail.py:257`); su directorio de trabajo es un `mkdtemp` 0700 del directorio temporal del sistema, porque SELinux no deja al dominio del thumbnailer borrar directorios en `~/.cache`. No se lanzó ningún EXE real.
- **Limpieza:** `cleanup.py:395` compara plan, identidad, archivos abiertos y contenido del árbol; elimina usando descriptores. `cleanup.py:644` revalida antes de elevar. La retirada de módulos comprueba contención, mantiene bloqueo y restaura el directorio ante errores de publicación (`bin/swayshellctl:1246`, `bin/swayshellctl:1304`). No hay evidencia de un borrado arbitrario confirmado en estas rutas.
- **Flujos automatizados:** las acciones están fijadas a SHA; permisos generales de lectura y escritura de resultados de seguridad solo en trabajos de análisis. No se observó evento privilegiado de PR con checkout del código ajeno. La unidad ejecuta `python3 -m unittest`; el análisis semántico declara solo Python y las reglas Python excluyen tests. ShellCheck cubre `scripts/*.sh` y `tests/smoke/*.sh`, pero deja fuera `shell/modules/startmenu/run-exe.sh` (`.github/workflows/security.yml:50`). No hay trabajo que monte un compositor y pruebe el bloqueo real. `tests/unit/test_lockscreen.py:411` condiciona pruebas QML a disponer del ejecutable, de modo que un estado verde puede incluir omisiones; el flujo unitario instala Quickshell (`.github/workflows/unit.yml:28`). No se obtuvo cobertura porcentual ni se consultaron resultados remotos.

## Evidencia reproducible de las pruebas aisladas

Los bloques P1–P5 corresponden a la revisión auditada y no se han vuelto a ejecutar: sobre el árbol actual no acreditan el comportamiento vigente. En particular, P5 extrae `ensure_directory` sin la función `check_destinations` que ahora invoca (`scripts/install.sh:1096`), por lo que ya no representa al instalador.

P1 — fallo de aplicación; solo repositorios temporales, transporte local sustituido por la infraestructura existente:

```python
import contextlib, io, sys
from unittest.mock import patch
sys.path.insert(0, 'lib')
from swayshell import shell_update as u
from tests.unit.test_startmenu_shell_update import ShellUpdateTests
c = ShellUpdateTests()
try:
    with contextlib.redirect_stdout(io.StringIO()):
        c.setUp()
        latest = c.newer_version()
        with patch.object(u, 'run_cli', side_effect=u.UpdateError('startmenu.shell_update_apply_failed')):
            status, _, _ = c.run_update('', assume_yes=True)
        changed = c.git(c.clone, 'rev-parse', 'HEAD') == latest
    print(status, changed)  # 1 True
finally:
    c.doCleanups()
```

P2 y P3 — decisiones de instaladores; descarga, autorización y ejecución totalmente sustituidas:

```python
import contextlib, io, runpy, sys
from types import SimpleNamespace
from unittest.mock import patch
sys.path[:0] = ['lib', 'shell/modules/startmenu']
h = runpy.run_path('shell/modules/startmenu/maintenance.py')
f = h['install_ai_script']  # P2
# Para P3 sustituir la asignación anterior por:
# f = h['install_chatgpt_rpm']
calls = []
def fake(args, **kw):
    calls.append(args)
    out = kw.get('stdout')
    if hasattr(out, 'write'):
        out.write(b'#!/bin/sh\nexit 0\n')
        out.flush()
    return SimpleNamespace(returncode=1 if '-K' in args else 0,
                           stdout='', stderr='invalid signature' if '-K' in args else '')
with patch.dict(f.__globals__, subprocess=SimpleNamespace(run=fake),
                available=lambda _: True, confirm_ai_install=lambda _: True), \
        contextlib.redirect_stdout(io.StringIO()):
    # P3: f(['/usr/bin/true'], 'https://example.invalid/audit.rpm')
    status = f('audit', ['/usr/bin/true'])
print(status, calls[-1][0])
# P2: 0 /usr/bin/bash. P3 en la revisión auditada: 0 /usr/bin/sudo, aun después del retorno 1 de -K.
# En el código actual P3 debe terminar en 1 /usr/bin/rpm (deducido por lectura, no ejecutado).
```

P4 — validación del manifiesto; no se ejecuta QML:

```python
import sys, tempfile
from pathlib import Path
sys.path.insert(0, 'lib')
from swayshell.manifest import validate_manifest
with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp) / 'demo'
    d.mkdir()
    (d / 'Widget.qml').write_text('import QtQuick\nimport Quickshell.Io\n'
        'Item { Process { command: ["/usr/bin/true"]; running: true } }')
    m = dict(schema=1, id='demo', name='Demo', widget='Widget.qml',
             defaultEnabled=True, defaultSection='left', network=False)
    print(validate_manifest(m, d)['id'])  # demo
```

P5 — padres enlazados; se ejecuta solo la función extraída:

```python
import tempfile, subprocess
from pathlib import Path
s = Path('scripts/install.sh').read_text()
body = s[s.index('ensure_directory() {'):s.index('\nedit_sway() {')]
with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    (d / 'outside').mkdir()
    (d / 'config').symlink_to(d / 'outside', target_is_directory=True)
    subprocess.run(['bash', '-c', body + '\nensure_directory "$1"',
                    'audit', str(d / 'config' / 'swayshell')], check=True)
    print((d / 'outside' / 'swayshell').is_dir())  # True
```

Ejecutar estos bloques desde la raíz de la revisión auditada mediante `PYTHONDONTWRITEBYTECODE=1 python3 -B`, usando entrada estándar. No requieren red, autorización ni escritura persistente en el proyecto.

## Analizadores y pruebas

| Comando ejecutado | Resultado y alcance |
| --- | --- |
| `gitleaks detect --no-banner --redact --source . --log-level warn` | Salida 0, sin hallazgos comunicados. Escaneo del historial local disponible; no acredita historial remoto completo ni ausencia universal de secretos. |
| `shellcheck -f gcc scripts/*.sh tests/smoke/*.sh` | Salida 0. No cubre por sí mismo el lanzador EXE ubicado fuera de esos patrones. |
| `shellcheck -f gcc shell/modules/startmenu/run-exe.sh` | Salida 0 en la comprobación adicional local; ese archivo no queda cubierto por el patrón del flujo automatizado actual. |
| `ruff check --no-cache --select S --exclude tests .` | Salida 0. Respeta supresiones locales; no demuestra seguridad de los comandos admitidos. |
| `osv-scanner scan --recursive .` | Salida 128: no encontró fuentes de paquetes analizables. **Sin cobertura efectiva de vulnerabilidades de dependencias**; no es un resultado limpio. |
| `hadolint --version` y búsqueda de archivos de contenedor | Versión 2.16.1 disponible; no hay archivos de contenedor encontrados a los que aplicar reglas. No aplicable, no escaneo aprobado. |

Se ejecutó la selección de regresiones siguiente, con bytecode desactivado:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest \
  tests.unit.test_startmenu_shell_update tests.unit.test_lockscreen \
  tests.unit.test_module_cli tests.unit.test_firewall tests.unit.test_vpn \
  tests.unit.test_startmenu_cleanup tests.unit.test_install \
  tests.unit.test_install_packages tests.unit.test_exe_thumbnail tests.unit.test_exe_saves
```

Resultado de esa selección: **229 pruebas, 165,485 segundos, OK, sin omisiones comunicadas**. Incluye las pruebas QML fuera de pantalla disponibles en este entorno. No equivale a la suite completa ni a integración con compositor, autorización, paquetes o red reales. Las cinco pruebas aisladas P1–P5 se ejecutaron además de esta selección.

## Tamaño y propuesta de división

Evidencia: `wc -lc` sobre los cinco archivos indicados, repetido el 2026-12-22; tamaño en bytes, sin inferir tiempos de ejecución.
El tamaño no es por sí solo una vulnerabilidad. Severidad de mantenibilidad: **baja**; aumenta el coste de revisar límites de confianza y regresiones.

| Archivo:línea | Líneas | Bytes | División pequeña propuesta |
| --- | ---: | ---: | --- |
| `shell/modules/startmenu/maintenance.py:1` | 3273 | 145364 | Extraer primero descarga/verificación de artefactos; después operaciones SSH, paquetes y catálogo. Mantener un despachador fino y funciones públicas compatibles. |
| `shell/modules/startmenu/Panel.qml:1` | 2424 | 126445 | Extraer vistas de categorías y diálogos; conservar estado y navegación en el contenedor. |
| `bin/swayshellctl:1` | 1804 | 87786 | Separar comandos de módulos y publicación transaccional; dejar parser y despacho en el ejecutable. |
| `shell/core/FirewallView.qml:1` | 1207 | 57309 | Separar edición de reglas, estado y confirmaciones; mantener un único propietario del estado de operación. |
| `lib/swayshell/firewall.py:1` | 1674 | 68137 | Extraer validadores puros, analizadores por backend y ejecutor privilegiado con argv tipado. |

Corrección propuesta: una extracción por PR, sin cambios funcionales simultáneos, con las regresiones correspondientes. No se recomienda dividir por un límite arbitrario de líneas ni afirmar mejoras de rendimiento sin medición.

## Plan de PRs pequeños

Orden obligatorio: **Seguridad > Estabilidad > Compatibilidad > Mantenibilidad > Rendimiento**.

Estado al 2026-12-22: la lista conserva el plan original. Según los estados anteriores, están aplicados el 4, el aviso del 5 y la transacción con bloqueo del 7; el 2, 3, 6, 8 y 9 están aplicados en parte; el 1 sigue pendiente. El 10 y el 11 no se revisaron.

1. **Seguridad:** completar C02 bloqueando una clave no autorizada; regresión que compruebe ausencia de invocación privilegiada.
2. **Seguridad:** fijar versión y autenticidad de scripts externos y sustituir la tubería del ejemplo (C01); probar rechazo de contenido alterado y cancelación sin ejecución.
3. **Seguridad:** retirar excepción `patch` de controles obligatorios (C09); incluir lanzador EXE en ShellCheck y fijar analizador Python (C10).
4. **Seguridad:** adelantar rechazo de root (C08); probar con intérprete señuelo que no se invoca antes del rechazo.
5. **Seguridad:** aviso de autoridad real de módulos externos (C05), con aceptación antes de activarlos. Diseño de aislamiento separado solo tras definir una interfaz mínima.
6. **Seguridad:** política de canal estable y firma de versiones (C03), con regresiones para canal desconocido, firma inválida y revisión distinta de la previsualizada.
7. **Estabilidad:** transacción de actualización con recuperación (C04); conservar el estado previo y probar fallos de apply y restart. Añadir prueba de concurrencia y bloqueo por checkout en un PR posterior pequeño.
8. **Estabilidad:** proteger archivos personalizados y acreditar propiedad al migrar/desinstalar (C07); pruebas de nombres coincidentes y contenido modificado.
9. **Compatibilidad:** definir soporte de padres enlazados y comprobar destino efectivo (C06). Añadir pruebas de escritorio real para bloqueo y documentar alcance IPv4 del selector DNS; no prometer integración que el CI omite.
10. **Mantenibilidad:** extraer una responsabilidad de cada archivo grande según la tabla, empezando por verificadores y construcción de argv; mantener interfaces y regresiones.
11. **Rendimiento:** medir latencia de apertura de menús, número de sondas y memoria del QML; optimizar únicamente el cuello de botella medido en otro PR.

Este informe no crea commits, incidencias ni PRs y no cambia código.
