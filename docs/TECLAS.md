# Teclas multimedia y capturas

SwayShell configura estos atajos en Sway:

| Tecla | Acción |
| --- | --- |
| Subir/bajar volumen | Pasos de 5 %, máximo 100 % |
| Silenciar audio/micrófono | Alterna el silencio del dispositivo predeterminado |
| Subir/bajar brillo | Pasos de 5 % con brightnessctl, si está disponible |
| Reproducir / pausa / siguiente / anterior | Control MPRIS mediante busctl |
| Print | Selecciona un área con el ratón, la guarda y la copia al portapapeles |
| Shift+Print | Guarda la pantalla completa, sin copiarla |
| Ctrl+Print | Copia la pantalla completa al portapapeles con grim y wl-copy |
| Super | Abre o cierra Inicio |
| Super+Espacio | Abre o cierra Inicio ([atajo nuevo](#atajos-nuevos)) |
| Super+Ctrl+Espacio | Alterna el foco entre ventanas flotantes y en mosaico ([atajo nuevo](#atajos-nuevos)) |
| Alt+F4 | Cierra la ventana enfocada ([atajo nuevo](#atajos-nuevos)) |
| Alt+Tab / Alt+Shift+Tab | Recorre las ventanas del layout actual, hacia delante o hacia atrás |
| Super+Tab | Abre o cierra la vista de tareas (solo `eleven` y `crystalshell`) |
| Super+E | Abre la pantalla de inicio de Archivos (`swayshellctl files`) |
| Ctrl+Shift+Esc | Abre el administrador de tareas flotante (`swayshellctl task-manager`) |
| Super+P | Abre o cierra la paleta de búsqueda (`swayshellctl search`; solo con el tema `crystalshell`, con otros no hace nada) |

### Atajos nuevos

Super+Espacio (Inicio), Super+Ctrl+Espacio (foco flotante, antes en
Super+Espacio) y Alt+F4 (cerrar) los reciben las instalaciones nuevas y quien no
haya cambiado ni añadido ningún atajo, al ejecutar el instalador o al actualizar.

Si cambiaste o añadiste algún atajo, en Ajustes o en tu configuración de Sway,
no se toca nada: tus teclas quedan como antes (Super+Espacio sigue alternando el
foco) y puedes poner los nuevos desde Ajustes. Ajustes mueve cada atajo, no lo
duplica: la tecla anterior deja de hacer esa acción. Mueve antes «Alternar foco
flotante» a Super+Ctrl+Espacio para que no se quede sin tecla. Tampoco se añaden
a una configuración de Sway propia que no use la base de SwayShell.

Alt+Tab recorre solo el layout actual (la división, las pestañas o la pila donde
está el foco), no todas las ventanas del espacio de trabajo. El instalador añade
cada uno de estos atajos (Alt+Tab, Alt+Shift+Tab, Super+Tab, Super+E,
Ctrl+Shift+Esc y Super+P) a su bloque de Sway solo si la combinación está
libre; si ya la usas para otra cosa, se conserva la tuya.

Volumen, brillo y multimedia funcionan también con la sesión bloqueada.
Volumen y brillo repiten al mantener la tecla: Sway activa la repetición por
defecto y ofrece `--no-repeat` para desactivarla; no admite `--repeat`.
Los controles usan el estado de audio y brillo que ya consulta el shell,
sin añadir otro OSD. Reproducir alterna reproducción/pausa; pausa solo pausa.
Con varios reproductores se controla el que está reproduciendo; si no hay
ninguno, el primero en pausa; y si tampoco, el primero listado por busctl.
Si varios reproducen a la vez, gana el primero listado.

Las capturas solo funcionan con la sesión desbloqueada. Print abre la selección
de área con `slurp`, guarda la captura de `grim` y la copia como `image/png` con
`wl-copy` (paquete `wl-clipboard`), lista para pegarla aunque el selector ya se
haya cerrado, y avisa con «Captura copiada». Si la copia falla, el archivo se
conserva y el aviso es «Captura guardada; no se pudo copiar». Si no se puede guardar, Print
copia la imagen igualmente y avisa con «Captura copiada; no se pudo guardar», y Shift+Print
avisa con «No se pudo capturar la pantalla». Escape cancela: no se crea ningún
archivo ni cambia el portapapeles. Mientras hay una selección abierta, volver a
pulsar Print no abre otra. Shift+Print no abre selector: guarda la pantalla
completa sin tocar el portapapeles.

Si faltan paquetes y no se puede ofrecer su instalación (sin `dnf5` o sin `foot`),
un aviso los nombra y se hace la captura que las herramientas presentes permitan:
sin `slurp`, Print toma la pantalla completa; sin `wl-clipboard`, la guarda sin
copiarla. Sin `grim` no hay captura, y Ctrl+Print necesita además `wl-clipboard`.

Print y Shift+Print guardan en la
subcarpeta `Screenshots` de la carpeta de imágenes del usuario
(`XDG_PICTURES_DIR` de `~/.config/user-dirs.dirs`, normalmente `~/Pictures` o
`~/Imágenes`) como `swayshell-<fecha>-<identificador>.png`, con permisos privados,
y se notifica la ruta después de guardarlas. El archivo `user-dirs.dirs` solo se lee
como texto, nunca se ejecuta: se acepta un valor que empiece por `$HOME/` o una ruta
absoluta dentro de `$HOME`, sin `..`; si falta o no es válido se usa `~/Pictures`.
Solo la subcarpeta `Screenshots` se crea con permisos 0700; una carpeta de imágenes
que ya exista conserva sus permisos y, si hay que crearla, se crea con los normales.
Ctrl+Print solo copia la pantalla completa al portapapeles: no guarda ninguna captura ni
notifica si sale bien; usa un archivo temporal privado que borra al terminar, y si grim o
wl-copy fallan o la imagen está vacía avisa con «No se pudo capturar la pantalla» y
termina con error en lugar de copiar datos vacíos.

`grim`, `slurp`, `wl-clipboard` y `libnotify` vienen con la instalación base.
Actualizar swayshell no instala paquetes: si al pulsar una de estas teclas falta
`grim`, `slurp` o `wl-clipboard` (los que use esa tecla) en Fedora, se abre foot con
`sudo dnf5 install`, que dice qué se va a instalar y por qué y pide la clave y
confirmación; tras instalar hay que volver a
pulsar la tecla, aunque esa terminal siga abierta. Mientras siga abierta, ninguna de
estas teclas abre una segunda. Si solo falta `libnotify`, la captura se hace sin aviso
y después Print y Shift+Print ofrecen instalarlo, también si la captura falla; Ctrl+Print
solo lo ofrece cuando falla, porque al salir bien no avisa. Los atajos no cambian,
así que quien actualiza tiene el nuevo comportamiento sin recargar Sway.

No se ofrece captura de la ventana enfocada porque jq no es una dependencia
del instalador. No se añade playerctl: multimedia usa el bus de sesión existente.
