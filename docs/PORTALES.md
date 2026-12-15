# Portales y llavero en Sway (Fedora)

El instalador ofrece como opcionales `xdg-desktop-portal`,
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
Los portales y `gnome-keyring-daemon` se activan bajo demanda mediante
los servicios D-Bus/systemd incluidos en sus paquetes; no se inicia otro
daemon manualmente ni se pasan contraseñas a comandos.

El desbloqueo automático del llavero por PAM depende de la configuración
del gestor de inicio de sesión. Este proyecto **no modifica `/etc/pam.d`**.
Si tu sesión no lo desbloquea, desbloquéalo desde una aplicación de gestión
de llaveros; instalar el paquete o activar su servicio no lo desbloquea.
