# Historial de cambios

Resumen de las etiquetas locales y del código correspondiente: las secciones
v0.1.8–v0.1.14, v0.1.80 y v0.1.119–v0.1.122. v0.1.80 reúne los cambios posteriores a
v0.1.14 y v0.1.119 los posteriores a v0.1.80; v0.1.120, v0.1.121 y v0.1.122 reúnen cada una los
posteriores a la anterior. Las demás etiquetas no tienen sección propia.
Las mejoras reducen riesgos concretos; sus límites se describen en el
[modelo de amenazas](docs/MODELO-AMENAZAS.md).

## Sin publicar

## v0.1.158

- **El brillo ya no salta al valor anterior** (#734). Mientras una escritura lenta
  (monitor externo) está en curso, el control enseña el último valor pedido y ese valor
  se aplica al terminar, también si se vuelve al de partida, se cambia el de otro
  monitor o se cierra el panel entretanto.
  Si una escritura falla, volver al valor leído antes también se escribe y se lee de nuevo;
  cada monitor conserva su propio error aunque se cambie otro, y al reabrir el panel la
  lectura espera a que termine la escritura pendiente.

## v0.1.157

- **Partidas y programas de Windows con espacios especiales en el nombre** (#731). Un espacio ideográfico o
  de no separación impedía copiar cualquier partida y abrir programas con esa ruta; ahora se admiten, y los
  nombres con caracteres de control o no codificables se omiten de la copia con un aviso, sin bloquear el
  resto. La copia automática avisa si falla (reintentando mientras el escritorio aún no admita
  notificaciones) y solo vuelve a avisar de los omitidos cuando crea una copia nueva. Al preparar el entorno
  de Windows por primera vez se anuncia que tardará. Un programa que falla tras 30 segundos o más ya no se da
  por no abierto; en esa primera preparación el aviso no distingue si falló ella o el programa.

## v0.1.156

- **Cerrar la terminal ya no hace que el instalador diga «terminado»** (#723). La ventana solo lo dice si el
  guion llega al final sin error; una señal, también la del cierre de la terminal, deja el estado en error.
- **La pantalla final del instalador enseña lo que no se pudo instalar o aplicar** (#723). Lista los
  opcionales marcados que fallaron, las opciones no aplicadas y los demás avisos (aplicaciones predeterminadas,
  Bluetooth, recarga de Sway, marca de instalación, mise), y permite abrir los detalles también ahí.

## v0.1.155

- **La máquina virtual de Windows ya no corta su instalación** (#721). Mientras Windows se instala,
  **Aplicar** no hace nada y lo dice, y **Detener** y **Reparar** piden un «sí» explícito. **Aplicar** y
  **Reparar** solo borran el contenedor anterior cuando el nuevo arranca; si falla, vuelve el anterior.
- **Abrir Windows sin esperas inútiles** (#721). Si Windows aún no ha respondido nunca, ya no se
  esperan dos minutos: se comprueba una vez y se abre el visor.

## v0.1.154

- **Interrumpir ya no deja el sistema a medias** (#722). Ctrl+C o cerrar la terminal durante una
  transacción de paquetes (preparación del acceso a dispositivos, herramientas y ayudante de compilación)
  espera a que termine y no empieza el paso siguiente. Al activar o quitar un disco, lo hecho se deshace,
  y `/etc/fstab` se sustituye y se restaura entero, con `fsync` y renombrado. La actualización de la copia
  con el bootstrap acaba la fusión de Git antes de salir.

## v0.1.153

- **Bloqueo al suspender y errores de desbloqueo** (#729). Los plazos del bloqueo,
  contando arrancar el respaldo `swaylock`, quedan por debajo de los 5 s que concede
  logind, y solo cuenta como ya abierto un `swaylock` de la sesión propia. En la
  pantalla nativa se conserva lo escrito durante la pausa tras un fallo, y los fallos
  técnicos y de plazo ya no se muestran como contraseña incorrecta.

## v0.1.152

- **La limpieza de disco vuelve a borrar** (#720). Sway, `fusermount3`, `ssh-agent` y
  `gnome-keyring-daemon`, que el núcleo puede no dejar inspeccionar, ya no bloquean las limpiezas de
  temporales y de caché; las carpetas de caché con enlaces duros se limpian sin tocar los demás nombres;
  y los paquetes huérfanos confirmados en la ventana se desinstalan.

## v0.1.151

- **Desbloqueo con nombres de usuario NSS válidos** (#719). La pantalla de bloqueo nativa ahora admite
  nombres con mayúsculas, puntos, dominio (`usuario@dominio`) y hasta 256 caracteres, rechazando solo
  valores vacíos, de más de 256 caracteres, `.`, `..`, solo numéricos, con guion inicial o con caracteres
  de control, espacios, `/` o `:`. Si no hay un nombre de usuario válido tras comprobar `id -un`, se
  recurre al respaldo (`swaylock`) antes de tomar el bloqueo nativo.

## v0.1.150

- **Borrar los datos de Android ya no vacía carpetas montadas dentro** (#718). Si hay algo montado en ellos
  (por ejemplo, una carpeta personal con `mount --bind`), no se borra nada y se muestra qué desmontar.
  Si no se pueden comprobar los montajes, los datos se conservan y se avisa.

## v0.1.149

- **El selector de grupo ya no se cierra al abrirse con clic** (#716). Al tomar foco exclusivo la barra o
  el dock, Sway limpia la ventana activa (`activeWindowId` pasa a `null`); `TaskPicker` ahora ignora ese
  cambio inicial y solo se cierra cuando una ventana real recupera o cambia el foco fuera de la barra/dock.

## v0.1.148

- **Clic en otros iconos de la barra o dock con el selector de grupo abierto** (#714). `TaskPicker` ya no
  captura el puntero (`grabFocus: false`), así que pulsar cualquier otro icono de la barra o el dock responde
  al primer clic; la navegación por teclado (flechas, Enter y Escape) se mantiene desde la barra y el dock, y
  el selector se cierra al abrir otro panel o cambiar de ventana activa.

## v0.1.147

- **Aplicaciones Android con Waydroid (solo Fedora)** (#679). **Instalar → Compatibilidad** las ofrece con o sin
  Play Store; el doble clic instala un `.apk`, **Actualizar Android** actualiza y **Eliminar → Compatibilidad**
  las quita, preguntando aparte antes de borrar los datos. Las imágenes vienen de `ota.waydro.id` y
  SourceForge (excepción a la regla 1, solo al pulsar). Al quitarlas, la ventana avisa si conserva los datos o
  si falla la simulación del borrado. Sin probar todavía en un equipo real.
- **Miniaturas centradas sobre su icono en el dock y la barra de tareas** (#712). Tanto el aviso al pasar el
  ratón como el selector al hacer clic usan una ventana emergente anclada en Wayland (`AnchoredPopup`) para
  centrarse sobre el icono en coordenadas reales de pantalla sin tapar el dock ni desplazarse hacia un lado.
  Las tarjetas pasan a un contenedor limpio sin bordes en reposo, título en una línea y botón de cierre al
  pasar el ratón o con foco de teclado.
- **Áreas de trabajo y apilado de ventanas restaurados** (#711). Se revierten los cambios de #690 y #692 para
  recuperar el indicador anterior de áreas de trabajo y las tarjetas apiladas en capas detrás del icono.

## v0.1.146

- **Desconectar la pantalla enfocada no debe cerrar la barra** (#641). Con Sway 1.12, Quickshell
  0.2.1 se cerraba al procesar un evento de áreas de trabajo después de quitar esa salida.
  swayshell ya no crea la parte de Quickshell que los procesa: lee las áreas del árbol de
  `swaymsg`, que ya consultaba, y envía las órdenes con `swaymsg`.
- **El área nueva sale como actual al momento y una lectura fallida se repite** (#641). Al ir a un
  área nueva ya no queda ninguna sin marcar mientras se lee el árbol, y si `get_tree` falla se
  vuelve a pedir hasta dos veces.
- **Un área con barra invertida o comillas en el nombre ya no crea otra al pulsarla** (#641). El
  nombre se cita como lo lee Sway, sin escapes, al ir al área y al mover allí una ventana.
- **Mover un grupo de ventanas a otra área mantiene su orden** (#641). Se envía una sola orden con
  todas las ventanas en lugar de una por ventana, salvo si el nombre del área acaba en un número
  impar de barras invertidas: Sway no separaría las órdenes unidas, así que entonces se envía una por
  ventana y el orden no está garantizado. Además, ni la barra de tareas ni las áreas de trabajo
  vuelven a pedir sin límite un árbol que no se puede aplicar.
- **Pruebas de la barra de tareas estables y documentación de `pidwait`** (#644). Dos pruebas medían
  avisos, menús e iconos tras un tiempo fijo, aunque Qt no los recoloca hasta el siguiente fotograma:
  ahora ordenan la fila antes de medirla o vuelven a leer hasta que la medida se cumple. La
  documentación de módulos explica para qué se usa `pidwait`. El shell no cambia.
- **Las pruebas del instalador no miran el guion de sesión del equipo** (#644). El instalador
  pregunta primero si el destino de la sesión está activo y solo si no lo está comprueba el guion de
  `sway-systemd`; lo que hace con la sesión no cambia.
- **Ajustes abre el panel de Pantallas** (#214). **Inicio → Sistema → Ajustes → Pantalla** tiene el
  botón **Abrir Pantallas**, con una línea que dice que allí están la disposición, la resolución y el
  brillo de cada monitor. Solo aparece con el módulo `display` activado. La búsqueda del menú Inicio
  encuentra **Ajustes** también por pantallas, monitor, resolución y brillo, en español e inglés,
  solo con ese módulo activado.
- **Abrir Pantallas funciona aunque su botón no quepa en la barra** (#214). Un panel pedido desde
  otra parte del escritorio se abre al final de la barra cuando en ella no hay un botón visible que
  pueda abrirlo: porque no cabe, porque no está colocado, porque su módulo está oculto (sin nada que
  mostrar) o porque su botón no se pudo cargar y solo muestra el aviso. Esto incluye los paneles de
  los módulos ocultos, también con sus atajos y órdenes.
- **La página Pantalla de Ajustes se desplaza** (#214) cuando no cabe, con el texto grande o en una
  pantalla baja: la vista sigue al foco del teclado, deja también a la vista, si cabe, la línea que
  describe el control, y Re Pág y Av Pág la mueven desde cualquier punto de Ajustes, pestañas
  incluidas.

## v0.1.145

- **Más iconos reales en Instalar y Eliminar** (#664) (#667). Brave, HandBrake, jq, Python, Vivaldi y Zen
  Browser muestran el icono de su web, empaquetado con el repositorio y con sus marcas en
  `shell/icons/CREDITS`. Las demás entradas pendientes siguen con glifo porque su web no dio un icono
  propio. El de jq va sin su fondo blanco y toma el color del texto del tema, para que no se vea como un
  cuadrado blanco en tema oscuro.

## v0.1.144

- **Correcciones de una auditoría en las comprobaciones de SELinux** (#689). Las reglas de carpetas
  revisan mejor las carpetas personales y las equivalencias antes de crearse, solo se crean si después
  se pueden volver a leer, y la lista de valores locales admite descripciones con tabuladores. La
  documentación recoge el conflicto con las equivalencias que quedan debajo de la carpeta y el límite
  de 512 caracteres de la expresión; al superarlo, el aviso dice que la ruta es demasiado larga,
  también en una sugerencia de la página Avisos. La prueba de la ventana de seguridad cuenta ya esa
  clave nueva entre los avisos que puede mostrar.
- **Correcciones de una auditoría en la actualización de las unidades de usuario** (#689). Deshacer
  una actualización recupera las unidades anteriores con sus permisos y vuelve a arrancar las que
  estaban en marcha, dando a la barra el mismo plazo que en un reinicio normal, también cuando antes
  no estaba en marcha, y una unidad enlazada en la copia del código no se instala.

## v0.1.143

- **Print captura un área y la deja en el portapapeles.** Se selecciona con el ratón, la
  imagen queda copiada como `image/png` para pegarla y además se guarda en `Screenshots`;
  un aviso dice «Captura copiada». Escape no crea archivos ni cambia el portapapeles, y
  pulsar otra vez durante la selección no abre un segundo selector. Si no se puede guardar
  (carpeta sin escritura o `Pictures` que no es una carpeta), Print copia la imagen igualmente
  y avisa «Captura copiada; no se pudo guardar», y Shift+Print avisa del fallo (#655).
  Shift+Print pasa a guardar la pantalla completa en un archivo, sin copiarla, y Ctrl+Print
  sigue copiando la pantalla completa. `grim`, `slurp`, `wl-clipboard` y `libnotify` pasan a
  la instalación base; si faltan al pulsar una de estas teclas (por ejemplo, tras actualizar),
  en Fedora se abre una terminal para instalarlos, que pide clave y confirmación. Si la
  captura del área falla, un aviso lo dice. **Si tienes atajos propios que llaman a
  `swayshell-keys`, revísalos:** `full` ahora selecciona un área, la guarda y la copia, y
  `region` guarda la pantalla completa sin abrir el selector.
- **Más fallos de captura avisan** (#655). Un archivo que no se puede escribir (por ejemplo,
  con el disco lleno) o una imagen vacía cuentan como fallo y ya no se anuncian como captura
  guardada. Ctrl+Print, que fallaba en silencio, avisa «No se pudo capturar la pantalla». Si
  solo falta `libnotify` y la captura falla, se ofrece instalarlo. Si faltan paquetes y no se
  puede ofrecer instalarlos, un aviso los nombra (cuando `libnotify` está) y se hace la
  captura que siga siendo posible.
- **Un selector de área que falla ya avisa** (#655). Cancelar con Escape sigue sin decir
  nada; cualquier otro fallo de `slurp` avisa «No se pudo capturar la pantalla».
- **La lista de atajos muestra las tres capturas** (#655): «Capturar un área», «Capturar la
  pantalla completa» y «Copiar la pantalla».
- **El análisis de seguridad de las pruebas vuelve a pasar** (#655). El mensaje de una prueba
  omitida de las capturas ya no se toma por el uso de una ruta temporal.
- **Los iconos oscuros se distinguen en el menú Inicio.** Los iconos casi negros (Inkscape y OBS
  Studio) llevan detrás un fondo sutil del tema, en las filas y en las teselas, así se ven sobre un
  panel oscuro sin alterar el logotipo. Los demás iconos no lo llevan, para no perder contraste. La
  comprobación de licencias de `shell/icons/CREDITS` ya solo lee rutas locales, no la URL de CC BY (#667).
- **Créditos e iconos de Instalar corregidos.** `scripts/bundle-icons.py` ya no sustituye por descargas
  web los iconos tomados de paquetes de Fedora ni `chromium.png` salvo que se nombren, ni siquiera con
  `--force`. Los dibujos de navegadores y desarrollo pasan a formas macizas, legibles en pequeño. El
  logotipo de Neovim queda acreditado a Jason Long bajo CC BY 3.0 (#667).
- **Instalar y Eliminar muestran iconos locales.** Las categorías usan dibujos propios y Chromium, su
  icono empaquetado. Abrir un programa de Windows, quitar ese lanzador y quitar Wine muestran el icono
  de Wine empaquetado, no el genérico de ejecutable. Las aplicaciones que aún no tienen fichero
  conservan su símbolo y quedan anotadas en `shell/icons/web/PENDIENTES.tsv`, con el motivo en las que no
  están en los repositorios oficiales de Fedora. El icono de Wine figura con su licencia en
  `shell/icons/CREDITS` (#667).
- **Iconos propios de las aplicaciones en Instalar.** Audacity, Blender, Firefox, GIMP, Inkscape,
  Kdenlive, Krita, Neovim, OBS Studio y Wireshark muestran el icono de su paquete oficial de
  Fedora, con su procedencia y licencia en `shell/icons/CREDITS`; se añaden los textos LGPL-2.1 y
  GPL-3.0. Python conserva su símbolo y queda anotado en `shell/icons/web/PENDIENTES.tsv`: los
  paquetes oficiales de Fedora no traen su marca (#667).

## v0.1.142

- **Correcciones de una auditoría en los scripts de sesión, apariencia y atajos** (#694). La
  configuración de Sway incluye bien las rutas con espacios y rechaza, con un aviso, las que no se pueden
  escribir en ella; las que llevan `:`, `#` o `~` sí se admiten, también en la regla de opacidad de
  Thunar. La nota de un tema de iconos provisional
  se borra cuando ese nombre ya no está, y así se respeta si se elige después. Los atajos nuevos solo se
  escriben dentro del bloque de swayshell, los colores solo se
  envían a la sesión cuando vienen del archivo que Sway lee y un perfil que falla no detiene la revisión de
  los demás. El bloque de `gtk.css` se reconoce también con finales de línea CRLF, y GTK 3, GTK 4 y
  `gsettings` cambian el tema de iconos a la vez o ninguno. Las capturas solo usan carpetas XDG absolutas
  y propias.
- **VPN: la causa de una importación fallida** (#688). Si NetworkManager deja de estar disponible o falta
  `nmcli` durante la importación y tampoco se puede leer la lista de perfiles, el aviso conserva esa causa
  en lugar de decir solo que no se pudo importar.
- **Cortafuegos: límite de conjuntos y servicios** (#688). En una zona con destino `ACCEPT`, no se leen las
  entradas de un conjunto (`ipset`) ni los puertos de un servicio: una regla que acepta limitada por
  ellos cuenta como limitada, aunque abarquen mucho. La documentación lo recoge.
- **Cortafuegos: direcciones que suman todo** (#688). Una zona con destino `ACCEPT` cuyas reglas que
  aceptan por dirección cubren en conjunto todo IPv4 o todo IPv6 se trata como abierta. Esas
  direcciones se suman también a las de las reglas con puerto: si juntas son todas, los puertos de
  estas cuentan como abiertos a cualquiera. La documentación recoge la regla, también para los puertos
  de las que aceptan con puerto, y sus citas de líneas del código están al día.
- **VPN: avisos y lectores de pantalla** (#688). El panel anuncia sus avisos a los lectores de pantalla.
- **Cortafuegos: rangos de puertos amplios** (#688). Una zona con destino `ACCEPT` cuyas reglas que
  aceptan, limitadas solo por puerto, abren en conjunto más de 1024 puertos se trata como abierta. El
  mismo número en TCP y en UDP cuenta dos veces.
- **VPN: importaciones fallidas** (#688). Solo se desconecta el perfil WireGuard nuevo que lleva el nombre
  del archivo importado, no los que otros programas creen a la vez; si hay varios y no se pueden
  distinguir, no se toca ninguno y se avisa.
- **Cortafuegos: zonas que aceptan todo, mejor reconocidas** (#688). Una zona con destino `ACCEPT` solo
  se considera filtrante si sus reglas enriquecidas se entienden por completo y cierran de verdad el
  resto del tráfico; ante cualquier duda se trata como abierta. Una regla que acepta solo cuenta como
  limitada si el valor de sus condiciones deja tráfico fuera.
- **Cortafuegos: la contraseña se pide al confirmar** (#688). La vista previa ya no lee la configuración
  de ninguna zona, y la comprobación previa a un cambio da tiempo para escribir la contraseña.
- **Cortafuegos `ufw`** (#688). No se ofrece quitar una regla cuando eso podría borrar también otra que
  no se puede quitar.
- **VPN** (#688). Si importar una configuración falla o agota su plazo, se intenta desconectar el perfil
  que haya quedado y quitarle la conexión automática; si el auxiliar se cierra a mitad, se corta también
  la orden en curso. La importación funciona además desde archivos que no admiten la copia directa.
- **VPN: avisos al importar** (#688). Si no se puede desconectar el perfil que haya quedado, se avisa de
  ello, junto con el aviso de que no se pudo guardar tu elección cuando también ocurre: tanto si la
  importación falla o el archivo se acorta mientras se lee como si termina bien. Si ha fallado o el
  archivo se ha acortado, esos avisos van además precedidos del de que no se pudo importar. Si tras un
  fallo no se puede leer la lista de perfiles, también se avisa.
- **Respaldo `gdbus`** (#688). Se leen más tipos de valores en las respuestas de `firewalld`.
- **Avisos de ruff** (#688). Se corrigen los tres avisos del código y las pruebas de la VPN, sin cambiar
  su comportamiento.
- **Interrumpir una actualización ya no mata la orden en curso** (#677). Si al actualizar llega la orden de
  terminar, se cierra la terminal o se pulsa Ctrl+C mientras se une la versión nueva, se aplica, se
  registran los programas de Windows o se reinicia, primero acaba ese paso y después se restaura la
  versión anterior; una segunda pulsación tampoco corta la restauración. Antes la orden en curso podía
  morir a medias y dejar archivos de las dos versiones mezclados o `.git/index.lock`, que impedía la
  restauración. Tras Ctrl+C se avisa de que se está terminando ese paso.
- **Interrumpir justo al apartar una copia con cambios ya dice dónde ha quedado** (#677). Al actualizar
  una copia publicada que se había modificado, la interrupción espera a que se muestre la ruta de la copia
  guardada.
- **Las ediciones a mano de `config.json` y de los temas se aplican al arrancar** (#677). `apply
  --if-missing` reconstruye los ajustes si esos archivos son posteriores a los publicados. Si la edición
  no se puede validar, avisa y conserva los anteriores, salvo que haya módulos externos (en la carpeta
  de módulos, activados o no, o publicados): entonces no se reutiliza lo publicado y, si la edición
  no se puede validar, arranca en modo seguro.
- **El instalador y el desinstalador comprueban dos carpetas más antes de escribir o borrar** (#677).
  `~/.local/state/swayshell`, donde se anota la instalación terminada aunque `XDG_STATE_HOME` sea otra, y
  la de la extensión de Nautilus: si un enlace las saca de la carpeta personal, se detienen sin cambiar
  nada.
- **La carpeta de módulos queda de solo lectura para el shell desde el primer arranque** (#677). Si no existía,
  el aislamiento de `swayshell.service` la omitía; ahora se crea antes de aplicarlo.
- **Borrar la carpeta de módulos no cuesta el resto de los ajustes** (#677). En el siguiente arranque en el que
  haya que reconstruir la configuración, se dejan fuera los módulos que `config.json` nombra y ya no
  están, también los que solo figuran en `bar.overflow`, y lo demás se conserva; en `config.json` siguen
  nombrados. Mientras sea así, cualquier cambio de ajustes se rechaza señalándolos como desconocidos; se
  resuelve con un solo `swayshellctl disable <id>` de cualquiera de ellos, que quita todos los ausentes.
- **La retirada de módulos antiguos se guarda aunque falten otros** (#677). Si `config.json` nombraba a la
  vez módulos retirados y módulos que ya no están, la retirada no se guardaba y se repetía en cada
  arranque.
- **Cerrar la terminal no hace fallar la restauración** (#677). Si la terminal de una actualización ya está
  cerrada, lo que se escriba al restaurar la versión anterior, también al aplicar y reiniciar, se descarta
  en lugar de hacer fallar la orden.
- **Tampoco si se cierra mientras se restaura** (#677). Los avisos de dónde quedan las copias guardadas y el
  error de las unidades ya no cortan una restauración en curso.
- **Una edición a mano anterior a una restauración se sigue aplicando al arrancar** (#677). Restaurar
  reescribía los ajustes publicados con fecha nueva; ahora conserva la que tenían.
- **El agente de autenticación ya no ejecuta código a través del enlace `app`** (#677). El agente corre sin
  aislamiento y el shell podía sustituir ese enlace; ahora localiza el repositorio por
  `~/.local/bin/swayshellctl`.

## v0.1.141

- **Instalador: avisos de Bluetooth** (#557). Con un adaptador PCIe o UART que sigue sin controlador tras
  instalar su firmware, avisa de que hay que reiniciar. Si el adaptador está bloqueado por rfkill, lo dice e
  indica cómo desbloquearlo; no lo desbloquea.
- **Escritorio, correcciones de una auditoría.** Al guardar las pantallas se conservan las
  desconectadas con sincronización adaptativa. El bloqueo por inactividad se vuelve a lanzar si el
  archivo ya está al día pero no está en marcha, no espera sin límite a otro escritor y solo detiene
  sus propios procesos. Un enlace roto en `~/.sway/config` ya no tapa la configuración que carga Sway, y
  los `include` con variables compuestas o con guion, o a través de carpetas enlazadas, se leen bien.
  El monitor de recursos borra su perfil temporal al cerrar la ventana. El tema de la terminal y la
  carpeta de las tareas largas validan lo que reciben, y la información del sistema tolera datos
  dañados.
- **Enlace roto en `~/.sway/config` al instalar y desinstalar** (#695). El instalador ya no lo toma
  por la configuración de Sway: usa la de `~/.config/sway/config` y deja el enlace como está. Las
  pruebas de fondos ya no dependen del `swayidle` del equipo.

## v0.1.140

- **El doble clic en un `.exe` de un disco NTFS lo abre con Proton** (#669). El gestor de archivos intentaba
  ejecutarlo como programa de Linux, porque en esos discos todos los archivos tienen permiso de
  ejecución. Ahora los `.exe` tienen un tipo de archivo propio del usuario; el montaje no cambia, así que
  los juegos nativos y las bibliotecas de Steam del disco siguen igual. Las DLL y los controladores
  con la cabecera en un múltiplo de 4 entre los bytes 64 y 1024 conservan el tipo del sistema. Límite:
  cualquier otro archivo cuyo nombre no dé un tipo, que empiece por `MZ` y tenga un byte nulo en sus
  primeros bytes recibe también el tipo nuevo, aunque no sea de Windows; así, un programa
  APE/Cosmopolitan sin extensión deja de ejecutarse con doble clic (Proton lo rechaza con un aviso).
  Se aplica solo al actualizar,
  también a los discos ya configurados, salvo que otra aplicación sea la predeterminada para `.exe`.
  Las demás aplicaciones de programas de Windows dejan de sugerirse solas en «Abrir con» para los `.exe`.
  Los `.msi` de tipo `application/vnd.ms-msi` se abren también con Proton.
  Al quitar la asociación o desinstalar se borra entera la línea del tipo propio, en todas las listas
  (`mimeapps.list` y `<escritorio>-mimeapps.list`), para que al reinstalar valga la aplicación de
  `.exe` que tengas entonces.
  Si después vuelves a una versión anterior, quedan archivos que ella no reconoce: cómo quitarlos está en
  [Actualizaciones](docs/ACTUALIZACIONES.md#volver-a-una-versión-sin-el-tipo-propio-de-exe).
- **Quitar la asociación de los `.exe` ya no se queda a medias por una lista que no se puede editar** (#669).
  Si una lista secundaria de aplicaciones predeterminadas es un enlace o no se puede leer, se retiran
  igualmente el tipo propio, el lanzador y las líneas de las demás listas; el error se avisa al final.
- **El menú Inicio y los paneles ya no tienen botón ×** (#684). Los paneles que se abren desde la
  barra se cierran con Escape o al pulsar fuera, así que pierden la franja superior que ocupaba el
  botón. Solo lo conservan las ventanas, como el catálogo de paquetes o el gestor de módulos.

## v0.1.139

- **Las pruebas del instalador ya no tocan el equipo** (#644). Con el ayudante de permisos de
  dispositivos instalado, la prueba de desinstalación llamaba al `sudo` real para quitarlo. Ahora esas
  pruebas usan un `sudo` y un `pkexec` falsos que fallan y buscan el ayudante, su acción de Polkit y sus
  reglas udev en una carpeta temporal. El instalador no cambia.
- **Firmas en el bootstrap.** `--allow-unsigned` vuelve a permitir omitir una firma publicada cuando el
  verificador está instalado pero no hay clave de confianza. Si un release publica `.minisig` y `.asc`,
  basta con poder verificar una; antes la otra detenía la instalación. Una firma que sí se comprueba y
  falla sigue deteniéndola.
- **Permisos de dispositivos (udev), correcciones de una auditoría.** La acción de Polkit se instala antes
  que el ayudante; si el ayudante nuevo falla después de sustituir al anterior se retira, y si falla antes
  se conserva el anterior. `restorecon` solo se ejecuta donde hay SELinux. Un `instalar-permisos.sh` o un
  `.rules` con líneas enormes ya no bloquea la revisión: se rechazan las de más de 4096 caracteres. Al
  preparar un módulo sin terminal, `pkexec` va en una unidad de usuario que se detiene si se agota el tiempo
  o se interrumpe (también con SIGTERM o SIGHUP); desde una terminal se ejecuta directamente, para que pueda
  pedir la clave ahí; si ya corre como root no se puede cortar y se espera a que acabe. Un dispositivo USB
  sin ninguna interfaz se rechaza, sea cual sea su clase.
- **Un clic en un icono con varias ventanas muestra sus miniaturas** (barra de tareas y Dock), en lugar
  de activar una o ir rotando entre ellas. El panel queda abierto hasta elegir una ventana, pulsar Esc,
  hacer clic fuera o volver a pulsar el icono; también se cierra si cambia el número de iconos (p. ej. al
  abrirse otra aplicación). Con el teclado, flechas o Tab e Intro o Espacio. Una ventana que no está a la
  vista enseña su última imagen guardada y, si aún no se ha visto, su icono y su título; con el panel abierto
  no se toman imágenes para guardar, y la tarjeta de una ventana que se abra entonces no se captura hasta la
  próxima apertura. Con una ventana o ninguna, el clic hace lo de antes. El color de acento marca solo la
  ventana que abrirá Intro; la que está bajo el puntero se distingue con un realce neutro.
- **Las miniaturas quedan centradas sobre su icono** (al pasar el ratón y al hacer clic; debajo, con la
  barra arriba), sean cuantas sean las ventanas: el panel crece igual a ambos lados y solo se desplaza
  para no salirse de la pantalla. Al cerrar una ventana con ✕ desde el panel abierto con un clic, este
  no encoge ni se mueve, y si las miniaturas no caben aparece una barra de desplazamiento.
- **Pantallas, panel compacto.** Una sola vista: primero los monitores y, del elegido, las filas
  Resolución, Frecuencia, Escala y Orientación, con la lista solo al pulsar la fila. Se marcan como
  recomendadas la resolución preferida del monitor y la frecuencia más alta de la resolución en uso, y
  el lector de pantalla también lo dice. Identificar y Escenas quedan al final.
- **Los iconos con varias ventanas se distinguen de un vistazo.** En la barra y en el dock, junto al icono
  asoma por un lado el canto de una tarjeta (dos ventanas) o de dos, cada una más corta que la anterior (tres
  o más). En la aplicación activa toman el color de acento o, si su botón va relleno, la tinta de contraste;
  si el acento no se distingue del fondo, toman el color del texto, tanto en reposo como con el puntero o el
  foco del teclado, y con estos dos se ven del todo opacos. El icono no se mueve ni cambia de tamaño: es el
  mismo que con una sola ventana. En los botones estrechos los cantos son más finos (de un píxel) y, si a un lado solo cabe uno,
  con tres ventanas o más el segundo asoma por el otro lado.
  Con la ampliación del dock se ven siempre los que corresponden, aunque pisen un poco el borde del icono.
- **Más aire en la barra de tareas.** Para que los cantos de los iconos agrupados no queden pegados al icono,
  cada botón de la barra de tareas es más ancho, también en Crystal y retro-terminal (4 px con el tamaño de
  texto normal).
- **Módulos externos: solo se instala y autoriza lo que se mostró.** Si la carpeta cambiaba mientras se
  contestaba la confirmación, ahora no se instala nada. `module update` conserva sin preguntar la
  autorización de un módulo que cambia solo si el registro del instalador dice que es oficial; el
  `.source.json` de la carpeta ya no basta. **Puede que haya que autorizarlo de nuevo:** un módulo oficial
  sin ese registro pierde la autorización en su próxima actualización con cambios. La clonación no aplica
  atributos, hooks ni cambios de fin de línea de la máquina, y el límite de 100 paquetes vale también para
  los opcionales.
- **Un módulo externo quitado o revocado no vuelve.** Al arrancar se comprueba de nuevo aunque su carpeta ya
  no exista, y `update --rollback` vuelve a publicar la configuración actual antes de reiniciar.
- **Retirar un módulo cuya parada falla ya no la pierde.** Se guarda la copia necesaria para volver a
  intentar `module setup <id> --remove`, y se borra cuando la parada termina bien.
- **Carpeta borrada a mano, enlaces y bloqueo.** `disable <id>` y `module remove <id>` funcionan aunque la
  carpeta del módulo ya no esté; si faltan otras, también se quitan de la configuración y se dice cuáles.
  No se escribe en archivos de estado a través de un enlace simbólico, el punto de vuelta atrás tiene que
  ser un archivo regular, una actualización no empieza si `resolved.json` o `last-working.json` es un
  enlace (en una instalación sin Git, antes de tocar la copia) y el bloqueo de pantalla solo atiende a un
  proceso del mismo usuario.
- **Botón × para cerrar en todos los paneles.** Los paneles de la barra, el menú Inicio, la vista de
  tareas y los paneles de módulos externos tienen arriba a la derecha el mismo botón en todos los temas,
  con nombre accesible y foco por teclado; cierra como Escape o el clic fuera. Las ventanas que ya tenían
  su × usan ahora ese mismo componente, con el mismo tamaño. Los paneles ganan una franja superior para
  que el botón no tape su contenido; Inicio, Ajustes y Acerca de lo ponen en su fila de cabecera y no
  ganan altura.
- **CI: un PR con correos o datos de sesión de un asistente de IA ya no pasa.** El nuevo control
  `privacy` revisa los archivos versionados, los mensajes, autores y confirmantes de los commits del
  PR (solo direcciones noreply de GitHub) y su título y cuerpo. El registro dice dónde está el
  hallazgo, sin mostrar el valor.

## v0.1.138

- **CI: las pruebas unitarias se reparten en 8 shards en vez de 4.** Con 4 tardaban 12,7, 16,8, 19,6 y
  22,3 min. `test_display` se reparte ahora prueba a prueba, como `test_install`, porque él solo casi
  llenaría un shard. Corren las mismas pruebas, cada una una sola vez, y el check `unit` sigue fallando si
  algún shard falla o se cancela.
- **La barra recupera las áreas de trabajo al volver la pantalla.** Si el escritorio arrancaba con el
  monitor apagado o desconectado, al volver se veían del 1 al 5 sin marcar la actual ni las ocupadas, y
  faltaban las demás. Ahora se vuelven a leer solas, y la barra marca el área que muestra cada pantalla
  con lo que dice Sway, sin consultar los datos que el escritorio conservaba de una pantalla desconectada.
  Eso quita un motivo de cierre inesperado al desconectar una pantalla; no los evita todos. Al renombrar
  un área, la barra también vuelve a leer la lista y muestra el nombre nuevo sin perder la marca.
- **Reloj de 24 h o de 12 h.** **Inicio → Actualizar → Zona horaria** tiene
  arriba el selector «24 h / 12 h». El cambio se ve al momento en la barra y en el historial de
  notificaciones, se usa en la información del equipo la próxima vez que se abre y se conserva
  al reiniciar. Sigue en 24 h mientras no se toque.
- **Instalar y desinstalar en la ventana de progreso.** Paquetes del catálogo, componentes, herramientas,
  AI, juegos, mensajería, LocalSend, Bitwarden, RustDesk, mise, controladores Mesa (Fedora), compatibilidad
  con `.exe` y la desinstalación de la máquina virtual de Windows usan la misma ventana que actualizar: una
  pregunta con **Sí** y **No**, barra de progreso y la salida técnica en **Detalles**. La clave se pide con
  Polkit y, al desinstalar paquetes, la pregunta muestra lo que se quitará con ellos. Lo que se va a
  desinstalar (paquetes, Flatpak y aplicaciones web) se marca en la ventana de paquetes; ahí se escriben
  también el nombre y la URL de una aplicación web, y el `.exe` o `.msi` se elige en un selector. Siguen en
  la terminal instalar desde AUR (su receta se revisa a mano; quitar paquetes de AUR va en la ventana),
  `yay` y quitar juegos o mensajería sin haber elegido cuál.
- **Poner o quitar etiquetas en un PR ya no reinicia el CI.** `unit.yml`, `security.yml`, `codeql.yml` y
  `osv.yml` dejan de reaccionar a `labeled` y `unlabeled`, que cancelaban las pruebas en curso y podían dejar
  `unit` en rojo. `patch` sigue sin omitir ninguna comprobación.
- **Iconos con varias ventanas apilados.** En la barra de tareas y en el dock, cuando un icono agrupa dos o
  más ventanas asoman detrás los bordes de una tarjeta (dos ventanas) o de dos (tres o más), con los colores y
  las esquinas del tema. Con una sola ventana no aparece, no mueve ni agranda el icono y se distingue de la
  marca de ventana abierta o enfocada. El nombre accesible del icono dice cuántas ventanas tiene.
- **Miniaturas de ventanas que no están a la vista.** El aviso de la barra de tareas y del dock solo podía
  recortar miniaturas de lo que se ve en pantalla. Ahora guarda en memoria, nunca en disco, la última imagen de
  cada ventana mientras estaba a la vista y la enseña si está en otro espacio de trabajo, en el scratchpad o
  tapada por una flotante. La toma tras un cambio de foco o de disposición, sin sondeos y sin cambiar de área
  ni de foco; guarda como mucho 24 imágenes de hasta 480×360 y olvida las de las ventanas cerradas. La imagen
  no se actualiza mientras la ventana está oculta, y lleva un pequeño reloj en la esquina y una descripción
  accesible. Una ventana que aún no se ha visto muestra su icono y su título, sin el texto «No está a la
  vista». No se toma ninguna imagen con la sesión bloqueada (tampoco con swaylock de la propia cuenta, y lo
  pendiente se toma cuando termina) ni con un aviso o el menú de un icono abiertos. Otros avisos, paneles o
  el dock que estén sobre la ventana al tomar la imagen pueden salir en ella, y en una pantalla girada no
  hay miniaturas. Se pueden desactivar con `"bar": {"thumbnails": false}`.
- **La máquina Windows vuelve a resolver nombres.** Una imagen descargada con una máscara de
  permisos restrictiva (077) queda con la raíz del contenedor en 0500 y el servidor de nombres no puede entrar
  en ella: hay red, pero no se abre ninguna dirección. La descarga y la creación usan ahora la máscara 022. En una
  máquina creada antes, swayshell corrige la raíz del contenedor y hace releer el servidor de nombres
  cada vez que la instala, la abre, la repara o le cambia los recursos, también si ya estaba encendida;
  la corrección no necesita volver a descargar la imagen ni toca el disco de Windows.
- **Teclado, en su propio módulo.** La distribución de teclado y el botón para cambiarla salen del panel de
  pantallas a un módulo nuevo, **Teclado** (`keyboard`), con su icono y su panel. Viene desactivado: quien
  lo quiera lo activa con `swayshellctl enable keyboard` o desde la lista de módulos. El módulo `display`
  pasa a llamarse **Pantallas**; lo demás de su panel no cambia.
- **Botón combinado de la barra: un solo clic.** Cada icono (red, Bluetooth, volumen, pantalla y
  batería) abre directamente lo suyo; si su módulo está apagado, el panel de ajustes rápidos se abre
  desplazado hasta esa parte o, si está oculta (como la lista de Bluetooth con el adaptador apagado),
  hasta su interruptor.
- **Las aplicaciones web ya no aparecen como el navegador en la barra de tareas y el dock** cuando este
  se ejecuta con XWayland: tienen su propio icono, nombre, agrupación y anclado. Sirve para los accesos
  ya creados desde v0.1.121; los anteriores hay que eliminarlos y volver a crearlos.
- **Navegadores en el menú de inicio.** **Instalar → Navegadores** ofrece Firefox y Chromium (repositorios
  oficiales), LibreWolf y Vivaldi (repositorios oficiales en Arch, Flathub en Fedora) y Brave, Zen, Chrome
  y Edge (Flathub). Chrome, Edge y, en Fedora, Vivaldi no están verificados en Flathub y se avisa antes de
  instalarlos; Edge solo aparece en x86_64. **Eliminar → Navegadores** quita los que instaló swayshell.
- **Ciberseguridad en el menú de inicio.** **Instalar → Ciberseguridad** ofrece Nmap, Wireshark, Hydra,
  Medusa, John the Ripper y arp-scan, solo desde los repositorios oficiales. No instala nada por sí mismo:
  cada herramienta se instala al elegirla y confirmarlo, con el aviso de usarla solo en redes y equipos
  propios o autorizados. **Eliminar → Ciberseguridad** quita las que instaló swayshell.
- **Icono de las aplicaciones web de la red local.** Un acceso a un equipo de tu red (una IP privada o un
  nombre `.local` o `.lan`, como un NAS) ya guarda su icono, también con certificado autofirmado y cuando la
  portada redirige a otra ruta del mismo servidor. Esa excepción vale solo para el nombre y el puerto que
  escribes; los sitios públicos se comprueban como antes. Si el acceso quedó con el icono genérico, créalo
  otra vez con la misma URL.

## v0.1.137

- **Nautilus, explorador elegible junto a Thunar** (solo Fedora). Se instala y se elige en
  **Inicio → Predeterminadas → Archivos**; Thunar sigue por defecto y ambos conviven. **Este equipo** y
  **Super+E** abren el elegido, con «Abrir terminal aquí» en Nautilus, y el tema, el color de carpetas y
  el tamaño de texto se aplican también a él.
- **Este equipo aplica los ajustes de Thunar, una sola vez** (vista de iconos, barra de menú oculta, ruta
  y buscador compactos): abría Thunar directamente y esos ajustes no se llegaban a aplicar. Al aplicarlos
  **se sustituye lo que ya tuvieras configurado** en la vista predeterminada, el panel lateral, la barra
  de herramientas y la barra de menú de Thunar. Lo que cambies después se conserva.
- **Programas que no abrían («Missing X server or DISPLAY»).** La sesión define e importa
  `XDG_SESSION_TYPE=wayland` para todo lo que lanza (servicio de la barra, menú Inicio, portales y
  arranque desde la consola): sin ella, los programas Electron elegían X11. Las instalaciones
  existentes la reciben al actualizar; cierra y abre la sesión. Al instalar desde una sesión de Sway
  se lanza además el script de `sway-systemd`, para que `sway-session.target` y los portales no queden
  inactivos hasta el siguiente inicio.
- **Las ventanas de progreso y de la clave siguen el tema.** Con un tema de paneles redondeados, la ventana de
  progreso dibuja su propio marco, con las esquinas, el borde, el fondo sólido o de cristal, los colores y la
  tipografía del tema, sin el borde ni la barra de título de Sway. En el tema retro sigue cuadrada, como antes.
  El aviso que pide la clave de administrador toma también el tema y el idioma elegidos. Las dos ventanas
  siguen además los cambios de tema mientras están abiertas. Con la pregunta y los detalles a la vista, los
  cuadros de texto se ajustan al alto de la ventana para que solo ellos se desplacen.
- **Instalar un módulo instala también los programas que necesita.** Antes la ventana de módulos decía
  «Instalado y activado» y un módulo al que le faltaba un paquete quedaba oculto sin avisar. Ahora la
  confirmación dice qué programas se instalarán (al instalar, activar o autorizar), tras el «Sí» se
  instalan desde los repositorios oficiales con la ventana de progreso y la petición de contraseña del
  sistema, y el módulo aparece solo. Si se cancela o falla, queda como «Faltan paquetes», dice cuáles y
  ofrece «Reintentar»; Ajustes también los nombra. `swayshellctl module update` en terminal no los
  instala: se hace después desde la ventana de módulos. Si algún paquete no se puede instalar (del
  kernel, o que no está en los repositorios oficiales), no se instala ninguno y la ventana de progreso lo
  nombra. `packages.required` admite como máximo 100 nombres, y las listas largas se desplazan sin sacar
  «Sí/No» de la vista.

## v0.1.136

- **Ajustes rápidos: mosaicos del mismo ancho.** El último mosaico de una fila incompleta, como
  **Pantallas**, ya no se estira: mide lo mismo que los demás. El alto y la flecha centrada no cambian.
- **Aviso de miniaturas rediseñado.** En la barra de tareas y en el dock, cada ventana es una tarjeta con
  una cabecera (icono, título de hasta dos líneas y botón ✕) sobre su imagen en su proporción real,
  centrada en la tarjeta; la señalada se realza con el color de acento. El botón ✕ cierra esa ventana sin
  enfocarla: mientras siga abierto, el aviso no encoge, las imágenes mantienen su alto y las demás conservan
  su imagen (una tarjeta que entre entonces muestra el icono hasta que el aviso vuelva a abrirse), y al cerrar
  la última tarjeta el aviso se oculta. El aviso ya no repite el nombre y los
  títulos ni muestra textos de ayuda sobre los clics, se ajusta a la pantalla y aparece con un fundido
  breve, que se desactiva con `panels.animation`.

## v0.1.135

- **Pantallas: flecha y botón Atrás.** La flecha de la ficha **Pantallas** queda centrada a la derecha, sin
  cambiar el tamaño de la ficha, y el botón Atrás del ratón vuelve a Ajustes rápidos desde los paneles sin
  botón propio en la barra, como Pantallas, Red o Batería, también sobre sus controles.

## v0.1.134

- **Las miniaturas se pueden pinchar.** En la barra de tareas y en el dock, el aviso de un icono ya no
  se cierra al llevar el puntero hasta él, y un clic en una miniatura enfoca su ventana, también si
  está en otro espacio de trabajo o en el scratchpad. El dock con ocultación automática no se esconde
  mientras tanto. Siguen siempre activas, sin ajuste: solo se captura al abrirse el aviso. Las ventanas
  que no están a la vista muestran su icono, su título y «No está a la vista».

## v0.1.133

- **Las tareas largas del menú se siguen en una ventana de progreso,** con una barra, una frase que dice
  qué pasa y los detalles técnicos ocultos hasta pedirlos. Las rutas y órdenes largas se muestran enteras,
  y lo que aun así se corte lleva «…». Interrumpir `swayshellctl update` o cerrar su terminal mientras se
  busca una actualización ya no deja carpetas temporales.

## v0.1.132

- **El menú del clic derecho ya no se cierra solo.** En el dock y en la barra de tareas se cerraba en
  cuanto cualquier ventana cambiaba de título. Se sigue cerrando al abrirse o cerrarse una entrada de
  la lista, al abrirse o cerrarse una ventana de su grupo o al cambiar de sitio su icono.
- **Miniaturas de grupos grandes.** Un grupo con más de cinco ventanas se quedaba sin miniaturas si las
  que estaban a la vista no eran de las cinco primeras. Ahora van delante.
- **Clic mientras cambia la lista.** En el dock y en la barra de tareas, si la entrada bajo el puntero
  cambia entre pulsar y soltar, el clic (izquierdo, central o derecho) se ignora.
- **El aviso de un icono pulsado no reaparece.** En el dock y en la barra de tareas volvía a salir si,
  con el puntero aún encima, se abría o cerraba otra entrada de la lista.
- **Las miniaturas no se rehacen al cambiar un título.** Con el aviso abierto, un título nuevo volvía a
  capturar todas las ventanas, y el propio aviso podía salir dentro. Ahora cada miniatura sigue a su
  ventana y solo cambia el texto.
- **Las pruebas del instalador aguantan un runner cargado.** Tienen más margen de tiempo.

## v0.1.131

- **Eliminar un módulo vuelve a funcionar.** El menú respondía «módulo desconocido» al eliminar un
  módulo que estaba en la barra. Ahora **Eliminar → Módulos** muestra los módulos en el propio menú y
  pregunta **Sí** o **No** en una ventana, sin terminal. Los módulos instalados, también los externos y
  los que tienen el manifiesto dañado, se borran (ya no se archivan); los integrados se desactivan. Si
  falla, o no se puede abrir la ventana, se avisa con una notificación.
  `swayshellctl module remove --window` hace lo mismo.
- **Ordenar los iconos sin arrastrar.** El menú del clic derecho de la barra de tareas y del dock añade
  «Mover antes» y «Mover después», que mueven el icono un puesto. Se desactivan en el extremo de la lista
  y con `bar.dragReorder` desactivado.
- **El touchpad desplaza la lista de iconos que no cabe.** En la barra de tareas y en el dock valía solo la
  rueda del ratón; ahora también los desplazamientos finos y horizontales del touchpad.
- **Con pantalla táctil el dedo desplaza la lista de iconos.** Arrastrar un icono con el dedo no lo
  reordena: eso se hace con el ratón, con el touchpad o con «Mover antes» y «Mover después».
- **El menú del clic derecho de la barra de tareas y del dock pide el teclado.** La barra y el dock lo
  solicitan solo mientras el menú está abierto, para manejarlo con las flechas, `Intro` y `Escape`.
- **La documentación de módulos explica cómo ordenar los iconos.** «Reordenar con el ratón» describe el
  arrastre en la barra de tareas y en el dock, incluido que `Escape` no lo cancela y que el módulo `tasks`
  ya no se arrastra desde los iconos, y aclara que los anclados van primero mientras no se reordenen.
- **Los iconos de la barra de tareas y del dock se pueden ordenar arrastrándolos.** Valen los anclados y
  los que no lo están, en barras horizontales y verticales. El icono solo se mueve dentro de la parte
  visible de su lista: soltarlo fuera lo deja en el extremo más cercano, y arrastrarlo no mueve el módulo
  entero. El orden de los anclados se guarda con los anclados (también cambia en Inicio); el de los demás
  dura mientras sigan abiertos. Con `bar.dragReorder` desactivado no se mueven. Si los iconos ocupan todo
  el módulo, este ya no se arrastra desde ellos, y la lista que no cabe se desplaza con la rueda.

## v0.1.130

- **La configuración de un módulo con dispositivo USB se hace con un solo clic.** Para los módulos con
  receta incluida (por ahora, la pantalla LCD Thermalright), al instalarlo o activarlo desde el gestor de
  módulos la configuración se completa sola: instala los paquetes de Fedora y el permiso del dispositivo
  con una sola contraseña y activa su servicio con tu usuario. Lo que se instalará se ve antes, en la
  ficha del módulo y en la ventana Sí/No. Si no arrancó o falló, quedan «Configurar» o «Reintentar».
  También `swayshellctl module setup ID`.
  Al desactivar, quitar, reinstalar o actualizar el módulo, su servicio se detiene, aunque sus archivos se
  hayan modificado; si la eliminación, la reinstalación o la actualización falla o se interrumpe con
  Ctrl+C (también mientras se detiene el servicio), se vuelve a activar, salvo que sus archivos se hayan
  modificado. `scripts/install.sh --uninstall` también lo detiene. Una parada interrumpida deja la configuración como pendiente. Con el dispositivo
  desconectado y sin su permiso no se pide la contraseña ni se instala nada; solo se instalan los paquetes
  que falten si el permiso ya está puesto.
- **Desactivar un módulo configurado avisa si su servicio no se detuvo.** El aviso sale en color de
  advertencia y la desactivación se lanza cuando ha terminado la orden de parada.
- El gestor de módulos solo pide conectar el dispositivo cuando falta su permiso; si ya está puesto,
  la configuración sigue sin él.
- Si tu usuario no puede leer la regla del dispositivo, una configuración ya terminada no queda pendiente
  para siempre.
- La documentación de módulos externos e instalación describe `module setup`, la configuración de un solo
  clic y que el ayudante de administrador también instala paquetes de Fedora.
- La instalación de paquetes de un módulo ya no excluye `kernel-headers`, que el compilador necesita; el
  núcleo sigue excluido.
- `swayshellctl module setup ID` no arranca el servicio de un módulo desactivado; si se desactiva mientras
  se configura, no lo activa o lo vuelve a detener.
- El mensaje de paquetes no instalados por falta de Fedora o de su clave nombra la clave de firma; ni ese
  ni el de petición rechazada aseguran ya que no se cambió nada.
- Si al desactivar un módulo falla la primera parada de su servicio y el reintento funciona, la ventana ya
  no avisa del fallo.
- **La máquina de Windows ya no usa valores por defecto sobre un disco del que no sabe el tamaño.**
  Instalar, reparar, cambiar memoria o núcleos y quitar deciden igual, a partir de si existe el
  disco y de lo que digan el contenedor y el archivo de estado. «Reparar» y cambiar memoria o
  núcleos no tocan nada si no se sabe. «Instalar» pide que escribas los valores (en la ventana, que
  confirmes el disco) y, si falla, el tamaño sigue constando como desconocido. Si la ventana tiene
  que instalar Podman y entonces aparece un disco así, se detiene sin crear nada; al volver pide la
  confirmación. El disco se anota antes de crearlo.
  Salvo sobre un disco de tamaño desconocido, «Instalar» anota también la memoria y los núcleos
  elegidos antes de crear el contenedor.
  Al cambiar memoria o núcleos, los valores nuevos se anotan antes de crear el contenedor y los
  anteriores solo vuelven si no queda contenedor.
  Sobre un disco ya usado hay una sola regla de tamaño, igual en la ventana y en la terminal: si se
  conoce, no se puede elegir uno menor y siempre se puede dejar como está; si no se conoce, el
  máximo es lo que cabe en el sistema de archivos entero y no el espacio libre de ahora, que el
  propio disco ya ocupa, así que siempre puedes escribir el que tenía. Con un disco ya usado, tener
  menos de 40 GiB libres avisa, pero ya no impide instalar.
  Un estado de v0.1.127 o v0.1.128 sin los recursos, pero con el disco usado o Windows instalado,
  también es de tamaño desconocido si el contenedor no lo dice; alcanza a las máquinas anteriores
  que esas versiones llegaron a abrir. Límite conocido: un estado sin recursos ni esas marcas, como
  `{"version": 1}`, no se distingue del de una versión anterior a ellas y se toma por los valores
  originales (disco de 64 GB), aunque v0.1.127 y v0.1.128 también podían dejarlo tras elegir
  otros.
- **Los colores de acento se distinguen entre sí en todos los temas.** Había parejas que parecían el
  mismo color (naranja, rojo y amarillo; azul y magenta o morado; cian y verde; marrón y otros), y las
  carpetas se pintan con ellos. Se han ajustado los colores con nombre de CrystalShell, Eleven, Cielo y
  Retro Terminal, en oscuro y en claro, para que cualquier pareja quede al menos a 45 de distancia CIELAB
  (dE76), con los mismos mínimos de contraste. El marrón de CrystalShell oscuro pasa a ser un tostado
  claro y, en CrystalShell claro, la barra admite como mucho un 8 % de transparencia (antes, 18 %) para
  seguir siendo legible. Por eso, en CrystalShell claro la barra con cristal automático se ve más opaca:
  pasa del 16 al 8 % de transparencia, el máximo legible. Un color fijo de carpetas elegido antes
  conserva su tono anterior y no aparecerá marcada ninguna opción con nombre: vuelve a elegirlo
  para usar el nuevo. El rojo de CrystalShell oscuro pasa a ser un rojo rosado.
- **La documentación de temas muestra los acentos actuales.** El ejemplo de `docs/TEMAS.md` usa el rosa
  y el morado nuevos de Cielo.

## v0.1.129

- **Icono de las aplicaciones web.** Las páginas grandes (más de 512 KiB, ahora hasta 2 MiB) ya no
  pierden el icono que declaran. Una aplicación creada sin icono lo recupera al crearla otra vez con la
  misma dirección; si sigue sin poder obtenerse o usarse un icono válido, se avisa. Los sitios que redirigen a otra dirección siguen sin icono: no se siguen redirecciones.
- **El menú Inicio se cierra en cuanto se abre una aplicación.** Antes seguía a la vista hasta que
  terminaba el lanzamiento. El lanzamiento y el guardado de recientes ya no dependen del menú: siguen
  aunque se abra otro panel o se vuelva a pedir Inicio, que se abre como siempre. Si la aplicación no se
  puede abrir, lo dice una notificación del escritorio; si no está `notify-send` (`libnotify`), solo
  queda en el diario. Si se pide una aplicación mientras otra
  todavía se está abriendo, el menú ya no lo ignora en silencio: lo dice.

## v0.1.128

- **Autorizar un módulo ya no pide una terminal desde la ventana de módulos.** Una ventana aparte muestra
  el nombre del módulo y el aviso de riesgo, y pregunta Sí o No: solo «Sí» autoriza, el foco empieza en
  «No» y «Sí» se activa al cabo de un segundo. El ID, el origen, el commit, el SHA-256 y lo que el módulo
  declara están tras el botón «Detalles», cerrado en cada petición; las listas de paquetes que no caben
  dicen cuántos faltan y los datos y el SHA-256 salen de la misma copia del módulo. En la terminal se sigue
  escribiendo el ID. La ventana sale en el idioma configurado y con el tema aplicado.
- **Ventana de autorización: todo se puede leer y el origen es completo o lo avisa.** Lo que no cabe tiene
  barra de desplazamiento y se recorre con Re Pág y Av Pág; un origen demasiado largo dice cuántos
  caracteres faltan. Actualizar un módulo ya al día anota su origen si el contenido es idéntico al
  descargado, para que la ventana no muestre la carpeta local. La guía de funciones, la auditoría y la
  arquitectura describen la autorización actual.
- **La barra de tareas enseña miniaturas de las ventanas.** Al pasar el ratón sobre un icono, en la barra
  y en el dock, el aviso muestra de cada ventana (hasta cinco) la parte de la pantalla que ocupa. Sway
  solo permite capturar pantallas enteras, así que no hay miniatura de las ventanas que no están a la
  vista, de las que puede tapar una flotante ni de las de una pantalla girada: en su lugar aparecen el
  icono y «No está a la vista». Se captura un fotograma cada vez que se abre el aviso; se queda en
  memoria y no se escribe en disco. Si una notificación, un panel o el dock tapan
  la ventana en ese momento, pueden salir dentro de la miniatura.
- **La ventana de la máquina de Windows entra en mosaico.** Dos reglas nuevas en el bloque gestionado de
  sway (`floating disable`, para el cliente de FreeRDP de Wayland y para el de XWayland) la sacan de
  flotante al abrirse, para que ocupe su hueco como las demás. Las escriben las instalaciones nuevas y
  las actualizaciones. Puedes hacerla flotante con Super+Mayús+Espacio.
- **Un programa recién instalado muestra su icono sin reiniciar nada.** Inicio, el dock y la barra de
  tareas lo dejaban con el icono genérico, porque el shell no vuelve a leer el tema de iconos después de
  arrancar. Ahora, si el tema no lo da, se usa el archivo que instaló el paquete (`hicolor` o `pixmaps`),
  que se busca cada vez que se relee la lista de aplicaciones.
- **Ajustes rápidos: las redes Wi-Fi y los dispositivos Bluetooth salen ordenados.** El título de la lista
  ya no parece un botón, las dos listas van en su tarjeta (tema crystalshell) como el volumen y el
  micrófono, se ven enteras y solo se desplaza el panel, sin una segunda barra ni filas cortadas. Cuando
  los mosaicos no llenan la última fila, el último se ensancha y no queda un hueco. Al refrescarse las redes,
  los dispositivos o las listas de sonido, el panel ya no salta si te habías desplazado lejos de la fila enfocada.

## v0.1.127

- **El instalador pregunta si quieres las miniaturas de programas .exe.** Ya no se activan solas. Se
  pregunta una vez, en una instalación nueva, también en la ventana del instalador; al aceptar se
  instalan los paquetes que falten (bubblewrap, icoutils y tumbler) y se activan. Sin respuesta no se
  cambia nada; `--yes` las acepta, como los demás opcionales. Actualizar no vuelve a preguntar ni
  reactiva las que hayas retirado, y sin ellas no se piden icoutils ni bubblewrap al actualizar.
- **Las carpetas de Thunar (GTK) siguen el color de acento o un color fijo.** En Apariencia > Tema hay
  «Color de carpetas»: automático (el acento, por defecto), uno de los colores del tema o un `#RRGGBB`
  escrito en el buscador (`bar.folderColor`; también `swayshellctl appearance folderColor`). Antes se usaba
  la variante de Papirus más parecida al acento; ahora se repintan las carpetas azules de Papirus con el
  color exacto en un tema propio de `~/.local/share/icons` que hereda del original, sin descargas y sin
  escribir a través de enlaces. El tema se vuelve a generar si ya no es idéntico al que saldría ahora.
  No se borra ningún tema: antes de regenerar uno, o de retirar los generados antes al aplicar uno
  nuevo, se mueve entero a `~/.local/share/swayshell/icon-themes-backup/` (si no se puede mover, no se
  toca). Si no se puede generar, se usa Papirus sin colorear de forma provisional, anotado en
  `settings.ini` para no confundirlo con un tema elegido por ti. Límites: solo con Papirus (si elegiste
  otro tema de iconos se respeta y entonces no se retira ningún tema generado).
- **Pantallas en el botón de ajustes rápidos (Eleven y CrystalShell).** Con el módulo de pantallas
  activo, su botón suelto se agrupa con red, Bluetooth, volumen y batería: un icono más y un mosaico
  **Pantallas** que abre su panel. Si el botón de ajustes rápidos queda en la bandeja o no cabe, el de
  pantallas vuelve a la barra. En los temas clásicos sigue como estaba.
- **Panel de ajustes rápidos más cómodo.** Nuevo orden, también en los temas clásicos: mosaicos,
  sonido, micrófono, brillo, Wi-Fi, Bluetooth, aplicaciones y accesos. La salida y la entrada se ven
  como una fila con el dispositivo en uso, que despliega las demás y sus puertos. El mosaico Wi-Fi
  muestra el nombre de la red conectada y cada red de la lista anuncia su señal.
- **Las disposiciones Eleven y CrystalShell ya no apagan el módulo de red.** `undo` sigue devolviendo
  su interruptor desde una copia guardada por una versión anterior. Quien ya la tenga aplicada no
  cambia solo: basta una vez `swayshellctl enable network`.
- **Pantallas y teclado viene activado.** En una configuración nueva aparece en la barra desde el primer
  arranque, también con los diseños que la recolocan. Quien ya tiene `config.json` conserva su elección.
- **Panel de pantallas más compacto.** Cada ajuste es una fila con su título a la izquierda; el nombre del
  monitor comparte fila con su botón de encendido, el teclado queda en una sola fila e «Identificar» y
  «Escenas» van lado a lado. Las funciones y el orden del teclado no cambian.
- **Al cerrar la ventana de Windows, la máquina virtual se detiene.** Cerrar la ventana, sea la de
  escritorio remoto (FreeRDP) o la del visor, hace una parada normal del contenedor, con su margen de dos
  minutos para que Windows se apague. No se detiene si falla la conexión o el arranque, si queda otra
  ventana de Windows abierta, si hay otra operación en curso o si Windows todavía se instala: en ese caso
  un aviso lo explica. Se considera instalado cuando su escritorio remoto ha respondido alguna vez.
  Desconectarse o cerrar la sesión desde Windows, o cerrar la pestaña del navegador, no detiene la
  máquina. Tampoco se detiene mientras quede una conexión al visor en el navegador o a otro
  escritorio remoto.
- **La clave de Windows se puede ver o copiar desde los ajustes de su ventana**, solo al pedirlo; la
  acción de ajustes del menú abre ya en ellos. El visor deja de recargar tras varias contraseñas
  rechazadas, y un cambio de memoria o núcleos que falla conserva los valores anteriores.
- **Windows se instala desde una ventana, sin terminal.** La fila Windows abre una ventana con
  deslizadores de memoria, núcleos y disco (con el valor recomendado), un botón «Instalar» y el progreso
  por pasos; al terminar abre el visor. Solo se pide la contraseña de administrador (Polkit) si faltan
  paquetes. Con la máquina creada, el botón ⚙ (o «Ajustes de la máquina virtual de Windows» en el menú)
  cambia memoria y núcleos: avisa de que Windows se apaga y vuelve a arrancar, recrea solo el contenedor y
  conserva el disco y los archivos.
- **La máquina virtual de Windows se ve en su propia ventana y pregunta cuánto puede usar.** Antes de
  crearla se preguntan la memoria, los núcleos y el tamaño del disco, con lo que tiene el equipo y un
  valor recomendado que se acepta con Enter; no se permite bajar de los mínimos de Windows y los máximos
  dejan recursos al anfitrión. Los valores se guardan y la reparación los respeta; con la máquina ya
  creada no se pregunta nada. La pantalla se abre en una ventana GTK4 con WebKitGTK 6.0 (dependencia
  nueva, `webkitgtk6.0`) en lugar del navegador, y entra sola sin teclear usuario ni contraseña. Sin
  WebKitGTK instalado se sigue abriendo el navegador. Un disco existente nunca admite un tamaño menor,
  tampoco tras un reintento fallido, una interrupción, un fallo al mostrar la contraseña, quitar sin
  Podman o quitar la máquina sin su archivo de estado (el tamaño se lee del contenedor, igual que
  al reparar, al cambiar memoria y núcleos y al mostrar los valores actuales en la ventana); si al
  reintentar desde la terminal se crea una contraseña, se muestra.
- **Bluetooth queda listo al instalar.** En Fedora, junto a BlueZ se ofrece `iwlbluetooth-firmware`, sin el
  que un adaptador Intel se queda sin controlador. Si la propia instalación trae BlueZ, activa e inicia
  `bluetooth.service`; si ya estaba instalado y lo tienes desactivado, no lo toca. Cuando trae firmware
  nuevo, el servicio está activado y aún no hay controlador, recarga `btusb` o, si no basta, pide
  reiniciar. Antes de usar `sudo` para esto dice para qué puede pedir la contraseña.
- **Super+Espacio abre Inicio y Alt+F4 cierra la ventana activa.** La tecla Super sola y Super+Shift+Q
  siguen igual. «Alternar foco flotante», que usaba Super+Espacio, pasa a **Super+Ctrl+Espacio**.
- Los reciben las instalaciones nuevas y quien no haya cambiado ni añadido ningún atajo, al ejecutar
  el instalador o al actualizar. Si cambiaste o añadiste alguno, en Ajustes o en tu configuración de
  Sway, tus teclas quedan exactamente como antes y puedes poner los nuevos desde Ajustes.
- Al actualizar, si tu configuración de Sway está en solo lectura no se modifica: se avisa y el shell
  arranca igual.

## v0.1.126

- **Instalar paquetes oficiales desde la ventana vuelve a funcionar.** Al confirmar la selección, la
  terminal respondía «Esta acción no está disponible»: la orden no llegaba al instalador. Ahora abre
  la instalación de los paquetes elegidos.

## v0.1.125

- **El aviso y el menú de la barra de tareas caben en la pantalla.** En la barra, el aviso al pasar el
  ratón sobre un icono se dibujaba dentro de la superficie del panel y salía cortado: ahora tiene
  ventana propia y se abre hacia fuera de la barra en los cuatro bordes, sin tapar los iconos. En la
  barra y en el dock muestra la aplicación y los títulos de hasta cinco ventanas del icono, cada uno en
  dos líneas como mucho, y «y N más» con el resto, siempre como texto plano. Al pulsar el icono el aviso
  se oculta. El menú contextual se ensancha hasta un máximo, reparte cada entrada en dos líneas como
  mucho, no pasa del alto de la pantalla (se desplaza) y se vuelve a colocar si cambia de tamaño abierto;
  se abre hacia fuera de la barra en todos los temas, no solo en Eleven.
- **La ventana de «Actualizar swayshell» se lee de un vistazo.** Ya no muestra los comandos de Git, el
  nombre del equipo, la dirección del origen ni las carpetas temporales: quedan el canal, la versión
  instalada y la nueva, los cambios, la pregunta y una frase corta por cada paso. Los avisos (copia
  anterior conservada, archivos distintos, cambios locales) siguen igual. Si algo falla, debajo del
  mensaje aparecen el comando, su salida y el código de salida para poder diagnosticarlo.

## v0.1.124

- **El botón de energía se muestra también sin batería.** Antes se ocultaba en esos equipos y no había
  forma de llegar a los perfiles de rendimiento. Con batería no cambia; sin ella lleva el icono de
  rendimiento, abre los mismos perfiles (con un aviso si el servicio no está disponible) y no ofrece
  mostrar el porcentaje.
- **La ventana de módulos lee los instalados y trae el repositorio oficial.** Siempre decía «No se
  pudieron leer los módulos instalados»: `swayshellctl module list --json` imprime una lista y la ventana
  solo aceptaba objetos. El repositorio oficial de módulos de swayshell (`gsus67/swayshell-modulos`, una
  carpeta por módulo) aparece ya escrito; no se descarga nada hasta pulsar «Buscar módulos». Sus módulos
  se tratan como oficiales: «Instalar» los instala, autoriza y activa, y al actualizarlos se vuelven a
  autorizar. Solo vale para exactamente esa dirección `https`; cualquier otro origen se sigue autorizando
  en una terminal, escribiendo el ID. Si no se puede descargar un repositorio, el aviso pide comprobar la
  conexión y la dirección.

- **«Montar al iniciar» admite discos NTFS.** `lsblk` los llama `ntfs` y la lista de sistemas
  admitidos solo tenía `ntfs3`, así que todos salían como «no compatible». La línea de fstab es de tipo
  `ntfs` (ntfs-3g) con `nofail`, `uid`/`gid` del usuario, `umask=022`, `nosuid`, `nodev` y `norecover`.
  Antes de cambiar nada, `ntfs-3g.probe` comprueba el disco sin montarlo: si Windows lo dejó hibernado
  o sin cerrar, si está montado o si no se puede comprobar, no se toca y se dice qué hacer. Se usa
  ntfs-3g y no el driver `ntfs3` porque este no detecta la hibernación en los arranques posteriores.
  El instalador ofrece `ntfs-3g` en las opciones de discos.
  La línea lleva además `windows_names`. La partición de recuperación de Windows no se ofrece. Antes de
  confirmar un NTFS se avisa de que, si es la de Windows (C:), se podría borrar Windows, y de que
  hibernar este equipo con el disco montado y arrancar Windows puede estropearlo. La confirmación exige
  escribir «s» (Enter no acepta). El primer montaje lo hace systemd (`daemon-reload` y `start` de la
  unidad `.mount`), para que ntfs-3g no dependa de la terminal.

- **Un disco desenchufado ya no impide activar o quitar otro.** `findmnt --verify` rechaza las líneas de
  discos ausentes aunque lleven `nofail`. Las que ya estaban en `/etc/fstab`, con `nofail` o `noauto` y
  el disco desenchufado, quedan fuera de esa comprobación; el resto de errores se sigue rechazando.
- **Inicio se abre antes con la tecla Super.** Cada pulsación arrancaba `swayshellctl` en Python antes
  de enviar la llamada IPC (unos 0,12 s frente a 0,03 s de la propia llamada). Super, la paleta de
  búsqueda, Archivos y la vista de tareas pasan ahora por `~/.local/bin/swayshell-keys`, un script de
  shell que envía la llamada a la misma instancia; si algo falla, `swayshellctl` sigue dando el mensaje de
  error en el idioma configurado. Super y la búsqueda cambian al recargar Sway solo si la configuración
  incluye `sway-base.conf`; los atajos de un bloque ya generado por el instalador (búsqueda, Archivos y
  vista de tareas) siguen funcionando como antes hasta volver a ejecutar `scripts/install.sh`, y un atajo
  escrito a mano no cambia. Una instalación anterior al enlace `swayshell-keys` lo recibe al arrancar el
  servicio; si ese enlace no se puede usar, se avisa sin reemplazar lo que haya en su lugar. Límite: si
  reasignas uno de estos atajos desde Ajustes y después vuelves a una versión anterior, hay que restaurar
  ese atajo. Si `swayshellctl update --rollback` (o la reversión automática) deja un `sway-keys.sh` que no
  abre los paneles, avisa de que Super, Super+P, Super+E y Super+Tab pueden no responder y pide volver a
  ejecutar `scripts/install.sh` y recargar Sway.

## v0.1.123

- **«Actualizar swayshell» funciona en una instalación hecha sin datos de Git.** Desde un medio de
  instalación, `bootstrap.sh --from-file` publica la versión como archivos sueltos, sin `.git`, y la
  opción quedaba desactivada. Ahora, al pedir la actualización, se descarga del repositorio oficial la
  etiqueta `v<VERSION>` en una carpeta temporal y se compara con la copia. La aplicación no cambia
  hasta confirmar, ni si no hay red; al instalar no se descarga nada. Si la copia es idéntica solo
  recibe `.git`; si tiene cambios se muestran y la carpeta entera se conserva como
  `swayshell-src.previous.<fecha>`. **Las instalaciones ya hechas con 0.1.122 o anterior ejecutan su
  propio código antiguo:** necesitan una vez
  `bash ~/.local/share/swayshell-src/scripts/bootstrap.sh --release <versión con este arreglo>`.

- **El recuadro de selección por arrastre ya no tapa los archivos.** El fondo opaco que el CSS de
  `scripts/gtk-appearance.py` pone a las vistas alcanzaba también al recuadro (en Thunar, con el tema
  retro, salía negro). Ahora tiene su propia regla: fondo de acento translúcido y borde de acento.
- **Las terminales propias de swayshell ya no salen con el icono genérico en la barra de tareas y el
  dock.** Las ventanas del administrador de tareas, la información del sistema y las de instalar,
  quitar y actualizar usan un `app_id` propio sin entrada `.desktop` ni icono con ese nombre. Ahora el
  administrador de tareas muestra el icono de btop, la información del sistema el de fastfetch si el
  tema lo tiene (y si no, el de foot) y el resto el de foot.
- **Otros dos iconos genéricos corregidos.** La ventana de `app_id` `ai-team` (una terminal foot que
  abre un módulo externo) muestra ahora el icono de foot. El acceso directo de la máquina virtual de
  Windows pide el icono `computer`, que no estaba entre los empaquetados: se añade uno propio
  (`shell/icons/system/computer.svg`).
- **La ventana de SELinux y cortafuegos se puede mover.** Se arrastra por su título, sin salirse de la
  pantalla, y un clic fuera ya no la cierra: se cierra con el botón «×» de la barra de título o con
  Esc. Mientras está abierta solo recibe el ratón sobre su marco, así que el resto del escritorio se
  puede seguir usando. Al volver a abrirla aparece centrada. Las demás ventanas y menús no cambian.
- **Una sola entrada para SELinux y el cortafuegos.** En **Sistema → Seguridad** había dos filas,
  SELinux y Firewall, que abrían la misma ventana. Ahora hay una, **SELinux y cortafuegos**
  (*SELinux and firewall*), que abre la ventana en la última sección visitada. La búsqueda la sigue
  encontrando por «selinux», «firewall» y «cortafuegos», y `open selinux`, `open firewall` y
  `open security` no cambian. Los avisos de SSH y LocalSend citan la ruta nueva.
- **El instalador ofrece en Fedora lo que necesita el adaptador Wi-Fi.** Un sistema base sin los grupos
  `hardware-support` y `networkmanager-submodules` queda sin Wi-Fi: el kernel no encuentra el firmware
  (por ejemplo, en un Intel AX211) y NetworkManager no tiene su complemento Wi-Fi. El instalador no lo
  cubría: solo comprobaba `nmcli` e instala con `install_weak_deps=False`. Hay un grupo opcional nuevo,
  solo en Fedora, con `NetworkManager-wifi`, `wpa_supplicant`, `wireless-regdb` y el
  firmware de Intel, Realtek, Qualcomm Atheros, MediaTek, Broadcom y NXP; se ofrece únicamente lo que
  falta; si el Wi-Fi no funciona, hay que instalarlo y reiniciar. `wpa_supplicant` se ofrece también
  con `iwd` instalado, porque NetworkManager solo usa `iwd` si se configura (`wifi.backend=iwd`).
  `iwlwifi-mvm-firmware` depende de `iwlbluetooth-firmware`, así que también llega el firmware de
  Bluetooth de Intel. Si falta todo el firmware, la descarga es de unos 215 MB. Límite: descargarlo
  requiere otra conexión, por ejemplo cable. La ventana del instalador muestra ahora en varias líneas los
  nombres y motivos largos de las opciones, en vez de cortarlos.

- **La tanda de CI con `test_install` ya no se cancela por tiempo (#529).** `tests/unit/test_install.py`
  pesa 715 s él solo (más de un tercio de la suite) y tiene una única clase, así que el reparto por
  módulos (#338, #500) dejaba un shard con 24-30 min de trabajo y a veces el límite de 30 min lo
  cancelaba. `tests/ci_shards.py` puede repartir ahora un módulo prueba a prueba (`SPLIT_MODULES`, con
  `tests.unit.test_install` dentro): lee con `ast` las clases `TestCase` del módulo y sus `def test*`
  (también las heredadas de otras clases del módulo) y reparte cada una como unidad con el peso del módulo
  dividido a partes iguales; una clase o una prueba nuevas entran solas, y un módulo partido sin pruebas o
  ilegible hace fallar el reparto en lugar de ejecutar menos. Con los pesos medidos en #500, los cuatro
  shards quedan en unos 510 s cada uno en local (antes, 715 s el primero; el peso de cada prueba de
  `test_install` es la media del módulo, no un tiempo propio). Medido en CI en el PR #530, con la
  instalación de las dependencias incluida, tardaron 10 min 48 s, 15 min 48 s, 12 min 19 s y 12 min 42 s.
  No se sube el `timeout-minutes` ni se borra u omite ninguna prueba; el workflow sigue pasando la lista
  de `ci_shards.py` a `python3 -m unittest`. `test_ci_shards` carga con `unittest` lo que imprime cada
  shard y exige que la unión sea exactamente la de `unittest discover` sobre `tests/unit`, sin pruebas
  repetidas entre shards, y que el shard más cargado no pase de 18 min en CI (el 60 % del límite de 30).
  Esa estimación usa 1,45 veces el tiempo local en general (medido en #500) y 2,5 para las pruebas de
  `test_install`, partido o entero: es una elección prudente por encima de lo medido (su paso de pruebas
  tardó 25 min 16 s, 2,1 veces, y otro intento se canceló a los 30 min). Los 15 min previstos al principio
  no eran realistas, porque el shard más lento ya tardó 15 min 48 s.

- **La descarga del icono de un lanzador web ya no puede desviarse a la red local por DNS rebinding
  (#527).** `valid_favicon_url` comprobaba que el nombre resolviera solo a direcciones públicas, pero
  `curl` lo resolvía otra vez y un DNS que cambiara de respuesta podía llevarlo a una dirección local o
  privada. Ahora cada petición (página, manifiesto e imágenes) resuelve el nombre, lo rechaza si alguna
  dirección no es pública y llama a `curl` con `--resolve nombre:puerto:dirección,…` (el nombre sin
  mayúsculas ni punto final, como lo busca `curl`; los nombres con último tramo numérico no se
  descargan) y con `--noproxy '*'`, porque un proxy del entorno resolvería el nombre por su cuenta.
  Donde salir a Internet exige un proxy, el lanzador web nuevo se queda con el icono genérico.
  `scripts/bundle-icons.py` no cambia. Detalle en `docs/STARTMENU.md`.
- **La regla 1 de `AGENTS.md` declara la descarga del icono del lanzador web propio (#525).** Es la
  excepción (g), aprobada por el usuario; la prueba de reglas compara el texto completo. El código no
  cambia.
- **Con el paquete opcional `sway-systemd` instalado, el arranque de la sesión ya no registra «Failed to
  register with host portal» (#522).** Sin ese paquete (y sin un `exec` propio que arranque
  `sway-session.target`) los portales siguen fallando (ver #518 más abajo) y el registro puede
  mostrar «Dependency failed» al arrancar la barra: swayshell no arranca `sway-session.target` por su
  cuenta (el script de sesión de `sway-systemd` termina si el objetivo ya está activo). Si
  `xdg-desktop-portal` aún no
  estaba en marcha cuando arrancaba Quickshell, Qt lo activaba por
  D-Bus y lo llamaba antes de que atendiera `Registry.Register`, y el registro mostraba
  `qt.qpa.services: Failed to register with host portal ... Connection already associated with an
  application ID`. Las unidades `swayshell.service` y `swayshell-polkit.service` declaran ahora
  `Wants=` y `After=xdg-desktop-portal.service`: con el portal instalado y `graphical-session.target`
  activo, systemd arranca el portal antes que la barra y que el agente polkit (sin scripts, sondeos
  ni variables de entorno). Sin `graphical-session.target` activo (sin `sway-systemd`) la unidad del
  portal de Fedora no arranca y esa ordenación no evita el fallo; tampoco aplica si el portal no está
  instalado. Si el portal se cuelga, esperan hasta el
  `TimeoutStartSec` del portal tanto la barra como el agente polkit. Causa: la línea de
  autoarranque del bloque gestionado ejecutaba `systemctl --user restart swayshell.service` antes de
  que `sway-session.target` estuviera en la cola; ese `restart` arrastra por `Wants=` al agente
  polkit y al portal sin `graphical-session.target` y el portal falla con «Dependency failed»,
  sin que `After=` ordene nada. Ahora la línea usa `try-restart` cuando la configuración arranca el
  objetivo y el objetivo arranca las unidades en orden. Solo hay dos líneas fijas (`restart` y
  `try-restart`), sin ninguna comprobación al ejecutarse (sin sondeos: la configuración declara lo que
  hay), y la elección se hace al instalar: `try-restart` si un `exec` arranca el objetivo (uno tuyo, en
  tu archivo o en uno que incluyes, o el script de sesión de `sway-systemd`, que llega por un `include`
  de `/etc/sway/config.d/*`), o si la configuración carga `10-systemd-session.conf` (con tu `include` o
  con el del bloque) y ese archivo existe al instalar (paquete `sway-systemd`); si no, `restart` (en
  Arch, `50-systemd-user.conf` solo importa el entorno), o la barra no arrancaría nunca. Un `include`
  carga ese archivo si su patrón, ya resuelto (variables, `~` y ruta relativa al archivo que lo
  contiene), lo casa como un glob: `*` no cruza `/` ni casa con un punto inicial (`include /etc/sway/*`
  no lo carga). Las rutas se comparan como rutas reales, como hace Sway: un patrón con `..` o con un
  enlace simbólico cuenta, y un mismo archivo no se carga dos veces. Un `include /etc/sway/config`
  cuenta si ese archivo tiene un `include` así. El de Fedora,
  `$(/usr/libexec/sway/layered-include …)`, no se ejecuta, pero se sigue solo leyendo: sus argumentos
  (con o sin comillas) son los patrones (con `${VAR:-defecto}` resuelto), se leen como mucho 63
  archivos incluidos en toda la configuración, por orden de carga (los siguientes no se leen; el tope cuenta cada archivo incluido cuya ruta
  se puede resolver, menos el de atajos de swayshell: un directorio o un archivo sin permiso de lectura
  también ocupa puesto; un include con más de 64 patrones, o un patrón con más de 1024 archivos, no se
  sigue) y un `exec` que arranque el objetivo, o el script de sesión, en
  `~/.config/sway/config.d` o en `/etc/sway/config.d` cuenta como cualquier otro. Los archivos con el
  mismo nombre se cargan una vez, el del último patrón, y por orden de nombre: un
  `10-systemd-session.conf` vacío en `~/.config/sway/config.d` enmascara el del sistema (ese no se carga
  y, si nada más arranca el objetivo, se escribe `restart`), pero una copia tuya con el script lo
  sustituye y cuenta. Solo se acepta `/usr/libexec/sway/layered-include`: otro comando, o un argumento con
  sintaxis de shell (`;`, `|`, `&`, `<`, `>`, comillas invertidas o paréntesis), no declara nada.
  **Después de instalar o quitar `sway-systemd` hay que volver a ejecutar `scripts/install.sh`**: si
  se quita sin hacerlo, la línea sigue siendo `try-restart`, nada arranca el objetivo y la barra no
  arranca. `try-restart`, `try-reload-or-restart` o un `start` de `sway-session.target-foo` no arrancan
  el objetivo y ya no cuentan. Con solo uno de los dos cambios el aviso seguía. En una máquina virtual
  Fedora con el portal parado, el aviso salía en 6 de 6 arranques y con los dos cambios en 0 de 6. Las
  instalaciones existentes migran al volver a ejecutar `scripts/install.sh` (que ya habilita las
  unidades en `sway-session.target`); desinstalar y refrescar quitan el bloque con cualquiera de las
  dos líneas y con las variantes de versiones anteriores. Al actualizar
  se reemplazan las unidades instaladas que no editaste; la lista de versiones publicadas
  (`units.SHIPPED`) incluye las nuevas. Pruebas: `test_both_units_start_after_the_desktop_portal`,
  `test_bar_start_follows_how_the_session_target_is_started` (con un directorio de sistema falso, con y
  sin `sway-systemd`),
  `test_include_of_the_system_config_loads_the_session_file_only_through_its_config_d_include` (un
  `/etc/sway/config` falso, con el archivo de sesión con y sin el script: usa `try-restart` si incluye
  `config.d/*`, `10-systemd-session.conf` o el `layered-include` de Fedora, y `restart` si no incluye
  nada de `config.d`, solo `50-systemd-user.conf` o solo `/etc/sway/*`),
  `test_include_patterns_are_resolved_and_matched_as_a_glob` (variables, rutas relativas, `*` por
  componente, punto inicial y `layered-include`),
  `test_layered_include_is_followed_by_reading_its_files` (un `exec` en el `config.d` del usuario o
  del sistema, y una copia del usuario con o sin el script),
  `test_only_the_layered_include_of_fedora_is_followed_and_without_shell_syntax` (otro comando o sintaxis
  de shell no declaran nada y no se ejecuta nada),
  `test_include_patterns_are_compared_by_real_path` (`..`, enlaces simbólicos y un archivo incluido dos
  veces),
  `test_include_patterns_are_matched_with_a_bounded_glob` (ningún glob se lee más allá de 1025 resultados),
  `test_an_include_follows_the_first_files_in_load_order` (con 100 archivos se siguen los 63 primeros por
  orden de carga, sea cual sea el orden en que el sistema lista el directorio),
  `test_a_file_of_a_later_pattern_masks_an_earlier_one_beyond_the_limit` (un archivo de un patrón
  posterior enmascara al anterior aunque esté más allá del puesto 64),
  `test_an_include_with_too_many_patterns_is_still_visited` (65 patrones: el include cuenta como conectado),
  `test_the_layered_include_of_fedora_is_read_and_never_run` (`display_cli save` ve las pantallas de un
  `config.d` incluido así y no ejecuta nada) y
  `test_layered_include_in_the_user_config_loads_the_session_file_once` (el bloque no repite el
  `include` y la línea sigue siendo `try-restart` si el archivo existe),
  `test_default_of_a_variable_in_an_include_pattern_is_resolved` (`${VAR:-defecto}`) y
  `test_file_of_a_layered_include_replaced_by_one_of_the_same_name_is_not_loaded` (el archivo
  enmascarado no cuenta: `restart`),
  `test_bar_start_is_chosen_when_installing_and_the_line_probes_nothing` (la línea escrita no sondea
  nada),
  `test_existing_installation_migrates_the_bar_start_and_uninstall_knows_every_variant`,
  `test_systemd_session_include_looks_inside_own_includes_and_only_counts_start` (cuenta solo
  `start`, `restart`, `reload-or-restart` y el script de sesión) y el assert cambiado de
  `test_install_migrates_before_linking_and_retires_owned_unit_once` (una sola línea de la barra).
- **La sesión de Sway arranca `sway-session.target` y los portales ya no fallan (#518).** La
  configuración que genera swayshell sustituye a `/etc/sway/config` y no cargaba
  `/etc/sway/config.d/10-systemd-session.conf` (paquete `sway-systemd` de Fedora), así que
  `sway-session.target` y `graphical-session.target` quedaban inactivos y `xdg-desktop-portal`
  fallaba con «Dependency failed». El bloque gestionado de `scripts/sway-autostart.py` añade ahora
  `include /etc/sway/config.d/*-systemd-*.conf`, que en Fedora carga los dos archivos de
  `sway-systemd`: `10-systemd-session.conf` (arranca `sway-session.target`) y
  `10-systemd-cgroups.conf` (coloca cada aplicación que lanza Sway en su propio ámbito de systemd);
  en Arch encaja con `50-systemd-user.conf`, que solo
  importa el entorno y no arranca `sway-session.target`; si ningún archivo coincide, Sway no muestra
  error. No lo repite si tu configuración ya incluye `/etc/sway/config`, `/etc/sway/config.d/*` o
  esos archivos, ni si ya arranca `sway-session.target` con un `exec` propio (solo `start`,
  `restart` o `reload-or-restart` de ese objetivo, o el script de sesión de `sway-systemd`; `try-restart`
  no lo arranca), también a través de tus propios `include`, incluidos los de sistema anidados en
  ellos. Las
  instalaciones existentes lo reciben al volver a ejecutar `scripts/install.sh` y surte efecto al
  reiniciar Sway (los `exec` no se repiten con `swaymsg reload`). El instalador ofrece además
  `sway-systemd` entre los paquetes opcionales de Fedora (grupo de integración con el escritorio).
  Pruebas: `test_sway_managed_block_loads_the_systemd_session_wiring`,
  `test_existing_installation_gets_the_systemd_session_include_on_reinstall`,
  `test_systemd_session_include_is_not_repeated_when_the_config_already_loads_it` y
  `test_fedora_maps_every_portal_keyring_and_emoji_package`.
- **El CSS de GTK 3 ya no provoca «Theme parsing error» (#519).** `scripts/gtk-appearance.py`
  escribía en `~/.config/gtk-3.0/gtk.css` las propiedades de estilo obsoletas
  `-GtkWidget-focus-line-width` y `-GtkWidget-focus-padding`, que GTK 3 señala con un aviso
  «Theme parsing error» al abrir cualquier aplicación. Estaban en la regla
  `iconview, XfceIconView`, que alcanza a todas las vistas de iconos de GTK 3 de cualquier
  aplicación, no solo a la de Thunar. Se eliminan sin sustituto (el `outline-width` y
  `outline-offset` equivalente dibujaba el foco cortado y grueso en GTK 3.24): esas vistas pasan a
  usar el foco y el espaciado predeterminados del tema (antes línea 3 y margen 4); su fondo y su
  fuente (`background-color`, `font-family`) se conservan. Las personas ya instaladas lo reciben al
  actualizar: swayshell reescribe su bloque `BEGIN/END swayshell` en cada arranque y cambio de tema
  y deja intacto el resto del archivo.
  La CI instala ahora `gtk3`, `gtk4` y `gobject-introspection` (`.github/workflows/unit.yml`) para
  que la prueba de análisis cargue ambos CSS; el último aporta las descripciones de tipos `xlib-2.0`
  y `cairo-1.0`, que GTK necesita para importarse desde Python y que `gtk3` no arrastra.
  Pruebas: `test_css_has_no_deprecated_gtk_style_properties`,
  `test_installed_users_get_the_css_without_deprecated_properties_on_update` y
  `test_gtk_css_providers_parse_the_css_without_warnings`, que carga el CSS de GTK 3 y GTK 4 en
  `Gtk.CssProvider` y exige cero avisos de análisis. Solo se omite si PyGObject no está
  instalado; si lo está, faltar GTK 3 o GTK 4 hace fallar la prueba.

- **swayshell ya no descarga iconos de sitios externos por su cuenta (#516).** El menú de inicio y
  la ventana de paquetes podían pedir por red, al abrir sus páginas, el favicon de una aplicación web
  (mensajería, Gaming, IA, herramientas, controladores) sin icono empaquetado válido, y los
  accesos web del catálogo lo descargaban al instalarse.
  Ahora solo muestran los iconos empaquetados en `shell/icons/web/`, los locales del sistema o de
  Flatpak, o el glifo de reserva; ninguna entrada se queda sin icono, porque todas tienen el suyo
  empaquetado. Se eliminan el subcomando `web-icons` de `maintenance.py`, los ejecutores QML
  (`webIconsRunner`), la caché de favicons y su validación, las variantes oscura y clara, y la
  división de las URL por grupos (queda la tabla plana `ALL_WEB_ICON_URLS`, cuyas URL solo
  usa `scripts/bundle-icons.py`). Si ya tenías `~/.cache/swayshell/webicons`, swayshell no la
  borra ni la vuelve a usar: puedes borrarla a mano. Los accesos web del catálogo (WhatsApp,
  Corsair Hub, Xbox Cloud Gaming y GeForce NOW) copian ahora su icono empaquetado de
  `shell/icons/web` al crear el lanzador y no hacen ninguna petición de red; el trato especial
  de la página de Corsair (`page_only`) ya solo lo necesita `scripts/bundle-icons.py` y pasa a
  esa herramienta, que ahora tampoco acepta un `/favicon.ico` declarado por esa página. Se
  conservan la descarga del favicon que la persona pide al crear su propio lanzador web con la
  URL que escribe (`launcher_icon`, desde `web_app_mutation`) y `scripts/bundle-icons.py`,
  herramienta manual de desarrollo. Pruebas, por ejecución con un `curl` falso:
  `test_menu_and_maintenance_never_request_icons_over_the_network` y
  `test_installing_a_catalog_web_app_uses_its_packaged_icon_and_never_runs_curl`.
- **Quickshell ya no recarga los archivos por su cuenta ni muestra «Config reloaded» al actualizar
  (#521).** Al cambiar los archivos con swayshell en marcha, Quickshell recargaba la barra en caliente
  y enseñaba su aviso emergente en inglés, además de poder cargar un árbol a medio actualizar. La
  actualización ya termina en `swayshellctl restart`, así que esa recarga sobraba. Las tres raíces
  `ShellRoot` (`shell/shell.qml`, `shell/polkit.qml` y `shell/installer/installer.qml`) declaran ahora
  la opción nativa `settings.watchFiles: false`; no hay ningún sistema propio. Nada del proyecto
  dependía de esa recarga: la barra sigue releyendo con sus `FileView` (`watchChanges` no cambia)
  `resolved.json` y las copias para deshacer `$XDG_STATE_HOME/swayshell/eleven-layout.json` y
  `crystal-layout.json`; con `swayshell` como origen del tema, además
  `~/.config/swayshell/palette.json` y `theme.json`; y el tema propio elegido en
  `~/.config/swayshell/themes/` solo como respaldo, cuando `resolved.json` no trae tema. Un cambio en
  `config.json` llega al regenerar `resolved.json` con `swayshellctl apply`. Quien
  edite el QML a mano tiene que ejecutar `swayshellctl restart` para ver el cambio. Prueba:
  `tests/unit/test_shell_watch_files.py` falla si una `ShellRoot` del directorio `shell/` queda sin la
  opción o si aparece una raíz nueva sin revisar.

## v0.1.122

- **El CI también ejecuta `ruff check .` (#513).** El trabajo `ruff-s` de `security.yml` solo
  ejecutaba `ruff check --select S .`, así que un error de las reglas de `ruff.toml` (por ejemplo
  el orden de las importaciones, I001) podía llegar a `main`. Ahora ejecuta también
  `ruff check .` con la misma versión fijada (`ruff==0.17.7`); el trabajo conserva su nombre.
  El error I001 que había llegado así a `main` se corrigió aparte (#511, #512).
  Prueba: `test_ruff_job_runs_security_rules_and_repository_rules`.

- **Los botones del formulario IPv4 se atenúan una sola vez (#503).** Sin perfil (`uuid` vacío) se
  atenuaba el formulario entero y además cada `IconButton` por sí mismo, así que los botones quedaban
  a `0,55 × 0,55` de opacidad. Mientras se aplicaba un cambio solo se atenuaban los botones; ahora se
  atenúa también el formulario entero, como un todo, cada vez que no está activo (`enabled`). Sus
  botones no se atenúan otra vez (`IconButton.dimmedByParent`), siguen anunciándose como no
  disponibles y no cambia cuándo se pueden pulsar. Con el formulario activo y el perfil sin leer, los
  dos botones de método se atenúan por sí mismos, una vez. Pruebas:
  `test_ipv4_form_buttons_are_dimmed_once` y
  `test_dimmed_by_parent_is_only_set_under_a_parent_that_dims`.

- **La confirmación de quitar o instalar un módulo queda ligada a ese módulo (#507).** La ventana de módulos
  guardaba solo la clase de acción (`confirming = "remove"`) y, al confirmar, quitaba el módulo
  seleccionado en ese momento, que podía ser otro si se pulsaba otra fila de la lista mientras tanto.
  Ahora se guarda el módulo para el que se pidió (`confirmingId`): se quita ese o nada, cambiar la
  selección (o la revisión, al instalar) cancela la confirmación y la pregunta nombra el módulo
  (`modules_manager.confirm_remove` y `confirm_install`, es/en; nombre e ID son texto de terceros: texto
  plano y acotados a 80 y 64 caracteres). Instalar comprueba además que el módulo revisado es el
  preguntado, y no solo por su ID: se guarda el SHA-256 revisado (`confirmingSha`) y se exige al
  confirmar, así que si la revisión cambia de contenido la confirmación se cancela. Los permisos de
  dispositivo no tenían el fallo de ligar la acción a otro objeto: la confirmación guarda el dispositivo
  mostrado (`permissionTarget`) y no se puede pedir mientras la ventana trabaja. Pero su pregunta no
  nombraba el dispositivo; ahora sí (`modules_manager.confirm_permit` y `confirm_unpermit`, es/en, con
  `{device}`: subsistema y `vendor:product` como texto plano acotado a 16, 4 y 4 caracteres). Prueba:
  `tests/unit/test_module_confirmation_bound.py`.

- **`change_appearance` rechaza con `ConfigError` una sección de `config.json` que no es un objeto (#508).**
  Es un endurecimiento de la función de biblioteca (`lib/swayshell/config.py`) con un arreglo visible
  con `swayshellctl`. La CLI ya pasaba antes `validate_config`, que rechaza esos valores con
  `ConfigError` antes de llegar a `change_appearance`; la excepción es `theme` como texto
  (`"theme": "cielo"`, la forma antigua que `validate_config` aún acepta). Con ese `config.json`,
  cambiar `theme.source` con `swayshellctl` sustituía el texto por `{"source": …}` y el tema `cielo`
  se perdía (el resultado era el tema por defecto, retro-terminal); ahora se migra a un objeto que
  conserva ese texto como `name`, así que `cielo` se mantiene. Quien llama a la función directamente
  (otro código o las pruebas) con `bar`, `panels`, `panels.background`, `dock`, `bar.background` o
  `theme` escritos a mano como un número, una lista, un booleano o `null` obtenía `TypeError` (o, en
  `theme`, el valor se sustituía en silencio); ahora recibe «“bar” debe ser un objeto»
  (`config.expected_object`). Pruebas:
  `test_change_appearance_rejects_a_section_that_is_not_an_object`,
  `test_change_appearance_rejects_a_theme_that_is_neither_an_object_nor_a_text` y
  `test_change_appearance_migrates_the_legacy_text_theme_keeping_its_name`.

- **`installer_ui.py wait` termina con un error claro si `catalog.json` falta o no es válido (#508).** Si el
  catálogo del directorio temporal privado faltaba, no era un objeto, no tenía los campos que usan las
  respuestas o estos tenían un tipo equivocado (`themes` un número, un módulo sin `enabled`, un `id` de
  módulo que no se puede usar como clave, como una lista…), `resolve_answers` lanzaba `KeyError` o
  `TypeError` al llegar la primera respuesta (`themes` que no es una lista, p. ej. un número, salvo que
  la respuesta repitiera el tema actual). Ahora `wait` lo comprueba antes (`read_catalog`): `lang` ha de
  ser un idioma soportado; `theme`, un texto (solo se compara, nunca se imprime); `themes`, `modules` y
  `optional`, listas de objetos con `id` de texto (y `enabled` booleano en los módulos); `ttyLogin`, un
  booleano. El `id` de cada elemento y `lang`, que acaban en la salida que lee `install.sh`, no pueden
  llevar caracteres de control ASCII (`\x00`–`\x1f` y `\x7f`): un salto de línea en `lang` o en un `id`
  añadiría líneas `clave=valor` a esa salida. El resto de textos (`name`, `reason`…) no se valida. Si no pasa,
  imprime `install.ui_catalog_invalid` (es/en) en la salida de error y termina con código 1;
  `install.sh` sigue en modo texto, como cuando se cierra la ventana. Pruebas:
  `test_wait_command_without_a_usable_catalog_ends_with_a_clear_error`,
  `test_a_catalog_with_the_wrong_types_is_not_usable`,
  `test_the_catalog_the_installer_writes_passes_the_validation` (el catálogo que genera el subcomando
  `catalog` pasa la validación) y
  `test_a_catalog_written_from_a_theme_name_with_a_line_break_is_usable` (un `config.json` con un
  nombre de tema con salto de línea, que `validate_config` acepta, no invalida el catálogo).

- **Las pruebas de CI se reparten en cuatro shards (#500).** Con tres, el primero tardaba 20-24 min
  en `main` y rozaba el límite de 30 min del trabajo. `unit.yml` usa ahora cuatro y
  `tests/ci_shards.py` reparte con los tiempos medidos módulo a módulo.

- **Un `IconButton` con `enabled: false` se ve y se anuncia como no disponible (#502).** El botón
  solo se atenuaba y decía «no disponible» (`Accessible.description`) con `interactive: false`; con
  `enabled: false`, propio o heredado de un padre (por ejemplo los botones de la ventana de módulos
  mientras trabaja), seguía viéndose activo aunque no respondiera. Ahora ambos casos se tratan igual
  (`usable`, es decir, `interactive && enabled`): opacidad `Theme.disabledControlOpacity`, descripción
  `ui.control_unavailable` (es/en, sin texto nuevo) y sin acción por accesibilidad ni por teclado. Siguen
  igual las excepciones de siempre: una etiqueta (`staticDisplay`) y la opción actual de un grupo
  (`groupChoice`, `checkable` y `checked`) conservan la opacidad plena. Ningún sitio atenuaba aparte un
  botón desactivado, así que no hay doble atenuado nuevo. Prueba:
  `test_disabled_buttons_look_and_read_as_unavailable`.

- **`scripts/install.sh --dry-run` anuncia que añadiría el bloque de arranque de Sway (#497).**
  Cuando el perfil de la primera consola (`tty1`) aún no tiene el bloque de swayshell, la
  instalación real pregunta (Intro es sí) y lo añade, pero el `--dry-run` no decía nada. Ahora, sin
  escribir ni preguntar, anuncia (`install.dry_add_login`, es/en) que añadiría el bloque a ese
  perfil, con su ruta, donde la instalación ofrecería la pregunta (terminal y sin gestor gráfico, en
  texto o en la ventana). No lo anuncia si el perfil ya tiene el bloque (lo cubre
  `install.dry_refresh_login`), ni sin terminal, con gestor gráfico o con `--uninstall`. El texto
  dice que lo añade si respondes que sí (Intro), porque sin respuesta (fin de entrada, o `s` y
  Ctrl-D, Ctrl-D) la instalación no lo añade. Con un shell sin perfil soportado, donde la
  instalación ofrecería la pregunta (terminal y sin gestor gráfico), el ensayo muestra ahora el
  mismo aviso que la instalación real (`install.tty_login_unsupported`), antes omitido. La
  instalación real, además, lo muestra también cuando se hace desde la ventana (en su registro), donde
  antes callaba. `login_block_present` detecta el bloque con la misma regla que `sway-autostart.py`
  (final de línea LF, CRLF o CR suelto), de modo que un perfil con finales CR o CR CR LF cuenta como
  perfil que ya tiene el bloque: se anuncia como actualización (`install.dry_refresh_login`) y no
  como añadido, y la instalación hace ahora la actualización de esos perfiles, que antes omitía; lo
  mismo vale para el refresco de los demás perfiles.

- **Autoarranque de Sway en la consola `kmscon` de Fedora (#496).** En Fedora 45 la consola es
  `kmscon` (el terminal es `/dev/pts/N`, no `/dev/tty1`, y `kmscon` es la dueña de la pantalla), así
  que el bloque de `~/.profile` o equivalente escrito por `scripts/sway-autostart.py` no arrancaba
  Sway. Ahora, sin sesión Wayland ni X11, arranca Sway en `tty1` con `exec sway` o, con
  `KMS_START_SCRIPT=kmscon-launch-gui`, `XDG_VTNR=1`, sin `TMUX`, `STY`, `ZELLIJ` ni
  `SSH_CONNECTION`, con `kmscon-launch-gui sh -c 'sway …'` (nombre fijo: nunca se ejecuta el valor
  de la variable; `kmscon-launch-gui` es el lanzador del paquete oficial `kmscon` de Fedora,
  `/usr/bin/kmscon-launch-gui`). En esa consola el bloque sustituye (`exec`) la shell de inicio de
  sesión por un `/bin/sh` no interactivo que lo hace todo, sin trampas ni código propio de cada
  shell (los parches sobre la shell de login fallaban de una forma distinta en cada una: `exit` con
  trabajos en zsh, `^C` mientras lee el perfil). El lanzador termina con 0 aunque falte `sway`, así
  que ese `sh` recoge el estado de `sway` por el descriptor 4 (que `sway` y sus hijos no heredan):
  la sesión se cierra siempre (también con un `^C`) salvo con 127 (falta `sway` o el lanzador; un `sway` que termine él mismo con 127 es
  indistinguible), y
  entonces el `sh` se sustituye por `"${SHELL:-/bin/sh}" -l` con `SWAYSHELL_AUTOSTART=off`
  exportada, que la condición del bloque comprueba para no entrar en bucle: esa shell lee el perfil
  otra vez (las líneas anteriores al bloque se ejecutan de nuevo) y ejecuta las que lo siguen. El
  127 del propio lanzador solo cuenta si `sway` no dio estado (no oculta una caída de `sway`, p. ej.
  139). El bloque no sondea nada con `command -v` (regla 2: la configuración declara lo que hay);
  funciona en sh, bash, zsh, dash y ksh. `scripts/install.sh` refresca el bloque de una instalación
  anterior, en su sitio (las líneas del usuario que lo siguen no cambian de orden), en cada perfil
  donde esté, también con finales de línea CRLF, cuando no se preguntó (sin terminal, con un gestor
  gráfico activo, con una shell de entrada no soportada, con la ventana del instalador cuando no
  ofreció la opción, fin de entrada sin escribir nada, una respuesta afirmativa o vacía no cerrada con
  Intro como `s`, Ctrl-D, Ctrl-D o espacios, Ctrl-D, Ctrl-D); con `--yes` y terminal sí se pregunta. Si se
  responde que no (o se desmarca la opción de la ventana), los bloques antiguos quedan como estaban,
  también si la respuesta se escribió sin Intro y se cerró con el fin de entrada (`n`, Ctrl-D,
  Ctrl-D). La pregunta acepta Intro, `s`, `si`, `sí`, `y` y `yes` (mayúsculas o minúsculas); antes
  y después de la respuesta se quitan los caracteres de la clase `[:space:]` de la configuración
  regional (con `LC_ALL=C`, solo espacio, tabulador, salto de línea, tabulador vertical, salto de
  página y retorno de carro). Una respuesta no cerrada con Intro nunca cuenta como sí, en ninguna
  pregunta del instalador (también las propuestas de paquetes): si, tras quitar los espacios, es
  afirmativa o está vacía (`s`, Ctrl-D, Ctrl-D) no es una respuesta y no se instala nada ni se
  añade el bloque (como el fin de entrada sin escribir nada), y por tanto sí refresca los bloques
  antiguos, también el del perfil por el que se preguntó; cualquier otra rechaza y los conserva
  (`n`, Ctrl-D, Ctrl-D). Los perfiles
  candidatos (`login_profile_candidates`) se normalizan (barras repetidas o finales en `HOME` o
  `ZDOTDIR`, componentes `.`) y se quita el que sea el mismo archivo que otro (`ZDOTDIR=$HOME/`), de modo
  que cada perfil sale una sola vez en los avisos y en `--dry-run`, también si es de solo lectura.
  Un `ZDOTDIR` relativo se toma desde `HOME`, como hace zsh al entrar (no desde el directorio donde se
  lanzó el instalador), y solo un `ZDOTDIR` sin definir equivale a `HOME`: con `ZDOTDIR` definido y
  vacío zsh lee `/.zprofile`, de modo que con zsh como shell de entrada el instalador se detiene antes
  de escribir nada (`install.destination_outside_home`, como con `ZDOTDIR=/`), y con otro shell no
  cambia nada ni toca `/`; `--uninstall` no se detiene por ese caso (nunca toca `/.zprofile`) y sigue
  quitando el bloque de `~/.zprofile`. El nombre del shell de entrada lo calcula bash una sola vez
  (`login_shell_name`, último componente de `SHELL`; `bash` si está vacío; sin definir, bash toma el
  shell de la cuenta, el de `/etc/passwd`; si `SHELL` acaba en `/` se trata como bash) y lo recibe la
  comprobación de destinos, de modo que ya no depende de que `SHELL` esté exportado ni de que acabe en
  `/`. La
  razón de un fallo del perfil sale en el idioma de los textos (`autostart.error_*`), no con el
  `strerror` del sistema en inglés.
  `--dry-run` hace la misma comprobación que la instalación, sin escribir: anuncia
  (`install.dry_refresh_login`) solo los perfiles cuyo bloque antiguo cambiaría, y no dice nada de
  uno que ya es el actual. Un perfil con el bloque mal formado, de solo lectura o que no se
  puede escribir no aborta la instalación: avisa (`install.tty_login_refresh_skipped`) y sigue.
  La excepción es el perfil por el que se pregunta, si se responde que sí: si su bloque está mal
  formado, es de solo lectura o no se puede escribir, la instalación se detiene, y `--dry-run`,
  que no pregunta y toma la respuesta de Intro (sí), se detiene igual con el mismo error.
  En la consola `kmscon`, `XDG_CURRENT_DESKTOP=sway` se pone solo para `sway`, delante de su orden:
  la shell que sustituye al inicio de sesión cuando falta `sway` (127) no la hereda. En `tty1`
  se exporta como antes.
  `--uninstall` lo retira. La prueba de humo (`tests/smoke/run-vm.sh`) acepta también la sesión en
  el terminal virtual 1, pero exige que sea de Sway. Los textos dicen «en la primera consola
  (tty1)». Las pruebas exigen en CI `zsh`, `dash` y `ksh` (instalados en
  `.github/workflows/unit.yml`).

- **Revisión de `main` (#492).** (1) El comentario de `update_stable` en `scripts/bootstrap.sh` decía
  que `swayshellctl update` salta las etiquetas que no apuntan a un commit; no es así: ambos toman la
  etiqueta `vX.Y.Z` más alta y, si no es un commit, se detienen con un error. Se corrige el comentario
  (el comportamiento, el más seguro, no cambia). (2) `identical()` del instalador por tarball
  (`scripts/bootstrap.sh`) comparaba solo los bytes: un release con el mismo contenido y otro modo de
  archivo (por ejemplo el bit de ejecución) se tomaba por idéntico y no se reemplazaba el árbol. Ahora
  compara también los modos de archivos y carpetas. (3) `clone_module` (`lib/swayshell/manifest.py`)
  buscaba `git` en el `PATH`; ahora lanza `/usr/bin/git`, como `swayshell.shell_update`, y avisa de
  que Git no está disponible si ese archivo no es ejecutable.

- **Instalador y arranque: seis hallazgos (#493).** (1) `scripts/install.sh` ya no guarda el
  marcador `$XDG_RUNTIME_DIR/swayshell-installer-rule`: Sway descarta una regla `for_window`
  repetida (mismos criterios y mismo comando), así que se envía en cada ejecución y el comentario
  falso desaparece. (2) El nombre del paquete de `ss` en la lista opcional elige `iproute2` solo en
  un sistema Arch sin `dnf` (regla 8), no por la mera ausencia de `dnf`. (3) `sway-autostart.py
  --window-rules` (el `ExecStartPre` del servicio) ya no ejecuta `swaymsg -t get_version` al arrancar
  (regla 2): busca el bloque en los archivos donde lo escribe el instalador
  (`~/.config/sway/config` y `~/.sway/config`), igual que `--colors-only`, y no reescribe el archivo
  del usuario si las reglas de ventana ya están; las reglas se siguen enviando a la sesión viva.
  (4) Con `--colors-only` o `--window-rules` sin ruta, el error ya no sale como `'None': '…'`.
  (5) `SWAYSHELL_INSTALLER_TIMEOUT` solo acepta un número finito mayor o igual que cero; `nan`, `inf`
  y los negativos usan el valor por defecto (`nan` nunca vencía). (6) `installer-preview` ya no lanza
  `TimeoutExpired` si la ventana no se cierra en 10 s: la termina y, si no cede, la mata.

- **Permisos de dispositivo de un controlador, regla udev `uaccess` declarativa y lista cerrada de dispositivos (#488).** En
  la ventana de módulos, un controlador con `instalar-permisos.sh` y `.rules` gana «Permisos del
  dispositivo»: la interfaz solo analiza (nunca ejecuta) esos archivos, rechaza `RUN`, `PROGRAM`,
  `IMPORT`, `ENV`, `GOTO`, `OWNER`, `GROUP` y un `MODE` por encima de 0660, y muestra la regla que
  genera ella misma con su SHA-256. **El paso solo existe para una lista cerrada de dispositivos**
  (`ALLOWED_DEVICES`: `usb 0416:5302`, pantalla Thermalright Trofeo, y `hidraw 5131:2007`,
  pantalla CyberPowerPC; ningún teclado entra, ni solo en algunas de sus interfaces, porque su
  nodo hidraw dejaría leer las teclas en crudo), fijada en el propio ayudante de root
  (`scripts/udev_uaccess_helper.py`) y repetida en el cliente (`lib/swayshell/udev_uaccess.py`; una
  prueba comprueba que son idénticas). Para instalar, el ayudante la comprueba como root antes de leer sysfs
  o escribir nada y termina con el estado propio 9 si el dispositivo no está; el cliente rechaza igual
  cualquier otro dispositivo (aunque lo declare el controlador, y aunque no esté conectado) con el mensaje
  `udev.not_allowed` (es/en) y no ofrece instalarlo. **Quitar la regla (`--remove`) no depende de la lista**:
  funciona siempre para un id con formato válido, esté o no en ella (retirar un permiso nunca amplía el
  acceso y solo borra el fichero `70-swayshell-…rules` que el propio ayudante nombra a partir de argumentos
  validados), ni el ayudante ni el cliente la rechazan con `udev.not_allowed`, y el botón «Quitar» de la
  ventana nunca falla por la lista. Añadir un dispositivo exige cambiar
  swayshell y volver a instalar el ayudante (`docs/MODULOS-EXTERNOS.md`). La regla `usb` es solo el dispositivo
  (`SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{…}`), nunca lo que cuelga de él; las de hidraw y tty
  toman los ids de `IMPORT{builtin}="usb_id"` (el dispositivo USB más cercano al nodo) y no de `ATTRS`, que
  alcanzaría a lo que cuelga de un concentrador con esos ids, y una petición de hidraw o tty nunca genera la
  regla usbfs. Cada regla son dos líneas, porque udev evalúa las comparaciones `ENV` de una línea antes que
  su `IMPORT`: la primera importa y solo entonces marca el evento, y la segunda exige la marca y compara (si
  la importación falla no da acceso). La ventana distingue una regla con su nombre y otro texto y ofrece
  quitarla, y si falta el ayudante dice cómo instalarlo en vez de «Se canceló la autorización». La interfaz lee de
  sysfs, como usuario, la identidad del dispositivo conectado, la muestra y rechaza, sin forma de saltarlo,
  el almacenamiento masivo (clase 08), los concentradores (clase 09) y cualquier interfaz de teclado HID
  (clase 03, protocolo 01) y los controladores inalámbricos (clase e0, un adaptador Bluetooth), también en un
  dispositivo compuesto; para hidraw rechaza además un dispositivo USB con un nodo HID por debajo que no sea
  un HID USB normal (bus distinto de 0003, o no colgado de una interfaz propia: teclados Bluetooth, puentes
  I2C), porque `usb_id` no se detiene en otro bus. La búsqueda baja también dentro de los nodos HID
  normales: en un CP2112 o un MCP2221 el núcleo cuelga el adaptador I2C del propio nodo HID del puente
  (`…/1-2:1.0/0003:…/i2c-7/7-0010/0018:…/hidraw/hidrawN`) y el teclado de un receptor inalámbrico queda
  anidado (`0003:…/0003:…`), y esos nodos también se rechazan (las pruebas usan esa topología real, en el
  ayudante y en el cliente; `plan()` se prueba con la lista real); el ayudante lo repite como root (estados 3, 5, 6, 7 y 8;
  la clase `e0` se sigue rechazando de forma explícita, con el estado 7, también para un dispositivo de la lista).
  Riesgos que quedan, documentados en `docs/MODULOS-EXTERNOS.md`: la regla depende del fabricante, del
  producto, de las clases de las interfaces y, en `usb`, de `bDeviceClass`, y nada de eso autentica el
  dispositivo (uno falsificado conectado después recibe el acceso, y un puente sin
  hijos HID al comprobar puede ganarlos después), usbfs permite cambiar
  la configuración del dispositivo y el ACL persiste hasta desconectarlo. Al confirmar, `swayshellctl module udev-apply` lanza
  `pkexec /usr/libexec/swayshell/udev-uaccess` en una unidad `systemd-run --user`; el ayudante de root
  regenera la regla desde una plantilla fija (el SHA-256 es solo una comprobación de coherencia: el límite
  real son la lista cerrada, la plantilla y los argumentos estrictos), repite la comprobación de sysfs como root (estado 4 si
  no está conectado, 3 si es almacenamiento), la escribe de forma atómica en
  `/etc/udev/rules.d/70-swayshell-…rules`, restaura SELinux, recarga udev y lanza
  `udevadm trigger --action=change --parent-match=<sysfs>` sobre el dispositivo y sus hijos (hidraw, tty);
  `--remove` la quita con el mismo `change` (para cualquier id con formato válido) y la ventana avisa de
  que hay que desconectar el dispositivo: quitar la regla no retira el acceso ya concedido, que dura hasta
  que se desconecte.
  Acción Polkit `org.swayshell.udev-uaccess` con `auth_admin`. Se instala con
  `scripts/install.sh --driver-permissions` y la desinstalación lo quita. Nuevos `module udev-plan` y
  `module udev-apply`, textos es/en y pruebas en `tests/unit/test_udev_uaccess.py`.

- **Ventana gráfica para instalar módulos y controladores (#487).** El menú de inicio (página de
  módulos) gana «Instalar módulos y controladores» (`shell/core/ModuleManagerWindow.qml`): se indica
  una URL `https` o una carpeta local, la ventana lista lo que contiene (también en subcarpetas y en
  `drivers/`), muestra origen, paquetes, capacidades declaradas y SHA-256, e instala sin autorizar; si el
  contenido cambia desde la revisión, aborta. Para autorizar abre una terminal con
  `swayshellctl module trust ID --sha256=HASH`, donde hay que teclear el ID: nunca se autoriza sin
  una persona. Desde la ventana se activa, desactiva y quita. Se ejecuta como usuario, solo llama a `swayshellctl` con argumentos en lista (sin `pkexec`
  ni `sudo`, salvo el paso de permisos de dispositivo de un controlador, descrito arriba en #488), muestra todo
  texto de terceros como texto plano y no consulta nada al arrancar. En `swayshellctl`: nuevo
  `module scan ORIGEN` (solo lectura, JSON, sin ejecutar código ni seguir enlaces fuera del árbol),
  `module install --path/--sha256/--commit/--no-overwrite` y `module trust ID --sha256` (que solo
  aborta si el contenido cambió). `--commit` aborta si el repositorio ya no está en el commit
  que se mostró al revisar (el escaneo y la instalación clonan por separado) y `--no-overwrite`
  se aplica dentro del bloqueo, sin reemplazar un módulo que aparezca después. Al instalar o actualizar
  desde un repositorio se muestran el commit completo y el SHA-256 antes de preguntar. La regla 1 pasa a
  tener este origen como excepción (e) y las instalaciones elegidas como (f). `module scan` copia cada
  candidato a una carpeta privada (una a la vez, borrada antes de copiar la siguiente), toma de esa
  copia datos y SHA-256, y rechaza rutas que no puede mostrar tal cual. El manifiesto admite la clave
  opcional `kind` (`"module"` por defecto o `"driver"`), validada. `module update` conserva la
  subcarpeta de origen. Textos es/en y pruebas unitarias en `tests/unit/test_module_cli.py`.

- **El bootstrap instala desde archivos locales y el instalador deja una marca de instalación completa (#482).**
  `scripts/bootstrap.sh --from-file TARBALL --sums SHA256SUMS` instala un release cuyo tarball y lista de
  digests ya están en el sistema (los deja un medio de instalación como swayshell-iso): no descarga nada ni
  consulta firmas, trabaja sobre copias privadas de ambos archivos, aplica las mismas comprobaciones que a un
  release descargado (SHA-256 del tarball y validación de cada miembro antes de extraer) y rechaza
  `--release`, `SWAYSHELL_RELEASE`, `--require-signature` y `--allow-unsigned`. Las líneas de otros archivos
  en `SHA256SUMS` se ignoran en cualquier orden y nunca valen para el tarball. Al terminar con éxito,
  `scripts/install.sh` escribe `~/.local/state/swayshell/instalacion-completa` (ruta fija, sin
  `XDG_STATE_HOME`) y `--uninstall` la retira; si no se puede escribir o borrar, avisa sin fallar
  (`install.complete_mark_failed` y `install.complete_mark_remove_failed`, en es y en). La instalación
  verificada comprueba ahora solo la línea del tarball (`grep -F … SHA256SUMS | sha256sum --check`),
  porque `SHA256SUMS` puede enumerar otros archivos del release y la comprobación debe fallar si falta
  la del tarball. `docs/INSTALACION.md` documenta los archivos locales, la marca y el
  contrato estable para swayshell-iso, que construye la ISO y su aviso de primer inicio en otro
  repositorio; este no construye ISO.

- **`ruff check .` queda sin errores y sus manejadores amplios se justifican (#480).** Se quitan los
  `noqa: PTH123` de `lib/swayshell/selinux_preflight.py` (esa regla no está activa, así que RUF100 los
  marcaba como «no usados») y `ruff.toml` fija `required-version = ">=0.17.7,<0.18"`. La prueba de
  `tests/unit/test_startmenu_security.py` imita a ruff (BLE001): no entra en `try` anidados, acepta
  `raise <nombre capturado>` y no cuenta el `except:` sin tipo (E722); además exige que la etiqueta
  del comentario (`# reraises` o `# logs`) sea la que corresponde al manejador. `CONTRIBUTING.md`
  describe el conjunto de reglas exigido. Dos cambios de comportamiento menores: `candidate_file`
  (`lib/swayshell/sway_reload.py`) ya no encadena el `OSError` de la creación del temporal como
  `__context__` de un error del cuerpo del `with`, y `UnexpectedOutput`
  (`lib/swayshell/audio_ports.py`) e `InvalidOpacityType` (`scripts/gtk-appearance.py`) son
  subclases de `TypeError` y `ValueError` a la vez, de modo que quien captura cualquiera de las dos
  sigue recibiéndolas.

- **ShellCheck revisa también `run-exe.sh` y una prueba impide que un script de shell quede fuera (#481).**
  El trabajo `shellcheck` de la integración continua (`.github/workflows/security.yml`) no incluía
  `run-exe.sh`, así que ese script llegaba sin análisis. Ahora está en la lista, y
  `tests/unit/test_ci_workflows.py` compara esa lista con los archivos versionados: falla si un script
  de shell (por extensión `.sh`, `.bash`, `.zsh` o `.ksh`, o por shebang de `sh`, `bash`, `dash`, `ash`,
  `ksh`, `mksh` o `zsh`, directa o mediante `env` con opciones y asignaciones) no está cubierto, o si la
  lista nombra algo que no es un script de shell versionado. Solo cambia la integración continua y sus
  pruebas; ningún script se ejecuta de otra forma.

- **`AGENTS.md` describe ahora qué comandos eleva el código de verdad (#396).** La regla 1 decía que
  el RPM se instala «con `sudo dnf5`», pero para los RPM descargados (ChatGPT y umu-launcher) el
  mantenimiento ejecuta `/usr/bin/sudo -- /usr/bin/python3 -I -c` con un programa fijo que, ya como
  root, comprueba el SHA-256 y es quien ejecuta `dnf5`; en el mantenimiento las demás operaciones
  con `dnf5` o `dnf` van directas con `/usr/bin/sudo --`, y la limpieza las eleva con `pkexec`. El
  usuario aprobó dos frases nuevas: la regla 1(e) (hoy 1(f)) dice ahora «con `dnf5`, ejecutado como root por un
  programa fijo del repositorio lanzado con `sudo`», y la regla 3 dice «ni ejecutar el shell como
  root; solo se eleva un comando concreto tras una acción del usuario» (antes, «ni ejecutar como
  root»); `APPROVED_RULE_1` de `tests/unit/test_project_rules.py` se actualiza con la primera. Un
  párrafo corto enuncia el principio (el shell corre como el usuario y «solo se eleva un comando
  concreto tras una acción del usuario») y las tres vías (`sudo`, `pkexec` y las peticiones que
  Polkit autoriza), con ejemplos declarados como tales y no como lista completa. En Arch aclara que
  `pacman` se eleva con `sudo` o `pkexec`, directo o a través de `makepkg --install` y del ayudante
  AUR, y que `paccache` se eleva con `pkexec`. Solo describe lo que el código ya hacía: no añade ni
  permite ninguna elevación.

- **Pantallas: la lista ya no muestra «Unknown Unknown» (#478).** Cuando Sway no conoce la marca o el
  modelo de un monitor los da como «Unknown» y la lista de Pantallas lo enseñaba tal cual. Ahora se
  omite la parte que es exactamente «Unknown» (`Panel.qml`, `deviceName`); si ninguna se conoce, solo
  queda el nombre del conector. Solo cambia el texto que se ve: la identidad (marca, modelo y serie)
  con que se comparan los monitores, se guardan las escenas y se envían las órdenes no se toca.

- **Abrir un rango de más de 1024 puertos pide la confirmación reforzada (#471).** Un rango como
  `1-65535` (o `2-65535`, `1:65535` en `ufw`) abría miles de puertos de un protocolo con la
  confirmación de un puerto cualquiera. Ahora la vista de Cortafuegos lo trata como los demás
  peligros: la pregunta termina con un aviso «PELIGRO» que dice cuántos puertos abre y que cualquier
  servicio que escuche en ellos quedará accesible desde la red (`firewall.warn_wide_port_range`), y
  `Confirmar` no funciona hasta marcar «Entiendo el riesgo y quiero continuar». Vale para
  `firewalld` y `ufw`, en ejecución y permanente; un rango de 1024 puertos o menos y un puerto
  suelto siguen como antes. Límite: la orden admite un solo rango y nada impide abrir varios
  rangos de ≤1024 puertos en órdenes sucesivas, cada una confirmada.

- **El cortafuegos ya no ofrece ni acepta lo que lo apaga (#467).** La política de entrada «Permitir»
  de `ufw` y la zona `trusted` o cualquier zona con destino `ACCEPT` de firewalld dejan el equipo
  sin filtrar la entrada, lo que #150 y las reglas del proyecto prohíben, y el panel las ofrecía
  tras una confirmación reforzada. Ahora no salen entre los botones, la vista no las arma y el
  backend las rechaza (`firewall.policy_open_refused`, `firewall.zone_open_refused`) también en la
  vista previa y para una interfaz, `--runtime` o `--permanent`. Si el estado ya es así, se sigue
  mostrando, con un aviso «PELIGRO» (`firewall.warn_open_policy`, `firewall.warn_open_default_zone`,
  `firewall.warn_open_interface_state`). El backend falla cerrado: lee el destino de la zona en
  ejecución con `getZoneSettings2` (no de los ficheros, que en Fedora están en `/etc/firewalld`,
  0750 root, y una zona propia con `ACCEPT` salía como destino desconocido y se aceptaba) en la
  acción, en la vista previa y en el paso `pkexec --permanent`, y rechaza `ACCEPT` y también un
  destino desconocido o ilegible (`firewall.zone_target_unknown`). La capa D-Bus rechaza `trusted`.
  La ventana no arma una zona de destino desconocido, vuelve a comprobarlo al confirmar y «Guardar
  permanente» se rechaza mientras la zona predeterminada o una zona activa (su destino se lee de
  `firewalld` justo antes) acepte todo (`firewall.save_open_refused`) o no se pueda leer su destino
  (`firewall.save_unknown_refused`); el mensaje nombra la zona. Sin `python-gi` ni `gdbus`, o con el
  bus del sistema inaccesible, no se puede comprobar ninguna zona y también se rechaza
  (`firewall.zone_target_unknown`); solo con `firewalld` apagado no hay nada que leer. Una zona con
  `ACCEPT` solo cuenta como que filtra si en ejecución tiene una regla final sin condiciones que
  rechaza o descarta el resto (como `nm-shared` o `libvirt`); si no se puede comprobar, se trata
  como abierta. La ventana avisa de todas las zonas activas, no solo de la predeterminada y las de
  interfaces. Se quitan los cinco avisos de confirmación que ya no hacían falta. Documentado en
  `docs/FIREWALL.md` y `docs/DISENO-SELINUX-FIREWALL.md`.

- **SELinux, Booleanos: filtro «Cambios guardados» y descripciones en lenguaje claro (#465).** Faltaba lo
  que el diseño (§ booleanos) pedía a #150. El botón «Cargar personalizaciones completas (Polkit)»
  lee `semanage boolean -l -C` con el patrón explícito de los dominios permisivos (vista previa de
  la orden, confirmación y solo entonces Polkit; nunca al abrir; acciones `preview-list-local-booleans`
  y `list-local-booleans`; fallo: `selinux.boolean_local_read_failed`, nunca «ninguno»). Con la lectura,
  cada fila marca «Cambio guardado» o «Sin cambio guardado» y el filtro «Cambios guardados» muestra
  solo los de la lista; antes no afirma nada. Esa orden solo ve los cambios guardados en la política
  (`setsebool -P`): los temporales («Hasta reiniciar») no aparecen y los textos lo dicen, en vez de
  llamar «Por defecto» a un booleano cambiado de forma temporal. La nota y la píldora cuentan los
  mismos booleanos, y con la tarjeta de lectura abierta no se arma un cambio. 111 booleanos conocidos
  llevan una descripción en español y en inglés (`selinux.booldesc_*`, lista cerrada, solo con los
  nombres que imprime `getsebool -a`: `polyinstantiation_enabled` y `nis_enabled`, no sus alias) y
  el buscador mira también esa descripción, sin distinguir mayúsculas ni acentos. Un solo aviso de
  Polkit a la vez: la lectura espera a las demás y las demás a ella. Pruebas nuevas en
  `tests/unit/test_selinux_local_booleans.py` y en el arnés de `tests/unit/test_security_window.py`
  (respuestas distintas, lectura descartada, plazo, olvido, Esc).

- **SELinux: los avisos salen del más reciente al más antiguo y el recorte descarta los más
  antiguos (#466).** El lector de `sealert -l '*'` conservaba el orden de `sealert` y, con más de
  200 avisos, se quedaba con los primeros, así que podían perderse los más recientes. Ahora se leen
  todos los de la salida, se ordenan por `lastSeen` (de más reciente a más antiguo; con el nombre de
  la zona se distingue la hora de verano de la de invierno según las reglas de `TZ` o
  `/etc/localtime`, un aviso con fecha ausente o imposible como `2026-99-99 99:99:99` va al final y
  con fechas iguales se conserva el orden de `sealert`) y se guardan los 200 más recientes; `id` es
  el índice en la respuesta ordenada y `truncated` sigue indicando que falta algo. El tope de
  lectura sube de 1 a 4 MiB (unos 2 900 avisos reales) y el analizador recorre la salida línea a
  línea, sin construir la lista de líneas, y solo guarda los 200 más recientes (también la búsqueda
  de `fcontext` en líneas continuadas con barra invertida usa memoria constante). El peor análisis,
  4 MiB de líneas de un carácter, tarda unos 3,8 s, y con 60 s de `sealert` y hasta 10 s de
  `getsebool` la consulta queda en unos 75 s, dentro del plazo de 90 s de la interfaz; unas
  pruebas acotan tiempo y memoria. Si la salida aún pasa del tope, solo se ordena lo leído.
  `Alert Count`, `First Seen` y `Last Seen` son la última línea con ese nombre, así que un campo
  con un salto de línea (una ruta) no puede falsear el orden. No hay sondeos al arrancar ni nuevo
  texto de interfaz.

- **Ajustes vuelve a abrirse: es una página de Inicio (#464).** El módulo `settings` está retirado
  (`RETIRED_MODULES`) y su `Panel.qml` ya no se podía abrir desde ningún sitio, ni con la entrada
  «Ajustes» del menú del sistema. Ahora Inicio incorpora ese panel como la página **Ajustes**
  (Inicio → Sistema → Ajustes, también por búsqueda: «tamaño del texto», «apagar pantalla»,
  «recargar Sway»), con una carga diferida: no se crea hasta abrir la página, así que no hay sondeos al
  arrancar. La entrada «Ajustes» del menú del sistema abre esa página. Quedan accesibles el apagado de
  pantalla, el tamaño del texto y la recarga validada de Sway; las pestañas de módulos y zona horaria
  no se repiten porque Inicio ya las tiene, y elegir un tamaño de texto no cierra el panel. Las
  pruebas comprueban la página con Quickshell, también con solo el teclado (Tab, Intro y Esc, que
  Inicio manda a la página como en Atajos), y que la página oculta por el buscador no cuenta como
  quien ve el resultado de la recarga. Una prueba exige que otro módulo activo cargue el `Panel.qml`
  de cada módulo retirado (con `import "../<id>"` o `Qt.resolvedUrl("../<id>/Panel.qml")`) y otra que
  esos paneles se crean desde un QML ajeno; además, que la documentación no manda activar un módulo
  retirado.
  La documentación (`MODULOS`, `FUNCIONES`, `TEMAS`, `INSTALACION`) indica dónde está ahora.

- **Buscar «booleanos» en el menú de inicio ya encuentra SELinux (#468).** A las palabras de
  búsqueda de la entrada SELinux les faltaban los temas que muestra su ventana. Ahora también
  responde a booleanos, contextos, puertos, avisos y `setroubleshoot` (y a `booleans`, `contexts`,
  `ports` y `alerts` en inglés). Cortafuegos también sale al buscar «puertos» o `ports` (y, al ser
  búsqueda por subcadena, «puerto» o `port`). Cada entrada sigue saliendo una sola vez en
  Seguridad. No hay sondeos al arrancar ni texto de interfaz nuevo.

- **El instalador ya no ofrece el módulo retirado `about` (#469).** La carpeta `shell/modules/about`
  sigue existiendo, así que el catálogo del instalador lo listaba como módulo opcional; si el usuario
  lo marcaba, `swayshellctl enable` rechazaba la lista entera y no se activaba ninguno. Ahora el
  catálogo descarta los módulos de `RETIRED_MODULES` (la misma lista que usan el manifiesto y la
  configuración), de modo que no se puede marcar un módulo que no se puede activar. El filtro cubre
  todos los módulos retirados (también `settings`), y `ESSENTIAL_MODULES` queda solo con
  `workspaces`. Con una configuración heredada con `modules.about.enabled=true`, desmarcarlo en el
  instalador hacía fallar `swayshellctl disable` y quedaban sin desactivar los demás módulos. Prueba
  nueva: `build_catalog` no devuelve ningún identificador retirado.

- **El tamaño del texto escala también los tamaños fijos de la barra (#461).** Con `textScale` a
  150 %, la altura y la letra de la barra crecían, pero con `bar.look: "swayshell"` los huecos y los
  iconos de los controles, el hueco y la marca de los espacios de trabajo y el relleno de la barra
  (19, 27, 16, 13, 21, 10 y 8 px) seguían fijos: el relleno de 8 px lo era siempre, también en
  Eleven, y los demás tamaños solo crecían en Eleven con una barra de más de 32 px. Ahora los escala
  el mismo porcentaje en todos los temas (el espacio de trabajo pasa de 19 a 29 px con 150 %). En
  Eleven se aplica el mayor entre el porcentaje y su altura, que ya lo incluye, así que no se cuenta
  dos veces, y también crece con una altura de barra menor de 32 px; los iconos y los huecos usan
  ese factor mayor, pero el relleno de la barra y la píldora y los márgenes de la barra de tareas
  siguen solo el tamaño del texto. Los anchos mínimos de los botones de Inicio (con Eleven y
  Crystal), del menú del sistema (con Crystal) y de Ajustes rápidos, el margen de los espacios de
  trabajo con nombre, el tope de 24 px, el mínimo de 12 px y el margen de 8 px de los iconos de
  Eleven crecen igual que el texto. Con `catppuccin` el texto y los iconos se derivan de la altura,
  y el relleno (la mitad de `spacing`, 4 px en los temas incluidos, con un mínimo de 2 px) y el
  espaciado entre controles (la mitad del relleno, 2 px en los temas incluidos) siguen el tamaño del
  texto (6 y 3 px con 150 %). Sin `swayshell`, el margen vertical de los controles y de sus iconos
  (4 px) también lo sigue. En todos los aspectos, la marca de estado de los botones (1 px de grosor)
  y el hueco mínimo entre las secciones de la barra siguen el tamaño del texto. A 100 % no cambia
  ninguna medida, con ninguna altura de barra. `docs/TEMAS.md` («Tamaño del texto») lo describe.

- **El instalador ya no pinta de rojo un tema con transparencia (#460).** Los temas admiten el fondo
  `base` como `#RRGGBB` o `#AARRGGBB`, y la vista previa de temas del instalador recortaba el valor
  a siete caracteres: `#e6000000` (el de `retro-terminal`) quedaba como `#e60000`, un rojo. Ahora se
  quita el canal alfa y se conserva el color (`#000000`); los `#RRGGBB` quedan igual. El resto de
  usos del color de un tema (barra, `foot`, GTK, terminales de la interfaz) ya tomaba los últimos
  seis dígitos. No hay sondeos al arrancar ni nuevo texto de interfaz.
- **El tamaño del texto también escala la barra, el terminal `foot` y el instalador (#214).** El
  ajuste «tamaño del texto» (`textScale`, 100, 115, 130 o 150 %) dejaba fuera estos tres. Ahora la
  altura de la barra crece en proporción (`bar.height` × porcentaje, 96 como máximo), y como el texto
  de la barra se deriva de su altura, deja de cortarse. El fragmento generado del tema de `foot` pasa
  de `pixelsize=14` a 16, 18 y 21 con 115, 130 y 150 %, y se regenera al cambiar el tamaño; el
  `foot.ini` del usuario no se toca. La ventana del instalador escala textos, botones y tamaño (sin
  pasar de la pantalla más pequeña) con el valor de `config.json`. Si `config.json` no declara
  `textScale` (una primera instalación, por ejemplo), `foot` sigue en 14 y el instalador se ve como
  antes. No hay sondeos al arrancar ni un segundo ajuste.
- **Cortafuegos: sin permiso para cambiar, el aviso ya no pide pulsar un botón que no existe (#457).**
  Con las reglas sin leer por falta de autorización (`needsAuth`) y sin permiso para cambiar
  (`canMutate` en falso, que ocurre con UFW cuando no se encuentra `pkexec`; con firewalld siempre
  hay permiso), los recuadros «Entrada» y «Salida» y las filas de reglas decían «Requiere autorización
  (pulsa Cargar reglas)», pero el botón «Cargar reglas» no sale sin ese permiso, y la tarjeta de ayuda
  solo explicaba que hace falta autorización. Ahora, en ese caso, los recuadros y las filas dicen
  «Requiere autorización de administrador; desde aquí no se pueden cargar las reglas» (`firewall.authorization_unavailable`)
  y la tarjeta explica que no se puede pedir desde aquí, sin repetir el aviso «No se encontró pkexec»
  que ya sale en la vista (`firewall.rules_auth_hint_unavailable`), en español e inglés. Con permiso para cambiar todo sigue igual.
  La prueba de QML del cortafuegos comprueba ambos textos con y sin permiso para cambiar y que sin él
  ninguno nombra «Cargar reglas».
- **Cortafuegos: «Cargar reglas» se ve junto a los recuadros que lo piden (#455).** Cuando no se
  pueden leer las reglas sin autorización (`needsAuth`), los recuadros «Entrada» y «Salida» de la
  parte superior piden pulsar «Cargar reglas», pero el botón estaba al final de la tarjeta de reglas
  y no se veía sin desplazarse. Ahora el botón, con su texto de ayuda, está en una tarjeta justo
  debajo de esos recuadros y encima de las pestañas, en todas las pestañas; mantiene las mismas
  condiciones (solo con permiso para cambiar, y bloqueado mientras se confirma otra acción) y la misma
  acción (`refreshPrivileged`), y no se sondea nada al arrancar. La tarjeta de reglas ya no se abre
  vacía solo por necesitar autorización: sigue el botón de reglas avanzadas, y solo se abre sola con
  `needsAuth` si hay filas que mostrar (las políticas de entrada, salida y reenvío que UFW devuelve
  sin autorización). La prueba de QML del cortafuegos comprueba la posición del botón (bajo los
  recuadros y sobre las pestañas, fuera de la tarjeta de reglas), su texto de ayuda, que pide los
  permisos al pulsarlo, que está en las cuatro pestañas, que no sale sin `needsAuth` ni sin permiso
  para cambiar, que ni se puede pulsar ni pide permisos mientras se confirma otra acción, y el
  comportamiento de la tarjeta de reglas con `needsAuth` (cerrada sin filas, abierta con filas de
  política y según el botón de avanzadas).

- **Pruebas de QML que no dependen de la carga del equipo (#446).** Las del panel de pantallas
  fallaban de forma intermitente con el equipo cargado porque cada caso tenía un plazo fijo de
  20 s para todo él y cada paso del guion otro de 8 s, y los casos de una tabla se lanzan a la
  vez. Ahora cada caso solo se corta si no avanza en 20 s (cada orden del CLI falso que
  arranca, cada lectura, escritura y entrada de brillo que anota, cada paso del guion, cada
  texto de ayuda que da el botón de la barra (`Display.Widget`, no el panel) y cada petición a
  Sway cuentan como avance, con un techo de 120 s para todo el caso), y un paso que no se
  cumple lo deja dicho (`DISPLAY_WAITING`; los pasos `wait:N` esperan por diseño y no cuentan,
  uno que se cumple en esa vuelta no avisa, y `press` y `focus` sin el control a la vista
  también avisan) en lugar de vencer por tiempo (el aviso sale a los 5 s sin cumplirse el paso,
  medidos con el reloj y no en vueltas del temporizador, que con carga se alargan); la espera
  de las restauraciones separadas sigue el mismo criterio, con un techo de 90 s en total (seis
  veces su plazo de 15 s). La prueba del botón de estado en una barra estrecha medía el ancho
  antes de que el módulo, que se carga de forma asíncrona, existiese (0 en lugar de 44 o más):
  los pasos de las sondas de módulos sustituidos esperan ahora a que todos estén cargados y a
  que la barra haya acabado sus llamadas diferidas, en lugar de a un número fijo de vueltas, y
  si no se cumple dejan dicho (`REPLACED_WAITING`) el paso y lo que falta, sean los módulos que
  siguen cargando, las llamadas diferidas de la barra o ambos. Esas sondas tampoco tienen ya
  20 s fijos para todo el caso: solo se cortan si pasan 20 s sin avanzar (el arranque, cada
  número nuevo de módulos cargando en cada paso y cada paso cumplido dejan una marca de
  fichero, con un techo de 120 s para todo el caso; así el primer paso, la carga de los
  módulos, tampoco tiene un plazo fijo, y uno colgado no genera marcas sin fin), y al cortarse
  el fallo incluye la salida de la sonda, con ese aviso. Siete pruebas nuevas lo comprueban: que
  la medida del tiempo sin avanzar parte de la última marca (`quiet_since_last_mark`, tres
  pruebas, también con varios patrones y sin marcas); que
  cada fuente de avance del panel de pantallas cambia su medida; que tres pasos que nunca se
  cumplen en el panel (`confirm`, `modes:0` y `press` sobre un control que no llega a verse,
  lanzados a la vez) cortan el caso unos 20 s después de su última marca, no en el techo de
  120 s ni por un límite de reloj de toda la prueba, con el fallo diciendo que se cortó sin
  cumplir un paso y cuál (`DISPLAY_WAITING`); que un paso de las escenas que nunca se cumple
  (`rows:99`) hace lo mismo, ya que sus verbos de espera también avisan; y que un paso que
  nunca se cumple en las sondas de módulos sustituidos hace lo mismo con `REPLACED_WAITING`.
  Solo cambian las pruebas.

- **El botón de recuperar una escena ya se puede pulsar (#448).** Salía desactivado aunque estuvieran todos
  los monitores de la escena. Ahora se puede pulsar. Además del aviso de que falta un monitor, ahora bajo la
  fila también se avisa (es/en) de que no se pudo comprobar porque no se pudieron leer las pantallas.
  Mientras lo leído no corresponde a los monitores conectados, el botón espera desactivado, sin perder el
  foco del teclado, y no se muestra ningún aviso, para no recuperar ni avisar con datos viejos. El verbo
  `scenes` del CLI de pantallas devuelve además los monitores con los que calculó la lista (`monitors`). Con
  pruebas que dibujan la fila, en `tests/unit/test_display_scenes.py`.

- **Sin avisos de ruff en `selinux.py` y `selinux_cli.py` (refs #447).** Se ordenan las importaciones
  (primero `import …` y luego `from … import …`, una por línea en la lista larga), se quitan los
  `noqa: PLC0415` que ruff marcaba como no usados; los `noqa: E402` siguen a la línea que añade la
  biblioteca a `sys.path`, y el `noqa: BLE001` lleva su motivo (el puente devuelve una clave cerrada ante
  cualquier fallo). No cambia el comportamiento.

- **Seguridad: la ventana de SELinux muestra los dominios en modo permisivo (refs #150).**
  Un dominio permisivo (`semanage permissive -l`) no se aplica aunque SELinux esté en Enforcing,
  y la ventana no lo mostraba. Ahora el botón «Comprobar dominios permisivos (autorización)»
  enseña el comando exacto, pide confirmación y solo entonces lo lee con Polkit (nunca al
  arrancar ni de forma periódica). Si hay alguno, avisa y los lista, con su origen («incluido en
  la política» o «personalizado»); si no se puede leer, muestra un aviso que empieza por «No se
  pudieron leer los dominios permisivos.» (texto neutro: la vista previa también lo usa y no pide
  autorización) y nunca «Ningún dominio es permisivo.»; un plazo vencido o una salida demasiado
  grande conservan su propio texto. La lista se desplaza en un cuadro de altura propia, así que
  hasta 1024 dominios no crean una fila cada uno. Las órdenes SELinux con autorización
  vacían también `LANGUAGE` (gettext lo lee antes que `LC_ALL` y pkexec lo conserva): las
  cabeceras de `semanage` ya no salen traducidas. Solo lee: no añade ni quita ninguno.
  Detalle en `docs/SELINUX.md`. Textos en español e inglés.

- **Seguridad: una sola petición de Polkit a la vez en toda la ventana (refs #150).** Un cambio,
  una lectura con autorización o la terminal que instala el paquete de Avisos esperan mientras
  otra operación de la ventana (SELinux, contextos, cortafuegos o esa terminal) tiene la suya
  abierta, sea cual sea la página que se vea; cada página y la tarjeta del paquete que falta lo
  dicen con un aviso. El texto de `selinux.privilege_unavailable` habla ahora de «esta
  operación». Además la ventana suelta el teclado en cualquier página mientras otro servicio tiene
  una autorización abierta (`keyboardReleased` y `WlrLayershell.keyboardFocus` en
  `SecurityWindow.qml`), para que el aviso de Polkit nunca quede tapado.

- **Escenas de pantallas (#214).** En la pestaña de uso diario del panel de pantallas se puede guardar la
  disposición actual con un nombre, listarla, recuperarla y borrarla (`scenes`, `scene-save`,
  `scene-delete` y `scene-apply` en `display_cli.py`). Recuperar una escena usa la misma validación,
  cuenta atrás y vuelta atrás que los demás cambios de disposición y nunca deja todos los monitores
  apagados; si falta un monitor encendido de la escena, se avisa y no se ordena nada. Los monitores se
  identifican por marca, modelo y serie antes que por conector (si la clave guardada cambia porque se
  conecta o desconecta un gemelo idéntico, se reconoce por el mismo conector o por un único candidato, nunca
  entre ambiguos ni con un monitor para dos entradas). «No hay escenas guardadas» y «No se encontraron
  pantallas» solo salen tras una lectura terminada. Se guardan en
  `~/.config/swayshell/display-scenes.json` con escritura atómica y nombres validados (nunca rutas), y no
  se añade ningún sondeo al arrancar. Un monitor encendido que no es de la escena se apaga al recuperarla;
  borrar y sustituir una escena piden confirmación (para sustituir, `scene-save` con un nombre que ya
  existe falla con `display.error_scene_exists`, comprobado con el cerrojo tomado, y solo con `replace`
  sustituye; el panel pregunta al recibir ese error y no según su lista, que puede estar desfasada, y
  no vacía el campo si se ha escrito otro nombre mientras se guardaba); un fallo de lectura se muestra como
  error y no como «sin escenas» (`display.error_scenes_read` si la salida no se interpreta); la lista y el
  borrado funcionan aunque falle Sway; los nombres se normalizan a NFC y admiten marcas combinantes tras una
  letra o un dígito («हिन्दी»); y la lista no se recrea si no cambia, y si se recrea con la pregunta de
  borrar abierta el teclado vuelve a ella, para no perder el foco. `scene-apply` lee la escena con el
  cerrojo de pantallas ya tomado (un `scene-save` o `scene-delete` simultáneo no aplica una versión vieja
  o borrada); la cuenta atrás pregunta por un monitor que la escena deja encendido (`lit` en `scenes`); el
  nombre se valida solo en el CLI (40 puntos de código tras NFC, sin límite de unidades UTF-16 en el
  campo); y cada pantalla del archivo exige `active` booleano. Con pruebas en
  `tests/unit/test_display_scenes.py`.

- **`ruff check tests/unit` queda limpio, con `ruff.toml` (#435).** `ruff.toml` activa E402 y E731 junto a `S`
  (la CI sigue ejecutando solo `ruff check --select S .`) para que RUF100 no marque como «no usados» los
  `noqa` que ya lleva el código, no aplica E402 a `tests/` y ordena las importaciones con una sección
  propia de ayudas de pruebas, de modo que `profile_env` se cargue antes del código del proyecto. Los
  avisos que quedaban en las pruebas se corrigen (por ejemplo, los valores mutables de clase llevan
  `ClassVar` con sus tipos) sin cambiar lo que comprueba ninguna prueba.

- **`forbidden-words` revisa archivos con bytes NUL y sus excepciones son literales (#437, #438).**
  El control de `security.yml` usaba `grep -I`, que se salta los archivos con bytes NUL: ahora los
  lee como texto (cada NUL cuenta como un carácter del token) y, para que un texto en UTF-16
  (`o\0m\0a…`) no esconda una palabra partida, falla si al quitar los NUL salen más apariciones de
  las palabras vigiladas (las dos comprobaciones) que con ellos. Los nombres de archivo salen
  siempre por una única función de saneado (ASCII, `cat -vT`) en todos los mensajes. La búsqueda
  del nombre del otro sistema alcanza a todos los archivos, imágenes incluidas; solo los tres fondos
  `assets/wallpapers/swayshell-{aurora-acantilado,aurora-fiordo,cristal-fluido}.jpeg`, y solo con
  la firma JPEG (`ffd8ff`), cuyos metadatos pueden nombrar a la herramienta que los generó, quedan
  fuera de la lista de excepciones: cualquier otra imagen, esté donde esté, se revisa como texto. Un
  archivo ilegible hace fallar el paso. Las excepciones de `test_startmenu_packages.py`,
  `test_docs_match_code.py`, `test_shell_ui.py`, `test_speed_test.py`, `Panel.qml` y la línea de
  i18n pasan de alternativas combinables a un literal por cada coincidencia real (por ejemplo, la
  coma final obligatoria en i18n), y `tests/unit/test_forbidden_words_job.py` cubre cada caso. La
  línea exacta también cuenta los NUL (un NUL al inicio de la línea de i18n ya no la deja pasar), y
  el registro del CI lleva como máximo 5 fragmentos por archivo en cada comprobación (cada uno
  puede reunir varias apariciones cercanas; más una línea `... y N mas`, donde N son los
  fragmentos restantes y no apariciones), cada uno con su etiqueta `archivo:línea` íntegra (nombre
  saneado y acotado a 200 bytes) y solo un trozo acotado (40 caracteres a cada lado) de la
  coincidencia, tanto del nombre del otro sistema como de las apariciones no permitidas de la
  lista de excepciones, con los caracteres no imprimibles escapados (`cat -vT`, que escapa también
  los bytes ≥ 0x80: el UTF-8 imprimible sale en notación `M-`, el registro es solo ASCII a
  propósito).

- **Un solo reloj para las sondas del menú Inicio (#441).** `PROBE_CLOCK_QML` y `with_probe_clock`
  (`tests/unit/probe_process.py`) reúnen en un único fragmento el reloj de las sondas: exige
  exactamente una línea `// PROBE_CLOCK` y un nombre en mayúsculas, y lo inserta en cada sonda en
  lugar de repetirlo. Todas las sondas, también la de teclado, informan `<NOMBRE>_NOCLOCK` si les
  falta `PROBE_LAUNCHED_AT` o `PROBE_LIMIT_MS`; la sonda de teclado usa `clockMissing` y
  `launchedAt`, y no queda ningún `startedAt`.

- **Límites por tiempo en todas las sondas del menú Inicio y notas de documentación (#436, #433,
  #434).** Las cinco sondas de `tests/unit/test_startmenu.py` que limitaban la espera por vueltas
  ahora la limitan por tiempo (75 s), y esos 75 s, como los 100 s de la prueba del teclado, se
  cuentan desde el arranque de `qs` y no desde la primera vuelta; cada límite interno queda por
  debajo del tiempo máximo exterior de su prueba (90 s y 120 s), así que el fallo conserva el estado.
  La sonda Crystal de `tests/unit/test_startmenu_crystal.py` pasa de 70 vueltas a 7 s desde el
  arranque de `qs`, con límite exterior de 15 s. El límite y el tiempo máximo de cada prueba son
  constantes compartidas (`PROBE_LIMIT`, `PROBE_TIMEOUT`); si a una sonda le falta
  `PROBE_LAUNCHED_AT` o `PROBE_LIMIT_MS`, sale con `Qt.exit(1)` y un mensaje en vez de quedarse sin
  límite, y `probe_clock` tiene pruebas en `tests/unit/test_probe_process.py`.
  `tests/unit/test_startmenu_crystal.py` aclara que `pinnedRows === expectedRows(view)` solo
  comprueba coherencia, `docs/STARTMENU.md` dice que las fuentes y tamaños mayores «pueden reducirlas
  a dos» y `docs/DISENO-SELINUX-FIREWALL.md` vuelve a partir a 80 columnas un párrafo de 81.

- **Excepciones de `forbidden-words` por coincidencia (#428).** El control de `security.yml` ya no
  exceptúa archivos enteros: cada archivo de la lista declara la expresión de las únicas
  coincidencias legítimas (por ejemplo, nombres de paquetes, la acción de análisis fijada por SHA,
  direcciones de sitios e instaladores oficiales, servidores de DNS y de la prueba de velocidad, o
  el aviso de una licencia) y cualquier otra palabra vigilada falla, también en esos archivos.
  `tests/unit/test_forbidden_words_job.py` ejecuta el script del CI sobre árboles temporales y
  comprueba que una palabra nueva en un archivo exceptuado falla.
  El propio `security.yml` ya no está exento: escribe las palabras con corchetes para no
  encontrarse a sí mismo.

- **Prueba del menú Inicio limitada por tiempo (#418).** `tests/unit/test_startmenu.py` limitaba la
  espera por número de vueltas del temporizador, y ese límite podía agotarse cuando los procesos
  auxiliares tardaban. Ahora limita por tiempo (30 s sin cambiar de fase y 100 s en total). La
  prueba no depende de las aplicaciones instaladas: usa `XDG_DATA_HOME` y `XDG_DATA_DIRS`
  temporales y «rustdesk» viene de sus propios datos. Si vuelve a fallar, el mensaje indica el estado
  de carga de mantenimiento y aplicaciones.

- **Siete fallos del instalador (#411).**
  - El acceso por consola en `tty1` ya no se ofrece cuando `login_profile()` está vacío (fish,
    tcsh, nu…): el instalador no pasa `--tty-login` a la ventana y, en modo terminal con entrada
    interactiva y sin gestor de pantalla, avisa con el nombre de la shell
    (`install.tty_login_unsupported`) en vez de omitirlo en silencio.
  - Desinstalar retira `~/.config/xdg-desktop-portal/sway-portals.conf` si es un archivo normal
    idéntico a `config/sway-portals.conf` y el enlace `app` es de esta copia o no existe
    (`install.portal_removed`; en la previsualización, `install.dry_uninstall_portal`). Con `app`
    de esta copia o sin `app`, un archivo editado o enlazado se conserva y se avisa
    (`install.portal_kept` / `install.dry_portal_kept`). Si `app` existe y no es el enlace de esta
    copia (otra copia, un archivo o directorio normal o un enlace roto), se conserva y entra en
    `install.blocks_kept` / `install.dry_blocks_kept`.
  - `install.log` ya no se trunca: cada ejecución añade una cabecera con la fecha
    (`install.log_header`) y, pasado 1 MiB, el registro anterior pasa a `install.log.1`.
  - `edit_sway`, `edit_login` y la recarga de Sway usan el `python3` validado (≥ 3.11) y no el
    primero del `PATH`.
  - `is-arch`, `installer-arch`, la siembra de `default_apps.py` y la instalación de `mise`
    también ejecutan Python con `-I`; `shell/modules/startmenu/default_apps.py`
    cambia su ruta de importación en consecuencia.
  - Las unidades `sway-bar.service` que instalaban las copias anteriores al cambio de nombre
    (rutas `%E/sway-bar/app`) se reconocen como propias (`LEGACY_UNIT` en
    `lib/swayshell/units.py`, con sus SHA-256) y se retiran sin dejar dos barras; las editadas
    conservan su copia `.swayshell.bak`. Las pruebas usan ya el contenido real de esas unidades.
  - `bootstrap.sh` rechaza ejecutarse como root en el idioma del sistema (antes solo en español);
    se añade una prueba para `en@*` en ambos scripts (la regla ya lo cubría).

- **El panel de pantallas ajusta el brillo de cada monitor (#214).** Cada monitor activo tiene un
  control de brillo en sus ajustes. El portátil usa `brightnessctl` y los monitores externos usan
  DDC/CI con `ddcutil` (repositorios de Fedora), sin root ni cambios de grupos: si el usuario no
  puede abrir `/dev/i2c-*`, falta una herramienta, el monitor no admite DDC/CI o no se encuentra su
  bus, el control queda desactivado y dice la razón, sin intentar elevar permisos. El brillo se
  consulta al abrir el panel y cuando cambia el conjunto de monitores activos, nunca al arrancar.
  Los subcomandos `brightness` y `brightness-set` de `display_cli.py` lanzan los programas sin
  shell, con tiempo máximo y con el dispositivo, el bus y el porcentaje validados. `ddcutil` se
  ofrece como paquete opcional en el instalador (Fedora y Arch); tras instalarlo hay que reiniciar
  el equipo (su módulo `i2c-dev` y su permiso sobre los buses se aplican al reiniciar), y los
  textos del panel lo dicen. Una lectura no pisa lo recién escrito (escritura y lectura no se
  solapan), el brillo mínimo por DDC/CI nunca es 0, solo cuentan los buses i2c de la tarjeta de
  vídeo y `brightness-set ddc` rechaza un bus que no lo sea antes de lanzar `ddcutil`, cada panel
  interno usa su propia retroiluminación (el que no la tiene queda sin control, y la predeterminada
  solo vale con un único panel y ninguna retroiluminación ligada a un conector)
  y cambiar un monitor por otro en el mismo conector vuelve a leer el brillo. Una escritura
  correcta no repite la lectura (incluye `ddcutil detect`, hasta 20 s): se muestra el porcentaje
  que devuelve la escritura. Un fallo de lectura se dice como tal en vez de culpar al monitor
  (también si fallan `ddcutil detect`, `getvcp` o `brightnessctl`: estado `error`), salvo que
  `getvcp 10` responda `Unsupported feature code` (cualquier otra respuesta es `error`, y una
  escritura `setvcp` que sale con error siempre falla) o que no haya ninguna retroiluminación
  en `/sys/class/backlight` (`unsupported`); el fallo de una escritura sale solo
  bajo su monitor y un bus denegado de un monitor concreto sale como acceso denegado; la clase
  PCI de vídeo sigue la regla `udev` de `ddcutil` (`0x03*` en cualquier ancestro).

- **Tamaño del texto de la interfaz ajustable (#214).** Ajustes → Pantalla ofrece 100 % (por
  defecto), 115 %, 130 % y 150 %, también con `swayshellctl appearance textScale <valor>`. Se guarda
  en `textScale` de `config.json` (validado como entero entre esas opciones), se publica en
  `resolved.json` y escala `Theme.bodyFontSize` y `Theme.labelFontSize`, de las que cuelgan los
  paneles y los menús, en todos los temas y al instante: los menús de Eleven y Crystal, la paleta de
  búsqueda y los paneles de la barra crecen con él (hasta el tamaño de la pantalla) y las teselas y
  filas de esos dos menús se dimensionan desde la altura real de la línea. La altura de la barra no
  cambia. El mismo valor fija el `text-scaling-factor` de GTK con `scripts/gtk-appearance.py`
  (quinto argumento, validado antes de cualquier efecto), pero solo mientras `config.json` declara
  `textScale` (la primera vez que se cambia): sin él no se toca el ajuste de `gsettings` del
  usuario. Las aplicaciones Qt, la ventana de autenticación de Polkit (proceso aparte) y el tema de
  foot que usa la terminal del atajo (`pixelsize=14`) conservan su tamaño. «Por defecto» lo
  restaura. Desinstalar no toca `gsettings`: el factor se queda como estaba (véase `docs/TEMAS.md`
  para llevarlo a 1.00 o al valor del sistema, no al que había antes). Los paneles de Bluetooth,
  procesador, gráfica, memoria, temperatura y pantalla, la vista de tareas y los campos de texto se
  dimensionan con `Theme.scaled()`, y las terminales flotantes temáticas usan `Theme.bodyFontSize`
  (de 13 a 20 píxeles); el porcentaje de batería de la barra de Eleven y Crystal sigue a la altura
  de la barra y no crece. Un `resolved.json` anterior sin `textScale` se regenera y uno con un valor
  no válido usa 100 con un aviso, sin descartar el resto. No añade sondeos al arrancar. También
  corrige la prueba del menú Crystal, que fallaba según el equipo: la métrica de la fuente
  sans-serif cambia de uno a otro (línea de 18 px en CI, 15 en local) y con la primera, tres filas
  de anclados necesitan 545 px, hay 539 y el menú muestra dos, que es lo correcto. La prueba exigía
  tres filas fijas; ahora calcula las esperadas a partir de las alturas medidas.

- **El cortafuegos muestra y abre los puertos reales, avisa de más cambios peligrosos y fija el
  idioma en todos los caminos (#409).** (1) Los atajos de servicios (Samba, VNC, Syncthing, mDNS,
  DNS…) enseñaban un solo puerto y `ufw` abría solo ese, mientras que los servicios de `firewalld`
  abren varios. Ahora la lista muestra todos los puertos de cada servicio, con su destino cuando lo
  limita (mDNS: 224.0.0.251 y ff02::fb), y las reglas que se reconocen como abiertas son las que de
  verdad lo cubren. En `ufw` los servicios de un solo puerto se ofrecen tal cual y, de los que
  tienen varios, solo DNS y VNC (este con `5900:5903/tcp`), que una única regla abre sin dejar nada
  fuera; Samba, Syncthing y mDNS se quitan de `ufw`, y pedirlos igualmente se rechaza. (2) La
  tarjeta de confirmación exige ahora la casilla de reconocimiento, con su aviso de PELIGRO, también
  al bloquear o rechazar el tráfico saliente de `ufw`, al quitar el servicio `ssh`, el puerto 22/tcp
  o un rango de `ufw` que lo contiene (`20:25/tcp`) (la rama de una regla rica de `firewalld` que lo
  permite es preventiva: esas reglas hoy no se pueden quitar desde la ventana), al mandar una zona o
  una interfaz a una zona cuyo destino es ACCEPT, y al pasarlas a `drop` o `block` (o a una zona
  cuyo destino descarta o rechaza). El destino de cada zona es el que informa `firewalld` (línea
  `target:` del listado o clave `target` de `getZoneSettings2`) y llega a la vista como
  `zoneTargets`. Los ficheros de zona solo se leen para las zonas que `firewalld` no informa; con la
  lectura autorizada por D-Bus se pide el destino de todas las zonas, también las inactivas, así que
  el aviso de destino desconocido desaparece al autorizar para las zonas cuyo destino informa
  `firewalld`. Una zona cuyo destino no se puede leer (`failed`) queda desconocida y la lectura
  sigue; si se deniega la autorización (un diálogo cerrado llega como denegado) o se agota el plazo,
  mientras se leen solo destinos, se conservan las reglas ya leídas y el resto queda desconocido,
  sin otro diálogo ni `firewall-cmd`, tampoco para la lectura permanente (`permanentLoaded` queda en
  `false`). El destino es el de ejecución: con «Permanente», el guardado puede ser otro si no se
  recargó (límite conocido). El directorio del administrador (`/etc/firewalld`, 0750 root en Fedora)
  no lo puede leer el usuario: si un fichero no se puede comprobar, el destino queda desconocido y
  la tarjeta lo avisa, sin tomar nunca el del paquete, que el administrador pudo cambiar. (3) El
  idioma no quedaba fijado en todos los caminos: `run_argv` ya pasaba `LC_ALL=C` y `LANG=C`, pero
  `LANGUAGE` lo leen `gettext` y `ufw` antes que `LC_ALL` y `pkexec` lo conserva, así que con
  `LANGUAGE=es` el estado de `ufw`, que solo se lee en inglés, se interpretaba mal. Ahora
  `run_argv`, el prefijo `/usr/bin/env LC_ALL=C LANG=C LANGUAGE=` (sin `systemd-run`) y
  `--setenv=LANGUAGE=` (con él) vacían también `LANGUAGE`, sin cambiar la acción de polkit. La
  integración continua instala `firewalld` (repositorio oficial) y la prueba de los puertos de los
  servicios con los ficheros reales ya no se omite.

- **El aviso «ocupado» del formulario de unión a una red Wi-Fi ya no oculta el error del intento
  que lo contesta (#421).** Si pulsabas Intro con el servicio de red ocupado, el formulario decía
  que estaba ocupado; si volvías a enviar justo cuando quedaba libre y la unión fallaba (contraseña
  errónea, por ejemplo), `WifiJoinForm.qml` seguía mostrando el aviso antiguo en lugar del error
  hasta que el servicio quedaba libre otra vez. El aviso se retira ahora al aceptarse el envío. La
  prueba de unión comprueba el texto del estado en el instante en que el servicio queda libre tras el
  fallo, antes de que el temporizador del formulario pudiera retirar el aviso.

- **Las pruebas de red (unión a una red Wi-Fi, servicio de red e IPv4) ya no fallan según la
  carga de la máquina (#421).**
  `test_joining_a_new_network_by_keyboard_sends_the_password_only_on_stdin` juzgaba en el tick
  siguiente que el aviso «ocupado» del formulario había desaparecido, pero el formulario lo retira
  desde un `Timer` de intervalo 0 y solo cuando el servicio queda libre: con carga el tick de la sonda
  (40 ms) llegaba antes. La sonda espera ahora a esa condición. Además, las esperas eran de tiempo
  fijo (por paso en la sonda y 20 s en total en Python) aunque cada ejecución de `nmcli` tarda más
  con carga: la sonda reinicia su espera con cada tarea del servicio y `run_in_group` acepta
  `progress`, de modo que el límite se cuenta desde el último avance (cada `nmcli` registrado) y
  solo se agota ante una ejecución detenida (tope: seis veces el plazo); si se agota, el error
  indica el tiempo transcurrido de verdad y no el plazo. Los temporizadores fijos de las sondas de
  panel y de unión (9 s desde el arranque) cuentan ahora ticks desde el último avance (un cambio de
  tarea del servicio, una fila nueva) con un tope total (el de la sonda del panel, medido con el
  reloj: 60 s), y sus procesos de Python se detienen por el último `nmcli` registrado o por un tope
  superior al de la sonda. La de 5 s (servicio sin `nmcli`) cuenta los ticks en que el servicio
  sigue ocupado, no desde el arranque, y informa tras más de 125 ticks (5 s como mínimo, el
  margen de antes), muy por debajo de su plazo de 15 s.
  Mismo origen en otras tres pruebas de red (#421): la sonda del servicio de red y la de IPv4
  (`test_processes_receive_credentials_on_stdin_and_apply_only_edited_ipv4` acababa con «Network
  test timed out at step 9 active», e `test_ipv4_saved_updates_form_immediately_and_errors_recover`
  igual) tenían 5 s en total para unas treinta ejecuciones de `nmcli`, y el subproceso 10 s: ahora el
  plazo (10 s) se cuenta desde el último avance del servicio y el del subproceso (20 s) desde el
  último `nmcli` registrado, con topes de 1500 ticks (60 s como mínimo) y 120 s. Y las sondas de
  unión pulsaban Intro con el servicio libre pero con la lectura IPv4 del perfil guardado aún
  pendiente: el temporizador del formulario IPv4 (250 ms) la lanzaba entre dos teclas, porque cada
  evento de teclado deja correr el bucle de eventos, y el Intro solo recibía el aviso «ocupado»
  (`test_the_join_form_keeps_the_notices_that_name_a_temporary_profile`, «Error: joining»). Las
  teclas se envían ahora cuando esa lectura ha terminado. En este último caso no hay defecto del
  producto: el servicio avisa de que está ocupado, como debe.

- **Con Eleven o CrystalShell y el Bluetooth suelto activado se llega a los dispositivos desde
  Ajustes rápidos (#404).** La tira de estado oculta el botón suelto de Bluetooth, pero el panel
  solo mostraba la lista de dispositivos y el emparejamiento con el módulo suelto apagado
  (`looseBluetoothOff` no miraba `stoodIn`), así que no había forma de llegar a ellos. Ahora
  también los muestra, y vuelve a leer los dispositivos, cuando la barra asigna el Bluetooth a este
  botón, como ya hacía con la red. `docs/TEMAS.md` deja de decir que `enable <módulo>` devuelve el
  botón a la barra mientras el botón de Ajustes rápidos lo sustituye, y recoge la lista de
  Bluetooth entre lo que el panel ofrece. Pruebas en `test_quicksettings.py`.

- **La tira de iconos de Ajustes rápidos aparece también con otros temas cuando el botón sustituye
  a módulos (#405).** Con la disposición Eleven o Crystal aplicada desde la terminal sobre otro
  tema (`cielo`, `retro-terminal`…), los módulos sueltos `network`, `bluetooth` y `audio` quedan
  apagados y no están ni en la barra ni en la bandeja: el botón de Ajustes rápidos mostraba el
  icono genérico y se perdía el estado de la red y del volumen. Fuera de Eleven y CrystalShell la
  tira solo existía con esos temas. Ahora el botón la activa cuando declara algún
  módulo como suyo y dibuja solo los iconos de esos módulos, para que ninguno se repita; con la
  lista vacía vuelve el icono genérico. Con otro tema declara como sustituidos los módulos que
  la bandeja conserva (el caso de un módulo guardado en la flecha) y los módulos sueltos que la
  disposición apagó (`network` sin `moduleEnabled`, `bluetooth`, `audio` o `battery` sin
  servicio) que tienen algún estado que mostrar; uno suelto que sigue en la barra no se repite.
  Lo declarado sale solo del estado del propio botón, nunca de lo que la barra le asigna
  (`stoodIn`): antes el ancho del botón dependía de esa respuesta y, en una barra estrecha, la
  barra quitaba y devolvía módulos sin parar. Para distinguir lo que apagó la disposición de lo
  que apagó el usuario, el shell lee la copia que la disposición guarda para deshacerse
  (`eleven-layout.json` o `crystal-layout.json`) con el nuevo adaptador `core/LayoutCopy.qml`
  y la expone como `services.layoutOff`: un módulo suelto que el usuario apagó antes de aplicar la
  disposición (por ejemplo la batería) ya no reaparece como icono; la copia solo guarda su estado
  entonces, así que uno reactivado después y vuelto a apagar sí se muestra. Solo se acepta una copia
  de versión 1 con `modules` como objeto; el adaptador es más permisivo que `swayshellctl`, que
  además rechaza otras claves, versiones no enteras y copias demasiado anidadas o que no son un
  archivo regular. La copia se vigila a sí misma (un `FileView` con `watchChanges`, que también ve
  el archivo creado o borrado tras arrancar porque vigila el directorio), de modo que una copia
  creada o deshecha después se nota sin reiniciar; si el directorio de estado no existe al arrancar,
  no se nota hasta reiniciar el shell. El audio se sigue mostrando aunque no haya dispositivo
  cuando lo apagó la disposición o lo lleva el botón. Los widgets de Ajustes
  rápidos, brillo, luz nocturna, energía y reloj, y también los de CPU, memoria, GPU,
  temperatura y VPN, leen sus servicios con `services?.X`, de modo que un servicio ausente (aún
  sin cargar o mientras el widget se destruye) no los rompe. Pruebas en `test_quicksettings.py`,
  `test_replaced_modules.py` (con el widget real en una barra estrecha) y `test_layout_copy.py`.

- **SELinux: ninguna regla cubre una carpeta personal entera ni nada oculto de ella, con
  ningún tipo, y «Volver a Enforcing» avisa de que dura hasta reiniciar (#407, #408).** La regla
  de etiqueta de archivo `/home/ana/.ssh(/.*)?` con `user_home_t` se aceptaba (solo se
  rechazaban los demás tipos) y, tras `restorecon`, cambiaba `ssh_home_t` y `gpg_secret_t` por
  `user_home_t`: quitaba esa protección a las claves SSH y GPG y podía romper el acceso por
  clave pública. Lo mismo ocurría con `/home/ana(/.*)?` (o `/home/ana`) y `user_home_t`: el
  `restorecon -R` posterior recorría `.ssh` y `.gnupg`. Ahora cualquier componente oculto bajo
  `/home` y cualquier carpeta personal entera se rechazan con cualquier tipo, `user_home_t`
  incluido (`selinux.home_type_refused`, también en la interfaz, las alertas y el aviso del
  texto); una carpeta personal ya tiene su etiqueta normal y no necesita regla, y una carpeta
  visible concreta (`/home/ana/web`) sigue admitida. Lo mismo vale para la carpeta personal
  de cualquier cuenta del equipo, también las de servicio como un usuario `git` con carpeta
  en `/srv/git` (según la base de cuentas, sin umbral de uid ni leer `/etc/login.defs`; solo
  quedan fuera `nobody` y los ids sin asignar, y un árbol web cuyo dueño es `root` o `apache`
  no se toma por una carpeta personal), anidada (`/home/dominio/ana`) o fuera de `/home` (`/srv/ana`), y para lo oculto que haya
  dentro: el ayudante consulta las cuentas (la base del sistema, el nombre que sugiere cada
  carpeta de la ruta y el dueño de la carpeta, para las que un servicio de directorio no
  enumera) solo al previsualizar, aplicar o revisar una regla, nunca al arrancar; compara la
  ruta y cada carpeta personal también con sus enlaces resueltos (`/home` enlazada a
  `/var/home`); con `(/.*)?` recorre además, sin seguir enlaces, las carpetas que ya existen
  bajo la base y rechaza la regla si alguna es la carpeta personal de su dueño (se detiene en
  la primera), y también si el árbol no se puede leer, si una carpeta desaparece durante el
  recorrido, si tiene más de 20000 carpetas (los archivos no se cuentan) o más de 16 niveles
  (falla cerrado, con `selinux.home_scan_refused`, que dice que no se pudo comprobar y no que
  la ruta sea una carpeta personal; en las alertas, `selinux.alert.reason_home_scan`);
  en la lista de alertas las carpetas personales se calculan una sola vez por actualización.
  El filtro de la interfaz solo aplica lo que dice la ruta y el rechazo del ayudante se
  muestra con su texto en español e inglés. Límites que quedan: una cuenta que el sistema ni
  enumera ni reconoce por ese nombre ni por el dueño de su carpeta, y una carpeta personal
  que se crea después de escribir la regla. Se retira el aviso «sobre una carpeta
  personal entera» (`selinux.ctx_access_user_home_t_over_home`), que ya no tiene uso. Por otra
  parte, «Volver a Enforcing» ejecuta `setenforce 1`, que dura solo hasta reiniciar: con
  `SELINUX=permissive` o `SELINUX=disabled` en la configuración de arranque el equipo vuelve a
  `permissive` o arranca con SELinux desactivado, y ni la confirmación ni el resultado lo
  decían. Ahora, con `configMode` en `permissive`, la confirmación
  (`selinux.enforcing_confirm_restart`) y el resultado (`selinux.enforcing_applied_until_restart`)
  lo avisan; con `configMode` en `disabled`, lo hacen `selinux.enforcing_confirm_disabled` y
  `selinux.enforcing_applied_disabled`, en español e inglés. La confirmación, además, ya no
  falla si la vista se crea sin el servicio (`selinux` nulo): lee el aviso una sola vez con
  `enforcingNoticeKey`. Documentado en `docs/SELINUX.md`
  y `docs/DISENO-SELINUX-FIREWALL.md`.

- **Avisos residentes, comprobación lenta de ejecutables e iconos con `#` o `?` (#410).** Pulsar
  una acción de un aviso residente (un reproductor con sus controles, por ejemplo) lo cerraba, al
  revés de lo que dice la especificación: ahora el aviso residente se queda hasta que lo cierras tú
  o la aplicación, y los no residentes los sigue cerrando Quickshell al ejecutar la acción. Si
  `test -x` tardaba más de 1,5 s (el sistema cargado), `LocalRunner` daba el ejecutable por ausente
  para siempre y el servicio de energía perdía Suspender, Reiniciar, Apagar e Hibernar hasta
  reiniciar el shell: ahora un plazo vencido termina la orden con error sin decidir nada y la
  próxima comprobación vuelve a preguntar. Los iconos de aviso con ruta local se codifican por
  partes (`encodeURIComponent`), así que una ruta con `#` o `?` ya no se lee como fragmento o
  consulta y el icono carga. Con pruebas que fallan sin el arreglo.
  Además, una comprobación vencida (o matada con una señal) emite `probeEnded()`: antes, quien solo
  llamaba a `check()` y esperaba `checked` se quedaba colgado, con el sondeo de gamma bloqueando el
  interruptor y el control de Luz nocturna hasta reabrir el panel, los atajos sin mostrar «no
  disponible» y el interruptor de Luz nocturna sin hacer nada. Ahora esas esperas terminan (los
  atajos avisan y el interruptor vuelve a preguntar al pulsarlo), una orden pedida mientras la
  comprobación vencida aún se cierra espera una comprobación nueva en vez de terminar sin haber
  comprobado nada (igual que un `check()` suelto en ese hueco, que antes no hacía nada y dejaba
  colgado a quien solo esperaba `checked`), y el servicio de perfiles de energía vuelve a
  comprobar su herramienta al abrir el panel y, si esa comprobación vence con el panel abierto,
  lo dice («no disponible») en vez de dejar los botones desactivados sin mensaje.

- **La sesión se bloquea antes de suspender, hibernar o cerrar la tapa (#406).** El listener
  gestionado de `swayidle` solo atendía `lock` (la orden de bloqueo de logind) y la inactividad:
  al suspender, hibernar o cerrar la tapa el equipo dormía con la sesión abierta y al despertar
  quedaba al descubierto. Ahora lleva `before-sleep` con el mismo comando de bloqueo; con `-w`,
  `swayidle` mantiene el inhibidor de retraso de logind hasta que `swayshellctl lock` retorna,
  que solo ocurre con la sesión ya bloqueada. Límite: logind no espera más de
  `InhibitDelayMaxSec` (5 s por defecto; no se toca la configuración del sistema), y el bloqueo
  puede tardar más (hasta 12 s por IPC, 3 s de confirmación y luego swaylock); pasado ese plazo
  logind duerme sin esperar. Las líneas anteriores, sin `before-sleep`, se reconocen como propias
  y se reescriben al instalar o actualizar, al aplicar un fondo y al refrescar el listener
  (`swayshellctl set screen-off`); en los tres casos se detiene el `swayidle` en marcha y se
  lanza el nuevo en la sesión. Un listener de `swayidle` del usuario se respeta y debe añadir
  `before-sleep` por su cuenta (documentado en `docs/DISENO.md` y `docs/STARTMENU.md`).
  Suspender e Hibernar del menú de energía ya no dependen de ese listener (`swayidle` es
  opcional): bloquean primero, esperan a que la sesión conste bloqueada y, si no se confirma en
  15 s, no duermen el equipo y lo avisan. No añade sondeos.

- **Las notificaciones del lanzador .exe y de la limpieza del menú ya no muestran entidades HTML
  (#403).** El servidor de notificaciones muestra texto plano (`bodyMarkupSupported: false`), pero
  `notify_failure` de `run-exe.sh` y `report` de `cleanup.py` escapaban el cuerpo como HTML: un
  nombre como `Tom & Jerry` salía como `Tom &amp; Jerry`. Ahora el cuerpo se envía sin entidades
  HTML. `notify-send` interpreta las secuencias con barra invertida (`\n`, `\\`), así que las
  barras se duplican para que el usuario las vea una sola vez: `run-exe.sh` ya lo hacía y lo sigue
  haciendo; `cleanup.py` no lo hacía (un nombre con `\n` salía como salto de línea en el aviso) y
  ahora las duplica solo al llamar al notificador, no en la salida estándar. Además `run-exe.sh`
  sustituye por `�` antes de avisar todo lo no imprimible y los caracteres de formato del nombre
  (U+202E, U+2028, los de control y los C1: la misma regla que `display_name` en la limpieza,
  sin recortar el texto), y la captura de pantalla de `scripts/sway-keys.sh` duplica las barras
  de la ruta que muestra. Las pruebas que fijaban el comportamiento erróneo
  (`test_startmenu_maintenance.py`, `test_startmenu_cleanup.py`) ahora exigen texto sin entidades
  y con las barras invertidas duplicadas.

- **Las pruebas ya no dependen del idioma heredado del entorno (#402).** Con la regla de idioma
  del sistema (#397), `test_swayshellctl_lock_invokes_ipc_and_reports_error_when_unavailable`
  fallaba si quien las lanzaba tenía `LANG=en_US.UTF-8` (esperaba «No se pudo bloquear» y salía
  «Could not lock the session.»). Esa prueba fija ahora `LC_ALL=es_ES.UTF-8`, y la ejecución de
  las pruebas (`isolate_run` en `tests/unit/profile_env.py`) quita `LC_ALL`, `LC_MESSAGES` y
  `LANGUAGE` heredados y fija `LANG=C.UTF-8`, de modo que ninguna otra prueba que arranque
  programas sin `config.json` dependa del idioma de quien las ejecuta; los procesos hijos de la
  ejecución conservan el idioma que cada prueba les da. Cubierto por
  `test_a_run_does_not_inherit_the_language_of_the_caller`; explicado en `CONTRIBUTING.md`.

- **Una sola regla de idioma cuando `config.json` falta, no se puede leer o está dañado (#397,
  #400).** Antes cada pieza decidía por su cuenta: el instalador usaba el idioma del sistema,
  pero `swayshellctl`, `sway-barctl`, las herramientas de la shell y el modo seguro usaban
  español, y la notificación de la captura, el lanzador de programas `.exe` (`run-exe.sh`) y el
  manejador de `.exe` usaban español solo si el idioma del sistema empezaba por `es` e inglés en
  los demás casos. Ahora todos aplican la regla del instalador: manda el `lang` de `config.json`
  si fija `es` o `en`; si no (archivo ausente, ilegible, dañado, o `lang` ausente o con otro
  valor, como `fr`), se usa la primera de `LC_ALL`, `LC_MESSAGES` y `LANG` con valor, inglés solo
  si es `en`, `en_*`, `en-*`, `en.*` o `en@*`, y español en los demás casos o si no hay ninguna.
  La regla está escrita una sola vez en Python (`system_language()` en `lib/swayshell/i18n.py`,
  que usa `configured_language()`), sin sondeos al arrancar; los scripts de shell la repiten
  solo como respaldo si Python falla, y `scripts/bootstrap.sh` acepta también `en@*`.
  `scripts/install.sh` ya no pasa el idioma del sistema a Python como respaldo redundante:
  `configured_language()` lo calcula igual. La shell en ejecución, con `config.json` ausente o
  válido pero sin `lang`, también usa el idioma del sistema al escribir `resolved.json`
  (`default_settings()` en `lib/swayshell/config.py`), no el `es` de `config.default.json`. La
  validación (`validate_config()`) y `resolve()` aplican la misma regla (`language_or_system()` en
  `lib/swayshell/i18n.py`): un `lang` que no sea `es` ni `en` (ausente o inválido, como `fr`) vale
  el idioma del sistema, ya no siempre `es`, igual que en `configured_language()`. El modo
  seguro usa el `lang` que fije un `config.json` que sea JSON válido o, si no, el idioma del
  sistema, y `resolved.json` vigente sigue mandando en la shell mientras sea válido.
  «Dañado» incluye un archivo que no es regular, que no es JSON ni UTF-8, que no es un objeto,
  demasiado profundo, con una clave repetida o con un número fuera de rango (`1e999`): estos dos
  últimos son JSON válido, pero se descartan enteros, también su `lang`. Un objeto legible con
  otros campos incorrectos conserva su `lang`, pero `swayshellctl` se niega a modificarlo: las
  opciones de idioma, tema y módulos de la ventana no se aplican y se arranca en modo seguro.
  Con ventana, el instalador siembra las aplicaciones predeterminadas en el idioma elegido en
  ella aunque `swayshellctl set lang` falle; sin ventana, en el configurado o del sistema.
  `swayshellctl set lang X` escribe todos sus mensajes, errores incluidos, en `X`.
  `docs/INSTALACION.md` lo describe, y hay pruebas con `config.json` dañado del instalador, la
  siembra, `swayshellctl`, el modo seguro y las notificaciones.

- **El botón único de Eleven y CrystalShell ya no pierde el Bluetooth ni el volumen (#398).** Con
  esos temas la disposición apaga los módulos sueltos `bluetooth` y `audio`, pero el botón de
  Ajustes rápidos solo dibujaba red, volumen y batería: el Bluetooth desaparecía de la barra y el
  volumen, también cuando no había dispositivo de salida. Ahora el botón dibuja red, Bluetooth,
  volumen y batería, en ese orden y cada icono una vez, con la condición de su módulo suelto:
  Bluetooth con el servicio disponible, y volumen con el servicio de audio disponible y su icono
  (el de salida ausente si no hay salida). El Bluetooth entra en el recuento de iconos, en los
  módulos que el botón sustituye (`replaces`, que fija el ancho y el desbordamiento de la barra) y
  en la descripción, donde el Bluetooth dice si está activo o inactivo solo cuando el servicio ya
  lo ha leído (nunca lo supone). El volumen sin salida lo dice («Sin dispositivo») en vez de un 0 %. No añade
  sondeos: usa los servicios que los controles ya cargaban. El servicio de audio trata como sin
  salida (y sin micrófono) el dispositivo ficticio `auto_null` que PipeWire pone cuando no hay
  otro, en el origen: el icono, la descripción y el porcentaje del módulo suelto, del botón único
  y del panel de audio muestran el icono de salida ausente (la X) en vez de un altavoz normal. Ese
  dispositivo ficticio tampoco se ofrece como salida ni como entrada elegible en ningún panel, y
  ni el clic central ni la rueda del módulo suelto y del botón único actúan sobre él.

- **Desinstalar retira la asociación de los `.exe` y su generador de miniaturas
  (#374).** `scripts/install.sh --uninstall` nunca llamaba al controlador de
  programas de Windows, que solo sabía instalarse: el lanzador
  `swayshell-run-exe.desktop`, el generador `swayshell-exe.thumbnailer` y la
  entrada de la lista de aplicaciones predeterminadas quedaban para siempre.
  `exe_handler.py` admite ahora `uninstall` y el instalador lo ejecuta como
  último paso. Quita el lanzador y el generador que son de swayshell, solo
  nuestra entrada de los tipos `.exe` y `.msi` en la lista de aplicaciones
  predeterminadas (de todas las que existan: cada `<escritorio>-mimeapps.list`
  según `XDG_CURRENT_DESKTOP` y `mimeapps.list`) y las copias antiguas del
  script y del lanzador que lleven la marca de swayshell. Conserva, avisando por
  el error estándar con la ruta, un lanzador que no es nuestro (o un enlace o
  una carpeta en su lugar) y un generador de otra copia o ruta, modificado, o
  que es un enlace o una carpeta; con el lanzador conservado quedan también las
  listas y las copias antiguas. Una lista que es un enlace o no es un archivo
  normal no se edita: el paso falla y lo avisa, pero la desinstalación continúa
  y termina bien, y las demás se limpian. No toca la marca de «desactivado». Si
  la carpeta de datos o la ruta de esta copia no es válida, avisa de que no
  pudo comprobar el generador y no lo quita; si la carpeta de configuración
  es un enlace, no es una carpeta o no se puede abrir, no toca el lanzador,
  la lista ni las copias antiguas, pero intenta quitar el generador. Si
  falla `update-desktop-database` tras borrar el lanzador, quita igualmente
  las copias antiguas. Cuando no puede completar el paso avisa de que no
  pudo retirarlo del todo, y la desinstalación continúa sin terminar con
  error por ello. `--dry-run` solo anuncia el paso si hay algo que quitar
  (`exe_handler.py uninstall --check`); si no puede comprobarlo, porque la
  desinstalación real también fallaría, avisa de ello en lugar de prometer una
  retirada. Un fallo al editar `foot.ini` no impide retirar el controlador
  (la desinstalación termina con error después). Si `~/.config/swayshell/app`
  apunta a otra copia (o es un archivo, un directorio o un enlace roto), el paso
  se omite, también en `--check` y `--dry-run`: el lanzador nombra el script
  de la copia que lo instaló y sus entradas de las listas son de esa copia,
  que sigue instalada. Nuevas pruebas con perfil aislado cubren el controlador
  y el instalador, y `docs/INSTALACION.md` lo describe.

- **Contraste del editor de la barra y de los botones de la barra (#150).** Un módulo del editor
  de la disposición de la barra bajo el ratón o con el foco se pinta con el acento sólido y su
  tinta propia (antes `muted` o `text` sobre el acento translúcido, de 1:1 a 3:1). Un botón de
  la barra con el ratón o el foco conserva su tinta de estado (aviso, crítico, urgente, acento)
  o la atenuada donde esta mantiene 4,5:1 sobre su relleno (`muted` daba 3,55:1 en Eleven y
  3,9:1 en Cielo oscuro incluso con la barra opaca); donde no, escribe con el primer plano de la
  barra y dibuja bajo el texto una marca cuya forma distingue el estado sin depender del color:
  línea simple (aviso, urgente), doble (crítico) o un punto (acento de un estado vivo, como el
  túnel VPN activo). La tinta atenuada y el acento fijo del botón de inicio y del menú del
  sistema no llevan marca, porque una línea se leería como énfasis; bajo el ratón su texto toma
  la tinta normal de la barra si la suya no se lee. Una tinta transparente, la del glifo que
  oculta Ajustes rápidos con sus iconos de estado, sigue transparente. El módulo del editor con
  el foco dibuja además un borde con su tinta, para distinguirlo del ratón. La documentación
  separa las cifras de **Auto** de la barra (40 % y 70 %) y de los paneles (20 % y 28 %).

- **Contraste de los temas y de las pantallas de seguridad (#150).** Una revisión midió
  contrastes por debajo de los umbrales (4,5:1 texto, 3:1 no texto). El tema `cielo` oscuro
  usaba `#e81123` (crítico), `#0078d4` (acento) y los acentos con nombre naranja `#f7630c` y
  púrpura `#b146c2`, todos bajo 4,5:1 sobre sus fondos: pasan a `#ff6b6b`, `#3b9eea`,
  `#f96f1c` y `#d070e0` (el claro no cambia). Las tintas de estado se afinan (`statusGood` y
  `statusWarn` más oscuras sobre fondo claro, `statusBad` más pálida sobre fondo oscuro y
  más oscura sobre claro) para leerse a 4,5:1 también sobre el cristal de CrystalShell con un
  escritorio negro o blanco detrás. El estado del cortafuegos usa `statusGood`/`statusWarn`
  (antes acento y crítico; «sin regla explícita» ya no se pinta de rojo) y todos los avisos de
  Cortafuegos y SELinux usan `statusWarn` en lugar de mezclarlo con `Theme.warning`. Las
  tarjetas de SELinux mientras se consulta ya no bajan la opacidad de todo, texto incluido:
  solo se atenúa su fondo y una nota lo indica («Leyendo el estado de SELinux…» en el
  resumen, «Leyendo los booleanos de SELinux…» en Booleanos, que la muestra también sobre la
  lista anterior). El borde de las tarjetas de seguridad pasa de un `muted`
  casi transparente (1,05–2,29:1) a `Theme.muted` opaco (≥3:1 en todos los temas), sin
  cambiar el estilo. La prueba de contraste cubre ahora todos los `themes/*.json`, claro y
  oscuro, acento automático y con nombre, el borde de las tarjetas, las tintas de estado y
  el cristal de CrystalShell en el peor caso (escritorio negro o blanco), con los umbrales
  4,5 (texto) y 3 (no texto). Además, la transparencia de los paneles (máximos fijos: cristal 25 %,
  transparente 32 %) ya no puede bajar el texto de 4,5:1 sobre un escritorio blanco o negro en ningún tema, en
  claro ni en oscuro: `Theme.transparencyLimit` aplica el tope que cada tema aguanta
  (`Theme.glassContrastLimit`, que comprueba tintas, acentos y el texto de los rellenos de acento
  sobre el panel, una tarjeta y un relleno interno), así que el deslizador de Paneles y el
  porcentaje guardado se recortan a él. La barra tiene su propio tope (`Theme.barContrastLimit`:
  tintas, acentos, el relleno de acento con su texto y el resalte al pasar el ratón), de modo que
  también cumple 4,5:1 sin depender del desenfoque. En los temas incluidos el tope queda entre
  el 2 y el 12 % en los paneles y entre el 2 y el 24 % en la barra, por debajo de los máximos
  fijos (cristal 25 %/80 %, transparente 32 %/100 %), que por eso no se alcanzan y dejan
  cristal y transparente con el mismo tope; el 16 % automático de CrystalShell y el 40 %/70 %
  de la barra se recortan igual. Si el tope de un tema es 0, el
  deslizador de Apariencia queda desactivado y la nota nueva `startmenu.transparency_unavailable`
  (es y en) explica por qué. La prueba recorre todos los temas, claro y oscuro, y comprueba ambos
  topes contra una comprobación independiente. La línea que separa la barra lateral de la ventana
  de seguridad usa `Theme.muted` opaco (antes un `muted` al 30 %), y las etiquetas de los espacios
  de trabajo vacíos y de los módulos inactivos del editor de la barra ya no se desvanecen (0,45 y
  0,60 de opacidad bajaban el texto de 4,5:1): se distinguen por la tinta `Theme.muted`.

- **Volver a ejecutar `bootstrap.sh` ya no pasa una instalación estable a `main` (#377).**
  Sobre una copia Git, el bootstrap avanzaba siempre a `origin/main` e ignoraba
  `updateChannel` (y el canal `stable` por defecto), de modo que una instalación en un
  release publicado, o la adoptada por `install.sh` desde un clon de versión, acababa en
  desarrollo. Ahora lee el canal con las mismas reglas que `swayshellctl update`: en
  `stable` avanza solo hasta el `vX.Y.Z` publicado más alto (comparado como números; solo
  cuentan los tags exactos `vX.Y.Z` sin ceros iniciales: `v1.2.3-rc1` o `v01.2.3` se
  descartan), deja intacta una copia que ya va por delante y se detiene si la historia local
  se ha desviado o no hay releases; en `main` sigue avanzando por avance rápido a `main`
  (con la misma distinción de fallos de Git que en `stable`), y un canal inválido se rechaza
  antes de tocar la copia. Una copia superficial (`--depth 1`) que no avanza por avance
  rápido ya no se da por «por delante» sin más: el bootstrap trae la historia de `main` y
  del release (solo en ese caso) y comprueba que el release está en la historia de la copia;
  si `main` se reescribió y el release se publicó sobre la nueva historia, se detiene como
  desviada. `--dry-run` lee y valida el canal y nombra canal y destino (y qué pasa con una
  copia por delante o desviada), sin consultar la red. El release se trae a una referencia
  privada (`refs/swayshell/release`), forzada: un release reescrito se sustituye y un tag
  local del mismo nombre no se sobrescribe. Un fallo de Git al comprobar el avance rápido, o
  al comparar una copia completa con el release, se indica como fallo, no como desviación;
  en `main` igual: solo el estado 1 de `git merge-base --is-ancestor` es una desviación, y
  cualquier otro (como el 128 de un error fatal) se indica como fallo de Git al comparar la
  copia con `main`. Si no se puede traer `main` del origen, se detiene con un mensaje y no
  se toca la copia. A diferencia de `swayshellctl update`, que descarta los tags que no
  apuntan a un commit y toma el más alto del resto, el bootstrap toma el más alto y, si no
  es un commit, se detiene: es lo más seguro, porque nunca se conforma con un release
  anterior al publicado. Nuevas pruebas, con perfil aislado y Git real contra un origen
  local, cubren ambos canales, el orden numérico, la copia por delante (superficial o
  completa), la desviación (también la superficial), la ausencia de releases,
  `XDG_CONFIG_HOME`, el canal inválido, el release reescrito, el tag que no es un commit, el
  fallo de la consulta de releases, el fallo al traer `main`, los fallos de Git al comparar
  (en ambos canales, distinguidos de la desviación), el tag local intacto y `--dry-run` (con
  y sin canal válido, sin tocar la red).

- **Desinstalar desde una copia ya no retira las unidades ni los bloques de otra, y avisa de un `foot.ini` enlazado cuyo `include=` quedaría sin tema (#378).**
  `scripts/install.sh --uninstall` retiraba `swayshell.service` y `swayshell-polkit.service`
  si coincidían con las publicadas, aunque el enlace `~/.config/swayshell/app` apuntara a
  otra copia del repositorio, y quitaba además los bloques de autoarranque de Sway y de
  login. Ahora, si `app` existe y no es un enlace a esta copia (otra copia, un archivo o
  directorio normal o un enlace roto), conserva las unidades y los bloques, y con ellos los
  enlaces `~/.local/bin/swayshellctl` y `~/.local/bin/swayshell-keys` que esos bloques llaman
  y el tema de Foot (`swayshell-theme.ini`, `foot.ini` y su línea `include=`), que antes se
  borraban. El aviso (también en `--dry-run`, con textos es/en) dice por qué y cómo terminar:
  desinstalar desde la copia a la que apunta `app` o, si ya no existe, borrar `app` y repetir
  `--uninstall`; el aviso de las unidades recupera además el motivo de que tengan cambios
  tuyos o sean un enlace. Pruebas con un perfil aislado instalan una copia, sustituyen `app`
  por un enlace a otra copia, un archivo normal, un directorio o un enlace roto, y
  comprueban en cada caso, con y sin `--dry-run`, que unidades, bloques, enlaces y Foot
  quedan intactos; otra prueba borra el enlace roto y comprueba que la segunda desinstalación
  lo retira todo. Un `foot.ini` que sea un enlace simbólico (por ejemplo a tus dotfiles)
  nunca se borra ni se edita. Si el tema ya no existe y el enlace, legible, conserva su
  línea `include=`, se avisa por la salida de error (`install.foot_link_include`) para que
  la quites a mano. No hay aviso si el enlace está roto o no se puede leer, no contiene esa
  línea o el tema se conserva. El `--dry-run` no muestra ese aviso: anuncia foot con un
  texto general. Si un `foot.ini` no se puede editar, la desinstalación falla y se
  conservan él y el tema de foot, para que su `include=` no apunte a un tema borrado.
  Antes ya se ha retirado lo que corresponde de las unidades, los bloques de Sway y del
  perfil de inicio y los enlaces `app`, `cli` y `keys`: corrige el problema y repite
  `--uninstall`. Una prueba hace la desinstalación completa en un perfil aislado, primero
  con la edición fallando y luego con éxito.

- **La actualización con Git ignora los atributos y las exclusiones del usuario (#376).** El
  Git de la actualización del menú no fijaba `core.attributesFile` ni `core.excludesFile` y
  conservaba `XDG_CONFIG_HOME`, de modo que un `~/.config/git/attributes` con `eol=crlf`
  reescribía los scripts con CRLF al actualizar. Ahora ambos apuntan a `/dev/null`. El
  instalador (`scripts/install.sh`), al adoptar una copia hecha en una etiqueta de versión,
  aísla también Git (sin atributos, exclusiones, `fsmonitor` ni objetos de reemplazo) y, como
  `scripts/bootstrap.sh`, solo acepta en `.git/config` los mismos ajustes que la actualización
  del menú (`CONFIG_KEYS` y `BRANCH_KEY` de `lib/swayshell/shell_update.py`, p. ej.
  `user.email`, `branch.<x>.merge` o `extensions.refstorage`, que ya no dan un aviso falso;
  `core.filemode`, `core.autocrlf`, `core.eol`, `core.ignorecase`, `core.symlinks`,
  `core.hooksPath` y `core.fsmonitor` se anulan con `-c`), sin `commondir`, `info/grafts` ni
  `info/attributes`. Lee `.git/HEAD` en bruto y no hace nada, ni avisa, si la copia ya está en
  una rama (el respaldo `reftable` escribe siempre un `HEAD` simbólico de relleno,
  `refs/heads/.invalid`, que no indica nada: en ese caso decide Git); si no, lo comprueba antes
  de ejecutar ningún otro comando de Git y, si no se cumple, avisa (con un mensaje propio, que
  no manda ejecutar Git a mano) y no toca la copia. Si `.git/HEAD` existe pero no se puede
  leer o está vacío, avisa con un mensaje traducido en lugar de dejar pasar el error del
  shell. Nuevas pruebas, con un perfil aislado, comprueban la actualización con atributos
  CRLF, el aislamiento de Git en el instalador y en `scripts/bootstrap.sh` (todas las
  anulaciones `-c` en cada llamada), que ambas listas coinciden con la de Python y que cada
  clave tiene su caso de aceptación (la de `core.hooksPath` en el instalador y la de
  `core.fsmonitor` en el bootstrap solo afirman que el gancho no se ejecuta después de
  comprobar que Git sin aislar sí lo ejecuta con esos mismos comandos), el rechazo de
  ajustes locales como `core.sshCommand` también en el bootstrap, la adopción de una copia
  con `reftable`, el `HEAD` de relleno y el `HEAD` ilegible o vacío, y que un archivo
  ignorado solo por el `ignore` del usuario sigue contando como cambio. Git no permite
  ignorar `.git/info/attributes` de la propia copia, que podría reescribir los scripts
  (`eol`, `ident`): la actualización del menú, el instalador y `scripts/bootstrap.sh` se
  niegan si existe, aunque esté vacío (con pruebas de que el bootstrap falla sin tocar la
  copia). `.git/info/exclude` no hace falta aislarlo: la comprobación del árbol ya cuenta
  como sucio cualquier archivo ignorado (salvo cachés de Python) y la fusión usa
  `--no-overwrite-ignore`.

- **El instalador habla español o inglés también sin Python (#375).** Sin Python 3.11 el
  instalador no puede cargar los catálogos y casi todos sus mensajes (dependencias que faltan,
  preguntas de instalación, uso, opción desconocida, Python necesario) salían solo en español, y
  el aviso de ejecución como root no se traducía nunca. Ahora todos esos textos se ofrecen en
  español e inglés según el idioma del sistema (`LC_ALL`, `LC_MESSAGES` o `LANG`, en ese orden de
  prioridad; `LANGUAGE` se ignora), con una única función `pick` en lugar de repetir la
  comprobación en cada mensaje. Con Python 3.11, los mensajes del instalador y el primer idioma
  que ofrece la ventana del instalador (y con él el primer idioma guardado) siguen ahora el mismo
  idioma del sistema, con la misma prioridad `LC_ALL`, `LC_MESSAGES`, `LANG`, de modo que no
  cambian de idioma cuando Python pasa a estar disponible. Esto aplica si `config.json` no existe
  o no fija `es` ni `en`; el `lang` de `config.json` del usuario sigue mandando. Nuevas
  pruebas, con perfil aislado, comprueban el idioma de los mensajes del instalador sin Python en
  el `PATH`, ese mismo idioma con Python y sin `config.json`, y la negativa a ejecutarse como root
  (esta última ejecuta solo el bloque de `scripts/install.sh` que la contiene, sin tocar el
  `PATH`); otra compara cada texto escrito en `scripts/install.sh` con su clave de `i18n/es.json`
  e `i18n/en.json`, también sin tocar el `PATH`, de modo que un texto que se desvíe del catálogo
  hace fallar la suite.

- **Se instala solo el RPM que se verificó (#381).** `dnf5` volvía a abrir por ruta, tras
  pedir la contraseña, el RPM que el programa había comprobado en un directorio del usuario,
  y `localpkg_gpgcheck` está apagado por defecto: un archivo cambiado en ese intervalo se
  instalaba sin comprobar. Ahora los RPM de ChatGPT y de umu-launcher se copian como root a un
  directorio temporal propiedad de root, se comprueba allí su SHA-256 (en ChatGPT, el que el
  programa calculó y mostró antes de confirmar; en umu-launcher, la huella fijada en el programa)
  y solo entonces los abre `dnf5`; si el archivo cambió, no se instala. La copia se hace en
  flujo, calculando la huella a la vez, sin leer el archivo entero en memoria. Un fallo de
  disco (lleno, error de entrada/salida) sale con un mensaje traducido y no con una traza como
  root; un corte de terminal, una terminación o Ctrl-C mientras se copia borran el directorio, y
  una vez que `dnf5` está instalando ni el script ni el menú lo matan: esperan a que termine
  (Ctrl-C y el corte de terminal también llegan a `dnf5` directamente, y lo que haga entonces
  depende de `dnf5` y de `rpm`). Por la misma razón, Ctrl-C con `sudo` en marcha ya no lo mata
  con SIGKILL (dejando el script de root huérfano): el programa espera a que termine y avisa de
  la interrupción, sin traza. Todo fallo de verificación (enlace, FIFO, tamaño, archivo que no
  abre, huella distinta) sale con el mismo mensaje de que el archivo cambió, uno por producto
  (ChatGPT o umu-launcher), y solo un error de disco tiene otro mensaje. El flujo de ChatGPT
  enseña el comando que se ejecuta como root antes de pedir confirmación. Lo que corre como
  root pasa a ser, además de `dnf5`, un script mínimo de Python en línea
  (`sudo -- /usr/bin/python3 -I -c …`): se ve en el comando que se revisa, y una regla de
  `sudoers` que solo permita `dnf5` ya no basta. El RPM de ChatGPT se instala
  además con `--setopt=localpkg_gpgcheck=True`, de modo que `dnf5` sigue comprobando la firma
  del archivo que abre, y con los repositorios oficiales (`--repo=`) y `--exclude=kernel,kernel-*`
  de #380. El script no se fía de nada que controle el usuario: abre el origen
  sin seguir un enlace en el propio archivo, exige un archivo regular de hasta 10 MiB (umu) o
  512 MiB (ChatGPT) (una FIFO o un dispositivo no lo bloquean ni llenan el disco), crea el
  directorio en `/var/tmp` sin mirar `TMPDIR` y le da a `dnf5` un entorno limpio (`PATH` fijo,
  y solo `LANG`, `LANGUAGE`, `LC_*` y `TERM`).
  Las pruebas comprueban los parámetros de `dnf5` y ejecutan la copia y la comprobación con un
  archivo válido, otro sustituido, un enlace, una FIFO y uno demasiado grande, y que `dnf5`
  recibe el entorno limpio y no una variable inyectada. Una señal que llega durante la limpieza
  del directorio, tras salir de la copia por un archivo distinto, ya no lo deja en `/var/tmp`.

- **Pantallas: pestañas «Uso diario» y «Ajustes» en el panel (#214).** El panel de Pantallas y teclado se
  divide en dos pestañas, manejables con el teclado: «Uso diario» (distribución de teclado, lienzo e
  «Identificar») y «Ajustes», con lo del monitor elegido: encender o apagar (nunca el último encendido, lo
  rechaza también el CLI), orientación con un icono por ángulo, resolución y frecuencia (solo los modos que
  anuncia Sway; la frecuencia, si la resolución en uso tiene varias), escala y sincronización adaptable (VRR).
  El botón de la sincronización adaptable está siempre visible, pero solo se puede pulsar si Sway informa de
  su estado; si no, o si al probarla la pantalla sigue sin activarla con todo lo demás como se pidió, queda
  desactivado, se explica y no hay error ni cambio falso (cualquier otro fallo, de otra pantalla o de otro
  campo, sí es un error y no la marca). Esa pantalla se vuelve a probar al reconectarla o al reiniciar la
  shell, y el aviso de la cuenta atrás dice a qué estado se vuelve. Encender una pantalla le busca sitio sin
  pisar a las demás, y no mueve las otras ni cierra sus huecos (una activa sin imagen cuenta como recién
  encendida). Todo cambio que pueda dejar una pantalla sin imagen conserva la cuenta atrás de 15 s, la
  vuelta atrás y el guardado. El CLI añade `vrr NOMBRE on|off`
  (con `{"ok": true, "unsupported": true}` si no se admite), el campo `vrr` de `status` y de `apply`, y guarda
  `adaptive_sync` solo si Sway lo informa; `enable`, `disable` y `vrr` aceptan el monitor mostrado. Textos nuevos
  en es y en, iconos de orientación nuevos y pruebas del CLI y del panel.

- **Discos: no se sobrescriben los cambios de `/etc/fstab` hechos mientras se espera la
  confirmación (#379).** `/etc/fstab` se leía antes de confirmar y no se volvía a comparar
  antes de instalar la versión preparada, de modo que un cambio hecho durante la espera se
  perdía. Ahora el reemplazo es un único comando ya elevado (`sudo /usr/bin/python3 -I -c`, sin
  shell) que recibe por la entrada estándar el texto leído al preparar el cambio (no la copia,
  que `sudo` crea ilegible para el usuario), compara `/etc/fstab` con él y, solo si coincide,
  lo sustituye con un renombrado atómico; las rutas van como argumentos, sin archivo que el
  usuario pueda cambiar entre la comprobación y el uso. Si difiere, se aborta sin tocar el archivo, se
  retiran el archivo preparado y el punto creado y se avisa (`FSTAB_CHANGED`, código 10,
  `startmenu.disks_fstab_changed`; el 6 sigue siendo `MNT_LINK`). Un fallo antes del reemplazo
  ya no restaura la copia (pisaría un cambio hecho entre la copia y ese paso): solo la
  restaura un fallo posterior; si no se puede retirar el archivo preparado o el punto creado,
  se avisa (`CLEANUP_FAILED`, código 11, `startmenu.disks_cleanup_failed`). El aviso de «sin
  tocar» también cubre los cambios durante los pasos previos. Las pruebas cambian el archivo
  durante la espera y tras los pasos previos, con las tres acciones (activar, reparar y
  desactivar), y comprueban que se conserva, también con un paso que falla.

- **Discos: «Reparar iconos y miniaturas» no ejecuta nada con `sudo` antes de confirmar
  (#383).** La consulta `sudo semanage fcontext -l -C -n` se lanzaba antes de preguntar,
  así que `sudo` pedía la contraseña y ejecutaba un comando con privilegios sin que el
  usuario hubiera aceptado. Ahora el terminal muestra los tres comandos, pide la
  confirmación y solo entonces lanza la consulta (tras volver a comprobar el disco);
  si hay conflicto o falla, se detiene sin cambiar nada. Las pruebas comprueban que
  cancelar, o un disco que cambia durante la pregunta, no ejecutan ninguna orden.

- **ChatGPT: la instalación del RPM se limita a los repositorios oficiales y excluye el
  kernel (#380).** El `sudo dnf5 install` del RPM de ChatGPT no restringía `--repo=` ni
  llevaba `--exclude=kernel,kernel-*` (la instalación de umu sí), así que sus dependencias
  podían resolverse desde cualquier repositorio habilitado y arrastrar el kernel. Ahora
  usa `dnf_install_context()`, añade ambas opciones y `--` antes de la ruta, y rechaza la
  instalación si los repositorios oficiales cambian tras la confirmación. Esa comprobación
  se hace también antes de descargar el RPM (hasta 512 MiB): si no hay ningún repositorio
  oficial de Fedora, muestra un aviso específico (es/en) y no descarga ni instala; si
  cambian tras la confirmación, el aviso también dice ese motivo. Nuevas
  pruebas que lo fijan y actualización de `docs/STARTMENU.md`.

- **Pantallas: se colocan arrastrando sus rectángulos en un lienzo (#214).** El panel de Pantallas y teclado
  sustituye los botones Izquierda, Derecha, Encima y Debajo por un lienzo donde cada monitor encendido es un
  rectángulo a escala de su tamaño lógico (escala y giro incluidos) que enseña solo el número de la pantalla,
  el mismo que «Identificar». Se arrastra con el ratón, con un contorno
  que muestra dónde quedará, o se mueve con las flechas del teclado; se imanta a las demás pantallas sin
  huecos ni solapes, se alinea con sus bordes y su centro, y no deja una pantalla aislada del resto. El
  lienzo tiene foco y nombre accesibles, y cada movimiento pasa por la confirmación con cuenta atrás de 15 s
  y la reversión de siempre. Solo se muestran los ajustes del monitor elegido (en el lienzo o en una fila de
  botones numerados, que también llega a las apagadas) y un botón «Identificar» muestra unos segundos un
  número grande en cada pantalla. La geometría vive en `Geometry.js`, con pruebas propias; el lienzo
  lleva el monitor a su sitio con `display_cli.py move NOMBRE X Y`, que además deja toda la
  disposición sin huecos y empezando en `0 0` (Xwayland puede fallar con coordenadas negativas) dentro de la
  misma confirmación: si se cancela o se agota la cuenta atrás, vuelven todas las pantallas que se
  movieron. `position` admite también el monitor mostrado, para no mover otro que ocupe el
  conector. Textos nuevos en es y en; se retiran los de los cuatro botones. Si el lienzo, «Identificar» o
  un botón de monitor tienen el teclado y la lectura los recrea o los oculta (por ejemplo, al desconectar
  una pantalla), el foco vuelve al mismo control o, si ya no existe, a la primera fila de ajustes, en vez de
  salirse del panel.

- **Cortafuegos: `ss` y `journalctl` se ejecutan desde rutas absolutas fijas (#297).** Las
  pestañas Conexiones y Registros buscaban ambos programas en `PATH` con `shutil.which`, de
  modo que un `ss` o un `journalctl` colocado en una carpeta de `PATH` bajo control del
  usuario podía ejecutarse en su lugar. Ahora solo se usan `/usr/bin/ss`, `/usr/sbin/ss` y
  `/usr/bin/journalctl`, como el resto de herramientas del cortafuegos y como exige
  `docs/DISENO-SELINUX-FIREWALL.md`; si ninguna existe, la pestaña indica que la herramienta
  falta. Nuevas pruebas comprueban las rutas fijas y que un programa del mismo nombre en
  `PATH` no las sustituye, y se retira la excepción de `shutil.which` de las reglas del
  proyecto. El instalador declara además el paquete que provee `ss` (`iproute` en Fedora,
  `iproute2` en Arch), con una prueba que fija ambos nombres.

- **Las pestañas de red se declaran como el resto de grupos de opciones
  (#370).** Las pestañas Wi-Fi, Punto de acceso y Cableada fijaban a mano
  `Accessible.checkable` y `Accessible.checked` sin usar `checkable`, `checked`
  ni `groupChoice` de `IconButton`, así que la pestaña actual no seguía las
  reglas del grupo de opciones. Ahora
  declaran `checkable: true`, `checked: highlighted` y `groupChoice: true`,
  igual que las del cortafuegos y SELinux. La prueba estática de grupos cubre
  esas pestañas, y otra impide que cualquier `IconButton` vuelva a fijar
  `Accessible.checkable` o `Accessible.checked` por su cuenta (el resto de
  usos de esas propiedades son controles que no son `IconButton`).

- **Pruebas: el CLI falso de las pantallas ya no deja `state.json` a medias al morir con el panel (#368).**
  `test_layout_changes_are_saved_only_after_confirming` (caso «closed while saving») volvió a fallar con
  `[] != [['save']]` tras #361. La causa no era el panel, que relanzaba el guardado: el CLI falso
  anotaba su escritura en `writes.log` *antes* de guardar `state.json`, y lo guardaba con `write_text`
  (trunca y luego escribe). El guion del panel espera a esa anotación y cierra el panel, y el panel mata
  al CLI con SIGTERM al cerrarse; con la máquina cargada la muerte caía entre el truncado y la escritura,
  `state.json` quedaba vacío y la orden que el panel relanza al cerrar moría en `json.loads` sin anotar
  su escritura. Lo mismo valía para «change in progress» y para cualquier caso con una orden en marcha al
  cerrar. Ahora el CLI guarda el estado de forma atómica (archivo temporal y `os.replace`) y anota la
  escritura después, y una prueba nueva comprueba que un CLI muerto al guardar deja el estado entero y
  la escritura sin anotar. El panel no cambia.

- **Docs: referencias de línea actualizadas en `docs/DISENO-SELINUX-FIREWALL.md` (#349).**
  Los rangos citados de `firewall.py`, `firewalld_dbus.py`, `FirewallView.qml`, `Icons.qml` y
  `FirewallService.qml` (activación, envoltorio privilegiado, órdenes `argv`, llamadas D-Bus y
  lecturas de `systemctl`) habían derivado del código; ahora apuntan a las líneas actuales y cada
  rango empieza y acaba en el límite del bloque que cita, sin líneas en blanco ni cortes a mitad
  de bloque. La prueba `test_design_line_references_point_at_the_code_they_name` lee todas las
  citas `archivo:N`, `archivo:N-M` y `archivo:N,M-K` del documento, también la forma abreviada
  `:N-M` (sin nombre de archivo, que continúa el archivo de la cita anterior, a lo sumo una línea
  más arriba), y para cada una comprueba que el rango existe en el archivo, que su primera y su
  última línea son las esperadas y que contiene el texto que nombra. Una cita sin entrada en la
  prueba, o una entrada que el documento ya no cita, hace fallar la prueba; el analizador de citas
  tiene su propia prueba (`test_design_line_citations_include_the_short_form`).

- **Los botones no disponibles se ven apagados y la casilla de riesgo del
  cortafuegos muestra su estado (#366).** `IconButton` atenúa por sí mismo,
  con `Theme.disabledControlOpacity`, todo botón con `interactive` en falso,
  salvo los rótulos que nunca fueron un control (`staticDisplay`). Se quitan
  las copias de esa misma atenuación en cada uso (cortafuegos, SELinux, red,
  formulario IPv4…), que así dejan de poder olvidarse. Solo la opción actual de
  un grupo (marcada `groupChoice`, `checkable` y `checked`) no se atenúa por
  ser la actual; una casilla o un conmutador (`checkable` a secas, como la
  casilla de riesgo, «Nueva regla» o «Reglas avanzadas» del cortafuegos) se
  atenúa igual que cualquier botón cuando no se puede usar. Los paneles de
  energía, batería (perfiles) y audio (silenciar) ya no fijan su propia
  opacidad, y los botones de módulo del editor de la barra se ven atenuados
  mientras el editor no está listo. Una prueba estática impide que un
  `IconButton` vuelva a fijar una opacidad que repita la atenuación o deje
  parecer usable un botón que no lo es, y otra que `groupChoice` falte en un
  grupo o aparezca en una casilla. La casilla «Entiendo el riesgo y quiero
  continuar» del cortafuegos muestra ahora un icono de casilla vacía o marcada
  (`checkbox-off` y `checkbox-on`, con su glifo Unicode y el de Nerd Font), no
  solo el cambio de color.

- **Cortafuegos: el identificador de una regla de `ufw` ya no colisiona ni lleva caracteres
  invisibles (#351).** El id unía destino y origen con `:` tal cual, de modo que `2001:db8::1`
  con origen `2` y `2001:db8::1:2` daban el mismo id, y los caracteres invisibles o secuencias
  de escape de esos campos entraban en él. Ahora un campo con `:` (una dirección IPv6), con
  caracteres sin limpiar o que empiece por `~` se sustituye por un resumen (digest) del original,
  como ya se hacía con el comentario. Esto cambia también el id de los rangos de puertos
  (`1000:2000/tcp`, que llevan `:`) y de las direcciones IPv6; los ids de las reglas normales
  (`22/tcp`, `Anywhere`) no cambian. Pruebas cubren la colisión, los rangos de puertos y los
  caracteres invisibles.

- **QML: un solo criterio para las firmas con valores por defecto y anotaciones de tipo (#350).**
  Varias firmas mezclan ambas cosas (`Icons.batteryIcon(percent: real, charging: bool, status = ""): string`,
  `Theme.controlFill`, `VpnService.run`, `PackageWindow.openCatalog`, `MaintenanceService.launch`,
  `NetworkService.start`, `BarDrag`, `PowerProfilesService.read`…) y la prueba de `panelhost` solo
  lo vigilaba en el menú de inicio, y con una regla más estricta de la necesaria. Lo que Qt rechaza
  («Type annotations on default parameters are not supported») es anotar el propio parámetro que lleva
  valor (`value: string = ""`); anotar los demás parámetros o el tipo devuelto es válido, y varias
  pruebas dependen de ello al extraer los métodos con `): tipo {`. El criterio queda así para todo
  el QML de `shell/` y de `tests/smoke/`: un parámetro con valor por defecto nunca se anota. Es una
  prueba preventiva: ninguna firma actual lo incumple y no se ha cambiado ninguna firma QML ni el
  comportamiento. La prueba de `panelhost` recorre todos los `.qml` (también las firmas de `function`
  y las funciones flecha, en varias líneas, con valores con paréntesis, comas o cadenas, saltando
  los comentarios, que se cierran en el primer `*/` posterior a la apertura, de modo que `/*/ x */`
  no termina en su propia barra, y reconociendo los literales de expresión regular, de modo que una
  comilla, un `/*` o una `/` dentro de `[...]` no abren una cadena ni un comentario) y otra comprueba
  con ejemplos que distingue una forma de la otra.

- **La prueba de lectura de sensores `hwmon` ya no falla al azar (#363).** La sonda de
  `test_hwmon_fileview_filter_reload_and_missing_sensor` escribía el archivo y pedía la recarga
  en el mismo instante, y muestreaba con un temporizador fijo de 250 ms, así que podía leer el
  valor viejo. Ahora la recarga se pide al terminar de guardar (`onSaved`) y cada fase espera a que
  `source.readings` refleje el valor esperado, con un número máximo de comprobaciones por fase que, si
  se agota, falla de inmediato e informa de lo que se leyó. No cambia el producto.

- **SELinux: la ventana entre la comprobación previa y `restorecon` queda fijada por una
  prueba y su riesgo residual, documentado (#292).** Entre la comprobación de la ruta
  (enlaces y montajes) y el arranque de `restorecon` siempre queda un hueco: el de `pkexec`
  al autenticar y lanzar la orden. El código ya lo estrechaba (el modo se lee primero y el
  recorrido de la ruta y la lectura de montajes van lo último, justo antes de lanzar, y otra
  vez antes del reetiquetado de una regla recién aplicada o quitada); este cambio añade la
  prueba que fija ese orden (reetiquetado recursivo y simple, alta y baja de una regla y
  solución de un aviso) y documenta en `docs/SELINUX.md` y `docs/DISENO-SELINUX-FIREWALL.md`
  lo que queda: en ese hueco, quien pueda escribir en una carpeta superior podría cambiar un
  componente por un enlace simbólico o montar algo dentro de la carpeta, porque `restorecon`
  no tiene opción para rechazarlo; aplica la etiqueta que la política da al archivo real,
  nunca una elegida por el usuario, así que lo peor es que archivos fuera de la carpeta
  pedida recuperen su etiqueta por defecto. Se descarta `restorecon -x`: en btrfs cada
  subvolumen anidado tiene su propio `st_dev` y no aparece en `/proc/self/mounts`, así que
  `-x` se saltaría esos subvolúmenes sin avisar. La orden no cambia.

- **Instalador: también se valida `XDG_DATA_HOME` (#259).** `check_destinations` comprobaba que
  configuración, estado y caché resolvieran dentro de `HOME`, pero no `XDG_DATA_HOME`, donde el
  controlador de programas de Windows escribe el lanzador (`applications/`) y el generador de
  miniaturas (`thumbnailers/`), y donde borra el script heredado (`swayshell/`). Ahora el
  instalador rechaza, antes de escribir, un `XDG_DATA_HOME` o cualquiera de esos destinos (y las
  rutas heredadas bajo `~/.local/share`) que resuelva fuera de `HOME`, y lo mismo para
  `mimeapps.list`, `sway-mimeapps.list` y `swayshell/exe-handler-opt-out` bajo `XDG_CONFIG_HOME`.
  Los enlaces que apuntan dentro de `HOME` se siguen admitiendo.

- **Cortafuegos: la lectura con privilegios da tiempo para escribir la contraseña (#294).**
  Al pulsar «Cargar reglas», firewalld puede abrir el diálogo de Polkit durante la lectura
  de detalle, pero la lectura por D-Bus tenía 8 s en total, y `firewall-cmd --list-all-zones`,
  `--list-all` y la lectura de la configuración permanente 5 s: si la contraseña tardaba
  más, la orden se cortaba, la lectura pasaba a `firewall-cmd` (otro diálogo para la misma
  contraseña) y terminaba como un fallo de lectura sin pedir la autorización de nuevo
  (`needsAuth` en falso). Ahora esas lecturas esperan hasta 45 s, como la lectura con
  `pkexec`, y solo ellas (el resto de consultas D-Bus conserva sus 3 s). Si el plazo vence
  con el diálogo abierto, la lectura se trata como una autorización pendiente: `ok` en falso,
  `needsAuth` en verdadero y el aviso de tiempo agotado, sin pasar a `firewall-cmd`. Si lo
  que vence es la lectura de la configuración permanente, se conservan las reglas en
  ejecución. Como el camino más lento del auxiliar suma ahora esas esperas, la interfaz espera
  356 s (cambio con privilegios y `status-auth`) y 477 s (cambio permanente) en lugar de 239 y
  320 s, para no matar al auxiliar antes de que pueda pedir la parada de la unidad. Pruebas:
  `tests/unit/test_firewalld_dbus.py`, `tests/unit/test_firewall_deadlines.py` y
  `tests/unit/test_firewall.py`.

- **Si no se puede leer la lista de aplicaciones, Inicio ya no ofrece instalarlas (#313).**
  Las aplicaciones que se reconocen por su acceso directo y no constan como instaladas aparecen
  como «Desconocido», sin acción, y el pie avisa del fallo; las que no tienen acceso directo que
  comprobar (como las herramientas de IA de terminal) conservan su estado, y la máquina Windows
  cuyo acceso directo la comprobación no encontró en su sitio (porque aún no se creó o porque se
  retiró) tampoco queda «Desconocida». Inicio vuelve a leer la lista cada vez que se abre: un fallo
  se mantiene hasta que una lectura termina bien. Mientras ninguna lo haya hecho, cada apertura
  deja esas filas inactivas y el pie dice «Cargando aplicaciones…» al seleccionarlas, hasta que
  responde o vence su plazo de 5 s. Tampoco se ofrece instalar esas aplicaciones antes de la primera
  respuesta (las herramientas de IA de terminal sí ofrecen Instalar). Además, un refresco pedido
  mientras otro estaba en curso ya no se pierde si vence el plazo, así que el cambio se vuelve a
  leer.

- **Las filas de catálogo esperan a la comprobación del sistema (#313).**
  Las filas de catálogo de las páginas (Instalar, Mensajería, Juegos, IA…) quedan inactivas
  mientras el sistema comprueba lo instalado, y el pie dice «Comprobando herramientas del
  sistema…» al seleccionarlas, como ya hacía la búsqueda. Si hay una acción en marcha, el pie dice
  «Procesando la configuración…» en vez de «Desconocido» o «Cargando aplicaciones…».

- **El paso de la máquina Windows de Primeros pasos respeta una lista sin leer (#313).**
  Solo cuando la lista de aplicaciones no se pudo leer, el paso aparece como «Desconocido». Antes de
  la consulta de Inicio se ofrece sin estado ni aviso; solo al elegirlo, cuando se consulta,
  queda como «Desconocido» o «Cargando aplicaciones…» (o «Comprobando herramientas del
  sistema…» si aún se comprueba el sistema), sin ejecutar nada. Si falta /dev/kvm se muestra
  ese motivo en vez de «Desconocido» y del aviso de lista no leída.

- **Pruebas: `test_layout_changes_are_saved_only_after_confirming` ya no falla de forma intermitente (#361).**
  El caso «closed while saving» (y los demás que cierran el panel con un guardado en marcha) fallaba
  a veces con `got[len(writes):] == []` en lugar de `[['save']]`. La causa no era un defecto del
  panel: el CLI falso simulaba un guardado colgado con `time.sleep(5)`. Si la máquina estaba tan
  cargada que la prueba tardaba más de 5 s en cerrar el panel, el guardado ya había acabado, el panel
  dejaba de deberlo (`saving` pasa a falso al salir el escritor) y, con razón, no lo relanzaba. Ahora
  la orden «hang» sigue en marcha hasta que el panel o la prueba la matan o desaparece el directorio del
  caso, sin plazo fijo, y una prueba nueva con reloj simulado comprueba que no acaba sola. El
  panel no cambia.

- **La prueba de la unión con el servicio ocupado ya no falla al azar (#355).** El formulario
  quita el aviso «ocupado» desde un temporizador de cero milisegundos, una vuelta del bucle después
  de que `busy` baje, y la sonda podía juzgar en ese hueco. Ahora espera una vuelta más, también
  si otra lectura vuelve a ocupar el servicio. No cambia el panel.

- **CI: las pruebas unitarias se reparten en 3 shards en paralelo (#338, #339).** La suite
  tardaba 26-30 minutos en un solo job. Ahora `.github/workflows/unit.yml` ejecuta una matriz
  de 3 shards (`unit-shard`) con la misma imagen de Fedora, los mismos repositorios oficiales,
  el usuario sin privilegios, `GITHUB_ACTIONS` y las acciones fijadas por SHA. El reparto lo hace
  `tests/ci_shards.py`: descubre los módulos `tests/unit/test*.py`, pesa los siete más lentos con
  la duración medida (`test_install` ronda los 350 s, más de la cuarta parte de la suite) y reparte el resto de
  forma determinista, de modo que cada módulo corre en exactamente un shard (cada uno unos 430 s
  estimados, en lugar de 1294 s) y uno nuevo entra solo. Un shard que no recibe ningún módulo falla
  en lugar de salir en verde. El check sigue llamándose `unit`: ahora es un resumen estable
  de los shards que falla si algún shard falla, se cancela o se omite. El límite de cada shard
  baja a 30 minutos. Una prueba comprueba que el reparto cubre todos los módulos una sola vez, que
  es estable, que está equilibrado y que el workflow y el script no pueden divergir. Además, el
  comentario del workflow dice «así» (con tilde) (#339).

- **Cortafuegos: permitir todo el tráfico entrante o usar la zona `trusted` exige una
  confirmación reforzada (#289).** Poner en `Permitir` la política por defecto del tráfico
  entrante de `ufw`, o elegir la zona `trusted` de firewalld como predeterminada o para una
  interfaz, se confirmaba con la misma pregunta que cualquier otro cambio, aunque dejan
  todos los puertos y servicios a la escucha abiertos a la red. Ahora la confirmación añade
  un aviso explícito («PELIGRO…», en español e inglés) y `Confirmar` no actúa hasta marcar
  «Entiendo el riesgo y quiero continuar»; la marca vale solo para esa acción y se borra al
  cancelar o confirmar. La casilla se alcanza también con el teclado (`Tab`, `Mayús+Tab` o `↑`
  desde los botones, y `Espacio` o `Intro`, también el del teclado numérico, la marcan o la
  desmarcan sin repetirse al mantener la tecla). Los cambios que filtran y el tráfico saliente
  se confirman como antes.

- **Cortafuegos: los textos leídos ya no conservan escapes ni caracteres invisibles (#298).**
  `sanitize_text` solo quitaba los caracteres de control, de modo que una secuencia ANSI dejaba
  su resto visible (`[31m`, o el título de una secuencia OSC) y los caracteres bidireccionales,
  de ancho cero y de formato (U+202E, U+200B, U+FEFF…) y los separadores de línea y de párrafo
  (U+2028, U+2029) pasaban a las reglas, los comentarios de UFW y las líneas no reconocidas, donde
  podían hacer que una regla se leyera distinta de lo que es. Ahora quita primero las secuencias de
  escape con lo que llevan dentro y después todos esos caracteres, además de los de uso privado
  (`Co`, p. ej. un icono de fuente), los sin asignar (`Cn`) y los sustitutos (`Cs`), sin recortar
  antes el texto cuando no hay límite, para que el aviso de «Recortada» siga siendo fiable. El
  texto de la actividad (conexiones y registros) también pierde ya U+2028 y U+2029. Una secuencia
  de cadena (OSC, DCS, APC…) sin terminar se lleva el resto del campo y ahora lo marca como
  «Recortada». Un comentario de UFW que solo tiene caracteres invisibles o una secuencia sin
  terminar sigue contando como comentario: su regla no se puede quitar ni se funde con la misma
  regla sin comentario, ni con otra cuyo comentario solo se distinga por esos caracteres. Las
  líneas de ajustes desconocidos que da D-Bus pasan por la misma limpieza.

- **Bloqueo: `id -un` ya no se ejecuta al arrancar (#323).** El nombre de usuario solo se
  necesita para verificar una contraseña, y eso exige antes un bloqueo: ahora lo lanza
  `lock()` (también el bloqueo de recuperación), antes de las comprobaciones de
  herramientas, y se relanza en cada `lock()` mientras no haya obtenido el nombre. Mientras
  esa consulta cuenta como pendiente no se verifica ninguna contraseña, para no recurrir a
  `$USER` ni `$LOGNAME`, sobre los que prima `id -un`: se avisa («Comprobando el usuario;
  vuelve a escribir la contraseña») y se descarta lo escrito, sin guardarlo. La consulta
  tiene plazo (2 s): vencido, deja de contar como pendiente y, si el proceso ya tiene pid,
  se le envía SIGKILL (si aún no lo tiene, se cancela su arranque), y la verificación
  recurre a `$USER`/`$LOGNAME` aunque el proceso tarde en morir o no muera (su salida tardía
  se ignora y, mientras siga vivo, no se relanza). Así un `id -un` colgado (NSS/sssd) no
  impide verificar la contraseña; que el desbloqueo prospere sigue dependiendo de que
  respondan las comprobaciones de autenticación. La comprobación de recuperación del bloqueo
  (`lock-state check`) se mantiene al arrancar a propósito: es de seguridad, y si el shell
  cayó con la sesión bloqueada debe volver a bloquearla sin esperar a que alguien lo pida.
  Pruebas del arranque sin `id -un`, de la recuperación al arrancar, de la verificación
  pendiente con aviso, de `id -un` colgado y de uno que sigue vivo tras el plazo.

- **Pruebas: los módulos de plazos también usan el perfil aislado (#347).** Los módulos
  `test_firewall_deadlines`, `test_privileged_timeout` y `test_selinux_deadlines` no cargaban
  `tests.unit.profile_env` antes de importar código del proyecto, que es el orden que exige
  `test_profile_isolation` (y esa prueba fallaba por ello). El riesgo real sobre el perfil
  afectaba a `test_firewall_deadlines`: ejecutado como guion, o como único módulo cargado,
  no se aislaba y podía tocar las carpetas del perfil real de quien lanza las pruebas; en un
  `discover` completo ya quedaba aislado porque otros módulos cargan `tests.unit`
  (`tests/unit/__init__.py`) antes que él; `test_privileged_timeout` y `test_selinux_deadlines`
  tampoco ponían en riesgo el perfil. Ahora cada uno carga el perfil temporal antes de importar
  nada del proyecto, como el resto de módulos de pruebas (#270).

- **SELinux: la vista previa de una solución de puerto se anula si Contextos cambia sus listas
  (#330).** La vista previa de una solución de Avisos que cambia un puerto se calcula con las
  listas de puertos de Contextos, y aplicarla reutiliza esas mismas listas. Hasta ahora solo lo
  impedían las condiciones de la vista de Avisos; ahora la ventana descarta esa vista previa en
  cuanto cambia la lista local o la de la política (se leen, se descartan o se actualizan), de modo
  que no se puede aplicar con listas distintas de las que se mostraron. Con la tarjeta de
  confirmación abierta, la vista de Avisos vuelve a pedir la vista previa con las listas nuevas
  (también si estaba rechazada), así que la tarjeta no queda sin pasos ni motivo. Una solución
  que ya se está aplicando, las de booleanos y la vuelta a Enforcing no se tocan.

- **Pruebas: ejecutarlas ya no escribe en el perfil de quien las lanza (#258).**
  Con `XDG_DATA_HOME` definida en la sesión, las pruebas del instalador reescribían el
  lanzador de programas de Windows y su generador de miniaturas, que quedaban apuntando a la
  copia de trabajo temporal. Ahora las pruebas de Python usan un perfil desechable, tanto en
  la suite completa como al lanzar un solo archivo (`discover -p` o `python3 tests/unit/…`):
  tienen `HOME` propia, no heredan ninguna variable `XDG_*` (solo se define un
  `XDG_RUNTIME_DIR` privado) ni las que llevan a la sesión (bus de D-Bus, sockets de Sway,
  PulseAudio y PipeWire, `SSH_AUTH_SOCK`, `GNUPGHOME`, `NOTIFY_SOCKET`), a Wine, a Zsh, a la
  configuración global de Git o a la carpeta de usuario de Python, y una prueba falla si algún
  módulo no aplica ese aislamiento. El perfil se borra al terminar la ejecución, también si
  una señal `SIGTERM`, `SIGHUP` o `SIGQUIT` (un tiempo máximo, un terminal cerrado,
  `Ctrl+\`) la interrumpe, y un fallo al borrarlo se muestra en lugar de ocultarse (lo
  dejan `SIGKILL` y un fallo del propio proceso, como `SIGSEGV`). Para
  borrarlo solo se abren los permisos de carpetas reales de dentro del perfil (las veces que
  haga falta, también si están bloqueadas unas dentro de otras): nunca los de
  un enlace simbólico ni los de la carpeta que lo contiene. La excepción son las carpetas
  de datos y configuración de mise (`MISE_DATA_DIR` y `MISE_CONFIG_DIR`), que siguen
  apuntando a las originales para que sus ejecutables encuentren las herramientas ya
  instaladas. Tampoco se heredan el tema ni la plataforma gráfica de la sesión, que sin
  pantalla impedían abrir la ventana de prueba del instalador. La comprobación automática
  instala ahora `xdg-utils` y `desktop-file-utils`, así que verifica también el lanzador y
  el generador de miniaturas (si faltaran allí, la prueba falla en lugar de omitirse). Un
  `ruff.toml` nuevo no aplica E402 a `tests/`, donde las importaciones deben seguir a la
  carga del perfil. El borrado del perfil funciona también con Python 3.11, el mínimo
  documentado. Quien tenga esos archivos alterados debe borrar
  `~/.local/share/thumbnailers/swayshell-exe.thumbnailer` (o el equivalente en
  `XDG_DATA_HOME`) y volver a ejecutar el instalador desde su copia instalada.

- **Un plazo agotado ya no deja viva la orden privilegiada sin avisar (#288).** En el
  cortafuegos, SELinux y el inicio automático, la unidad de usuario que lleva `pkexec`
  tiene nombre propio y `RuntimeMaxSec`; el auxiliar pide pararla si, estando vivo, vence su
  plazo o la orden se corta, pero si muere el propio auxiliar (lo mata la interfaz o se cierra
  el shell) no se pide ninguna parada y solo queda `RuntimeMaxSec`. El resultado se muestra
  como «resultado incierto»; el cortafuegos además relee el
  estado y mantiene ese aviso, salvo que la relectura confirme la regla en ejecución y
  permanente (al añadir o quitar una regla permanente se anuncia entonces como hecho). La
  parada se pide sin privilegios: no está comprobado que detenga lo que ya corre como `root`,
  y si falla, la unidad y el motivo quedan en el diario del sistema. Una señal que termina el cliente
  `systemd-run`, o en SELinux una salida demasiado grande que corta la orden, ya no se
  informa como fallo seguro sino como incierta. Tampoco un proceso auxiliar que muere o
  responde algo ilegible durante un cambio (el cortafuegos relee además el estado y mantiene
  el aviso), y un fallo al leer el estado del inicio automático ya no tapa el resultado del
  cambio. En SELinux, una respuesta de éxito que no lleva la clave del cambio hecho se trata
  igual que una ilegible: se muestra como resultado incierto («interrumpido») y no como
  fallo al aplicar (lo que no ofrece repetir el cambio en la terminal). En el cortafuegos,
  un proceso que rechaza la señal ya no retiene la respuesta. La interfaz espera ahora al
  auxiliar lo que este puede tardar, no solo tras su plazo de escritura: el cortafuegos
  detecta cuál usa en cada lectura (21 s), pregunta si el motor arranca al iniciar (5 s,
  también en cada lectura), llama a D-Bus, lee el estado, y cada orden
  privilegiada que vence suma 14 s (recoger al cliente cortado, parar la unidad y recoger
  esa orden; 20 s en SELinux). Esa suma es de 236 s en el camino más lento de un cambio no
  permanente y de 317 s en uno permanente; la interfaz espera 239 y 320 s, 3 s más para
  arrancar el auxiliar, en lugar de los 75 y 160 s anteriores, que no lo cubrían, para que
  llegue a pedir la parada. En SELinux la espera también suma las lecturas del modo
  (`getenforce`, hasta 10 s) que preceden a cada paso: una regla con reetiquetado espera
  500 s (510 s al eliminarla) y el arreglo de una alerta con regla de archivos 505 s, no
  los 470 y 475 s que quedaban por debajo de lo que el auxiliar puede tardar. Pruebas
  nuevas suman esos peores casos con las órdenes que el código ejecuta, también las rutas
  de firewalld y SELinux que antes solo se calculaban a mano. El diario dice «output
  truncated» cuando la parada de SELinux escribió demasiado, y no «could not run». El
  inicio automático avisa de fallo, no de resultado incierto, cuando falla antes de
  lanzar nada; un error inesperado después de lanzar la unidad (también al avisar de que no
  se pudo parar) da resultado incierto, no fallo. Abrir la pestaña de conexiones o de registros mientras
  se resuelve un cambio ya no cancela la relectura ni borra el aviso: esas listas esperan a
  que termine y no lo quitan.

- **CI: el job de pruebas unitarias admite hasta 60 minutos (#336).** La suite ya tarda entre
  26 y 30 minutos y el límite de 30 del job `unit` en `.github/workflows/unit.yml` la
  cancelaba al rozarlo. Se sube a 60 minutos, que sigue cortando un panel colgado mucho antes
  que el límite de GitHub (6 h).

- **La consulta NVIDIA ya no se salta tics (#278).** Los tics del temporizador se desvían
  (unos 250 ms con 5 s, hasta un 5 % del intervalo) y la consulta, que exige como mínimo 5 s
  o el intervalo entre dos, esperaba al tic siguiente (5 s pasaban a 10 s, y con
  1 s un tic a los 4,95 s pasaba al siguiente, a unos 6 s). Ahora el tic admite una
  tolerancia del 10 % de la espera (500 ms con 5 s, 1 s con 10 s) y el periodo real es el
  configurado; cualquier otra petición (p. ej. volver a declarar NVIDIA) sigue exigiendo la
  espera entera.

- **Cortafuegos: la terminal comprueba sus argumentos y muestra el error (#295).** El
  reintento en terminal rechaza, antes de ejecutar nada, un idioma, una acción o un número de
  argumentos no válidos y lo dice. Cuando un cambio o **Recargar** fallan, además del
  mensaje enseña la salida del comando que falló, y ya no termina en silencio si no pudo
  leer las reglas. La ventana muestra lo mismo bajo el mensaje de error, también al fallar
  la lectura privilegiada de `ufw`: la segunda causa llega aparte, traducida, y el resto es
  la salida del comando en una sola línea y sin caracteres de control. Ya no incluye la
  palabra «timeout», ni una clave sin traducir, ni el texto fijo en inglés de D-Bus, ni el
  de un `OSError` cuando el comando no pudo arrancar; usa la salida de error y, si está
  vacía, la estándar.

- **Cortafuegos: la terminal solo acepta lo que la ventana envía a su backend (#295).** Una
  vez detectado el backend, `firewall_cli.py --terminal` rechaza con «La acción solicitada
  no es válida» (código 2) las acciones del otro (`set-policy` y `remove-rule` solo con
  `ufw`; `set-zone`, `set-interface`, `remove-port`, `remove-service` y `save-permanent` solo
  con firewalld), con firewalld las acciones con ámbito (`add-port`, `add-service`,
  `remove-port`, `remove-service` y `set-interface`) sin el `--runtime`/`--permanent` final
  y, con `ufw`, una zona o un `--runtime`/`--permanent` en `add-port` o
  `add-service`. La lectura `status-auth` no necesita comprobarlo.

- **Cortafuegos: Conexiones y Registros quitan más secuencias de terminal (#295).** Además de
  las secuencias CSI (colores) que ya se quitaban, el texto de ambas listas pierde las
  cadenas de control (OSC, DCS, SOS, PM y APC), la selección de juego de caracteres (como
  `ESC ( B`) y la CSI y los introductores de 8 bits; antes su contenido llegaba a pantalla
  como texto suelto.

- **Cortafuegos: un comando terminado por la señal SIGHUP ya no se muestra como «tiempo
  agotado» (#295).** El código de salida -1 de ese caso se confundía con un tiempo agotado en
  las lecturas de Conexiones y Registros, en el clasificador de fallos con privilegios y en las
  llamadas a firewalld por `gdbus`; ahora se informa como un fallo del comando.

- **Actualizar: un error de Git ya no se muestra como historial desviado (#262).** Con el canal
  estable, si Git falla al comparar el historial en una copia completa (por ejemplo, un objeto
  dañado), la actualización se cancela sin tocar nada, como antes, pero ahora dice «No se pudo
  inspeccionar la copia Git» y muestra el error de Git en vez de «El historial local se ha
  desviado». En una instalación rápida (clon superficial) el historial ausente sigue
  informándose como desviación.

- **Los booleanos delicados de SELinux avisan antes de activarse (#291).** La
  confirmación dice qué puede dejar de funcionar. `secure_mode_policyload` y
  `secure_mode_insmod` solo se pueden activar hasta reiniciar: no se guardan ni se
  ofrecen como reversión permanente, y una sugerencia de un aviso que lo pida ni se
  aplica ni se puede copiar. También avisan `deny_ptrace`, `mmap_low_allowed`,
  `ssh_sysadm_login` y `xdm_sysadm_login`; el criterio de la lista está en
  `docs/SELINUX.md`. La ventana solo admite la vista previa si lleva el aviso que
  corresponde a ese booleano y a ese valor (ni otro, ni ninguno si debe llevarlo).
  `ssh_sysadm_login` y `xdm_sysadm_login` tienen cada uno su aviso, que describe solo lo
  que abre ese booleano.

- **El desplegable de energía de Eleven y Crystal ya no oculta Suspender e
  Hibernar sin haberlas comprobado (#328).** Hibernar se consulta cada vez que se
  pulsa el botón de energía (nunca al arrancar; en Primeros pasos, esa consulta
  evita repetir la de la primera apertura del menú); la presencia de `systemctl`,
  de la que depende Suspender, se comprueba una sola vez. Mientras no se han
  comprobado salen atenuadas, y Hibernar también mientras dura cada nueva
  consulta aunque una anterior dijera que no; solo se ocultan si el equipo no las
  permite o la comprobación falla. La lista de acciones es fija: la respuesta
  solo muestra u oculta esas dos, sin recrear el menú abierto ni perder la
  selección del teclado.

- **Pruebas: las carpetas XDG de la ejecución ya no son las de tu perfil (#318).** Alguna prueba
  de Inicio llegaba a ejecutar `flatpak`, que crea `flatpak/repo` dentro de `XDG_DATA_HOME`, y lo
  hacía en el perfil real de quien lanzaba las pruebas; las de QML escribían además en
  `XDG_CACHE_HOME` y `XDG_CONFIG_HOME`.

  Ahora las pruebas de Inicio que llegaban a ese programa lo simulan:
  - El sondeo de capacidades y las pruebas del panel de primeros pasos ya no preguntan al
    `flatpak` real, y estas últimas comprueban que no deja nada.
  - La prueba de `probe` ejecuta el archivo como guion con todos los programas simulados,
    `git` incluido.

  Además, importar el paquete `tests` (primera de las dos capas de aislamiento; la segunda,
  `tests.unit`, es la de la entrada de #258 más abajo) da a la ejecución su propio
  `XDG_DATA_HOME`, `XDG_STATE_HOME`, `XDG_CACHE_HOME` y `XDG_CONFIG_HOME` en un directorio
  temporal que se borra al terminar:
  - También se borra si una señal (`SIGTERM`, `SIGHUP`, `SIGQUIT`) detiene la ejecución, y la
    señal sigue su curso: la ejecución se detiene al momento, sin que la prueba en curso la tome
    por un error ni se lancen las siguientes.
  - Lo dejan `SIGKILL`, un fallo como `SIGSEGV` o `SIGABRT`, `os._exit` y las demás señales
    cuya acción por defecto termina el proceso y que Python no cambia, por ejemplo `SIGUSR1`,
    `SIGUSR2`, `SIGALRM`, `SIGXCPU`, `SIGVTALRM` y `SIGPROF`. No lo dejan `SIGINT`, que Python
    convierte en `KeyboardInterrupt` y deja correr la limpieza final, ni `SIGPIPE` y `SIGXFSZ`,
    que Python ignora, así que no detienen la ejecución.
  - Las pruebas del sondeo de procesos comprueban que las ejecuciones hijas, detenidas por
    señal, no dejan ningún directorio.

  Esa capa, por sí sola, solo garantiza eso: solo cambian esas cuatro variables, en el entorno de
  la ejecución y en el de lo que ella lance. Con solo esa capa no se garantiza que ninguna prueba
  escriba en tu perfil:
  - `HOME` y `XDG_RUNTIME_DIR` no cambian: una ruta fija bajo `$HOME` sigue siendo la de tu perfil.
  - Una prueba que vacía el entorno (`patch.dict(os.environ, {}, clear=True)`) deja de ver la
    redirección mientras dura.
  - `MISE_DATA_DIR` y `MISE_CONFIG_DIR` siguen apuntando a tu perfil, para que una ejecución
    lanzada desde un shim de mise encuentre su intérprete, y mise puede escribir ahí (por ejemplo,
    al instalar una herramienta o al cambiar sus ajustes). Su estado y su caché sí se mueven, y
    la confianza que da a un `mise.toml` vive en su estado, así que queda en el directorio
    temporal y no en tu perfil.

  La segunda capa, el paquete `tests.unit` (importa también `tests`), mueve la ejecución a una
  `HOME` temporal sin ninguna variable `XDG_*` heredada, así que esas cuatro carpetas dejan de
  usarse (las XDG pasan a ser las de por defecto dentro de esa `HOME`) y cubre `HOME` y
  `XDG_RUNTIME_DIR`; sigue sin cubrir una prueba que vacíe el entorno ni las carpetas de mise.
  Toda ejecución de las pruebas de Python carga las dos capas, también con un `discover` sin
  `-t .` o con `python3 tests/unit/<módulo>.py` (que ejecuta el archivo como guion), porque cada
  módulo importa `tests.unit.profile_env` antes de importar código del proyecto; solo un programa
  que no sea un módulo de pruebas e importe únicamente `tests` obtiene la primera sola. Las guías
  ejecutan la suite con `discover -s tests/unit -t .` (`CONTRIBUTING.md` lo explica).
  `tests/unit/test_profile_isolation.py` lo comprueba, además de que un programa que escribe en
  esos cuatro directorios, lanzado desde un perfil ajeno por las funciones reales del sondeo, no
  lo modifica.

- **SELinux: añadir un puerto compara rangos y las reglas de la política (#299).** Antes de
  añadir una etiqueta de puerto hay que cargar en Contextos → Puertos las reglas locales y las
  de la política (cada lectura pide autorización); para quitarla, las locales. Sin ellas el
  cambio se rechaza, también desde una sugerencia de Avisos. Se considera conflicto compartir
  un puerto con una regla local, repetir un puerto o rango de la política, o solaparse con una
  regla suya de un tipo no genérico. Las listas se descartan tras un resultado incierto, un
  intento en la terminal o un cambio de puerto lanzado desde Avisos, y entonces deshacer o
  reintentar pide cargarlas de nuevo. Quitar una regla descarta solo la de la política, que hay
  que volver a cargar antes de añadir un puerto (también para deshacer esa baja). Una regla
  local quitada puede no poderse volver a añadir desde aquí (tampoco deshaciendo la baja) si
  choca con la política o con otra regla local; la confirmación de la baja lo avisa antes. El
  ayudante rechaza las listas de reglas en una solución de Avisos que no sea de un puerto.

- **La desinstalación ya no deja atrás unidades editadas o enlazadas (#249).**
  `scripts/install.sh --uninstall` guarda una copia, deshabilita, quita y avisa también
  cuando `swayshell-polkit.service` o `swayshell.service` están modificadas o son un
  enlace y el enlace `app` apunta a este repositorio. Antes dejaba sin decir nada una
  `swayshell-polkit.service` editada o enlazada, y una `swayshell.service` enlazada o no
  reconocida, incluso tras retirar el enlace `app` del que dependen, y la reinstalación se
  detenía por una unidad sin gestionar. En cambio, una `swayshell.service` editada pero
  reconocida (conservaba las líneas `WorkingDirectory` y `ExecStart` del proyecto) ya se
  deshabilitaba, se copiaba con un aviso y se quitaba, incluso con un enlace `app` ajeno;
  ahora, en ese último caso, se conserva. Si el enlace `app` no es el de este repositorio,
  las unidades editadas, enlazadas o no reconocidas se conservan con un aviso, y reintentar
  no repite copias idénticas. La previsualización indica las unidades que quitaría, las que
  conservaría, las copias que haría y las idénticas que ya existen. Los ajustes de
  `swayshell.service.d/` y
  `swayshell-polkit.service.d/` se conservan y se avisa de su ruta. Al instalar, de un
  enlace roto `sway-bar.service` también se guarda una copia antes de retirarlo.

- **Cerrar un panel con una acción pendiente ya no da errores (#267).** Lo que un panel, una
  ventana o un servicio dejaba para justo después (devolver el foco a una fila, releer un
  dato o aplicar un cambio) se descarta si el objeto se cierra antes, en vez de fallar con
  un `TypeError`.

- **La terminal de instalación distingue «cancelado» de «interrumpido» al cerrar la ventana,
  aunque la señal de cierre llegue tarde o a la vez que el fin de `sudo` (#310).** Al cerrar la
  ventana la señal de cierre competía con el fin de `sudo`, y la prueba
  `test_terminal_prompt_closed_window_says_whether_anything_ran` fallaba de forma intermitente.
  Ahora: (1) si `sudo` termina con error antes de que llegue la señal, el programa
  comprueba también si la terminal ya se ha colgado y, en ese caso, cuenta el cierre como la señal
  que fue (`window_gone` y `stopped`); (2) una parada que llega mientras se lanza `sudo` (dentro
  de `Popen`) se anota y se cuenta cuando el proceso ya existe, y si además `Popen` falla se
  cuenta como la parada que fue (125 si no se había ejecutado nada, 130 si ya se había ejecutado
  algún comando) y no como «no se pudo ejecutar»; (3) las señales se anotan desde que se
  instalan los manejadores, en cuanto el programa define las constantes de señal tras
  `import signal` y antes de los demás imports (bloqueadas mientras se instalan, así que una que
  llegue en medio se anota al terminar), y no desde un punto posterior; solo el arranque del
  propio Python y esas primeras líneas quedan fuera; el programa sigue lanzando
  `KeyboardInterrupt` solo hasta la respuesta, ahora dentro de una protección de `main`, y desde
  la respuesta solo anota; (4) se ignoran las señales del final, ahora dentro de un `finally`,
  también para el temporizador de espera, por si una señal cortó la lectura antes de pararlo;
  (5) la comprobación previa a cada orden, también a la primera (tras un `sudo -v` que termina bien
  con la ventana ya cerrada), mira si la terminal ya se ha colgado y, en ese caso, la anota como
  `SIGHUP` y no lanza la orden aunque la señal aún no haya llegado (nada se ejecutó: cancelado);
  (6) si la ventana se cierra antes de que el programa compruebe su terminal, esta ya no se
  reconoce como tal (`isatty()` da falso): si hay una señal anotada o la terminal está colgada,
  el resultado es cancelado (125), no «llamada rechazada» (2), y el panel no lo muestra como un
  error.

  Una señal que llega entre esa comprobación y el arranque de `sudo` no impide que esa orden
  empiece (queda dicho en el código), pero en ningún caso cambia el resultado de lo que ya
  terminó bien.

  Pruebas: una lanza cada una de las señales (`SIGINT`, `SIGHUP`, `SIGTERM`) en cada
  línea de ejecución del programa desde la primera tras restaurar la máscara de señales (también
  las del nivel de módulo anteriores a `if __name__`), en seis escenarios (6×3 casos de señal en
  cada línea), y comprueba que el código es siempre uno de los esperados; otras cierran la
  ventana de una terminal real con la señal libre, retenida (nunca llega), perdida (dirigida a
  otro hilo) y en inundación de cuelgues (sin pausa durante la salida; la prueba exige que algún
  cuelgue se enviara al programa estando vivo, no ya zombi, y el emisor queda fuera del grupo de
  la ventana), y con una cadena de dos órdenes de las que la primera termina bien; otras
  comprueban qué es una terminal colgada, que un cierre confirmado solo por la terminal cuenta
  como respuesta y que el manejador de la ventana no espera ningún cerrojo.

- **Discos admite que `/mnt` sea un enlace del sistema (#281).** Si `/mnt` es un enlace de
  root a `/var/mnt`, absoluto o relativo (`var/mnt`), los discos montados ahí ofrecen
  **Reparar iconos y miniaturas**, ya no figuran como partición del sistema (se pueden abrir,
  desmontar y montar al iniciar) y «montar al iniciar» reconoce como ocupado un punto escrito
  en `/etc/fstab` con la ruta real. Para montar al iniciar, la carpeta del punto de montaje
  (`/mnt/<nombre>`, que con el enlace es la real `/var/mnt/<nombre>`) no debe existir o debe
  estar vacía: un disco ya montado justo en ella y con contenido hay que desmontarlo antes.
  La reparación opera sobre la ruta real `/var/mnt/<nombre>` y escribe la regla de SELinux
  con `/mnt/<nombre>` solo si la política declara `/var/mnt` equivalente a `/mnt` (no al
  revés) y, si no, con `/var/mnt/<nombre>`. Con cualquier otro destino, una cadena de enlaces
  o carpetas que otros puedan modificar, «montar al iniciar» y la reparación no cambian nada;
  tampoco se admiten enlaces dentro de `/mnt`.
  «Montar al iniciar» explica con avisos propios que el problema es el enlace de `/mnt`, una
  carpeta que no está vacía o una cuyo contenido no se puede leer, permite corregir una línea
  ya escrita aunque el disco esté montado tras un enlace no admitido y compara los puntos de
  `/etc/fstab` sin tener en cuenta barras repetidas o finales. Un disco ya montado detrás de
  un enlace no admitido, en la carpeta real que el enlace nombra (`/var/mnt/<nombre>`), muestra
  en el menú el aviso del enlace en vez de «Partición del sistema», sin permitir abrirlo,
  desmontarlo ni activar su montaje al iniciar; un disco sin montar también avisa del enlace en
  vez de ofrecer el montaje al iniciar. Si el enlace lleva a otra carpeta (`/var`, `/home`…),
  lo montado en rutas del sistema sigue siendo «Partición del sistema».
  Desde dentro del servicio aislado, los archivos de `root` (y los de cualquier usuario sin
  correspondencia) se ven con el UID de desbordamiento: se admite solo para mostrar el menú y
  para abrir y desmontar; lo que se escribe como `root` sigue exigiendo que el dueño sea `root`.
  Si `/mnt` es el enlace admitido pero falta la carpeta `/var/mnt`, tanto el menú como
  «montar al iniciar» lo dicen, con el comando para crearla, en vez de culpar al enlace. Con
  ese enlace, «montar al iniciar» escribe en `/etc/fstab`, crea y monta la ruta real
  `/var/mnt/<nombre>` (no `/mnt/<nombre>`), para que `findmnt --verify` no avise de una ruta
  no canónica. Comprobado con pruebas unitarias; todavía no en una Fedora con `/mnt` enlazado.

- **Cortafuegos: se avisa si puede quedar apagado tras reiniciar (#293).** «Activar
  cortafuegos» no habilita el servicio al arrancar. La tarjeta de estado muestra ahora si
  `firewalld` o `ufw` se inicia al arrancar; si no está habilitado, está enmascarado o no se
  puede comprobar, lo advierte también en la confirmación y en la activación desde la
  terminal, con la orden para habilitarlo cuando corresponde. Con `ufw` se comprueba además
  que quede `ENABLED=yes` tras leer `/etc/default/ufw` y `/etc/ufw/ufw.conf`, sin el cual no
  carga reglas (también si el servicio no está habilitado), y se pide editar la línea, salvo
  en la confirmación cuando `ufw enable` ya escribe `ENABLED=yes` (según la lectura que hace
  UFW de los dos archivos, y no si `ufw.conf` carece de línea `ENABLED=` y su última línea no
  acaba en salto de línea, porque UFW pegaría ahí la suya). Solo se interpretan líneas vacías,
  comentarios y `NOMBRE=valor` con los nombres que define UFW (lista cerrada), sin nada que la
  shell pueda expandir o ejecutar; con cualquier otra cosa (también finales
  de línea CRLF o bytes nulos) el arranque queda sin comprobar, pero no el estado actual ni
  la elección del motor, que siguen la lectura propia de UFW. Con `firewalld` enmascarado y
  detenido se avisa de que no se puede activar.
  SwayShell no cambia la habilitación.

- **SELinux: con el sufijo de subcarpetas escrito, el formulario ya lo explica (#314).** Si en
  «Añadir una regla de contexto de archivos» la ruta ya termina en `(/.*)?`, la opción «Incluir
  todo lo que hay dentro» aparece marcada y bloqueada, y una nota dice que el sufijo no se añade
  otra vez. Si la ruta no es válida solo se muestra el error del campo: la opción queda libre y
  sin nota. Si es una carpeta personal entera o algo oculto en ella, con un tipo que no es
  `user_home_t`, el campo sigue explicando el rechazo.

- **Las esperas ya no se alargan si el reloj retrocede (#268).** Los reintentos de Bluetooth,
  luz nocturna, perfiles de energía y brillo y la protección de 400 ms contra el doble clic
  al confirmar apagar, reiniciar y demás acciones de energía ya no comparan horas del
  sistema: los miden temporizadores monótonos, así que atrasar el reloj, poco o mucho, no
  los alarga. Ninguno avanza con el equipo suspendido: al reanudar queda por cumplir lo que
  faltaba de la espera. La confirmación de energía, además, no ejecuta nada si según el
  reloj ya pasaron sus 5 segundos.

- **Red: una lectura fallida ya no dice que falta nmcli o NetworkManager (#272, #301).**
  Si falla una consulta del estado de la red, o la respuesta de estado o de radio no se
  entiende, el panel avisa, conserva lo que ya sabía y lo vuelve a intentar en el
  siguiente refresco periódico; las consultas de los SSID de las redes guardadas y de los
  detalles de la conexión, si fallan, no detienen el refresco (la de la lista de perfiles
  guardados sí). «nmcli o NetworkManager no disponible» queda para cuando no hay nmcli o
  el servicio no está en marcha, también si eso se descubre en esas consultas, al cambiar
  Wi-Fi o al guardar un perfil. Si el IPv4 ya se había guardado, el aviso es que no se
  pudo reaplicar. Al empezar una acción se retira el aviso anterior, para que se vea lo
  que pasa con ella. Las lecturas posteriores que fallen ya no sustituyen el aviso que dejó
  la acción (tampoco si agotan el tiempo límite o el tamaño), salvo que descubran la ausencia de
  nmcli o NetworkManager. Un aviso de tiempo límite o de tamaño que dejó una lectura no
  oculta que falta nmcli o NetworkManager ni que no se pudo leer el IPv4; el que dejó una
  acción solo cede ante la ausencia, salvo el de que no se pudo reaplicar el IPv4
  guardado, que tampoco cede. Lo que dice un alta Wi-Fi (contraseña errónea, perfil
  temporal sin borrar…) se conserva incluso entonces, también en los ajustes rápidos.
  Estos muestran ahora el aviso de la red tal cual, en vez de decir que no se pudo cambiar
  el estado de Wi-Fi ante cualquier fallo, también cuando solo había fallado una lectura;
  lo muestran con NetworkManager disponible y un adaptador Wi-Fi leído, o si lo dejó un
  alta Wi-Fi (en los demás casos se ve en el panel de red). Si no se puede leer el punto
  de acceso activo para mostrar el QR o copiar la contraseña, el aviso lo dice así y no
  habla de perfiles ni de Wi-Fi. Si un punto de acceso no se puede activar y el borrado de
  su perfil agota el tiempo límite o el tamaño, se conserva el aviso del primer fallo.

- **Primeros pasos ya no escanea las aplicaciones y el menú Inicio lo hace como mucho una vez
  por apertura (#263).** La guía que se abre al iniciar sesión no ejecuta `apps.py`. La lista
  se actualiza una sola vez en cada apertura, para mostrar lo recién instalado: al abrir el
  menú o, si se abre en Primeros pasos, al salir de la guía hacia cualquier vista o al
  buscar; si ya hay un escaneo en marcha, no se pide otro. Ocultar el menú tras un selector
  de archivos y volver a mostrarlo no cuenta como otra apertura. Si un escaneo colgado se dio
  por perdido y su proceso aún no ha terminado, lo que se pida después se atiende cuando
  termina, en vez de perderse. Con barra de tareas se usa su lista, sin crear una segunda; sin
  ella, el menú lee la suya. Mientras la lee, también al volver a leerla, no ofrece instalar lo
  que no consta como instalado: quizá ya está.
  El paso de la guía para Windows abre la máquina instalada o, si se quitó conservando los
  datos, la vuelve a crear, aunque la lista de la barra aún sea la antigua. Ni ese paso ni la
  fila de Windows del menú ofrecen abrirla hasta que responde la comprobación del sistema. Un
  archivo ajeno con el nombre de su acceso directo sigue siendo una aplicación más: para
  decidir el paso de la guía, elegirlo lee entonces la lista (la guía no la pedía y el paso
  quedaba para siempre en «Cargando aplicaciones…») y el paso continúa al terminar.

- **Una salida muy grande de `sealert` ya no hace perder todos los avisos de SELinux (#300).**
  Si `sealert -l '*'` imprimía más de 1 MiB, la lectura se descartaba entera y la pantalla de
  avisos daba error. Ahora se conservan los avisos que llegaron completos, se descarta solo el
  que quedó cortado en el límite y se marca `truncated` con el aviso «Hay más avisos de los que
  se muestran». Si ni siquiera hay un aviso completo en el primer MiB, sigue dando
  `selinux.output_too_large`.

- **Los cambios de anclados, recientes y «Más» se guardan en el orden en que se hacen
  (#304).** Un cambio pedido justo al terminar de guardarse otro podía adelantarse al que ya
  esperaba: por ejemplo, al abrir y cerrar «Más» seguido, podía quedar abierto.

- **Inicio automático: se rechaza root y los fallos se explican (#296).** El programa del
  panel no consulta ni cambia nada si se ejecuta con UID 0, y cualquier error inesperado
  devuelve una respuesta JSON con `security.failed` en lugar de cortarse. Un archivo de
  inicio automático ilegible, enlazado o ajeno ya no se muestra como desactivado, y
  desactivar no depende de poder leer el estado. Si el panel no puede leerlo, o la
  respuesta está incompleta, lo dice con un mensaje propio, sin borrar el resultado del
  último cambio, y no muestra estado, motivo ni sesiones ni ofrece activar. Permite volver
  a leerlo y, salvo que el programa rechace la cuenta, desactivar. Una nueva lectura
  retira la confirmación pendiente.

- **Prueba determinista del servidor i3-ipc falso (#311).** Al cerrarlo no se esperaba al
  hilo que acepta conexiones: con la máquina cargada podía seguir vivo y quedarse con la
  conexión simulada de otra comprobación, que pasaba a depender de cuándo se ejecutara ese
  hilo. Ahora el cierre espera a que termine. Solo cambian las pruebas.

- **SELinux: un tipo de servicio ya no abre una carpeta personal entera ni las ocultas
  (#290).** Las reglas sobre `/home/<usuario>`, sobre sus carpetas y archivos ocultos (como `.ssh`
  o `.netrc`) o sobre lo que hay dentro de esas carpetas solo admiten `user_home_t`; el
  formulario, las soluciones sugeridas por las alertas y el ayudante rechazan el resto, y la
  alerta dice por qué. La confirmación de una regla dice quién gana acceso y, con
  `user_home_t` sobre esas rutas, avisa de que puede sustituir etiquetas más específicas y
  recuerda que las de las claves SSH y GPG ya cuentan como contenido personal al que los
  servicios llegan con los mismos booleanos. Una regla antigua de ese tipo se puede quitar,
  pero no se ofrece reponerla.

- **SELinux: una ruta escrita con `(/.*)?` al final ya no desactiva el botón de la regla
  (#290).** Si la ruta ya termina en ese sufijo, la casilla de incluir lo que hay dentro no lo
  añade otra vez (antes la regla quedaba duplicada, el formulario no la aceptaba y el botón se
  desactivaba sin explicación). Sin ruta propia para reetiquetar, se usa la de la regla sin el
  sufijo.

- **Una señal que llega al devolver el aviso de rechazo ya no lo cambia por «cancelado»
  (#312).** En la terminal de instalación, un Ctrl+C o un cierre de ventana justo cuando el
  programa se niega a empezar (llamada no admitida, código 2, u orden desconocida, código 1)
  conserva ese código en vez de salir con 125.

- **Ctrl+C o cerrar la ventana ya no falsean el resultado de la instalación (#312).** En la
  terminal que abren SELinux y el cortafuegos, un Ctrl+C o un cierre de la ventana que el
  programa recibe antes de su comprobación previa a una orden impiden que esa orden empiece.
  Entre esa comprobación y el arranque de `sudo` queda un instante en el que no: `sudo` puede
  arrancar y, si la última orden termina bien, el programa devuelve 0 y la da por hecha. A
  `sudo` en marcha se le espera siempre: si la última orden termina bien, se da por hecha
  aunque la señal llegue mientras tanto, al volver de `sudo` o al cerrarse el programa; tras
  una señal anotada no pasa la comprobación ninguna otra orden. Una señal para terminar el
  programa que llegue justo antes de que la terminal se ponga a esperar la respuesta ya se
  atiende sin necesidad de pulsar una tecla.

- **Cortafuegos: la lectura de reglas ya no pierde entradas (refs #286, #287).** La lectura de
  firewalld por D-Bus usa las claves reales del diccionario de zona, así que vuelven a verse los
  bloqueos ICMP, los puertos de origen, los reenvíos, la inversión ICMP y las reglas avanzadas;
  si falta una clave que firewalld envía siempre, la respuesta se rechaza y se lee con
  `firewall-cmd`. Lo que no se reconoce (servicios, puertos, claves de D-Bus y líneas de
  `firewall-cmd` o de UFW) ya no se descarta: aparece en solo lectura y la lista se señala como
  incompleta. Se muestran las prioridades de entrada y salida de una zona cuando no valen 0. Un
  texto de más de 2048 caracteres se marca como «Recortada» en vez de cortarse sin avisar. El
  contador incluye los servicios, puertos y entradas no reconocidas que solo están guardados, y
  el listado de la terminal los muestra. Una línea suelta de `firewall-cmd` ya no se toma por una
  zona ni oculta las reglas que la siguen; un estado o una política de UFW desconocidos se
  muestran; las entradas largas se comparan enteras, y el listado de la terminal incluye el
  comentario de UFW sin caracteres invisibles. Falta comprobar en Fedora la lectura por D-Bus.

- **La guía del menú de inicio describe lo que muestra «Actualizar swayshell» (#261).**
  Antes de confirmar se ven el canal, el `git fetch` de la consulta previa (se ejecuta hacia
  una copia temporal) y, si hay una actualización aplicable, los asuntos de los cambios,
  sin identificadores de commit, y las versiones cuando las etiquetas permiten nombrarlas.
  Los comandos principales que actúan sobre la copia instalada aparecen después de
  confirmar.

- **El bootstrap ya no ignora `--release` ni las opciones de firma sobre una copia Git
  (#250).** Si `~/.local/share/swayshell-src` contiene `.git`, `--release` (o la variable
  `SWAYSHELL_RELEASE`), `--require-signature` y `--allow-unsigned` se rechazan con un
  mensaje en español o inglés, sin ejecutar Git ni el instalador; antes se ignoraban y
  `main` avanzaba. La [guía de instalación](docs/INSTALACION.md) explica cómo pasar de una
  copia Git a un release anterior.

- **Pantallas: posición y rotación desde el panel (parte 5, refs #214).** El panel gira cada
  pantalla y, con dos o más encendidas, la coloca respecto a las demás (`display_cli.py move`
  y `rotate`, que calculan las posiciones con el tamaño lógico y dejan la disposición sin
  huecos y desde `0 0`). Los cambios de escala, modo, posición y giro piden confirmación: a los 15 s, o al
  cancelar o cerrar el panel, vuelve lo anterior (si al cerrarlo una pantalla ya no está o está
  apagada, vuelve en las demás); al confirmar, se guarda la disposición (antes, la escala se
  aplicaba sin preguntar ni guardar). Si cambia el tamaño de una pantalla, las vecinas se
  recolocan sin huecos ni solapes, y las superpuestas o espejadas se mueven juntas.
  Si un cambio no se puede deshacer, solo se ofrece reintentarlo, y el de una pantalla
  desconectada se repone cuando vuelve a su conector; si vuelve sin anunciar su modo anterior,
  se avisa y no se guarda hasta cambiar algo en ella y conservarlo. Lo pendiente solo se repone
  al mismo monitor en el mismo conector: si ahí aparece otro, a ese no se le repone nada y lo
  pendiente espera a que vuelva el suyo; si eso pasa mientras se pregunta por esa pantalla, la
  pregunta se cierra sin guardar. Pedir el lado que ya ocupa no pregunta nada y el panel se
  desplaza cuando no cabe. A una pantalla repuesta sin sitio conocido se le busca uno que
  comparta borde con otra y no la pise (si no cambia su giro, puede seguir duplicándola); si
  tampoco se repone la posición de ninguna otra, además todas quedan unidas entre sí y sin
  huecos. Si las pantallas no se pueden releer tras una orden, el panel ofrece volver a
  leerlas y no cambia ni guarda nada hasta conseguirlo.

- **Las pruebas de discos no dependen de la ruta temporal (#277).** Dan el mismo resultado
  aunque `TMPDIR` lleve puntos o espacios o pase por un enlace simbólico. No cambia el
  programa.

- **«Ejecutar con Proton» ya no instala una copia sin uso del lanzador (#266).** El registro
  copiaba `run-exe.sh` como `swayshell-run-exe.sh`: desde v0.1.0-beta.1 hasta v0.1.26,
  siempre en `~/.local/share/swayshell/`, desde donde la ejecutaba el `.desktop`; desde
  v0.1.27, en `$XDG_DATA_HOME/swayshell/`, ya sin usarla. Ahora solo se instala el
  `.desktop`, y la copia propia que quedó en cualquiera de las dos rutas se borra como
  último paso al instalar, registrar o quitar la asociación; si la operación falla, no se
  borra nada antiguo y la limpieza queda para la siguiente que termine bien, salvo al
  quitarla si el `.desktop` ya se borró y falla la actualización de la base de
  aplicaciones: la operación termina con error, pero la copia se limpia igualmente. Con un
  `XDG_DATA_HOME` distinto de `~/.local/share`, se borra a la vez el `.desktop` antiguo
  propio que aún ejecutaba la copia y se actualiza la base de aplicaciones de su carpeta.
  Los archivos ajenos y los enlaces se conservan, y la copia de `~/.local/share` también si
  ese `.desktop` antiguo es un enlace, o si es ajeno y aún la ejecuta. Si el borrado de los
  archivos antiguos o la actualización de su carpeta fallan, ese fallo no interrumpe la
  operación. Si la asociación está excluida, instalar o actualizar no borra nada: la
  limpieza se hace al volver a registrarla (el menú solo ofrece quitarla mientras sigue
  registrada). Además, una salida no UTF-8 de las herramientas XDG (por ejemplo, el nombre
  de un archivo) ya no interrumpe la operación.

- **La prueba de redes guardadas ya no falla al azar en CI (#264).** El `nmcli` falso de las
  pruebas reescribía sus perfiles en el sitio mientras un borrado desacoplado y una lectura
  corrían a la vez; la lectura podía fallar y el servicio quedaba en «nmcli o NetworkManager
  no disponible». Ahora sustituye cada archivo de una vez y la prueba espera a que termine
  el borrado. No cambia el panel.

- **Actualizar funciona con la instalación rápida (#245).** Con un clon `--depth 1` por
  delante del último release, el canal estable decía que el historial se había desviado.
  Ahora consulta también la historia completa de `main` en el repositorio temporal y avisa
  de que ya vas por delante, sin modificar el checkout. La lista de cambios deja además de
  contar como nuevos commits anteriores a lo instalado cuando entra una rama fusionada.

- **GPU: NVIDIA se declara en los ajustes, sin sondear al arrancar (#248).** El módulo `gpu`
  ya no ejecuta `test -x` ni `nvidia-smi` para averiguar qué hay instalado, algo que podía
  despertar la GPU dedicada. **Si usas las lecturas de NVIDIA, actívalas** con
  `bin/swayshellctl apply --setting gpu nvidia true`; el ajuste `nvidia` viene desactivado.
  Las lecturas de `gpu_busy_percent` de `/sys/class/drm` no cambian. Si `nvidia-smi` no
  puede arrancar, no se reintenta en bucle: queda un solo aviso en el registro. Para
  reintentar, o para reiniciar la espera tras un fallo, hay que desactivar y volver a
  activar `nvidia`: `bin/swayshellctl apply --setting gpu nvidia false` y después
  `bin/swayshellctl apply --setting gpu nvidia true`; se respeta el mínimo de 5 segundos
  entre consultas. Las esperas se miden con un reloj monótono: cambiar la hora del sistema
  ya no detiene las consultas ni adelanta ninguna.

- **El bloqueo de pantalla ya no sondea al arrancar (#247, #320).** El shell ejecutaba al
  iniciarse una comprobación (`/usr/bin/test -x`) de `systemd-run` y `unix_chkpwd`; ahora la
  hace en el primer bloqueo (la única excepción es un arranque que recupera un bloqueo
  pendiente, porque bloquea enseguida). Ese bloqueo espera la respuesta antes de tomar la
  sesión: si ya consta que falta una herramienta no espera a la otra, y si falta alguna o no
  responde en 2 segundos, intenta `swaylock` (que también necesita `pgrep` y `systemd-run`)
  y, si ese respaldo falla o no termina en 3 segundos, toma el bloqueo nativo, aunque sin
  `systemd-run` o `unix_chkpwd` esa pantalla no puede verificar la contraseña. La sesión solo
  queda sin bloquear si Sway rechaza también ese bloqueo nativo y el respaldo vuelve a
  fallar. Un respaldo detenido no puede lanzar `swaylock` más tarde. `swayshellctl lock`
  espera ahora hasta unos 3 segundos, medidos con un reloj, a que el shell confirme el bloqueo
  (antes, 0,6 segundos de pausas más hasta 4 consultas de 5 segundos cada una, unos 20,6 en el
  peor caso), para que no lance `swaylock` mientras el shell todavía comprueba las herramientas.

- **mise ya no se propone solo al arrancar (#246).** Cada arranque buscaba mise y, si
  faltaba la primera vez, abría por su cuenta una terminal para instalarlo (en Fedora, desde
  un repositorio de terceros). Ahora solo se ofrece cuando lo pides: desde el instalador
  interactivo en una sesión de Sway o desde **Instalar → Desarrollo → mise**. El aviso del
  instalador indica esa entrada del menú. **Primeros pasos**, que se abre al iniciar sesión,
  tampoco comprueba ya la hibernación ni el mantenimiento hasta que pasas a otra sección,
  buscas o eliges una fila que lo necesita (**Ver tus archivos** o la de Windows); al abrirse
  sigue leyendo la configuración y, solo con el diseño Eleven o Crystal y sin barra de
  tareas, las aplicaciones fijadas y recientes (no escanea las instaladas, véase arriba), y
  mira `~/.local/state/swayshell/windows-vm.json` para saber si hay una máquina de Windows
  (instalada, a medias o quitada conservando sus datos).
  Si existe `~/.local/state/swayshell/mise-offered`, ya no se usa y puedes borrarlo.

- **Los avisos de «Ejecutar con Proton» salen en el idioma elegido (#251).** Las
  notificaciones de error del lanzador de `.exe` y `.msi` se muestran en español o inglés
  según el idioma configurado y, si no hay, según la configuración regional. La apertura con
  doble clic conserva `LANG`, `LC_ALL` y `LC_MESSAGES` de la sesión. El aviso de captura
  guardada también respeta `LC_ALL`.

- **Cortafuegos: zona de cada interfaz de red (refs #150).** La pestaña Zonas permite ver a
  qué zona de firewalld pertenece cada interfaz y asignarle otra, solo en ejecución o
  también de forma permanente, con vista previa exacta y confirmación. La lectura y la
  ventana usan la cuenta normal; la autorización se pide con Polkit solo al aplicar.

- **Seguridad: accesibilidad y pulido de las ventanas de SELinux y cortafuegos (refs #150).**
  Las opciones elegidas, los botones repetidos, los campos no válidos (que ahora explican el
  motivo) y los grupos de opciones tienen nombre o estado accesible, y los títulos son
  encabezados. En Cortafuegos, la lista de conexiones y registros se desplaza con el teclado
  y, al cerrar una confirmación, el foco vuelve a quien la pidió o, si ese control
  desaparece, a **Recargar**. Los títulos y textos que se recortaban en estas ventanas se
  parten en líneas. No cambian los comandos ni los permisos.

- **La receta del asistente de AUR se muestra entera antes de compilar (#237).** Las líneas
  largas ya no se cortan y se enseñan todos los archivos de la receta, con `PKGBUILD` al
  final y una marca al principio de cada fila, para que su contenido no pueda pasar por el
  nombre de otro archivo. Las filas partidas terminan en `↩`, los tabuladores se ven como
  `→` y la terminal guarda historial de sobra para revisarla. El historial de Git del clon,
  que no se muestra, se borra antes de compilar. No se compila nada si la receta tiene
  caracteres distintos del ASCII visible y las letras latinas acentuadas, espacios o
  tabuladores al final de una línea, un archivo sin salto de línea final o con permiso de
  ejecución, un espacio al final de un nombre, directorios vacíos, enlaces, contenido que no
  es texto UTF-8 o más de 500 filas de terminal o 64 KiB.

- **Un Intro adelantado ya no acepta (#237).** Las preguntas de sí o no descartan lo
  tecleado antes de mostrarse, así que un Intro pulsado durante una descarga no confirma.

- **Iconos: `DOCTYPE` en cualquier codificación y validación al empaquetar (#237).** La
  clasificación de color rechaza también un `DOCTYPE` escrito en UTF-16 y ya no falla con
  una codificación desconocida. `scripts/bundle-icons.py` lee los iconos existentes con las
  comprobaciones y el límite de tamaño del shell, sustituye los que este no cargaría y no
  guarda ninguno convertido que incumpla esas comprobaciones; elige el que el shell carga
  y deja un solo archivo por entrada al guardar. Un PNG o un ICO cortado o dañado (imagen
  del ICO, paleta, índices de color o filtros incluidos) ya no se da por icono válido, ni un
  ICO con más de 32 imágenes o cuyas entradas sumen más de 524 288 píxeles, para que un
  archivo pequeño no multiplique el trabajo repitiendo una imagen. Además se rechaza,
  estrictamente según la especificación aunque Qt tolere algunos de estos casos, un PNG con
  la paleta repetida, vacía, de más de 256 colores, con más colores de los que permite su
  profundidad de bits o detrás de los datos, con filas de imagen sobrantes, con los datos
  partidos por otro bloque, con un bloque obligatorio desconocido o repetido o con un nombre
  de bloque no válido. También se rechaza, aunque es válido, un PNG RGB de 16 bits con
  transparencia (`tRNS`) utilizable, porque Qt 6.12 lo dibuja corrupto. Una transparencia
  que Qt ignora tampoco cambia el tono, y en un PNG de 16 bits el color y el alfa se
  clasifican redondeados a 8 bits como los reduce Qt: un alfa de 128 o menos no se ve. Al
  clasificar el color no se vuelven a comprobar los índices de la paleta.

- **Pantallas: guardar la disposición (parte 4, refs #214).** `display_cli.py save` escribe las
  pantallas conectadas en `outputs.conf`, que el instalador incluye en su bloque de la
  configuración de Sway (vuelve a ejecutarlo en una instalación anterior). Identifica cada una
  por «marca modelo serie», conserva las desconectadas, comprueba el contenido con
  `sway --validate` antes de escribirlo y avisa si tu configuración tiene líneas `output`
  propias. Si una guardada como apagada deja el equipo sin ninguna encendida al cargar la
  configuración, `swayshellctl display-rescue` las enciende.

- **Red: los datos IPv6 ya no se cortan en los detalles de conexión (#223).** `nmcli` solo
  escapa los `:` en la salida tabular; `device show` y `connection show` de un perfil usan el
  modo multilínea, y ahí cada línea se separa únicamente por el primer `:`. Sin IPv4, la
  rejilla del panel muestra completas la dirección y la puerta de enlace IPv6; el `ping`
  local sigue siendo solo IPv4. Si un perfil guarda algún servidor DNS que el panel no puede
  editar (por ejemplo, `dns+tls://…`), no marca ninguna opción ni ofrece una lista parcial.

- **Pruebas: ya no esperan Enter ni leen del terminal (refs #211, #234).** La ejecución de
  las pruebas pone su entrada en `/dev/null`, suelta el terminal de control y hace fallar un
  `input()` sin sustituir, así que tampoco `scripts/install.sh` lanzado por ellas puede
  preguntar nada. Los sondeos terminan su grupo de procesos también si la ejecución recibe
  SIGTERM, SIGHUP o SIGQUIT, y las reglas de las pruebas detectan más esperas sin límite y
  sondeos sin grupo.

- **Ajustes: recargar la configuración de Sway (parte 7, refs #214).** La pestaña nueva
  **Sway** tiene el botón «Recargar configuración de Sway»: la comprueba antes y, si hay
  errores, muestra las líneas rechazadas sin recargar. Nada se recarga solo al cambiar un
  archivo. Cerrar el panel no interrumpe la recarga pedida; si la pestaña ya no está a la
  vista al terminar, el resultado se notifica en el escritorio (si está instalado
  `notify-send` y las notificaciones están activas). Reiniciar el shell sí la corta.

- **SELinux: página «Avisos» en la ventana de Seguridad (PR 6c, refs #209).** Los avisos de
  denegaciones se leen solo tras confirmar los comandos exactos, y cancelar o cerrar la
  ventana detiene la lectura. Las sugerencias seguras se revisan y aplican, las avanzadas
  son de solo lectura y se copian solo si el texto está intacto, y el resultado permite
  deshacer o reintentar. Si falta `setroubleshoot-server`, la página ayuda a instalarlo
  (cancelar al pedir la clave o cerrar la terminal antes de instalar no deja aviso), y
  el resumen ofrece volver a Enforcing desde el modo permisivo.

- **Excepciones de seguridad de ruff explicadas (#235).** Cada `noqa` de las reglas `S`
  fuera de las pruebas que se conserva indica su motivo en la misma línea, y se quitan cinco
  que no suprimían nada. No cambia el comportamiento.

- **Análisis de seguridad de las pruebas (#232).** Se atienden los avisos de
  `ruff check --select S` en `tests/`: una comprobación con `assert` pasa a lanzar el error
  de forma explícita y los falsos positivos se marcan línea a línea con su motivo. El CI y
  la guía de contribución ya no excluyen `tests/` de ese análisis. No cambia lo que
  comprueban las pruebas.

- **Bluetooth: buscar, emparejar y olvidar (#218).** El panel de Bluetooth, y «Gestionar
  dispositivos Bluetooth» en ajustes rápidos cuando el módulo `bluetooth` está apagado,
  buscan equipos solo cuando se pide (hasta 30 segundos; también termina al cerrar), los
  emparejan y permiten olvidarlos tras confirmarlo, todo con el teclado. Un agente propio
  (`shell/core/bluetooth_helper.py`, BlueZ por D-Bus) pide confirmar o escribir el código y
  no confirma ninguna pregunta por su cuenta; un equipo sin pantalla ni teclado puede
  emparejarse sin preguntar nada («Just Works»). Las direcciones se validan y los nombres se
  tratan como texto plano. Con varios adaptadores se usa el mismo que lee `bluetoothctl`.
  No se ejecuta nada al arrancar. Buscar y emparejar necesitan `python3-gobject-base`,
  paquete opcional de los módulos `bluetooth` y `quicksettings`: sin él siguen cargando.

- **Pantallas: posición, rotación, encendido y disposición completa (parte 2, refs #214).**
  `display_cli.py` añade `position`, `transform`, `enable`, `disable` y `apply`, y la escala
  admite dos decimales. Cada cambio de pantalla se comprueba releyendo las salidas y, si
  falla, se restaura el estado anterior; nunca se apaga la última pantalla con imagen.
  También falla si otra pantalla pierde la imagen o cambia de modo sin haberlo pedido. Los
  cambios son en vivo. El panel no ofrece cambiar de modo si la pantalla usa uno que no
  anuncia.

- **Actualización: las unidades de usuario ya instaladas se ponen al día (refs #221).**
  `swayshellctl restart`, y con él la actualización y la restauración, renueva las
  unidades propias de `~/.config/systemd/user`, recarga systemd y reinicia el agente polkit,
  que ejecuta código del checkout; si no se puede escribir una unidad o el agente falla,
  la barra se reinicia igualmente. Ante un fallo recupera las unidades anteriores y el
  agente que estaba activo, también si llega una segunda señal mientras tanto. `restart`,
  `update` y `update --rollback` no se ejecutan como root. La recuperación de una
  actualización interrumpida empieza protegida frente a las señales de terminación. Al
  restaurar una versión, el actualizador reconoce las unidades que dejó la versión
  abandonada y conserva las de la restaurada aunque falle systemd, informando del fallo;
  espera además lo que puede tardar el reinicio más lento. Una unidad modificada se
  conserva y se avisa; una enlazada o enmascarada, con su propio mensaje. El instalador
  reconoce las versiones publicadas antes y respalda en `.swayshell.bak` una unidad
  principal editada antes de sustituirla o retirarla; la migración desde `sway-bar` guarda
  una copia de la unidad antigua solo si se editó, sin pisar respaldos anteriores.

- **Red: conectar a una red Wi-Fi nueva (refs #217).** El panel de red y los ajustes
  rápidos permiten conectar a redes abiertas y WPA/WPA2/WPA3 Personal solo con teclado. La
  contraseña va a `nmcli` por stdin, nunca en los argumentos, y la guarda NetworkManager; un
  intento fallido borra el perfil creado, también si vence el plazo o se cierra el servicio
  antes de conocer su UUID (se crea con un nombre temporal único). El perfil solo llega al
  disco tras conectar. Las redes guardadas se reconocen por el SSID del perfil, comparando
  todos los perfiles; la lista de guardadas muestra como mucho 64, sin dejar fuera las
  conectadas. `nmcli` se
  ejecuta con `C.UTF-8` para no alterar los nombres de red con caracteres no ASCII. Ni las
  redes nuevas ni el hotspot aceptan nombres que empiecen por `-`, que `nmcli` podría leer
  como una opción. Los avisos sobre un perfil temporal que no se pudo borrar o guardar
  quedan a la vista hasta cerrarlos, y ese perfil no cuenta como red guardada si no está
  conectado.

- **Teclado: Intro del teclado numérico.** Los botones y las filas que solo respondían a
  Intro principal responden ya también al del teclado numérico, y las confirmaciones y los
  botones de energía se activan una sola vez por pulsación.

- **Sway se valida antes de recargar (refs #216).** `swaymsg reload` responde éxito aunque
  el fichero tenga errores de sintaxis, así que un atajo erróneo quedaba guardado. Ahora los
  atajos, el fondo predeterminado, el apagado de pantalla y el instalador comprueban la
  configuración con `sway --validate`; si tiene errores (también en ficheros incluidos), falta
  `sway` o la comprobación no termina, no se recarga, se restaura el fichero anterior y se
  explica el motivo. Los errores que ya hubiera en la configuración también detienen la
  recarga: hay que corregirlos (o instalar con `--no-reload`). La comprobación usa el backend
  `headless` y el renderizador `pixman`; si Sway no puede arrancar, se avisa sin culpar a la
  configuración. Fuera de una sesión, los cambios se guardan para la siguiente. El instalador
  comprueba el archivo que va a escribir antes de tocar nada. Cerrar el panel de atajos
  durante la comprobación no la interrumpe, y un `keybindings.conf` que cambie mientras tanto
  no se pisa. Se comprueba lo que va a leer la recarga y, además, el archivo de Sway que se
  acaba de escribir, aunque con `sway -c` no se lea. Si al cambiar el apagado de pantalla no
  se puede escribir la línea del oyente de inactividad, o fallan la recarga o el propio
  oyente, Ajustes y `swayshellctl` lo avisan; si un archivo de fondos ya escrito no se puede
  restaurar, también se avisa.

- **Un solo botón para red, volumen y batería en Eleven y CrystalShell (#222).** La barra
  ya no repite los módulos sueltos cuyo icono muestra Ajustes rápidos, y vuelven al cambiar
  de tema. Sus paneles siguen disponibles desde sus atajos y órdenes, y Ajustes rápidos
  enlaza además los de red y batería (el de audio solo se abre con atajo u orden). El
  porcentaje de batería, si está activado, se escribe en ese botón en una barra horizontal,
  salvo que la batería esté guardada en la flecha de la bandeja.

- **Pantallas: salidas apagadas y lectura por eventos (parte 1, refs #215).**
  `display_cli.py status` devuelve todas las pantallas, también las apagadas, con modo,
  escala, posición, rotación, marca, modelo y número de serie; el panel marca las apagadas y
  no ofrece cambiarles modo ni escala. El widget deja de consultar al cargar y cada 60 s, y
  el panel cada 3 s: el panel lee al abrirse y cuando Sway anuncia un evento `output` o
  `input`. El tooltip del widget muestra la distribución de teclado a partir del primer
  cambio de distribución o de mapa de teclado que Sway anuncia.

- **SELinux: backend de los avisos de denegaciones (PR 6b, refs #209).** El puente y el
  servicio leen los avisos con `sealert` (solo cuando se pide), aplican únicamente las
  sugerencias seguras, reconstruidas con los validadores propios, y permiten volver del
  modo permisivo a `enforcing` (nunca al contrario), siempre tras previsualizar el comando
  exacto y autorizarlo con Polkit.

- **SELinux: adaptador de avisos de denegaciones (PR 6a, refs #207).** Módulo puro
  `lib/swayshell/selinux_alerts.py` que interpreta la salida de `sealert` y clasifica sus
  sugerencias en seguras, avanzadas o descartadas con un tokenizador cerrado (sin shell),
  límites de tamaño y de cantidad, y nuevas claves `selinux.alert.*` en español e inglés.
  Las sugerencias seguras vuelven a pasar por los validadores de `selinux.py`; `setenforce`
  se descarta y un `restorecon` junto a una regla de contexto queda como avanzado. El
  módulo no ejecuta nada.

- **SELinux: lecturas de contextos y puertos (PR 5c, refs #203).** La página «Contextos»
  de la ventana de Seguridad (`SecurityWindow`) añade, solo con una acción del usuario y
  sin leer nada al abrirla: la lista de reglas locales de archivos (se lee sin
  privilegios `file_contexts.local`, hasta 512 reglas), la comprobación de la etiqueta de
  una ruta («Comprobar etiqueta», con `matchpathcon` del paquete `libselinux-utils`,
  como el usuario y con la misma validación de ruta que el reetiquetado) y la lista de
  puertos de la política en solo lectura (`semanage port -l`, que necesita privilegios:
  vista previa, confirmación y Polkit, sin elevar la interfaz, guardada aparte de las
  reglas locales). «Comprobar etiqueta» rechaza (`selinux.path_symlink`) una ruta con un
  enlace simbólico en cualquier parte, antes de ejecutar `matchpathcon`, que resuelve la
  ruta real y podría mostrar una etiqueta esperada de otro archivo. Los límites de tamaño
  de las respuestas de las dos listas largas se calculan con las cotas del ayudante (un
  carácter no ASCII ocupa 12 en su JSON) para que nunca rechacen una lista válida. Textos
  en `es` y `en`; véase `docs/SELINUX.md`.

- **SELinux: interfaz de contextos de archivos y puertos (PR 5b, refs #202).** Nueva
  página «Contextos» en la ventana de Seguridad (SELinux › Contextos), con las pestañas
  Archivos y Puertos: añadir, quitar y reetiquetar reglas de archivos, y añadir y quitar
  reglas de puertos. Ningún formulario ejecuta nada: abre la tarjeta de confirmación con
  la orden exacta de la vista previa y la nota de Polkit, y solo «Confirmar» la aplica si
  la vista previa es la del cambio. Las reglas locales de puertos se cargan con un paso
  explícito («Cargar personalizaciones completas») y se pasan como último argumento de
  `set-port` y `remove-port`. Plazos de 160 s por regla y 300 s por reetiquetado; un
  resultado parcial ofrece reintentar, reetiquetar de nuevo o deshacer, y los tres piden
  otra vista previa. Nada se lee al abrir la página. Un plazo agotado sin parcial (puerto
  o reetiquetado), un puente que se cierra de forma anómala o una respuesta ilegible de un
  cambio se tratan como incierto: borra la lista de puertos y ofrece reintentar,
  y también reetiquetar de nuevo si lo había; el reetiquetado solo se acepta si su ruta
  es la base de la regla o está por debajo. Tras un fallo del comando se ofrece
  «Reintentar en una terminal» (vista previa y confirmación, `systemd-run --user`, sin
  elevar la interfaz), y cada puerto único enlaza con «Abrir N/proto en Cortafuegos»,
  que solo rellena el formulario. Textos en `es` y `en`; véase `docs/SELINUX.md`.

- **SELinux: backend de contextos de archivos y puertos (PR 5a, refs #200).** Nuevas
  acciones del puente `preview-context`/`set-context`, `preview-port`/`set-port`,
  `preview-relabel`/`relabel`, `preview-remove-context`/`remove-context` y
  `preview-remove-port`/`remove-port`, con gramática cerrada (tipos de una lista,
  raíces `/srv`, `/mnt`, `/media`, `/var/www` y `/home` por componentes, sufijo
  `(/.*)?`) y la orden exacta como vista previa. El patrón no admite `+` (en la
  expresión de `semanage` repite el carácter anterior) y `semanage` recibe cada `.`
  escapado como `\.`; el resto del sistema usa el texto literal. Una regla cuyo
  componente empieza por `*`, `?` o `{` puede quitar la `/` anterior y el conflicto
  se calcula desde el componente previo. `semanage fcontext -a` y
  `restorecon -R` son pasos separados: si falla el primero no corre el segundo, y si
  falla el segundo el resultado es parcial con reintento y reversión; quitar una regla
  (`semanage fcontext -d` y `restorecon -R`) es igual, en la misma tarjeta y sin paso
  aparte. Un primer paso con el plazo agotado también es parcial, con reintento de la
  misma acción. `restorecon` ya no lleva `-v` (su salida podía superar el límite y
  matar el proceso) y su salida se descarta, de modo que la vista previa y lo ejecutado
  son la misma orden. Nuevo `lib/swayshell/selinux_preflight.py`: solo lecturas sin
  privilegios (modo, `file_contexts.local`, `.subs` y `.subs_dist` de la política de
  `/etc/selinux/config`, enlaces, montajes anidados) que solo pueden rechazar más, con
  detección de conflictos más estricta (mismo patrón con o sin `(/.*)?`, ascendiente,
  regla por debajo con sus componentes como expresiones regulares, y base igual o bajo
  el origen de una equivalencia, sin mirar el destino). Un primer paso que agota su
  plazo ofrece también el reetiquetado pendiente (`relabelRetry`) y la reversión de la
  baja reetiqueta la carpeta. Las reglas de puertos no se pueden leer sin
  privilegios: la acción explícita `list-local-ports` (`pkexec semanage port -l -C`)
  las devuelve a la interfaz, que las pasa como parámetro JSON validado; aplicar no
  vuelve a listar. Las reglas `sctp` y `dccp` se ignoran. Claves de error y de
  resultado nuevas en `es`/`en`; `docs/SELINUX.md` y el diseño describen la decisión.

- **SELinux: interfaz de booleanos (PR 4b, refs #198).** Nueva página «SELinux ›
  Booleanos» en la ventana de Seguridad (`SelinuxBooleansView.qml`, se llega también
  desde «Ver booleanos» del Resumen): búsqueda, filtros por grupo deducidos del nombre y
  una fila con interruptor por booleano (lista cortada a 50 filas con «Mostrar más»). Un
  interruptor nunca cambia nada por sí mismo: abre la confirmación con la orden exacta de
  `preview-boolean` y el selector «Hasta reiniciar» / «Permanente»; cancelar devuelve el
  interruptor al valor real. Solo al confirmar, y solo si la vista previa es exactamente
  ese cambio, `SelinuxService` lanza `set-boolean` (el único `pkexec setsebool`, con
  Polkit); la interfaz nunca se eleva. Tras aplicar se lee la lista de nuevo y se
  ofrece «Revertir {nombre} a {valor}» y, tras un cambio que falló (`selinux.apply_failed`;
  el puente no distingue una autorización denegada de una orden que falla), «Reintentar en
  una terminal»: ese botón no lanza nada, vuelve a abrir la confirmación con una vista
  previa nueva de la orden exacta y solo su «Confirmar» abre la terminal. La ventana limita
  el marco a 760 px (o el 85 % de la altura) y el contenido se desplaza dentro; con el
  teclado, el foco visible se desplaza a la vista. Al abrir la confirmación la página
  sube para mostrar la tarjeta y al cerrarla vuelve a la posición anterior (salvo si se
  cancela al cambiar de página); el foco vuelve al interruptor de origen. Los botones
  de duración y de filtro informan `Accessible.checked` (`IconButton` tiene
  `checkable`/`checked`). Claves nuevas `selinux.*` y `security.nav_selinux_booleans`.
  La lista se lee solo al abrir la página (sin sondeos al arrancar). `errorKeys` del
  servicio cubre ahora todas las claves de error `selinux.*` del backend (una prueba las
  compara con `ERROR_KEYS`). Textos es/en con las mismas claves y pruebas de ejecución
  (interruptor al cancelar, vista previa que no coincide, resultado, búsqueda y corte).
  Límites: no hay filtro «Modificados» ni `semanage` y las etiquetas son los nombres
  técnicos.

- **SELinux: backend de booleanos (PR 4a, refs #196).** `lib/swayshell/selinux.py`
  añade `validate_boolean()`, `build_set_boolean()` y `preview_command()` (funciones
  puras, sin entrada ni salida): el nombre debe estar literalmente en la lista de
  `getsebool -a` de la misma consulta, el valor es solo `on` u `off` y `persistent`
  debe ser un `bool`; el argv es `[pkexec, setsebool, (-P,) nombre, valor]` con rutas
  absolutas y la vista previa es `shlex.join` de ese mismo argv. El puente
  `shell/core/selinux_cli.py` añade `preview-boolean` (solo vista previa) y
  `set-boolean` (`pkexec setsebool`, 75 s en sesión y 160 s permanente, con la
  validación repetida justo antes de ejecutar) y el modo `--terminal` (solo con un
  código de idioma conocido, `es` o `en`, y sin `systemd-run`); el resultado
  trae `command` y `previousValue` para la reversión. Como `swayshell.service` tiene
  `NoNewPrivileges=yes`, el argv validado se lleva dentro de `systemd-run --user`
  (`systemd_run` en la lista de binarios, como el cortafuegos): la vista previa sigue
  siendo `shlex.join` del argv validado y lo ejecutado es exactamente ese argv. El
  límite de tiempo también rige con un ejecutor inyectado; si al vencer no se puede
  matar el proceso (`PermissionError`, `ProcessLookupError`) no se propaga ningún
  error y `selinux.timeout` devuelve `command` y `previousValue` con un mensaje que
  avisa de que el cambio pudo aplicarse. `pkexec` y `setsebool` deben estar en sus
  rutas oficiales, no en cualquier ruta absoluta. El argv envuelto se lanza con
  `LC_ALL`, `LANG`, `XDG_RUNTIME_DIR` y `DBUS_SESSION_BUS_ADDRESS` (estas dos solo si
  existen) para que `systemd-run --user` llegue al bus de usuario desde
  `swayshell.service`; las lecturas siguen con el entorno mínimo. Un cambio de
  sesión a un valor que el booleano ya tiene no ejecuta nada y devuelve
  `selinux.boolean_unchanged`; uno permanente muestra la vista previa y ejecuta siempre
  `setsebool -P`, porque `getsebool -a` solo informa del valor en ejecución y no del
  persistente. Lista blanca estricta de
  acciones y argumentos; con UID 0 se rechaza y nunca se desactiva SELinux.
  `setsebool` y `pkexec` buscados por ruta absoluta, `setsebool` en los
  mapas de paquetes de `scripts/install.sh` y en `APPROVED_PROGRAM_PATHS`, claves
  `selinux.*` es/en en paridad y pruebas en `tests/unit/test_selinux.py`.
  Documentado en `docs/SELINUX.md`.

- **Seguridad: correcciones de la revisión de la ventana unificada (refs #194).**
  Mientras el cortafuegos trabaja o la terminal pide la clave, la página del
  cortafuegos no cede la selección (`selectPage`, barra lateral, pestañas y
  `openOn`), y el teclado y la visibilidad de la superficie solo dependen del
  cortafuegos en esa página, no en la de SELinux. `open security` vuelve a la
  última sección visitada (`SecurityWindow.openModule()` y `lastPage`; SELinux la
  primera vez) y `openOn(pantalla)` sin página sigue abriendo el cortafuegos. El
  contenido pasa a `SecurityWindowBody.qml` con marco de hasta 920 px, barra
  lateral de 196 px, grupos SELINUX y CORTAFUEGOS y, por debajo de 820 px,
  pestañas en un `Flow`. Las claves de error del puente se limitan a una lista
  blanca en QML y en `selinux_cli.py` (`error_key()`); cualquier otra se muestra
  como `selinux.read_failed`. Tras un tiempo agotado «Volver a leer» espera a que
  el proceso termine (antes se habilitaba sin poder leer); el intérprete que no
  arranca da `selinux.read_failed`. Al releer sobre un estado ya mostrado la
  tarjeta se atenúa y muestra «Leyendo el estado de SELinux…». `openOn` con la
  ventana abierta mueve el foco a la página nueva y salir del cortafuegos cancela
  su confirmación. Un `IconButton` desactivado conserva foco y rol de botón y
  expone «No disponible ahora»; los textos fijos (reloj, aviso) usan
  `staticDisplay`. Pruebas de ejecución con quickshell en
  `tests/unit/test_security_window.py` (que ahora falla si falta quickshell) y
  `tests/unit/test_selinux.py`. Documentado en `docs/SELINUX.md`.

- **Seguridad: ventana unificada y resumen de SELinux (PR 3, refs #194).** Nueva
  `shell/core/SecurityWindow.qml` con barra lateral (SELinux › Resumen y
  Cortafuegos) que sustituye a `FirewallWindow.qml` (eliminada): mismo marco,
  Esc, clic fuera y ocultación mientras la terminal pide la clave, navegación por
  teclado (Tab y flechas) y `openOn(pantalla, página)` con `selinux` o `firewall`
  (predeterminada). `swayshell open firewall` sigue igual; `open selinux` abre
  la sección de SELinux y `open security` la última visitada; el menú de inicio añade Seguridad
  › SELinux. `SelinuxService.qml` ejecuta `selinux_cli.py summary` solo al abrir
  la página o con «Volver a leer» (nunca al arrancar) y descarta cualquier
  salida que no tenga la forma exacta del puente. `SelinuxSummaryView.qml`
  muestra Enforcing (verde), Permissive (amarillo, «Solo registro») y Disabled
  (rojo, sin tocar el arranque), o el mensaje `selinux.*` si no está disponible;
  «Esta interfaz no permite desactivarlo». Solo usa tokens de `Theme`. Cadenas es/en
  en paridad y pruebas en `tests/unit/test_security_window.py`. Documentado en
  `docs/SELINUX.md`.

- **SELinux: backend de solo lectura (PR 2, refs #188).** Nuevo
  `lib/swayshell/selinux.py` con `read_summary()` (modo `enforcing`,
  `permissive` o `disabled`, política cargada, modo configurado y qué binarios
  existen) y `read_booleans()` (`getsebool -a` como lista ordenada de nombre y
  valor `on`/`off`, sin inferir persistencia), y el puente
  `shell/core/selinux_cli.py` (`summary` y `booleans`, salida JSON). Estas
  lecturas solo usan `sestatus`, `getenforce` y `getsebool`, buscados por ruta
  absoluta (nunca por `PATH`), sin shell, con argv fijo, tiempo límite, entorno
  mínimo `LC_ALL=C` y salida acotada (lo que la supera se rechaza, no se trunca).
  El análisis es estricto: nombres que no cumplen `^[A-Za-z][A-Za-z0-9_]{0,127}$`, líneas
  malformadas o con caracteres de control se descartan enteras; sin binarios el
  estado es `unavailable` sin excepción; con UID 0 se rechaza. No ejecuta nada
  al importar ni al arrancar y nunca desactiva SELinux. Rutas nuevas en
  `APPROVED_PROGRAM_PATHS`, cadenas `selinux.*` es/en en paridad y pruebas en
  `tests/unit/test_selinux.py`. Documentado en `docs/SELINUX.md`.

- **Cortafuegos: tarjetas de Seguridad y vista previa exacta (PR 1b, refs #150).**
  Nuevas `SecurityCard`, `CommandConfirmationCard` y `MissingPackageCard`
  (`shell/core`, solo tokens de `Theme`, sin privilegios). Antes de confirmar un
  cambio privilegiado la interfaz muestra lo que se ejecutará: el argv `pkexec`
  exacto con «Copiar», o la llamada D-Bus real (destino, método, parámetros y
  firma) sin comando ni «Copiar»; la activación de firewalld es un `StartUnit`
  de systemd. La vista previa la construye Python con los mismos constructores
  que la ejecución (`preview_command`, `preview_dbus`, `preview_call`,
  `preview_action`) y se expone en solo lectura con `firewall_cli.py preview`;
  no se solicita al arrancar y, mientras no esté cargada, «Confirmar» queda
  bloqueado. Iconos nuevos `shield`, `port` y `copy`; cadenas es/en en paridad;
  pruebas de coincidencia carácter a carácter y de la tarjeta; sin colores
  fijos en los QML nuevos. No cambia lo que se ejecuta. Tras la revisión:
  «Confirmar» solo ejecuta si los argumentos de la acción coinciden con los
  previsualizados (si no, no ejecuta y repite la vista previa); la vista previa
  del respaldo `gdbus` usa el mismo ejecutable que el cliente
  (`gdbus_executable()`) y, sin `gdbus`, lo indica sin inventar ruta; la tarjeta
  explica que los valores de `--setenv` se ocultan con «…» a propósito; y
  «Copiar» copia todos los pasos en orden de ejecución (cada llamada D-Bus como
  su comando `gdbus` real, y después el comando `pkexec`) y solo avisa de que no
  copia todo cuando un paso no tiene comando (sin `gdbus`); una llamada D-Bus
  sola, como la activación de firewalld, sigue sin «Copiar». Además «Confirmar»
  también exige que el motor y la zona de la vista previa sean los actuales.

- **Cortafuegos: retirada del apagado (#184).** Se elimina del código toda
  acción de desactivar o detener el cortafuegos, en firewalld y en UFW:
  `argv_set_enabled` ya no construye `ufw disable` (llamarla con `False` lanza
  `FirewallError`), `StopUnit` sale de `METHODS` y `WRITE_METHODS` en
  `firewalld_dbus.py` y `FirewalldClient.set_enabled(False)` lanza
  `FirewallError`. La acción `set-enabled` solo admite `on`. En la interfaz se
  retiran el interruptor de apagado y la confirmación «disable»: con el
  cortafuegos activo el estado es de solo lectura y el botón «Activar
  cortafuegos» solo aparece cuando está detenido. Se eliminan las cadenas
  `firewall.confirm_disable` y `firewall.disabled_saved` (es/en). En UFW,
  `set-enabled on` relee el estado tras activar y, si sigue inactivo, devuelve
  `firewall.change_uncertain` en vez de `firewall.enabled_saved`, igual que
  firewalld; la prueba QML cubre que «Activar cortafuegos» despacha `activate()`
  y que desaparece con el cortafuegos activo.

- **Tokens de estado fijos en `Theme.qml` (#182).** `Theme.statusGood`, `Theme.statusWarn` y
  `Theme.statusBad` (verde, amarillo y rojo clásicos) tienen cada uno dos valores literales,
  uno para superficies oscuras y otro para claras, que no se leen de `themes/*.json` ni de la
  paleta del usuario: ningún tema puede cambiarles el tono. Theme elige entre los dos el que
  mejor contrasta con la superficie realmente pintada (`Theme.surface`), no según el modo,
  porque un tema puede pintar una superficie clara en modo oscuro (Eleven). Con ello alcanzan
  una relación de contraste de al menos 4.5 frente a la superficie y al fondo del panel de
  todos los temas incluidos, en modo oscuro y en claro. Son la única excepción a «sin colores
  fijos» y sirven a los indicadores de estado de la interfaz de Seguridad. Pruebas en
  `tests/unit/test_theme.py`, que además impiden colores fijos en el QML de Seguridad,
  cortafuegos y SELinux (hex, nombres de color en propiedades `color`/`*Color` y en ternarios,
  y `Qt.rgba/hsla/hsva/tint/lighter/darker` con un canal o nombre literal) y comprueban que la
  elección sigue a la superficie de la paleta y de la paleta del usuario. Una paleta o una
  superficie arbitraria, como un gris medio, no tiene garantía de contraste 4.5 con solo dos
  tintas.

## v0.1.121

- **Sin sondeos al arrancar: la comprobación de ejecutables y `CanHibernate` esperan a su
  panel (auditoría M2b, #179).** `LocalRunner` ya no lanza `test -x` al crearse: la
  comprobación solo corre cuando alguien llama a `check()` o justo antes del primer `run()`
  (que espera al resultado y termina con `finished(-1)` si falta el ejecutable). Cada
  consumidor la pide al abrir su panel o vista: energía y menú de inicio (junto con
  `CanHibernate`, que ya no se lee al instanciar `PowerService`), perfiles de energía, sondeo
  de gamma, información del sistema y atajos. La luz nocturna cuenta como disponible hasta que
  un sondeo no halla `wlsunset` ni `gammastep`: su panel y el de controles la comprueban al
  abrirse, y `toggle()` la comprueba antes de arrancar (sin ninguna llamada a `check()` al
  crear el servicio ni al activar el módulo). El gamma de los controles espera a que los dos
  sondeos de luz nocturna hayan terminado (`checked`): como `available` es optimista, sin
  esa espera `gamma_probe.py` se lanzaría antes de saber si hay herramienta, y con ni
  `wlsunset` ni `gammastep` no se lanza nunca. `SysfsService` no comprueba `brightnessctl`
  al haber una luz de fondo: `writable` es «no falta» y el primer `run()` lo sondea; si
  entonces falta, muestra «falta brightnessctl» (`brightness.missing`) en vez del falso aviso
  de permisos y sin la espera exponencial de reintento. En el panel de controles, el brillo
  (`Backlight`: `brightnessctl info` y su lectura cada 10 s) y el Bluetooth (`bluetoothctl
  show` con su sondeo periódico) solo se leen mientras hay un panel abierto (`watching`),
  y cada apertura lee una vez. El módulo Bluetooth suelto tampoco ejecuta nada al arrancar
  (ni `test -x` ni `bluetoothctl show`): su widget es visible mientras el usuario tenga el
  módulo habilitado (`available` optimista, como la luz nocturna) y su panel, o el de
  controles, pide la primera lectura y mantiene el sondeo mientras está abierto
  (`watch()`/`unwatch()`); si falta `bluetoothctl`, el widget se oculta y no se vuelve a
  intentar; si una lectura falla, se oculta y se reintenta con espera creciente (30 a 300 s)
  hasta que una lectura funciona y reaparece, sin ejecutar nada mientras no haya habido
  un fallo ni un panel abierto. No se puede encender ni conectar nada antes de la
  primera lectura. Las lecturas de Sway (áreas de
  trabajo y barra de tareas) usan un `LocalRunner` con `declared: true` para `swaymsg`, que
  forma parte de Sway: arrancan sin `test -x` previo. Pruebas en `tests/unit/test_shell_ui.py`,
  que fallan si queda un `check()`, un `Process` con `running: true` o un `Timer` de sondeo con
  `triggeredOnStart` activo al arrancar en esos servicios.

- **Agente de autenticación: canal persistente en vez de un proceso por segundo (auditoría A2, #165).**
  El shell ya no lanza `quickshell ipc` cada segundo para mantener vivo al agente de polkit. Ahora
  mantiene un socket Unix privado (`$XDG_RUNTIME_DIR/swayshell-polkit.sock`, modo 0700, solo el propietario, sin red):
  envía el estado (bloqueo y monitor) al conectar, cuando cambia y cada segundo como latido, por el
  mismo socket y sin crear procesos; así el agente se recupera solo en el siguiente latido si se
  bloqueó por un parón del shell. El agente conserva el bloqueo preventivo (3 s sin líneas válidas)
  y se bloquea al instante si el socket se cierra, valida y limita cada línea, el shell reintenta cada 2 s y avisa
  una sola vez por interrupción. La unidad `swayshell-polkit.service` borra un socket huérfano al
  arrancar; hay que ejecutar `scripts/install.sh` para actualizarla.

- **VPN: icono propio de WireGuard en el módulo VPN (#170).** El panel VPN y el indicador de la
  barra muestran un icono propio del proyecto para los túneles WireGuard, que no es el logotipo de
  WireGuard: `shell/icons/vpn/wireguard.svg`, un escudo con una W dibujado para el proyecto, sin
  descargas ni dependencias. Se obtiene mediante `Icons.wireguardSource`.
  En la barra sustituye al candado solo mientras un túnel WireGuard está activo o
  levantado sin respuesta (el color sigue indicando el estado) y el aviso añade
  «· WireGuard»; sin túnel activo, o antes de la primera lectura, se mantiene el glifo.
  Cada túnel del ayudante declara `kind: "wireguard"` y no se añade ningún sondeo al arrancar.
  `BarModule` admite `iconSource` e `iconTone`.

- **Guía de contribución: depuración de QML (#169).** `CONTRIBUTING.md` explica que
  Quickshell 0.2.1 oculta `console.log` y que se depura con
  `QT_LOGGING_RULES=qml.debug=true`; una prueba comprueba la nota.

- **RPM de ChatGPT: se rechaza un paquete sin firma (auditoría C02, #166).** `rpm -K`
  sale con 0 cuando el paquete no está firmado y solo valida los resúmenes
  (`digests OK`). Ahora la instalación exige `signatures OK` en su salida; sin ella
  se cancela con un aviso (es/en) antes de pedir confirmación y de invocar `sudo`.
  `rpm -qip` y `rpm -K` corren con `LC_ALL=C` para que no dependa del idioma (en
  español un RPM firmado se rechazaba). No se añaden descargas ni claves.

- **Pruebas del validador SVG de los iconos web (#167).** Nuevas pruebas en
  `tests/unit/test_webicons_svg.py`: cualquier carácter más allá de `~` (U+007F, controles
  U+0080–U+009F, espacios, cifras y letras de otras escrituras) se rechaza en cada patrón
  salvo en los ids y sus referencias; cada límite (escala 64, valor máximo, `miterlimit`,
  `viewBox`, tamaño del documento, grosor del trazo y alcance de `d`/`points`) se acepta justo
  en el límite y se rechaza una centésima por encima; y las clases, los cuantificadores y la
  anticipación del exponente de los patrones se comprueban en sus extremos. Sin cambios en
  `shell/`.

- **Sin sondeo de fondos al arrancar con pantalla de bloqueo propia (auditoría M2a, #164).**
  `WallpaperService` ya no lanza `wallpapers.py probe` (que podía invocar `quickshell ipc`)
  cuando `PowerService` usa la pantalla de bloqueo nativa, porque ese resultado se
  ignoraba. La propiedad `probeLock` gobierna el sondeo; sin pantalla de bloqueo propia
  el comportamiento no cambia.

- **Capturas: carpeta de imágenes del usuario y fallos de grim (auditoría B6).** Las
  capturas se guardan en `Screenshots` dentro de `XDG_PICTURES_DIR` (leído como texto
  de `user-dirs.dirs`, sin ejecutarlo; solo `$HOME/...` o rutas dentro de `$HOME` sin
  `..`, si no `~/Pictures`), sin crear `~/Pictures` con permisos 0700 donde la carpeta
  es `~/Imágenes`. Ctrl+Print ya no devuelve éxito cuando grim falla: usa un archivo
  temporal privado y no llama a wl-copy con datos vacíos.

- **Preferencias de aplicaciones del menú (auditoría B7).** Se ignoran `XDG_CONFIG_HOME` y `XDG_STATE_HOME` relativos, las escrituras de `applications.json` se serializan con un bloqueo (`.applications.lock`, 0600) para que dos procesos no pierdan entradas, y fijar una aplicación cuando ya hay 48 se rechaza con error en vez de descartarla en silencio (desfijar sigue funcionando; el menú ya muestra el aviso de preferencias).

- **Aplicaciones web con icono propio en la barra.** Cada acceso nuevo declara en
  `StartupWMClass` el nombre que Chromium, Chrome o Brave dan a su ventana en Wayland
  y se abre en el perfil `Default` del navegador, para que ese nombre no cambie. Los
  accesos ya creados lo obtienen al eliminarlos y volver a crearlos. La clase se
  conserva entera aunque la URL tenga 2048 caracteres. Al crear se rechazan las URL que
  el navegador reescribe (segmentos `.`/`..` o `%2e` en la ruta, IPv4 no canónica,
  IPv6 con IPv4 incrustada o corchetes sin una IPv6 válida, que antes podían cortar la
  creación con una excepción) y las que abrirían una ventana indistinguible de la de
  otro acceso o la de cualquier otra aplicación de escritorio que ya declare esa clase o
  cuyo archivo `.desktop` se llame igual.

- **Pantalla: restaurar el modo sin confirmar al cerrar el panel (auditoría
  M4).** El panel recuerda el último modo confirmado de cada pantalla hasta que
  una escritura de modo acierta a restablecerlo o se confirma un modo, también
  tras un fallo y en varias pantallas, y lo restaura al cerrarse. Volver a
  elegir ese modo reintenta la restauración sin pedir confirmación.

- **Correcciones de la auditoría (B2, B3).** `JSON.parse` protegido en `SystemInfoService` y
  `WorkspaceService` (conservan el estado anterior ante una línea dañada) y
  `ConfigurationWriterService` solo pasa variables de entorno definidas.

- **Paquetes: cerrar la ventana detiene la lectura (auditoría M5).** Cerrar la ventana de paquetes o cambiar de catálogo detiene la lectura en curso, y la carga solo cuenta la lectura del catálogo actual con la ventana visible. El lector (`maintenance.py`) atiende SIGTERM saliendo con 143, de modo que `subprocess.run` mata también a su consulta `dnf5`/`flatpak` en vez de dejarla huérfana y sin límite. Antes, abrir enseguida otra vista dejaba el indicador de carga pegado hasta que acababa la lectura anterior (hasta 90 s).

- **ScriptProcess: muerte por señal y parada al destruir (auditoría M3).** La muerte por señal de un script se notifica siempre como `exited(-1)`, en vez del número de señal, que se confundía con un código de salida normal. Al destruirse su dueño, ahora se envía antes SIGTERM al hijo (antes solo recibía el SIGKILL del destructor). El script no tiene entrada estándar; `startDetached` no cambia.

- **Iconos SVG con lista blanca.** Los SVG se leen como XML y solo admiten
  formas, grupos, degradados y recortes, con atributos de geometría y
  presentación y límites de tamaño y coste. Ya no se aceptan los SVG con filtros,
  máscaras, patrones o `<use>`, ni con `<style>`, imágenes, texto, animaciones,
  `class` o `DOCTYPE`, ni los mal formados (un prefijo sin declarar o algo antes
  de la declaración XML), ni los que no tienen `viewBox` y miden en porcentaje o
  en unidades físicas, ni `preserveAspectRatio` con `slice` o `none`, ni números
  con más de 32 cifras seguidas, sin cifras tras el punto o con un exponente de
  más de dos, ni comas sobrantes en una transformación, entre transformaciones o
  en el `viewBox`, ni trazos de grosor negativo, ni `transform` en la raíz, ni
  valores de `style` acabados en espacio o declaraciones vacías salvo tras el
  último `;`, ni recortes o coordenadas de trazado por encima de sus límites; en su lugar se
  muestra el icono de respaldo. Los iconos ya
  guardados en caché se vuelven a validar al leerlos; los que no pasan se
  descargan de nuevo. Los iconos empaquetados de Antigravity, Lutris, WhatsApp y
  «Ejecutar .exe» se adaptaron a estas reglas. Detalles en
  [docs/STARTMENU.md](docs/STARTMENU.md).

- **AUR solo en Arch (auditoría B1).** `execute_catalog` (instalar AUR) y `execute_packages`
  (quitar AUR) devuelven 2 al inicio fuera de Arch, sin tocar ayudantes ni paquetes.
  Instalar el componente `yay` también devuelve 2 fuera de Arch, sin ejecutar nada ni
  pedir confirmación.

- **Herramientas de IA: lista aprobada explícita.** La regla 1 de `AGENTS.md`
  enumera cada herramienta del menú Instalar → AI con su método y su fuente
  (Antigravity, Claude, Grok y Hermes con su instalador oficial, ChatGPT con su
  RPM, y Codex, OpenCode y Pi con npm). Las pruebas fallan si se añade o cambia
  una herramienta o una URL sin aprobarla, o si cambia el código Python que
  nombra `curl`, `wget`, `npm` o un shell como orden (en las formas y con los
  límites que describe `AGENTS.md`). No cambia el comportamiento del menú.

- **VPN: eliminar perfiles WireGuard e importar con selector de archivos.** El
  panel permite eliminar un perfil tras confirmarlo (la confirmación se descarta
  si cambia el estado de los túneles) e importar un `.conf` elegido con el
  selector de archivos del sistema.

- **Arch: los módulos ya encuentran sus paquetes.** La comprobación de paquetes
  de cada módulo solo preguntaba a `rpm`: en Arch el menú de inicio quedaba fuera
  por paquetes «ausentes» y todos los opcionales se daban por no instalados.
  Ahora en Arch se consulta `pacman` con los nombres de Arch, los avisos muestran
  esos nombres y el instalador exige y ofrece `python-gobject` y `glib2`. Para
  Bluetooth se comprueban y ofrecen `bluez` y `bluez-utils` (`bluetoothctl`).

- **Audio: elegir cualquier salida o entrada.** El panel de audio y los ajustes
  rápidos muestran, además de los dispositivos, los puertos de cada uno (altavoz,
  auriculares…) y las salidas o entradas que requieren cambiar el perfil de la
  tarjeta (HDMI, por ejemplo). Usa `pactl` (`pulseaudio-utils` en Fedora,
  `libpulse` en Arch) solo al abrir el panel y al cambiar; sin él queda la lista
  de dispositivos. Los puertos elegidos mientras `pactl` trabaja esperan su turno,
  un dispositivo se usa al instante (y se vuelve a aplicar tras un cambio de
  perfil), y por cada dirección gana el último clic. El instalador ofrece el
  paquete que falte. Los paneles avisan si los puertos no se pueden leer o
  cambiar, o si un cambio de perfil elimina el dispositivo que habías elegido y
  no vuelve; las filas de dispositivos, puertos y aplicaciones conservan el foco
  del teclado al actualizarse; y con dos tarjetas de nombre parecido cada una
  mantiene sus propios puertos. Un fallo puntual al cambiar de perfil se
  reintenta; cada petición tiene un único plazo de 15 segundos para empezar
  intentos; y si el puerto no llega a usarse se vuelve al perfil anterior, con
  hasta 3 intentos. Tras pedir un cambio de perfil, aunque no se pueda volver al
  anterior, la lista se lee cuando la tarjeta declara el perfil que quedó puesto
  (si el cambio o la restauración se rechazan o no responden a tiempo y no consta
  cuál es, el que declare) y tiene sus dispositivos (no los que el perfil anterior
  aún no ha retirado),
  dentro del mismo plazo; también se espera a las salidas y entradas cuando se usa
  un puerto del perfil activo cuyo dispositivo aún no estaba. Si la lectura de esa
  lista falla, se reintenta; un cambio correcto sigue contando como correcto y, si
  no se puede leer, los paneles conservan lo que sabían y avisan de que puede no
  estar al día. Pasado el plazo no empieza ningún cambio de puerto ni de
  predeterminado. Una fuente «monitor» no se ofrece como entrada.

- **Modos de energía con `tuned-ppd`.** El panel de batería ya no los muestra
  deshabilitados cuando falta `powerprofilesctl`, y el instalador no ofrece
  `power-profiles-daemon` si `tuned-ppd` está instalado. Si el servicio de
  perfiles no responde, los botones quedan deshabilitados, y un cambio rechazado
  ya no se muestra como aplicado: aparece un aviso. Con el panel abierto, los
  cambios hechos desde fuera se reflejan también cuando el modo activo deja de
  ser uno de los tres (no queda ninguno marcado) y cuando vuelve a serlo. Los
  modos ya no se consultan al arrancar, sino al abrir el panel.

- **La VPN solo se muestra conectada si el túnel responde.** El candado cerrado
  exige que la interfaz WireGuard haya recibido tráfico. Un túnel activo que
  todavía no ha recibido nada usa un tercer estado, **VPN conectando / sin
  respuesta**, con otro icono y el color de aviso, también indicado en su fila
  del panel. La serie de comprobaciones solo corre mientras haya un túnel activo
  sin respuesta: cada acción en el panel (abrirlo, actualizar, conectar,
  desconectar o importar) permite como mucho cinco cada 2 s y tres cada 15 s,
  aunque se cierre el panel. Al arrancar no hay ninguna. La comprobación no
  sustituye el aviso de una acción fallida.

## v0.1.120

- **Menú de Inicio: correcciones.**
  - **Todas las aplicaciones** muestra solo lo instalado; lo que falta se instala
    desde **Instalar** o desde la búsqueda general.
  - Cada elemento de **Instalar → Desarrollo** y **Creación y streaming** tiene
    su icono. **Krita** lleva un pincel, y **Acento** y el paso de tema, una
    paleta.
  - La máquina virtual aparece como **Windows**, con el icono de Windows.
  - Los juegos quedan solo en **Instalar → Gaming**: los instalados se ven
    atenuados y no hacen nada al pulsarlos. **Eliminar → Gaming** se mantiene.
  - Accionar un interruptor ya no cierra el menú.
  - **Eliminar** solo lista las secciones con algo que quitar, también en la
    búsqueda.
  - **Más opciones** (diseño Eleven) recuerda si estaba abierta o cerrada.

- **La VPN recuerda cómo la dejaste.** Los perfiles WireGuard quedaban con la
  autoconexión de NetworkManager activada y apagarlos no la cambiaba, así que
  volvían a conectarse en cada inicio. Ahora cada interruptor guarda la elección
  en `connection.autoconnect` y un perfil recién importado queda desconectado
  hasta que lo enciendas, también si el archivo se acorta mientras se importa y
  el panel avisa del fallo. Si no se puede guardar, o el perfil importado sigue
  conectado, el panel lo avisa (un perfil importado se intenta desconectar aunque
  falle el guardado), y tras una acción fallida vuelve a leer el estado real.
  Apagar un túnel que ya estaba inactivo también guarda la elección. No se sondea
  nada al arrancar. Los perfiles creados con otras herramientas o importados
  antes conservan su autoconexión hasta que uses su interruptor.

## v0.1.119

- **Versión del proyecto en `VERSION`.** El archivo `VERSION` (`0.1.119`) fija la
  versión del proyecto y de sus publicaciones firmadas.
- **Instalación rápida siempre a la última versión.** El comando del README y de
  `docs/INSTALACION.md` es `git clone --depth 1` del repositorio oficial, sin
  `--branch` ni etiqueta: la copia queda en `main` siguiendo a `origin`, como
  exigen las actualizaciones del menú y el bootstrap. El instalador conserva el
  paso que crea `main` en una copia hecha antes en una etiqueta. Las pruebas
  comprueban que el comando no fija versión, sin descargas ajenas ni tuberías a
  un shell, y ejecutan el instalador real sobre un clon recién hecho y sobre
  uno con etiqueta.
- **README breve.** El README queda en unas 60 líneas (qué es, instalación en un
  comando, primeros pasos y enlaces). El detalle pasa a `docs/FUNCIONES.md`
  (componentes, configuración, módulos externos, arranque manual e índice de la
  documentación), `docs/INSTALACION.md`, `docs/CI.md` y `CONTRIBUTING.md`; la
  instalación verificada con firmas sigue en `docs/INSTALACION.md`.
- **Pruebas de reglas sobre archivos de texto.** `tests/unit/test_project_rules.py`
  salta los binarios (por extensión y por bytes nulos), como los iconos PNG, y
  lo comprueba con una prueba propia.
- **Ajustes rápidos sin valores indefinidos.** `QuickSettings.qml` evita asignar
  `undefined` a propiedades `bool` y al destino de `Connections` cuando falta un
  servicio, sin cambiar el comportamiento.
- **Una sola detección de Arch.** El instalador usa `distribution()` de
  `shell/modules/startmenu/maintenance.py` (subcomando `is-arch`) y el panel
  «Acerca de» usa `lib/swayshell/distro.py` (`shell/modules/about/system_details.py`),
  la misma lógica de `os-release`. Se quita el gancho `SWAYSHELL_OS_RELEASE`, y un
  `os-release` ilegible cuenta como sistema que no es Arch, sin errores.
- **Detector de reglas más amplio.** `tests/unit/test_project_rules.py` une las
  líneas tras `&&`, `||` y `|`, detecta descargas ejecutadas en líneas posteriores
  (sin suma o firma de por medio), `| source /dev/stdin`, variables con una descarga
  que se ejecutan, `git clone` ajeno seguido de su instalador, `.repo` escritos sin
  descargador, repositorios activados con `--set-enabled`, `pip`/`gem`/`go`/`snap`/`brew`
  `install`, los comandos de SwayFX y cualquier otro sistema nombrado como
  referencia.
- **Servicio SSH solo de Fedora y Arch.** El menú de mantenimiento activa y
  desactiva `sshd.service` en Fedora y en Arch, sin ramas de Debian/Ubuntu. Al
  desactivar detiene también `sshd.socket`, si existe, para que el puerto no
  siga abierto; al activar solo usa `sshd.service`. Si `sshd.socket` está activo,
  el servidor cuenta como activo y el aviso no toma el puerto de `sshd_config`.
  Si no se puede leer el estado, no se ofrece activar. El cortafuegos acepta
  `ufw` solo en Arch.
- **Reglas del proyecto en el repositorio.** `AGENTS.md` fija las reglas
  obligatorias (solo Sway y repositorios oficiales de Fedora, sin sondeos al
  arrancar, sin telemetría, sin merge con CI en rojo ni sin revisión
  independiente) y `CLAUDE.md` lo importa. `tests/unit/test_project_rules.py`
  falla si los archivos versionados de `.github/`, `bin/`, `config/`, `docs/`,
  `examples/`, `i18n/`, `lib/`, `scripts/`, `shell/`, `systemd/`, `themes/` o de la
  raíz contienen SwayFX (`swayfx`, `layer_effects`, `blur_radius`), activación de
  COPR o descargas ejecutadas por un shell. Excluye solo `AGENTS.md`,
  `CHANGELOG.md` (citan los términos para enunciar reglas e historial) y `tests/`;
  los archivos que no son UTF-8 se leen con `errors="replace"`, no se omiten.
- **Prueba de reglas más precisa.** La detección separa en palabras y no depende
  de la forma exacta: `["dnf","copr","enable",x]`, `copr<TAB>enable` y
  `config-manager addrepo` cuentan como COPR. Las tuberías a un shell cubren
  `x|sh`, `sudo -E bash`, `env sh`, `ksh`, `fish`, `python3`, rutas absolutas,
  `|&`, comillas, `doas`, `busybox`, continuaciones de línea,
  `bash <(curl …)`, `sh -c "$(curl …)"` y descargar a un fichero y ejecutarlo; no
  marca `| sha256sum`, `|| shortName`, `case … sh)` ni `x | sh` sin descarga.
- **Excepción aprobada de COPR para mise.** `jdxcode/mise` y
  `copr:copr.fedorainfracloud.org:jdxcode:mise` solo se admiten en
  `shell/modules/startmenu/maintenance.py`, por literal exacto con límites de
  token (`jdxcode/mise-evil` y `evil/jdxcode/mise` fallan); cualquier otro COPR
  en ese archivo sigue fallando. `AGENTS.md` documenta esta excepción y la de
  umu-launcher (solo por acción del usuario, con SHA256 fijado).
- **Regla 8 en `AGENTS.md`.** El código específico de otra distribución (Arch) no
  puede ejecutarse en Fedora y debe quedar protegido por la detección de
  distribución.
- **Cortafuegos: solo la pista de Fedora.** `suggest_install_command` devuelve
  siempre `sudo dnf install firewalld && sudo systemctl enable --now firewalld` y
  se eliminan las ramas pacman/apt y sus constantes.
- **Ajustes rápidos y disposiciones Eleven/Crystal: sin controles duplicados.**
  1. El panel de ajustes rápidos **lista las redes Wi-Fi y los dispositivos
     Bluetooth emparejados**: conectar a un perfil guardado o (des)conectar un
     dispositivo ya no exige los módulos sueltos. Cada lista muestra tres filas y se
     desplaza, para que volumen y brillo sigan a la vista, y la fila con el foco del
     teclado se resalta. Las listas siguen al módulo suelto, no al tema: aparecen
     solo mientras `network` o `bluetooth` están apagados (también con el tema
     clásico) y no se muestran con el módulo suelto activo, para no duplicarlo. El
     panel pide los dispositivos Bluetooth al abrirse, solo cuando esa lista puede
     mostrarse.
  2. Las disposiciones **Eleven y Crystal apagan** `network`, `bluetooth`,
     `nightlight` y `audio` (los incluye el panel). No tocan `battery` (perfiles
     de energía) ni `brightness`. `undo` los devuelve (y reactiva `battery` y
     `brightness` si una copia de una versión intermedia los tenía activos y la
     configuración los dejó apagados, avisando de ello); los avisos de confirmación
     (es/en) lo mencionan.
  3. Para quien **ya tenía la disposición aplicada**: `swayshellctl eleven-layout
     tiles` y `swayshellctl crystal-layout tiles` aplican solo ese paso, sin
     repetir `apply` ni tocar el resto de la barra (ver `docs/TEMAS.md`).
     `crystal-layout tiles` se rechaza mientras exista la copia de Eleven (primero
     `eleven-layout undo`). Si `battery` o `brightness` tienen el manifiesto roto,
     `tiles` falla sin escribir nada (la copia conserva sus interruptores); solo
     avisa de los módulos que realmente reactivó.

- **`swayshellctl`: mensajes, ayuda y validación revisados.**
  1. `first-steps` explica por qué falla (sin Quickshell o sin respuesta del
     shell); `restart` traduce el error de systemd y limita la espera;
     `installer-preview` avisa si no hay pantalla gráfica en vez de volcar el
     error de Qt.
  2. `appearance` y `apply --appearance` validan el valor (por ejemplo
     `theme.source`) antes de guardarlo y distinguen ajuste desconocido, valor
     inválido y ajuste repetido; los avisos de ID inválido muestran el valor.
  3. `module trust` distingue un ID no instalado de una ruta; `module install
     --enable` muestra el bloque informativo una sola vez; `module remove`
     acepta `--yes`. Los módulos externos pendientes de autorización dejan de
     repetirse tras `appearance`/`set`/`apply --appearance` (`list` y `doctor`
     los siguen mostrando).
  4. La ayuda usa metavariables y textos en el idioma elegido (sin `value`,
     `operation` ni `show program's version…`) y describe `set lang|first-steps`,
     `enable`, `disable`, `bar-layout`, `exe-icons`, `update --yes`,
     `move --before/--after/--index`, `list --json` y los ajustes de
     `apply --appearance`.
  5. Los avisos de paquetes opcionales aceptan `wlsunset` o `gammastep` (basta
     uno); el shell ya no envía órdenes de desenfoque a Sway; el catálogo en
     español traduce Kernel, Hardware, Ping, Jitter, Hotspot, Web apps,
     Gaming, Firmware, Auto y Retro terminal.

- **`swayshellctl`, desenfoque y paleta de búsqueda: segunda revisión.**
  1. **Desenfoque (`WindowService.qml`)**: se elimina el envío de `blur` por
     IPC a las ventanas del shell y su sonda; swayshell solo soporta Sway
     oficial. El servicio queda sin `I3IpcListener`, sin `swaymsg` y sin
     reaplicado a las ventanas abiertas, y se borra
     `tests/unit/test_window_blur.py`. También se elimina la propiedad
     `Theme.panelBlur`.
  2. **Ayuda y errores de `argparse`**: el nombre del tipo entero sale del
     catálogo (`cli.type_integer`: «entero» / «integer»), así que `move --index
     abc` ya no mezcla idiomas. La ayuda de `set screen-off` menciona `nunca` y
     `never`, y la de `appearance` explica la transparencia
     (`cli.appearance_transparency_help`, antes sin usar).
  3. **`restart`** añade al mensaje el texto de `systemctl` (una línea, sin
     caracteres de control; `cli.restart_failed_detail`) y conserva el mensaje
     simple si no hay detalle. Las distribuciones de `bar-layout` ilegibles por
     profundidad o por un número enorme ya no inventan «línea 1, columna 1»
     (`cli.bar_layout_json_unknown`). Se elimina el filtro `skipped` de
     `configuration()`, que no se podía alcanzar: `resolve` rechaza antes una
     configuración que nombre un módulo ausente.
  4. **IPC no disponible**: si `WAYLAND_DISPLAY` no está definida (por ejemplo
     por SSH) el error lo dice (`cli.ipc_unavailable_no_display`).
  5. **`screen-off` y bloqueo**: `turn_screen_off` distingue «faltan
     `swayidle`/`swaymsg`» de «no hay sesión de Sway» y nombra la variable que
     falta (`WAYLAND_DISPLAY`, `SWAYSOCK` o ambas); lo mismo en
     `lock_session_fallback` y `swaylock_dependencies`, cuyo aviso de
     `systemd-run` queda aparte. Claves nuevas: `wallpaper.session_*`.
  6. **Pruebas nuevas** para mutantes que sobrevivían: aviso de autorización
     pendiente (`unrelated_to_modules` y `enable`, `disable`, `apply`,
     `apply --enable/--disable`, `set`), lista de subcomandos en los errores
     de «faltan argumentos», `first-steps` (exige código 0 y `true`), detalle de
     `bar_layout_invalid`, ayuda de `apply --enable/--disable`, validación
     previa de `appearance` (`tests/unit/test_appearance_validation.py`), el
     recorte `[:80]` de los ID inválidos y `layout tiles` con un módulo ausente.
     También se fijan los mensajes de `change_appearance` para un ajuste
     desconocido o repetido (`cli.unknown_appearance`,
     `cli.duplicate_appearance`, que van antes que el de valor inválido),
     `missing_session_error` con cada combinación de `WAYLAND_DISPLAY` y
     `SWAYSOCK` (vacía equivale a no definida) y el orden de
     `swaylock_dependencies` (herramientas, sesión y `systemd-run`), junto con
     el orden equivalente en `lock_session_fallback`.
  7. **Menú de Inicio**: la propiedad `palette` del panel pasa a
     `searchPalette` para evitar el aviso «Member palette … overrides»; el
     aspecto no cambia. `toggleSearch` sigue sin avisar fuera de Crystalshell
     (queda documentado en `shell/shell.qml` y fijado por una prueba).

- **Temas y disposición.**
  - Aplicar un tema con disposición (`eleven`, `crystalshell`) aplica su
    disposición también con `swayshellctl apply --appearance theme …` y al volver
    al tema tras usar otro. Elegir un tema sin disposición quita la aplicada;
    `--keep-layout` (en `appearance` y en `apply`) deja la barra como está. Los
    ajustes de apariencia y los `--enable`/`--disable` del mismo comando mandan
    sobre la disposición. Una copia para deshacer dañada o ilegible no impide
    cambiar de tema: se avisa y se conserva. Con la de Eleven dañada no se aplica
    Crystal, porque las copias solo se deshacen en orden. `undo` y `tiles`
    rechazan como no válida una copia anidada en exceso en lugar de fallar.
  - **Inicio → Apariencia → Disposición** aparece con uno de esos temas, y
    también mientras quede una disposición aplicada, para poder quitarla con
    «Quitar disposición».
  - Cada tema tiene su fondo de pantalla predeterminado (clave opcional
    `wallpaper`); sin la clave, o si falta el archivo, se usa el de swayshell. Un
    fondo elegido por el usuario se respeta.
  - Con Eleven y Crystal, los paneles se abren junto a su módulo de la barra, y
    el menú de inicio, junto a su botón (ya no en la esquina de la pantalla).

- **Instalador (ventana): cuatro correcciones de la revisión de seguridad.**
  1. La ventana ahora **muestra los paquetes obligatorios que faltan** (sway,
     swaybg, foot, git, papirus, tumbler, bubblewrap, icoutils…) en una sección
     informativa, ya marcada y no seleccionable, con un aviso de que se
     instalarán al pulsar Instalar. Antes se instalaban con `--noconfirm` sin
     que la ventana los hubiera mencionado. Claves i18n nuevas:
     `installer.required` e `installer.required_hint` (es/en).
  2. Si la ventana se cierra o vence el plazo y el instalador sigue en modo
     texto, **se vacía antes la entrada de la terminal**: las teclas pulsadas
     mientras la ventana estaba abierta (un Intro, por ejemplo) ya no responden
     «sí» solas a las preguntas `[S/n]`.
  3. Al terminar, tras el `swaymsg reload` (que descarta las reglas `for_window`
     añadidas por IPC), **se borra el marcador** de `XDG_RUNTIME_DIR`; si se
     vuelve a lanzar el instalador en la misma sesión de Sway, la ventana vuelve
     a quedar flotante y centrada.
  4. Pruebas nuevas en `tests/unit/test_installer.py`: confirmación y rechazo de
     instalar quickshell/python3 para la ventana, plazo agotado
     (`SWAYSHELL_INSTALLER_TIMEOUT=0`) y ventana cerrada con vuelta limpia al
     modo texto, regla `for_window` añadida una sola vez por sesión (y otra vez
     tras el reload), lista de obligatorios en el catálogo y lectura repetida de
     `answers.json` tras borrarlo.

- En los temas `eleven` y `crystalshell`, los paneles ahora también **se cierran
  con animación**: el fundido y el desplazamiento de la entrada, al revés, en
  150 ms. Mientras salen ya cuentan como cerrados y no reciben teclado ni ratón;
  volver a abrir uno en ese momento invierte la animación. El Dock y los demás
  temas no cambian, y `panels.animation false` la desactiva.

- El historial de avisos de los temas `eleven` y `crystalshell` **agrupa las
  notificaciones por aplicación**, con su icono, nombre y contador. Un clic en
  la cabecera (o Intro y Espacio) pliega o despliega el grupo, y cada grupo
  tiene un botón para borrarlo entero. Las ventanas emergentes no cambian.

- **Desbordamiento de la barra**: cualquier módulo puede moverse a la flecha de
  la bandeja y volver a su sitio, desde el editor de la barra o con
  `swayshellctl overflow add|remove|list` (se guarda en `bar.overflow`). Dentro
  del panel conserva icono, estado, clic y panel propio, y se recorre con el
  teclado. El cheurón aparece con iconos de bandeja o con módulos guardados y
  pasa al final de los módulos, justo antes de los ajustes rápidos, en las
  disposiciones Eleven y CrystalShell y entre los módulos sin posición.

- Miniaturas de `.exe` en Thunar con **SELinux en modo estricto** (Fedora): si
  el servicio de miniaturas está confinado y no puede generarlas, ahora se
  guardan en `~/.cache/thumbnails` desde tu propio usuario al abrir un `.exe`, o
  con el nuevo `swayshellctl exe-icons [DIR]` para una carpeta. La extracción
  sigue aislada como antes y la política de SELinux no cambia. Límites: solo se
  rellenan los tamaños `normal` y `large` (no `x-large` ni `xx-large`; un icono
  que solo exista por encima de 128 px va únicamente a `large`), y en las rutas
  alcanzadas por un enlace simbólico el gestor no muestra esas miniaturas,
  porque navega una URI distinta. Una miniatura vigente escrita por otro
  gestor (Nautilus) se respeta y no se sobrescribe, un `.exe` sin icono no se
  reintenta hasta que cambie, y los archivos temporales de la extracción se
  borran aunque venza el tiempo límite. Correcciones de revisión: un `.exe`
  cuyo último fotograma del icono es ilegible ya no se marca como «sin icono»
  si `icotool` dejó fotogramas válidos (decide solo lo que se pudo leer); una
  miniatura ajena vigente de un tamaño no se sobrescribe aunque falte la del
  otro (solo se genera la que falta); `docs/STARTMENU.md` aclara que una
  miniatura ajena con la fecha en segundos enteros, válida para GIO y Nautilus,
  puede no ser reconocida por tumbler/Thunar si el archivo tiene
  microsegundos; y se corrige el texto de profundidad de la búsqueda de
  `exe-icons` (carpeta de partida más dos niveles de subcarpetas).

- **Instalador gráfico**: en una sesión Wayland, `scripts/install.sh` abre una
  ventana centrada que pregunta idioma, tema, módulos y paquetes opcionales y
  muestra el avance, el registro y los errores. La contraseña de `sudo` se sigue
  escribiendo en la terminal. Sin sesión gráfica, con `--yes`, o si la ventana
  falla o se cierra, la instalación sigue en modo texto.
  `swayshellctl installer-preview` la abre con datos de demostración.
- Con el tema `crystalshell`, los iconos del Dock **se amplían al pasar el
  puntero**: de 32 a 44 px el que está debajo y menos los vecinos. Las casillas
  y la ventana no cambian de tamaño. Los demás temas no cambian y se desactiva
  con `swayshellctl appearance panels.animation false`.

- Nueva **vista de tareas** en los temas `eleven` y `crystalshell`: un panel con
  las ventanas abiertas por espacio de trabajo (icono y título, sin miniaturas).
  Un clic enfoca la ventana y cierra el panel. Se abre y se cierra con
  `swayshellctl task-view` o **Super+Tab**, si la combinación está libre. El
  atajo se añade al instalar o actualizar; los demás temas no cambian.

- Con el tema `crystalshell`, **Super+P** (o `swayshellctl search`) abre una
  **paleta de búsqueda centrada**: aplicaciones, ajustes del menú y cálculos
  sencillos. Intro lanza o copia el resultado y Esc la cierra. Con otros temas
  el atajo no hace nada; el instalador no lo añade si Super+P ya está en uso.

- Corregida la prueba del anfitrión de paneles, que fallaba con
  `entrance is not defined` porque su doble de `PanelWindow` no incluía la
  animación de entrada. El shell no cambia.

- En la barra de tareas y el Dock, un botón con **varias ventanas de la misma
  aplicación** alterna entre ellas con clics repetidos, y el **clic central abre
  otra ventana** en lugar de cerrarlas todas (si la aplicación está en el
  catálogo). Para cerrarlas está el menú. Con una sola ventana, o con las
  ventanas sin agrupar, los clics hacen lo mismo que antes. Vale en todos los
  temas.

- En `crystalshell`, **menú del sistema** (`systemmenu`) junto a Inicio, con icono
  propio: Acerca de este equipo, Ajustes (Inicio → Sistema), Administrador de
  tareas y las acciones de energía. La disposición Crystal lo enciende; si ya la
  tenías aplicada, usa `swayshellctl enable systemmenu`. En los demás temas no
  se muestra. Antes de volver a una versión anterior, ejecuta
  `swayshellctl crystal-layout undo`.
- En los temas `eleven` y `crystalshell`, los paneles y el Dock **aparecen con un
  fundido y un desplazamiento corto** (150 ms) desde su borde. Los demás temas
  no cambian. Se desactiva con
  `swayshellctl appearance panels.animation false`. Una versión anterior rechaza
  `panels.animation`: bórrala de `config.json` antes de volver atrás.

- Con el tema `eleven`, los avisos emergentes salen abajo a la derecha, sobre el
  reloj de la barra, con la misma sombra que los paneles flotantes. En
  `crystalshell` y en los demás temas siguen arriba a la derecha.
- **Elegir el tema `eleven` o `crystalshell` aplica su disposición** (**Inicio →
  Apariencia → Tema**, o `swayshellctl appearance theme <nombre>`): ordena la
  barra y, con Crystal, enciende el dock. Si la disposición del otro tema estaba
  aplicada, la deshace antes; si la del tema elegido ya lo estaba, no toca nada.
  Los demás temas no cambian la barra. Se deshace con `eleven-layout undo` o
  `crystal-layout undo`, y `--keep-layout` elige el tema sin mover nada.
- **Inicio → Apariencia → Barra** permite activar el dock, elegir su borde y
  ocultarlo automáticamente, sin editar `config.json` a mano.
- Los iconos Papirus y las miniaturas de Thunar (`tumbler`) se instalan con las
  dependencias base; ya no dependen del grupo opcional de Thunar. Si un
  repositorio no los ofrece, el instalador avisa y continúa.
- El centro de notificaciones conserva la posición de lectura cuando llega un
  aviso nuevo y has bajado por la lista.
- **Mayús+Tab** retrocede correctamente en la portada de Inicio.
- Los ajustes rápidos de Eleven y Crystal responden a la acción «pulsar» de los
  lectores de pantalla.
- El Dock descuenta el margen de la barra al calcular su longitud máxima.
- Inicio y Ajustes no aceptan cambios mientras queda pendiente una recarga de la
  configuración, para no actuar sobre datos antiguos.

- Documentación al día: versión soportada en la política de seguridad (v0.1.99),
  resumen del README con Dock, disposiciones, Primeros pasos, Desarrollo y
  creación y máquina virtual de Windows (sustituye a una hoja de ruta ya
  cumplida) y Ajustes rápidos de CrystalShell en la guía de módulos.

- Si ya aplicaste una disposición anterior, ejecuta `undo` antes de volver a aplicarla; así deshacer te devuelve a tu barra original.

- Calidad: un `resolved.json` sin `dock` o con `dock` incompleto se regenera al
  preparar el arranque; las clases POSIX de las reglas de SELinux ya no emiten
  `FutureWarning`; el comentario del tema de foot aclara que tus ajustes van
  debajo de la línea `include`; avisos S603 de las pruebas justificados.
- **Herramientas de desarrollo** en **Instalar → Desarrollo**: Git, GCC y Make,
  Python 3 con pip, Node.js, Neovim, ripgrep, jq y GitHub CLI.
- **Instalar → Creación y streaming**: OBS Studio, Kdenlive, Audacity, GIMP,
  Inkscape, Krita, Blender, HandBrake y FFmpeg. Cada instalación se confirma en
  el terminal flotante. **Eliminar** ofrece solo lo que swayshell instaló.

- **Primeros pasos** para quien llega de Windows (**Inicio → Primeros pasos**):
  archivos, tema, Wi-Fi, instalar aplicaciones, atajos, ajustes rápidos y, si
  existe, la máquina Windows. Se abre al iniciar sesión hasta que eliges **No
  mostrar al iniciar sesión** (`swayshellctl set first-steps dismissed`). Para
  añadir el arranque automático a una instalación anterior, vuelve a ejecutar
  el instalador.
- **Alt+Tab** y **Alt+Shift+Tab** recorren las ventanas del layout actual. El
  instalador los añade a su bloque de Sway solo si la combinación está libre.
- Al volver a una versión anterior, quita la clave `firstSteps` de
  `config.json`.

- **Disposición Crystal** (**Inicio → Apariencia**, o
  `swayshellctl crystal-layout apply`): barra arriba sin margen, con Inicio y
  espacios de trabajo a la izquierda y bandeja, ajustes rápidos y reloj a la
  derecha. Enciende el dock, los ajustes rápidos y la bandeja, y apaga la barra
  de tareas. Pide confirmación y se deshace con `crystal-layout undo`. No actúa
  mientras se pueda deshacer la disposición Eleven.
- **Fondo nuevo** `crystalshell-1.png`, abstracto y original.

- **Las disposiciones Eleven y Crystal ordenan todos los módulos** de la barra,
  no solo unos pocos: Eleven como en Windows 11 (monitores y espacios de trabajo
  a la izquierda; Inicio y tareas en el centro; iconos y reloj a la derecha) y
  Crystal como en macOS (Inicio, menú de sesión y espacios a la izquierda;
  monitores, estado y reloj a la derecha). Cada módulo queda por separado; los
  que instalaste tú conservan sus grupos, junto al centro. `undo` no cambia.

- **Máquina virtual de Windows en Inicio**: la fila pasa de Compatibilidad a
  **Instalar → Herramientas**. Instala la máquina y después la abre; con algo que
  quitar aparecen **Detener** y **Reparar**, y se quita desde **Eliminar →
  Herramientas**. Sin `/dev/kvm` la fila explica el motivo. Al desinstalar
  swayshell se avisa de que la máquina y sus datos se conservan; no se ejecuta
  Podman.

- **Notificaciones y calendario en `crystalshell`**: el panel del reloj muestra
  el calendario y, debajo, el historial de avisos con **No molestar**, cada uno
  en su tarjeta. «No molestar» silencia también en este tema, con los mismos
  límites que en Eleven: historial de 50 solo en memoria y los avisos críticos
  siempre visibles. Eleven y los demás temas no cambian.

- **Máquina virtual de Windows: quitar y reparar**.
  «Reparar» recrea el contenedor con la imagen fijada y los mismos datos.
  «Quitar» borra contenedor, imagen, acceso directo y certificado guardado; el
  disco y la contraseña solo con una segunda confirmación, que por defecto es
  «no». Ya no desinstala FreeRDP: Podman y FreeRDP se conservan. «Detener» no
  actúa mientras otra ventana crea o abre la máquina.

- **Ajustes rápidos en `crystalshell`**: los seis mosaicos de Eleven en dos
  columnas, con el icono en un círculo, y volumen y brillo en tarjetas. Eleven y
  los demás temas no cambian.

- **Inicio propio en `crystalshell`** (720×600): búsqueda arriba, anclados en
  seis columnas con páginas, una fila de aplicaciones recientes y las
  categorías con icono en una tira inferior, con el menú de energía al final.
  En pantallas bajas muestra dos filas de anclados. Escribir desde cualquier
  icono empieza a buscar. Eleven y los demás temas no cambian.

- **Dock opcional** (apagado por defecto): apps ancladas y abiertas en una
  superficie propia en cada pantalla, en cualquiera de los cuatro bordes y sin
  necesidad del módulo `tasks`. Comparte anclados y agrupación con la barra de
  tareas, y los anclados también con Inicio. Se configura con `dock.enabled` y
  `dock.position` desde `swayshellctl appearance`. Con `dock.autohide` no
  reserva espacio: se oculta dejando una franja en el borde y reaparece al
  llevar allí el puntero. Si vuelves a una versión anterior, borra la clave
  `dock` de `config.json` o fallarán los cambios por CLI.

- **Tema `crystalshell`** (base): paleta clara y oscura con texto a 4,5:1 o más
  sobre el fondo opaco, esquinas amplias, interruptores redondeados y una barra
  plana de 30 px. Si no defines `bar.height`, la barra pasa de 26 a
  30 px; no cambia de posición ni se mueven sus módulos.

- **Máquina virtual de Windows (abrir)**: al crear la máquina aparece su
  acceso directo entre las aplicaciones. Abrirlo la arranca si está parada y
  abre el escritorio remoto en FreeRDP; la contraseña se entrega por la entrada
  estándar, nunca en la línea de órdenes. Mientras Windows no responda, abre el
  visor web y avisa con una notificación. No sobrescribe un acceso directo
  ajeno.

- **Máquina virtual de Windows (crear y detener)**:
  acciones en terminal flotante que comprueban el equipo, piden confirmación
  antes de descargar, muestran una vez el usuario y la contraseña y abren el
  visor local. Repetir la acción continúa una instalación cortada; detener da
  120 s a Windows para apagarse. La máquina arranca en un «scope» propio de
  systemd, así que sigue encendida al cerrar el terminal.

- **Máquina virtual de Windows (base)**: módulo con los
  comandos de Podman sin root, puertos solo en `127.0.0.1`, comprobaciones de
  KVM, memoria, disco y puertos, y verificación de la etiqueta propia antes de
  tocar un contenedor, volumen o secreto.

- **Paneles flotantes en `crystalshell`**: Inicio y los paneles se separan 8 px
  de la barra, con sombra y borde neutro, se abren junto al control que los
  llama y, si caben, dejan 8 px con los bordes de la pantalla.

- **Máquina virtual de Windows (paquetes)**: fila en Inicio → Herramientas que
  instala Podman, FreeRDP y `xdg-utils` desde los repositorios oficiales de
  Fedora o Arch, tras confirmar en un terminal flotante. Si ya están
  disponibles, lo indica y no pide `sudo`.

- **Barra de cristal en `crystalshell`**: cristal automático al 16 % (barra y
  paneles), botón de Inicio con el color de acento y un solo botón de ajustes
  rápidos con los iconos de red, volumen y batería. Solo se ve el cristal con
  `swayshellctl appearance background.mode auto`; si tu configuración tiene otro
  modo (la predeterminada trae `solid`), se respeta.

## v0.1.80

- **Tema Eleven completo**: barra, Inicio, calendario, notificaciones con No
  molestar y bandeja. En el historial, **Tab** recorre los avisos de arriba
  abajo; los mosaicos de Ajustes rápidos muestran el puntero de mano y admiten
  la acción accesible de conmutar.
- **Bandeja del sistema** (`tray`, desactivada por defecto): un cheurón en la
  barra abre una rejilla con los iconos de las aplicaciones, con clic, clic
  central, menú contextual con submenús y manejo con el teclado. Solo aparece
  cuando hay iconos.
- **Calendario Eleven** (solo tema Eleven): el panel del reloj muestra la fecha
  larga, botones **Hoy**, anterior y siguiente, la semana desde el lunes, seis
  filas fijas y hoy en un círculo de acento. El ajuste `show-week-numbers` del
  módulo `clock` (desactivado por defecto) añade los números de semana ISO 8601.
- **No molestar e historial de notificaciones** (solo tema Eleven): el panel del
  reloj guarda en memoria hasta 50 avisos y permite quitarlos o borrarlos.
  «No molestar», también como mosaico en Ajustes rápidos, oculta los avisos no
  críticos; el reloj de la barra muestra entonces una campana tachada.
- **Reparar iconos y miniaturas** (**Sistema → Seguridad → Discos**): en equipos
  con SELinux, etiqueta un disco montado en `/mnt/<nombre>` para que Thunar
  muestre los iconos de `.exe` y las miniaturas. Ejecuta `semanage` y
  `restorecon` con `sudo` en el terminal flotante, tras confirmar.
- Con el tema Eleven, Ajustes rápidos muestra mosaicos en tres columnas con los
  deslizadores debajo, y su botón de la barra reúne los iconos de red, volumen y
  batería. Los demás temas no cambian.
- **Disposición Eleven** (**Inicio → Apariencia**, o
  `swayshellctl eleven-layout apply`): pone la barra abajo sin margen, con
  Inicio y las tareas en el centro, la bandeja, los ajustes rápidos y el reloj a
  la derecha y lo demás a la izquierda. **Activa la barra de tareas, los ajustes
  rápidos y la bandeja.** El menú pide confirmación, y **Deshacer disposición
  Eleven** (o `swayshellctl eleven-layout undo`) recupera la barra y esos tres
  módulos como estaban. Elegir el tema `eleven` no cambia la disposición.
- Con el tema Eleven, la barra de tareas muestra iconos de hasta 24 px, un fondo
  suave en la ventana activa y pastillas de estado, y su menú contextual se abre
  alejándose de la barra. Con `swayshell` los iconos crecen (de 20 a 24 px con
  una barra de 48; de 13 a 18 px con una de 26); con `catppuccin` bajan de 31 a
  24 px a 48 y siguen en 14 px a 26. El reloj muestra hora y fecha en dos líneas
  en barras horizontales con botones de al menos 30 px. Los demás temas no
  cambian.
- Inicio con el tema Eleven: Anclados muestra tres filas de iconos por página
  (puntos, AvPág y RePág para cambiar), cada recomendación lleva un subtítulo y
  las categorías quedan plegadas en «Más opciones». Los demás temas no cambian.
- Al cambiar de tema, los bordes de las ventanas toman los colores nuevos al
  momento, sin recargar Sway; los `client.*` que redefinas después del bloque
  gestionado se respetan. Los iconos siguen el modo: Papirus-Dark en oscuro
  y Papirus en claro, donde además las aplicaciones GTK reciben `prefer-light`.
  Un tema de iconos que hayas elegido se respeta, con una excepción: si Papirus
  no tiene carpetas de color, `Papirus` o `Papirus-Dark` puestos a mano se
  consideran de swayshell y siguen el modo.
- Con el tema Eleven, el menú de Inicio y los paneles se abren flotantes:
  centrados a lo largo de la barra, separados 12 px de ella, con borde neutro de
  1 px, sombra suave y esquinas redondeadas. La posición de menú `center` sigue
  disponible y los demás temas no cambian.
- El tema Eleven usa la fuente proporcional del sistema y una barra plana de
  48 px, con letra e iconos a su escala. **Si ya usas Eleven y no has elegido
  una altura propia (`bar.height`), verás crecer la barra.** Una altura o una
  fuente que hayas elegido siguen mandando, las terminales continúan en letra
  monoespaciada y los demás temas no cambian.

- Gaming cambia de orden: Steam, Epic Games (Heroic), Lutris, Battle.net,
  Roblox, los juegos en la nube y, al final, los complementos (Proton-GE y
  Corsair Hub). Cada entrada lleva una descripción corta de qué es y para qué
  sirve. La instalación no cambia.

- Aplicaciones empieza con «Todas las aplicaciones»: las instaladas y las del
  catálogo en una sola lista sin repetidos, con buscador y el estado Instalada o
  Disponible. Un clic abre o instala y el clic derecho ofrece Eliminar en las
  aplicaciones con desinstalador. El botón «Todas las aplicaciones» del diseño
  Eleven abre la misma vista.

- Sistema → Seguridad → Discos muestra una fila por disco, identificada por su
  UUID, en lugar de varias filas por cada uno. Al abrirla están Abrir,
  Desmontar, Montar al iniciar y Mostrar en el gestor de archivos; las que no se
  pueden usar aparecen desactivadas con el motivo.

- Sistema → Seguridad muestra una sola entrada «Discos» (junto a Firewall e
  Inicio automático); la entrada duplicada «Montaje automático de discos» se
  retira y Discos hereda sus palabras de búsqueda.

- Instalar y Eliminar → Herramientas incluyen RustDesk (Flatpak
  `com.rustdesk.RustDesk` de Flathub), con confirmación del comando y un aviso
  de que por defecto usa servidores públicos de retransmisión, aunque se puede
  usar un servidor propio.

- El buscador de Inicio es contextual para las aplicaciones del catálogo: una
  fila por aplicación que ofrece Instalar si falta y Abrir si ya está instalada
  (las CLI de IA se abren en una terminal flotante, sin shell y solo desde una
  lista cerrada). Dentro de Eliminar solo ofrece eliminar lo instalado, con una
  fila informativa para las CLI sin desinstalador compatible, y mientras se
  comprueba el sistema no ofrece instalar.

- Sistema → Seguridad agrupa Cortafuegos, Discos e Inicio automático, y el
  buscador abre cada uno directamente (el montaje automático de discos se
  encuentra buscando en Discos), reutilizando la confirmación de Seguridad y la
  lista de Discos.

- Inicio permite abrir y montar discos con autorización de la sesión y desmontarlos,
  mostrando los errores. «Montar al arrancar» verifica el fstab preparado antes
  de reemplazarlo y conserva copia y restauración si falla el montaje.
- Seguridad, en Inicio y Ajustes, permite optar por el inicio automático de SDDM,
  desactivado por defecto, con advertencia y confirmación explícita. Solo gestiona
  su archivo propio. Véase [Discos y seguridad](docs/DISCOS-SEGURIDAD.md).

- Los anclajes y recientes de Inicio y la barra de tareas se guardan en
  `${XDG_CONFIG_HOME:-~/.config}/swayshell/startmenu/applications.json`.
  Se conserva la lectura de la ruta anterior bajo `${XDG_STATE_HOME:-~/.local/state}`;
  la siguiente modificación los guarda en la nueva ubicación.

## v0.1.14

- La instalación del paquete descargado comprueba su firma y detiene el flujo
  antes de confirmar o invocar privilegios cuando falta el verificador o falla
  la comprobación. Se revalida el archivo antes de instalarlo; esto no acredita
  por sí solo una identidad de editor fijada por swayshell.
- La desinstalación comprueba la pertenencia de unidades, enlaces y archivos
  administrados; conserva archivos ajenos y retira las inclusiones propias.
  Véanse `scripts/install.sh` y `tests/unit/test_install_ownership.py`.

## v0.1.13

- Los módulos externos requieren confianza explícita mediante `module trust`
  antes de habilitarse. La autorización identifica contenido por SHA-256 y
  crea una copia verificada; actualizarlo requiere una nueva autorización.
- Los permisos declarados informan al usuario, sin imponer aislamiento.
  [Detalles y límites](docs/MODULOS-EXTERNOS.md).

## v0.1.12

- Canal `stable` predeterminado mediante selección de tags `vX.Y.Z`; `main`
  queda como elección explícita de desarrollo. Los tags no se verifican por firma.
- Checkpoint `last-working.json`, bloqueo de actualización, comprobación de salud,
  recuperación automática ante fallos y `update --rollback` sin red.
  [Política de actualización](docs/ACTUALIZACIONES.md).

## v0.1.11

- Instalación de una publicación concreta con verificación SHA-256 antes de
  extraer y ejecutar su instalador, comprobación de firmas disponibles y rechazo
  de destinos enlazados en las rutas verificadas.
- `--require-signature` exige firma verificada. Un `SHA256SUMS` del mismo origen
  solo detecta corrupción; no autentica por separado el contenido.

## v0.1.10

- Barra de tareas integrada (`tasks`), desactivada por defecto y disponible en
  **Apariencia → Barra**. Comparte aplicaciones ancladas con el menú.

## v0.1.9

- Bootstrap e instalador rechazan root antes de localizar intérpretes o ejecutar
  código auxiliar; el rechazo usa instrucciones internas del intérprete de shell.
- CI deja de omitir pruebas y análisis por etiquetas de PR de parche.
  Esto no elimina las omisiones de pruebas que dependen del entorno.
- Analizador `ruff` fijado a `0.17.7` en el flujo de seguridad.

## v0.1.8

- Menú de inicio con diseño Eleven exclusivo del tema `eleven`, con búsqueda,
  aplicaciones ancladas y navegación de aplicaciones. Cambiar el tema permite
  volver a la presentación habitual del menú.
