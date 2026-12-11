# Menú de inicio

Actívalo con `swayshellctl enable startmenu`. El icono aparece a la derecha
de forma predeterminada. Si la CLI indica que falta una dependencia, instala
`python3`, `python3-gobject-base` y `glib2` desde los repositorios oficiales
de Fedora.

Pulsa el icono para abrir el menú. Escribe para buscar por nombre, nombre
genérico o palabras clave. Intro abre el primer resultado o el seleccionado
con las flechas. Tab y Mayús+Tab recorren los controles de energía disponibles.
Pulsa Intro para activar el control seleccionado o Esc para cerrar el menú.

La lista se actualiza al abrir el menú. Busca archivos `.desktop` en
`$XDG_DATA_HOME/applications` (por defecto, `~/.local/share/applications`) y en
los directorios `applications` de `$XDG_DATA_DIRS`. Resuelve los enlaces a
estas raíces y omite los enlaces a subdirectorios dentro del catálogo. Admite
enlaces a archivos regulares de hasta 256 KiB, como los lanzadores de Flatpak.
Omite las entradas inválidas y las destinadas a otros escritorios. Una entrada
de usuario con `Hidden=true` oculta la copia del sistema con el mismo ID.

GIO abre cada aplicación en una unidad transitoria de systemd del usuario.
La aplicación puede escribir en tu directorio personal y sigue abierta si
reinicias swayshell. Este modo requiere systemd 254 o posterior para usar
`--expand-environment=no` y pasar los argumentos literalmente. Consulta el
[manual de `systemd-run`](https://www.freedesktop.org/software/systemd/man/latest/systemd-run.html).

El modo alternativo solo se activa si falta `systemd-run` o si este rechaza
esa opción por desconocida. En ese caso GIO lanza desde la unidad de swayshell
con sus restricciones y el menú registra un aviso en el diario.
`swayshellctl doctor` avisa si falta el ejecutable. Cualquier otro error de
lanzamiento se muestra en el menú.

La fila inferior ofrece Bloquear, Cerrar sesión y Apagar. Cada control queda
deshabilitado si falta su herramienta. Bloquear se ejecuta con un clic. Cerrar
sesión y Apagar muestran una pregunta con los botones Confirmar y Cancelar en la
misma fila. Cancelar recibe el foco inicial. Pulsa Tab para enfocar Confirmar
y luego Intro o Enter, o haz clic en Confirmar. El botón acepta la confirmación
entre 400 ms y 5 segundos después de abrir la pregunta. Esc cancela y mantiene
abierto el menú. Cerrar el menú también cancela. Mantener pulsado Intro o Enter
cuenta como una sola pulsación.

El widget independiente `power` está desactivado por defecto. El menú carga
su servicio de energía aunque ese widget esté desactivado. Las configuraciones
que activan `power` explícitamente conservan el widget. El antiguo ajuste
`show-power` se admite por compatibilidad y la fila se muestra con ambos valores.
