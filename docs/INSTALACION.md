# Instalar swayshell en Fedora

```sh
curl -fsSL https://raw.githubusercontent.com/gsus67/swayshell/main/scripts/bootstrap.sh | bash
```

`bootstrap.sh` ofrece instalar Git si falta y descarga la rama `main` del
repositorio oficial en `~/.local/share/swayshell-src`. El origen es fijo. Al
repetir el comando, comprueba el `origin` y que la copia esté limpia, y
actualiza con `--ff-only`. Ejecuta el instalador publicado en `main` en ese
momento, por lo que la confianza recae en el repositorio oficial.

El instalador comprueba `quickshell`, `sway`, `swaybg`, `foot`, `git`, `python3`,
`python3-gobject-base` y `glib2`.
El bootstrap y el instalador abren el gestor de paquetes en una ventana
flotante cuando pueden usar `foot` y `swaymsg` en una sesión activa de Sway.
Si la ventana flotante no está disponible, usan el terminal interactivo actual.
Sin ninguna de esas opciones, se omite la instalación de paquetes incluso
con `--yes`.
swayshell requiere Python 3.11 o posterior y un gestor de usuario de systemd.

El instalador incluye siempre `bubblewrap` (`bwrap`) e `icoutils` (`icotool` y
`wrestool`) en la confirmación general de dependencias. Se usan para extraer
los iconos de programas de Windows en un entorno aislado. Si falta algún
paquete en los repositorios, el instalador avisa y continúa.

El instalador ofrece por separado las fuentes de iconos (`cascadia-mono-nf-fonts`
y `google-noto-sans-symbols-2-fonts` en Fedora). Para los símbolos Unicode,
cualquiera de `Noto Sans Symbols 2`, `Symbola` o `DejaVu Sans` cubre el requisito.
También ofrece Chromium (si falta un
navegador compatible), Flatpak, btop, BlueZ, luz nocturna (`gammastep` si faltan
`wlsunset` y `gammastep`), fastfetch, fzf, el grupo Thunar, GVfs y Papirus-Dark,
y las aplicaciones predeterminadas Mousepad, imv y mpv.

También ofrece, en grupos con su propia confirmación, las herramientas que
el shell ejecuta para que cada función esté disponible (los nombres de paquete
son los de Fedora y Arch):

| Grupo | Paquetes | Función |
|---|---|---|
| Punto de acceso | `qrencode`, `wl-clipboard` | QR y copia de los datos del hotspot |
| Red | `NetworkManager`/`networkmanager`, `curl`, `iputils` | Wi-Fi, test de velocidad y latencia |
| VPN | `wireguard-tools` | WireGuard |
| Cortafuegos | `firewalld` | Panel del cortafuegos (también vale `ufw`) |
| Controladores y firmware | `pciutils`, `fwupd` | Entradas del menú de inicio |
| Energía y brillo | `power-profiles-daemon`, `brightnessctl` | Perfiles de energía y brillo |
| Audio | `pipewire`, `wireplumber` | Volumen y dispositivos |
| Privilegios | `polkit`, `systemd-udev` (Fedora) o `systemd` (Arch) | `pkexec` y regla udev del dispositivo Corsair |
| Bloqueo | `swaylock`, `swayidle`, `procps-ng` | Pantalla de bloqueo |
| Escritorio | `libnotify`, `glib2`, `desktop-file-utils` | Notificaciones y lanzamiento de aplicaciones |

El instalador no activa ni inicia servicios del sistema (NetworkManager,
firewalld, fwupd, power-profiles-daemon): solo instala los paquetes. Si un
paquete no se instala, las funciones que lo necesitan quedan deshabilitadas y
el instalador avisa de `qrencode`, `wl-copy`, `fwupdmgr` y `lspci` como último
recurso. Un agente de polkit no se instala: usa el de tu sesión. Puedes rechazar
cualquiera y continuar. Intro acepta cada propuesta de instalación (`[S/n]`). El
fin de entrada o la ausencia de terminal interactiva cancela la propuesta.
El instalador muestra el comando antes de
ejecutarlo y usa los repositorios verificados del sistema. Para registrar
las aplicaciones predeterminadas usa el idioma configurado en swayshell,
luego `LANG` y, si ese idioma no está disponible, español.

**mise** es una dependencia. Si falta, la instalación se ofrece en una
terminal flotante durante la instalación en Sway o al iniciar swayshell por
primera vez. La terminal muestra los comandos y espera confirmación.

Las entradas de **Instalar** ofrecen las dependencias que falten. Si hace
falta preparar Flatpak o Flathub, pulsa **Actualizar** en su ventana para ver
el catálogo. **Actualizar swayshell** requiere una copia Git del repositorio
oficial. Primero consulta el repositorio y muestra, en el idioma configurado,
la lista de arreglos y cambios nuevos (viñetas breves, sin hashes ni
estadísticas de Git). Si no hay cambios, avisa con «Ya estás al día» y termina.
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
sin actualizar ni descargar la copia, pasa `--dry-run`. Con la tubería, los
argumentos van después de `bash -s --`, por ejemplo `bash -s -- --dry-run`.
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

El autoarranque usa un bloque marcado en `~/.config/sway/config` (o en
`$XDG_CONFIG_HOME/sway/config`). Si existe el archivo prioritario
`~/.sway/config`, el instalador usa ese archivo. Si falta la configuración
de Sway, crea una con una base propia que define `Mod4`, foot y atajos para
abrir la terminal, gestionar ventanas, cambiar de espacio, recargar y salir.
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
- El instalador retira `sway-bar.service`. Si detecta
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
los valores por defecto y los módulos integrados. El archivo del usuario se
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

La desinstalación retira los bloques de autoarranque y de login en `tty1`,
restaura las directivas comentadas y deshabilita, detiene y elimina la unidad.
Las directivas se restauran incluso si ya retiraste el bloque de autoarranque.
Si el archivo de Sway sigue tal como quedó tras instalar,
recupera los bytes originales. Para aplicar la restauración en una sesión
abierta, ejecuta `swaymsg reload`. La desinstalación también quita los enlaces
a este repositorio y conserva `config.json`, los módulos del usuario, el
estado y las copias de seguridad.
