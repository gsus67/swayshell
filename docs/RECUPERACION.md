# Recuperación

## Volver a la versión anterior

Para una instalación desde un checkout Git, ejecuta como el usuario de la sesión:

```sh
swayshellctl update --rollback
```

Revisa la confirmación. El menú ofrece **Restaurar última versión funcional**.
`--yes` permite omitir la pregunta cuando la operación ya esté autorizada.
No hace falta acceso a red, pero sí que el commit guardado exista en ese mismo
repositorio y que la ruta del checkout coincida con la registrada.

El checkpoint está en
`${XDG_STATE_HOME:-$HOME/.local/state}/swayshell/last-working.json`.
Contiene el commit anterior a la actualización y una copia del `resolved.json`
previo. Se conserva una sola versión anterior; cancelar, consultar una versión
ya actualizada o ejecutar rollback no reemplaza ese checkpoint. No es una copia
completa de datos ni acredita que la sesión gráfica anterior funcionara.

Con `update --rollback`, la configuración actual se vuelve a publicar antes de
reiniciar: la copia guardada no devuelve un módulo externo que hayas quitado o
revocado después. Los detalles están en
[Actualizaciones](ACTUALIZACIONES.md).

Antes de desplazar commits posteriores o divergentes se crea una rama local
`swayshell-backup-*`. Conserva el nombre que muestra la herramienta; puedes
consultar las ramas existentes sin cambiar archivos:

```sh
git branch --list 'swayshell-backup-*'
```

Si no puede crear esa rama, el flujo no ejecuta el reset. La restauración usa
`reset --keep`, recupera el estado generado y comprueba salud, ayuda de la CLI
y reinicio. No limpia archivos ajenos; puede rechazar ediciones concurrentes.
No revierte paquetes, cambios externos ni efectos de código ya ejecutado.

## Cuando falla la recuperación

Conserva el mensaje de error, el checkpoint y una copia independiente de la
configuración antes de intervenir. Revisa `git status --short` en el checkout
afectado. No borres cambios locales ni edites el checkpoint para forzar su uso.
Si la CLI instalada falla pero la copia del repositorio sigue utilizable,
puedes intentar `bin/swayshellctl update --rollback` desde esa misma copia.

Si falta el commit, el checkpoint está dañado o la comprobación de salud vuelve
a fallar, reinstala una publicación conocida siguiendo la
[guía de instalación](INSTALACION.md). Descarga en una carpeta vacía, verifica
el resumen esperado y, cuando corresponda, una firma con clave de confianza antes
de extraer y ejecutar. Revisa primero el plan con `scripts/install.sh --dry-run`
y ejecuta `scripts/install.sh` desde la copia verificada como usuario habitual.

Una instalación extraída de una publicación se recupera reinstalando una versión
verificada: el actualizador Git no se aplica a ese árbol. Conserva tus ajustes
y módulos por separado; la desinstalación no sustituye una copia de respaldo.
Si retiras la integración antes de reinstalar, revisa primero
`scripts/install.sh --uninstall --dry-run`.

Consulta la [política de actualización](ACTUALIZACIONES.md) para la recuperación
automática ante fallos y el [modelo de amenazas](MODELO-AMENAZAS.md) para sus límites.
