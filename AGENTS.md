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
   protegido por la detección de distribución (regla 8); (e) las instalaciones que
   el usuario elige: el remoto Flatpak/Flathub de usuario, Flatpak y Steam
   (`.flatpakref` construido con la constante `FLATHUB`), `npm install -g` de
   Codex/OpenCode (con `--ignore-scripts` y `--prefix`), Proton-GE y la imagen de
   la máquina virtual de Windows (`podman pull …@sha256:…`, fijada por digest en
   `shell/modules/startmenu/windows_vm.py`).
2. **Sin sondeos.** Ningún comando de prueba al arrancar para detectar
   capacidades: la configuración declara lo que hay, no se averigua ejecutando.
3. **Sin telemetría ni conexiones externas.** Nunca desactivar SELinux,
   firewalld ni Polkit, ni ejecutar como root.
4. **Ningún error es menor.** Todo hallazgo se corrige.
5. **Sin texto ni dependencias de otras distribuciones o entornos de escritorio**
   (solo Fedora y Sway; en particular, nada del entorno de escritorio del autor).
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
