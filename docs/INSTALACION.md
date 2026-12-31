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
awk -v f="swayshell-$release.tar.gz" '$2 == f || $2 == "*" f' SHA256SUMS | sha256sum --check &&
  tar --extract --gzip --file "swayshell-$release.tar.gz" &&
  bash swayshell/scripts/bootstrap.sh --release "$release"
```

`SHA256SUMS` puede enumerar también otros archivos del release (por ejemplo,
la imagen ISO de swayshell-iso); `awk` deja solo las líneas cuyo nombre de
archivo es exactamente el del tarball (con o sin el `*` del modo binario, de
modo que `swayshell-$release.tar.gz.algo` no se cuela) y
`sha256sum --check` falla si esa línea no existe o no coincide, de modo que la
comprobación no pasa en vacío cuando falta el tarball. El bootstrap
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
si hay firmas y ninguna se puede verificar, porque falta `minisign` o `gpg` o
su clave de confianza, aborta. Con las dos publicadas basta con verificar una.
`--allow-unsigned` permite omitir explícitamente ese caso; no permite firmas
inválidas ni errores de red.
`--require-signature` exige una firma verificada incluso ante un 404 y tiene
prioridad sobre `--allow-unsigned`. SHA256SUMS del mismo origen solo detecta
corrupción; no autentica el release.

## Instalar desde archivos locales

Cuando el tarball del release y su `SHA256SUMS` ya están en el sistema (los
deja ahí un medio de instalación como swayshell-iso), el bootstrap los usa sin
descargar nada:

```sh
bash scripts/bootstrap.sh --from-file /ruta/swayshell-vX.Y.Z.tar.gz \
  --sums /ruta/SHA256SUMS --yes
