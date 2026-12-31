# Módulos externos: confianza explícita

Los externos son programas QML de confianza, ejecutados **dentro del proceso
del shell**, con la autoridad del usuario. Sus declaraciones no son un sandbox,
una lista de permisos impuesta ni una garantía de comportamiento. `network: false`
no impide abrir conexiones. El contrato visual se comprueba después de crear
el objeto y tampoco constituye una frontera de seguridad.

## Instalar y autorizar

Los módulos oficiales siguen en `shell/modules/`; los externos se instalan en
`${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/modules/<id>`. La lista de CLI y la
vista de ajustes los marcan como externos. Todos quedan desactivados inicialmente,
incluso si el manifiesto declara `defaultEnabled: true` o ya hay un ajuste que
solicita activarlos.

```sh
swayshellctl module install ./mi-modulo
swayshellctl module trust mi-modulo
swayshellctl enable mi-modulo
```

`module trust` muestra ID, origen, paquetes, red, otras capacidades declaradas,
el SHA-256 y el aviso de riesgo. Hay que escribir exactamente el ID para aceptar;
Intro cancela. Así no acepta entrada sin terminal. `install --enable` solicita
esta misma autorización después de copiar.

Con `--window` (`module trust ID --window` o
`module install ORIGEN --enable --window`) la pregunta sale en una ventana de Sí
o No, sin terminal ni teclear el ID. En la instalación sale antes de copiar: con
«Sí» el módulo se instala, se autoriza y se activa; con «No» no se instala nada.
Reemplazar un módulo ya instalado pide además su confirmación `[S/n]`, salvo con
`--yes`. `module trust` solo autoriza, no activa. La ventana empieza con el foco
en «No», «Sí» se activa al cabo de un segundo y Esc responde «No». Si no hay
sesión Wayland, la ventana no se puede abrir o pasan 120 segundos sin respuesta,
cuenta como «No». `install --window` exige `--enable`; sin él es un error de uso.
La ventana muestra el nombre del módulo y el aviso de riesgo; el ID, el origen, el
commit, el SHA-256, la red, las capacidades y los paquetes están tras el botón
«Detalles». Lo que ahí no cabe se ve con la barra de desplazamiento o con Re Pág y
Av Pág; un origen de más de 1024 caracteres sale cortado y dice antes cuántos faltan.

`--yes` acepta instalar o actualizar, pero no autoriza ejecutar QML. La excepción
son los módulos clonados exactamente del repositorio oficial
(`https://github.com/gsus67/swayshell-modulos`): `install --enable` los autoriza y
activa sin pregunta de autorización. La activación desde CLI o ajustes se rechaza
si falta la autorización. No se ejecuta QML al validar, instalar ni autorizar.

El esquema 1 rechaza claves y tipos desconocidos. Además de `network` y
`packages`, admite `permissions`, una lista opcional sin duplicados con valores
`files`, `process`, `network`, `credentials`, `auth`, `firewall`, `admin`.
Son información para decidir si confiar, no restricciones efectivas.
Declarar credenciales, autenticación, firewall o administración no habilita nada
antes de autorizar: ningún código externo se instancia ni recibe servicios.
Autorizar acepta **toda la autoridad real del código**, incluidas capacidades
que haya omitido o descrito de forma falsa en el manifiesto.

## Instalar desde la ventana gráfica

En el menú de inicio, página de módulos, la entrada «Instalar módulos y controladores»
abre una ventana que hace lo mismo que `module install`, `module trust`, `enable`,
`disable` y `module remove`, siempre como usuario y llamando solo a `swayshellctl`
con argumentos en lista. El origen es una URL `https` o una carpeta local. Un
repositorio o carpeta puede contener varios módulos en subcarpetas (también dentro
de `drivers/`); `swayshellctl module scan ORIGEN` los lista como JSON sin ejecutar
código y sin seguir enlaces simbólicos fuera del árbol.

