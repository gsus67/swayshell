# Portales y llavero en Sway (Fedora)

El instalador ofrece como opcionales `sway-systemd`, `xdg-desktop-portal`,
`xdg-desktop-portal-wlr`, `xdg-desktop-portal-gtk`, `gnome-keyring`,
`libsecret` y la fuente de emoji de Noto en color. Usa el flujo habitual de
confirmación y terminal flotante; un paquete opcional ausente no bloquea
la instalación.

Se crea `~/.config/xdg-desktop-portal/sway-portals.conf` (o bajo
`XDG_CONFIG_HOME` si es absoluto) solo si no existe. Se conservan los
archivos y enlaces del usuario, incluso al reinstalar o desinstalar.
La selección predeterminada es `wlr;gtk`: wlr proporciona captura y
compartición de pantalla; GTK proporciona Settings y FileChooser;
Secret usa gnome-keyring.

Al iniciar Sway se importa el entorno de Wayland a D-Bus y systemd de
usuario con `XDG_CURRENT_DESKTOP=sway` y `XDG_SESSION_TYPE=wayland` (sin esta, los
programas Electron eligen X11). Cierra y abre la sesión después
de instalar o actualizar para que todo lo que se lanza reciba el entorno nuevo.
Sway no ejecuta los `exec` al recargar: por eso, al instalar desde una sesión de Sway
(salvo con `--no-reload`) el instalador lanza además el script de sesión de
`sway-systemd`, que termina solo si `sway-session.target` ya está activo.
`sway-systemd` aporta `/etc/sway/config.d/10-systemd-session.conf`, que arranca
`sway-session.target` y con él `graphical-session.target`; los portales dependen
de ese objetivo y sin él fallan con «Dependency failed». El bloque que swayshell
añade a la configuración de Sway lo carga con
`include /etc/sway/config.d/*-systemd-*.conf` (ver `docs/INSTALACION.md`); surte efecto
al reiniciar Sway. En Fedora ese patrón carga también `10-systemd-cgroups.conf`, del mismo
paquete `sway-systemd`, que coloca cada aplicación que lanza Sway en su propio ámbito de
systemd. En Arch el mismo patrón encaja con `50-systemd-user.conf`, que solo
importa el entorno en systemd y D-Bus y no arranca `sway-session.target`. Sin el paquete
opcional `sway-systemd` nada arranca `sway-session.target` (salvo un `exec` propio tuyo), los
portales siguen fallando y el registro puede mostrar «Dependency failed» al arrancar la barra.
Los portales y `gnome-keyring-daemon` se activan bajo demanda mediante
los servicios D-Bus/systemd incluidos en sus paquetes; no se inicia otro
daemon manualmente ni se pasan contraseñas a comandos. Las unidades
`swayshell.service` y `swayshell-polkit.service` declaran `Wants=` y
`After=xdg-desktop-portal.service`: con el portal instalado y `graphical-session.target`
activo, systemd arranca el portal antes que la barra y que el agente polkit. No aplica si el
portal no está instalado; la unidad del portal de Fedora tampoco arranca si
`graphical-session.target` no está activo. Si el portal se cuelga al arrancar, esperan tanto
la barra como el agente polkit hasta que systemd corta ese arranque (`TimeoutStartSec` del portal).
Para que esa ordenación se cumpla, la línea de autoarranque del bloque gestionado usa
`systemctl --user try-restart swayshell.service` cuando `sway-session.target` está en la cola: el
objetivo arranca las unidades en orden. Con `restart`, antes de que el objetivo esté en la cola, `Wants=`
arrastra al agente polkit y al portal sin `graphical-session.target` y el portal falla con «Dependency
failed» (#522). La línea no comprueba nada al ejecutarse (sin sondeos): hay dos líneas fijas (`restart` y
`try-restart`) y la elección se hace al instalar, según la configuración. Se escribe `try-restart` si un
`exec` arranca el objetivo (`start`, `restart` o `reload-or-restart`), ya sea tuyo (en tu archivo o en
uno que incluyes) o el script de sesión de `sway-systemd` que llega a través de un `include` de
`/etc/sway/config.d/*`, o si la configuración carga `10-systemd-session.conf` y ese archivo existe al
instalar (`sway-systemd` está instalado). Un `include` carga ese archivo si su patrón, ya resuelto
(variables, `~` y ruta relativa al archivo que lo contiene), lo casa como un glob: `*` no cruza `/` ni
casa con un punto inicial. Las rutas se comparan como rutas reales, como hace Sway (`..` y enlaces
simbólicos cuentan; un mismo archivo no se carga dos veces). Un `include /etc/sway/config` solo cuenta
si ese archivo tiene un `include` así. El de Fedora es un `$(/usr/libexec/sway/layered-include …)`: no
se ejecuta, se sigue solo leyendo. Sus argumentos (con o sin comillas) son los patrones (con `${VAR:-defecto}`
resuelto) y se leen como mucho 63 archivos incluidos en toda la configuración, por orden de carga (los
siguientes no se leen; el tope cuenta cada archivo incluido cuya ruta
se puede resolver, menos el de atajos de swayshell: un directorio o un archivo sin permiso de lectura
también ocupa puesto; un include con más de 64 patrones, o un patrón con más de 1024 archivos, no se sigue), de modo que un `exec` del objetivo, o
el script de sesión, en `~/.config/sway/config.d` o en `/etc/sway/config.d` cuenta. De los archivos con
el mismo nombre se carga el del último patrón, por orden de nombre: un `10-systemd-session.conf` vacío
en `~/.config/sway/config.d` sustituye al del sistema y ese no se carga, mientras que una copia tuya
con el script cuenta. Solo se acepta `/usr/libexec/sway/layered-include`: otro comando, o un argumento
con `;`, `|`, `&`, `<`, `>`, comillas invertidas o paréntesis, no declara nada. En cualquier otro caso se escribe `restart` (en Arch, `50-systemd-user.conf` solo importa el entorno): nada
arranca el objetivo y la barra no arrancaría nunca con `try-restart`. **Tras instalar o quitar
`sway-systemd` hay que volver a ejecutar `scripts/install.sh`.** Si se quita el paquete sin hacerlo, la
línea sigue siendo `try-restart`, nada arranca el objetivo y la barra no arranca; si se instala sin
hacerlo, la línea sigue siendo `restart` y el portal puede fallar con «Dependency failed». El bloque no
arranca `sway-session.target`: lo arranca el script de sesión de `sway-systemd`, que termina si el objetivo
ya está activo. Cuando el instalador lanza ese script y el objetivo aún no está activo, detiene antes la
barra y el agente polkit y deja que el objetivo los arranque en orden.

El desbloqueo automático del llavero por PAM depende de la configuración
del gestor de inicio de sesión. Este proyecto **no modifica `/etc/pam.d`**.
Si tu sesión no lo desbloquea, desbloquéalo desde una aplicación de gestión
de llaveros; instalar el paquete o activar su servicio no lo desbloquea.
