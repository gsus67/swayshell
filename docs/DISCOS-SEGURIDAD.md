# Discos y seguridad

En Inicio → Sistema → Seguridad → Discos, cada unidad ofrece Abrir, Desmontar cuando está
montada y activar o desactivar «Montar al arrancar». Abrir usa `udisksctl` y
el agente de autorización de la sesión; después abre el punto de montaje
obtenido de una nueva consulta a `lsblk`. Los errores se muestran en el panel.
Las particiones del sistema están protegidas frente a estas acciones. El instalador
ofrece `util-linux`, `udisks2` y `xdg-utils` para estas funciones en Fedora y Arch;
las operaciones de archivos usan `coreutils`. Si `lsblk` falta o falla, la lista
de discos queda vacía.

Montar al arrancar mantiene las validaciones de UUID, sistema de archivos y
nombre del directorio. Guarda `/etc/fstab.swayshell.bak`, verifica el archivo
preparado con `findmnt --verify` antes de reemplazar fstab y vuelve a verificar
el resultado. El punto de montaje se crea antes de verificar. Los fallos eliminan
el archivo preparado y el directorio creado, conservando directorios previos.
Si falla la copia inicial, se informa del fallo sin intentar restaurar fstab.
Si falla el montaje, restaura la copia. Solo retira entradas marcadas como propias; los sistemas Linux conservan sus permisos originales.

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
