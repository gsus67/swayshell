# Reglas del proyecto

Reglas obligatorias para cualquier persona o agente que cambie este repositorio.

1. **Solo componentes oficiales.** Únicamente Sway y los repositorios oficiales de
   Fedora. Prohibido SwayFX, forks, COPR o repositorios de terceros, descargas
   externas y `curl | sh` (o equivalentes). Las únicas excepciones aprobadas por
   el usuario son estas (lista única; la prueba y el resto del texto remiten a ella):
   (a) COPR `jdxcode/mise` (mise no existe en Fedora oficial), solo por acción
   explícita del usuario con aviso; (b) umu-launcher, solo por instalación fácil
   iniciada por el usuario, con SHA256 fijado, nunca automática; (c) el test de
   velocidad, solo al pulsarlo el usuario; (d) código futuro de Arch, solo
   protegido por la detección de distribución (regla 8); (e) los orígenes de
   módulos externos, solo cuando la persona escribe la URL, o usa la del repositorio
   oficial ya escrita en la ventana (`https://github.com/gsus67/swayshell-modulos`),
   y pide buscar, listar, instalar o actualizar (`module scan URL` y el botón
   «Buscar módulos» también clonan; al actualizar, la URL es la usada al instalar,
   guardada en `.source.json`): `git clone --depth 1` únicamente por `https`
   (`GIT_ALLOW_PROTOCOL`),
   sin redirecciones (`http.followRedirects=false`), sin plantillas
   (`--template=`) y sin configuración global ni del sistema
   (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`), en un directorio
   temporal privado, mostrando el commit y el SHA-256 del contenido antes de
   instalar; nada automático ni al arrancar, y nunca se autoriza su código sin
   que una persona pulse «Sí» en la ventana Sí/No de autorización o escriba su
   ID en una terminal, salvo los módulos clonados
   exactamente de esa dirección (`OFFICIAL_MODULES_URL`, comparada carácter a
   carácter), que se autorizan cuando la persona pulsa Instalar o usa
   `module install --enable`, y de nuevo al aceptar una actualización; (f) las instalaciones que el usuario elige: el remoto Flatpak/Flathub de usuario, Flatpak y Steam
   (`.flatpakref` construido con la constante `FLATHUB`), Proton-GE, la imagen de
   la máquina virtual de Windows (`podman pull …@sha256:…`, fijada por digest en
   `shell/modules/startmenu/windows_vm.py`) y las herramientas de IA de la lista
   siguiente, cada una solo con el método oficial de su fabricante y la fuente que
   aquí figuran (nombre · método · fuente):

   - `antigravity` · `bash` · `https://antigravity.google/cli/install.sh`
   - `claude` · `bash` · `https://claude.ai/install.sh`
   - `grok` · `bash` · `https://x.ai/cli/install.sh`
   - `hermes` · `bash` · `https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh`
   - `chatgpt` · `rpm` · `https://persistent.oaistatic.com/codex-app-prod/linux/rpm/latest/chatgpt.<arch>.rpm`
   - `codex` · `npm` · `@openai/codex`
   - `opencode` · `npm` · `opencode-ai`
   - `pi` · `npm` · `@earendil-works/pi-coding-agent`

   `bash` es el instalador oficial descargado por HTTPS a un archivo temporal
   privado y ejecutado con `/usr/bin/bash` como el usuario (nunca por tubería);
   `rpm`, el paquete descargado e instalado con `dnf5`, ejecutado como root por
   un programa fijo del repositorio lanzado con `sudo` en la terminal o con
   `pkexec` (diálogo de Polkit) en la ventana, si `rpm -K` no falla y confirma
   `signatures OK` (un RPM sin firma solo valida los resúmenes y se rechaza). Esa comprobación no garantiza el origen: en uno firmado no se
   comprueba qué clave concreta lo firmó. `npm` es `npm install -g` con `--ignore-scripts` y
   `--prefix ~/.local` (instalar y actualizar). Todas piden confirmación antes de ejecutar o instalar
   nada; los instaladores `bash` y el RPM muestran además el SHA-256 de lo
   descargado (con `npm`, que descarga él mismo, se muestra el comando completo).
   Ninguna se descarga ni se ejecuta al arrancar ni sin una acción del usuario.
   Añadir una herramienta o cambiar su método o su URL exige la aprobación del
   usuario.
   (g) Además, el icono del lanzador web propio, solo cuando la persona lo crea
   escribiendo su URL: la página de esa URL (sin la consulta ni el fragmento), su
   manifiesto y sus imágenes de icono, y `/favicon.ico` del mismo origen si no dan
   ningún icono válido (o solo la imagen, sin la consulta ni el fragmento, si la
   URL ya es una); con el `curl` del sistema, solo por `https`, en el mismo origen,
   sin seguir redirecciones, comprobando antes que el nombre resuelve a direcciones
   públicas y con límite de tamaño; lo descargado se valida y no se ejecuta. Nada
   automático ni al arrancar; los accesos del catálogo usan su icono empaquetado.
   Única salvedad, el servidor de la red local que la persona escribe (una IP
   privada, o un nombre `.local` o `.lan` que solo resuelve a direcciones privadas):
   solo para ese nombre y puerto se admite cualquier certificado, también
   autofirmado, se conecta a sus direcciones privadas y la página sigue como mucho
   cinco redirecciones del mismo origen; sin cookies ni credenciales. La salvedad
   vale exclusivamente para coger el icono del sitio (la página y su manifiesto
   solo se leen para encontrarlo; no se guardan ni se ejecutan) y para nada más.
   (h) Además, las aplicaciones Android (Waydroid), solo cuando la persona pulsa
   Instalar o Actualizar: se descarga Android desde `ota.waydro.id`,
   `sourceforge.net`, `downloads.sourceforge.net` y sus espejos
   `*.dl.sourceforge.net`, con la red de Android en la zona de confianza del
   cortafuegos.
2. **Sin sondeos.** Ningún comando de prueba al arrancar para detectar
   capacidades: la configuración declara lo que hay, no se averigua ejecutando.
3. **Sin telemetría ni conexiones externas.** Nunca desactivar SELinux,
   firewalld ni Polkit, ni ejecutar el shell como root; solo se eleva un
   comando concreto tras una acción del usuario.
4. **Ningún error es menor.** Todo hallazgo se corrige.
5. **Sin texto ni dependencias de otras distribuciones o entornos de escritorio**
   (solo Fedora y Sway; en particular, nada del entorno de escritorio del autor).
   Excepción aprobada por el usuario, limitada a las piezas de GNOME que necesita
   Nautilus, el segundo explorador elegible: los paquetes `nautilus` y
   `nautilus-python` de Fedora (con lo que `dnf5` arrastre como dependencias
   suyas), el id `org.gnome.Nautilus.desktop`, los nombres de color de libadwaita
   y el menú «Abrir terminal aquí» (`scripts/nautilus-terminal.py`). Thunar sigue
   por defecto; Nautilus solo se instala a petición de la persona y solo en
   Fedora. No autoriza otras aplicaciones ni dependencias de GNOME, ni texto que
   lo ponga de referencia (regla 9).
6. **Sin merge con CI en rojo ni sin revisión independiente.**
7. **Toda revisión comprueba las reglas 1 y 2.**
8. **El código específico de otra distribución (Arch) no puede ejecutarse en
   Fedora:** debe quedar protegido por la detección de distribución y no
   mostrarse.
9. **Sin comparaciones con otros sistemas o escritorios.** El código, los
   comentarios, los textos i18n y la documentación no comparan ni nombran
   Windows 11, macOS u otros sistemas como referencia de diseño («como en
   Windows», «as in macOS», «like Windows»): esto es Linux, Fedora y Sway. Se
   permiten las funciones legítimas que tratan programas de Windows (`.exe`,
   máquina virtual de Windows, Wine/Proton).

**Elevación de privilegios (descripción de lo que hace el código, no una
excepción a las reglas).** El shell corre como el usuario: «solo se eleva
un comando concreto tras una acción del usuario». Hay tres vías, y los
comandos que se citan son ejemplos, no una lista completa (la referencia es el
código):

- `sudo` en una terminal que pide la clave (`sudo -v` solo valida la clave). El
  shell y sus menús lo lanzan como `/usr/bin/sudo --` con rutas absolutas: por
  ejemplo `/usr/bin/sudo -- /usr/bin/dnf5 …`, `systemctl enable --now` o un
  `/usr/bin/python3 -I -c` con un programa fijo de este repositorio (el que
  comprueba el SHA-256 de los RPM descargados, ChatGPT y umu-launcher, y ejecuta
  `dnf5`, o el que sustituye `/etc/fstab`). `scripts/install.sh` y
  `scripts/bootstrap.sh` usan el `sudo` que encuentra `type -P` en el `PATH`,
  sin `--`.
- `pkexec` (Polkit): por ejemplo `firewall-cmd`, `setsebool` o `udevadm`; y,
  desde la ventana de progreso, que no tiene terminal, el mismo programa fijo que
  comprueba e instala los RPM de ChatGPT y umu-launcher, en lugar de `sudo`.
- Peticiones que el usuario hace desde su sesión y que Polkit autoriza en el
  servicio, sin `sudo` ni `pkexec`: por ejemplo firewalld y systemd por D-Bus,
  `flatpak --system`, `udisksctl`, `nmcli` o la energía con logind.

Solo en Arch, protegido por la regla 8: `pacman` (con `sudo` o `pkexec`,
directo o a través de `makepkg --install` y del ayudante AUR) y `paccache`
(con `pkexec`).

`tests/unit/test_project_rules.py` comprueba automáticamente la regla 1 sobre los
archivos versionados de `.github/`, `bin/`, `config/`, `docs/`, `examples/`,
`i18n/`, `lib/`, `scripts/`, `shell/`, `systemd/`, `themes/` y de la raíz. Quedan
fuera `AGENTS.md` y `CHANGELOG.md` (deben citar los términos prohibidos para
enunciar las reglas y su historial) y `tests/` (esa prueba cita los patrones que
detecta). No omite ningún archivo en silencio: los que no son UTF-8 se leen con
`errors="replace"`.

Regla 1. Detecta SwayFX (`swayfx`, `sway-fx`, `scenefx`, `layer_effects`,
`blur_radius`, `corner_radius`), cualquier activación de COPR (`dnf copr enable`,
también en listas, con tabuladores o con `config-manager`/`yum-config-manager`
`--add-repo`, `addrepo` o `--from-repofile`), la instalación de un paquete desde
una URL (`dnf install https://…rpm`, `rpm -ivh https://…`), cualquier
`flatpak remote-add` o `remote-modify` y las descargas ejecutadas por un shell:
`curl … | sh` (también hacia `python`, `perl`, `ruby` o `node`, y con `sudo -u root`,
`env`, `-E` o `--` delante), `bash <(curl …)`, `eval`, `source` o `.` con
`"$(curl …)"` (también con `<<<`), `sh -c "$(curl …)"` y descargar a un fichero
(`-o`, `--output` o una redirección) y ejecutarlo en la misma línea lógica
(`&& sh f`, `; bash f`, `chmod +x f && ./f`, `source f`). Una tubería sin descarga
previa (`x | sh`) ejecuta contenido local y no es un hallazgo. También detecta
otros intérpretes y envoltorios (`csh`, `pwsh`, `lua`, `php`, `python3.12`; `sudo`,
`doas`, `pkexec`, `nice`, `exec`, `nohup`…), `xargs` hacia un shell, descargas con
nombre implícito (`wget URL && sh index.html`, `--remote-name`), descargas escritas
en la configuración de repositorios (`/etc/yum.repos.d`, `*.repo`), otras formas de
activar repositorios y claves (`--repofrompath`, `setopt …enabled=1`, `rpm --import`
con una descarga, RPM Fusion, EPEL, Terra), `flatpak install` desde una URL o un
fichero, `pip`/`pipx`/`uv`/`npm`/`pnpm`/`yarn`/`gem`/`cargo` con URL o globales, y
descargas ejecutadas desde Python (`urlopen`/`urlretrieve` seguidos de `subprocess`,
`os.system`…, en la misma línea o en las siguientes). Las líneas lógicas se unen
también tras `&&`, `||` y `|` (no las filas de tablas ni `run: |`), y detecta además
descargar a un fichero y ejecutarlo en una línea posterior sin comprobar antes una
suma o una firma (el flujo verificado de `docs/INSTALACION.md` no es un hallazgo),
`curl … | source /dev/stdin`, `x=$(curl …)` ejecutado después (`eval "$x"`,
`sh -c "$x"`, `echo "$x" | sh`), `git clone` de un repositorio ajeno seguido de su
instalador (el repositorio propio queda exento), un `.repo` escrito sin descargador
(`tee`, `cp`, `write_text`), `config-manager --set-enabled`/`--enablerepo` con un
repositorio que no sea oficial, `pip`/`pipx`/`gem`/`go`/`snap`/`brew install` sin
URL y los comandos y claves de SwayFX (`blur enable`, `shadows enable`,
`blur_passes`, `default_dim_inactive`…). Las excepciones son
exactamente las de la lista de la regla 1; la prueba solo necesita eximir las que
encajan en un patrón: COPR `jdxcode/mise`, limitada a
`shell/modules/startmenu/maintenance.py` y a sus literales exactos con límites de
token (`jdxcode/mise-evil`, `evil/jdxcode/mise` o `…:jdxcode:mise-evil` fallan); el
remoto Flathub de usuario de ese mismo archivo
(`flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo`;
cualquier otro remoto, o el mismo en otro archivo, falla); `npm install -g` con
`--ignore-scripts` y `--prefix`, y el `.flatpakref` de Steam construido con la
constante `FLATHUB`, también solo en ese archivo. Cualquier otra fuente externa
exige ampliar la lista de la regla 1 con la aprobación del usuario.

Las herramientas de IA se comprueban además sobre el árbol sintáctico, porque la
URL, la lista de argumentos y la ejecución están lejos entre sí: `AI_TOOLS`
(nombres, métodos y fuentes) debe coincidir con la lista de la regla 1(f) y con
`APPROVED_AI_TOOLS` de la prueba. El binario de cada herramienta es su nombre,
salvo `agy` para `antigravity`. Cada línea de esa lista, y cualquier otra viñeta
de la regla 1, debe tener exactamente el formato ``- `nombre` · `método` · `fuente` ``.
`AI_TOOLS` es un diccionario literal de tuplas que su
archivo solo lee como `x in AI_TOOLS` (o `not in`), `for … in AI_TOOLS` (o `.items()`),
`AI_TOOLS[x]` y `AI_TOOLS.get(x)`: cualquier otro uso, y cualquier mención desde
otro archivo de código Python, falla. El texto completo de la regla 1 debe
coincidir con `APPROVED_RULE_1` de la prueba (sin contar los saltos de línea):
una herramienta añadida en prosa, en una tabla o en otra viñeta, o una condición
reescrita, falla. Ningún archivo de código puede nombrar la URL (`http`, `https`,
`ftp` o `ftps`) de un instalador ajena a la lista: lo es la que lleva en cualquier
parte una de las extensiones `.sh`, `.bash`, `.rpm`, `.deb`, `.py`, `.run`, `.ps1`
o `.appimage`, y la que nombra un archivo (último tramo de la ruta, consulta o
fragmento) con una extensión distinta de `.git`, `.html`, `.json`, `.png` y
`.svg`. Tras el nombre del servidor, una extensión cuenta si tiene al menos una
letra (`.7z` sí, el `.0` de `v1.0` no) y no la sigue una letra, un número, `_` ni
otra extensión: valen una variable, `\n`, `,`, `;`, `|`, `]`, `@` o `-`. En el
nombre del servidor tampoco puede seguirla `-` ni `.` y más texto. La URL se lee
entera, con sus paréntesis y sus variables `{…}`, `${…}` y `$(…)`; fuera de estas,
termina en un espacio, una comilla, `<`, `>`, `}` o un `)` sin su `(`, y `%XX` se
decodifica una vez. Se busca línea a línea. No ve, por ejemplo, una URL concatenada,
partida en varias líneas, escrita con escapes de cadena, con uno de esos finales
antes de la extensión, cuya extensión o esquema salgan de una variable, con otro
esquema o codificada dos veces, ni una URL sin extensión de archivo o con una
extensión no citada seguida de más ruta.
Además,
en el código Python de `bin/`, `lib/`, `scripts/` y `shell/`, lo que nombra como
orden un programa de esta lista cerrada: descarga (`curl`, `wget`, `wget2`,
`aria2c`), ejecutores de paquetes (`npm`, `npx`, `pnpm`, `pnpx`, `yarn`, `bun`,
`bunx`, `uv`, `uvx`, `pipx`, `deno`, `corepack`) y shells (`bash`, `rbash`, `sh`,
`dash`, `ash`, `zsh`, `ksh`, `mksh`, `csh`, `tcsh`, `fish`, `yash`, `busybox`,
`pwsh`), debe coincidir texto a texto, por archivo y función, con
`APPROVED_PROCESS_REFERENCES`: listas y tuplas (con la constante, la ruta
absoluta o `which()`, o con el nombre, o una línea de órdenes que empiece por
él, en cualquier posición que no siga a un gestor de paquetes), asignaciones del
programa, claves y valores de diccionario, valores por defecto de parámetros,
argumentos de `subprocess`, `exec*`, `spawn*`, `append`, `insert` (por posición
o con `args=`, `argv=`, `file=`, `path=` o `program=`) o `executable=`, y toda
llamada con `shell=` distinto de `False` (también por posición en
`subprocess`), y toda llamada con algún argumento, por posición o por nombre,
a `os.system`, `os.popen`, `getoutput`, `getstatusoutput` o
`create_subprocess_shell`, y toda cadena que sea el nombre en mayúsculas de la
constante de uno de esos programas (`globals()["BASH"]`,
`getattr(webicons, "CURL")`). Lee texto, `bytes` y
f-strings sin variables, y los argumentos de
`map(available, …)` (la tupla que solo pregunta si existen no es una orden).
Lee también
lo que dan `or`, `… if … else …`, `:=`, `str()`, `Path()` y `os.fspath()`, y los
nombres importados (`from … import` o `import … as`): cuentan el nombre escrito y
todos los nombres reales que el archivo le asigna al importar. De una llamada a
`subprocess` (`subprocess.…`, `import subprocess as …` o `from subprocess import
…`) lee además el `**`, que es un hallazgo salvo que sea un diccionario literal de
claves constantes (o varios elegidos con `or` o `… if … else …`) sin `shell`,
`executable` ni `args`. La prueba lee el código, no los valores: no ve, por ejemplo, un nombre
construido al ejecutar (concatenado, `shlex.split`, `globals()["AI_" +
"TOOLS"]`), un nombre a secas guardado en una variable, un diccionario o un valor
por defecto, una función que devuelve el programa (`return BASH`), el programa
dentro de un conjunto o de una comprensión o entregado a una llamada no citada
(`functools.partial`, `appendleft`), `which(cmd=…)`, una ruta transformada por un
método o una función (`Path(BASH).resolve()`, `os.path.realpath(BASH)`), los
argumentos desempaquetados con `*`, una función o un módulo
renombrados por asignación (`r = subprocess.run`, `sp = subprocess`), el programa
pasado a otra función propia, una línea de órdenes pegada a su opción
(`--split-string=bash x`), un programa fuera de la lista cerrada (como `python`
o `perl`), la ejecución directa del archivo descargado ni un cambio del contenido
de una variable ya aprobada (como `path` en `[BASH, str(path)]`).

Parte de esos huecos la cubren listas blancas sobre el mismo código Python. Son
una red de seguridad estática, no un analizador completo: toda
ruta de programa (`/usr/bin/`, `/usr/sbin/`, `/bin/`, `/sbin/`,
`/usr/local/bin/`, `/usr/libexec/`) escrita en una cadena debe estar en
`APPROVED_PROGRAM_PATHS`; el programa escrito a secas en la propia llamada de
`subprocess`, `os.exec*`, `os.spawn*`, `os.posix_spawn*` o
`create_subprocess_exec` debe ser una de esas rutas (también `executable`, por
nombre o por posición en `run`, `Popen`, `call`, `check_call` y `check_output`);
`shutil.which` solo busca
los nombres de `APPROVED_WHICH` o en los sitios de `APPROVED_DYNAMIC_WHICH`; y
cada mención de una tabla con programas (`AI_TOOLS`, `COMPONENTS`,
`CORE_PACKAGES`; también `COMPONENTS['curl'][0]`), salvo `in` y `not in`, debe
estar en `APPROVED_HOLDER_READS`, y una tabla nueva de módulo o de clase, asignada
con `=` o `:=` (también con `dict(…)`), debe añadirse a `PROGRAM_HOLDERS`. Los
límites que se citan en esta sección son ejemplos, no exhaustivos: un detector
estático siempre tendrá otra forma que no ve. Quedan, por ejemplo: un programa,
una ruta o el nombre de una tabla construidos al ejecutar; una variable cambiada
después de una lectura aprobada (como `binary` de `COMPONENTS`); un programa fuera
de la lista cerrada y sin ruta pasado a una función del repositorio; una tabla
construida dentro de una función o con otra llamada (`OrderedDict(…)`,
`SimpleNamespace(…)`); y el código que no es Python. Eso queda para la revisión,
igual que los casos siguientes.

Casos de las listas blancas que no se detectan (ejemplos, no exhaustivos):
- el argv o el programa escrito como otra expresión (envuelto en una llamada,
  cortado, repetido, indexado, en una comprensión, desempaquetado o a la derecha de
  una concatenación, de la que solo se lee el lado izquierdo):
  `subprocess.run(list(["evil", u]))`, `subprocess.run(["evil", u][:])`,
  `subprocess.run(["evil"] * 1)`, `subprocess.run([["evil"][0], u])`,
  `subprocess.run([x for x in ("evil", u)])`, `subprocess.run(*[["evil", u]])`,
  `subprocess.run([] + ["evil"])`.
- una función o un módulo obtenidos por su nombre escrito, sin asignarlos:
  `getattr(os, "system")(line)`, `getattr(subprocess, "run")(["evil"])`,
  `getattr(shutil, "which")("evil")`, `__import__("subprocess").run(["evil"])` o
  `which("evil")` tras `from shutil import *`.
- una tabla nueva de módulo ligada sin `=` ni `:=`, que no se exige en
  `PROGRAM_HOLDERS`: `for T in ({"a": "npm"},):`.
- una URL escrita con escapes de cadena: `"https:\/\/evil.example/i.sh"`,
  `"https://evil.example/i.\x73h"`, `"https://evil.example/i\u002esh"`.
- una ruta precedida sin separación por una letra, un número, `_`, `.`, `~` o `-`,
  como la pegada a su opción: `"-x/usr/bin/evil"`.
- un argv guardado en una variable antes de ejecutarlo, si su programa está fuera
  de la lista cerrada y no lleva ruta o la lleva fuera de los directorios citados:
  `argv = ["/opt/evil", u]`.

Regla 9, en los mismos archivos. Detecta los nombres `macOS`, `Windows 10`,
`Windows 11` (también en minúsculas) y `Win10`/`Win11`, `Mac dock`/`Mac menu bar`,
las formas `macOS-style`, `Windows-like`, `KDE-inspired`… y las frases comparativas
(«como (en)», «igual que (en)», «al estilo de», «tipo», «like», «as in», «similar
to», «inspired by», «modeled after», «copied from»…, con o sin artículo) seguidas
de `Windows`, `Mac`, `macOS`, `KDE`, `GNOME`, `Plasma`, `Cinnamon`, `Xfce` o
`Hyprland`; también «lo mismo que», «parecido a», «a la», «resembles»…, versiones
antiguas de Windows, `OS X`, la barra de tareas o el menú Inicio de Windows y «para
quien llega de Windows». Cubre también cualquier otro sistema o escritorio como
referencia (Apple, iOS, Android, ChromeOS, Ubuntu, Debian, Finder…) tras una frase
comparativa («basado en», «a diferencia de», «mejor que (en)», «para usuarios de»,
«compared to», «unlike», «instead of»…), dos sistemas nombrados juntos («Windows y
GNOME») y «X lo hace»/«X does it». No es un hallazgo hablar de programas, de la máquina virtual o de
ventanas de Windows (`Select a Windows program`), de una dirección MAC ni de
`gnome-keyring`: `Windows`, `Mac` y `Plasma` distinguen mayúsculas.

Regla 8, solo en el código (`.py`, `.sh`, `.qml`, `.js` y `bin/`; no en docs,
i18n ni README, que explican las distribuciones admitidas). Detecta `pacman`,
`pacman-conf`, `paccache`, `makepkg`, `yay`, `paru`, `apt`, `apt-get`, `dpkg` y
`ufw` como palabra completa fuera de la lista exacta de archivos y palabras
aprobados (`APPROVED_ARCH_CODE` en la prueba: `scripts/install.sh`,
`shell/modules/about/system_details.py`, `lib/swayshell/system_information.py`,
`shell/modules/startmenu/cleanup.py`, `shell/modules/startmenu/maintenance.py`
y los archivos del panel de cortafuegos), y comprueba que cada archivo aprobado
conserve su marca de detección de distribución. `ufw` está permitido en el panel
de cortafuegos porque es uno de sus dos motores (con firewalld) y está empaquetado
en Fedora. La comprobación es por archivo: que la detección envuelva cada uso
concreto sigue siendo cosa de la revisión (regla 7).

No comprueba la regla 2 (sondeos): eso lo cubre la revisión (regla 7). Tampoco es
un análisis semántico: son patrones, y una forma nueva de eludirlos exige ampliar
la prueba, con un caso positivo y uno negativo.
