# swayshell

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
| Ajustes rápidos (`quicksettings`) | Wi-Fi, Bluetooth, luz nocturna, audio (salida, entrada y fuentes por aplicación hasta 150 %), brillo, batería y acciones de sesión, según el equipo y las herramientas disponibles. |
| Bandeja del sistema (`tray`, desactivada por defecto) | Iconos de las aplicaciones en un panel desplegable, con sus acciones y menús. |
| Menú de inicio (`startmenu`) | Búsqueda y lanzamiento de aplicaciones, Instalar y Eliminar, Actualizar swayshell, Apariencia con fondos de escritorio y bloqueo, Módulos, Sistema y Energía. |
| Ajustes (`settings`) | Módulos y Zona horaria desde el engranaje de la barra. |
| Controles individuales | Audio (`audio`, con secciones Salida, Entrada y Fuentes por aplicación hasta 150 %), red (`network`), batería (`battery`), brillo (`brightness`), Bluetooth (`bluetooth`), luz nocturna (`nightlight`), energía (`power`) y pantallas y teclado (`display`, desactivado por defecto). El panel de red muestra el tráfico y la conexión, incluye una pantalla completa de test de velocidad en vivo (latencia sin carga y con carga, rampa de tamaños con P90 y datos del servidor, contactando la red solo al pulsar el botón), permite elegir el DNS y configurar IPv4 en Wi-Fi y Cableado. También permite gestionar y compartir el hotspot por QR. |
| Monitorización | CPU (`cpu`), memoria (`memory`), GPU (`gpu`) y temperatura de CPU (`temperature`). |
| Temas | Retro terminal (predeterminado), Cielo, [CrystalShell](docs/TEMAS.md#tema-crystalshell) y [Eleven](docs/TEMAS.md#tema-eleven), que añade paneles flotantes, mosaicos de Ajustes rápidos, calendario e historial de notificaciones. |
| Dock (opcional, apagado por defecto) | Aplicaciones ancladas y abiertas en una franja que se coloca en cualquier borde, con ocultación automática opcional ([Dock](docs/MODULOS.md#dock)). |
| Disposiciones | [Eleven](docs/TEMAS.md#disposición-eleven) y [Crystal](docs/TEMAS.md#disposición-crystal) reorganizan la barra al elegir su tema o al aplicarlas, y se pueden deshacer. Crystal además enciende el Dock. |
| Primeros pasos | Guía corta en Inicio para quien llega de Windows ([Primeros pasos](docs/STARTMENU.md#primeros-pasos)). |
| Desarrollo y creación | **Instalar → Desarrollo** (entre otras, Git, Python, Node.js y Neovim) e **Instalar → Creación y streaming** (entre otras, OBS Studio, Kdenlive y GIMP). |
| Máquina virtual de Windows | **Instalar → Herramientas**, para programas que no funcionan con Wine. Requiere x86_64 y `/dev/kvm`; la licencia de Windows corre por tu cuenta ([detalles](docs/STARTMENU.md#máquina-virtual-de-windows)). |

El test del panel de red mide descargas y subidas de 100 kB, 1 MB, 10 MB,
25 MB y 50 MB. El recuento muestra
las peticiones completadas después del calentamiento y el P90 usa las que
duran al menos 10 ms. «Ubicación» muestra el código del centro de datos del
servidor de pruebas y «Tu red» muestra el número de sistema autónomo (ASN) de tu
red. Ambos valores y tu IP proceden de las cabeceras de la primera
respuesta de latencia sin carga. `curl` indica la versión HTTP.

En **Instalar → Desarrollo → mise** puedes revisar y confirmar el instalador
oficial en la terminal flotante. El ejecutable se guarda en `~/.local/bin/mise`.

**Actualizar → Herramientas (mise)** muestra las versiones instaladas y las
actualizaciones disponibles antes de pedir confirmación.

La configuración predeterminada activa los espacios de trabajo, el reloj y Ajustes.
Para añadir el menú de inicio y los ajustes rápidos, ejecuta
`swayshellctl enable startmenu quicksettings` después de instalar.

El menú de inicio mantiene el mismo tamaño al buscar y al abrir Información
del sistema o Atajos de teclado. Las listas largas se desplazan dentro del
menú. Las opciones atenuadas, entre ellas Hibernar si el equipo no lo admite,
se pueden seleccionar para ver el motivo y cómo resolverlo. Instalar y Eliminar
abren un terminal flotante para revisar y confirmar la operación. Instalar
ofrece las dependencias que falten. Flatpak muestra nombres y resúmenes de las
aplicaciones, y Compatibilidad abre archivos `.exe` y `.msi` con Wine.
**Instalar → AI** usa logotipos empaquetados en el repositorio (`shell/icons/web`), sin red ni caché.
**Eliminar → Gaming** quita Steam, Lutris o Proton-GE. **Eliminar → Módulos**
permite desactivar módulos integrados y archivar módulos de usuario.
**Sistema → Aplicaciones predeterminadas** ofrece Mousepad, imv y mpv.
El instalador también los ofrece como paquetes opcionales.
[Guía del menú de inicio](docs/STARTMENU.md).

## Instalar y actualizar

### Instalación rápida

Requisito: Fedora con `git`. Copia y pega este único bloque en una terminal
dentro de tu sesión gráfica:

```sh
git clone --depth 1 --branch v0.1.118 https://github.com/gsus67/swayshell.git ~/.local/share/swayshell-src && ~/.local/share/swayshell-src/scripts/install.sh
```

1. El instalador pide la contraseña de `sudo` en la terminal e instala lo mínimo.
2. Abre una ventana gráfica donde eliges idioma, tema, módulos y paquetes
   opcionales, y muestra el avance.
3. Al terminar, cierra la sesión y entra con Sway. La copia queda en
   `~/.local/share/swayshell-src`, así que las actualizaciones desde el menú
   siguen disponibles.

Consulta la [Política de actualizaciones y rollback](docs/ACTUALIZACIONES.md)
para elegir canal y recuperar la última versión funcional.

### Instalación verificada (firmas)

Selecciona una etiqueta publicada en la página de releases y sustituye `vX.Y.Z`.
Descarga los archivos en una carpeta vacía:

```sh
release=vX.Y.Z
base=https://github.com/gsus67/swayshell/releases/download/$release
curl --fail --location --proto '=https' --proto-redir '=https' -o "swayshell-$release.tar.gz" "$base/swayshell-$release.tar.gz"
curl --fail --location --proto '=https' --proto-redir '=https' -o SHA256SUMS "$base/SHA256SUMS"
sha256sum --check SHA256SUMS &&
  tar --extract --gzip --file "swayshell-$release.tar.gz" &&
  bash swayshell/scripts/bootstrap.sh --release "$release"
```

Revisa que `SHA256SUMS` enumere únicamente el tarball esperado. El bootstrap
vuelve a descargar y verificar el release antes de instalarlo en
`~/.local/share/swayshell-src`. Una discrepancia aborta antes de extraer o
arrancar el instalador. Usa `--dry-run` para mostrar el plan sin descargar ni
modificar archivos, y `--yes` para aceptar la instalación de paquetes.
Sin copia Git previa, se exige `--release ETIQUETA`; no se selecciona `main`
por defecto. Si `swayshell-src` ya contiene `.git`, se conserva y se actualiza
por avance rápido desde el origen oficial, con la copia limpia. Solo ese flujo
requiere Git y mantiene disponible la actualización desde el menú.
Para actualizar una instalación de release, repite el procedimiento con la
nueva etiqueta. La actualización del menú requiere una copia Git y no se
aplica al árbol extraído de un release.

El bootstrap consulta las firmas publicadas aunque falte el verificador:
si hay firma y falta `minisign` o `gpg`, aborta. `--allow-unsigned` permite
omitir explícitamente ese caso; no permite firmas inválidas ni errores de red.
`--require-signature` exige una firma verificada incluso ante un 404 y tiene
prioridad sobre `--allow-unsigned`. SHA256SUMS del mismo origen solo detecta
corrupción; no autentica el release.

### Requisitos y ejecución desde una copia

Consulta [la guía de instalación](docs/INSTALACION.md) para las firmas,
los requisitos y la recuperación de una copia anterior.
Consulta [Portales y llavero en Sway](docs/PORTALES.md) para la integración
de aplicaciones, la compartición de pantalla y el desbloqueo del llavero.
Se requiere Python 3.11 o posterior y un gestor de usuario de systemd.
El menú de inicio requiere además `python3-gobject-base` y `glib2`.

Si ya tienes una copia en otra ubicación, ejecuta estos comandos desde la raíz
del repositorio. Cierra antes cualquier instancia iniciada manualmente.

```sh
scripts/install.sh --dry-run
scripts/install.sh
```

Si lanzas el instalador desde una terminal dentro de una sesión Wayland, pide
primero la contraseña de `sudo` **en la terminal**, instala lo mínimo y abre una
ventana que pregunta idioma, tema, módulos y paquetes opcionales, y muestra el
avance. Sin sesión gráfica, con `--yes` o `--dry-run`, si la ventana no puede
abrirse o si la cierras antes de pulsar Instalar, sigue en modo texto como
siempre. Cerrarla durante la instalación no la detiene. Para ver la ventana con
datos de demostración, sin instalar nada: `swayshellctl installer-preview`.
Detalles en la [guía de instalación](docs/INSTALACION.md#instalador-gráfico).

El instalador enlaza `swayshellctl` en `~/.local/bin`, habilita la unidad de
usuario `swayshell.service` y añade a la configuración personal de Sway el
bloque que la inicia con el entorno de la sesión. Las instalaciones nuevas
arrancan con el fondo de pantalla predeterminado (`assets/wallpapers/swayshell-maple-1.png`,
en modo rellenar) y una barra opaca. A la izquierda están el menú de
inicio y los espacios de trabajo, en el centro el brillo, la luz nocturna y el
reloj, y a la derecha CPU, memoria, Bluetooth, red, audio y batería. El brillo y
la batería aparecen cuando el equipo dispone de ellos.

En una consola interactiva sin gestor gráfico activo, acepta con Intro para
iniciar Sway al entrar en `tty1`. Puedes dejarlo desactivado con `n`.
Vuelve a ejecutar el instalador después de actualizar el repositorio local.

### Barra original y desinstalación

El instalador desactiva de forma reversible los bloques `bar { … }` de
nivel superior y las inclusiones directas de la configuración de Sway del
sistema. Una base propia aporta la tecla modificadora y los atajos esenciales.
Usa `scripts/install.sh --keep-original-bar` para conservar o restaurar esas
directivas. [Guía de instalación](docs/INSTALACION.md).

```sh
scripts/install.sh --uninstall --dry-run
scripts/install.sh --uninstall
```

La desinstalación retira el servicio y los bloques administrados de Sway y del
perfil de login, y restaura las directivas de Sway desactivadas al instalar.
Para aplicar la restauración en una sesión de Sway abierta, ejecuta
`swaymsg reload`.

Si actualizas desde `sway-bar`, consulta
[la migración de configuración y del destino IPC](docs/INSTALACION.md#actualizar-desde-sway-bar).
El comando antiguo `sway-barctl` sigue disponible como alias de
`swayshellctl`.

## Arranque manual en Sway

Para arrancar desde la raíz del repositorio en una sesión de Sway,
con el servicio detenido, ejecuta estos comandos.

```sh
bin/swayshellctl doctor
bin/swayshellctl apply --if-missing
quickshell -p "$PWD/shell/shell.qml"
```

Pulsa el reloj para abrir el calendario y Esc o fuera del panel para cerrarlo.
También puedes abrirlo desde la misma sesión con
`quickshell ipc -p "$PWD/shell/shell.qml" call swayshell open clock`.

## Configuración

La configuración se guarda en
`${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/config.json`. Consulta
[la configuración predeterminada](config/config.default.json) para ver el
formato. El español (`es`) es el idioma principal y predeterminado de la
interfaz y de la CLI. Puedes cambiar a inglés (`en`) con
`swayshellctl set lang en` y volver con `swayshellctl set lang es`.

- `lock.backend` elige `swaylock` (primario y predeterminado) o `quickshell` (nativo). Si faltan requisitos de swaylock, se intenta el nativo disponible; con `quickshell`, swaylock sirve de respaldo. Consulta [los requisitos de bloqueo](docs/INSTALACION.md#backend-de-bloqueo).
- `bar.position` permite colocar la barra arriba (`top`), a la derecha (`right`), abajo (`bottom`) o a la izquierda (`left`).
- `swayshellctl list` muestra el estado, la posición y las dependencias de los
  módulos.
- `swayshellctl enable <id>` y `swayshellctl disable <id>` cambian la activación
  de uno o varios módulos.
- `swayshellctl move <id> <sección>` cambia la posición de un módulo. También
  puedes [reordenarlo con el ratón](docs/MODULOS.md#reordenar-con-el-ratón).
- `swayshellctl appearance theme [nombre]` lista los temas disponibles y activa
  el tema elegido (consulta la [guía de temas](docs/TEMAS.md)).
- `swayshellctl apply` valida y aplica los cambios hechos en `config.json`.
- `swayshellctl module install <url-https|dir> [--enable] [--yes]` instala
  un módulo externo. `swayshellctl module update [id] [--yes]` actualiza
  módulos instalados desde Git. `swayshellctl module remove <id>` los elimina.
- `swayshellctl restart` reinicia el servicio de usuario.

## Módulos externos

Lee la [política de confianza y los riesgos reales](docs/MODULOS-EXTERNOS.md).
Los externos quedan desactivados hasta autorización explícita del contenido.

Puedes instalar módulos propios o de terceros en
`${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/modules/<id>` sin tocar los
módulos incluidos. La CLI valida el manifiesto y sus archivos dentro del
directorio origen, muestra los permisos declarados y pide confirmación antes de
copiar sin ejecutar código del módulo. El repositorio incluye una barra de
tareas de ejemplo en [examples/modules/taskbar](examples/modules/taskbar/module.json):

```sh
swayshellctl module install examples/modules/taskbar
swayshellctl module trust taskbar
swayshellctl enable taskbar
swayshellctl module remove taskbar
```

Para crear uno propio, ejecuta `swayshellctl module new saludo`, edita la
carpeta y compruébala con `swayshellctl module validate saludo`. Puedes
publicarla en Git e instalarla desde la URL HTTPS del repositorio.
Consulta [la guía para crear e instalar un módulo](docs/MODULOS.md#crear-e-instalar-un-módulo).

## Documentación

**Aplicaciones → Este equipo** abre `computer:///` en Thunar. También se abre
con `swayshellctl files` o **Super+E** cuando Sway deja libre ese atajo.
Si falta Thunar, la entrada permanece visible y la línea de estado indica el motivo.

En `eleven` y `crystalshell`, `swayshellctl task-view` o **Super+Tab** (si está
libre) abre la [vista de tareas](docs/TEMAS.md#vista-de-tareas).

Los temas de swayshell controlan tanto la paleta de colores como las formas de
la interfaz (radios de controles y paneles, grosor de borde, estilo de filas e
interruptores cuadrados o en píldora mediante la clave `shape`; consulta la
[guía de temas](docs/TEMAS.md) y [Diseño y arquitectura](docs/DISENO.md)). La paleta de swayshell
se aplica a GTK 3 y GTK 4 y cambia con el tema de Apariencia. Thunar abre en
vista de iconos, con la barra de menú oculta, la ruta y el buscador compactos y
una selección redondeada en el panel lateral. Los iconos siguen el modo:
swayshell usa Papirus-Dark en oscuro y Papirus en claro (el instalador incluye
Papirus y las miniaturas de `tumbler`), y los aplica también mediante `gsettings` cuando está disponible.
Si el tema incluye variantes de color, swayshell usa la más cercana al acento
mediante un tema de usuario que hereda de él. [Papirus Folders](https://github.com/PapirusDevelopmentTeam/papirus-folders)

- [Instalación, actualización, recuperación y desinstalación](docs/INSTALACION.md)
- [Menú de inicio, búsqueda y acciones de sesión](docs/STARTMENU.md)
- [Notificaciones nativas](docs/NOTIFICACIONES.md)
- [Teclas multimedia y capturas](docs/TECLAS.md)
- [Módulos, disposición, estilos y traducciones](docs/MODULOS.md)
- [Temas, esquema JSON e instalación de temas propios](docs/TEMAS.md)
- [Diseño y arquitectura de swayshell](docs/DISENO.md)
- [Integración continua y PR de parche](docs/CI.md)
- [Política de seguridad, reportes y versiones soportadas](SECURITY.md)
- [Historial de v0.1.8 a v0.1.80](CHANGELOG.md)
- [Cómo contribuir y ejecutar comprobaciones](CONTRIBUTING.md)
- [Arquitectura y flujo de datos](docs/ARQUITECTURA.md)
- [Modelo de amenazas y límites de los controles](docs/MODELO-AMENAZAS.md)
- [Recuperación, rollback y reinstalación](docs/RECUPERACION.md)
- [Canales de actualización y checkpoint](docs/ACTUALIZACIONES.md)
- [Confianza explícita para módulos externos](docs/MODULOS-EXTERNOS.md)
- [Auditoría histórica de seguridad](docs/AUDITORIA.md)

## Pruebas

Ejecuta las pruebas desde la raíz del repositorio.

```sh
python3 -m unittest discover -s tests/unit -t .
node tests/unit/layout.test.js
node tests/unit/drag.test.js
```

### Integración continua

Los flujos de trabajo en `.github/workflows/` validan cada cambio y ejecutan
revisiones semanales:

- `unit.yml`: pruebas unitarias de Python y validación de estado QML/JS.
- `security.yml`: detección de secretos con Gitleaks, reglas de seguridad de
  Python con Ruff (`--select S`), revisión de scripts shell con ShellCheck y
  control de términos prohibidos en el árbol.
- `osv.yml`: análisis de vulnerabilidades conocidas en dependencias mediante
  OSV-Scanner.
- `codeql.yml`: análisis estático de seguridad sobre el código Python con CodeQL.
- `.github/dependabot.yml`: mantiene actualizadas semanalmente las acciones de CI.

Todas las verificaciones se ejecutan siempre en todos los PR, independientemente
de sus etiquetas, y en los `push` a `main`. Consulta [la guía de CI](docs/CI.md)
para conocer las comprobaciones.

## Licencia

swayshell se distribuye bajo la [licencia MIT](LICENSE).
