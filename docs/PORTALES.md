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
usuario con `XDG_CURRENT_DESKTOP=sway`. Cierra y abre la sesión después
de instalar para que los servicios activados reciban el entorno nuevo.
`sway-systemd` aporta `/etc/sway/config.d/10-systemd-session.conf`, que arranca
`sway-session.target` y con él `graphical-session.target`; los portales dependen
de ese objetivo y sin él fallan con «Dependency failed». El bloque que swayshell
añade a la configuración de Sway lo carga con
`include /etc/sway/config.d/*-systemd-*.conf` (ver `docs/INSTALACION.md`); surte efecto
al reiniciar Sway. En Fedora ese patrón carga también `10-systemd-cgroups.conf`, del mismo
paquete `sway-systemd`, que coloca cada aplicación que lanza Sway en su propio ámbito de
systemd. En Arch el mismo patrón encaja con `50-systemd-user.conf`, que solo
importa el entorno en systemd y D-Bus y no arranca `sway-session.target`. Sin el paquete
opcional `sway-systemd` nada arranca `sway-session.target` (salvo un `exec` propio tuyo) y los
portales siguen fallando.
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
objetivo arranca las unidades en orden. Con `restart`, antes de que el objetivo
esté en la cola, `Wants=` arrastra al agente polkit y al portal sin `graphical-session.target`
y el portal falla con «Dependency failed» (#522). Si `10-systemd-session.conf` lo arranca, la línea
comprueba al ejecutarse (`test -e`, sin sondeos) que el archivo existe y, si no, usa `restart`: instalar
o quitar después `sway-systemd` no deja la barra sin arrancar ni trae el aviso de vuelta. Con un `exec`
propio que arranca el objetivo (`start`, `restart` o `reload-or-restart`, o el script de sesión de
`sway-systemd`) usa siempre `try-restart`; si nada lo arranca (en Arch, `50-systemd-user.conf` solo
importa el entorno) usa siempre `restart`, o la barra no arrancaría nunca. Al volver a ejecutar
`scripts/install.sh` el bloque se actualiza a la línea que corresponde.

El desbloqueo automático del llavero por PAM depende de la configuración
del gestor de inicio de sesión. Este proyecto **no modifica `/etc/pam.d`**.
Si tu sesión no lo desbloquea, desbloquéalo desde una aplicación de gestión
de llaveros; instalar el paquete o activar su servicio no lo desbloquea.
