# Teclas multimedia y capturas

La configuración base de Sway incluye estos atajos:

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
| Alt+Tab / Alt+Shift+Tab | Recorre las ventanas del layout actual, hacia delante o hacia atrás |
| Super+Tab | Abre o cierra la vista de tareas (solo `eleven` y `crystalshell`) |

Alt+Tab recorre solo el layout actual (la división, las pestañas o la pila donde
está el foco), no todas las ventanas del espacio de trabajo. El instalador añade
cada uno de estos dos atajos a su bloque de Sway solo si la combinación está
libre; si ya la usas para otra cosa, se conserva la tuya. Super+Tab sigue la
misma regla.

Volumen, brillo y multimedia funcionan también con la sesión bloqueada.
Volumen y brillo repiten al mantener la tecla: Sway activa la repetición por
defecto y ofrece `--no-repeat` para desactivarla; no admite `--repeat`.
Los controles usan el estado de audio y brillo que ya consulta el shell,
sin añadir otro OSD. Reproducir alterna reproducción/pausa; pausa solo pausa.
Con varios reproductores se controla el que está reproduciendo; si no hay
ninguno, el primero en pausa; y si tampoco, el primero listado por busctl.
Si varios reproducen a la vez, gana el primero listado.

Las capturas solo funcionan con la sesión desbloqueada. Se guardan en
`~/Pictures/Screenshots/swayshell-<fecha>-<identificador>.png`, con permisos
privados, y se notifica la ruta después de guardarlas. Cancelar la selección
no crea una captura. Print y Shift+Print no copian al portapapeles.
Ctrl+Print solo copia la imagen PNG al portapapeles: no guarda archivo ni
notifica. Necesita grim y wl-copy (paquete wl-clipboard); sin ellos no hace
nada. wl-clipboard no forma parte del grupo opcional de capturas: el
instalador lo ofrece con el grupo opcional del punto de acceso.
El instalador ofrece grim y slurp como paquetes opcionales; si faltan,
el atajo correspondiente no hace nada.

No se ofrece captura de la ventana enfocada porque jq no es una dependencia
del instalador. No se añade playerctl: multimedia usa el bus de sesión existente.
