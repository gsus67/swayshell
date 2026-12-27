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
al reiniciar Sway. En Arch el mismo patrón encaja con `50-systemd-user.conf`, que solo
importa el entorno en systemd y D-Bus y no arranca `sway-session.target`.
Los portales y `gnome-keyring-daemon` se activan bajo demanda mediante
los servicios D-Bus/systemd incluidos en sus paquetes; no se inicia otro
daemon manualmente ni se pasan contraseñas a comandos. Las unidades
`swayshell.service` y `swayshell-polkit.service` declaran `Wants=` y
`After=xdg-desktop-portal.service`: con el portal instalado y `graphical-session.target`
activo, systemd arranca el portal antes que la barra y que el agente polkit. No aplica si el
portal no está instalado o `graphical-session.target` no está activo. Si el portal se cuelga
al arrancar, la barra espera hasta que systemd corta ese arranque (`TimeoutStartSec` del portal).
Para que esa ordenación se cumpla, la línea de autoarranque del bloque gestionado usa
`systemctl --user try-restart swayshell.service` cuando la configuración arranca
`sway-session.target` (`10-systemd-session.conf` existe y se carga, o un `exec` propio lo
arranca): el objetivo arranca las unidades en orden. Con `restart`, antes de que el objetivo
esté en la cola, `Wants=` arrastra al agente polkit y al portal sin `graphical-session.target`
y el portal falla con «Dependency failed» (#522). Si nada arranca el objetivo (no existe
`10-systemd-session.conf`; en Arch, `50-systemd-user.conf` solo importa el entorno), la línea
sigue usando `restart` o la barra no arrancaría nunca. Al volver a ejecutar `scripts/install.sh`
el bloque se actualiza a la variante que corresponde.

El desbloqueo automático del llavero por PAM depende de la configuración
del gestor de inicio de sesión. Este proyecto **no modifica `/etc/pam.d`**.
Si tu sesión no lo desbloquea, desbloquéalo desde una aplicación de gestión
de llaveros; instalar el paquete o activar su servicio no lo desbloquea.
