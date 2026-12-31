# Discos y seguridad

En Inicio → Sistema → Seguridad → Discos hay una fila por disco. Al abrirla
aparecen siempre sus cuatro acciones: Abrir, Desmontar, activar o quitar
«Montar al iniciar» y «Mostrar en el gestor de archivos». Las que no proceden
quedan desactivadas con el motivo (por ejemplo, partición del sistema, disco sin
montar o disco ya configurado en `/etc/fstab` fuera de swayshell). Abrir usa `udisksctl` y
el agente de autorización de la sesión; después abre el punto de montaje
obtenido de una nueva consulta a `lsblk`. Los errores se muestran en el panel.
Las particiones del sistema están protegidas frente a estas acciones. El instalador
ofrece `util-linux`, `udisks2` y `xdg-utils` para estas funciones en Fedora y Arch;
las operaciones de archivos usan `coreutils`. Si `lsblk` falta o falla, la lista
de discos queda vacía.

Abrir lanza `xdg-open` mediante `systemd-run --user --collect
--expand-environment=no -p Type=exec`, en una unidad transitoria separada de
`swayshell.service`. «Este equipo» y `swayshellctl files` reutilizan
`MaintenanceService.openComputer()`, que abre el explorador elegido (Thunar por
defecto) con el mismo mecanismo.
El gestor de archivos queda fuera del sandbox y del cgroup de swayshell y
puede seguir abierto al reiniciar el servicio. Se pasan argumentos separados,
sin shell ni expansión de variables, y solo las variables de sesión permitidas
por `MaintenanceService.launch` que tengan valor.

El helper espera hasta 10 segundos a que systemd cree la unidad e inicie
`xdg-open`; no espera a que se cierre la ventana. Montar y desmontar conservan
su límite de 90 segundos. Si systemd no está disponible o rechaza la unidad,
se muestra el error sin ejecutar el gestor dentro del sandbox. `Type=exec`
confirma el inicio del ejecutable, pero no detecta fallos posteriores de
`xdg-open`, por ejemplo si falta una aplicación asociada.

Para verificarlo en Fedora con Sway, cierra antes todas las instancias de
Thunar y Nautilus: una instancia anterior dentro del sandbox podría atender la nueva
petición. Abre una unidad montada desde Discos y «Este equipo» desde el menú
y desde `swayshellctl files`. Consulta `systemctl --user status swayshell` y
`systemd-cgls --user`; Thunar debe estar en una unidad transitoria distinta de
`swayshell.service`. Mantén la ventana abierta más de 90 segundos y comprueba
que no aparece un error de apertura. Ejecuta `systemctl --user restart
swayshell.service` y verifica que la ventana sigue abierta.

Montar al iniciar mantiene las validaciones de UUID, sistema de archivos y
nombre del directorio. Guarda `/etc/fstab.swayshell.bak`, verifica el archivo
preparado con `findmnt --verify` antes de reemplazar fstab y vuelve a verificar
el resultado. El punto de montaje se crea antes de verificar. Los fallos eliminan
el archivo preparado y el directorio creado, conservando directorios previos.
Si falla la copia inicial, se informa del fallo sin intentar restaurar fstab.
`/etc/fstab` se lee al preparar la acción, antes de pedir confirmación (el terminal
muestra los comandos, no su contenido). El reemplazo es un único comando ya elevado
(`sudo /usr/bin/python3 -I -c`, sin shell): recibe el texto leído por la entrada
estándar, compara `/etc/fstab` con él y, solo si coinciden, lo sustituye con un
renombrado atómico (`os.replace`) del archivo preparado (está en `/etc`, junto a fstab,
y es de root). Las rutas son argumentos, sin interpolar nada en el texto del programa, y
no hay archivo que el usuario pueda cambiar entre la comprobación y el uso. Solo queda
el instante entre la lectura y el renombrado dentro de ese mismo proceso, que solo
podría aprovechar otro proceso con permisos de root; no depende de que `sudo` pida
la contraseña en ese paso. Si fstab
cambió mientras se esperaba o durante los pasos previos (copia, archivo preparado,
punto de montaje, verificación), no se reemplaza, se retiran el archivo preparado y el
punto creado, no se restaura la copia (pisaría ese cambio) y se avisa con el código 10.
Un fallo antes del reemplazo deja `/etc/fstab` intacto y tampoco restaura la copia; si
no se pueden retirar el archivo preparado o el punto creado, se avisa con el código 11.
`/etc/fstab` se lee sin traducir saltos de línea para que coincida byte a byte.
Si falla el montaje o la verificación posterior al reemplazo, restaura la copia. Solo retira entradas marcadas como propias; los sistemas Linux conservan sus permisos originales.
Las líneas llevan `x-gvfs-show` para que gvfs muestre el disco en el gestor de
archivos. Si una línea propia escrita antes no la tiene, «Mostrar en el gestor
de archivos» se activa en ese disco y solo añade esa opción con la misma copia,
verificación y restauración, sin volver a montar.

