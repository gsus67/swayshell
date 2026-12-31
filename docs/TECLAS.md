# Teclas multimedia y capturas

SwayShell configura estos atajos en Sway:

| Tecla | Acción |
| --- | --- |
| Subir/bajar volumen | Pasos de 5 %, máximo 100 % |
| Silenciar audio/micrófono | Alterna el silencio del dispositivo predeterminado |
| Subir/bajar brillo | Pasos de 5 % con brightnessctl, si está disponible |
| Reproducir / pausa / siguiente / anterior | Control MPRIS mediante busctl |
| Print | Captura la pantalla completa con grim |
| Shift+Print | Selecciona una región con slurp y la captura con grim |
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

### Cerrar con el ratón

Las ventanas con barra propia (la mayoría de aplicaciones GTK, como Nautilus)
traen su botón de cerrar; en `settings.ini` se declara
`gtk-decoration-layout=menu:close` solo si no habías elegido otra disposición.

La barra de título de Sway no admite botones: un **clic central** sobre ella
cierra esa ventana. SwayShell añade `bindsym button2 kill` a su bloque de Sway
solo si ese botón está libre; si tu configuración ya lo usa, se conserva la
tuya. Tampoco lo añade si algún `include` no se puede leer (por ejemplo,
`include $(orden)`), porque tu atajo podría estar ahí.
En una disposición en pestañas o apilada, si la pestaña es un grupo de
ventanas, el clic central (como `$mod+Shift+q` con el grupo enfocado) cierra
todas las del grupo: Sway no permite limitarlo a una sola.

También cierran el clic central y el menú contextual de la barra de tareas. Con
varias ventanas de una aplicación agrupadas en un botón, el clic central abre
otra si la aplicación está en el catálogo y, si no, las cierra todas.

Volumen, brillo y multimedia funcionan también con la sesión bloqueada.
Volumen y brillo repiten al mantener la tecla: Sway activa la repetición por
defecto y ofrece `--no-repeat` para desactivarla; no admite `--repeat`.
Los controles usan el estado de audio y brillo que ya consulta el shell,
sin añadir otro OSD. Reproducir alterna reproducción/pausa; pausa solo pausa.
Con varios reproductores se controla el que está reproduciendo; si no hay
ninguno, el primero en pausa; y si tampoco, el primero listado por busctl.
Si varios reproducen a la vez, gana el primero listado.

Las capturas solo funcionan con la sesión desbloqueada. Se guardan en la
subcarpeta `Screenshots` de la carpeta de imágenes del usuario
(`XDG_PICTURES_DIR` de `~/.config/user-dirs.dirs`, normalmente `~/Pictures` o
`~/Imágenes`) como `swayshell-<fecha>-<identificador>.png`, con permisos privados,
y se notifica la ruta después de guardarlas. El archivo `user-dirs.dirs` solo se lee
como texto, nunca se ejecuta: se acepta un valor que empiece por `$HOME/` o una ruta
absoluta dentro de `$HOME`, sin `..`; si falta o no es válido se usa `~/Pictures`.
Solo la subcarpeta `Screenshots` se crea con permisos 0700; una carpeta de imágenes
que ya exista conserva sus permisos y, si hay que crearla, se crea con los normales. Cancelar la selección
no crea una captura. Print y Shift+Print no copian al portapapeles.
Ctrl+Print solo copia la imagen PNG al portapapeles: no guarda ninguna captura ni
notifica; usa un archivo temporal privado que borra al terminar, y si grim o
wl-copy fallan termina con error en lugar de copiar datos vacíos. Necesita grim y wl-copy (paquete wl-clipboard); sin ellos no hace
nada. wl-clipboard no forma parte del grupo opcional de capturas: el
instalador lo ofrece con el grupo opcional del punto de acceso.
El instalador ofrece grim y slurp como paquetes opcionales; si faltan,
el atajo correspondiente no hace nada.

No se ofrece captura de la ventana enfocada porque jq no es una dependencia
del instalador. No se añade playerctl: multimedia usa el bus de sesión existente.
