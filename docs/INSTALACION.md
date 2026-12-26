# Instalar swayshell en Fedora

## Instalación rápida

Requisito: Fedora con `git`. Copia y pega este único bloque en una terminal
dentro de tu sesión gráfica:

```sh
git clone --depth 1 https://github.com/gsus67/swayshell.git ~/.local/share/swayshell-src && ~/.local/share/swayshell-src/scripts/install.sh
```

El comando no fija ninguna versión: instala siempre la última del repositorio
oficial. Sin `--branch`, `git clone` deja la copia en la rama `main` siguiendo
al origen, así que el menú y `scripts/bootstrap.sh` pueden actualizarla.

1. El instalador pide la contraseña de `sudo` en la terminal e instala lo mínimo.
2. Abre una ventana gráfica donde eliges idioma, tema, módulos y paquetes
   opcionales, y muestra el avance.
3. Al terminar, cierra la sesión y entra con Sway. La copia queda en
   `~/.local/share/swayshell-src`, así que las actualizaciones desde el menú
   siguen disponibles. Si esa copia se hizo antes con `--branch vX.Y.Z`, queda
   en una etiqueta sin rama: el instalador crea en ella la rama local `main`
   (sin tocar los archivos) para que el menú y `scripts/bootstrap.sh` puedan
   actualizarla. Antes de crear la rama, el instalador comprueba la copia sin
   aplicar tu configuración de Git y, en estos casos, no la toca y solo avisa:
   si `.git/HEAD` no se puede leer o está vacío; si `.git/config` falta, es un
   enlace o tiene ajustes que la actualización del menú no admite; o si
   existen `.git/info/attributes`, `.git/info/grafts` o `.git/commondir`. Si
   la actualización del menú o `scripts/bootstrap.sh` la rechazan después,
   vuelve a clonarla. Si no puede crear la rama, avisa con los comandos para
   hacerlo a mano.

Para fijar una versión publicada, con comprobación de checksum y firmas, usa la
instalación verificada de abajo. La
[Política de actualizaciones y rollback](ACTUALIZACIONES.md) explica cómo elegir
canal y recuperar la última versión funcional. Para la integración de
aplicaciones, la compartición de pantalla y el desbloqueo del llavero, consulta
[Portales y llavero en Sway](PORTALES.md).

El instalador enlaza `swayshellctl` en `~/.local/bin`, habilita la unidad de
usuario `swayshell.service` y añade a la configuración personal de Sway el
bloque que la inicia con el entorno de la sesión. Las instalaciones nuevas
arrancan con el fondo de pantalla predeterminado y una barra opaca. A la
izquierda están el menú de inicio y los espacios de trabajo, en el centro el
brillo, la luz nocturna y el reloj, y a la derecha CPU, memoria, Bluetooth,
red, audio y batería. El brillo y la batería aparecen cuando el equipo
dispone de ellos. Vuelve a ejecutar el instalador después de actualizar el
repositorio local. El comando antiguo `sway-barctl` sigue disponible como alias
de `swayshellctl`.

