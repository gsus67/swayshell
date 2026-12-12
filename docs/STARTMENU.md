# Menú de inicio

Actívalo con `swayshellctl enable startmenu`. El icono aparece a la derecha
de forma predeterminada. Si la CLI indica que falta una dependencia, instala
`python3`, `python3-gobject-base` y `glib2` desde los repositorios oficiales
de Fedora.

El tamaño se calcula con todas las filas del menú raíz y el buscador.
Las páginas cortas dejan espacio vacío abajo. En las listas largas puedes
desplazarte con la rueda o las flechas sin cambiar el tamaño del menú. La fila
seleccionada queda a la vista. Los avisos y las confirmaciones usan el espacio
del menú. El ancho habitual es de unos 300 px. La fuente y el espaciado de
`Theme` definen las proporciones y, en pantallas bajas, las filas se ajustan
para que la raíz quepa en el 90 % de la altura de la pantalla.

El buscador recibe el foco al abrir y conserva su tamaño y posición dentro
del menú en todos los niveles. El primer nivel sigue el orden Aplicaciones,
Instalar, Eliminar, Gaming, Actualizar, Apariencia, Módulos, Sistema y Energía
en ambos idiomas. Los iconos
usan Nerd Fonts v3 cuando hay una fuente compatible y tienen alternativa Unicode.
Al escribir, aparecen las
coincidencias del nivel actual y de sus submenús en una lista plana. Los
resultados del nivel actual aparecen primero, seguidos de un divisor cuando
también hay resultados en submenús. Cada resultado de un submenú muestra la
ruta de su categoría. La búsqueda usa las etiquetas, los identificadores y
los alias. También usa el nombre genérico y las palabras clave de las
aplicaciones. El orden dentro de cada grupo da prioridad a las coincidencias
más cercanas y resuelve los empates alfabéticamente.

Mueve el ratón sobre una fila o pulsa ↑ o ↓ para cambiar la selección.
Al abrir o cambiar de página, un puntero quieto conserva la selección que
marca el menú. Intro abre la acción disponible seleccionada y la primera
coincidencia queda seleccionada al empezar a escribir. Las filas atenuadas
también se pueden seleccionar para consultar el motivo en la línea inferior.
Si falta un componente instalable, pulsa la fila o Intro para abrir el terminal
flotante y responder «¿Instalar X? [S/n]». Hibernar sin swap solo muestra el motivo.
Los interruptores de Módulos se accionan desde cualquier punto de su fila.
→ abre el submenú
seleccionado con el campo vacío. El botón Atrás del ratón sube un nivel y
deja abierto el menú en la raíz.
Con el campo vacío, ←, Esc y Retroceso también suben un nivel. En la raíz,
Esc cierra el menú. Con texto, Esc limpia el campo y Retroceso borra
caracteres. Durante una confirmación, Esc la cancela y deja el menú abierto.
También puedes cerrar el menú con un clic fuera.

La lista se actualiza al abrir el menú. Busca archivos `.desktop` en
`$XDG_DATA_HOME/applications` (por defecto, `~/.local/share/applications`) y en
los directorios `applications` de `$XDG_DATA_DIRS`. Resuelve los enlaces a
estas raíces y omite los enlaces a subdirectorios dentro del catálogo. Admite
enlaces a archivos regulares de hasta 256 KiB, como los lanzadores de Flatpak.
Omite las entradas inválidas y las destinadas a otros escritorios. Una entrada
de usuario con `Hidden=true` oculta la copia del sistema con el mismo ID.

