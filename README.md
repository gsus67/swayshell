# sway-bar

Barra de islas flotantes Catppuccin Mocha para Sway en Fedora 45, hecha con
Quickshell. La fase 0 comprueba la ventana de barra, los espacios de trabajo,
un popup interactivo, IPC y carga de QML. El paquete de referencia es la
[compilación de Fedora 45 basada en `dacfa9d`](https://packages.fedoraproject.org/pkgs/quickshell/quickshell/fedora-45.html).

## Prueba de humo

Arranca la VM y abre una sesión Sway en `tty1` con el usuario de SSH.
Desde el host, ejecuta:

```bash
tests/smoke/run-vm.sh
```

El runner instala `quickshell` y `grim` desde `fedora` y `updates`, imprime el
renderer y guarda una captura del popup en la VM. Deja la barra activa e
imprime las rutas de los artefactos y los comandos de IPC y parada.
Si la versión instalada de Quickshell difiere de la de referencia, emite un aviso.
Puedes indicar otra ruta al ejecutable `fedora-vm` con `FEDORA_VM`. Con `--clean`,
el runner detiene la barra y elimina la copia remota y los artefactos de esa ejecución.

En la VM, comprueba que el fondo se vea a través de la barra, que el espacio
resaltado cambie al cambiar de escritorio y que aparezca «qs.core cargado».
Pulsa «Abrir prueba», escribe en el campo y pulsa Esc. Ábrelo otra vez y
ciérralo con un clic fuera. Repite ambas pruebas tras abrirlo con el comando IPC
que imprime el runner.

Consulta la arquitectura prevista en [DISENO.md](docs/DISENO.md).