Antes de instalar la ventana muestra origen, subcarpeta, paquetes, capacidades
declaradas y SHA-256. La confirmación queda ligada a ese SHA-256: se pasa como
`--sha256` a `module install` (junto con `--no-overwrite`, para que la CLI misma
se niegue a reemplazar un módulo instalado aunque la ventana no haya podido leer
su lista), y si el contenido ya no coincide la instalación se aborta antes de
publicar. Para listar, `module scan` copia cada candidato una sola vez a una
carpeta privada (modo 0700) y toma de esa copia los datos mostrados y el SHA-256,
de modo que no pueden diferir; una ruta que no se puede mostrar tal cual (demasiado
larga o con caracteres de control) se rechaza con un error en vez de recortarla.
«Instalar» instala, autoriza y activa. Si el origen no es el repositorio oficial,
antes sale la ventana de Sí o No (`--enable --window`): sin «Sí» no se instala
nada, y no hace falta terminal ni teclear el ID. Los módulos del repositorio
oficial se autorizan y activan al pulsar «Instalar», sin esa ventana.

Si al módulo le faltan programas de `packages.required`, las confirmaciones de
«Instalar» y «Activar» los enumeran y, al activarlo, la ventana los instala desde
los repositorios oficiales en una ventana de progreso; el sistema puede pedir tu
contraseña (Polkit). Si la instalación se cancela o falla, el módulo no aparece,
la ventana dice qué paquetes faltan y, si está autorizado, ofrece «Reintentar».
«Autorizar» sin «Activar tras autorizar» no instala nada, y tampoco los comandos
`module trust --window` ni `module install --enable --window` usados desde una
terminal.

Un módulo ya instalado se autoriza revisándolo y pulsando «Autorizar», que
ejecuta `swayshellctl module trust --window --sha256=HASH -- ID` y abre la misma
ventana de Sí o No. Solo se activa después si se marcó «Activar tras autorizar».
`--sha256` solo sirve para abortar si el contenido cambió desde la revisión;
nunca sustituye la respuesta de la persona.
Todo texto de un tercero (nombres, rutas, errores) se muestra como texto plano.
La ventana nunca ejecuta un script de sistema de un módulo ni eleva privilegios por su
cuenta. No se consulta nada al arrancar.

### Permisos de dispositivo de un controlador

Un controlador (`kind=driver`) puede traer `instalar-permisos.sh` y un archivo `.rules`
del fabricante para que el usuario pueda usar su dispositivo (USB, hidraw o tty). En
la lista de instalados, el botón «Permisos del dispositivo» lo trata así:

- **Lista cerrada de dispositivos.** El paso solo se ofrece, y el ayudante de root solo lo
  ejecuta, para estos dispositivos (subsistema, `idVendor:idProduct`) y para ningún otro,
  los declare o no el controlador:
  `usb 0416:5302` (pantalla Thermalright Trofeo) y `hidraw 5131:2007` (pantalla
  CyberPowerPC). Un teclado no está en la lista ni recibe permiso, tampoco solo en algunas de
  sus interfaces: su nodo hidraw dejaría a cualquier proceso del usuario leer las teclas en
  crudo, también la contraseña de administrador. La lista está fijada en el propio ayudante
  (`scripts/udev_uaccess_helper.py`) y se repite en el cliente
  (`lib/swayshell/udev_uaccess.py`); una prueba comprueba que son idénticas. **Añadir un
  dispositivo exige cambiar swayshell (las dos listas) y volver a instalar el ayudante**
  (`scripts/install.sh --driver-permissions`): un controlador de terceros no puede ampliarla.
  Un dispositivo que no está en la lista se rechaza con un mensaje claro al instalar
  (estado de salida 9 del ayudante). **Quitar la regla no depende de la lista**: funciona
  siempre para un id con formato válido, esté o no en ella, porque retirar un permiso nunca
  amplía el acceso y solo borra el fichero generado por swayshell.