## Instalación verificada (firmas)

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
por avance rápido desde el origen oficial según el canal de
[actualizaciones](ACTUALIZACIONES.md) (`stable` por defecto: hasta el último
release publicado; `main` solo si lo eliges), con la copia limpia. Solo ese flujo
requiere Git y mantiene disponible la actualización desde el menú.
La actualización de una copia Git existente no verifica el digest SHA-256 ni
firmas de releases o commits: confía en la copia Git local y en el remoto
oficial mediante TLS. Por eso, con una copia Git el bootstrap rechaza
`--release` (y la variable `SWAYSHELL_RELEASE`), `--require-signature` y
`--allow-unsigned` sin tocar nada: ejecútalo sin ellos para actualizarla. Las
comprobaciones de checksum y firma descritas aquí se aplican solo al flujo de
releases; para pasar de una copia Git a un release, consulta
[Volver a un release anterior](#volver-a-un-release-anterior).
Para actualizar una instalación de release, repite el procedimiento con la
nueva etiqueta. La actualización del menú requiere una copia Git y no se
aplica al árbol extraído de un release.

El bootstrap consulta las firmas publicadas aunque falte el verificador:
si hay firma y falta `minisign` o `gpg`, aborta. `--allow-unsigned` permite
omitir explícitamente ese caso; no permite firmas inválidas ni errores de red.
`--require-signature` exige una firma verificada incluso ante un 404 y tiene
prioridad sobre `--allow-unsigned`. SHA256SUMS del mismo origen solo detecta
corrupción; no autentica el release.

### Instalar desde archivos locales

Cuando el tarball y su `SHA256SUMS` ya están en el equipo (los deja la ISO de
swayshell en `/usr/share/swayshell`), el bootstrap los instala sin red:

```bash
bash scripts/bootstrap.sh --from-file swayshell-vX.Y.Z.tar.gz --sums SHA256SUMS
```

- Las dos opciones van juntas y el tarball se llama `swayshell-ETIQUETA.tar.gz`;
  ambos deben ser archivos regulares, no enlaces.
- No descarga nada ni consulta firmas: trabaja sobre copias privadas, comprueba
  el SHA-256 de esa copia y aplica la misma extracción segura que un release
  descargado. Un tarball alterado se rechaza antes de extraer nada. Como el
  `SHA256SUMS` viene del mismo medio, solo detecta corrupción; no autentica el
  release.
- No se combina con `--release`, `SWAYSHELL_RELEASE`, `--allow-unsigned` ni
  `--require-signature`, ni se admite sobre una copia Git existente.
- Es idempotente (un árbol idéntico se conserva) y, como el resto del bootstrap,
  se niega a ejecutarse como root.

En el primer inicio de sesión en `tty1` de un usuario que no tiene swayshell
instalado, `/etc/profile.d/swayshell-primer-inicio.sh` pregunta si instalarlo y
ejecuta esa orden con el usuario. Una respuesta negativa se recuerda en
`~/.local/state/swayshell/primer-inicio-omitido` y no se vuelve a preguntar.
Solo cuenta como instalado lo que deja la marca
`~/.local/state/swayshell/instalacion-completa`, que `install.sh` escribe como
último paso: el bootstrap publica `~/.local/share/swayshell-src` antes de
ejecutar `install.sh`, así que si la instalación falla o se interrumpe esa copia
queda sin la marca, el aviso lo dice y se ofrece de nuevo en el siguiente inicio
de sesión (una copia Git o un enlace en `swayshell-src` no se tocan: el
bootstrap los rechaza).

## Instalar desde la ISO

swayshell no publica ninguna ISO ni descarga la de Fedora por ti. Si quieres
instalar desde una ISO, la creas tú en tu propio equipo con
`scripts/build-iso.sh`, a partir de la ISO oficial de instalación de Fedora que
descargas tú. La ISO resultante es solo para tu uso: no la redistribuyas ni la
subas a ningún sitio.

Necesitas, en Fedora y con tu usuario normal (el script se niega a ejecutarse
como root), `git`, las claves de Fedora del sistema (paquete `fedora-gpg-keys`)
y, de los repositorios oficiales de Fedora, `lorax` (da `mkksiso`),
`pykickstart` (da `ksvalidator`), `xorriso` y `mtools` (dan `xorriso`, `mcopy` y
`mtype`, que escriben la imagen de arranque UEFI sin montar nada ni usar root) e
`isomd5sum` (da `implantisomd5` y `checkisomd5`, para la suma MD5 con la que la
entrada de arranque por defecto comprueba el medio), más `sfdisk` y `dd` (de
`util-linux` y `coreutils`, que ya vienen con Fedora). El equipo en que la
creas debe tener la misma versión de Fedora que la ISO o una más nueva: si es
más antigua, `ksvalidator` y las claves del sistema no conocen la versión de la
ISO y el script se detiene; actualiza antes `fedora-gpg-keys`, `pykickstart` y
`lorax`, o crea la ISO en un equipo con esa versión. Hacen falta unas cuatro
veces el tamaño de la ISO de Fedora libres en el directorio de salida: el script
trabaja allí (en una carpeta oculta que borra al terminar) y no en `/tmp`, que
suele estar en memoria. El espacio libre no se comprueba: si falta, el script
falla al escribir y no deja nada. Ese directorio debe estar en un sistema de
archivos que admita enlaces duros (no FAT ni exFAT, como el de muchos USB). El
script no descarga nada. Al empezar comprueba que ese directorio admite enlaces
duros: primero lee `VERSION` y mira el estado de git, luego crea su carpeta de
trabajo allí y prueba un enlace duro, antes de copiar la ISO, `CHECKSUM` o el
kickstart. Si no los admite, se detiene y te pide otro directorio con
`--output`.

1. En la web oficial de Fedora, descarga en una carpeta vacía, sin cambiarles el
   nombre, la ISO de instalación (netinst) de la edición Server o Everything
   ([descargas de Fedora Server](https://fedoraproject.org/server/download)) y
   el archivo `CHECKSUM` de esa misma versión y arquitectura (enlace de
   verificación de la misma página, o
   [fedoraproject.org/security](https://fedoraproject.org/security)).
2. Clona swayshell en la etiqueta del release que quieres (`vX.Y.Z`; sin
   `--branch` obtendrías el último commit de `main`, que no es un release,
   aunque la ISO lleve el nombre de la versión) y crea la ISO con las rutas de
   esos dos archivos:

   ```sh
   git clone --depth 1 --branch vX.Y.Z https://github.com/gsus67/swayshell.git
   cd swayshell
   bash scripts/build-iso.sh --iso RUTA/Fedora-Everything-netinst-x86_64-VERSION-N.iso \
     --checksum RUTA/Fedora-Everything-VERSION-N-x86_64-CHECKSUM --output RUTA
   ```

   El script no usa la red. Antes de tocar la ISO comprueba que `CHECKSUM` es un
   único mensaje firmado con una clave de Fedora del sistema y que la suma
   SHA-256 de la ISO es la que ese archivo firmado da; si algo no coincide,
   termina con error y no deja nada. El contenido de swayshell sale de ese clon
   (lo confirmado en `HEAD`, sin cambios pendientes). El kickstart se pasa a
   `mkksiso` como una copia privada llamada `ks.cfg`, porque `mkksiso` escribe
   en los menús `inst.ks=hd:LABEL=ETIQUETA:/` seguido del nombre del archivo que
   recibe. `mkksiso` corre siempre con `--skip-mkefiboot`: `mkefiboot` necesita
   root antes de `lorax` 46.3, y así el resultado es el mismo con cualquier
   versión. Por eso `mkksiso` no edita la imagen de arranque UEFI: el script la
   saca de la ISO, le copia los menús UEFI ya editados (con `mtools` en un
   entorno fijo: `HOME` apunta a un directorio vacío de la carpeta de trabajo,
   así que no lee el `~/.mtoolsrc` del usuario, y no hay comprobación de
   sectores por pista) y escribe la ISO de nuevo. Dónde está esa imagen depende
   de la arquitectura: en x86_64 es la partición EFI añadida (la 2), que no es
   un archivo del árbol de la ISO, y se escribe con `-boot_image any replay` y,
   después, `-append_partition`; en aarch64 es el archivo `images/efiboot.img`
   del árbol y se escribe con `-map` antes de ese `replay`. Si el script no
   reconoce el formato (falta la partición, no es una partición EFI o no cabe en
   el archivo), se detiene. Antes de publicarla vuelve a leer la ISO final en el
   mismo sitio y comprueba que la imagen UEFI es la editada y lleva sus menús, y
   que los menús de arranque UEFI (y BIOS, en x86_64) de la ISO final llevan
   `inst.ks=hd:LABEL` (si no, arrancaría sin el kickstart). Esa segunda
   escritura no conserva la suma MD5 del medio: `mkksiso` corre con
   `--no-md5sum` y el script la implanta con `implantisomd5 --force` en la ISO
   final, después del último `xorriso` y antes de comprobar nada, y la verifica
   con `checkisomd5` sobre ese mismo archivo (sin ella, la entrada por defecto
   de los menús, «Test this media & install», no podría comprobar el medio y
   abortaría); si algo falla, no deja nada. Deja
   `swayshell-vX.Y.Z-ARQUITECTURA.iso` en el directorio de salida y no
   sobrescribe una ISO que ya exista, tampoco una que aparezca mientras se crea.
3. Graba la ISO en un soporte y arranca desde él. Anaconda sigue preguntando el
   idioma, el disco y la cuenta de usuario: el kickstart no fija contraseñas,
   claves SSH ni particiones, y deja SELinux y el cortafuegos activos. SSH queda
   cerrado: el cortafuegos no permite el servicio `ssh` y `sshd` no se activa;
   quien lo quiera lo activa después, a propósito.
4. Los paquetes se instalan por la red desde los repositorios oficiales de
   Fedora: el de la versión (`url --metalink`, el origen de la instalación) y
   `updates`. Al terminar, el sistema deja el tarball del repositorio y su
   `SHA256SUMS` en `/usr/share/swayshell`; si no encuentra el soporte de la ISO,
   la instalación falla en lugar de seguir sin ellos.
5. En el primer inicio de sesión en `tty1`, swayshell pregunta si instalarse
   para ese usuario con [`--from-file`](#instalar-desde-archivos-locales), sin
   descargar nada.

`SHA256SUMS` solo detecta corrupción: lo genera el propio script y viaja en la
misma ISO. El `%post` del kickstart aún no se ha probado en una instalación
completa real: pruébala antes en una máquina virtual, dos veces, arrancando en
modo BIOS y en modo UEFI (QEMU con OVMF). En las dos debe aparecer el kickstart
aplicado (repositorios oficiales de Fedora, SELinux y cortafuegos activos) y
`/run/install/repo` debe existir durante `%post --nochroot`. La instalación
directa descrita arriba sigue disponible y no depende de la ISO.

## Volver a un release anterior

Este procedimiento solo sirve desde `v0.1.16`: los releases anteriores
(`v0.1.0-beta.1` a `v0.1.15`) no tienen tarball ni `SHA256SUMS`.

Si `swayshell-src` es el árbol extraído de un release (no contiene `.git`),
repite la [instalación verificada](#instalación-verificada-firmas) con la
etiqueta anterior.

Si es una copia Git, el bootstrap no retrocede ni acepta `--release`: hay que
apartar la copia, que se conserva con tus cambios locales. Sustituye `vX.Y.Z` y
ejecuta esto en una carpeta vacía. Primero descarga y comprueba el release; la
copia solo se aparta si todo lo anterior termina bien, justo antes del
bootstrap:

```sh
release=vX.Y.Z
base=https://github.com/gsus67/swayshell/releases/download/$release
curl --fail --location --proto '=https' --proto-redir '=https' -o "swayshell-$release.tar.gz" "$base/swayshell-$release.tar.gz" &&
  curl --fail --location --proto '=https' --proto-redir '=https' -o SHA256SUMS "$base/SHA256SUMS" &&
  sha256sum --check SHA256SUMS &&
  tar --extract --gzip --file "swayshell-$release.tar.gz" &&
  mv -T ~/.local/share/swayshell-src ~/.local/share/swayshell-src.git-copy &&
  bash swayshell/scripts/bootstrap.sh --release "$release"
```

Si falla la descarga, la comprobación, la extracción o el propio `mv`, la copia
sigue en su ruta. Si falla el bootstrap, devuélvela; cuando ya haya creado
`swayshell-src` (por ejemplo, si falla el instalador), estas órdenes apartan
antes ese árbol:

```sh
src=~/.local/share/swayshell-src
[ ! -e "$src" ] || mv -T "$src" "$src.failed-release"
[ -e "$src" ] || mv -T "$src.git-copy" "$src"
```

Si el instalador del release llegó a ejecutarse, ejecuta después
`~/.local/share/swayshell-src/scripts/install.sh` desde la copia recuperada.

El release instalado no se actualiza desde el menú. Para deshacer solo la última
actualización hecha desde el menú sin dejar de usar Git, consulta la
[Política de actualizaciones y rollback](ACTUALIZACIONES.md).

## Checksums y firmas de releases

El workflow `release.yml` se ejecuta al publicar una etiqueta `v*`. Genera
el tarball desde ese commit con `git archive`, calcula `sha256sum` y publica
el tarball y `SHA256SUMS` como assets del mismo release. No publica ninguna ISO
(véase [Instalar desde la ISO](#instalar-desde-la-iso)): quien la quiera la crea
en su equipo. No reemplaces assets de un release publicado: corrige mediante
una etiqueta nueva. Las acciones están fijadas por SHA y solo el trabajo de
publicación tiene escritura.

SHA-256 detecta corrupción; descargar el resumen del mismo origen requiere
confiar en ese origen. Para autenticarlo, el responsable puede firmar
`SHA256SUMS` fuera del repositorio con una clave privada protegida:

```sh
minisign -Sm SHA256SUMS -s /ruta/privada/release.key
# Alternativa con un llavero privado externo:
gpg --armor --detach-sign SHA256SUMS
```

Publica `SHA256SUMS.minisig` o `SHA256SUMS.asc` como asset adicional. Distribuye
la clave pública y su huella por un canal independiente de los assets; nunca
incluyas claves privadas en el repositorio ni en el tarball. Antes de extraer
el tarball inicial, descarga la firma disponible y verifica `SHA256SUMS` con
`minisign -Vm SHA256SUMS -P "$SWAYSHELL_MINISIGN_KEY"` o con
`gpg --batch --no-default-keyring --keyring "$SWAYSHELL_GPG_KEYRING" --verify SHA256SUMS.asc SHA256SUMS`.
Las variables deben contener una clave pública previamente confiada o la
ruta absoluta a un llavero público confiado, respectivamente.

El bootstrap consulta ambas firmas y exige la clave pública de confianza si
hay verificador. Un fallo de verificación o de transporte aborta; un 404
solo se acepta sin `--require-signature`. Sin firmas publicadas, muestra la
advertencia de SHA-256. La firma no sustituye la comparación del checksum.

Extrae en una carpeta privada hermana de `swayshell-src`, en el mismo sistema
de ficheros. Publica el árbol mediante renombrado y conserva cualquier destino
previo que no sea Git como `swayshell-src.previous.<fecha>` (con sufijo numérico
si coincide la fecha), mostrando su ruta para que puedas revisarlo y retirarlo.
Las instalaciones idénticas conservan el árbol; las copias Git existentes se actualizan en su sitio y nunca se sustituyen por un release.
HOME vacío, inexistente o raíz (`/`) se rechaza antes de resolver destinos.
Los enlaces de configuración dentro de HOME están permitidos: se muestra su
destino resuelto. Los padres que redirigen fuera de HOME se rechazan antes
de escribir.

El instalador comprueba `quickshell`, `sway`, `swaybg`, `foot`, `python3`,
`python3-gobject-base` y `glib2`. En Arch los tres últimos son los paquetes
`python`, `python-gobject` y `glib2`.
Git se pide solo al instalar o actualizar desde una copia Git.
El bootstrap y el instalador abren el gestor de paquetes en una ventana
flotante cuando pueden usar `foot` y `swaymsg` en una sesión activa de Sway.
Si la ventana flotante no está disponible, usan el terminal interactivo actual.
Sin ninguna de esas opciones, se omite la instalación de paquetes incluso
con `--yes`.
swayshell requiere Python 3.11 o posterior y un gestor de usuario de systemd.

Sin Python 3.11 el instalador no puede cargar los catálogos de idioma y muestra
sus mensajes (dependencias que faltan, preguntas de instalación, uso, opción
desconocida, Python necesario y negativa a ejecutarse como root) con los textos
en español e inglés escritos en `scripts/install.sh`. El idioma lo decide la
primera de estas variables que tenga valor: `LC_ALL`, `LC_MESSAGES` y `LANG`
(en ese orden). Si su valor es `en`, `en_XX`, `en-XX`, `en.codificación` o
`en@modificador`, el instalador habla inglés; con cualquier otro valor, o si
ninguna está definida, habla español. `LANGUAGE` se ignora.

Con Python 3.11 la regla es la misma, de modo que los mensajes no cambian de
idioma cuando Python pasa a estar disponible: manda el `lang` de `config.json` si
fija `es` o `en`, y en cualquier otro caso (el archivo no existe, no se puede leer,
está dañado o `lang` falta o tiene otro valor, como `fr`) se usa el idioma del
sistema descrito arriba. Es la única regla de idioma para todo lo que se ejecuta
sin una configuración legible: instalador, ventana, `swayshellctl`, `sway-barctl`,
herramientas de la shell, aviso de modo seguro y notificaciones de la captura de
pantalla, del lanzador de programas `.exe` (`run-exe.sh`) y del manejador de `.exe`.
`scripts/bootstrap.sh` aplica la misma regla, incluido `en@modificador`.

**`config.json` dañado** significa que no se puede usar como configuración: no es
un archivo regular (un directorio, un enlace roto), no es JSON válido ni UTF-8, no
es un objeto, es demasiado profundo, repite una clave o contiene un número fuera de
rango (por ejemplo `1e999`). Estos dos últimos casos son JSON sintácticamente
válido, pero se descarta el archivo entero, también su `lang`. Un archivo que sí es
un objeto JSON legible con otros campos incorrectos no se considera dañado para el
idioma: si fija `es` o `en`, ese idioma se usa. Pero `swayshellctl` se niega a
modificarlo, así que las opciones de idioma, tema y módulos de la ventana no se
aplican, el instalador avisa («No se pudo aplicar una de las opciones elegidas») y
el archivo se conserva tal cual. Corrígelo y cambia esas opciones después en Ajustes.

Con `config.json` dañado el instalador no lo repara ni lo sustituye, y lo trata
como si no fijara idioma:

- Sin ventana, los mensajes y la siembra de las aplicaciones predeterminadas usan
  el idioma del sistema.
- Con ventana, los mensajes parten del idioma del sistema, que la ventana marca de
  entrada. La siembra usa el idioma elegido en la ventana, aunque
  `swayshellctl set lang` falle y no quede guardado.
- La shell (barra, paneles y ajustes) usa el `lang` del `resolved.json` vigente,
  que no se toca mientras sea válido.
- Si hay que reconstruir `resolved.json` y `config.json` sigue dañado, la shell
  arranca en modo seguro (véase «Recuperación de la configuración»). Su aviso de
  arranque y sus textos usan el `lang` que fije un `config.json` que sea JSON
  válido, o el idioma del sistema si no hay ninguno.
- `swayshellctl`, `sway-barctl` y las herramientas de la shell usan la misma
  regla. La excepción es `swayshellctl set lang X`: escribe todos sus mensajes,
  errores incluidos, en `X`, que es el idioma que el instalador le pasa con el
  elegido en la ventana.

La shell en ejecución sigue la misma regla cuando `config.json` no existe o es
un objeto válido sin `lang`: al escribir `resolved.json` (`swayshellctl apply`)
se guarda el idioma del sistema, no el `es` de `config/config.default.json`, que
ya no decide. Un `lang` inválido en `config.json` (por ejemplo `fr`) cuenta
igual que si faltara: también da el idioma del sistema, no `es`, tanto al
validar como al resolver la configuración. Se calcula solo al aplicar la
configuración, leyendo las variables de entorno; no hay sondeos al arrancar.
Para fijar un idioma, `swayshellctl set lang es` o `swayshellctl set lang en`.

El instalador incluye siempre `bubblewrap` (`bwrap`) e `icoutils` (`icotool` y
`wrestool`) en la confirmación general de dependencias. Se usan para extraer
los iconos de programas de Windows en un entorno aislado. Si falta algún
paquete en los repositorios, el instalador avisa y continúa.

En esa misma confirmación van los iconos Papirus (`papirus-icon-theme`) y
`tumbler` (miniaturas de las carpetas): vienen con swayshell y no forman parte
de los grupos opcionales. Si un repositorio no los tiene, el instalador avisa y
continúa.

El instalador ofrece por separado las fuentes (`cascadia-mono-nf-fonts`,
`google-noto-sans-symbols-2-fonts` y `google-noto-color-emoji-fonts` en Fedora).
Para los símbolos Unicode, cualquiera de `Noto Sans Symbols 2`, `Symbola` o
`DejaVu Sans` cubre el requisito. La fuente de texto predeterminada de los temas
`retro-terminal` y `cielo` (`JetBrainsMono Nerd Font`) no está en los repositorios oficiales de Fedora y el
instalador no la ofrece: si no la instalas tú, el texto usa otra fuente del
sistema y los iconos usan la familia Nerd que haya, por ejemplo la
familia NF de `cascadia-mono-nf-fonts` (`Cascadia Mono NF`; `fc-list : family`
muestra el nombre exacto). Para fijar esa familia como
texto, elígela en **Inicio → Apariencia → Fuentes**.
También ofrece Chromium (si falta un
navegador compatible), Flatpak, btop, BlueZ, luz nocturna (`gammastep` si faltan
`wlsunset` y `gammastep`), fastfetch, fzf, el grupo Thunar y GVfs,
y las aplicaciones predeterminadas Mousepad, imv y mpv.
También ofrece `fuzzel` como lanzador de emergencia opcional (paquete `fuzzel`
en Fedora y Arch).

El grupo de Thunar ofrece además tres complementos opcionales con la misma
confirmación: `thunar-archive-plugin`
(comprimir y extraer archivos desde el gestor), `file-roller` (el gestor de
archivos comprimidos que necesita ese complemento) y `gvfs-smb` (carpetas de red
y NAS). Los nombres de paquete coinciden en las dos distribuciones soportadas y
ninguno se instala sin confirmación: solo se añaden a la transacción del grupo
cuando faltan. La instalación no personaliza Thunar; para añadir la acción
personalizada «Abrir terminal aquí» basta con crear `~/.config/Thunar/uca.xml`
con el comando `foot -D %f`, y ese archivo no lo toca ni lo genera el
instalador.

También ofrece, en grupos con su propia confirmación, las herramientas que
el shell ejecuta para que cada función esté disponible (los nombres de paquete
son los de Fedora y Arch):

| Grupo | Paquetes | Función |
|---|---|---|
| Punto de acceso | `qrencode`, `wl-clipboard` | QR y copia de los datos del hotspot |
| Red | `NetworkManager`/`networkmanager`, `curl`, `iputils` | Wi-Fi, test de velocidad y latencia |
| VPN | `wireguard-tools` | WireGuard |
| Cortafuegos | `firewalld`, `iproute` (Fedora) o `iproute2` (Arch) | Panel del cortafuegos (en Arch también vale `ufw`) y lista de conexiones (`ss`) |
| Controladores y firmware | `pciutils`, `fwupd` | Entradas del menú de inicio |
| Energía y brillo | `power-profiles-daemon` (no se ofrece si está `tuned-ppd`), `brightnessctl`, `ddcutil` | Perfiles de energía y brillo; `ddcutil` da el brillo de los monitores externos (DDC/CI) en el panel de pantallas; tras instalarlo, reinicia el equipo (el módulo `i2c-dev` y el permiso sobre los buses de la tarjeta de vídeo se aplican al reiniciar) |
| Audio | `pipewire`, `wireplumber`, `pulseaudio-utils` (Fedora) o `libpulse` (Arch) | Volumen, dispositivos y puertos (`pactl`) |
| Privilegios | `polkit`, `systemd-udev` (Fedora) o `systemd` (Arch) | `pkexec` y regla udev del dispositivo Corsair |
| Bloqueo | `swaylock`, `swayidle`, `procps-ng` | Pantalla de bloqueo |
| Máquina virtual de Windows | `podman` | Necesario para la máquina virtual de Windows; el instalador no descarga la imagen ni crea la máquina |
| Capturas | `grim`, `slurp` | Capturas de pantalla completa y de regiones |
| Discos | `util-linux`, `udisks2`, `xdg-utils` | Consultar, montar y abrir discos (`lsblk`, `findmnt`, `mount`, `udisksctl`, `xdg-open`) |
| Notificaciones | `libnotify` | Notificaciones de escritorio de las tareas de mantenimiento (`notify-send`) |
| Escritorio | `xdg-utils`, `glib2`, `desktop-file-utils` y, en Fedora, `xdg-desktop-portal`, `xdg-desktop-portal-wlr`, `xdg-desktop-portal-gtk`, `gnome-keyring` y `libsecret` | Aplicaciones predeterminadas, lanzamiento de aplicaciones, apariencia, programas de Windows, portales y llavero |

### Instalador gráfico

`scripts/install.sh` sigue siendo quien instala; la ventana es opcional. Se abre
solo con `WAYLAND_DISPLAY`, `XDG_RUNTIME_DIR`, `sudo`, la entrada y la salida de
errores conectadas a una terminal, sin `--yes`, `--dry-run` ni `--uninstall`.

1. `sudo -v` pide la contraseña en la terminal. swayshell no la lee, no la guarda
   y no la teclea. Después se instalan `quickshell` y `python3` si faltan.
2. La ventana pregunta idioma, tema, módulos, paquetes opcionales y, sin gestor
   de inicio de sesión, si Sway arranca al entrar en la consola. «Instalar»
   confirma también las dependencias obligatorias. Sin respuesta en 10 minutos se
   usan los valores por defecto; «Cancelar» termina sin instalar.
3. Los paquetes elegidos y los archivos se instalan como en modo texto. Si `sudo`
   caduca, la ventana pide que escribas la contraseña en la terminal.
4. Idioma, tema y módulos se aplican al final con `swayshellctl set lang`,
   `appearance theme`, `enable` y `disable`.

La ventana sigue el tamaño del texto de la interfaz (`textScale`, véase
`docs/TEMAS.md`, «Tamaño del texto»): lo lee del `config.json` que ya exista
(solo lectura, sin sondeos) y escala sus textos, botones y tamaño, sin pasar de
la pantalla más pequeña. En una primera instalación, o si `config.json` no lo
declara, se ve como siempre (100 %).

La comunicación es por archivos (`state.json`, `answers.json`) en un directorio
privado bajo `XDG_RUNTIME_DIR`, que se borra al terminar; no hay sockets ni red.
La salida queda además en
`${XDG_STATE_HOME:-$HOME/.local/state}/swayshell/install.log` (permisos 0600).
El registro no se trunca: cada instalación añade al final una cabecera con la
fecha y su salida, así que conservas la de las ejecuciones anteriores. Si pasa
de 1 MiB, la siguiente ejecución lo mueve a `install.log.1` (sustituye al que
hubiera) y empieza uno nuevo; si `install.log` es un enlace, no se sigue.
`swayshellctl installer-preview` abre la ventana con datos de demostración.

### Backend de bloqueo

En `${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/config.json`, `lock.backend`
acepta `"swaylock"` (primario y predeterminado) o `"quickshell"` (nativo):

```json
{"lock": {"backend": "swaylock"}}
```

Aplica el cambio con `swayshellctl apply`. `swayshellctl lock` usa swaylock
con `pgrep`, `systemd-run` y el entorno de sesión (`WAYLAND_DISPLAY` y
`SWAYSOCK`). Si falta alguno de esos requisitos, intenta el bloqueo nativo
si está disponible. Con `"quickshell"`, intenta primero el nativo y recurre a
swaylock si el shell no llega a pedir el bloqueo. El nativo requiere una instancia
de Quickshell con `WlSessionLock` y, para autenticar, `systemd-run` y `unix_chkpwd`
(cuentas locales `pam_unix`); si faltan, intenta swaylock y, cuando este falla o no
termina en 3 segundos, bloquea igualmente sin poder verificar la contraseña. Solo
queda sin bloquear si Sway rechaza además ese bloqueo y swaylock vuelve a fallar.
Cuando `swayshellctl lock` pide el bloqueo al shell, solo espera su confirmación
hasta unos 3 segundos (el plazo de la comprobación de herramientas del primer bloqueo,
2, más 1 de margen; termina en cuanto el shell lo confirma y solo agota el plazo si no
llega a confirmarlo). Si la comprobación y el respaldo
agotan sus plazos, ese primer bloqueo puede tardar 5 segundos (2 de comprobación y
3 de respaldo). Si entretanto swaylock
tampoco puede actuar, la orden devuelve un error aunque el shell bloquee la sesión
después. Si el shell tarda más de ese margen en lanzar su respaldo, la orden y el
shell pueden lanzar `swaylock` a la vez: el segundo en lanzarse no puede bloquear
porque la sesión ya lo está. Solo si ese segundo es el de la orden, esta puede
devolver un error aunque la sesión esté bloqueada; si es el del shell, la orden
bloquea y termina bien. Consulta [Energía](STARTMENU.md#energía).

El instalador no activa ni inicia servicios del sistema (NetworkManager,
firewalld, fwupd, power-profiles-daemon): solo instala los paquetes. Si un
paquete no se instala, las funciones que lo necesitan quedan deshabilitadas y
el instalador avisa de `qrencode`, `wl-copy`, `fwupdmgr` y `lspci` como último
recurso. La shell trae su agente de polkit integrado (módulo
`Quickshell.Services.Polkit` de Quickshell) y muestra su propia ventana de
contraseña al pedir autorización; si la sesión ya tiene otro agente, se deja ese
agente y se usa el ya registrado. La shell informa una vez si no pudo registrar
el suyo, sin asumir la causa del fallo. Puedes rechazar
cualquiera y continuar. Intro acepta cada propuesta de instalación (`[S/n]`). El
fin de entrada o la ausencia de terminal interactiva cancela la propuesta.
El instalador muestra el comando antes de
ejecutarlo y usa los repositorios verificados del sistema. Para registrar
las aplicaciones predeterminadas usa el idioma configurado en swayshell,
luego `LANG` y, si ese idioma no está disponible, español.

**mise** es una dependencia. Si falta, el instalador interactivo de terminal la
ofrece en una terminal flotante cuando hay una sesión de Sway. En los demás
casos (fuera de Sway, con `--yes` o desde la ventana del instalador) solo avisa:
instálala desde **Instalar → Desarrollo → mise**. La terminal muestra los
comandos y espera confirmación. swayshell no la busca ni la propone al
arrancar.

Las entradas de **Instalar** ofrecen las dependencias que falten. Si hace
falta preparar Flatpak o Flathub, pulsa **Actualizar** en su ventana para ver
el catálogo. **Actualizar swayshell** requiere una copia Git del repositorio
oficial. Primero consulta el repositorio y muestra, en el idioma configurado,
la lista de arreglos y cambios nuevos (viñetas breves, sin hashes ni
estadísticas de Git). Si el repositorio tiene etiquetas `vX.Y.Z`, indica la
versión instalada y la nueva (por ejemplo, «v0.1.57 → v0.1.60») y agrupa los
cambios por versión, de la más reciente a la más antigua; los cambios aún sin
versión aparecen aparte. Sin etiquetas muestra la lista sin agrupar. Muestra
hasta 60 cambios y resume el resto con «y N más». Si no hay
cambios, avisa con «Ya estás al día» (con la versión actual, si la conoce) y termina.
Si los hay, pregunta «¿Actualizar ahora? [S/n]» antes de tocar nada: solo
«s», «sí», «y», «yes» o Intro aceptan; cualquier otra respuesta o el fin de
entrada cancelan sin modificar la copia. Al aceptar, muestra los comandos,
actualiza y se reinicia. Un fallo al listar los cambios no impide actualizar:
se avisa y se pregunta igualmente. Si la actualización termina correctamente o
swayshell ya está al día, la misma terminal ofrece instalar las herramientas
de iconos que falten.

Para scripts o tareas programadas que no deban esperar confirmación, ejecuta
desde la raíz de la copia `PYTHONPATH=lib python3 -m swayshell.shell_update --yes`.
También puedes indicar la ruta de otra copia como argumento. `--yes` aplica la actualización sin preguntar, mostrando igualmente
la lista de cambios. Un fallo o una cancelación devuelve un código distinto de cero.

Para automatizar la instalación, pasa `--yes`. Para previsualizar el bootstrap
sin actualizar ni descargar la copia, pasa `--dry-run`: sin copia Git,
`bash scripts/bootstrap.sh --release vX.Y.Z --dry-run`; con una copia Git,
`bash scripts/bootstrap.sh --dry-run` (lee y valida `updateChannel` e indica el
canal y el destino, sin consultar la red).
Desde una copia local, `scripts/install.sh --dry-run` muestra los paquetes
faltantes y los cambios de configuración previstos.

Para instalar desde una copia ya descargada, ejecuta desde su raíz:

```sh
scripts/install.sh --dry-run
scripts/install.sh
```

Los módulos declaran sus propios paquetes y `swayshellctl list` indica los que
faltan.

El instalador crea `swayshell/` y `swayshell/modules/` en
`${XDG_CONFIG_HOME:-$HOME/.config}` si faltan. El enlace `swayshell/app` apunta
a este repositorio. Mantenlo en su ubicación y añade `~/.local/bin`
a tu `PATH` si aún falta para ejecutar `swayshellctl` por su nombre.

Antes de escribir, el instalador comprueba que la configuración, el estado, la
caché y los datos (`${XDG_DATA_HOME:-$HOME/.local/share}`, donde el controlador
de programas de Windows registra su lanzador y su generador de miniaturas) no
resuelvan fuera de `HOME`; si alguno lo hace, se detiene sin escribir nada. Los
enlaces que apuntan dentro de `HOME` se admiten.

El autoarranque usa un bloque marcado en `~/.config/sway/config` (o en
`$XDG_CONFIG_HOME/sway/config`). Si existe el archivo prioritario
`~/.sway/config`, el instalador usa ese archivo. Si falta la configuración
de Sway, crea una con una base propia que define `Mod4`, foot y atajos para
abrir la terminal, gestionar ventanas, cambiar de espacio, recargar y salir.
Esta base incluye **Super+D** (`$mod+d`) para ejecutar fuzzel directamente,
incluso con swayshell parado. Si fuzzel no está instalado, el atajo no hace
nada y Sway sigue funcionando. Quien usa su propia configuración de Sway no
recibe este atajo; puede añadirlo manualmente:

```sway
bindsym $mod+d exec command -v fuzzel >/dev/null 2>&1 && exec fuzzel
```

El bloque gestionado añade **Super+E** para Archivos y **Ctrl+Mayús+Esc** para
el administrador de tareas cuando cada combinación está libre.
El fondo inicial es la imagen predeterminada de swayshell
(`assets/wallpapers/swayshell-maple-1.png`, en modo rellenar). Si usas una
configuración propia con un fondo ya definido, se respeta. Si inicias Sway con una
ruta personalizada mediante `--config`, haz que esa configuración incluya
el bloque instalado. La primera modificación de un archivo existente deja
una copia privada `config.swayshell.bak` junto a él.

El nuevo fondo de la barra y los módulos habilitados de serie se aplican
cuando falta `config.json`. Los archivos existentes conservan el fondo
transparente y la habilitación anterior para los valores que omiten.

El instalador comenta los bloques de nivel superior `bar { … }` y las
inclusiones directas de `/etc/sway/config` y `/etc/sway/config.d/*` en el
archivo personal con el prefijo `#swayshell-disabled# `. En el lugar de
`/etc/sway/config` carga la base propia para conservar los atajos esenciales
sin cargar la barra, el fondo y los procesos de arranque de la distribución.
Puedes usar `scripts/install.sh --keep-original-bar` para conservar o restaurar
estas directivas. El instalador avisa sobre órdenes personales `exec` o
`exec_always` que lanzan directamente `waybar`, `swaybar`, `eww` o `ags`.

El instalador habilita la unidad de usuario `swayshell.service` en
`sway-session.target`. El bloque importa `WAYLAND_DISPLAY` y `SWAYSOCK` a
systemd y arranca la unidad al entrar en Sway, también en sesiones que se
inician desde una consola. El bloque también publica el entorno de Sway
en D-Bus y systemd para que se puedan activar los portales. Si ambas variables
están definidas y `SWAYSOCK` apunta a un socket Unix, el instalador importa el
entorno, limpia el estado de fallo del servicio y lo inicia o lo reinicia si
ya está activo.
Después ejecuta `swaymsg reload`. Usa `--no-reload` para aplazar la recarga.
Cuando va a recargar, comprueba antes con `sway --validate` la configuración que
va a escribir (backend `headless` y renderizador `pixman`, solo para esa
comprobación). Si tiene errores, también los que ya hubiera, o no se puede
comprobar, se detiene sin instalar nada. Si el archivo ya escrito se rechaza,
restaura el archivo de Sway (salvo que haya cambiado mientras tanto) y avisa de
que la instalación quedó a medias. Si falla la comprobación previa a la recarga,
no recarga ni restaura y lo indica. Si Sway no puede arrancar para comprobar, no
culpa a la configuración: continúa y avisa.
El fondo y el apagado de pantalla cambiados desde una consola o por SSH, sin
`SWAYSOCK`, se guardan para la próxima sesión sin recargar nada.
Si Waybar sigue abierto en la sesión, el instalador avisa y puedes cerrarlo
manualmente.
Fuera de Sway, el instalador prepara el arranque para el siguiente inicio de
sesión. Con `--dry-run` muestra qué ocurriría sin escribir ni recargar Sway.

Quickshell emite `$I3SOCK is unset` al inicializar su integración IPC si se
ejecuta directamente sin esa variable. La unidad de usuario comprueba que
`SWAYSOCK` sea un socket Unix y lo pasa como `I3SOCK`. Para una ejecución
manual desde Sway, usa `I3SOCK="$SWAYSOCK" quickshell -p shell/shell.qml`.

En una terminal interactiva sin gestor gráfico activo, el instalador ofrece
arrancar Sway automáticamente al iniciar sesión en `tty1`. Intro y `s`
aceptan. `n`, el fin de entrada y la ejecución sin terminal omiten el cambio.
El bloque usa el perfil de entrada de Bash que corresponda (`~/.bash_profile`,
`~/.bash_login` o `~/.profile`), `~/.zprofile` en Zsh o `~/.profile` en sh,
dash y ksh. En `tty1`, si no hay una sesión Wayland ni X11, exporta
`XDG_CURRENT_DESKTOP=sway` y ejecuta `exec sway`. La opción usa la consola
del sistema y prescinde de un gestor gráfico.

Solo se ofrece si tu shell de entrada es Bash, Zsh, sh, dash o ksh. Con otra
(fish, tcsh, nu…) el instalador no sabe en qué perfil escribir: la ventana
gráfica no muestra la opción y, en la terminal, lo dice con un aviso que nombra
tu shell y sigue sin tocar ningún perfil. En ese caso, añade tú el arranque de
Sway al archivo de entrada de tu shell.

### Migrar desde `include /etc/sway/config`

Si tu configuración dependía de esa inclusión, revisa `/etc/sway/config` y
los archivos de `/etc/sway/config.d/` que usabas. Copia a tu configuración
personal los ajustes adicionales que necesites, como reglas de entrada o
atajos de la distribución. Conserva también las variables `set` que usen esas
reglas. La copia `config.swayshell.bak` conserva tus inclusiones originales.
Puedes previsualizar la migración con `scripts/install.sh --dry-run`.

## Actualizar desde sway-bar

Después de actualizar el repositorio, vuelve a ejecutar `scripts/install.sh`
para actualizar los enlaces, recargar las unidades y reiniciar el servicio.

- Si falta el directorio de configuración nuevo, se copian la configuración
  y los módulos de `sway-bar`. La CLI enumera en stderr las rutas omitidas,
  incluidos los enlaces de módulos. Si el `config.json` antiguo apunta a un
  destino inexistente, corrige el enlace y vuelve a ejecutar el instalador.
- El instalador retira `sway-bar.service`. Si la habías editado, o es un enlace
  roto, guarda antes una copia en `sway-bar.service.swayshell.bak`. Reconoce
  también las unidades que publicaron las versiones antiguas de `sway-bar`
  (rutas `%E/sway-bar/app`): si siguen intactas, las retira sin copia; si las
  editaste, guarda la copia como en los demás casos. Si detecta
  `sway-bar.service.d/`, avisa y conserva los archivos. Revisa qué ajustes
  necesitas trasladar con `systemctl --user edit swayshell.service`.
- El cambio de destino IPC de `swaybar` a `swayshell` es incompatible.
  Actualiza tus scripts y atajos que llamen a `quickshell ipc`.
  Por ejemplo, para abrir el calendario en la instalación predeterminada:

  ```sh
  quickshell ipc -p "${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/app/shell/shell.qml" call swayshell open clock
  ```

## Recuperación de la configuración

Al arrancar, la unidad ejecuta `swayshellctl apply --if-missing`. Conserva un
`resolved.json` válido, o lo reconstruye desde `config.json` si falta o está
dañado. Si tampoco puede validar `config.json`, arranca en modo seguro con
los valores por defecto y los módulos integrados. El idioma es el `es` o `en` que
fije un `config.json` que sea JSON válido o, si no fija ninguno, el del sistema (la
regla de la sección de instalación de arriba). El archivo del usuario se
conserva. Corrígelo y ejecuta `swayshellctl apply` en la sesión para cargarlo.

Si cancelas una aplicación en curso con Ctrl+C, la CLI restaura los archivos
anteriores y, si había una barra activa, espera que confirme la restauración
por IPC.

## Desinstalar

Desde el mismo repositorio, ejecuta:

```sh
scripts/install.sh --uninstall --dry-run
scripts/install.sh --uninstall
```

Si `~/.config/swayshell/app` existe y no es un enlace a este repositorio (apunta
a otra copia, es un archivo o directorio normal o es un enlace roto), la
instalación se trata como de otra copia: desinstalar desde esta no retira sus
bloques de autoarranque y de login, ni sus unidades, ni los enlaces
`~/.local/bin/swayshellctl` y `~/.local/bin/swayshell-keys` que esos bloques
llaman, ni el tema de Foot (`swayshell-theme.ini`, el `foot.ini` generado y la
línea `include=` de un `foot.ini` propio), ni el controlador de programas de
Windows (el lanzador `swayshell-run-exe.desktop` nombra el script de la copia
que lo instaló, y sus entradas de las aplicaciones predeterminadas son de esa
copia; con `--dry-run` tampoco lo anuncia), ni toca el enlace `app`, y lo avisa
con la forma de terminar: desinstalar desde la copia a la que apunta `app` o,
si esa copia ya no existe (enlace roto), borrar `app` y repetir `--uninstall`.

Si no, la desinstalación retira los bloques de autoarranque y de login
en `tty1`, restaura las directivas comentadas y deshabilita, detiene y elimina
las unidades `swayshell.service` y `swayshell-polkit.service` que reconoce como
publicadas por el proyecto. Si las modificaste o las sustituiste por un enlace,
también las quita cuando el enlace `app` apunta a este repositorio, porque
dependen de él; antes guarda una copia y avisa de su ruta (de un enlace se copia
el enlace y su destino no se toca). Si ese enlace no existe, las conserva sin
deshabilitarlas ni detenerlas y lo avisa (una unidad modificada o enlazada se
quita a mano). Si no puede deshabilitar una unidad, se detiene con un error,
salvo que sea un enlace roto o una unidad enmascarada con un enlace; al
reintentarlo no repite una copia idéntica. La previsualización indica las
unidades que quitaría, las que conservaría, las copias que guardaría y, si ya
existe una idéntica, su ruta.
Los ajustes adicionales de `swayshell.service.d/` o
`swayshell-polkit.service.d/` (los que crea `systemctl --user edit`) no se
borran: si quitas la unidad, la desinstalación avisa de su ruta.
Las directivas se restauran incluso si ya retiraste el bloque de autoarranque.
Si el archivo de Sway sigue tal como quedó tras instalar,
recupera los bytes originales. Para aplicar la restauración en una sesión
abierta, ejecuta `swaymsg reload`. La desinstalación también quita los enlaces
a este repositorio y conserva `config.json`, los módulos del usuario, el
estado y las copias de seguridad. Entre ellas pueden quedar
`swayshell.service.swayshell.bak`, `swayshell-polkit.service.swayshell.bak` y,
si migraste desde `sway-bar`, `sway-bar.service.swayshell.bak` (con un sufijo
añadido si ya existía una distinta) en `~/.config/systemd/user`, con los cambios que
hubieras hecho a cada unidad; bórralas si no las necesitas.

La instalación crea `~/.config/xdg-desktop-portal/sway-portals.conf` (la
configuración de portales para Sway). La desinstalación lo borra solo si es un
archivo normal idéntico byte a byte a `config/sway-portals.conf` de este
repositorio y el enlace `app` no apunta a otra copia (es de este repositorio o
no existe); si lo editaste o lo sustituiste por un enlace, lo conserva y lo
avisa con su ruta. Si `app` existe y no es el enlace de este repositorio (otra
copia, un archivo o directorio normal o un enlace roto), lo conserva y lo
incluye en el aviso general de lo que se conserva, sin su ruta.
La carpeta `xdg-desktop-portal` no se borra, y la previsualización indica si
quitaría el archivo o lo conservaría.

La instalación termina escribiendo la marca
`$HOME/.local/state/swayshell/instalacion-completa`, que lee el aviso del primer
inicio de sesión de la ISO. La desinstalación (sin `--dry-run`) la borra, para
que ese aviso vuelva a ofrecer la instalación en lugar de dar por instalado lo
que ya no lo está; si no puede borrarla, lo avisa con su ruta y hay que borrarla
a mano. No la borra si `app` apunta a otra copia (véase arriba), porque entonces
no ha quitado nada. La ruta es siempre esa, con `XDG_STATE_HOME` o sin él, igual
en el aviso y en el instalador.

Si instalaste desde la ISO, `--uninstall` no toca lo que la ISO dejó en el
sistema, porque es del sistema y ningún paquete RPM lo posee:
`/etc/profile.d/swayshell-primer-inicio.sh` y la carpeta `/usr/share/swayshell`
(tarball, `SHA256SUMS` y `bootstrap.sh`). Para retirarlos, ejecuta como
administrador:

```sh
sudo rm -- /etc/profile.d/swayshell-primer-inicio.sh
sudo rm -r -- /usr/share/swayshell
```

Mientras sigan ahí, el aviso de `tty1` volverá a ofrecer instalar swayshell en
el siguiente inicio de sesión de cada usuario que no lo tenga instalado (salvo
que haya respondido que no).

La desinstalación no toca `gsettings`: si cambiaste el tamaño del texto (Inicio →
Sistema → Ajustes → Pantalla), el `text-scaling-factor` de GTK que fijó swayshell se queda como estaba.
Para llevarlo a 1.00 o al valor del sistema (no al que tenías antes), elige «Por
defecto» antes de desinstalar (fija 1.00) o ejecuta después
`gsettings reset org.gnome.desktop.interface text-scaling-factor` (véase
`docs/TEMAS.md`, «Tamaño del texto»).

La desinstalación también retira el controlador de programas de Windows. Es el
último paso, antes del aviso final: si uno anterior detiene la desinstalación,
el controlador no se retira. Si solo falla la edición de `foot.ini`, sí se
retira y la desinstalación termina después con error. La excepción es que
`~/.config/swayshell/app` no sea un enlace a esta copia: entonces no se retira
(véase arriba, sobre desinstalar desde otra copia).

En la carpeta de datos (`XDG_DATA_HOME` si es una ruta absoluta; si no,
`~/.local/share`) quita el lanzador `applications/swayshell-run-exe.desktop` y
el generador de miniaturas `thumbnailers/swayshell-exe.thumbnailer`. De la lista
de aplicaciones predeterminadas quita solo la entrada
`swayshell-run-exe.desktop` de los tipos `.exe` y `.msi`: las demás aplicaciones
de cada tipo conservan su lugar y su orden. Esa lista está en la carpeta de
configuración (`XDG_CONFIG_HOME` si es una ruta absoluta; si no, `~/.config`).
Se quita de todas las que existan, no solo de la que usó la instalación: cada
`<escritorio>-mimeapps.list` y `mimeapps.list`. Los nombres salen de
`XDG_CURRENT_DESKTOP` (`sway` si no está definida), en minúsculas y en su orden;
se ignoran los que no son válidos (solo letras ASCII (a-z, A-Z), cifras, `_` y
`-`, y sin empezar por `_` ni `-`). Una lista que es un enlace, una carpeta u otro
archivo que no es normal no se edita: este paso falla y lo avisa por el error
estándar, pero la desinstalación continúa y termina bien. Las demás listas se
limpian igualmente; el lanzador y las copias antiguas se conservan entonces.

El lanzador es de swayshell si el archivo empieza por `[Desktop Entry]` seguido
de la línea `X-Swayshell-RunExe=true`. Si no la lleva (lo sustituiste o lo
modificaste), o es un enlace, una carpeta u otro archivo que no es normal, se
conserva, y con él las listas de aplicaciones predeterminadas y las copias
antiguas (abajo). El generador de miniaturas solo se quita si es un archivo
normal con exactamente el contenido de esta copia de swayshell: el de otra copia
o ruta, uno que modificaste, un enlace o una carpeta se conservan. Si conserva
el lanzador o el generador, lo avisa por el error estándar con la ruta del
archivo, para que lo borres tú si no lo necesitas; eso no hace fallar la
desinstalación.

Las copias antiguas son las que dejaron versiones anteriores: el script
`swayshell/swayshell-run-exe.sh`, en la carpeta de datos y en `~/.local/share`,
y el lanzador `applications/swayshell-run-exe.desktop` de `~/.local/share`
(solo si `XDG_DATA_HOME` apunta a otra carpeta). Se quitan si llevan la marca de
swayshell (el lanzador, además, si nombra ese script, aunque el script ya no
esté). Si el script no la lleva, o el lanzador nombra el script pero no la
lleva, se conservan los dos; también si el script o el lanzador antiguos son un
enlace, una carpeta u otro archivo que no es normal, o no se pueden leer. Se
quitan cuando no había lanzador actual, tras retirarlo sin errores y si solo
falla `update-desktop-database` después de borrarlo. Se conservan si el
lanzador actual no es de swayshell, si la carpeta de configuración es un enlace,
no es una carpeta o no se puede abrir, o si un error impide editar la lista de
aplicaciones predeterminadas o borrar el lanzador. Un fallo al borrar una copia
antigua no se avisa: queda donde estaba. Si no se puede borrar el lanzador
antiguo, tampoco se borra su script.

Si la carpeta de datos o la ruta de esta copia de swayshell no es válida (debe
ser absoluta, sin `..` y con caracteres imprimibles), no se puede ni mirar el
generador: lo avisa como tal, sin decir que lo conserva, y no lo quita. Si la
carpeta de configuración es un enlace, no es una carpeta o no se puede abrir, no
se toca el lanzador, la lista ni las copias antiguas, pero se intenta quitar
igualmente el generador. Si falla `update-desktop-database` tras borrar el
lanzador, la base de datos de aplicaciones queda sin actualizar. En estos tres
casos, y ante cualquier otro fallo de este paso, avisa por el error estándar de
que no pudo retirarlo del todo y la desinstalación continúa: este paso no la
hace terminar con error.

Si habías desactivado el controlador desde el menú, la marca
`swayshell/exe-handler-opt-out`, en la carpeta de configuración, se mantiene
como elección tuya. Los accesos directos de juegos (`swayshell-exe-*.desktop`)
que crea el controlador al abrir un `.exe` no se borran. La previsualización con
`--dry-run` solo anuncia el paso si hay algo que quitar; si no puede
comprobarlo, porque la desinstalación real también fallaría, avisa de que no
pudo comprobarlo en lugar de prometer una retirada, y no cambia nada.

La máquina virtual de Windows no se toca: el instalador no ejecuta Podman, así
que su contenedor, sus datos y su contraseña siguen ahí. Si hay algo que quitar,
la desinstalación lo avisa. Conviene quitarla antes desde
**Inicio → Eliminar → Herramientas**.
