# Funciones, configuración y uso de swayshell

swayshell es un shell de escritorio modular para Sway en Fedora, antes llamado
`sway-bar`. Toda la interfaz, desde la barra hasta los paneles desplegables,
está hecha con Quickshell. Con la barra en la parte superior, cada panel se
abre debajo del icono que lo activa. Si colocas la barra abajo, el panel se
abre hacia arriba. Con el tema Eleven, en cambio, los paneles se abren
centrados. Los módulos se pueden activar, desactivar y reordenar en vivo.

## Qué incluye

| Componente | Funciones |
| --- | --- |
| Barra | Espacios de trabajo por pantalla (`workspaces`), reloj con calendario (`clock`) y reordenación de módulos con el ratón. |
| Ajustes rápidos (`quicksettings`) | Wi-Fi, Bluetooth, luz nocturna, audio (salida y entrada con elección de dispositivo y puerto físico, también las que requieren cambiar el perfil de la tarjeta, y fuentes por aplicación hasta 150 %), brillo, batería y acciones de sesión, según el equipo y las herramientas disponibles. |
| Bandeja del sistema (`tray`, desactivada por defecto) | Iconos de las aplicaciones en un panel desplegable, con sus acciones y menús. |
| Menú de inicio (`startmenu`) | Búsqueda y lanzamiento de aplicaciones, Instalar y Eliminar, Actualizar swayshell, Apariencia con fondos de escritorio y bloqueo, Módulos, Sistema y Energía. |
| Ajustes (página de Inicio → Sistema; el módulo `settings` está retirado) | Apagado de pantalla, tamaño del texto, acceso al panel de Pantallas y recarga validada de la configuración de Sway. |
| Controles individuales | Audio (`audio`, con secciones Salida y Entrada, donde se elige dispositivo y puerto físico, y Fuentes por aplicación hasta 150 %), red (`network`), batería (`battery`), brillo (`brightness`), Bluetooth (`bluetooth`), luz nocturna (`nightlight`), energía (`power`), teclado (`keyboard`, desactivado por defecto; muestra la distribución y la cambia) y pantallas (`display`, activado en la configuración inicial; guarda, recupera y borra escenas de pantallas; borrar una y sustituir una existente piden confirmación, y recuperar una usa la cuenta atrás de 15 s con vuelta atrás). El panel de red muestra el tráfico y la conexión, incluye una pantalla completa de test de velocidad en vivo (latencia sin carga y con carga, rampa de tamaños con P90 y datos del servidor, contactando la red solo al pulsar el botón), permite elegir el DNS y configurar IPv4 en Wi-Fi y Cableado. También permite gestionar y compartir el hotspot por QR. El panel de Bluetooth busca equipos solo cuando se pide, los empareja con confirmación de código y los olvida previa confirmación. |
| Monitorización | CPU (`cpu`), memoria (`memory`), GPU (`gpu`; las lecturas de NVIDIA requieren [declararla](MODULOS.md#monitorización-opcional)) y temperatura de CPU (`temperature`). |
| Temas | Retro terminal (predeterminado), Cielo, [CrystalShell](TEMAS.md#tema-crystalshell) y [Eleven](TEMAS.md#tema-eleven), que añade paneles flotantes, mosaicos de Ajustes rápidos, calendario e historial de notificaciones. |
| Dock (opcional, apagado por defecto) | Aplicaciones ancladas y abiertas en una franja que se coloca en cualquier borde, con ocultación automática opcional ([Dock](MODULOS.md#dock)). |
| Disposiciones | [Eleven](TEMAS.md#disposición-eleven) y [Crystal](TEMAS.md#disposición-crystal) reorganizan la barra al elegir su tema o al aplicarlas, y se pueden deshacer. Crystal además enciende el Dock. |
| Primeros pasos | Guía corta en Inicio para quien empieza a usar el escritorio ([Primeros pasos](STARTMENU.md#primeros-pasos)). |
| Desarrollo y creación | **Instalar → Desarrollo** (entre otras, Git, Python, Node.js y Neovim) e **Instalar → Creación y streaming** (entre otras, OBS Studio, Kdenlive y GIMP). |
| Navegadores | **Instalar → Navegadores** (entre otros, Firefox, Chromium y Brave) y **Eliminar → Navegadores** para quitar los que instaló swayshell. |
| Ciberseguridad | **Instalar → Ciberseguridad** (Nmap, Wireshark, Hydra, Medusa, John the Ripper y arp-scan, solo para redes y equipos propios o autorizados) y **Eliminar → Ciberseguridad** para quitar las que instaló swayshell. |
| Máquina virtual de Windows | **Instalar → Herramientas**, para programas que no funcionan con Wine. Requiere x86_64 y `/dev/kvm`; la licencia de Windows corre por tu cuenta ([detalles](STARTMENU.md#máquina-virtual-de-windows)). |

El test del panel de red, con sus tamaños, el recuento, el P90 y los datos del
servidor, se describe en [Audio y red](MODULOS.md#audio-y-red-opcionales).

## Menú de inicio

La configuración predeterminada ya activa el menú de inicio, los espacios de
trabajo, el brillo, la luz nocturna, el reloj, CPU, memoria, Bluetooth, red,
audio y batería. Para añadir los ajustes rápidos, ejecuta
`swayshellctl enable quicksettings` después de instalar.

El menú de inicio mantiene el mismo tamaño al buscar y al abrir Información
del sistema o Atajos de teclado. Las listas largas se desplazan dentro del
menú. Las opciones atenuadas, entre ellas Hibernar si el equipo no lo admite,
se pueden seleccionar para ver el motivo y cómo resolverlo. Instalar y Eliminar
revisan y confirman la operación en una ventana de progreso. Las que eligen en
una lista o piden escribir usan un terminal flotante, que también es la
alternativa si la ventana no puede arrancar. Instalar
ofrece las dependencias que falten. Flatpak muestra nombres y resúmenes de las
aplicaciones, y Compatibilidad abre archivos `.exe` y `.msi` con Wine; en Fedora
instala además las aplicaciones Android (Waydroid), con o sin Play Store, las
actualiza, instala un `.apk` con doble clic y las quita.
**Instalar → AI** usa logotipos empaquetados en el repositorio (`shell/icons/web`), sin red ni caché.
**Eliminar → Gaming** quita juegos y lanzadores, como Steam o Lutris, y
**Eliminar → Compatibilidad** quita Proton-GE. **Eliminar → Módulos**
permite desactivar módulos integrados y borrar módulos de usuario, con una ventana **Sí**/**No**.
**Sistema → Aplicaciones predeterminadas** ofrece Mousepad, imv y mpv.
El instalador también los ofrece como paquetes opcionales.
**Sistema → Servidor SSH** activa `sshd.service` o desactiva el servidor,
incluido `sshd.socket` si existe, con confirmación en la ventana de progreso.
En **Instalar → Desarrollo → mise** puedes revisar y confirmar la instalación
en la ventana de progreso. Se instala como paquete del sistema: en Arch desde el
repositorio Extra y en Fedora desde el COPR `jdxcode/mise` con `dnf`.
**Actualizar → Herramientas (mise)** muestra las versiones instaladas y las
actualizaciones disponibles antes de pedir confirmación.
[Guía del menú de inicio](STARTMENU.md).

**Aplicaciones → Este equipo** abre `computer:///` en el explorador de archivos
elegido. También se abre con `swayshellctl files` o **Super+E** cuando Sway deja
libre ese atajo. Si faltan Thunar y Nautilus, la entrada permanece visible y la
línea de estado indica el motivo.

El explorador es Thunar salvo que elijas otro. En Fedora, **Inicio →
Predeterminadas → Archivos** ofrece además Nautilus, con un botón para
instalarlo; los dos quedan instalados y puedes cambiar cuando quieras. Si
instalaste Nautilus por otra vía, elígelo ahí: hasta entonces otras aplicaciones
pueden seguir el predeterminado del sistema al abrir una carpeta. Mientras no
elijas, **Predeterminadas** marca como actual el del sistema, pero **Este equipo**
abre Thunar (o Nautilus si falta Thunar). Nautilus añade
**Abrir terminal aquí** (Foot) al menú del clic derecho; si ya estaba abierto,
ciérralo con `nautilus -q` para que cargue esa entrada. **Mostrar en carpeta**,
desde un navegador u otra aplicación, lo atiende el servicio
`org.freedesktop.FileManager1` de la sesión y no sigue esta elección.

En `eleven` y `crystalshell`, `swayshellctl task-view` o **Super+Tab** (si está
libre) abre la [vista de tareas](TEMAS.md#vista-de-tareas).

## Temas y apariencia

Los temas de swayshell controlan tanto la paleta de colores como las formas de
la interfaz (radios de controles y paneles, grosor de borde, estilo de filas e
interruptores cuadrados o en píldora mediante la clave `shape`; consulta la
[guía de temas](TEMAS.md) y [Diseño y arquitectura](DISENO.md)). La paleta de swayshell
se aplica a GTK 3 y GTK 4 (también a los colores de libadwaita, los de Nautilus)
y cambia con el tema de Apariencia. La primera vez que se abre desde **Este equipo**, Thunar queda en
vista de iconos, con la barra de menú oculta y la ruta y el buscador compactos; lo que
cambies después se conserva. El panel lateral lleva una selección redondeada. Los iconos siguen el modo:
swayshell usa Papirus-Dark en oscuro y Papirus en claro (el instalador incluye
Papirus y las miniaturas de `tumbler`), y los aplica también mediante `gsettings` cuando está disponible.
Las carpetas usan el color de acento o el fijado en **Color de carpetas**
(`bar.folderColor`): swayshell repinta las carpetas azules de Papirus en un tema
de usuario que hereda del original. [Papirus Folders](https://github.com/PapirusDevelopmentTeam/papirus-folders)

## Arranque manual en Sway

Para arrancar desde la raíz del repositorio en una sesión de Sway,
con el servicio detenido, ejecuta estos comandos.

```sh
bin/swayshellctl doctor
bin/swayshellctl apply --if-missing
quickshell -p "$PWD/shell/shell.qml"
```

Quickshell no recarga los archivos QML al cambiarlos: tras editarlos, cierra `quickshell` y vuelve a ejecutarlo.

Pulsa el reloj para abrir el calendario y Esc o fuera del panel para cerrarlo.
También puedes abrirlo desde la misma sesión con
`quickshell ipc -p "$PWD/shell/shell.qml" call swayshell open clock`.

## Configuración

La configuración se guarda en
`${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/config.json`. Consulta
[la configuración predeterminada](../config/config.default.json) para ver el
formato. El español (`es`) es el idioma principal y predeterminado de la
interfaz y de la CLI. Puedes cambiar a inglés (`en`) con
`swayshellctl set lang en` y volver con `swayshellctl set lang es`.

- `lock.backend` elige para `swayshellctl lock` entre `swaylock` (primario y predeterminado) y `quickshell` (nativo); Bloquear desde el menú o el panel `power` usa el nativo, con `swaylock` como respaldo. Si faltan requisitos de swaylock, se intenta el nativo disponible; con `quickshell`, swaylock sirve de respaldo. Consulta [los requisitos de bloqueo](INSTALACION.md#backend-de-bloqueo).
- `bar.position` permite colocar la barra arriba (`top`), a la derecha (`right`), abajo (`bottom`) o a la izquierda (`left`).
- `swayshellctl list` muestra el estado, la posición y las dependencias de los
  módulos.
- `swayshellctl enable <id>` y `swayshellctl disable <id>` cambian la activación
  de uno o varios módulos.
- `swayshellctl move <id> <sección>` cambia la posición de un módulo. También
  puedes [reordenarlo con el ratón](MODULOS.md#reordenar-con-el-ratón).
- `swayshellctl appearance theme [nombre]` lista los temas disponibles y activa
  el tema elegido (consulta la [guía de temas](TEMAS.md)).
- `swayshellctl apply` valida y aplica los cambios hechos en `config.json`.
- `swayshellctl module install <url-https|dir> [--enable] [--yes]` instala
  un módulo externo. `swayshellctl module update [id] [--yes]` actualiza
  módulos instalados desde Git. `swayshellctl module remove <id>` los elimina.
- `swayshellctl restart` pone al día las
  [unidades de usuario instaladas](ACTUALIZACIONES.md#unidades-de-usuario) y
  reinicia el servicio.

## Módulos externos

Lee la [política de confianza y los riesgos reales](MODULOS-EXTERNOS.md).
Los externos quedan desactivados hasta autorización explícita del contenido.

Puedes instalar módulos propios o de terceros en
`${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/modules/<id>` sin tocar los
módulos incluidos. La CLI valida el manifiesto y sus archivos dentro del
directorio origen, muestra los permisos declarados y pide confirmación antes de
copiar sin ejecutar código del módulo. El repositorio incluye una barra de
tareas de ejemplo en [examples/modules/taskbar](../examples/modules/taskbar/module.json):

```sh
swayshellctl module install examples/modules/taskbar
swayshellctl module trust taskbar
swayshellctl enable taskbar
swayshellctl module remove taskbar
```

Para crear uno propio, ejecuta `swayshellctl module new saludo`, edita la
carpeta y compruébala con `swayshellctl module validate saludo`. Puedes
publicarla en Git e instalarla desde la URL HTTPS del repositorio.
Consulta [la guía para crear e instalar un módulo](MODULOS.md#crear-e-instalar-un-módulo).

También puedes hacerlo con ratón: en el menú de inicio, página de módulos,
«Instalar módulos y controladores» abre una ventana donde indicas una URL
`https` o una carpeta local, eliges entre los módulos y controladores que
contiene (`swayshellctl module scan`), revisas origen, paquetes, capacidades
declaradas y SHA-256. «Instalar» instala, autoriza y activa; con un origen no
oficial, antes pregunta Sí o No en una ventana, sin terminal. Desde la misma
ventana activas, desactivas o quitas los instalados. No usa permisos de
administrador. Detalles en
[Instalar desde la ventana gráfica](MODULOS-EXTERNOS.md#instalar-desde-la-ventana-gráfica).

## Documentación

- [Instalación, actualización, recuperación y desinstalación](INSTALACION.md)
- [Menú de inicio, búsqueda y acciones de sesión](STARTMENU.md)
- [Notificaciones nativas](NOTIFICACIONES.md)
- [Teclas multimedia y capturas](TECLAS.md)
- [Módulos, disposición, estilos y traducciones](MODULOS.md)
- [Temas, esquema JSON e instalación de temas propios](TEMAS.md)
- [Diseño y arquitectura de swayshell](DISENO.md)
- [Integración continua y PR de parche](CI.md)
- [Política de seguridad, reportes y versiones soportadas](../SECURITY.md)
- [Historial de cambios](../CHANGELOG.md)
- [Cómo contribuir y ejecutar comprobaciones](../CONTRIBUTING.md)
- [Arquitectura y flujo de datos](ARQUITECTURA.md)
- [Modelo de amenazas y límites de los controles](MODELO-AMENAZAS.md)
- [Recuperación, rollback y reinstalación](RECUPERACION.md)
- [Canales de actualización y checkpoint](ACTUALIZACIONES.md)
- [Confianza explícita para módulos externos](MODULOS-EXTERNOS.md)
- [Auditoría histórica de seguridad](AUDITORIA.md)