GIO abre cada aplicación en una unidad transitoria de systemd del usuario.
La aplicación puede escribir en tu directorio personal y sigue abierta si
reinicias swayshell. Este modo requiere systemd 254 o posterior para usar
`--expand-environment=no` y pasar los argumentos literalmente. Consulta el
[manual de `systemd-run`](https://www.freedesktop.org/software/systemd/man/latest/systemd-run.html).

El modo alternativo solo se activa si falta `systemd-run` o si este rechaza
esa opción por desconocida. En ese caso GIO lanza desde la unidad de swayshell
con sus restricciones y el menú registra un aviso en el diario.
`swayshellctl doctor` avisa si falta el ejecutable. Cualquier otro error de
lanzamiento se muestra en el menú.

## Apariencia

Tema alterna entre oscuro y claro. Acento ofrece Automático, Azul, Verde,
Naranja, Rosa y Morado, además de un color hexadecimal. También puedes elegir
el origen del tema (fichero de swayshell o predeterminada), el
estilo, el fondo y los grupos de la barra. Para agrupar, separa los IDs con
comas y los grupos con `|`. Por ejemplo, `audio,network | cpu,memory`. Usa
**Quitar grupos** para volver a las pastillas individuales.

Cada cambio se guarda en `config.json` y se aplica al menú, a los paneles y a
la barra. Al cambiar la paleta, swayshell actualiza el bloque de colores
gestionado de Sway para su próxima recarga. Si esa escritura falla,
Apariencia muestra un aviso y el cambio de la barra queda guardado.

### Fondos

En **Apariencia → Fondos**, elige **Destino** (Escritorio, Bloqueo o Ambos)
y **Modo** (Rellenar, Ajustar, Centrar o Mosaico). Selecciona una opción de
**Imagen** para aplicarla al destino elegido. La lista incluye los fondos de
swayshell y las imágenes de `~/Pictures`, `~/Imágenes` y
`~/.local/share/swayshell/wallpapers`. Para usar otro directorio, abre
**Otro archivo…**, escribe la ruta en el buscador y pulsa Intro. Para un
color, abre **Modo → Color sólido**, escribe `#RRGGBB` y pulsa Intro.
Intro con el campo vacío aplica `#181825`.

El escritorio admite PNG, JPEG, WebP y GIF. El bloqueo admite PNG y JPEG.
Las imágenes tienen un límite de 64 MiB, 16 384 píxeles por lado y 100 megapíxeles.
swayshell copia la imagen seleccionada a su biblioteca local y usa esa copia
para aplicar el fondo. Para el escritorio escribe en el bloque gestionado de
Sway y aplica el cambio en vivo. Para el bloqueo actualiza las opciones de fondo
en `~/.config/swaylock/config`. Fondos rechaza la edición si esa ruta contiene
un enlace simbólico. Se guarda una copia privada junto a cada configuración
existente antes de editarla.
**Restaurar predeterminado** retira los ajustes de ambos destinos y recupera
las opciones que ya estaban en la configuración personal de swaylock.

## Módulos

Abre Módulos para ver los módulos activos y desactivados. Pulsa una fila
para activar o desactivar el módulo al instante. También puedes encontrar
módulos con el buscador. La línea inferior muestra el resultado del guardado
y las conmutaciones se bloquean hasta verificar la configuración actualizada.

## Archivos

**Archivos**, la primera entrada de **Aplicaciones**, abre **Este equipo** en
una ventana centrada. Es la pantalla de inicio de Archivos y muestra las unidades
en mosaico. También puedes abrirla con `swayshellctl files`,
`qs ipc -p /ruta/a/swayshell/shell/shell.qml call swayshell open thispc` o
**Super+E** si tu configuración de Sway deja libre ese atajo.

Las tarjetas se actualizan al conectar o retirar unidades. Los iconos distinguen
discos internos, extraíbles y medios ópticos. Cada tarjeta indica el espacio
libre y el porcentaje usado cuando se pueden medir. Las capacidades inferiores
a 1 GB se muestran en MB. La barra usa el acento del tema hasta el 75 %, ámbar
por encima del 75 % y rojo por encima del 90 %. Al pulsar una tarjeta, Thunar abre el
punto de montaje. Si la unidad está
desmontada, se intenta montar primero. Para volúmenes con varios puntos de
montaje, la tarjeta abre `/` si está disponible o el punto de montaje más corto
fuera de `/boot`, `/efi` y los subdirectorios de `/var`.

**Carpeta personal** abre Thunar en tu directorio de inicio al pulsarla.
Es la selección inicial y puedes volver a ella con Arriba desde la primera
fila de unidades. Intro abre la opción seleccionada. Cierra la ventana con Esc
o un clic fuera.

## Sistema

**Sistema → Administrador de tareas** abre btop como tu usuario en el
terminal flotante foot. Si falta, la fila sigue opaca y clicable («Falta btop.
Clic para instalar.»): el terminal pregunta «¿Instalar btop? [S/n]» y, tras
instalarlo, abre btop.

Todas las acciones del terminal flotante terminan igual: «Completado. Pulsa
Enter para cerrar.», «Falló (código N). Pulsa Enter para cerrar.» o, si
respondes N, «Cancelado.» y se cierra solo.

**Sistema → Información del sistema** muestra fastfetch; **Sistema → Atajos**
lista los atajos de Sway y **Sistema → Predeterminadas** elige el navegador,
el gestor de archivos, el terminal, el editor, el visor de imágenes y el
reproductor de vídeo. Las preferencias se guardan en `${XDG_CONFIG_HOME:-$HOME/.config}`.
Si el archivo está enlazado con Stow, se actualiza su destino y se conserva el enlace.
Los módulos `about` y `settings` ya no existen en la
barra: se eliminan de la lista de módulos y de las configuraciones existentes.

## Energía

Energía ofrece Bloquear, Suspender, Hibernar, Cerrar sesión, Reiniciar y
Apagar. El menú consulta `CanHibernate` de logind cada vez que se abre.
Hibernar permanece visible. Si logind no lo permite, selecciona la fila
atenuada para ver qué revisar. Cada control queda deshabilitado si falta su herramienta.
**Bloquear** ejecuta `swaylock -f` en una unidad transitoria de systemd de
usuario. Usa `pgrep` para detectar si ya está activo. Si falta una herramienta,
selecciona la fila atenuada para ver el motivo. Fondos y el instalador gestionan
el listener de swayidle que arranca con Sway y responde a las solicitudes de
bloqueo de logind. Las demás acciones muestran Confirmar y Cancelar
dentro del menú. Cancelar recibe el foco
inicial. Con Tab o las flechas puedes seleccionar Confirmar y pulsar Intro.
También puedes hacer clic en Confirmar. La confirmación se acepta desde los
400 ms hasta antes de los 5 s. Esc cancela y vuelve a Energía. Cerrar el menú
también cancela. Se ignoran las repeticiones de Intro y el teclado espera
400 ms para aceptar otro Intro al salir de la confirmación.

El widget independiente `power` está desactivado por defecto. El menú carga
su servicio de energía aunque ese widget esté desactivado. Las configuraciones
que activan `power` explícitamente conservan el widget. El antiguo ajuste
`show-power` se admite por compatibilidad. Energía está disponible con ambos valores.

## Actualizar

- **Actualizar swayshell** abre foot con la copia instalada, normalmente la
  ruta resuelta de `$XDG_CONFIG_HOME/swayshell/app`
  (`~/.config/swayshell/app` por defecto). La fila queda atenuada
  si falta una copia Git utilizable. Instala swayshell
  desde una copia del repositorio oficial para habilitarla. Exige un árbol limpio, una
  rama que siga a `origin` y el origen exacto
  `https://github.com/gsus67/swayshell.git`. Git solo usa HTTPS, ignora la
  configuración global y del sistema, desactiva los hooks y rechaza
  opciones locales que puedan alterar esas garantías.
  Compara el historial en una copia temporal. Si hay una actualización
  que puede aplicarse directamente, muestra los commits actual y nuevo,
  la lista de cambios de `git log --oneline` y los comandos completos.
  Con tu confirmación, descarga el commit mostrado, lo aplica con
  `git merge --ff-only` y ejecuta `swayshellctl apply` y
  `swayshellctl restart`. Si ya está al día, hay cambios locales, el historial
  se ha desviado o el origen no coincide, el terminal explica el motivo.
  Rechazar la confirmación deja intacta la copia instalada.
- **Actualizar sistema** ejecuta `dnf --no-plugins upgrade` en Fedora si
  todos los repositorios habilitados con verificación de firmas usan los
  metalinks oficiales reconocidos de Fedora, incluidos los de Rawhide. La
  comprobación aplica también a repositorios con otro nombre. En Arch ejecuta
  `pacman -Syu` si los repositorios activos incluyen `core` y `extra` y
  todas las URL efectivas apuntan al espejo HTTPS `geo.mirror.pkgbuild.com`,
  incluidas las que vienen de `Include`. También exige firmas de paquetes y
  bases de datos tanto en la configuración global como en cada repositorio.
  Rechaza `SigLevel` con `Never` u `Optional`, incluido `DatabaseOptional`,
  y cualquier `XferCommand` configurado. La entrada muestra un aviso si
  swayshell no puede verificar la configuración. Ambas actualizaciones incluyen
  el kernel cuando el gestor ofrece una versión nueva. Tú decides si continúas
  al confirmar en el terminal.
- **Zona horaria** muestra las zonas devueltas por `timedatectl list-timezones`.
  Usa el buscador para elegir la zona, por ejemplo con `mexico city`. El
  terminal vuelve a comprobar la zona contra la lista del sistema antes de
  ejecutar `timedatectl set-timezone`. Si el cambio tiene éxito, se reinicia
  la unidad de usuario `swayshell.service` para actualizar el reloj y se
  envía una notificación mediante `notify-send` del paquete `libnotify`.
  Si ejecutas Quickshell manualmente, reinicia ese proceso para actualizar su reloj.
- **Controladores** muestra las GPU PCI detectadas con `lspci` (`pciutils`).
  Ofrece Mesa para equipos con GPU AMD o Intel. En Fedora instala
  `mesa-dri-drivers` si falta y lo actualiza si ya está instalado. En Arch usa
  `pacman -Syu extra/mesa` para mantener una actualización completa. Las
  demás GPU muestran un aviso cuando el menú carece de una opción oficial
  aplicable.
- **Firmware** está disponible cuando existe el ejecutable `/usr/bin/fwupdmgr`
  del paquete `fwupd`. Ejecuta `fwupdmgr update` con los orígenes de firmware
  habilitados en fwupd.

Elige la acción en el menú. Se abre un terminal flotante foot con la acción,
el equipo, el origen y el comando completo. En la pregunta `[S/n]`, Intro
o `s` aceptan (`y` en inglés). El fin de entrada o la ausencia de terminal
declinan la operación. Si el comando necesita autenticarte, `sudo` pide la
contraseña en el terminal. El terminal se mantiene abierto para que puedas
leer el resultado. Quickshell y el terminal se ejecutan como tu usuario.
El instalador avisa si faltan `foot`, `sudo`, `fastfetch` o `fzf`. Las
acciones que cambian paquetes del sistema requieren `sudo` cuando lo usa
el gestor nativo. La vista detallada de
información del sistema usa `foot` y `fastfetch` cuando están disponibles.
`fzf` se usa en Instalar y Eliminar. El buscador integrado del menú
funciona por sí solo. Instala las herramientas que uses desde los repositorios
oficiales. Si instalaste swayshell antes de este cambio, vuelve a ejecutar
`scripts/install.sh` para incorporar la regla flotante al bloque gestionado
de Sway.

## Instalar y Eliminar

Cada acción disponible abre el terminal flotante `foot`. Intro en el selector muestra
la acción, el equipo, el origen y el comando exacto. Confirma con Intro
en la pregunta `[S/n]`. En las listas de paquetes, Tab marca varios
resultados y las flechas cambian la selección y su vista previa. Esc cancela.
Dentro del menú, Esc, Retroceso y el botón Atrás del ratón suben un nivel.

- **Paquetes** usa `dnf5 list --available` en Fedora y `pacman -Slq` en Arch
  para instalar desde repositorios oficiales estables habilitados y
  verificados. La política de Arch cubre `core`, `extra` y, si está habilitado,
  `multilib`, incluidas sus dependencias. Arch usa la base sincronizada
  existente. En Eliminar, **Instalados por ti** es la selección inicial y
  usa `dnf5 repoquery --userinstalled` o `pacman -Qeq` (`pacman -Qe` sin
  versiones). **Todo lo instalado** incluye las dependencias y avisa cuando
  omite nombres incompatibles. Las dos vistas conservan los filtros y la
  simulación de eliminación que protegen el kernel y, en Arch, DKMS.
- **Web apps** crea un archivo `.desktop` por URL HTTPS en
  `~/.local/share/applications` o `$XDG_DATA_HOME/applications`. Admite
  enlaces simbólicos a un directorio de tu propiedad, como los que crean
  Stow o chezmoi. Admite escritura para tu grupo principal, por ejemplo con
  permisos 0775, y rechaza escritura para otros usuarios.
  La fila de instalación queda atenuada si falta Chromium, Chrome o Brave.
  El terminal distingue un nombre no válido, una URL no válida y una URL
  que ya tiene acceso. Eliminar ofrece los accesos de swayshell con la clave
  `X-Swayshell-WebApp=true` y pide confirmación.
- **Flatpak** aparece siempre y usa primero el remoto Flathub del usuario y
  luego el del sistema. Si falta Flatpak o el remoto, la fila queda atenuada
  y la línea inferior indica el motivo. Si Flatpak está instalado, **Añadir
  Flathub** abre el terminal flotante, pide confirmación y añade el remoto
  para tu usuario. Vuelve a abrir el menú para instalar aplicaciones.
  Eliminar usa `flatpak list --app` y muestra en qué instalación está cada
  aplicación. El terminal avisa si falla la consulta a Flathub.
- **AUR** aparece como opción adicional de Instalar en Arch. La fila queda
  atenuada si faltan `paru` y `yay`. Antes de confirmar, el terminal avisa de que el
  helper compila un PKGBUILD de terceros e invoca `sudo` internamente.
  El terminal distingue una consulta no válida, un fallo del helper y una
  búsqueda sin resultados. Los paquetes
  de AUR instalados aparecen en el inventario de Paquetes de Arch.
- **Mensajería** abre un submenú si detecta un navegador compatible o Flatpak
  con el remoto Flathub en Instalar.
  Telegram, Signal y Element requieren Flatpak. WhatsApp, como web app no
  oficial, requiere Chromium, Chrome o Brave. Las filas quedan atenuadas
  cuando falta su dependencia. El terminal comprueba si
  la aplicación seleccionada está instalada antes de ofrecer eliminarla.

El terminal vuelve a verificar la selección antes de ejecutar. El submenú
Instalar usa los orígenes configurados y los helpers instalados.

### Instalar → AI

Las entradas disponibles abren el terminal flotante y preguntan «¿Instalar
…? [S/n]». Intro, `s`, `si`, `sí`, `y` y `yes` confirman. Cualquier otra
respuesta o el fin de la entrada cancelan la operación. El terminal muestra
el resultado y, al completar o fallar, espera
a que pulses Intro para cerrar.

- Google (Antigravity), Claude y Grok ejecutan sus instaladores oficiales como
  tu usuario. [Antigravity](https://antigravity.google/cli/install.sh) · [Claude Code](https://code.claude.com/docs/en/overview) · [Grok Build](https://docs.grok.com/build/overview)
- Codex usa npm con el prefijo de usuario `~/.local`. [Codex CLI](https://openai.com/codex/)
- Hermes instala la aplicación como tu usuario. Al terminar, el terminal indica
  que puedes abrirla con `hermes desktop`. [Hermes Agent](https://github.com/NousResearch/hermes-agent/blob/main/scripts/install.sh)
- ChatGPT instala la vista previa oficial para Fedora 43 y 44. Con el adaptador
  DNF disponible, el terminal descarga el RPM de `x86_64` o `aarch64` a un
  directorio temporal privado. Muestra el SHA-256 y los metadatos si `rpm` está
  disponible, pide confirmación y solicita permisos con `sudo`. La descarga se
  elimina al terminar. Si falta el adaptador DNF, la opción se atenúa y la
  barra inferior indica el motivo. [ChatGPT para Linux](https://learn.chatgpt.com/docs/linux/linux-app)

Si el comando de una entrada está en el `PATH` o en `~/.local/bin`, el menú
indica **Instalado**.

## Apariencia de Thunar

El instalador ofrece Thunar, GVfs y Papirus-Dark juntos. Si falta Thunar y están
disponibles el adaptador DNF y el terminal, Archivos ofrece instalar ese grupo
al elegir una unidad o **Carpeta personal**.
El paquete oficial se llama `Thunar` en Fedora. [Paquete Thunar](https://packages.fedoraproject.org/pkgs/Thunar/Thunar/)
La vista predeterminada es de iconos y el panel lateral de accesos directos
incluye los dispositivos detectados. La barra de menú se oculta y la barra de
herramientas conserva la navegación, la ubicación y la búsqueda. La barra de
ruta y el buscador son compactos, la selección del panel lateral tiene bordes
redondeados y la barra de estado usa texto atenuado. [Preferencias de Thunar](https://github.com/xfce-mirror/thunar/blob/thunar-4.20.0/thunar/thunar-preferences.c)

La paleta se actualiza al cambiar el tema. swayshell gestiona un bloque en
`gtk-3.0/gtk.css` y `gtk-4.0/gtk.css` bajo `${XDG_CONFIG_HOME:-$HOME/.config}`.
Si Papirus-Dark está instalado, los `settings.ini` de GTK seleccionan ese tema.
Si el tema incluye variantes de carpeta, swayshell selecciona un tema de
usuario que hereda Papirus-Dark y usa el color más cercano al acento. Cuando
`gsettings` está disponible, swayshell aplica también el tema de iconos y la
preferencia clara u oscura de la sesión. Si `gtk-3.0` es un enlace simbólico,
los ajustes se aplican mediante GTK 4 y `gsettings`. [Papirus Folders](https://github.com/PapirusDevelopmentTeam/papirus-folders)

La primera modificación de cada archivo preexistente conserva una
copia `.swayshell.bak`. Las aplicaciones GTK que almacenan sus estilos al
iniciar pueden necesitar que las vuelvas a abrir.

## Gaming

- **Steam** requiere Flatpak. Instala para tu usuario desde el archivo
  `.flatpakref` de [Flathub](https://flathub.org/apps/com.valvesoftware.Steam),
  sin requerir que el remoto esté configurado de antemano.
- **Lutris** se habilita cuando el gestor encuentra `lutris` en los repositorios
  oficiales estables. Gaming solo lista Steam y Lutris; umu-launcher ya no es
  una entrada propia.
- **Instalar → Compatibilidad** agrupa dos entradas:
  - **Programa de Windows** (antes «Ejecutar .exe») aparece opaca y clicable
    aunque falte `umu-launcher`: el terminal ofrece «¿Instalar umu-launcher?
    [S/n]» y después abre un selector de archivo. Revisa el comando antes de
    confirmar; el terminal recuerda que solo debes ejecutar archivos de
    confianza. [umu-launcher](https://github.com/Open-Wine-Components/umu-launcher)
    puede descargar UMU-Proton y Steam Runtime en el directorio de usuario.
  - **Proton-GE (Steam)** requiere Steam y Flathub
    en la misma instalación de Flatpak, sea la del usuario o la del sistema.
    Si Steam falta, el terminal ofrece instalarlo primero.
    El terminal avisa de que la
  [compilación comunitaria de Proton-GE](https://github.com/flathub/com.valvesoftware.Steam.CompatibilityTool.Proton-GE)
  carece de respaldo oficial y pide una confirmación adicional.