```

- `--from-file` y `--sums` van siempre juntos, cada uno con una ruta.
- Ambos deben ser archivos regulares, no enlaces, y el tarball se llama
  `swayshell-ETIQUETA.tar.gz`.
- Se aplican las mismas comprobaciones que a un release descargado: busca
  la línea del tarball en `SHA256SUMS`, compara su SHA-256 y valida cada
  miembro antes de extraer. Las líneas de otros archivos (la imagen ISO, por
  ejemplo) se ignoran, en cualquier orden, y nunca valen para el tarball.
- No se descarga nada ni se consultan firmas, así que `--release`, la variable
  `SWAYSHELL_RELEASE`, `--require-signature` y `--allow-unsigned` se rechazan.
  `SHA256SUMS` del mismo medio solo detecta corrupción; no autentica el
  release.
- Igual que con un release descargado, una copia Git existente en
  `~/.local/share/swayshell-src` no admite estas opciones: se rechazan sin
  tocar nada.
- `--dry-run` muestra el plan sin extraer ni modificar archivos.

### Marca de instalación completa

Al terminar todos sus pasos con éxito, `scripts/install.sh` escribe la marca
`~/.local/state/swayshell/instalacion-completa`; `--uninstall` la retira. Su
ruta es fija: ignora `XDG_STATE_HOME`, porque quien la lee puede ejecutarse
desde `/etc/profile.d`, antes de que los archivos de inicio del usuario
exporten esa variable. La copia de `swayshell-src` que publica el bootstrap
antes de ejecutar el instalador no prueba que la instalación terminara; la
marca sí. Si no se puede escribir o borrar, el instalador avisa sin fallar.
`--uninstall` la retira al principio, antes de desmontar nada: si un paso
posterior falla, queda como «sin instalar» y no como una instalación completa a
medias. `--uninstall --dry-run` anuncia que la quitaría, sin quitarla. Con la
aplicación de otra copia, la desinstalación no toca la marca.

### Contrato estable para swayshell-iso

swayshell-iso (otro repositorio) depende de estos puntos, que no cambian sin
avisar en el [historial de cambios](../CHANGELOG.md):

- `scripts/bootstrap.sh --from-file TARBALL --sums SHA256SUMS`, con las
  garantías anteriores.
- `SHA256SUMS` del release puede incluir líneas de otros archivos, y el
  bootstrap las ignora.
- La marca `~/.local/state/swayshell/instalacion-completa`: existe solo tras
  una instalación terminada y desaparece al desinstalar.
- El aviso de primer inicio de swayshell-iso lee esa marca; este repositorio no
  construye ISO ni contiene ese aviso.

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
  awk -v f="swayshell-$release.tar.gz" '$2 == f || $2 == "*" f' SHA256SUMS | sha256sum --check &&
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
el tarball y `SHA256SUMS` como assets del mismo release. No reemplaces assets
de un release publicado: corrige mediante una etiqueta nueva. Las acciones
están fijadas por SHA y solo el trabajo de publicación tiene escritura.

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

El bootstrap consulta ambas firmas y verifica las que tengan verificador y
clave pública de confianza; si hay firmas publicadas, exige verificar al menos
una salvo `--allow-unsigned`. Un fallo de verificación o de transporte aborta; un 404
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

En esa misma confirmación van los iconos Papirus (`papirus-icon-theme`),
`tumbler` (miniaturas de las carpetas) y las herramientas de la tecla Print
(`grim`, `slurp`, `wl-clipboard` y `libnotify`): vienen con swayshell y no forman
parte de los grupos opcionales. Si un repositorio no los tiene, el instalador
avisa y continúa. Actualizar swayshell no instala paquetes: si al pulsar una tecla
de captura falta alguna herramienta, se abre una terminal para instalarla
([capturas](TECLAS.md)).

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

El instalador no instala Nautilus. En Fedora se instala, si lo quieres, desde
**Inicio → Predeterminadas → Archivos**; ver
[Explorador de archivos](STARTMENU.md#explorador-de-archivos).

También ofrece, en grupos con su propia confirmación, las herramientas que
el shell ejecuta para que cada función esté disponible (los nombres de paquete
son los de Fedora y Arch):

| Grupo | Paquetes | Función |
|---|---|---|
| Punto de acceso | `qrencode`, `wl-clipboard` | QR y copia de los datos del hotspot |
| Red | `NetworkManager`/`networkmanager`, `curl`, `iputils` | Wi-Fi, test de velocidad y latencia |
| Adaptador Wi-Fi (solo Fedora) | `NetworkManager-wifi`, `wpa_supplicant` (también si está `iwd`, que NetworkManager solo usa si se configura), `wireless-regdb`, `iwlwifi-mvm-firmware`, `iwlwifi-mld-firmware`, `iwlwifi-dvm-firmware`, `iwlegacy-firmware`, `realtek-firmware`, `atheros-firmware`, `mt7xxx-firmware`, `brcmfmac-firmware`, `nxpwireless-firmware` | Complemento Wi-Fi de NetworkManager, autenticación, base de datos regulatoria y firmware de adaptadores Intel, Realtek, Qualcomm Atheros, MediaTek, Broadcom y NXP; si el Wi-Fi no funciona, instálalo y reinicia el equipo. Si falta todo el firmware, la descarga es de unos 215 MB. En un equipo sin ellos, el instalador necesita otra conexión (por ejemplo, cable) para descargarlos |
| VPN | `wireguard-tools` | WireGuard |
| Cortafuegos | `firewalld`, `iproute` (Fedora) o `iproute2` (Arch) | Panel del cortafuegos (en Arch también vale `ufw`) y lista de conexiones (`ss`) |
| Controladores y firmware | `pciutils`, `fwupd` | Entradas del menú de inicio |
| Energía y brillo | `power-profiles-daemon` (no se ofrece si está `tuned-ppd`), `brightnessctl`, `ddcutil` | Perfiles de energía y brillo; `ddcutil` da el brillo de los monitores externos (DDC/CI) en el panel de pantallas; tras instalarlo, reinicia el equipo (el módulo `i2c-dev` y el permiso sobre los buses de la tarjeta de vídeo se aplican al reiniciar) |
| Audio | `pipewire`, `wireplumber`, `pulseaudio-utils` (Fedora) o `libpulse` (Arch) | Volumen, dispositivos y puertos (`pactl`) |
| Privilegios | `polkit`, `systemd-udev` (Fedora) o `systemd` (Arch) | `pkexec` y regla udev del dispositivo Corsair |
| Bloqueo | `swaylock`, `swayidle`, `procps-ng` | Pantalla de bloqueo |
| Máquina virtual de Windows | `podman` | Necesario para la máquina virtual de Windows; el instalador no descarga la imagen ni crea la máquina |
| Discos | `util-linux`, `udisks2`, `xdg-utils` | Consultar, montar y abrir discos (`lsblk`, `findmnt`, `mount`, `udisksctl`, `xdg-open`) |
| Escritorio | `xdg-utils`, `glib2`, `desktop-file-utils`, `shared-mime-info` y, en Fedora, `sway-systemd`, `xdg-desktop-portal`, `xdg-desktop-portal-wlr`, `xdg-desktop-portal-gtk`, `gnome-keyring` y `libsecret` | Aplicaciones predeterminadas, lanzamiento de aplicaciones, apariencia, programas de Windows, portales y llavero |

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
fin de entrada o la ausencia de terminal interactiva cancela la propuesta, también si
la respuesta se escribió sin Intro y se cerró con el fin de entrada (`s`, Ctrl-D,
Ctrl-D): una respuesta no cerrada con Intro nunca cuenta como sí.
El instalador muestra el comando antes de
ejecutarlo y usa los repositorios verificados del sistema. Para registrar
las aplicaciones predeterminadas usa el idioma configurado en swayshell,
luego `LANG` y, si ese idioma no está disponible, español.

**mise** es una dependencia. Si falta, el instalador interactivo de terminal la
ofrece en una terminal flotante cuando hay una sesión de Sway; esa terminal
muestra los comandos y espera confirmación. En los demás casos (fuera de Sway,
con `--yes` o desde la ventana del instalador) solo avisa: instálala desde
**Instalar → Desarrollo → mise**, donde la ventana de progreso muestra los
comandos y pide confirmación. swayshell no la busca ni la propone al arrancar.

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
Todo esto se sigue en una ventana con una barra de progreso («Ver detalles»
muestra la salida técnica, con los comandos). Si hay cambios, pregunta antes de
tocar nada y se responde con los botones «Sí» y «No»; «No» cancela sin modificar
la copia. Al aceptar, actualiza y se reinicia. Un fallo al listar los cambios no
impide actualizar: se avisa y se pregunta igualmente.

Si la ventana no puede arrancar o, solo con las miniaturas de `.exe` activadas,
faltan las herramientas de iconos, se usa un terminal flotante. Allí pregunta
«¿Actualizar ahora? [S/n]»: solo «s», «sí», «y», «yes» o Intro aceptan;
cualquier otra respuesta o el fin de entrada cancelan. Si la actualización
termina correctamente o swayshell ya está al día, la misma terminal ofrece
instalar las herramientas de iconos que falten.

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
en D-Bus y systemd para que se puedan activar los portales.
Como la configuración generada sustituye a `/etc/sway/config`, el bloque añade
`include /etc/sway/config.d/*-systemd-*.conf`: carga los archivos del paquete
`sway-systemd` de Fedora que encajan, `10-systemd-session.conf` (arranca
`sway-session.target` y con él `graphical-session.target`, del que dependen
`xdg-desktop-portal` y los portales) y `10-systemd-cgroups.conf` (coloca cada aplicación
que lanza Sway en su propio ámbito de systemd).
En Arch encaja con `50-systemd-user.conf`, que solo importa el entorno en systemd y
D-Bus y no arranca `sway-session.target`. Sin `10-systemd-session.conf` los portales
fallan con «Dependency failed». Si ningún archivo coincide con el patrón, Sway no
muestra ningún error. El bloque no repite la línea si tu configuración ya incluye
`/etc/sway/config`, `/etc/sway/config.d/*` o esos archivos, ni si ya arranca
`sway-session.target` con un `exec` de tu archivo o de uno que incluyes (`start`, `restart` o
`reload-or-restart` de ese objetivo, o el script de sesión de `sway-systemd`, que también llega por un
`include` de `/etc/sway/config.d/*`; `try-restart` no lo arranca); en las instalaciones existentes se
añade al volver a ejecutar `scripts/install.sh` y surte efecto al reiniciar Sway
(los `exec` solo se ejecutan al arrancar, no con `swaymsg reload`). El instalador
ofrece `sway-systemd` entre los paquetes opcionales de Fedora. La línea que arranca
la barra usa `systemctl --user try-restart swayshell.service` cuando el objetivo `sway-session.target`
está en la cola: el objetivo arranca las unidades en orden y el portal ya no falla con
«Dependency failed» (#522). Hay solo dos líneas fijas (`restart` y `try-restart`) y la elección se hace
al instalar, en la configuración: la línea no comprueba nada al ejecutarse. Se escribe `try-restart`
si un `exec` arranca el objetivo, ya sea tuyo (en tu archivo o en uno que incluyes) o el script de
sesión de `sway-systemd` que llega a través de un `include` de `/etc/sway/config.d/*`, o si la
configuración carga `10-systemd-session.conf` (con tu `include` o con el del bloque) y ese archivo
existe en ese momento, es decir, `sway-systemd` está instalado. Un `include` carga ese archivo si su
patrón, ya resuelto (variables, `~` y ruta relativa al archivo que lo contiene), lo casa como un glob:
`*` no cruza `/` ni casa con un punto inicial. Las rutas se comparan como rutas reales, como hace Sway
(`..` y enlaces simbólicos cuentan; un mismo archivo no se carga dos veces). Un `include /etc/sway/config`
solo cuenta si ese archivo tiene un `include` así (se sigue la inclusión). El de Fedora es un
`$(/usr/libexec/sway/layered-include …)`: no se ejecuta, se sigue solo leyendo. Sus argumentos (con o sin
comillas) son los patrones (con `${VAR:-defecto}` resuelto) y se leen como mucho 63 archivos incluidos
en toda la configuración, por orden de carga (los
siguientes no se leen; el tope cuenta cada archivo incluido cuya ruta
se puede resolver, menos el de atajos de swayshell: un directorio o un archivo sin permiso de lectura
también ocupa puesto; un include con más de 64
patrones, o un patrón con más de 1024 archivos, no se sigue), de modo que un `exec` del objetivo, o el script de sesión, en `~/.config/sway/config.d` o en
`/etc/sway/config.d` cuenta. De los archivos con el mismo nombre se carga el del último patrón, por
orden de nombre: un `10-systemd-session.conf` vacío en `~/.config/sway/config.d` sustituye al del
sistema y ese no se carga, mientras que una copia tuya con el script cuenta. Solo se acepta
`/usr/libexec/sway/layered-include`: otro comando, o un argumento con `;`, `|`, `&`, `<`, `>`, comillas
invertidas o paréntesis, no declara nada. En cualquier otro caso se
escribe `restart` (también
en Arch, donde `50-systemd-user.conf` solo importa el entorno): ahí nada arranca el objetivo y la barra
no arrancaría nunca con `try-restart`. **Después de instalar o quitar `sway-systemd` hay que volver a
ejecutar `scripts/install.sh`** para que el bloque pase a la línea que corresponde. Si se quita el
paquete sin hacerlo, la línea sigue siendo `try-restart`, nada arranca el objetivo y la barra no
arranca; si se instala sin hacerlo, la línea sigue siendo `restart` y los portales pueden mostrar
«Dependency failed». El bloque no arranca `sway-session.target`: lo arranca el script de sesión de
`sway-systemd`, que termina si el objetivo ya está activo. La desinstalación retira el bloque completo,
con cualquiera de las dos líneas y las variantes de versiones anteriores. Si ambas variables
están definidas y `SWAYSOCK` apunta a un socket Unix, el instalador importa el
entorno, limpia el estado de fallo del servicio y, salvo con `--no-reload`, lanza ese script con
`swaymsg exec` si está instalado. Cuando el objetivo aún no está activo, el instalador detiene antes
la barra y el agente polkit y deja que el objetivo los arranque en orden; en los demás casos reinicia
el agente y la barra (o la inicia).
Después ejecuta `swaymsg reload`. Usa `--no-reload` para aplazar la recarga.
Con `--driver-permissions` instala además, al final y pidiendo `sudo`, el ayudante
`/usr/libexec/swayshell/udev-uaccess` y su acción de Polkit
`org.swayshell.udev-uaccess` (solo para el paso de permisos de dispositivo de los
controladores, ver `docs/MODULOS-EXTERNOS.md`); sin esa opción el instalador no instala
nada de esto. También lo instala, si falta o está desactualizado, el gestor de módulos al
instalar o activar un módulo con receta (o `swayshellctl module setup ID`).
El ayudante solo instala reglas de una lista cerrada de dispositivos y, en esa configuración,
paquetes de Fedora de una lista cerrada, ambas fijadas en él
(quitar una regla no depende de la lista): para añadir un dispositivo hay que cambiar swayshell y
volver a instalar el ayudante.
`--uninstall` los quita junto con las reglas udev que generó.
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
arrancar Sway automáticamente al iniciar sesión en la primera consola
(`tty1`). La pregunta se hace también con `--yes` si hay terminal. Intro, `s`,
`si`, `sí`, `y` y `yes` (con mayúsculas o minúsculas) aceptan; antes y después de la
respuesta se quitan los caracteres de la clase `[:space:]` de la configuración regional
(con `LC_ALL=C`, solo espacio, tabulador, salto de línea, tabulador vertical, salto de página y
retorno de carro). Cualquier otra respuesta rechaza (no se añade el bloque y los bloques
antiguos se conservan), también una escrita sin Intro y cerrada con el fin de entrada
(`n`, Ctrl-D, Ctrl-D). Una respuesta afirmativa o vacía no cerrada con Intro (`s`,
Ctrl-D, Ctrl-D; espacios, Ctrl-D, Ctrl-D) no cuenta como sí ni como no: es «sin respuesta», como
el fin de entrada sin escribir nada y la ejecución sin terminal. No añade el bloque, pero
sí refresca los bloques antiguos, también el del perfil por el que se preguntó (ver más abajo).
`--dry-run` no escribe ni pregunta y toma la respuesta que da Intro (sí): donde la instalación
ofrecería la pregunta (terminal y sin gestor gráfico, en texto o en la ventana) y el perfil por el
que se pregunta aún no tiene el bloque, anuncia con su ruta que lo añadiría
(`install.dry_add_login`; el texto dice que se añade si respondes que sí, porque sin respuesta la
instalación no lo añade). No lo anuncia si el perfil ya lo tiene (entonces solo anuncia, si
cambiaría, que lo actualizaría; la detección del bloque lee las líneas como el programa que lo
escribe, así que cuenta también un perfil con finales de línea CRLF o CR), si no hay terminal, si
hay gestor gráfico ni con `--uninstall`. Con un shell sin perfil soportado, donde la instalación
ofrecería la pregunta (terminal y sin gestor gráfico, en texto o en la ventana, que no ofrece la
opción para ese shell), muestra el mismo aviso que ella (`install.tty_login_unsupported`; la
instalación hecha desde la ventana lo escribe en su registro).
El bloque usa el perfil de entrada de Bash que corresponda (`~/.bash_profile`,
`~/.bash_login` o `~/.profile`), `$ZDOTDIR/.zprofile` en Zsh o `~/.profile` en sh,
dash y ksh. En Zsh, con `ZDOTDIR` sin definir el perfil es `~/.zprofile`; uno relativo se toma
desde `HOME`, como hace zsh al entrar; y con `ZDOTDIR` definido y vacío zsh lee `/.zprofile`,
fuera de `HOME`: la instalación se detiene antes de escribir nada (como con `ZDOTDIR=/`), pero
`--uninstall` no se detiene y sigue quitando el bloque de `~/.zprofile`. El shell de entrada es el último
componente de `SHELL` (`bash` si está vacío; sin definir, bash toma el shell de la cuenta, el de
`/etc/passwd`; si `SHELL` acaba en `/` se trata como bash), la misma regla para el perfil y para
esta comprobación. Si no hay una sesión Wayland ni X11, el bloque arranca Sway en dos
casos: en `tty1` (consola clásica) exportando `XDG_CURRENT_DESKTOP=sway` y
`XDG_SESSION_TYPE=wayland` y con `exec sway`, y en la consola `kmscon` de Fedora (que es la dueña
de la pantalla, por lo que `sway` directo falla) con
`kmscon-launch-gui sh -c 'sway …'`, solo si el inicio de sesión es
el del terminal virtual 1 (`XDG_VTNR=1`), `KMS_START_SCRIPT` vale
`kmscon-launch-gui`, no estás dentro de `tmux`, `screen`, `zellij` ni de una
conexión `ssh` y `SWAYSHELL_AUTOSTART` no vale `off`. `kmscon-launch-gui` es el
lanzador del paquete oficial `kmscon` de Fedora (`/usr/bin/kmscon-launch-gui`).
Se ejecuta siempre el nombre fijo `kmscon-launch-gui`, nunca el valor de
`KMS_START_SCRIPT`, y el bloque no comprueba antes si `sway` o el lanzador
existen (la configuración declara lo que hay). En esta consola el bloque
sustituye (`exec`) la shell de inicio de sesión por un `/bin/sh` no interactivo
que hace todo, de modo que el resultado no depende de cómo trate cada shell
(bash, zsh, dash, ksh) `exit`, los trabajos en segundo plano, las trampas ni un
`^C` mientras lee el perfil. El lanzador termina con estado 0 aunque falte
`sway`, así que ese `sh` recoge el estado de `sway` por un canal aparte (el
descriptor 4, que `sway` y sus procesos hijos no heredan, de modo que uno que
sobreviva no retrase el cierre); la salida de `sway` y del lanzador va al
terminal. Al salir de Sway, sea con estado 0, con un error distinto de 127 o por
una señal, la sesión se cierra, y también con un `^C`; vuelves al inicio de sesión
de la consola. Si falta `sway` o el lanzador (estado 127; un `sway` que termine él
mismo con 127 es indistinguible), el inicio de sesión sigue
abierto: el `sh` se sustituye por tu shell (`$SHELL`, o `/bin/sh` si no está
definida) como shell de inicio de sesión (`-l`), con `SWAYSHELL_AUTOSTART=off`
exportada para que el bloque no vuelva a ejecutarse. Esa shell lee el perfil
otra vez desde el principio (las líneas anteriores al bloque se ejecutan de
nuevo) y ejecuta las que siguen al bloque. El estado del lanzador solo cuenta
cuando `sway` no dio ninguno: un 127 del propio lanzador no oculta cómo terminó
`sway`. En esta consola `XDG_CURRENT_DESKTOP=sway` y `XDG_SESSION_TYPE=wayland` se
ponen solo para `sway`, delante de su orden, de modo que esa shell de reemplazo no
las hereda. La opción usa la consola del sistema y prescinde de un gestor gráfico.
`swayshellctl apply` (también al actualizar) pone al día el bloque de una
instalación anterior, sin añadirlo a los perfiles que no lo tienen. Si no puede
escribir alguno, lo dice. Solo conoce `ZDOTDIR` si está en su entorno: si la shell de
entrada es zsh y `~/.zshenv` o `/etc/zshenv` lo asignan sin que esté, avisa de que ese
perfil no se revisó.

Al reinstalar o actualizar sin que se haya preguntado (sin terminal, con un
gestor gráfico activo, con una shell de entrada no soportada, con la ventana
del instalador cuando no ofreció la opción, con el fin de entrada sin escribir
nada, o con una respuesta afirmativa o vacía no cerrada con Intro como `s`,
Ctrl-D, Ctrl-D), un bloque escrito por una versión anterior se reemplaza por el
actual, en su sitio, en cada perfil donde esté, también en un perfil con
finales de línea CRLF; las líneas que lo siguen no cambian de orden. Si
respondes que no (o desmarcas la opción en la ventana del instalador), esos
bloques quedan como estaban. Un
perfil cuyo bloque está mal formado, que es de solo lectura o que no se puede
escribir no detiene la instalación: se avisa y se sigue. La excepción es el
perfil por el que se pregunta, si respondes que sí: si su bloque está mal
formado, es de solo lectura o no se puede escribir, la instalación se detiene
con el error. `--dry-run` no pregunta: donde el instalador preguntaría, toma
la respuesta de Intro (sí), hace la misma comprobación y se detiene igual con
el mismo error. `--uninstall`
retira el bloque.

Solo se ofrece si tu shell de entrada es Bash, Zsh, sh, dash o ksh. Con otra
(fish, tcsh, nu…) el instalador no sabe en qué perfil escribir: la ventana
gráfica no muestra la opción y, en la terminal, lo dice con un aviso que nombra
tu shell y sigue sin añadir ningún bloque nuevo; como no se preguntó, un bloque
de una instalación anterior sí se refresca donde esté. En ese caso, añade tú el
arranque de Sway al archivo de entrada de tu shell. La ventana tampoco ofrece la
opción con un gestor gráfico activo; ahí tampoco se pregunta, y los bloques
antiguos se refrescan igual.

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
`resolved.json` válido, o lo reconstruye desde `config.json` si falta, está
dañado, tiene algún módulo externo o se han editado a mano `config.json` o los
temas después de publicarlo. Si la edición no se puede validar, avisa y conserva
el `resolved.json` anterior. Si no hay uno válido y tampoco puede validar
`config.json`, arranca en modo seguro con
los valores por defecto y los módulos integrados. El idioma es el `es` o `en` que
fije un `config.json` que sea JSON válido o, si no fija ninguno, el del sistema (la
regla de la sección de instalación de arriba). El archivo del usuario se
conserva. Corrígelo y ejecuta `swayshellctl apply` en la sesión para cargarlo.

Si la carpeta de módulos falta o está vacía, los módulos que `config.json`
nombre y ya no estén no provocan el modo seguro: el arranque los deja fuera y
conserva el resto de los ajustes. Antes de cambiar otros ajustes, ejecuta
`swayshellctl disable <id>` con el nombre de cualquiera de ellos (quita todos los
ausentes), o vuelve a instalarlos.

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
copia; con `--dry-run` tampoco lo anuncia), ni el lanzador `swayshell-apk.desktop`
de los archivos `.apk` y su asociación (nombra la copia que lo escribió),
ni toca el enlace `app`, y lo avisa
con la forma de terminar: desinstalar desde la copia a la que apunta `app` o,
si esa copia ya no existe (enlace roto), borrar `app` y repetir `--uninstall`.

Si no, la desinstalación retira los bloques de autoarranque y de login
en la consola (`tty1` o `kmscon`), restaura las directivas comentadas y deshabilita, detiene y elimina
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
(véase arriba, sobre desinstalar desde otra copia). Si falta o falla
`update-mime-database`, el lanzador y las copias antiguas se quitan igualmente,
pero el archivo del tipo propio de `.exe` se conserva y la desinstalación termina
con error: repítela cuando la herramienta funcione.

En la carpeta de datos (`XDG_DATA_HOME` si es una ruta absoluta; si no,
`~/.local/share`) quita el lanzador `applications/swayshell-run-exe.desktop`,
el tipo de archivo propio para `.exe` (`mime/packages/swayshell-run-exe.xml`) y
el generador de miniaturas `thumbnailers/swayshell-exe.thumbnailer`. De la lista
de aplicaciones predeterminadas quita solo la entrada
`swayshell-run-exe.desktop` de los tipos `.exe` y `.msi`: las demás aplicaciones
de cada tipo conservan su lugar y su orden. La excepción es la línea del tipo
propio, `application/x-swayshell-exe`, que se quita entera aunque nombre otra
aplicación, porque ese tipo deja de existir (igual al quitar la asociación desde
el menú). Esa lista está en la carpeta de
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

Después retira la asociación de los archivos `.apk`, con la misma excepción de
otra copia: el lanzador `applications/swayshell-apk.desktop` de la carpeta de
datos y, en las mismas listas de aplicaciones predeterminadas, solo su entrada
del tipo `application/vnd.android.package-archive`. Un lanzador con ese nombre
que no empiece por `[Desktop Entry]` y `X-Swayshell-Apk=true`, o que no sea un
archivo normal, se conserva junto con las listas, sin avisarlo. Una lista que no
se puede editar no impide limpiar las demás ni quitar el lanzador; este paso
avisa al final y no hace terminar con error la desinstalación. `--dry-run`
anuncia si quitaría algo.

La desinstalación no quita Android: el paquete Waydroid, sus imágenes y las
aplicaciones y los datos de Android se quedan. Para quitarlo, usa **Eliminar →
Compatibilidad** antes de desinstalar swayshell (pregunta aparte antes de borrar
las aplicaciones y los datos).

Al volver a ejecutar `scripts/install.sh`, el lanzador de `.apk` se reescribe
con la ruta de la copia actual solo si ya existe y es de swayshell; no se crea ni
se cambia la aplicación predeterminada. Así se repara si trasladaste la copia.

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