- La interfaz, como usuario, **lee una sola vez** esos archivos y solo los analiza;
  no ejecuta nada. De ellos toma `idVendor`, `idProduct` y el subsistema, y rechaza
  todo el paso, con el motivo, si aparece `RUN`, `PROGRAM`, `IMPORT`, `ENV`, `GOTO`,
  `OWNER` o `GROUP`, un `MODE` más permisivo que 0660, otro atributo, o una línea que no
  reconoce. Rechaza también una línea de más de 4096 caracteres (contando las que se
  continúan con `\`). Nunca se copia la regla del fabricante.
- Muestra la regla que **genera ella misma** con una plantilla fija y su SHA-256, y pide
  confirmación. Estas son las tres reglas tal como se escriben, con `VVVV` y `PPPP` en lugar
  del `idVendor` y el `idProduct`. Para `usb` es solo el dispositivo, nunca lo que cuelga de
  él (discos, entrada, sonido):
  ```
  SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="VVVV", ATTR{idProduct}=="PPPP", ATTR{bDeviceClass}!="e0|09|08", IMPORT{builtin}="usb_id", ENV{.SWAYSHELL_USB_ID}="VVVV:PPPP"
  SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="VVVV", ATTR{idProduct}=="PPPP", ATTR{bDeviceClass}!="e0|09|08", ENV{.SWAYSHELL_USB_ID}=="VVVV:PPPP", ENV{ID_USB_INTERFACES}=="*:??????:", ENV{ID_USB_INTERFACES}!="*:03??01:*|*:e0????:*|*:08????:*|*:09????:*", TAG+="uaccess"
  ```
  Para hidraw:
  ```
  SUBSYSTEM=="hidraw", ATTRS{idVendor}=="VVVV", ATTRS{idProduct}=="PPPP", IMPORT{builtin}="usb_id", ENV{.SWAYSHELL_USB_ID}="VVVV:PPPP"
  SUBSYSTEM=="hidraw", ATTRS{idVendor}=="VVVV", ATTRS{idProduct}=="PPPP", ENV{.SWAYSHELL_USB_ID}=="VVVV:PPPP", ENV{ID_VENDOR_ID}=="VVVV", ENV{ID_MODEL_ID}=="PPPP", ENV{ID_USB_INTERFACES}=="*:??????:", ENV{ID_USB_INTERFACES}!="*:03??01:*|*:e0????:*|*:08????:*|*:09????:*", TAG+="uaccess"
  ```
  Para tty:
  ```
  SUBSYSTEM=="tty", ATTRS{idVendor}=="VVVV", ATTRS{idProduct}=="PPPP", IMPORT{builtin}="usb_id", ENV{.SWAYSHELL_USB_ID}="VVVV:PPPP"
  SUBSYSTEM=="tty", ATTRS{idVendor}=="VVVV", ATTRS{idProduct}=="PPPP", ENV{.SWAYSHELL_USB_ID}=="VVVV:PPPP", ENV{ID_VENDOR_ID}=="VVVV", ENV{ID_MODEL_ID}=="PPPP", ENV{ID_USB_INTERFACES}=="*:??????:", ENV{ID_USB_INTERFACES}!="*:03??01:*|*:e0????:*|*:08????:*|*:09????:*", TAG+="uaccess"
  ```
  Son dos líneas porque udev no evalúa una línea en el orden en que está escrita: todas sus
  comparaciones `ENV` se evalúan antes que sus `ATTR`, `ATTRS` e `IMPORT`, así que en una sola
  línea compararían lo que dejó una regla anterior. La primera línea importa con `usb_id` y,
  solo si toda ella coincide, pone la propiedad privada `.SWAYSHELL_USB_ID` (no se guarda); la
  segunda la exige (si la importación no salió bien no da acceso), repite la restricción al
  dispositivo y compara lo importado. `usb_id` da los
  identificadores del dispositivo USB más cercano al nodo, así que la regla no alcanza a los
  nodos de **otro** dispositivo que cuelgue de uno con esos identificadores (con `ATTRS`, que
  recorre todos los ancestros, un concentrador con esos ids daría `uaccess` a todo lo de
  debajo). Si el fabricante pide hidraw o tty (`KERNEL=="hidraw*"`, `ttyUSB*`, `ttyACM*` o
  `SUBSYSTEM`), **nunca** se genera la regla `usb` (usbfs), aunque su regla diga también
  `SUBSYSTEMS=="usb"`: la de usbfs es la más amplia.
  La regla `usb` da acceso directo al dispositivo (usbfs), así que la interfaz **lee de sysfs,
  como usuario, la identidad del dispositivo conectado** (fabricante, producto y las clases
  `bDeviceClass`/`bInterfaceClass`), la muestra y **rechaza, sin forma de saltarse la
  comprobación**, el almacenamiento masivo (clase 08), un concentrador (clase 09, el
  dispositivo o una interfaz) y cualquier interfaz de teclado HID (clase 03, protocolo 01,
  con un mensaje claro), también si el dispositivo es compuesto y también si una clase o
  el protocolo de una interfaz HID no se puede leer. Un dispositivo sin ninguna interfaz
  (sin autorizar o sin configurar, sea cual sea su clase) cuenta como ilegible y se rechaza.
  Esto vale para las tres reglas (`usb`,
  `hidraw` y `tty`), porque un teclado deja a cualquier proceso del usuario leer las teclas
  en crudo, la contraseña de Polkit o de `sudo` incluida. Rechaza también, para las tres
  reglas, un controlador inalámbrico (clase `e0`, el dispositivo o una interfaz: un
  adaptador Bluetooth, por ejemplo). `usb_id` no se detiene en otro bus: un teclado
  Bluetooth cuelga de su adaptador USB (`…/1-3:1.0/bluetooth/hci0/…/0005:VVVV:PPPP.NNNN/hidraw/hidrawN`)
  y recibiría los identificadores del adaptador, y por usbfs el adaptador deja leer el
  tráfico HCI. Para `hidraw` rechaza además un dispositivo USB que tenga, en cualquier
  punto por debajo, un nodo HID (`BBBB:VVVV:PPPP.NNNN` en sysfs) cuyo bus no sea `0003`
  (USB) o que no cuelgue directamente de una interfaz del propio dispositivo: es el caso
  de un dispositivo HID detrás de un puente USB–I2C (CP2112, MCP2221), donde el núcleo
  cuelga el adaptador I2C del propio nodo HID del puente
  (`…/1-2:1.0/0003:10C4:EA90.0001/i2c-7/7-0010/0018:…/hidraw/hidrawN`), y el de un
  teclado inalámbrico detrás de un receptor (`0003:…/0003:…`). Esa lectura baja también
  dentro de los nodos HID normales, no sigue enlaces simbólicos y, si no se puede leer o
  supera los límites (profundidad 8, 8192 entradas), se rechaza.
  Hay que conectar el dispositivo para instalar el permiso; quitarlo no lo exige ni exige
  que esté en la lista cerrada: el botón «Quitar» nunca falla por la lista.
  El SHA-256 mostrado sirve para comparar el texto y como comprobación de coherencia: no
  es lo que limita al ayudante.
- Al confirmar, `swayshellctl module udev-apply` ejecuta, dentro de una unidad
  `systemd-run --user` con nombre, `pkexec /usr/libexec/swayshell/udev-uaccess` solo
  con subsistema, `idVendor`, `idProduct` y el SHA-256. Polkit pide la contraseña de
  administrador cada vez (`auth_admin`, sin recordarla).
- El ayudante (propiedad de root, `0755`) valida los argumentos de forma estricta
  (un subsistema `usb`, `hidraw` o `tty` y dos identificadores de 4 cifras hexadecimales)
  y, **antes de escribir nada** al instalar, comprueba como root que el
  dispositivo está en la lista cerrada de arriba; si no, termina con el estado 9 sin tocar
  nada (`--remove` no lo exige: solo borra el fichero de ese nombre y recarga udev). Luego **regenera la misma regla** desde la plantilla fija y comprueba el SHA-256
  solo como verificación de coherencia (el límite real son la lista cerrada, la plantilla y
  los argumentos estrictos); no lee ningún archivo de la carpeta del usuario. Como el
  cliente no es de confianza, **repite como root la comprobación de sysfs** (también para
  los dispositivos de la lista, y sin forma de saltársela): el dispositivo tiene que estar conectado
  (estado 4) y ninguna de sus interfaces puede ser almacenamiento masivo, clase 08 (estado 3),
  un concentrador, clase 09 (estado 5), un teclado HID, clase 03 protocolo 01 (estado 6),
  ni un controlador inalámbrico, clase `e0` (estado 7), tampoco en un dispositivo
  compuesto; una clase o un protocolo HID ilegible cuenta como almacenamiento o como
  teclado. Para `hidraw` rechaza además un nodo HID que no sea un HID USB normal (también
  uno anidado dentro de otro nodo HID) o cuya lectura falle (estado 8). Escribe de forma atómica
  `/etc/udev/rules.d/70-swayshell-<vid>-<pid>.rules` (`70-swayshell-<subsistema>-…` para
  hidraw y tty), con root y modo 0644, restaura el contexto SELinux (solo donde hay SELinux:
  existen `/sys/fs/selinux/enforce` y `/usr/sbin/restorecon`), recarga udev y lanza
  `udevadm trigger --action=change --parent-match=<ruta sysfs>` sobre el dispositivo y todo
  lo que cuelga de él (hidraw, tty), no sobre todos los dispositivos del fabricante.
  Superar un límite de recorrido **es un rechazo, nunca un recorte silencioso**. Los
  límites de los dispositivos USB de sysfs y de las interfaces de un dispositivo cuentan
  para todos los subsistemas: se trata como una clase ilegible, es decir, como
  almacenamiento (estado 3). Los del recorrido de nodos HID (entradas y profundidad) solo
  cuentan para `hidraw`: se trata como un nodo ajeno (estado 8); `usb` y `tty` no usan ese
  recorrido.
  Un fallo anterior al `rename` que coloca la regla no cambia nada y es un fallo normal
  (estado 1). Desde el `rename`, **cualquier** fallo (`restorecon`, la recarga, el listado
  de dispositivos o un `trigger`) es **incierto** (estado 10): udevd puede leer ya la regla
  nueva (una recarga que falla o agota el tiempo puede haber llegado, y un `trigger` que
  falla puede haber enviado su evento), y un dispositivo conectado entretanto puede haber
  recibido el ACL `uaccess`, que persiste hasta desconectarlo. El ayudante intenta
  **deshacer la escritura** (vuelve a dejar el fichero anterior, o borra el nuevo si no
  había ninguno, restaura su contexto SELinux donde hay SELinux y recarga udev; la recarga se intenta
  aunque falle `restorecon`, pero no si el fichero no se ha podido dejar como estaba, para
  que udev no lea la regla nueva), pero el estado es el 10 lo consiga o no; lo mismo si
  falla la recarga tras borrar la regla con `--remove`. La ventana lo dice y vuelve a
  leer el estado real.
  `--remove` borra la regla y lanza el mismo `change` sobre el árbol del dispositivo.
  Quitar la regla no retira el acceso ya concedido: el del nodo que está conectado se
  mantiene hasta que se desconecte, así que tras quitarla hay que **desconectarlo y volver
  a conectarlo**, y la ventana lo avisa.
- Si se cancela el diálogo o se agota el tiempo, la unidad se detiene y la ventana
  vuelve a leer el estado real.

**Riesgos que quedan (conocidos y aceptados al instalar el permiso):**

- La regla escrita **repite en cada evento** el rechazo de las clases (no solo al instalar):
  añade a la comparación de `idVendor:idProduct` que `ID_USB_INTERFACES` (lo exporta
  `usb_id`) sea una lista completa (`*:??????:`) y no contenga un teclado HID de arranque (`*:03??01:*`), un controlador inalámbrico
  (`*:e0????:*`), almacenamiento (`*:08????:*`) ni un concentrador (`*:09????:*`) y, en la
  regla `usb`, que `bDeviceClass` no sea `e0`, `09` ni `08`. Así, un teclado, un adaptador
  `e0`, un concentrador o un almacenamiento que comparta los ids y se conecte **después** no
  recibe el acceso. En las reglas `hidraw` y `tty`, `ATTRS{idVendor}` y `ATTRS{idProduct}`
  son solo un filtro barato antes de `usb_id` (dejan pasar todo nodo con esos ids en algún
  antecesor, un superconjunto de lo que `usb_id` acepta); lo que decide es
  `ENV{ID_VENDOR_ID}` e `ENV{ID_MODEL_ID}` en la segunda línea de la regla, después de que la
  primera haya importado. Los ids **no
  autentican nada** y no son únicos: `5131:2007` (la pantalla de la lista) es también el id
  que `usb.ids` registra para un lector de tarjetas magnéticas que se comporta como un
  teclado; **si** ese lector declara el protocolo de arranque de teclado (clase 03,
  protocolo 01), la condición de arriba lo excluye; si no lo declara, no se distingue y lo
  cubre el riesgo del teclado sin protocolo de arranque (más abajo). Lo que **queda**: un
  dispositivo falsificado o ajeno con los mismos ids que no declare ninguna de esas clases ni
  el protocolo de arranque de teclado se conecta **después** y recibe el mismo acceso (la
  comprobación de sysfs mira lo que está conectado en ese momento, no lo que se conectará).
  Quitar la regla cuando ya no se usa el dispositivo reduce esa ventana.
- La regla `usb` da acceso a usbfs: un proceso del usuario puede **cambiar la configuración
  del dispositivo** (por ejemplo, seleccionar otra, con otras interfaces), y las comprobaciones
  de clase se hicieron sobre la configuración que había al instalar el permiso.
- El ACL que concede `uaccess` **persiste hasta que se desconecta** el dispositivo: tras
  quitar la regla hay que desconectarlo y volver a conectarlo (la ventana lo avisa).
- Un teclado (o un lector de tarjetas que haga de teclado) que no declare el protocolo de
  arranque HID (clase 03, protocolo 01) no se distingue de otro dispositivo HID, ni desde
  sysfs ni en la regla; para hidraw, el permiso lo lee entonces cualquier proceso del
  usuario. Es un riesgo residual que no se puede cerrar sin sondear el dispositivo.
- **Lista de interfaces de `usb_id` demasiado larga.** `usb_id` lee el archivo
  `descriptors` del dispositivo en un búfer de 18 + 65535 bytes; los 512 bytes son la
  **lista que produce** (`ID_USB_INTERFACES`, unas 72 interfaces distintas). Un dispositivo
  hecho para ello, con más interfaces distintas de las que caben, puede dejar fuera de una
  lista que sigue completa la interfaz de teclado, de modo que la comparación de la regla
  no la rechace en un evento posterior. La comprobación al instalar lee sysfs, no usa
  `usb_id`, y no se deja engañar por eso, pero solo mira lo que está conectado entonces.
- **Descriptor de longitud 2.** `usb_id` deja de leer los descriptores al encontrar uno con
  longitud inferior a 3 (un `break`) y aun así cierra la lista con el `:` final; el núcleo
  acepta un descriptor de longitud 2. Un dispositivo hecho para ello, con los ids de la lista,
  que declare una interfaz de fabricante (`ff0000`), después un descriptor de longitud 2 y
  después una interfaz de teclado (`030101`), produce `:ff0000:`: una lista completa sin el
  teclado, que cumple `*:??????:` y pasa la regla. **En este caso la regla no falla cerrada.**
  Solo lo puede aprovechar un dispositivo fabricado a propósito con esos ids que alguien
  conecte al equipo (este y el caso anterior); lo que obtiene es lo que la regla da a
  cualquier dispositivo con esos ids: el ACL de `uaccess` para el usuario de la sesión sobre
  los nodos de ese dispositivo (usbfs en `usb`; hidraw o tty en los demás), también para una
  interfaz que declare un teclado, que es lo que el rechazo quiere impedir. No da root ni
  acceso a otros dispositivos.
- **Lista vacía, ausente o cortada: no es un riesgo.** `usb_id` deja la lista sin el `:` final
  cuando un descriptor es más largo que **el archivo `descriptors` entero** menos 9 bytes (lo
  compara con el tamaño total del archivo, no con lo que queda por leer). La regla exige antes
  del rechazo una lista completa (`ID_USB_INTERFACES=="*:??????:"`, al menos una interfaz y el
  `:` final), así que en esos casos (y con la lista vacía o ausente) **falla cerrada** y no
  marca el dispositivo.
- **Adaptadores Bluetooth y puentes USB (I2C, serie).** Un adaptador Bluetooth se rechaza
  siempre por su clase `e0`, tenga o no ya teclados conectados. Un puente USB–I2C o
  USB–serie no tiene una clase que lo delate (suele declarar clase de fabricante `ff` o
  HID): para `hidraw` se rechaza si **en ese momento** tiene debajo un nodo HID que no es
  USB normal, pero un puente que aún no tenga ningún hijo HID cuando se comprueba puede
  ganarlo **después** (se conecta un dispositivo I2C, o el controlador lo registra más
  tarde) y recibiría entonces el permiso `uaccess`, porque la regla solo mira
  `idVendor:idProduct`, `usb_id` y las clases de arriba. Esa ventana no se puede cerrar desde sysfs; si el
  módulo es de un puente de ese tipo, no instales el permiso `hidraw` (el de usbfs da el
  mismo control sobre el puente) y, si ya no lo usas, quita el permiso desde la ventana y
  desconecta y vuelve a conectar el dispositivo.

El ayudante no viene instalado: se instala con `scripts/install.sh --driver-permissions`
(`scripts/udev_helper_setup.py`, que pide `sudo` y envía a root los bytes ya leídos y
comprobados por SHA-256) o, si falta o está desactualizado, al instalar o activar desde el gestor
un módulo con receta, con el botón «Configurar» o con
`swayshellctl module setup ID` (ver abajo; en esos casos con `pkexec`: desde una terminal se
ejecuta directamente y puede pedir la clave ahí; sin terminal va en una unidad de usuario que se
detiene si se agota el tiempo o se interrumpe). Queda instalado de forma
permanente y la desinstalación lo quita junto con las reglas que generó.
Un proceso que ya se ejecute como el mismo usuario podría invocar `pkexec` con el ayudante,
pero Polkit sigue pidiendo la contraseña y el ayudante solo hace lo que lleva fijado: escribir o
quitar esas reglas y, con `--setup ID`, instalar además los paquetes de Fedora escritos para esa
receta. SELinux, firewalld y Polkit se mantienen activos.

### Configuración en un paso (`module setup`)

Algunos módulos tienen una receta incluida en swayshell (por ahora, `thermalright-lcd`): el módulo
no la declara ni la puede cambiar. El gestor muestra lo que se instalará antes de instalarlo o
activarlo (también en la ventana Sí/No) y, al hacerlo, la configuración se completa sola: no hay un
segundo botón, solo se pide la contraseña si hay que instalar algo. Si no arrancó o no terminó
(dispositivo sin conectar, contraseña cancelada, activado desde una terminal), quedan el botón
«Configurar» («Reintentar» si falló). Desde una terminal:

- `swayshellctl module setup ID`: en Fedora, instala los paquetes de Fedora que falten y el permiso
  del dispositivo con una sola contraseña (y el ayudante, si falta o está desactualizado); después
  ejecuta, con tu usuario y desde la copia autorizada, la preparación y el servicio del módulo.
  Con el dispositivo desconectado y sin su permiso no pide la contraseña ni instala nada.
  Con el módulo desactivado tampoco hace nada.
- `swayshellctl module setup ID --check`: dice lo que falta; solo lee archivos.
- `swayshellctl module setup ID --remove`: detiene el servicio que arrancó la configuración. No
  desinstala paquetes, ni el permiso, ni el ayudante.

Al desactivar, quitar, reinstalar o actualizar el módulo, su servicio también se detiene, y
`scripts/install.sh --uninstall` lo detiene al desinstalar swayshell (salvo que la aplicación
instalada sea de otra copia).

## Registro y cambios

Cada autorización se escribe atómicamente, con modo 0600, en
`${XDG_STATE_HOME:-$HOME/.local/state}/swayshell/module-trust/<id>.json`.
Contiene SHA-256 de nombres relativos y bytes de todos los archivos instalados,
incluido el manifiesto, y las declaraciones de permisos. El directorio de
confianza es privado, modo 0700. No se guardan secretos.

Se crea una copia verificada bajo `module-trust/code/<id>/<sha256>/`, separada
del código oficial y de la instalación editable. Solo esa copia se entrega a
los hosts QML. Una edición del original no se carga automáticamente como código
nuevo. Al resolver la configuración se validan tanto la instalación como la
copia y la autorización. El arranque no reutiliza el estado sin comprobar los
externos, aunque se use `apply --if-missing`.

Al instalar o actualizar desde una URL, la dirección, el commit, la subcarpeta si
la hay y el SHA-256 se anotan, con modo 0600, en `module-origin/<id>.json`, junto
a `module-trust/` y fuera de la carpeta del módulo. La ventana de autorización
solo muestra ese origen si el SHA-256 coincide con el contenido que revisas.
Instalar desde una carpeta local o quitar el módulo borra el registro. Una
actualización que encuentra el módulo al día lo anota si el contenido instalado es
idéntico al descargado.

Un cambio de contenido o declaraciones revoca la autorización; restaurar los
bytes anteriores después de detectar el cambio no restaura la confianza.
Actualizar o reemplazar un módulo lo desactiva y publica esa desactivación.
Hay que autorizarlo y activarlo de nuevo. Los cambios manuales se detectan en
la siguiente resolución (`apply`, arranque o consulta de la lista). La consulta
revoca el registro, pero no interrumpe objetos que ya estaban ejecutándose:
aplica la configuración para descargarlos. Una copia ya ejecutada puede haber
iniciado otros procesos; desactivar no revierte sus efectos.

## Validación y límites

Antes de copiar y de cargar se comprueban el esquema y la contención de rutas.
Los nombres QML no pueden contener rutas absolutas ni `..`. Se rechazan enlaces
simbólicos en los archivos instalados, también los que apunten dentro del árbol,
y archivos especiales. Máximos por módulo: 500 archivos, 500 subdirectorios,
8 niveles de directorios y 5 MiB en total. Los archivos se crean con exclusión
sin sobrescribir archivos existentes; la instalación se publica desde un árbol
nuevo. El reemplazo de una instalación existente requiere confirmación explícita
(o `--yes`) y usa intercambio atómico de directorios, sin mezclar archivos.
Las copias autorizadas existentes nunca se sobrescriben.

Esto valida el paquete, no analiza ni confina su comportamiento. El QML puede
importar interfaces del sistema o acceder a rutas fuera de su paquete una vez
autorizado. No hay análisis estático que demuestre que sus declaraciones son
verdaderas. El hash identifica bytes; no demuestra autoría ni ausencia de malware.
El registro no protege frente a otro programa con el mismo usuario que pueda
modificar el estado, las copias o el propio shell. No es una defensa frente a
modificaciones concurrentes deliberadas realizadas con esa misma autoridad.

## Autoridad real y aislamiento por proceso

Un módulo autorizado puede usar procesos, archivos, red, servicios compartidos,
credenciales legibles por el usuario y las interfaces de autenticación o firewall
accesibles desde el shell. Puede solicitar operaciones administrativas; no recibe
por ello privilegios adicionales ni evita las comprobaciones y autorizaciones
del sistema. Puede bloquear el bucle de eventos, alterar la interfaz o comprometer
el proceso que aloja el bloqueo de sesión. Reducir el objeto `services` no
eliminaría estas capacidades mientras el código comparta proceso.

Investigación documental, 2026-12-14: Quickshell permite seleccionar una
[configuración independiente](https://quickshell.org/docs/v0.3.2/guide/introduction/)
y expone [IPC de funciones](https://quickshell.org/docs/v0.3.2/types/Quickshell.Io/IpcHandler/).
Eso permite estudiar módulos con ventanas propias en otro proceso. Su
[FAQ](https://quickshell.org/docs/v0.2.0/guide/faq/) advierte del coste de memoria
de un proceso por widget. No se ha probado aquí un prototipo de aislamiento.

El contrato actual entrega objetos visuales y servicios del mismo motor QML a
`Loader`; no hay en esas interfaces documentadas una forma de incrustar de manera
transparente un `Item` remoto dentro de la barra existente. Por tanto, separar
procesos es viable como rediseño con ventanas independientes o un protocolo de
datos y representación local; no es un cambio directo compatible con estos
módulos. Harían falta una interfaz IPC mínima validada, ciclo de vida, límites y
pruebas con compositor. Un proceso separado con el mismo usuario aún puede leer
sus archivos y acceder a sus servicios: la restricción de credenciales, red y
administración necesitaría además aislamiento del sistema e interfaces mediadas.
Nada de ese aislamiento está implementado ni se promete en esta versión.
