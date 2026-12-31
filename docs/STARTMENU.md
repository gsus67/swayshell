# Menú de inicio

Viene activado en la configuración predeterminada, a la izquierda de la barra;
si lo has desactivado, vuelve a activarlo con `swayshellctl enable startmenu`.
Si la CLI indica que falta una dependencia, instala
`python3`, `python3-gobject-base` y `glib2` desde los repositorios oficiales de
Fedora (en Arch son `python`, `python-gobject` y `glib2`, desde sus repositorios
oficiales).

Con la configuración base de Sway incluida en swayshell, pulsa y suelta Super
(izquierda o derecha) para abrir o cerrar el menú. Las combinaciones con Super
siguen funcionando. Si mantienes tu propia configuración de Sway, puedes añadir
los dos atajos a tu archivo de configuración.

```sway
bindsym --release Super_L exec --no-startup-id ~/.local/bin/swayshellctl startmenu
bindsym --release Super_R exec --no-startup-id ~/.local/bin/swayshellctl startmenu
```

## Paleta de búsqueda (crystalshell)

Con el tema `crystalshell`, **Super+P** o `swayshellctl search` abre una paleta
centrada en la pantalla. Usa la misma búsqueda que el menú (aplicaciones y
ajustes) y resuelve cálculos sencillos: `+ - * / ^`, paréntesis y decimales con
punto o coma. Intro lanza la fila seleccionada o copia el resultado al
portapapeles; Esc la cierra. Sin texto muestra las aplicaciones ancladas y
recientes. Los submenús se abren dentro de la paleta y se vuelve con Retroceso.
Con otros temas la orden no hace nada.

Necesita el menú de inicio activado. El instalador añade el atajo solo si
Super+P está libre. En una configuración propia:

```sway
bindsym Mod4+p exec --no-startup-id ~/.local/bin/swayshellctl search
```

El tamaño se calcula con todas las filas del menú raíz y el buscador. Las
páginas cortas dejan espacio vacío abajo. En las listas largas puedes
desplazarte con la rueda o las flechas sin cambiar el tamaño del menú. La fila
seleccionada queda a la vista. Los avisos y las confirmaciones usan el espacio
del menú. El ancho habitual es de unos 300 px. La fuente y el espaciado de
`Theme` definen las proporciones y, en pantallas bajas, las filas se ajustan
para que la raíz quepa en el 90 % de la altura de la pantalla.

El buscador recibe el foco al abrir y conserva su tamaño y posición dentro del
menú en todos los niveles. El primer nivel sigue el orden Aplicaciones,
Instalar, Eliminar, Actualizar, Apariencia, Módulos, Sistema, Primeros pasos y
Energía en ambos idiomas. Los juegos están en **Instalar → Gaming**. Los iconos
usan Nerd Fonts v3 cuando hay una fuente compatible y tienen alternativa
Unicode. La cabecera muestra el título del submenú hasta que empiezas a
escribir. La búsqueda recorre todo el árbol desde cualquier submenú. Las
coincidencias de la raíz aparecen primero y un divisor las separa de las de los
submenús cuando hay resultados de ambos tipos. Cada resultado muestra su ruta
debajo del nombre. La búsqueda usa las etiquetas, los identificadores y los
alias. También usa el nombre genérico y las palabras clave de las aplicaciones.
El orden dentro de cada grupo da prioridad a las coincidencias más cercanas y
resuelve los empates alfabéticamente.

La búsqueda es contextual para las aplicaciones del catálogo (IA, mensajería,
juegos y herramientas) y muestra una sola fila por aplicación:

- Si no está instalada, ofrece **Instalar**.
- Si ya está instalada, ofrece **Abrir** y no vuelve a instalarla. Las
  aplicaciones de IA en terminal, como Claude, se abren en una terminal flotante
  con `open-ai`; solo acepta las herramientas de la lista cerrada, exige una
  terminal interactiva, ejecuta el binario sin shell y rechaza los que no son
  del usuario o de root o que otros pueden modificar. Si una aplicación
  instalada no tiene nada que abrir, la fila solo informa.
- Si estás en **Eliminar** (o en uno de sus submenús), la búsqueda solo ofrece
  **Eliminar** lo instalado. Una CLI sin desinstalador compatible aparece como
  fila informativa (`startmenu.ai_remove_manual`).
- Mientras el sistema comprueba lo instalado no se ofrece instalar ni abrir. Una
  aplicación con acceso directo ya presente se ofrece abrir sin esperar.
- Si la lista de aplicaciones no se puede leer (falla o tarda más de cinco
  segundos), las aplicaciones que se reconocen por su acceso directo y no
  constan como instaladas aparecen como **Desconocido**, tanto en su página como
  en la búsqueda, sin ofrecer instalarlas, y el pie avisa del fallo. Vale
  también para **Battle.net** y para el paso de la máquina Windows de **Primeros
  pasos**, salvo si la comprobación del sistema no encontró el acceso directo de
  la máquina en su sitio (porque aún no se creó o porque se retiró): entonces
  esa fila de Herramientas, y su paso de la guía si hay máquina, no quedan en
  **Desconocido** (la lista aún podría traer el acceso directo ya retirado) y
  ofrecen crearla. Las entradas sin acceso directo que comprobar (como las
  herramientas de IA de terminal, que tienen su propia comprobación, o las que
  no declaran ninguno) conservan su estado: ofrecen **Instalar** si no están
  instaladas y **Abrir** si su comprobación dice que ya lo están. Antes de que
  Inicio consulte el sistema (la guía que se abre al iniciar sesión no lo hace),
  el paso de la máquina Windows se ofrece sin estado ni aviso; solo al elegirlo
  se consulta y queda como **Desconocido** o **Cargando aplicaciones…**, sin
  ejecutar nada. Si /dev/kvm falta, el motivo de la máquina Windows se muestra
  antes que el aviso de lista no leída. Inicio vuelve a leer la lista cada vez
  que se abre. Si una lectura falla, el aviso se mantiene hasta que otra termina
  bien. Mientras ninguna lo haya hecho, cada apertura deja esas filas inactivas
  y el pie dice **Cargando aplicaciones…** al seleccionarlas (en la búsqueda lo
  muestra la propia fila) hasta que la lectura responde o vence su plazo de 5 s.

**Todas las aplicaciones**, la primera fila de **Aplicaciones**, junta las
aplicaciones instaladas, incluidas las del catálogo que no tienen acceso directo
(como las CLI de IA), sin repetir ninguna y ordenadas por nombre. Lo que no está
instalado no aparece: se instala desde **Instalar** o desde la búsqueda general.
En el diseño Eleven la abre también el botón del mismo nombre. Su buscador
filtra solo esa lista y cada fila indica **Instalada**. Un clic o Intro abre la
aplicación, salvo en las instaladas que no tienen lanzador ni nada que abrir:
esas filas solo informan. El clic derecho ofrece **Eliminar**, con la
confirmación habitual, en las aplicaciones del catálogo que tienen
desinstalador; para el resto no aparece. Volver regresa a Aplicaciones.

Mueve el ratón sobre una fila o pulsa ↑ o ↓ para cambiar la selección. Al abrir
o cambiar de página, un puntero quieto conserva la selección que marca el menú.
Intro abre la acción disponible seleccionada y la primera coincidencia queda
seleccionada al empezar a escribir. Las filas atenuadas también se pueden
seleccionar para consultar el motivo en la línea inferior. Si falta un
componente instalable, pulsa la fila o Intro para abrir la ventana de progreso y
responder «¿Instalar X?» (`yay` se instala en un terminal flotante). Hibernar
sin swap solo muestra el motivo. La ventana de progreso y los terminales de
mantenimiento muestran el título de la acción en el idioma del menú y presentan
el comando antes de pedir confirmación. Los interruptores de
Módulos se accionan desde cualquier punto de su fila. Accionar un interruptor no
cierra el menú. → abre el submenú seleccionado con el campo vacío. El botón
Atrás del ratón sube un nivel y deja abierto el menú en la raíz. Con el campo
vacío, ←, Esc y Retroceso también suben un nivel. En la raíz, Esc cierra el
menú. Si hay una búsqueda activa, Esc restaura la vista desde la que empezaste a
buscar. Retroceso hace lo mismo al borrar el último carácter. Durante una
confirmación, Esc la cancela y deja el menú abierto. También puedes cerrar el
menú con un clic fuera.

La lista se actualiza como mucho una vez por apertura del menú: al abrirlo o, si
se abre en Primeros pasos (como al iniciar sesión), al pasar a otra vista o
buscar. Mientras se lee, también al volver a leerla, las aplicaciones que no
constan como instaladas muestran «Cargando aplicaciones…» (o la comprobación del
sistema, si sigue en curso) en lugar de ofrecer instalarlas.

La fila de la máquina virtual de Windows y su paso de Primeros pasos no ofrecen
abrirla hasta que responde la comprobación del sistema, que sabe si su acceso
directo sigue ahí. Si hay un archivo ajeno con ese nombre, la lista lo muestra
como cualquier otra aplicación.

Busca archivos `.desktop` en `$XDG_DATA_HOME/applications` (por defecto,
`~/.local/share/applications`) y en los directorios `applications` de
`$XDG_DATA_DIRS`. Resuelve los enlaces a estas raíces y omite los enlaces a
subdirectorios dentro del catálogo. Admite enlaces a archivos regulares de hasta
256 KiB, como los lanzadores de Flatpak. Omite las entradas inválidas y las
destinadas a otros escritorios. Una entrada de usuario con `Hidden=true` oculta
la copia del sistema con el mismo ID.

