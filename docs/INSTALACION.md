# Instalar swayshell en Fedora

```sh
curl -fsSL https://raw.githubusercontent.com/gsus67/swayshell/main/scripts/bootstrap.sh | bash
```

`bootstrap.sh` ofrece instalar Git si falta y descarga la rama `main` del
repositorio oficial en `~/.local/share/swayshell-src`. El origen es fijo. Al
repetir el comando, comprueba el `origin` y que la copia esté limpia, y
actualiza con `--ff-only`. Ejecuta el instalador publicado en `main` en ese
momento, por lo que la confianza recae en el repositorio oficial.

El instalador ofrece instalar `quickshell`, `sway`, `foot`, `git` y `python3`
desde `fedora` y `updates`. El bootstrap y el instalador ejecutan el gestor de
paquetes en la terminal actual. Si `foot` ya está instalado y hay una sesión
Sway activa, lo abren en una ventana flotante de `foot`. swayshell requiere
Python 3.11 o posterior y un gestor de usuario de systemd.

El instalador ofrece por separado Chromium (si falta un navegador compatible),
Flatpak, btop, BlueZ, luz nocturna (`gammastep` si faltan `wlsunset` y
`gammastep`), fastfetch, fzf y el grupo Thunar, GVfs y Papirus-Dark. Puedes
rechazar cualquiera y continuar. En un
terminal, Intro acepta cada propuesta de instalación (`[S/n]`). Sin terminal o
al recibir fin de entrada, la propuesta se rechaza. El instalador muestra el
comando exacto antes de ejecutar `sudo` y usa los repositorios oficiales de
Fedora. Si vas a usar Flatpak, configura los remotos que necesites por separado.

Las acciones del menú que dependen de estas herramientas quedan atenuadas
cuando falta alguna. Selecciona la fila para ver el requisito en la línea
inferior. Para instalar aplicaciones de Flathub desde el menú, configura ese
remoto en Flatpak. Tras añadir una herramienta o un remoto, vuelve a abrir
el menú. **Actualizar swayshell** requiere que la instalación apunte a una
copia Git del repositorio oficial.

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
de Sway, crea una que incluye `/etc/sway/config`. Si inicias Sway con una
ruta personalizada mediante `--config`, haz que esa configuración incluya
el bloque instalado. La primera modificación de un archivo existente deja
una copia privada `config.swayshell.bak` junto a él.

El instalador comenta los bloques de nivel superior `bar { … }` del archivo
personal con el prefijo `#swayshell-disabled# `. Si quieres conservar tu barra
al instalar, usa `scripts/install.sh --keep-original-bar`. La opción también
restaura los bloques de barra que comentó una instalación anterior. Si el
instalador detecta una orden `exec` o `exec_always` que lanza directamente
`waybar`, `swaybar`, `eww` o `ags`, indica dónde revisarla. Esas órdenes y los
paquetes se conservan.

Si tu configuración carga `/etc/sway/config`, la barra predeterminada puede
seguir apareciendo. Puedes desactivarla desde tu configuración personal.
Si usas `sway-config-fedora`, crea un archivo vacío llamado
`90-bar.conf` en `${XDG_CONFIG_HOME:-$HOME/.config}/sway/config.d/` para
anular el fragmento de Fedora. Si ya tienes ese archivo, edítalo para quitar
el arranque de la barra. Si la barra se define directamente en
`/etc/sway/config`, sustituye la línea `include /etc/sway/config` en tu
configuración personal por el contenido de ese archivo y comenta el bloque
`bar { … }` en tu copia. Conserva el bloque de autoarranque de swayshell.

El bloque importa `WAYLAND_DISPLAY` y `SWAYSOCK` a systemd e inicia
`swayshell.service` al entrar en Sway. Si ambas variables están definidas y
`SWAYSOCK` apunta a un socket Unix, el instalador importa el entorno, limpia
el estado de fallo del servicio y lo inicia o lo reinicia si ya está activo.
Después ejecuta `swaymsg reload`. Usa `--no-reload` para aplazar la recarga.
Si Waybar sigue abierto en la sesión, el instalador avisa y puedes cerrarlo
manualmente.
Fuera de Sway, el instalador prepara el arranque para el siguiente inicio de
sesión. Con `--dry-run` muestra qué ocurriría sin escribir ni recargar Sway.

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

La desinstalación retira el bloque de autoarranque, quita los prefijos de
los bloques de barra que comentó el instalador y detiene y elimina la unidad
instalada. La barra se restaura incluso si ya retiraste el bloque de
autoarranque. Si el archivo de Sway sigue tal como quedó tras instalar,
recupera los bytes originales. Para aplicar la restauración en una sesión
abierta, ejecuta `swaymsg reload`. La desinstalación también quita los enlaces
a este repositorio y conserva `config.json`, los módulos del usuario, el
estado y las copias de seguridad.
