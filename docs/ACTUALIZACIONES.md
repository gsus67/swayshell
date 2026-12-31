# Política de actualizaciones y rollback

El canal predeterminado es **stable**. El actualizador consulta los tags publicados
por el origen oficial y selecciona el mayor `vX.Y.Z`, comparando sus tres números
como enteros. Ignora etiquetas con sufijos, números con ceros iniciales o formato
incorrecto. Verifica que el tag elegido resuelva a un commit real y fija ese commit
para la aplicación: un cambio posterior del tag no cambia la revisión autorizada.
Se admiten tags ligeros y anotados. **Los tags no se verifican por firma**:
quien tenga permiso de push al repositorio controla qué se instala. Cuando exista
una clave de publicación publicada y un procedimiento para confiar en ella, el
plan es exigir tags anotados firmados y ejecutar `git verify-tag` antes de aceptar
el commit, rechazando firmas ausentes, inválidas o de claves no autorizadas.
Si no hay tags válidos, se cancela sin recurrir a desarrollo.
La actualización exige un avance rápido, origen oficial, rama con seguimiento
y checkout limpio; si ya tienes cambios posteriores al último tag, no se degrada
la instalación automáticamente: informa de que ya estás por delante del último
release estable, recomienda `--channel main` para seguir el desarrollo y termina
con salida 0 sin modificar el checkout.
Lo mismo ocurre con la [instalación rápida](INSTALACION.md#instalación-rápida), que
clona `main` con `--depth 1`: para decidirlo se consulta la historia completa de `main`
en un repositorio temporal, sin añadirla a la instalación.

## Elegir canal

En `~/.config/swayshell/config.json` (o bajo `XDG_CONFIG_HOME`), conserva los demás
ajustes y añade `"updateChannel": "stable"`. Solo `stable` y `main` son válidos.
Elegir `main` habilita expresamente desarrollo. También puedes elegir un canal
para una sola ejecución:

```sh
swayshellctl update
swayshellctl update --channel stable
swayshellctl update --channel main
```

Volver a ejecutar `scripts/bootstrap.sh` sobre una copia Git respeta el mismo
ajuste (también sin configuración, que es `stable`): en `stable` avanza por
avance rápido solo hasta el release publicado más alto y no pasa a `main`; si la
copia ya está por delante de él, la deja como está y sigue con el instalador; si
la historia local se ha desviado, se detiene. Una copia superficial (`--depth 1`)
oculta su propia historia: si no avanza por avance rápido, el bootstrap trae la
historia completa de `main` y del release para comprobarlo (solo en ese caso) y
solo da la copia por delante si el release está en su historia; si `main` se
reescribió, se detiene como desviada. Un fallo de Git al comparar la copia con el
release se indica como fallo, no como desviación. Al elegir el release, a diferencia
de `swayshellctl update` (que descarta los tags que no apuntan a un commit y toma el
más alto del resto), el bootstrap toma el más alto y, si no es un commit, se detiene:
es deliberado y más seguro, porque nunca se conforma con un release anterior al
publicado. En `main` avanza por avance rápido a `main`; si la rama local se ha
desviado se detiene, y un fallo de Git al comparar la copia con `main` (por
ejemplo, un objeto dañado) se indica como fallo, no como desviación. Si no se
puede traer `main` del origen, se detiene con un mensaje y no se toca la copia.
Un valor de `updateChannel` inválido lo detiene antes de tocar la copia, también con
`--dry-run`, que además indica el canal y el destino sin consultar la red. El
bootstrap no ejecuta `apply` ni `restart` ni guarda punto de recuperación: eso lo
hace `swayshellctl update`.

**Actualizar → Actualizar swayshell** respeta el ajuste. La entrada
**Actualizar desarrollo (main)** elige expresamente desarrollo para esa ejecución.
Antes de confirmar se muestra el canal, la versión estable cuando corresponda y
los cambios. La consulta usa un repositorio temporal y no ejecuta el código
descargado. Rechazar deja intacto el checkout; `--yes` conserva la autorización
sin pregunta para automatizaciones.

## Estado, salud y recuperación

`update` y `update --rollback` se rechazan como root antes de tocar nada.

Un `flock` exclusivo en `$XDG_STATE_HOME/swayshell/update.lock` impide ejecutar
simultáneamente actualizaciones y restauraciones del mismo usuario. Sin esa
variable se usa `~/.local/state/swayshell`. El bloqueo se libera al terminar,
incluso ante un error. También en directorios existentes se comprueba que el
propietario sea el usuario actual y se fijan y comprueban permisos `0700`;
se rechazan enlaces simbólicos y directorios de otro propietario.

Después de confirmar, antes de modificar el checkout, se guarda el commit actual
como última versión funcional en `last-working.json`, junto con el estado generado
`resolved.json` anterior. La escritura es atómica, con permisos `0600`; el
directorio tiene permisos `0700`. No se reemplaza la copia por cancelar,
consultar una instalación actualizada o ejecutar rollback.

Tras avanzar se ejecutan `swayshellctl apply`, una comprobación de salud con límite
de tiempo y `swayshellctl restart`, que antes pone al día las
[unidades de usuario](#unidades-de-usuario). La comprobación importa los módulos Python de
`lib/swayshell` en un intérprete nuevo y aislado, valida la configuración
predeterminada y los manifests de `shell/modules` (incluidos sus archivos QML).
No escribe bytecode ni modifica el sistema. Un fallo
restaura automáticamente el commit previo mediante `git reset --keep` y el estado
generado anterior. Se repite la comprobación de salud, se comprueba la CLI
recuperada con `--help` y se intenta reiniciarla. Se informa de la restauración y
la actualización devuelve error. Si la recuperación falla, se indica claramente
que debe revisarse el checkout y el archivo de estado.

### Sin recarga en caliente de los archivos

Quickshell no vigila los archivos de `shell/`: las tres raíces `ShellRoot` declaran
`settings.watchFiles: false`. Una actualización cambia los archivos con la barra en marcha y
termina en `swayshellctl restart`, así que no hay recarga a mitad de la actualización ni el aviso
«Config reloaded» de Quickshell. Al editar el QML a mano, ejecuta `swayshellctl restart` para
ver el cambio. Los datos se siguen releyendo al cambiar: `resolved.json` y las copias para
deshacer `$XDG_STATE_HOME/swayshell/eleven-layout.json` y `crystal-layout.json`; con `swayshell`
como origen del tema, además `~/.config/swayshell/palette.json` y `theme.json`; y el tema propio
elegido en `~/.config/swayshell/themes/` solo como respaldo, cuando `resolved.json` no trae tema.
Un cambio en `config.json` llega al regenerar `resolved.json` con `swayshellctl apply`.

### Unidades de usuario

`swayshellctl restart`, ejecutado desde el checkout instalado, compara
`swayshell.service` y `swayshell-polkit.service` de `~/.config/systemd/user` (o su
equivalente bajo `XDG_CONFIG_HOME`) con las del checkout. Solo sustituye las que ya
están instaladas y coinciden con una versión publicada por el proyecto; después
ejecuta `systemctl --user daemon-reload`, reinicia el agente polkit si estaba activo
(aunque su unidad no cambie, esté modificada o sea un enlace, porque ejecuta código
del checkout; una enmascarada no se toca) y después la barra.
No se puede ejecutar como root ni instala unidades que falten. Si la unidad está
modificada, no la toca y muestra un aviso con la ruta del archivo nuevo; si es un
enlace o está enmascarada, el aviso lo dice. Si no se puede escribir una unidad o falla
la recarga o el agente, la barra se reinicia igualmente y el fallo se informa al final.
Ante cualquier fallo se devuelven las unidades anteriores, y el agente y la barra que
estaban activos vuelven a arrancar, sin que una segunda señal lo interrumpa; al deshacer se intentan todos
los pasos aunque alguno falle.

Al restaurar una versión, automáticamente o con `update --rollback`, las unidades
vuelven con ella, también cuando el actualizador en ejecución es anterior a las que
dejó la versión abandonada, y se borra el estado de fallo del agente y de la barra
para que systemd acepte reiniciarlos. Si entonces falla `systemctl`, se conservan las
unidades de la versión restaurada, se intenta el reinicio y se informa del fallo.

Para volver manualmente a la última versión funcional, sin acceso a red:

```sh
swayshellctl update --rollback
swayshellctl update --rollback --yes
```

La restauración manual, además, vuelve a publicar la configuración actual
(`swayshellctl apply`) antes de reiniciar, para que un módulo externo quitado o
revocado después de la actualización no vuelva con el `resolved.json` guardado.
Si esa publicación falla y el `resolved.json` guardado incluye módulos externos, se
borra y el reinicio lo genera de nuevo; si no los incluye, se conserva. La
restauración automática tras una actualización fallida no hace este paso.

El menú ofrece **Restaurar última versión funcional**. La restauración requiere
el mismo checkout y confirma antes de actuar. No ejecuta una limpieza de archivos
ni borra las configuraciones personales; `reset --keep` rechaza sobrescribir
ediciones concurrentes de archivos controlados. El estado generado se recupera,
pero no se revierten efectos externos que el código autorizado pudiera haber
producido. Solo se admite un checkpoint cuyo commit exista en el repositorio local;
no se descarga código durante la recuperación. Antes de desplazar commits posteriores
o de otra línea de historia se crea una rama local `swayshell-backup-<fecha>` y se
informa de su nombre. Si no se puede crear, no se ejecuta el reset. Durante toda la
restauración, incluidos salud y reinicio, handlers temporales ignoran SIGTERM,
SIGHUP y SIGINT; se restauran los handlers previos al terminar, incluso ante error.
La salud comprueba código, configuración y manifests, no una sesión gráfica completa.
La copia conserva una sola versión anterior y está vinculada a la ruta del checkout.

### Volver a una versión sin el tipo propio de `.exe`

Restaurar (con `update --rollback`, desde el menú o automáticamente, si falla el
reinicio) una versión anterior al tipo `application/x-swayshell-exe` no deshace lo
que la nueva escribió en tus carpetas de usuario: el tipo
(`mime/packages/swayshell-run-exe.xml`), su línea en la lista de aplicaciones
predeterminadas y, si tenías las miniaturas activadas, el generador con ese tipo.
El doble clic sigue abriendo los `.exe` con Proton y las miniaturas siguen
saliendo, pero la versión restaurada no reconoce el generador como suyo: muestra
las miniaturas como desactivadas y no lo quita, y su desinstalación deja además el
tipo y esa línea. Si actualizas de nuevo, todo vuelve a reconocerse. Para quedarte
en la versión anterior sin restos (con `XDG_DATA_HOME` o `XDG_CONFIG_HOME`
definidas, usa esas carpetas):

```sh
rm -f ~/.local/share/mime/packages/swayshell-run-exe.xml
update-mime-database ~/.local/share/mime
rm -f ~/.local/share/thumbnailers/swayshell-exe.thumbnailer
```

Borra también la línea `application/x-swayshell-exe=…` de
`~/.config/mimeapps.list` y de `~/.config/<escritorio>-mimeapps.list` (en Sway,
`~/.config/sway-mimeapps.list`), en los que existan. Si quieres miniaturas,
actívalas otra vez desde el menú.