Inicio → Sistema → Seguridad → Inicio automático ofrece el inicio automático de SDDM.
La opción propia está desactivada por defecto y requiere seleccionar una sesión,
aceptar expresamente el riesgo y autorizar mediante Polkit. Cualquier persona
con acceso físico podrá entrar en la sesión sin contraseña. Esto no desbloquea
un disco cifrado.

Se crea exclusivamente `/etc/sddm.conf.d/zz-swayshell-autologin.conf`, con marcador
propio, usuario local y sesión instalada validados de nuevo por el proceso
privilegiado. El usuario debe coincidir con `PKEXEC_UID`, tener UID de al menos
1000 y un shell de inicio válido incluido en `/etc/shells`. La escritura es
atómica. Desactivar solo elimina ese archivo si su contenido y propietario son
los esperados. Se rechazan enlaces simbólicos,
directorios inseguros y archivos ajenos. No se modifican otros ajustes de SDDM,
por lo que una configuración previa puede afectar al resultado. El indicador
del panel describe el archivo propio, no la configuración efectiva completa.
No se modifican las políticas de autenticación ni los controles de seguridad.

El programa del panel se niega a consultar o cambiar el ajuste si se ejecuta como
root (UID 0): la elevación ocurre solo en el proceso privilegiado, mediante
Polkit. Ante un error inesperado responde con `security.failed`.

Solo la ausencia del archivo propio significa que está desactivado. Si no se
puede leer, es un enlace simbólico o su contenido no empieza como el que escribe
este shell, el estado es desconocido. Si el panel no puede leer el estado, o la
respuesta está incompleta, lo indica con un mensaje propio, aparte del resultado
del último cambio, y oculta el estado, el motivo y las sesiones. No ofrece
activar; permite volver a leer el estado y, salvo que el programa rechace la
cuenta, desactivar, que solo reduce el riesgo, no depende de esa lectura y sigue
pidiendo autorización. El proceso privilegiado sigue negándose a borrar un
archivo ajeno. Una nueva lectura retira la confirmación pendiente.

Releer o desactivar no resuelve un archivo enlazado o ajeno. Revísalo como
administrador y, si no lo quieres, bórralo con
`sudo rm -i /etc/sddm.conf.d/zz-swayshell-autologin.conf`; en un enlace simbólico
esto quita el enlace, no su destino.

El cambio tiene un plazo de 120 segundos (#288). Al vencer, si falla la espera
o si el cliente termina con una señal, se ejecuta `systemctl --user stop` sobre su
unidad transitoria con nombre único, que además lleva `RuntimeMaxSec`, y se
muestra «resultado incierto»: la parada la pide el usuario sin privilegios y no
está comprobado que detenga lo que ya corre como `root`, así que hay que mirar el
estado actual antes de repetirlo. Si una señal mata al propio auxiliar, no hay
parada explícita: solo queda `RuntimeMaxSec` como tope de la unidad.