GIO abre cada aplicación en una unidad transitoria de systemd del usuario. La
aplicación puede escribir en tu directorio personal y sigue abierta si reinicias
swayshell. Este modo requiere systemd 254 o posterior para usar
`--expand-environment=no` y pasar los argumentos literalmente. Consulta el
[manual de
`systemd-run`](https://www.freedesktop.org/software/systemd/man/latest/systemd-run.html).

El modo alternativo solo se activa si falta `systemd-run` o si este rechaza esa
opción por desconocida. En ese caso GIO lanza desde la unidad de swayshell con
sus restricciones y el menú registra un aviso en el diario. `swayshellctl
doctor` avisa si falta el ejecutable. Cualquier otro error de lanzamiento llega
como notificación del escritorio, no en el menú; si no está `notify-send`
(`libnotify`), solo queda en el diario.

## Primeros pasos

**Inicio → Primeros pasos** es una guía corta para quien empieza a usar el
escritorio. Está disponible en todos los temas y diseños, y siempre se puede
abrir desde Inicio. Cada fila abre algo que ya existe:

| Fila | Qué abre |
| --- | --- |
| Ver tus archivos | Tu equipo en el explorador elegido |
| Cambiar el aspecto | **Apariencia → Temas** |
| Conectarte a una red Wi-Fi | El panel del módulo de red |
| Instalar aplicaciones | **Inicio → Instalar** |
| Super, Alt+Tab y captura | La lista de atajos de teclado |
| Ajustes rápidos | El panel de ajustes rápidos |
| Abrir la máquina Windows | La [máquina virtual de Windows](#máquina-virtual-de-windows); sin su acceso directo, la vuelve a crear |

Alt+Tab y Alt+Shift+Tab recorren las ventanas del layout actual; consulta
[Teclas](TECLAS.md).

La fila de Windows solo aparece donde ya hay una máquina: instalada, a medio
instalar o quitada conservando sus datos. Sin acceso directo no hay nada que
abrir, y la fila crea la máquina de nuevo o continúa donde quedó. Si el módulo
de red o de ajustes rápidos está apagado, la fila lleva a **Módulos** para
activarlo. Volver desde un destino de Inicio regresa a la guía.

La guía no instala nada por sí sola ni pide contraseñas. Crear la máquina, como
cualquier acción que necesite un paquete, sigue las reglas de siempre: muestra
el comando y pide confirmación.

Abrir la guía solo lee lo que Inicio necesita para mostrarse: la configuración
de swayshell, las aplicaciones fijadas y recientes (solo con el diseño Eleven o
con el diseño Crystal, y sin barra de tareas) y el archivo `windows-vm.json`,
que indica si hay una máquina de Windows (instalada, a medio instalar o quitada
conservando sus datos). No escanea las aplicaciones instaladas: eso ocurre, como
mucho una vez por apertura, al salir de la guía o al buscar. Solo hay una
excepción: si al elegir la fila de Windows la comprobación no encuentra el
acceso directo ni sabe que falta (porque hay un archivo ajeno con su nombre),
esa fila lee entonces la lista y espera a que termine, en lugar de quedar en
**Cargando aplicaciones…**, también si la comprobación ya había respondido al
elegir antes **Ver tus archivos**. Las comprobaciones de hibernación y
mantenimiento se hacen al pasar a otra sección, al buscar, al elegir **Ver tus
archivos** o al elegir la fila de Windows. Esas dos filas preguntan primero y
abren con la respuesta; si falta lo que necesitan, quedan atenuadas con el
motivo. Si empiezas a buscar o eliges otro paso antes de que llegue la
respuesta, no se abren: vuelve a elegir la fila.

En cada inicio de sesión, `swayshellctl first-steps` espera al shell y abre
Inicio en esta página. **No mostrar al iniciar sesión** lo desactiva; la
elección se guarda como `firstSteps.dismissed` en el `config.json` de swayshell.
También puedes cambiarla desde una terminal:

```sh
swayshellctl set first-steps dismissed
swayshellctl set first-steps shown
```

El arranque automático lo añade el instalador a su bloque de Sway. En una
instalación anterior, vuelve a ejecutar el instalador para añadirlo.

**Volver a una versión anterior:** esa versión rechaza `firstSteps` como campo
desconocido. Quita la clave `firstSteps` de `config.json`; mientras siga ahí,
los cambios por CLI fallan.

## Diseño Eleven

Solo con `theme.name: "eleven"`, la primera pantalla de Inicio se organiza así:

1. **Buscador**, arriba.
2. **Anclados**: hasta tres filas de iconos por página, con el botón **Todas las
   aplicaciones** en la cabecera. Si no caben, aparecen puntos debajo para
   cambiar de página; con el teclado, AvPág y RePág. El clic derecho ancla o
   desancla.
3. **Recomendados**: las últimas aplicaciones abiertas y, hasta completar seis,
   otras instaladas. Cada una lleva debajo «Abierta hace poco», su nombre
   genérico o «Aplicación instalada».
4. **Más opciones**: las categorías, plegadas hasta que se pulsa. El menú
   recuerda si la dejaste abierta o cerrada.
5. **Pie** con el usuario, que abre Sistema, y el botón de energía.

Tab y las flechas izquierda y derecha recorren los controles visibles en ese
orden. Arriba y abajo se mueven por filas y, al salir de una sección, entran en
la contigua.

## Diseño Crystal

Solo con `theme.name: "crystalshell"`, la primera pantalla de Inicio mide
720×600 (o lo que permita la pantalla) y se organiza así:

1. **Buscador**, arriba.
2. **Anclados**: rejilla de seis columnas en páginas de tres filas (dos si el
   alto del menú no basta para las tres: una pantalla baja, como 1024×600, o
   una fuente de línea más alta o un tamaño del texto mayor (ver
   docs/TEMAS.md), que también pueden reducirlas a dos en 1366×768),
   con el botón **Todas las aplicaciones** en la cabecera. Los puntos, AvPág y
   RePág cambian de página; el clic derecho ancla o desancla.
3. **Recientes**: una fila con las últimas aplicaciones abiertas que no estén
   ancladas.
4. **Categorías** con icono en una tira inferior que no se desplaza. La última,
   **Energía**, abre el menú de energía.

Tab y las flechas recorren los controles, Escape cierra y escribir desde
cualquiera de ellos empieza una búsqueda. Comparte anclados y recientes con
Eleven y la barra de tareas.

## Apariencia

- **Barra** permite elegir el estilo, el modo de transparencia y su nivel. Para
  mover, agrupar y separar módulos con clics, abre [Inicio → Módulos → Grupos de
  módulos](MODULOS.md#editar-grupos-con-clics).
- **Paneles** permite elegir su modo de transparencia y su fondo claro u oscuro.
  Cuando el modo es **Auto**, los paneles siguen el modo de la barra.
- **Tema** permite elegir la paleta y el acento. Para usar un color propio, abre
  **Tema → Acento**, escribe un color `#RRGGBB` y pulsa Intro sobre la opción
  que aparece. Las opciones automáticas de estilo, color y fondo usan el tema
  activo.
- **Fuentes** permite elegir la familia de texto de la interfaz. Con **Auto** se
  usa la fuente del tema. La familia predeterminada de `retro-terminal` y `cielo` es `JetBrainsMono Nerd
  Font`, que no está en los repositorios oficiales de Fedora ni la ofrece el
  instalador: sin ella el texto usa otra fuente del sistema (véase
  [Iconos y fuentes en Fedora](MODULOS.md#iconos-y-fuentes-en-fedora)).
- **Posición del menú de inicio** elige entre abrirlo junto al botón (valor
  predeterminado) o centrarlo en la pantalla desde la que se abre con el botón o
  con la tecla Super. También con los temas Eleven y CrystalShell, la opción
  junto al botón lo abre junto al botón de Inicio.
- **Dock**: en **Barra**, **Activar dock** lo enciende o apaga, **Posición
  dock** elige el borde (arriba, derecha, abajo o izquierda) y **Ocultar dock
  automáticamente** lo esconde mientras no se usa. Se guardan en `dock.enabled`,
  `dock.position` y `dock.autohide`.
- **Fondos** configura las imágenes y los colores del escritorio y del bloqueo.
- Elegir en **Tema** `eleven` o `crystalshell` aplica también su disposición,
  sin pedir confirmación, deshaciendo antes la del otro. Elegir cualquier otro
  tema quita la disposición aplicada y recupera la barra anterior.
- **Disposición** aparece mientras el tema en uso es `eleven` o `crystalshell`,
  con las acciones de la disposición de ese tema, y con cualquier tema mientras
  quede una disposición que quitar:
  - **Disposición Eleven** reorganiza la barra y activa la barra de tareas, los
    ajustes rápidos y la bandeja del sistema, previa confirmación. Detalles en
    [Temas](TEMAS.md#disposición-eleven).
  - **Disposición Crystal** pone la barra arriba, enciende el dock, el [menú del
    sistema](MODULOS.md#menú-del-sistema-solo-crystalshell), los ajustes rápidos
    y la bandeja y apaga la barra de tareas, previa confirmación. Detalles en
    [Temas](TEMAS.md#disposición-crystal).
  - **Quitar disposición Eleven** o **Quitar disposición Crystal** aparece
    cuando hay una barra anterior que recuperar; el tema no cambia.

En **Barra** y **Paneles**, cada deslizador ajusta su propio nivel de
transparencia. El tope del deslizador depende del tema, de su modo claro u
oscuro: es hasta donde el texto conserva un contraste de 4,5:1, que en los temas
incluidos queda entre el 2 y el 12 % en los paneles y entre el 2 y el 24 % en la
barra. Los máximos fijos del código (80 % y 25 % en cristal, 100 % y 32 % en
transparente) quedan por encima de todos esos topes, así que cristal y
transparente tienen el mismo tope. Si el tema no admite ninguna transparencia, el
deslizador queda desactivado y una nota lo explica.
El botón **Auto** restaura el nivel del modo activo. En **Barra** es el 40 % para
cristal y el 70 % para transparente; en **Paneles**, el 20 % y el 28 %. Con el
tema `crystalshell`, el 16 % para cristal en ambos. El recorte es el mismo. En modo
sólido, el deslizador queda oculto. Las letras, los iconos y los bordes
conservan su opacidad.

Cada cambio se guarda en `config.json` y se aplica al menú, a los paneles y a la
barra. Al cambiar la paleta, swayshell actualiza el bloque de colores gestionado
de Sway para su próxima recarga. Si esa escritura falla, Apariencia muestra un
aviso y el cambio de la barra queda guardado.

### Fondos

En **Apariencia → Fondos** verás el nombre o color del fondo del destino
seleccionado y su modo. Elige **Destino** (Escritorio, Bloqueo o Ambos) y
**Modo** (Rellenar, Ajustar, Centrar o Mosaico). En **Imagen** puedes recorrer
la lista con las flechas, la rueda o el ratón. Las fotos del catálogo y el fondo
actual tienen una miniatura en el espacio del icono. Las miniaturas se cargan de
forma asíncrona a tamaño reducido y, si la carga falla, se ve el icono de fondo.
El fondo activo lleva la marca **✓ ACTUAL**. El catálogo incluye los fondos de
swayshell y las imágenes de `~/Pictures`, `~/Imágenes` y
`~/.local/share/swayshell/wallpapers`.

**Otro archivo…** abre el selector de Qt para elegir una sola imagen. Empieza en
`~/Imagenes`, `~/Imágenes` o `~/Pictures` si existe alguna de esas carpetas, y
en la carpeta personal en caso contrario. Filtra por PNG, JPEG, WebP y BMP. La
vista de archivos y sus iconos los controla el selector del sistema o de Qt. Al
elegir una imagen, se aplica la misma validación que al escribir o pegar su ruta
y pulsar Intro. Cancelar devuelve el foco al campo de ruta sin cambiar el fondo.
**Buscar archivo…** vuelve a abrir el selector. Para aplicar un color, abre
**Modo → Color sólido**, escribe `#RRGGBB` y pulsa Intro. Con el campo vacío,
Intro aplica `#181825`.

El escritorio admite PNG, JPEG, WebP y GIF. El bloqueo admite PNG y JPEG. Las
imágenes tienen un límite de 64 MiB, 16 384 píxeles por lado y 100 megapíxeles.
swayshell copia la imagen seleccionada a su biblioteca local y usa esa copia
para aplicar el fondo. Para el escritorio escribe en el bloque gestionado de
Sway y aplica el cambio en vivo. Para el bloqueo actualiza las opciones de fondo
en `~/.config/swaylock/config`, que la pantalla de bloqueo nativa también lee
(usando el fondo del escritorio o el color del tema si no hay imagen de bloqueo)
y mantiene sincronizadas para el respaldo con `swaylock`. Fondos rechaza la
edición si esa ruta contiene un enlace simbólico. Se guarda una copia privada
junto a cada configuración existente antes de editarla. **Restaurar
predeterminado** retira los ajustes de ambos destinos y recupera las opciones
que ya estaban en la configuración personal de swaylock.

## Módulos

Abre Módulos para ver los módulos activos y desactivados. Pulsa una fila para
activar o desactivar el módulo al instante. También puedes encontrar módulos con
el buscador. La línea inferior muestra el resultado del guardado y las
conmutaciones se bloquean hasta verificar la configuración actualizada.

La fila **Instalar módulos y controladores** abre una ventana para añadir
módulos externos desde una URL `https` o una carpeta local, activarlos,
desactivarlos y quitarlos; ver [Instalar desde la ventana
gráfica](MODULOS-EXTERNOS.md#instalar-desde-la-ventana-gráfica).

## Archivos

**Este equipo**, la segunda entrada de **Aplicaciones**, abre `computer:///` en
el explorador de archivos elegido para consultar las unidades y su capacidad.
Si faltan Thunar y Nautilus, la entrada se atenúa y la línea de estado indica el
motivo. El explorador (Thunar por defecto; en Fedora, también Nautilus) se elige
en **Predeterminadas → Archivos**, ver
[Explorador de archivos](#explorador-de-archivos). También puedes abrirla con
`swayshellctl files`, `qs ipc -p /ruta/a/swayshell/shell/shell.qml call
swayshell open thispc` o **Super+E** si tu configuración de Sway deja libre ese
atajo.

## Sistema

**Sistema → Administrador de tareas** abre `btop` si está disponible o `top` en
un terminal flotante. La entrada usa un glifo de procesador con el color de
texto del tema. También puedes abrirla con `swayshellctl task-manager` o
**Ctrl+Mayús+Esc** si la combinación está libre. Al abrir `btop`, swayshell
genera un perfil temporal privado que usa la paleta activa para bordes,
selección y gráficas. El fondo toma la opacidad del tema del panel. El perfil se
elimina al cerrar el monitor y la configuración habitual de `btop` queda
intacta.

**Sistema → Ajustes** abre el panel del módulo `settings`, que está retirado de la
barra. También se abre desde **Ajustes** en el menú del sistema de CrystalShell o
buscando «ajustes», «tamaño del texto», «apagar pantalla» o «recargar Sway» en el
buscador de Inicio; con el módulo `display` activado, también «pantallas»,
«monitor», «resolución» o «brillo». La pestaña **Pantalla** elige tras cuánto
tiempo de inactividad se apaga la pantalla y el tamaño del texto de la interfaz
y, con ese módulo, tiene el botón **Abrir Pantallas**; la pestaña **Sway** tiene
el botón para recargar la configuración de Sway, que antes la valida. Se maneja
con el teclado: **Tab** y **Mayús+Tab** mueven el foco por las pestañas y los
botones, **Intro** o **Espacio** pulsan el botón con foco, **Re Pág** y
**Av Pág** desplazan la pestaña **Pantalla** cuando no cabe y **Esc** vuelve a
Sistema. La lista de módulos y la zona horaria no se repiten porque Inicio ya
tiene sus propias páginas. Los detalles están en
[Panel de Ajustes](MODULOS.md#panel-de-ajustes).

**Sistema → Guardados de .exe** abre la ventana para crear y restaurar copias de
las partidas de juegos ejecutados como `.exe`.

**Sistema → Servidor SSH** muestra si el servidor está activo y pide
confirmación en la ventana de progreso antes de cambiarlo. Si falta, ofrece
instalarlo. Al activar usa solo `sshd.service`; al desactivar detiene y
deshabilita `sshd.service` y también `sshd.socket`, si existe, porque un socket
activo mantiene el puerto abierto. Si no se puede leer el estado, no ofrece
activarlo. No abre puertos en el cortafuegos.

Las acciones de mantenimiento del terminal muestran su resultado al terminar y
se cierran automáticamente si se cancelan.

El catálogo de paquetes, la ventana de copias de partidas y la prueba de
velocidad se cierran con **×**. Pulsa **Tab** para enfocar el botón y **Intro**
o **Espacio** para activarlo. El terminal flotante de información, tareas y
mantenimiento muestra la **×** de la propia terminal.

El menú Inicio y los paneles que se abren desde la barra no llevan **×**: se
cierran con **Escape** o al pulsar fuera.

Sway no ofrece una **×** configurable en las barras de título que dibuja el
compositor. Las aplicaciones que dibujan su propia barra pueden incluirla. Para
cerrar la ventana enfocada, usa **Super+Mayús+Q** con los atajos predeterminados
de swayshell.

**Sistema → Información del sistema** muestra los datos del equipo y el uso de
CPU, memoria y disco en una ventana flotante de `foot` (120x30) con el tema
activo: a la izquierda el logo ASCII de la distribución detectada por
`fastfetch`, coloreado con los tonos de acento y apagado de la paleta, y a la
derecha las secciones Hardware, Software y Tiempo con título en acento, línea
fina de separación, claves alineadas y una barra con los colores del terminal al
final. Funciona igual en tema claro y oscuro. **Sistema → Atajos** permite
editar o restaurar los atajos de Sway y **Sistema → Predeterminadas** elige el
navegador, el gestor de archivos, el terminal, el editor, el visor de imágenes y
el reproductor de vídeo. **Sistema → Seguridad** agrupa SELinux, Firewall,
Discos e Inicio automático (SELinux y Firewall abren la misma ventana de
Seguridad, cada uno en su página; cada cambio pide confirmación y muestra antes
el comando exacto). En esa ventana las páginas **Resumen**, **Booleanos**,
**Contextos** y **Avisos** son de SELinux y **Cortafuegos** es la del
cortafuegos: Tab recorre los controles, las flechas arriba y abajo cambian de
sección, Intro o Espacio activan y Esc cancela la confirmación abierta o cierra
la ventana. Discos es una única entrada que también responde a la búsqueda de
«montaje automático». Dentro hay una fila por disco (identificado por su UUID)
que abre sus cuatro acciones: **Abrir**, **Desmontar**, **Montar al iniciar** (o
quitarlo) y **Mostrar en el gestor de archivos**. Las que no se pueden usar
aparecen desactivadas con el motivo.

En equipos con SELinux (Fedora), un disco montado en `/mnt/<nombre>` (con `/mnt`
enlazado a `/var/mnt`, en la ruta real `/var/mnt/<nombre>`) puede quedar sin
iconos de `.exe` ni miniaturas en Thunar. En ese caso aparece además **Reparar
iconos y miniaturas**, solo si SELinux está en Enforcing o Permissive, existe
`/usr/sbin/semanage` y la carpeta no tiene ya la etiqueta `user_home_t`. En el
terminal flotante muestra los tres comandos y, tras confirmar, ejecuta:

```sh
sudo semanage fcontext -l -C -n   # consulta, tras confirmar
sudo semanage fcontext -a -t user_home_t "/mnt/<nombre>(/.*)?"
sudo restorecon -R /mnt/<nombre>
```

Esos comandos son los de un `/mnt` normal. Si `/mnt` es un enlace de root a
`/var/mnt`, absoluto o relativo (`var/mnt`), se opera sobre la ruta real
(`/var/mnt/<nombre>`), que es la que aparece en `restorecon` y en las
comprobaciones; la regla de `semanage` se escribe con `/mnt/<nombre>` cuando la
política de SELinux declara `/var/mnt` equivalente a `/mnt` (no al revés) y, si
no, con `/var/mnt/<nombre>`. Se revisan las reglas y equivalencias locales
escritas con cualquiera de las dos rutas. Una equivalencia local entre
`/var/mnt` y `/mnt` detiene siempre la reparación.

Ese mismo enlace cuenta para el resto de acciones: los discos montados en
`/var/mnt` no figuran como partición del sistema, así que se pueden **Abrir** y
**Desmontar**, y también **Montar al iniciar**, que reconoce como ocupado un
punto escrito en `/etc/fstab` con la ruta real. **Montar al iniciar** usa la
carpeta `/mnt/<nombre>` (la etiqueta del disco sin caracteres especiales o, sin
etiqueta, un nombre derivado del UUID), que no debe existir o debe estar vacía:
si el disco ya está montado justo en ella y tiene contenido, desmóntalo antes.
Si no se puede leer su contenido, tampoco se usa: el aviso dice que no se sabe
si está vacía. Con `/mnt` enlazado a `/var/mnt`, la línea de `/etc/fstab`, la
creación de la carpeta y el montaje usan la ruta real `/var/mnt/<nombre>`:
`findmnt --verify` avisa de «non-canonical target path» si una línea nombra un
punto a través de un enlace. Solo se admite ese enlace con ese destino. Si
`/mnt` es un enlace a otro destino, pasa por otro enlace o lleva a una carpeta
que otros usuarios puedan modificar, **Montar al iniciar** y la reparación no
cambian nada; el aviso de **Montar al iniciar** nombra el enlace de `/mnt`
(quitar o corregir una línea ya escrita sigue siendo posible). El menú avisa del
enlace también en un disco sin montar, en vez de ofrecer **Montar al iniciar**.
Un disco que ya está montado detrás de ese enlace en la carpeta real que el
enlace nombra (por ejemplo, `/var/mnt/<nombre>`) no figura como partición del
sistema: el menú muestra ese mismo aviso del enlace y no deja **Abrir**,
**Desmontar** ni activar **Montar al iniciar**. Si el enlace lleva a cualquier
otra carpeta (`/var`, `/home`…), lo montado en rutas del sistema sigue figurando
como «Partición del sistema». Tampoco se admiten enlaces dentro de `/mnt`. Si el
enlace es el admitido pero falta la carpeta `/var/mnt`, tanto el menú como el
aviso de **Montar al iniciar** lo dicen, sin culpar al enlace: se crea con `sudo
mkdir -m 0755 /var/mnt` y se repite.

El servicio de Swayshell corre aislado y desde dentro los archivos de `root` se
ven con el UID de desbordamiento del sistema (normalmente 65534), igual que los
de cualquier otro usuario sin correspondencia en ese espacio de usuarios. Ese
UID se admite como dueño solo para mostrar el menú y para **Abrir** y
**Desmontar**; **Montar al iniciar** y la reparación se ejecutan en el terminal,
fuera del servicio, y exigen que el dueño sea `root`.

El terminal muestra los tres comandos (consulta de las reglas locales, alta de la
regla y `restorecon`) y no ejecuta nada con `sudo` hasta que confirmas; la consulta
`semanage fcontext -l -C -n` es el primero que se lanza, justo después de confirmar.
Como la consulta va después de confirmar, el alta de la regla se muestra siempre; si
la regla ya existe, no se ejecuta y solo se vuelve a aplicar `restorecon` (el
terminal lo avisa tras la confirmación). Se detiene sin cambiar nada si la consulta
falla o si alguna regla o equivalencia local puede afectar a `/mnt/<nombre>` o a
algo dentro: `semanage` modificaría en silencio una regla previa o la nueva taparía
una más concreta. Ante una expresión que no pueda descartar, también se detiene; por
ejemplo, con cualquier regla que use `|` fuera de paréntesis o de una clase `[…]`.
La carpeta debe ser un punto de montaje y seguir siendo el mismo disco antes de
aplicar y al terminar; si no, no se da por reparada. Tampoco puede haber nada
montado dentro (por ejemplo, `/dev` o `/home` enlazados en un chroot), porque
`restorecon -R` entraría ahí: se comprueba en `/proc/self/mounts` al empezar, tras
confirmar, tras la consulta (que puede haber esperado la contraseña de `sudo`) y
justo antes de `restorecon`. Desmonta esos sistemas y repite. Si `restorecon` no
llega a ejecutarse, falla o se interrumpe, la fila sigue disponible (queda una marca
en `${XDG_STATE_HOME:-$HOME/.local/state}/swayshell/icons-repair/`) y, como la regla
ya existe, al repetir solo ejecuta `restorecon`. Si lo que falla es añadir la regla,
se conserva la marca que hubiera dejado una reparación anterior.

La contraseña la pide `sudo` en ese terminal; no se desactiva SELinux ni se
tocan las reglas de `sudoers`. El cambio afecta a todos los archivos del disco,
así que un servicio del sistema que los use (web, Samba…) puede perder el
acceso. El nombre solo admite letras, números, `_` y `-`, sin enlaces
simbólicos. En exFAT, FAT y otros montajes que no guardan etiquetas (sin
`seclabel`) la acción aparece desactivada. Para quitar la regla: `sudo semanage
fcontext -d "/mnt/<nombre>(/.*)?"` y después `sudo restorecon -R /mnt/<nombre>`.
Con `/mnt` enlazado a `/var/mnt`, `sudo semanage fcontext -l -C` muestra con qué
ruta se creó la regla: si es `/var/mnt/<nombre>(/.*)?`, quítala con `sudo
semanage fcontext -d "/var/mnt/<nombre>(/.*)?"`; en los dos casos aplica después
`sudo restorecon -R /var/mnt/<nombre>`.

Las preferencias se guardan en `${XDG_CONFIG_HOME:-$HOME/.config}`. Si el
archivo está enlazado con Stow, se actualiza su destino y se conserva el enlace.
**Sistema → Seguridad → Firewall** abre la ventana de Seguridad, con el tema de
los paneles, para gestionar `firewalld` (`firewall-cmd`) o `ufw`. Puedes
activarlo desde la ventana y abrir puertos, rangos TCP/UDP o servicios comunes.
En `firewalld` la lista reúne la zona predeterminada y las activas con sus
servicios, puertos, reglas avanzadas, interfaces y orígenes. Cuando hay varias
zonas, puedes elegir la zona de la nueva regla. En `ufw` la lista incluye las
políticas entrante, saliente y de reenvío, y las reglas de la salida detallada.
Las entradas identificadas como **Sistema/Por defecto** están protegidas en la
lista. Las reglas que la ventana puede quitar con seguridad requieren
confirmación. En `firewalld` también puedes asignar cada interfaz de red a una
zona.

Las lecturas se realizan sin privilegios cuando el sistema lo permite. En
`firewalld`, el encendido, la zona predeterminada y el cambio en ejecución de
puertos, servicios e interfaces se piden por D-Bus y los autoriza Polkit. El
paso permanente y los demás cambios solicitan autorización mediante `pkexec`
dentro de una unidad transitoria de systemd de usuario (`systemd-run`) con
listas de argumentos validadas y sin intérprete de shell, conservando
`NoNewPrivileges=yes` en el shell. Si falta un agente de polkit en la sesión,
puedes reintentar con autenticación en una terminal flotante. Si no se detecta
ningún cortafuegos compatible, la ventana muestra un aviso y sugiere el comando
para ejecutarlo manualmente en una terminal flotante sin instalar paquetes por
su cuenta. Los módulos `about` y `settings` ya no existen en la barra: se
eliminan de la lista de módulos y de las configuraciones existentes.

## Energía

Energía ofrece Bloquear, Suspender, Hibernar, Cerrar sesión, Reiniciar y Apagar.
El menú consulta `CanHibernate` de logind cada vez que se abre, salvo en
[Primeros pasos](#primeros-pasos): allí espera a que pases a otra sección,
busques o elijas **Ver tus archivos** o la fila de Windows de una instalación
que quedó a medias. En la lista Energía, Hibernar permanece visible: si logind
no lo permite, selecciona la fila atenuada para ver qué revisar, y cada control
queda deshabilitado si falta su herramienta. En cambio, el desplegable del botón
de energía de los diseños Eleven y Crystal no muestra Suspender ni Hibernar
cuando no están disponibles. Ese desplegable consulta `CanHibernate` cada vez
que se pulsa su botón, también en Primeros pasos, porque es una acción del
usuario (si ya consultó, la primera apertura del menú no repite la consulta).
Mientras no se ha comprobado, Suspender e Hibernar aparecen en él atenuadas;
Hibernar vuelve a atenuarse mientras dura cada nueva consulta aunque una
anterior dijera que no, mientras que Suspender depende de la presencia de
`systemctl`, que se comprueba una sola vez y no se repite al volver a pulsar el
botón. Desaparecen solo si la comprobación concluye que no están disponibles (un
fallo o un tiempo agotado cuenta como no disponible). La respuesta solo muestra
u oculta esas dos filas, sin recrear el menú abierto ni perder la selección del
teclado. **Bloquear** desde el menú de Inicio o el panel `power` activa el
bloqueo nativo, sin consultar `lock.backend`; si el nativo no está disponible o
Sway lo rechaza, recurre a `swaylock`. En cambio, `swayshellctl lock` usa
`swaylock -f` como backend primario y predeterminado, en una unidad transitoria
de systemd de usuario (`systemd-run`), con `pgrep` para comprobar si ya está
activo. `lock.backend` en `config.json` permite elegir para ese comando
`"swaylock"` (predeterminado) o `"quickshell"` (bloqueo nativo). Si faltan
herramientas o el entorno de sesión requerido por swaylock, se intenta el
bloqueo nativo si está disponible.

El bloqueo nativo de Quickshell (`WlSessionLock` mediante `ext-session-lock`)
muestra en cada pantalla el fondo actual desenfocado y ligeramente oscurecido,
con una única caja centrada del tema para escribir la contraseña en la pantalla
activa. El shell conserva `NoNewPrivileges=yes`; la clave se verifica en un
ayudante aparte de una unidad transitoria del gestor de usuario (`systemd-run` +
`unix_chkpwd`, solo cuentas locales `pam_unix`), enviando la contraseña
únicamente por `stdin` y aplicando una pausa de 2 segundos tras cada intento
fallido. `swayshellctl lock` respeta `lock.backend`; con el nativo verifica
`isLocked` hasta unos 3 segundos (deja de esperar en cuanto el shell lo
confirma) y, si el shell no está disponible o no ha llegado a pedir el bloqueo,
recurre a swaylock si están disponibles sus requisitos. La llamada directa
`quickshell ipc -p …/shell/shell.qml call swayshell lock` activa el nativo.

En su primer bloqueo, el nativo comprueba `systemd-run` y `unix_chkpwd`. Si
falta alguno o la comprobación no responde en 2 segundos, intenta el respaldo
con swaylock (necesita `swaylock`, `pgrep`, `systemd-run` y el entorno de
sesión) y, si ese respaldo falla o no termina en 3 segundos, bloquea de forma
nativa igualmente. La sesión solo queda sin bloquear si Sway rechaza también ese
bloqueo y swaylock vuelve a fallar. Cuando de verdad falta `systemd-run` o
`unix_chkpwd`, esa pantalla muestra un aviso y no puede verificar la contraseña:
desde una TTY, instala lo que falte y ejecuta `systemctl --user restart
swayshell`. Tampoco se ejecuta `id -un` al arrancar: lo lanza el bloqueo
(también el de recuperación) antes de esas comprobaciones. Como prima sobre
`$USER` y `$LOGNAME`, mientras esa consulta está pendiente no se verifica la
contraseña: se descarta lo escrito, sin guardarlo, y se avisa («Comprobando el
usuario; vuelve a escribir la contraseña», `lock.username_pending`). Tiene un
plazo de 2 segundos: vencido, se le envía SIGKILL si ya tiene pid (si no, se
cancela su arranque), se ignora su salida tardía y la verificación recurre a
`$USER`/`$LOGNAME`.

Si el shell cae o se reinicia mientras la sesión está bloqueada, Sway mantiene
el bloqueo y el nuevo shell detecta el marcador de sesión en `$XDG_RUNTIME_DIR`
para volver a mostrarlo automáticamente (y, si el servicio está detenido, puedes
ejecutar `swayshellctl lock` desde una TTY con `WAYLAND_DISPLAY` y `SWAYSOCK`).
Si falta tanto el shell como la alternativa, selecciona la fila atenuada para
ver el motivo. Fondos y el instalador gestionan el listener de `swayidle` que
arranca con Sway e invoca `swayshellctl lock` ante las solicitudes de bloqueo de
logind y antes de suspender, hibernar o cerrar la tapa (`before-sleep`): logind
espera a que la sesión esté bloqueada antes de dormir el equipo, con el límite de
`InhibitDelayMaxSec` (5 s por defecto): si el bloqueo tarda más, logind duerme sin
esperar. Si usas tu propio listener de `swayidle`, añádele `before-sleep` con tu
comando de bloqueo. Suspender e Hibernar de este menú no dependen del listener
(es opcional, y puede faltar `swayidle`): bloquean la sesión primero y solo duermen
el equipo cuando consta bloqueada; si en 15 s no se confirma, no lo duermen y lo
avisan.
Las demás acciones muestran Confirmar y Cancelar dentro del menú.
Cancelar recibe el foco inicial. Con Tab o las flechas puedes seleccionar
Confirmar y pulsar Intro. También puedes hacer clic en Confirmar. La
confirmación se acepta desde los 400 ms hasta antes de los 5 s. Esc cancela y
vuelve a Energía. Cerrar el menú también cancela. Se ignoran las repeticiones de
Intro y el teclado espera 400 ms para aceptar otro Intro al salir de la
confirmación.

El widget independiente `power` está desactivado por defecto. El menú carga su
servicio de energía aunque ese widget esté desactivado. Las configuraciones que
activan `power` explícitamente conservan el widget. El antiguo ajuste
`show-power` se admite por compatibilidad. Energía está disponible con ambos
valores.

## Actualizar

- **Actualizar swayshell** abre la ventana de progreso (o el terminal, como se
  explica al final de esta sección) y trabaja con la copia instalada,
  normalmente la ruta resuelta de `$XDG_CONFIG_HOME/swayshell/app`
  (`~/.config/swayshell/app` por defecto). La fila queda atenuada si falta una
  copia Git utilizable. Instala
  swayshell desde una copia del repositorio oficial para habilitarla. Exige un
  árbol limpio, una rama que siga a `origin` y el origen exacto
  `https://github.com/gsus67/swayshell.git`. Git solo usa HTTPS, ignora la
  configuración global y del sistema, desactiva los hooks y rechaza opciones
  locales que puedan alterar esas garantías. Compara el historial en una copia
  temporal. Superadas las comprobaciones de la copia instalada, muestra el canal
  ([stable o main](ACTUALIZACIONES.md#elegir-canal)) y el `git fetch` de esa
  consulta previa, que descarga en la copia temporal y no en la instalada. En el
  canal `stable`, tras esa consulta muestra además la línea «Versión estable
  seleccionada». Si hay una actualización que puede aplicarse directamente,
  antes de pedir confirmación muestra la versión instalada y la nueva (cuando
  las etiquetas de versión permiten nombrar alguna) y los **Cambios nuevos**:
  los asuntos de los cambios, sin identificadores de commit, sin fusiones y sin
  prefijos técnicos como `fix:` o `feat:`. Cuando hay etiquetas de versiones
  nuevas, los agrupa por versión; enumera hasta 60 e indica cuántos más quedan.
  Si Git no puede listarlos, lo avisa y pide la confirmación igualmente. Con tu
  confirmación, muestra los comandos principales, los que actúan sobre la copia
  instalada: descarga exactamente la revisión comparada, la aplica con `git
  merge --ff-only` y ejecuta `swayshellctl apply` y `swayshellctl restart`, que
  renueva además las [unidades de
  usuario](ACTUALIZACIONES.md#unidades-de-usuario) instaladas que no hayas
  modificado. Entre `apply` y `restart` ejecuta también, sin mostrar sus
  comandos, la comprobación de salud de la copia actualizada y `exe_handler.py
  install`. Este último registra el manejador de Proton solo en los tipos `.exe`
  y `.msi` que no tengan otra aplicación predeterminada (en ninguno si lo habías
  quitado); no activa las miniaturas de `.exe`, que solo se activan cuando las
  pides. Si falla, avisa y la actualización continúa. Si ya está al día, hay cambios locales, el historial
  se ha desviado, Git falla al comparar el historial en una copia completa con
  el canal estable («No se pudo inspeccionar la copia Git» y después el error de
  Git) o el origen no coincide, la ventana lo dice: que ya está al día, en su
  frase final; el motivo de un fallo, en Detalles. Cuando la acción del menú
  termina bien (también si no había nada que
  actualizar) y faltan herramientas de iconos (`wrestool`, `icotool` o `bwrap`),
  ofrece instalar `icoutils` y `bubblewrap` mostrando el comando y pidiendo
  confirmación. Si lo rechazas o la instalación no se completa, la acción
  termina con un aviso de error, pero la actualización aplicada se conserva.
  Rechazar la confirmación de la actualización deja intacta la copia instalada.
- **Actualizar sistema** ejecuta `dnf --no-plugins upgrade` en Fedora si todos
  los repositorios habilitados con verificación de firmas usan los metalinks
  oficiales reconocidos de Fedora, incluidos los de Rawhide. La comprobación
  aplica también a repositorios con otro nombre. En Arch ejecuta `pacman -Syu`
  si los repositorios activos incluyen `core` y `extra` y todas las URL
  efectivas apuntan al espejo HTTPS `geo.mirror.pkgbuild.com`, incluidas las que
  vienen de `Include`. También exige firmas de paquetes y bases de datos tanto
  en la configuración global como en cada repositorio. Rechaza `SigLevel` con
  `Never` u `Optional`, incluido `DatabaseOptional`, y cualquier `XferCommand`
  configurado. La entrada muestra un aviso si swayshell no puede verificar la
  configuración. Ambas actualizaciones incluyen el kernel cuando el gestor
  ofrece una versión nueva. Tú decides si continúas al confirmar en el terminal.
- **Herramientas** actualiza en el terminal flotante, con comandos visibles y
  confirmación, las herramientas instaladas fuera del gestor de paquetes del
  sistema y omite las que no estén presentes: `mise` (muestra `mise ls` y `mise
  outdated` y ejecuta `mise self-update --yes` en instalaciones independientes
  más `mise upgrade`), aplicaciones y runtimes de Flatpak por ámbito (`flatpak
  update --user -y` / `--system -y`, incluidas Steam, Heroic, LocalSend, Sober y
  Mensajería), Proton-GE (`flatpak update` sobre su runtime), herramientas CLI
  de IA instaladas con npm en `~/.local` (`codex`, `opencode`, `pi`, con
  `--ignore-scripts`), paquetes de AUR en Arch si hay un asistente y paquetes
  externos instalados, y módulos externos instalados desde Git mediante
  `swayshellctl module update`. Cada paso usa argumentos fijos sin intérprete de
  shell. Si no hay ninguna herramienta instalada, el terminal muestra un aviso
  sin instalar nada automáticamente.
- **Zona horaria** muestra las zonas devueltas por `timedatectl list-timezones`.
  Usa el buscador para elegir la zona, por ejemplo con `mexico city`. El
  terminal vuelve a comprobar la zona contra la lista del sistema antes de
  ejecutar `timedatectl set-timezone`. Si el cambio tiene éxito, se reinicia la
  unidad de usuario `swayshell.service` para actualizar el reloj y se envía una
  notificación mediante `notify-send` del paquete `libnotify`. Si ejecutas
  Quickshell manualmente, reinicia ese proceso para actualizar su reloj.
  Arriba de la página, el selector «24 h / 12 h» elige el formato del reloj. Se
  guarda al pulsarlo y se ve al momento en la barra y en el historial de
  notificaciones; la información del equipo lo usa la próxima vez que se abre.
  Con Tab o Mayús+Tab se llega a él desde el buscador.
- **Controladores** muestra las GPU PCI detectadas con `lspci` (`pciutils`).
  Ofrece Mesa para equipos con GPU AMD o Intel. En Fedora instala
  `mesa-dri-drivers` si falta y lo actualiza si ya está instalado. En Arch usa
  `pacman -Syu extra/mesa` para mantener una actualización completa. Las demás
  GPU muestran un aviso cuando el menú carece de una opción oficial aplicable.
- **Firmware** está disponible cuando existe el ejecutable `/usr/bin/fwupdmgr`
  del paquete `fwupd`. Ejecuta `fwupdmgr update` con los orígenes de firmware
  habilitados en fwupd.

Elige la acción en el menú. **Añadir Flathub**, **Actualizar swayshell**,
**Actualizar desarrollo (main)**, **Restaurar última versión funcional**, las
limpiezas de **Eliminar → Limpieza** y lo que instala o desinstala se siguen en
una ventana de progreso: una frase dice lo que ocurre y cómo termina, y «Ver
detalles» muestra la salida técnica (Detalles), oculta al principio. Antes de
cambiar algo enseña lo que va a hacer y pregunta con los botones «Sí» y «No»;
hasta que aceptes puedes cancelar. Después la acción sigue aunque cierres la
ventana; si hace falta preguntar algo más, la ventana vuelve a abrirse, y
cerrarla con la pregunta a la vista equivale a «No». Cuando hace falta ser administrador, la clave se pide en el diálogo de
Polkit (`pkexec`), y el «Sí» de la ventana sustituye a la pregunta del gestor de
paquetes; por eso, al desinstalar paquetes del sistema, la pregunta incluye lo
que se quitará con ellos.

Van en la ventana, además de las anteriores:

- **Instalar** (paquetes y aplicaciones elegidos en el catálogo, componentes y
  herramientas), **Eliminar** (herramientas, aplicaciones de mensajería y lo
  elegido en la ventana de paquetes: paquetes, AUR, Flatpak y aplicaciones web),
  crear una aplicación web (el nombre y la URL se escriben en la ventana de
  paquetes), **Abrir .exe o .msi** (el archivo se elige en un selector),
  **Predeterminadas**, **AI**, **mise**, **Servidor SSH** e **Instalar o
  actualizar controladores Mesa** (en Fedora).
- **Steam**, **Lutris**, **Battle.net (Lutris)**, **Proton-GE (Steam)**,
  **Corsair Hub**, **Xbox Cloud Gaming**, **NVIDIA GeForce NOW**, **Epic Games
  (Heroic)**, **Roblox (Sober)** y la desinstalación de **Juegos** (incluido
  **umu-launcher**).
- **LocalSend**, **Bitwarden** y **RustDesk**.
- **Aplicaciones Android**, **Actualizar Android**, **Quitar las aplicaciones
  Android** e **Instalar aplicación Android** (el doble clic en un `.apk`).
- **Quitar compatibilidad con .exe y .msi**, **Quitar miniaturas de .exe**,
  **Abrir .exe y .msi con Proton por defecto**, **Quitar la asociación de .exe y
  .msi con Proton** y **Quitar la máquina virtual de Windows** (que pregunta
  aparte antes de borrar el disco con los datos).

Antes del «Sí» de una instalación Flatpak la ventana muestra los permisos que
declara la aplicación; si no puede leerlos, no instala nada.

Siguen en un terminal flotante foot las que eligen en una lista o piden escribir:
AUR (su receta se revisa a mano y `makepkg` pide la
clave), quitar juegos o mensajería sin haber elegido cuál y `yay`. La máquina virtual de
Windows se instala con su propio asistente, y los módulos con su propia ventana
de Sí y No. Las demás acciones también abren el terminal, igual que las
anteriores si la ventana no puede arrancar o falta `flatpak` (Añadir Flathub) o,
solo con las miniaturas de `.exe` activadas, `wrestool`, `icotool` o `bwrap` (las
tres de swayshell). El terminal muestra la acción, el equipo, el origen y el
comando completo. En la pregunta `[S/n]`, Intro o `s`
aceptan (`y` en inglés); las limpiezas preguntan `[s/N]` e Intro las declina. El
fin de entrada o la ausencia de terminal declinan la operación. Si el comando
necesita autenticarte, `sudo` pide la contraseña en el terminal. El terminal se
mantiene abierto para que puedas leer el resultado. Quickshell, la ventana y el
terminal se ejecutan como tu usuario. El instalador avisa si
faltan `foot`, `sudo`, `fastfetch` o `fzf`, y ofrece con confirmación `pciutils`
(Controladores) y `fwupd` (Firmware). Las acciones que cambian paquetes del
sistema requieren `sudo` cuando lo usa el gestor nativo. La vista detallada de
información del sistema usa `foot` y `fastfetch` cuando están disponibles. `fzf`
se usa en Instalar y Eliminar. El buscador integrado del menú funciona por sí
solo. Instala las herramientas que uses desde los repositorios oficiales. Si
instalaste swayshell antes de este cambio, vuelve a ejecutar
`scripts/install.sh` para incorporar la regla flotante al bloque gestionado de
Sway.

## Instalar y Eliminar

Paquetes y Flatpak abren una ventana de catálogo con buscador. Al pulsar
**Instalar**, la ventana de progreso muestra la acción, el equipo, el origen y
el comando exacto antes de pedir confirmación. En Paquetes, también al eliminar,
puedes seleccionar varios resultados. Los selectores de terminal de Eliminar,
que se usan si la ventana no puede arrancar, admiten Tab para marcar varios
paquetes, flechas para cambiar de selección y Esc para cancelar. Dentro del menú, Esc, Retroceso y el botón Atrás del ratón suben un
nivel.

**Eliminar** sigue el orden de **Instalar**. Las secciones son Paquetes, Web
apps, Flatpak, AUR (solo en Arch), Mensajería, Gaming, Compatibilidad, AI,
Herramientas (que incluye LocalSend), Desarrollo, Creación y streaming,
Navegadores y Ciberseguridad. Módulos
aparece al final de Eliminar. Solo se listan las secciones con algo que quitar,
en el menú y en la búsqueda, así que van apareciendo según instalas cosas; si no
hay ninguna, se muestra **Nada que eliminar**. Al elegir un elemento instalado,
la ventana de progreso muestra el comando y pide confirmación antes de
ejecutarlo.

- **Paquetes** usa `dnf5 list --available` en Fedora y `pacman -Slq` en Arch
  para instalar desde repositorios oficiales estables habilitados y verificados.
  La política de Arch cubre `core`, `extra` y, si está habilitado, `multilib`,
  incluidas sus dependencias. Arch usa la base sincronizada existente. En
  Eliminar, **Instalados por ti** es la selección inicial y usa `dnf5 repoquery
  --userinstalled` o `pacman -Qeq` (`pacman -Qe` sin versiones). **Todo lo
  instalado** incluye las dependencias y avisa cuando omite nombres
  incompatibles. Las dos vistas conservan los filtros y la simulación de
  eliminación que protegen el kernel y, en Arch, DKMS.
- **Web apps** crea un archivo `.desktop` por URL HTTPS en
  `~/.local/share/applications` o `$XDG_DATA_HOME/applications`. Admite enlaces
  simbólicos a un directorio de tu propiedad, como los que crean Stow o chezmoi.
  Admite escritura para tu grupo principal, por ejemplo con permisos 0775, y
  rechaza escritura para otros usuarios. Si falta un navegador compatible, la
  ventana de progreso ofrece instalar Chromium. Al confirmar la instalación de un acceso con
  la URL que escribes tú, intenta guardar el favicon HTTPS del sitio en el
  directorio del lanzador. Si no puede obtenerlo, usa un icono genérico del
  tema. Si creas otra vez, con exactamente la misma URL, un acceso propio que
  quedó sin icono, lo sustituye (con el nombre que indiques esta vez) cuando
  llega un icono; si no llega, avisa y lo deja como estaba. Los accesos del
  catálogo (WhatsApp, Corsair Hub, Xbox Cloud Gaming y GeForce NOW) copian al
  lanzador su icono empaquetado de `shell/icons/web` y no hacen ninguna petición
  de red. Las aplicaciones de escritorio usan su icono local original. La
  ventana de progreso distingue en Detalles un nombre no válido, una URL no válida, una URL que ya
  tiene acceso (salvo ese acceso propio sin icono) y una ventana que ya reclama
  otro acceso.
  Eliminar ofrece los accesos de swayshell con la clave
  `X-Swayshell-WebApp=true` y pide confirmación. Cada acceso declara en
  `StartupWMClass` el nombre que Chromium, Chrome o Brave dan a la ventana, para
  que la barra muestre su icono. Como ese nombre incluye el perfil, el acceso
  siempre se abre en el perfil `Default` del navegador
  (`--profile-directory=Default`). Los accesos creados antes no declaran la
  clase: para que la tengan, elimínalos y vuelve a crearlos. El nombre sale del
  servidor y la ruta, así que no se crea un segundo acceso que solo cambie el
  puerto, la consulta, el fragmento o las mayúsculas respecto a otro. Con
  XWayland, dos accesos que solo se diferencian en la barra final (`/a` y `/a/`)
  no se pueden distinguir, y sus ventanas salen como el navegador. Al crear
  se consulta además el catálogo de aplicaciones de escritorio, y tampoco se
  crea si otra aplicación, ajena a swayshell, ya declara esa clase. Como el
  navegador reescribe algunas direcciones antes de nombrar la ventana, al crear
  también se rechazan como URL no válida: segmentos `.` o `..` y `%2e` en la
  ruta; direcciones IPv4 que no estén escritas como cuatro números decimales sin
  ceros a la izquierda (`127.1`, `0x7f.0.0.1`, `2130706433`, `010.0.0.1`),
  incluido cualquier servidor cuya última etiqueta sea un número; y, entre
  corchetes, todo lo que no sea una dirección IPv6, los identificadores de zona
  y las IPv6 con una IPv4 incrustada (`::ffff:1.2.3.4`). Un acceso antiguo con
  una de estas formas se puede eliminar.
- **Flatpak** usa primero el remoto Flathub del usuario y luego el del sistema.
  Si falta Flatpak o el remoto, la ventana de progreso ofrece prepararlos para
  tu usuario. Pulsa **Actualizar** en la ventana para ver el catálogo, que muestra
  el nombre y un resumen de cada aplicación. Selecciona una aplicación y pulsa
  **Instalar**. La ventana de progreso muestra el identificador y el origen al
  pedir confirmación. Eliminar usa `flatpak list --app` y muestra en qué
  instalación está cada aplicación. La ventana de progreso avisa en Detalles si
  falla la consulta a Flathub.
- **AUR** aparece como opción adicional de Instalar en Arch. El terminal ofrece
  preparar `yay` si falta un asistente. Antes de confirmar, avisa de que el
  helper compila un PKGBUILD de terceros e invoca `sudo` internamente. Antes de
  compilar `yay` muestra enteros todos los archivos de la receta, con `PKGBUILD`
  al final: cada nombre tras `= `, cada línea tras `| ` y la continuación de una
  fila partida (a 80 columnas como máximo) tras `+ `. La fila partida termina en
  `↩` y cada tabulador se muestra como `→` seguido de tres espacios. La terminal
  flotante guarda 10000 filas de historial para revisarla, sea cual sea el de
  `foot.ini`. El directorio `.git` del clon, que no se muestra, se borra antes
  de enseñar y compilar la receta. Solo admite ASCII visible, tabuladores,
  saltos de línea y las letras latinas acentuadas que son una letra ASCII con su
  acento. Con cualquier otro carácter, espacios o tabuladores al final de una
  línea, un archivo no vacío sin salto de línea final, un archivo con permiso de
  ejecución, un espacio al final de un nombre, un directorio vacío (como el de
  un submódulo), un enlace, contenido que no es texto UTF-8 o más de 500 filas
  de terminal o 64 KiB en total, no compila nada. Todas las preguntas de sí o no
  descartan lo tecleado antes de mostrarse. El terminal distingue una consulta
  no válida, un fallo del helper y una búsqueda sin resultados. **Eliminar →
  AUR** lista los paquetes instalados ajenos a los repositorios sincronizados,
  incluidos los de AUR, y aplica las mismas protecciones que Paquetes.
- **Mensajería** abre un submenú con las aplicaciones disponibles. Telegram,
  Signal y Element requieren Flatpak. WhatsApp, como web app no oficial,
  requiere Chromium, Chrome o Brave. Cada entrada muestra el icono oficial de la
  aplicación instalada (`.desktop` o caché local de Flatpak) y, si aún no está
  instalada, su icono empaquetado (ver «Iconos empaquetados»); nunca descarga
  iconos de internet por su cuenta. La ventana de progreso
  ofrece instalar las dependencias que falten y comprueba si la aplicación
  seleccionada está instalada antes de ofrecer eliminarla.
- **Instalar → Herramientas → LocalSend** (ya no está suelto en la raíz de
  Instalar) abre la ventana Flatpak para instalar LocalSend
  (`org.localsend.localsend_app`) desde Flathub y enviar archivos por la red
  local. Usa el icono de la aplicación instalada (`.desktop`), el de la caché
  local de Flatpak o el icono empaquetado. Añadir
  Flathub e instalar LocalSend requieren confirmación en la ventana de progreso
  con el comando visible. LocalSend necesita el puerto `53317` TCP/UDP en la red
  local. La entrada, la ventana del catálogo y la de progreso muestran una nota
  sobre el puerto.
  Puedes gestionar el puerto manualmente desde el acceso a **Sistema → Seguridad
  → Firewall** en la ventana, cuando está disponible. **Eliminar → Herramientas
  → LocalSend** comprueba la instalación de Flatpak para tu usuario o para el
  sistema, muestra el comando de desinstalación y pide confirmación antes de
  quitarla.
- **Instalar → Herramientas → Bitwarden** abre el catálogo Flatpak para
  `com.bitwarden.desktop` de Flathub. Usa el icono oficial de la aplicación y
  `https://bitwarden.com/` como sitio oficial. Solo instala al solicitarlo y
  confirmar el comando en la ventana de progreso. **Eliminar → Herramientas →
  Bitwarden** detecta el ámbito de usuario o sistema y pide confirmación antes
  de desinstalar. La búsqueda admite Bitwarden, Passwords, Password Manager y
  Contraseñas. Desarrollo conserva mise y se oculta en Eliminar si no está
  instalado.
- **Instalar → Herramientas → RustDesk** abre el catálogo Flatpak para
  `com.rustdesk.RustDesk` de Flathub (`app/com.rustdesk.RustDesk//stable`), con
  `https://rustdesk.com/` como sitio oficial. Solo instala al solicitarlo y
  confirmar el comando en la ventana de progreso, que avisa de que por defecto
  RustDesk usa servidores públicos de retransmisión y de que puedes usar un
  servidor propio. **Eliminar → Herramientas → RustDesk** detecta el ámbito de
  usuario o sistema y pide confirmación antes de desinstalar. La búsqueda admite
  RustDesk, Remote Desktop y Escritorio remoto.
- **Eliminar → AI** desinstala en la ventana de progreso las herramientas CLI de
  IA compatibles instaladas con npm en `~/.local`, mostrando el comando completo
  (`npm uninstall -g --ignore-scripts`) y pidiendo confirmación antes de
  quitarlas.
- **Eliminar → Desarrollo → mise** desinstala el paquete del sistema con
  confirmación. El comando conserva las dependencias que deja de necesitar.
- **Eliminar → Módulos** muestra los módulos y pregunta **Sí** o **No** en una
  ventana, sin terminal. Los módulos integrados que se pueden quitar se
  desactivan; los módulos de usuario se borran junto con sus archivos, también
  los que tienen el manifiesto dañado, y no se pueden recuperar. Si falla, se
  avisa con una notificación. Los módulos nucleares quedan protegidos y un
  módulo que es un enlace simbólico no se elimina.

La selección se vuelve a verificar antes de ejecutar. El submenú
Instalar usa los orígenes configurados y los helpers instalados.

### Máquina virtual de Windows

Está en **Instalar → Herramientas → Windows**, con el icono de Windows. Antes de
crearla, esa fila la instala; con el acceso directo creado, muestra **Abrir**.
Cuando hay algo que quitar, el mismo submenú ofrece además **Detener** y
**Reparar**, y **Eliminar → Herramientas** ofrece quitarla. Sin x86_64 o sin
acceso a `/dev/kvm`, las filas de crear y reparar explican el motivo. En la
búsqueda, una instalación cortada o con los datos conservados vuelve a ofrecer
instalar, que continúa donde quedó.

Si la lista de aplicaciones no se puede leer, esa fila sigue la regla general
(**Desconocido**, sin ofrecer instalar), con una excepción: si la comprobación
del sistema no encontró el acceso directo de la máquina en su sitio (sin crear o
retirado), la fila y su paso de **Primeros pasos** (que solo existe si hay
máquina) no esperan a la lista, ignoran el acceso directo retirado que esta aún
pueda traer y ofrecen crearla.

Las acciones `windows-vm`, `open-windows-vm`, `stop-windows-vm`,
`repair-windows-vm` y `remove-windows-vm` de
`shell/modules/startmenu/windows_vm.py` se ejecutan en un terminal flotante.
Crear la máquina y cambiar su memoria y sus núcleos se hace, sin terminal, en la
ventana **Windows** (`windows_setup.py`):

- **Crear**: la ventana ofrece la memoria, los núcleos y el tamaño del disco,
  muestra el origen y el tamaño de la descarga (unos 7,9 GB) y empieza con
  **Instalar**. Instala con Polkit los paquetes que falten, comprueba KVM,
  memoria, disco y puertos, crea el secreto y el volumen, descarga la imagen,
  arranca el contenedor y abre el visor, que entra solo. La contraseña se puede
  ver o copiar desde los ajustes de la ventana. Sin esa ventana queda la acción
  `windows-vm` en terminal, que pregunta lo mismo, pide confirmación y muestra
  una vez el usuario y la contraseña. Si se corta, repetirlo continúa donde quedó.
  La licencia de Windows corre por tu cuenta. El contenedor se crea y se vuelve
  a arrancar dentro de un «scope» propio (`systemd-run --user --scope`): cerrar
  el terminal flotante no lo apaga.
- **Abrir** (`open-windows-vm`): arranca el contenedor en su «scope» si está
  parado, espera hasta dos minutos a que responda RDP y abre FreeRDP. Todas las
  opciones, contraseña incluida, se entregan por `/args-from:stdin`; solo se
  redirigen el portapapeles y la resolución. Si Windows sigue instalándose o el
  cliente falla en los primeros segundos, abre el visor web y avisa con una
  notificación. Cuando todo va bien, el terminal se cierra solo.
- **Acceso directo**: al crear la máquina se añade
  `swayshell-windows-vm.desktop` en `~/.local/share/applications` (o en
  `XDG_DATA_HOME`), que ejecuta «Abrir». Un archivo ajeno con ese nombre no se
  sobrescribe. Solo una ventana a la vez puede trabajar con la máquina.
- **Detener** (`stop-windows-vm`): `podman stop` con 120 s de margen para que
  Windows se apague. No actúa mientras otra ventana crea o abre la máquina.
- **Reparar** (`repair-windows-vm`): tras confirmar, recrea el contenedor con la
  imagen fijada, el mismo volumen y secreto, y la memoria, los núcleos y el
  tamaño de disco que ya usaba: los anotados en el archivo de estado o, si no
  constan, los del contenedor. Sirve también para actualizar. Si no se pueden
  saber, no cambia nada: con contenedor, vuelve a intentarlo y, si sigue igual,
  quita la máquina conservando los datos y usa «Instalar»; sin contenedor, usa
  «Instalar» y elige un disco no menor que el que tenía. Un estado anterior a
  v0.1.127 se toma por los valores originales (4 GB de memoria, 2 núcleos y
  disco de 64 GB). Límite conocido: v0.1.127 y v0.1.128 también podían dejar un
  estado así, como `{"version": 1}`, aunque hubieras elegido otros valores. Si
  elegiste un disco mayor y el contenedor no existe o no se puede leer, no uses
  «Reparar»: usa «Instalar» y elige ese tamaño. Si el contenedor existe pero no se puede
  leer, antes tienes que quitar la máquina conservando los datos («Quitar», sin
  aceptar la segunda confirmación): con el contenedor, «Instalar» solo lo
  arranca.
  «Instalar» sobre un disco que ya se usó aplica una sola regla, igual en la
  ventana y en la terminal. Si el tamaño se conoce, no admite uno menor y
  siempre admite el mismo, aunque ya no quepa en el espacio libre. Si no se
  conoce, tienes que escribirlo y confirmarlo (en la ventana, confirmar el
  disco): el máximo es lo que cabe en el sistema de archivos entero, menos los
  16 GiB que se dejan al equipo, y no el espacio libre de ahora, porque el
  disco ya ocupa parte. Con un disco ya usado, tener menos de 40 GiB libres
  avisa, pero no impide instalar ni reparar.
- **Quitar** (`remove-windows-vm`): Eliminar → Herramientas. La primera
  confirmación borra contenedor, imagen y acceso directo, además del certificado
  que FreeRDP guardó para `127.0.0.1:13389`. La segunda, con «no» por defecto,
  borra el volumen y el secreto; si se conservan, se conserva también el estado.
  Solo se tocan los objetos de Podman con la etiqueta propia.

Límites:

- **Requisitos**: equipo x86_64 con lectura y escritura en `/dev/kvm`, al menos
  6 GiB de memoria y 40 GiB libres (avisa por debajo de 72 GiB). Los 40 GiB
  solo se exigen para un disco nuevo.
- **Paquetes**: `podman`, `freerdp`, `xdg-utils` y `webkitgtk6.0` desde los
  repositorios oficiales. Desde el terminal, con el comando visible y
  confirmación, y `sudo` solo se usa en esa transacción; desde la ventana, con
  `pkexec` y la autorización de Polkit. Se consideran instalados si existen
  Podman, `xdg-open`, uno de `sdl-freerdp3`, `xfreerdp3`, `sdl-freerdp` o
  `xfreerdp` en `/usr/bin` y WebKitGTK 6.0.
- **Paquetes al quitar**: Podman, FreeRDP y `xdg-utils` no se desinstalan porque
  pueden usarlos otras aplicaciones.
- **Al desinstalar swayshell**: `scripts/install.sh --uninstall` no ejecuta
  Podman; si existe el estado, avisa de que la máquina y sus datos se conservan.
  Conviene quitarla antes.
- **Privilegios y red**: Podman sin root, red en modo usuario, sin capacidades
  adicionales. El visor web (`127.0.0.1:18006`) y RDP (`127.0.0.1:13389`) solo
  escuchan en el equipo local; el visor pide contraseña.
- **Datos**: volumen `swayshell-windows-data`, sin carpetas compartidas. La
  contraseña se guarda como secreto de Podman, no en el archivo de estado
  (`windows-vm.json`, en el directorio de estado de swayshell).
- **Imagen**: `dockurr/windows` de terceros, fijada por digest. El digest fija
  el contenido, no garantiza que sea de confianza.

### Aplicaciones predeterminadas

En **Sistema → Predeterminadas** puedes elegir el navegador, el gestor de
archivos, el terminal, el editor de texto, el visor de imágenes y el reproductor
de vídeo. Cada fila muestra el icono fijo de su función. El submenú marca la
aplicación predeterminada entre las opciones compatibles. Para Imágenes, Vídeo,
Editor y Archivos se comprueban las categorías y los tipos MIME de las
aplicaciones instaladas y se excluyen los navegadores. Imágenes requiere un
visor gráfico compatible con PNG o JPEG. El menú ofrece instalar Mousepad, imv o
mpv si faltan y registra los tipos compatibles con `xdg-mime`. Mousepad es un
editor GTK ligero, imv abre imágenes en Wayland y mpv reproduce vídeo. El
instalador los ofrece como paquetes opcionales y conserva las asociaciones
existentes cuando corresponden a una aplicación compatible con la función.

### Instalar → Desarrollo

Cada elemento de **Desarrollo**, de **Creación y streaming**, de
**Navegadores** y de **Ciberseguridad** lleva su propio icono.

**mise** es una dependencia. Si falta, `scripts/install.sh` ofrece instalarla en
una terminal flotante cuando se ejecuta de forma interactiva (sin `--yes` ni
ventana) en una sesión de Sway. En los demás casos, o si la rechazaste,
instálala desde **Instalar → Desarrollo → mise**. swayshell no la busca ni la
propone al arrancar.

En Arch, el gestor instala el paquete firmado del repositorio Extra. [Paquete
oficial de Arch](https://archlinux.org/packages/extra/x86_64/mise/). En Fedora
43 o posterior, la ventana de progreso pide confirmación para habilitar el COPR del
mantenedor y para instalar su paquete. El menú excluye ese COPR de las
operaciones de actualización del sistema y de Mesa. El proyecto también publica
`mise.run` para instalaciones manuales. [Guía de instalación de
mise](https://mise.jdx.dev/installing-mise.html#dnf).

Debajo de mise hay una fila por herramienta:

| Fila | Paquetes Fedora | Paquetes Arch |
| --- | --- | --- |
| Git | `git` | `git` |
| Herramientas de compilación | `gcc`, `make` | `gcc`, `make` |
| Python 3 y pip | `python3`, `python3-pip` | `python`, `python-pip` |
| Node.js | `nodejs` | `nodejs` |
| Neovim | `neovim` | `neovim` |
| ripgrep | `ripgrep` | `ripgrep` |
| jq | `jq` | `jq` |
| GitHub CLI | `gh` | `github-cli` |

Podman no tiene fila propia: el menú ya lo instala con los componentes que lo
necesitan.

### Instalar → Creación y streaming

| Fila | Paquete Fedora | Paquete Arch |
| --- | --- | --- |
| OBS Studio | `obs-studio` | `obs-studio` |
| Kdenlive | `kdenlive` | `kdenlive` |
| Audacity | `audacity` | `audacity` |
| GIMP | `gimp` | `gimp` |
| Inkscape | `inkscape` | `inkscape` |
| Krita | `krita` | `krita` |
| Blender | `blender` | `blender` |
| HandBrake | Flatpak `fr.handbrake.ghb` de Flathub | `handbrake` |
| FFmpeg | `ffmpeg-free` | `ffmpeg` |

Con la aplicación ya instalada, la fila la abre.

### Instalar → Navegadores

| Fila | Fedora | Arch |
| --- | --- | --- |
| Firefox | `firefox` | `firefox` |
| Chromium | `chromium` | `chromium` |
| Brave | Flathub `com.brave.Browser` | Flathub |
| LibreWolf | Flathub `io.gitlab.librewolf-community` | `librewolf` |
| Zen Browser | Flathub `app.zen_browser.zen` | Flathub |
| Google Chrome | Flathub `com.google.Chrome` (sin verificar) | Flathub (sin verificar) |
| Vivaldi | Flathub `com.vivaldi.Vivaldi` (sin verificar) | `vivaldi` |
| Microsoft Edge | Flathub `com.microsoft.Edge` (sin verificar, solo x86_64) | Flathub (sin verificar, solo x86_64) |

«Sin verificar» significa que Flathub no confirma que el paquete lo publique el
fabricante del navegador: la ventana lo avisa antes de pedir confirmación.
Edge no aparece en otras arquitecturas. Con el navegador ya instalado, la fila
lo abre.

### Instalar → Ciberseguridad

> Usa estas herramientas solo en redes y equipos propios o con autorización
> expresa. Usarlas contra los de otros sin permiso puede ser delito.

| Fila | Paquete Fedora | Paquete Arch |
| --- | --- | --- |
| Nmap | `nmap` | `nmap` |
| Wireshark | `wireshark` | `wireshark-qt` |
| Hydra | `hydra` | `hydra` |
| Medusa | `medusa` | `medusa` |
| John the Ripper | `john` | `john` |
| arp-scan | `arp-scan` | `arp-scan` |

swayshell no instala ninguna por sí mismo ni ejecuta análisis: solo ofrece
instalar y quitar la que elijas, y la ventana repite el aviso antes de pedir
confirmación. Tampoco cambia grupos ni permisos: capturar tráfico o enviar
paquetes en bruto puede exigir privilegios que configuras tú. Con Wireshark ya
instalado, la fila lo abre; las demás son herramientas de terminal.

### Instalar y quitar herramientas

Cada fila abre la ventana de progreso, muestra el origen y el comando y pide
confirmación. La contraseña se pide en el diálogo de Polkit; swayshell no la
lee. Si la ventana no puede arrancar, se usa un terminal flotante, donde la pide
`sudo`.
Se usan los repositorios oficiales; las excepciones llegan desde Flathub:
HandBrake en Fedora, que no lo distribuye, y los navegadores sin paquete en la
tabla de **Instalar → Navegadores**.

swayshell anota lo que instala en `installed-tools.json`, en su directorio de
estado. **Eliminar → Desarrollo**, **Eliminar → Creación y streaming**,
**Eliminar → Navegadores** y **Eliminar → Ciberseguridad** ofrecen solo eso: lo
que ya estaba instalado no aparece y, si el registro falta o está dañado, no se quita nada. Las
dependencias sin uso se retiran solo si llegaron con esa instalación. Si otro
paquete depende de la herramienta, no se quita.

### Instalar → AI

Las entradas disponibles abren la ventana de progreso y preguntan «¿Instalar …?»
con «Sí» y «No»; la ventana muestra el resultado. Si no puede arrancar, se usa
un terminal flotante, que pregunta con `[S/n]`: Intro, `s`, `si`, `sí`, `y` y
`yes` confirman, cualquier otra respuesta o el fin de la entrada cancelan y, al
completar o fallar, espera a que pulses Intro para cerrar.

Cada herramienta usa el método oficial de su fabricante, aprobado de forma
expresa (regla 1 de `AGENTS.md`). Nada se descarga ni se ejecuta al arrancar ni
sin una acción tuya. Antigravity, Claude, Grok y Hermes descargan su instalador
por HTTPS a un archivo temporal privado, muestran su ruta, su SHA-256 y el
comando, y preguntan antes de ejecutarlo; el archivo se elimina al terminar. Con
npm, la ventana muestra el comando completo y pregunta antes de ejecutarlo.

- Antigravity, Claude y Grok ejecutan sus instaladores oficiales con `bash` como
  tu usuario: `https://antigravity.google/cli/install.sh`,
  `https://claude.ai/install.sh` y `https://x.ai/cli/install.sh`. [Claude
  Code](https://code.claude.com/docs/en/overview) · [Grok
  Build](https://docs.grok.com/build/overview)
- Codex usa npm con el prefijo de usuario `~/.local`, incluye las dependencias
  opcionales de cada plataforma y omite los scripts de instalación con
  `--ignore-scripts` (paquete `@openai/codex`). [Codex
  CLI](https://openai.com/codex/)
- Hermes instala la aplicación con `bash` como tu usuario desde
  `https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh`,
  que sigue la rama `main`: su contenido puede cambiar entre instalaciones, así
  que revisa el SHA-256 y el archivo antes de confirmar. Al terminar, Detalles
  indica que puedes abrirla con `hermes desktop`. [Hermes
  Agent](https://github.com/NousResearch/hermes-agent/blob/main/scripts/install.sh)
- ChatGPT instala la vista previa oficial para Fedora 43 y 44. Con el adaptador
  DNF disponible, swayshell descarga el RPM de `x86_64` o `aarch64` desde
  `https://persistent.oaistatic.com/codex-app-prod/linux/rpm/latest/chatgpt.<arch>.rpm`
  a un directorio temporal privado. Muestra el SHA-256, los metadatos y el
  resultado de `rpm -K`, pide confirmación y solicita permisos con Polkit
  (`sudo` en el terminal). Si
  falta `rpm`, esa comprobación falla o el RPM no está firmado (la salida solo
  trae `digests OK`, sin `signatures OK`), no instala. Que pase no garantiza el
  origen: en un RPM firmado no se comprueba qué clave concreta lo firmó; revisa
  lo que se muestra antes de confirmar, también el comando que se
  ejecutará como root, que se imprime antes de pedir confirmación. La lista de
  repositorios oficiales se comprueba antes de descargar: si no se encuentra
  ningún repositorio oficial de Fedora, muestra un aviso y no descarga ni
  instala; si esos repositorios cambian entre la confirmación y la instalación,
  avisa de ese motivo y tampoco instala. Tras pedir la
  contraseña, el SHA-256 se comprueba de nuevo como root: un script mínimo de
  Python en línea (`sudo -- /usr/bin/python3 -I -c …` en el terminal; la
  ventana lo ejecuta con `pkexec` y abrevia el programa como «…») abre el archivo sin seguir un enlace en el propio archivo,
  rechaza lo que no sea un archivo regular o pase de 512 MiB, lo copia en flujo
  (calculando la huella a la vez, sin leerlo entero en memoria) a un directorio
  nuevo de `/var/tmp` propiedad de root (ignora `TMPDIR`) y solo si la huella
  coincide con la mostrada lo instala `dnf5 --no-plugins`, limitado a los
  repositorios oficiales de Fedora (`--repo=…`), con `--exclude=kernel,kernel-*`,
  `--setopt=localpkg_gpgcheck=True` y `--` antes de la ruta de la copia, con un
  entorno limpio, de modo que `dnf5` también vuelva a comprobar la firma de esa
  copia. Como lo
  que corre como root es ahora Python además de `dnf5`, una regla de `sudoers`
  que solo permita `dnf5` ya no vale. Si el archivo cambió, no instala. La
  descarga se elimina al terminar. La opción aparece en sistemas y
  arquitecturas compatibles. [ChatGPT para
  Linux](https://learn.chatgpt.com/docs/linux/linux-app)
- OpenCode usa npm con el prefijo de usuario `~/.local` (`opencode-ai`), incluye
  las dependencias opcionales de cada plataforma y omite los scripts de
  instalación con `--ignore-scripts`. [OpenCode](https://opencode.ai/)
- Pi usa npm con el prefijo de usuario `~/.local`
  (`@earendil-works/pi-coding-agent`), incluye las dependencias opcionales de
  cada plataforma y omite los scripts de instalación con `--ignore-scripts`.
  [Pi](https://pi.dev/)

Si el comando de una entrada está en el `PATH` o en `~/.local/bin`, el menú
indica **Instalado**. El grupo usa `menu-ai.svg` (destellos) y cada entrada muestra el
icono oficial de la aplicación instalada o, si falta, el icono empaquetado en
`shell/icons/web/<id>.svg|png` (ver «Iconos empaquetados»). Si tampoco hay
icono empaquetado, se muestra el glifo de reserva: el menú, la ventana de
paquetes y el mantenimiento no hacen ninguna petición de red para obtener iconos.

### Iconos empaquetados

Los iconos de las entradas web (IA, Mensajería, Gaming, etc.) se guardan en el
repositorio, en `shell/icons/web/<id>.svg` o `<id>.png`, y swayshell los usa
siempre desde local, sin red ni caché. Se prefiere SVG; un PNG debe medir al
menos 64 px por lado (se recomienda 128 px o más, máximo 512 px). Los favicons
de 16 o 32 px se rechazan: no se empaquetan ni se cargan. Para (re)generarlos
con la mejor resolución disponible, ejecuta `python3 scripts/bundle-icons.py
[id…]` con red; el script usa el `curl` del sistema, conserva el icono de mayor
resolución y no sobrescribe uno bueno con uno peor. Los tomados de paquetes de
Fedora y `chromium.png` solo se reemplazan si se nombran, también con
`--force`; al hacerlo hay que actualizar `shell/icons/CREDITS`. Descarta los SVG que no
cumplen la lista blanca descrita abajo: esas marcas hay que adaptarlas a mano.
Las pruebas fallan si algún icono empaquetado es un PNG menor de 64 px o un SVG
que no la cumple.

Las filas del menú que no representan una aplicación concreta (`menu-*.svg` y
`toolchain.svg`) usan dibujos propios de swayshell, no oficiales y bajo la
licencia del repositorio. Las entradas que aún no tienen icono figuran en
`shell/icons/web/PENDIENTES.tsv` con su destino, su URL oficial y el motivo por
el que aún no lo tienen. Sin indicar ids, el script las salta; para descargar una hay que
nombrarla, comprobar la marca y su licencia, acreditarla en
`shell/icons/CREDITS` y quitar su línea de la lista.

Los iconos de aplicaciones conocidas del sistema (Archivos, Mousepad, mpv, foot,
imv, btop, Chromium y los genéricos del tema) están en `shell/icons/system/`,
con créditos y licencias en `shell/icons/CREDITS` y `shell/icons/licenses/`.
`shell/core/SystemIcons.js` asigna cada id o nombre de icono a su archivo, y el
singleton `PackagedIcons` resuelve el icono en este orden: primero el
empaquetado; después, en el orden de la lista, las fuentes `file:///` y los
nombres del tema del sistema; y al final el genérico empaquetado
(`application-x-executable`). En el lanzador de Aplicaciones el tema va primero,
porque son apps del usuario. En `shell/icons/system` no hay icono de fastfetch ni
de Firefox (usan el tema del sistema; la ventana Instalar sí tiene el de Firefox
en `shell/icons/web`), ni de los glifos de la fuente de `Icons.qml`. Las pruebas
`tests/unit/test_packaged_icons.py` y `tests/unit/packaged_icons.test.js` fallan
si falta un archivo, si un icono no está acreditado o si el resolver usa red o
caché.

### Favicon del lanzador web y validación de iconos

Las entradas de aplicaciones y servicios del menú usan el icono local
(`.desktop`, tema de iconos o caché local de Flatpak) o el empaquetado; swayshell
no descarga iconos de internet por su cuenta, ni al arrancar ni al abrir un
menú o la ventana de paquetes. Los accesos web del catálogo (WhatsApp, Corsair
Hub, Xbox Cloud Gaming y GeForce NOW) copian al lanzador su icono empaquetado de
`shell/icons/web` y no hacen ninguna petición de red, ni siquiera si ese icono
falta (entonces el lanzador usa un icono genérico del tema). La única descarga
es la que pide la persona al crear su propio lanzador web (**Web apps**) con la
URL que escribe: entonces swayshell usa el `curl` del sistema y consulta los
enlaces de icono y el manifiesto de esa página por HTTPS y en el mismo origen.
El límite es de 2 MiB para la página, 512 KiB para el manifiesto y 256 KiB por
imagen PNG, ICO o SVG; lo que pasa de su límite se descarta entero (con la
página, también los iconos que declara). Si creas otra vez, con la misma URL, un
acceso propio que quedó sin icono, se repite esta descarga: si llega un icono,
el acceso se sustituye; si no, se avisa y se deja como estaba. Los PNG admiten
hasta 512 × 512 píxeles. Un ICO admite hasta 32 imágenes y
524 288 píxeles entre todas sus entradas, contando cada vez las que repiten la
misma imagen. Un PNG o un ICO cortado o dañado se rechaza, y también,
estrictamente según la especificación aunque Qt tolere algunos de estos casos,
un PNG con un nombre de bloque no válido, con un bloque obligatorio desconocido
o una segunda cabecera, con una paleta vacía, de más de 256 colores o con más
colores de los que permite su profundidad de bits, con índices fuera de la
paleta, con filas de imagen sobrantes, o con la paleta o los datos repetidos,
partidos o fuera de orden. Tampoco es un icono un PNG RGB de 16 bits con
transparencia (`tRNS`) utilizable, porque Qt 6.12 lo dibuja corrupto. Para saber
el tono de un PNG de 16 bits, el color y el alfa se redondean a 8 bits como los
reduce Qt: un alfa de 128 o menos no se ve.

Cada petición de `curl` de esa descarga (la página, el manifiesto y cada imagen) conecta solo a las
direcciones que se acaban de comprobar como públicas: el nombre se resuelve una vez, se rechaza si
alguna dirección es local, privada, de enlace local, reservada o de multidifusión, y se pasa esa lista
a `curl` con `--resolve nombre:puerto:dirección,…` (las IPv6 entre corchetes), de modo que `curl` no
vuelve a resolverlo y un DNS que cambie de respuesta (DNS rebinding) no lo desvía a la red local. El
nombre se escribe en minúsculas y sin el punto final, tal como lo busca `curl`; las reglas de URL solo
admiten ASCII (un dominio internacional va en `xn--`), y un nombre cuyo último tramo es un número
(otra notación de una dirección) no se descarga. Las peticiones llevan `--noproxy '*'`: un proxy del
entorno (`https_proxy`, `ALL_PROXY`) resolvería el nombre por su cuenta, así que con proxy obligatorio
el lanzador usa el icono genérico. `scripts/bundle-icons.py`, herramienta manual de desarrollo, no usa
este anclaje. Lo comprueban `test_launcher_requests_connect_only_to_the_addresses_checked_as_public`
y, con un `curl` real contra un servidor local, `test_real_curl_connects_to_the_checked_address_whatever_the_form_of_the_name`.

La única salvedad es un servidor de tu red local que escribes tú: una IP privada (`10.0.0.0/8`,
`172.16.0.0/12`, `192.168.0.0/16` o `fc00::/7`), o un nombre `.local` o `.lan` cuyas direcciones son
todas de esas redes (las IPv6 de enlace local se descartan). Solo para ese nombre y ese puerto `curl`
admite cualquier certificado (`--insecure`: autofirmado o de otro nombre, como el de muchos NAS), así que
alguien dentro de tu red podría suplantarlo y darte otro icono; lo recibido se valida igual y no se
ejecuta. La página sigue como mucho cinco redirecciones dentro del mismo origen (conserva la consulta que
indique el servidor) y sus enlaces se resuelven contra la dirección final. No se envían cookies ni
credenciales. El propio equipo (`localhost`, `127.0.0.1`), las direcciones de enlace local y los nombres
sin esos sufijos no entran en la salvedad. Lo comprueba, con `curl` real y un certificado autofirmado,
`test_a_local_server_with_a_self_signed_certificate_gives_its_icon_to_the_web_app`.

Los SVG, también los empaquetados, se validan con una lista blanca: lo que no
figura en ella se rechaza. Además deben ser XML bien formado para un lector con
espacios de nombres: todo prefijo declarado (`xlink:href` exige `xmlns:xlink`) y
nada antes de la declaración XML, salvo una marca de orden de bytes.

- **Elementos:** `svg`, `g`, `path`, `rect`, `circle`, `ellipse`, `line`,
  `polyline`, `polygon`, `defs`, `linearGradient`, `radialGradient`, `stop`,
  `clipPath`, `title` y `desc`. Ya no se aceptan los SVG con filtros, máscaras,
  patrones o `<use>`, ni con `<style>`, `<image>`, `<text>`, `<switch>`,
  `<foreignObject>`, animaciones, scripts o metadatos de editor.
- **Atributos:** solo los de geometría y presentación. `class`, los manejadores
  de eventos y `xml:space` quedan fuera. `style` admite propiedades simples de
  color, opacidad, relleno y trazo, nunca `url()`. No se admiten trazos
  discontinuos. En `style` ningún valor acaba en espacio y la única declaración
  vacía posible es la que sigue al último `;`: un pintor podría descartar esas
  declaraciones y usar el valor heredado.
- **Referencias:** `fill` y `stroke` pueden apuntar a un degradado del propio
  documento (`url(#id)`) y un degradado puede tomar las paradas de otro
  (`href`), sin cadenas ni ciclos. `clip-path` apunta a un `clipPath`, nunca
  desde dentro de otro. No se admiten `DOCTYPE` ni instrucciones de
  procesamiento.
- **Límites:** 1000 elementos, 32 niveles, 128 paradas de degradado, 8000
  números y 8000 órdenes de trazado entre todos los `d` y `points`, 64 usos de
  recortes, 4 elementos recortados uno dentro de otro, 100 000 como valor de
  geometría y una ampliación de 64 al combinar las transformaciones anidadas.
  Las unidades se convierten a píxeles antes de comparar. Cada número de `d` y
  `points` mide además como mucho 128 veces el lado mayor de la vista. Cada uso
  de un recorte cuenta los elementos, números y órdenes de su `clipPath`, y
  todos los usos suman como mucho 8000. Estos límites no acotan el tiempo de
  pintado de todo pintor: `scripts/bundle-icons.py` da 30 s a cada conversión y
  rechaza el icono que no termina. Ningún número lleva más de 32 cifras
  seguidas: un pintor podría partirlo en dos y leer otros valores. Los números
  de cada transformación y del `viewBox` van separados por espacios o por una
  sola coma, sin coma inicial, final ni doble, y entre dos transformaciones cabe
  como mucho una coma, ninguna antes de la primera ni después de la última: un
  pintor podría ignorar la lista entera. Todo punto va seguido de cifras y todo
  exponente tiene una o dos: un pintor podría descartar `1.` o `0e999` y usar el
  valor heredado. Por el mismo motivo, el grosor de un trazo no es negativo y la
  raíz no admite `transform`.
- **Tamaño del documento:** los lados del `viewBox` y los de `width` y `height`
  miden entre 1 y 4096. Sin `viewBox`, `width` y `height` son obligatorios y
  solo se escriben sin unidad o en `px`: se rechazan los porcentajes y las
  unidades físicas, que el pintor puede contar como muchas menos unidades y
  agrandar así los trazos. `preserveAspectRatio` solo admite las alineaciones de
  `xMinYMin` a `xMaxYMax`, con `meet` u omitido; `slice` y `none` se rechazan
  porque recortan o estiran la vista.
- **Trazos:** donde se pinta un trazo, su grosor (1 si no se indica),
  multiplicado por la ampliación acumulada (medida sobre las transformaciones
  con la separación descrita en «Límites»), no supera un cuarto del lado mayor
  del `viewBox` (o de `width` y `height` si no lo hay); cada punto de un
  porcentaje cuenta como una centésima de ese lado y nunca menos de una unidad.
  `stroke-miterlimit` va de 0 a 10. Si un elemento declara el trazo varias veces
  (atributo y `style`), basta con que una declaración lo pinte, y `inherit`
  cuenta como lo heredado.

El icono (el favicon descargado, o el empaquetado en un acceso del catálogo) se
guarda junto al lanzador, en el directorio de aplicaciones del usuario. Si falla
la descarga o el icono no se acepta, el lanzador usa un icono genérico del
tema. Un acceso propio (con una URL que no es del catálogo) que quedó así se
puede crear otra vez con la misma URL: si ahora llega un icono válido, sustituye
al anterior; si no, se avisa y se deja como estaba. Al eliminar un acceso web se
borra también ese icono.

**Corsair Hub**: solo al ejecutar `scripts/bundle-icons.py` (herramienta manual
de desarrollo, con red) se da prioridad al icono a color del manifiesto de su
propia página, se elige el mayor icono con propósito `any` que respete los
límites y no se usa el `/favicon.ico` del dominio. Ni el menú ni la creación
del lanzador lo consultan: usan el icono ya empaquetado.

Los iconos empaquetados monocromos y los glifos, incluido **Actualizar →
Herramientas**, usan el color de texto del tema. Los iconos a color conservan su
paleta original. Una prueba (`test_menu_and_maintenance_never_request_icons_over_the_network`)
comprueba que `webicons.py` y `maintenance.py` ya no tienen las funciones de la caché de
favicons ni el subcomando `web-icons`, y que `Panel.qml` y la ventana de paquetes no mencionan
`web-icons`, `curl` ni los ejecutores de iconos. Además lo comprueba por ejecución: `web-icons` ya no es un subcomando (`main` devuelve 2) y no
lanza el `curl` falso, y `probe` (las capacidades que consulta el menú), con `subprocess.run`
parcheado para que falle, no le pide ni el `curl` real ni el falso, y el falso no registra llamadas. Otra prueba
(`test_installing_a_catalog_web_app_uses_its_packaged_icon_and_never_runs_curl`) instala
WhatsApp, Corsair Hub, Xbox Cloud Gaming y GeForce NOW, con el icono empaquetado y sin él, con
`subprocess.run` parcheado para que falle si algo lanza un programa, y exige el icono empaquetado
junto al lanzador (o el genérico si falta). El lanzador con la URL que escribe la persona sí
descarga su favicon, como comprueba
`test_only_a_web_app_with_the_url_of_the_person_downloads_its_favicon`.

## Explorador de archivos

Thunar es el explorador por defecto. En Fedora, **Inicio → Predeterminadas →
Archivos** ofrece también Nautilus y su botón **Instalar**, que confirma antes la
transacción de `dnf5`: `nautilus`, `gvfs`, `gvfs-smb` (carpetas de red),
`nautilus-python` (menú **Abrir terminal aquí**), `papirus-icon-theme` y
`xdg-utils`, según lo que falte. Instalarlo no quita Thunar.

- **Este equipo** y **Super+E** abren el elegido. Nautilus solo se usa si lo
  elegiste (o si falta Thunar); si el elegido no está instalado, se abre el otro.
- Discos y carpetas de red se montan con GVfs en ambos.
- El modo claro u oscuro, el tamaño de texto, el color de las carpetas y la
  paleta del tema llegan a Nautilus: swayshell define además los colores con
  nombre de libadwaita en `gtk-4.0/gtk.css`.
- **Abrir terminal aquí** abre Foot en la carpeta. swayshell enlaza la extensión
  en `${XDG_DATA_HOME:-$HOME/.local/share}/nautilus-python/extensions/`, sin
  reemplazar un archivo tuyo con el mismo nombre, y la desinstalación retira el
  enlace. Si Nautilus ya estaba abierto, ciérralo con `nautilus -q`.
- **Mostrar en carpeta**, desde otra aplicación, lo atiende el servicio
  `org.freedesktop.FileManager1` de la sesión D-Bus; no sigue esta elección.

## Apariencia de Thunar

Estos ajustes propios de Thunar se aplican al abrirlo desde **Este equipo**.

El instalador incluye los iconos Papirus y `tumbler` (miniaturas) con las
dependencias base, y ofrece Thunar y GVfs como grupo opcional. **Instalar
Thunar** desde el menú añade también los iconos y las miniaturas si faltan. El
paquete oficial se llama `Thunar` en Fedora. [Paquete
Thunar](https://packages.fedoraproject.org/pkgs/Thunar/Thunar/) La vista
predeterminada es de iconos y el panel lateral de accesos directos incluye los
dispositivos detectados. La barra de menú se oculta y la barra de herramientas
conserva la navegación, la ubicación y la búsqueda. La barra de ruta y el
buscador son compactos, la selección del panel lateral tiene bordes redondeados
y la barra de estado usa texto atenuado. [Preferencias de
Thunar](https://github.com/xfce-mirror/thunar/blob/thunar-4.20.0/thunar/thunar-preferences.c)

La paleta se actualiza al cambiar el tema. swayshell gestiona un bloque en
`gtk-3.0/gtk.css` y `gtk-4.0/gtk.css` bajo `${XDG_CONFIG_HOME:-$HOME/.config}`.
Los iconos siguen el modo: si están instalados, los `settings.ini` de GTK
seleccionan Papirus-Dark en oscuro y Papirus en claro. Las carpetas usan el
color de acento o el fijado en **Color de carpetas** (`bar.folderColor`):
swayshell repinta las carpetas azules de Papirus en un tema de usuario que
hereda del original. Cuando `gsettings` está disponible,
swayshell aplica también el tema de iconos y la preferencia clara u oscura de la
sesión. Si `gtk-3.0` es un enlace simbólico, los ajustes se aplican mediante GTK
4 y `gsettings`. [Papirus
Folders](https://github.com/PapirusDevelopmentTeam/papirus-folders)

La primera modificación de cada archivo preexistente conserva una copia
`.swayshell.bak`. Las aplicaciones GTK que almacenan sus estilos al iniciar
pueden necesitar que las vuelvas a abrir.

## Gaming

Los juegos están solo en **Instalar → Gaming**. Lo ya instalado sigue en la
lista, atenuado y marcado como instalado: pulsarlo no hace nada. El resto se ve
normal y al pulsarlo se instala. Quitarlos sigue en **Eliminar → Gaming**.

El orden es: Steam, Epic Games (Heroic), Lutris, Battle.net, Roblox, los juegos
en la nube (Xbox y GeForce NOW) y, al final, los complementos (Proton-GE y
Corsair Hub). Cada entrada lleva debajo una descripción corta de qué es.

- **Steam** requiere Flatpak. Instala para tu usuario desde el archivo
  `.flatpakref` de [Flathub](https://flathub.org/apps/com.valvesoftware.Steam),
  sin requerir que el remoto esté configurado de antemano.
- **Epic Games (Heroic)** abre la ventana Flatpak para instalar Heroic Games
  Launcher (`com.heroicgameslauncher.hgl`). Epic Games carece de cliente para
  Linux y Heroic permite acceder a su catálogo. La ventana usa el icono local de
  Flatpak o el icono empaquetado. Añadir Flathub e
  instalar Heroic requieren confirmación en la ventana de progreso.
- **Lutris** se instala desde los repositorios estables verificados del gestor.
- **Battle.net (Lutris)** ejecuta `lutris lutris:battlenet` sin `sudo` tras
  confirmar en la ventana de progreso para usar el script oficial de `lutris.net`
  con el instalador oficial de Blizzard. Si falta Lutris, la entrada permanece
  visible atenuada e indica cómo instalarlo. El menú solo sabe que Battle.net
  está instalado si hay un acceso directo (Lutris no siempre lo crea y su nombre
  puede variar); entonces aparece en **Todas las aplicaciones** como cualquier
  otra y su fila de **Gaming** queda atenuada.
- **Roblox (Sober)** instala `org.vinegarhq.Sober` desde Flathub. Sober es un
  cliente no oficial de terceros para Roblox en Linux. La entrada usa el icono
  de la aplicación instalada, de la caché local de Flathub o el icono empaquetado.
  La ventana de progreso muestra el aviso y el
  comando de instalación antes de pedir confirmación. Si falta Flathub,
  configúralo desde **Instalar**.
- **Xbox Cloud Gaming** y **NVIDIA GeForce NOW** crean accesos de Chromium a
  [Xbox Cloud Gaming](https://www.xbox.com/play) y [GeForce
  NOW](https://play.geforcenow.com). La ventana de progreso muestra el comando y
  pide confirmación antes de crear el acceso local. La descripción de cada
  entrada avisa de que puede fallar. Chromium usa sus cabeceras y su agente de
  usuario habituales.
- **Proton-GE (Steam)** está en **Instalar → Gaming** y en **Instalar →
  Compatibilidad**. La ventana de progreso ofrece instalar Steam y preparar
  Flathub si hacen falta. El complemento se instala en el mismo ámbito de Flatpak
  que Steam. La pregunta identifica la compilación comunitaria; en el terminal
  hay además una confirmación aparte. Una vez instalado, sus dos filas quedan atenuadas e
  inertes con **Instalada**, también en la búsqueda (igual que **Battle.net**
  cuando tiene su acceso directo); se actualiza desde **Actualizar** y se quita
  en **Eliminar → Compatibilidad**.
- **Corsair Hub** abre [Corsair Web
  Hub](https://help.corsair.com/hc/en-us/articles/41336737122961-Corsair-Web-Hub)
  en Chromium o un navegador compatible. Solo funciona con los modelos recientes
  de la lista de Corsair. En Linux, la ventana de progreso muestra la regla udev antes de
  pedir confirmación y autorización mediante `pkexec`. La regla limita el acceso
  WebHID a la sesión local activa para dispositivos HID de Corsair (`1b1c`,
  `TAG+="uaccess"`). Al añadir el acceso, recarga las reglas y reevalúa los
  dispositivos Corsair conectados.
- **Iconos en Gaming**: los iconos de los juegos siguen la resolución descrita
  en [Favicon del lanzador web y validación de iconos](#favicon-del-lanzador-web-y-validación-de-iconos).
- **Instalar → Compatibilidad → Abrir .exe o .msi** abre un selector de
  archivos y sigue en la ventana de progreso. Si faltan `umu-launcher` o las
  herramientas de miniaturas, la ventana muestra el comando de instalación y pide
  confirmación. Revisa el comando y confirma para ejecutar el archivo elegido con
  `umu-run` y GE-Proton. Si `umu-launcher` se instala desde su RPM, el SHA-256 se comprueba
  de nuevo como root antes de instalar: un script mínimo de Python en línea
  (`sudo -- /usr/bin/python3 -I -c …` en el terminal; la ventana lo ejecuta con
  `pkexec`) abre el archivo sin seguir un enlace en el propio archivo, rechaza lo que no
  sea un archivo regular (una tubería FIFO, un dispositivo) o pase de 10 MiB, lo
  copia en flujo a un directorio nuevo de `/var/tmp` propiedad de root (ignora
  `TMPDIR`) calculando la huella a la vez y solo entonces, si coincide, lo abre
  `dnf5`, con un entorno limpio (`PATH` fijo, y solo `LANG`, `LANGUAGE`, `LC_*`
  y `TERM`). Si no coincide, no se instala. Un error de disco sale con un
  mensaje. Una vez que `dnf5` instala, ni el script ni el menú lo matan: esperan
  a que termine su transacción (Ctrl-C y el corte de terminal también llegan a
  `dnf5` directamente, y lo que haga entonces depende de `dnf5` y de `rpm`). En
  el terminal, con Ctrl-C tampoco se mata a `sudo`, sino que espera a que el comando
  termine y avisa de la interrupción, sin traza. Lo que corre como root es ahora
  Python además de `dnf5`: una regla de `sudoers` que solo permita `dnf5` ya no
  vale.
- **Sistema → Predeterminadas → Abrir .exe y .msi con Proton por defecto**
  permite cambiar explícitamente las asociaciones. La instalación y el
  actualizador registran automáticamente el manejador en las aplicaciones del
  usuario y lo asignan solo a tipos sin otra aplicación predeterminada. No
  modifican archivos de paquetes. El diálogo de aplicaciones recomendadas puede
  mostrarlo gracias a su declaración MIME y al refresco de la base de
  aplicaciones. **Quitar la asociación de .exe y .msi con Proton** retira el
  registro y deja disponibles los manejadores anteriores. La elección se guarda
  en `$XDG_CONFIG_HOME/swayshell/exe-handler-opt-out` (por defecto,
  `~/.config/swayshell/exe-handler-opt-out`): las instalaciones y
  actualizaciones posteriores la respetan hasta que se active explícitamente la
  asociación. El manejador está disponible para archivos compatibles, pero no
  aparece como entrada independiente en el menú de aplicaciones. Instala su
  archivo `.desktop`, que abre los archivos con `exe_handler.py`, del
  repositorio, y un tipo propio, `application/x-swayshell-exe`
  (`$XDG_DATA_HOME/mime/packages/swayshell-run-exe.xml`), para los `*.exe`, los
  programas reconocidos por su cabecera y los archivos sin tipo conocido por su
  nombre que empiezan por `MZ` y tienen un byte nulo en sus primeros bytes: así un
  `.exe` con permiso de ejecución, como los de un disco NTFS, se abre con la
  aplicación asociada en lugar de ejecutarse directamente. La cabecera reconocida
  es PE (sin marca de DLL, de interfaz gráfica o de consola) o NE (sin marca de
  biblioteca) en un múltiplo de 4 entre los bytes 64 y 1024; las DLL y los
  controladores con la cabecera en esos sitios conservan el tipo del sistema
  (fuera de ellos, si su nombre no da un tipo, pueden recibir el propio). La regla
  del byte nulo no distingue para qué sistema es el archivo: un programa que Linux
  puede ejecutar, como un APE/Cosmopolitan sin extensión, recibe también el tipo
  propio y deja de ejecutarse con doble clic; si la aplicación asociada es Proton,
  solo sale un aviso de error. El tipo se añade aunque otra aplicación sea la predeterminada para
  los tipos de `.exe` del sistema, cuya asociación no cambia; al instalar o
  actualizar, si no se había elegido ninguna aplicación para el tipo nuevo, este
  hereda la de `application/vnd.microsoft.portable-executable`, el tipo del
  sistema de un `.exe` normal, cuando es otra distinta de Proton. En los demás
  casos queda Proton: las aplicaciones de los otros tipos de `.exe` no se
  heredan. Quitar la asociación borra también el tipo. Las versiones anteriores copiaban además `run-exe.sh` como
  `swayshell-run-exe.sh`: desde v0.1.0-beta.1 hasta v0.1.26, siempre en
  `~/.local/share/swayshell/`, desde donde lo ejecutaba el `.desktop`; desde
  v0.1.27, en `$XDG_DATA_HOME/swayshell/`, ya sin usarlo. La copia propia se
  borra de ambas rutas como último paso al instalar, registrar o quitar la
  asociación; si la operación falla, no se borra nada antiguo y la limpieza
  queda para la siguiente que termine bien. La excepción es quitarla cuando el
  `.desktop` ya se ha borrado y falla la actualización de la base de
  aplicaciones: la operación termina con error, pero la copia se limpia
  igualmente. Con un `XDG_DATA_HOME` distinto de `~/.local/share`, se borra a la
  vez el `.desktop` antiguo propio que aún ejecutaba la copia y se actualiza la
  base de aplicaciones de su carpeta. Los archivos ajenos y los enlaces se
  conservan. También se conserva la copia de `~/.local/share` si ese `.desktop`
  antiguo es un enlace, o si es ajeno y aún la ejecuta. Si el borrado de los
  archivos antiguos o la actualización de su carpeta fallan, ese fallo no
  interrumpe la operación. Si la asociación está excluida, instalar o actualizar
  no borra nada: la limpieza se hace al volver a registrarla (el menú solo
  ofrece quitarla mientras sigue registrada).
- El doble clic en un `.exe` o `.msi` es la autorización para ejecutarlo: pasa
  directamente la ruta al lanzador, sin selector, pregunta ni terminal. Los
  errores se notifican como texto plano (el servidor de notificaciones del
  proyecto no interpreta marcado: un nombre como `Tom & Jerry` se muestra tal
  cual, sin entidades HTML; lo mismo vale para el resultado de la limpieza del
  menú; ambos sustituyen por `�` los caracteres no imprimibles y de formato de los
  nombres, como la inversión de sentido U+202E). Las
  barras invertidas se duplican a propósito, porque `notify-send` interpreta
  las secuencias con barra invertida (`\n`, `\\`): así el usuario las ve una
  sola vez. Se exige un archivo real con ruta absoluta y extensión
  admitida; se rechazan enlaces simbólicos en el archivo o sus directorios. El
  lanzamiento usa una unidad de usuario mediante `systemd-run`, fuera del
  servicio de la barra, sin alterar su protección `NoNewPrivileges`.
- El thumbnailer de usuario en `~/.local/share/thumbnailers` reutiliza
  `exe_thumbnail.py`, `wrestool`, `icotool` y su aislamiento para las miniaturas
  de `.exe` en Thunar. Deben estar habilitadas las miniaturas para esa ubicación
  en el gestor de archivos. Al abrir un `.exe`, se crea un acceso en las
  aplicaciones del usuario con su icono extraído y `StartupWMClass` basado en el
  nombre del ejecutable. El menú y la barra actualizan su catálogo para usarlo.
  Si la ventana publica otra clase, o hay varios ejecutables con el mismo
  nombre, no se puede identificar inequívocamente; sin icono extraíble se
  conserva el genérico. Los iconos se guardan en la caché del usuario y se
  regeneran si se borran. Se respetan `XDG_DATA_HOME` y `XDG_CACHE_HOME`.
- Con SELinux en modo estricto (por ejemplo, Fedora), `tumblerd` puede estar
  confinado y no llegar a generar las miniaturas. Para ese caso, al abrir un
  `.exe` se guardan también en la caché estándar `thumbnails/normal` y
  `thumbnails/large` (dentro de `XDG_CACHE_HOME`) desde el proceso del usuario,
  con la misma extracción aislada. `swayshellctl exe-icons [DIR]` hace lo mismo
  con los `.exe` de una carpeta (la actual si no se indica): recorre la carpeta
  y hasta dos niveles de subcarpetas, procesa hasta 500 archivos regulares y no
  sigue enlaces simbólicos. Recarga la carpeta en Thunar (F5) para verlas. Una
  miniatura vigente (con la misma URI y la misma fecha de modificación, aunque
  la haya escrito otro gestor como Nautilus) no se vuelve a generar ni se
  sobrescribe; si el programa cambia de contenido o de sitio, ábrelo o ejecuta
  de nuevo el comando. Un `.exe` sin icono extraíble se recuerda en
  `thumbnails/fail/swayshell-exe` y no se reintenta hasta que cambie. Límites de
  esta vía:
  - La fecha de modificación se escribe en segundos enteros (formato de GIO y
    Nautilus) cuando el archivo no tiene microsegundos; si los tiene, se escribe
    `segundos.microsegundos`, que solo respetan tumbler y Thunar (GIO la daría
    por no válida y la regeneraría por su cuenta). Al revés, una miniatura ajena
    con la fecha en segundos enteros para un archivo con microsegundos se da por
    vigente aquí y vale para GIO y Nautilus, pero tumbler/Thunar puede no
    reconocerla como válida.
  - Una miniatura vigente se respeta por tamaño: si solo existe la de `large`,
    no se toca y únicamente se genera la de `normal` que falte (y al revés).
  - Pendiente: si la `large` ajena está vigente y el icono extraído no tiene
    ningún tamaño de 128 px o menos, no se escribe nada en `normal` y la
    extracción se repite en cada apertura del `.exe` (solo coste de CPU/E-S, no
    afecta a la correctitud).
  - Pendiente: al abrir un `.exe` por primera vez se hacen dos extracciones
    aisladas seguidas (icono del acceso y caché de miniaturas); no se han
    unificado.
  - Solo se rellenan `normal` (hasta 128 px) y `large` (hasta 256 px), no
    `x-large` ni `xx-large`. Si el icono del programa solo tiene tamaños mayores
    de 128 px, se guarda únicamente en `large`.
  - Las rutas alcanzadas a través de un enlace simbólico no coinciden con la URI
    que navega el gestor de archivos, así que allí no se muestra la miniatura.
- Ambos accesos usan por defecto el prefijo `~/.local/share/umu/default`, el
  identificador `umu-default` y GE-Proton. Las variables `WINEPREFIX`, `GAMEID`
  y `PROTONPATH` permiten elegir valores distintos. Los últimos 30 registros
  privados están en `${XDG_CACHE_HOME:-$HOME/.cache}/swayshell-exe/` y
  `latest.log` apunta al más reciente.
- **Eliminar → Gaming** muestra los juegos, lanzadores y accesos web instalados
  que el menú puede quitar. Cuando hay más de una instalación, la ventana las
  quita todas con una sola pregunta y el terminal permite elegir el ámbito.
- **Eliminar → Compatibilidad** permite quitar el complemento Proton-GE, el
  registro local de miniaturas de `.exe` y el paquete `umu-launcher` cuando
  están instalados. Cada acción tiene su propia confirmación.

### Aplicaciones Android (Waydroid)

Solo en Fedora. **Instalar → Compatibilidad → Aplicaciones Android** instala
Waydroid desde los repositorios de Fedora y descarga Android, sin Play Store ni
sus servicios. **Aplicaciones Android con Play Store** es la opción aparte. Si
quedaban imágenes de la otra variante, se descargan las elegidas y se conservan
las aplicaciones y los datos.
La ventana de progreso enseña antes el origen, el tamaño aproximado y los
comandos, pregunta una sola vez y muestra el porcentaje de la descarga. Tras el
«Sí», la descarga no se puede cancelar desde la ventana; si se corta, vuelve a
pulsar la fila para repetirla.

- **Origen.** `ota.waydro.id` y los servidores de SourceForge, solo al pulsar
  Instalar o Actualizar. La red de Android queda en la zona de confianza del
  cortafuegos.
- **Límites.** Solo en equipos x86_64; en otra arquitectura lo dice y no empieza.
  Hacen falta binder en el núcleo, un procesador con SSSE3 y 6 GB
  libres en `/var/lib` siempre que haya que descargar, también al actualizar, al
  cambiar de variante o repetir una descarga cortada: sin ese espacio no se borra
  nada. Con solo una gráfica NVIDIA avisa y deja seguir. Si ya hay un
  `swayshell-apk.desktop` que no es de swayshell, lo dice y no empieza.
- **Aplicaciones.** Cada una sale en el menú y abre su propia ventana. El doble
  clic en un `.apk` la instala. Las que solo traen código ARM se rechazan: el
  procesador es x86 y no funcionarían.
- **Actualizar Android** aparece en Compatibilidad cuando ya está instalado.
  Cierra las aplicaciones Android abiertas. El actualizador interno de Android
  queda desactivado (`waydroid.updater.disabled`).
- **Eliminar → Compatibilidad → Quitar las aplicaciones Android** quita el
  paquete, las entradas del menú y la asociación de `.apk`. Pregunta aparte antes
  de borrar aplicaciones y datos; solo un «sí» explícito los borra.
