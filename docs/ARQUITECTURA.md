# Arquitectura

## Componentes y flujo

`bin/swayshellctl` es la entrada de gestión. `lib/swayshell/config.py` valida
configuración y publica archivos de forma atómica; `manifest.py` valida módulos
y su confianza, y `resolve.py` determina qué módulos participan en la interfaz.
La CLI genera `resolved.json` y coordina su aplicación con la interfaz por IPC.

`shell/shell.qml` construye la interfaz QML. `shell/core/ModuleHost.qml` carga
widgets y `PanelHost.qml` sus paneles mediante cargadores. `shell/core/` reúne
servicios compartidos y `shell/ui/` los controles visuales. Los módulos integrados
viven en `shell/modules/<id>/` y declaran sus archivos en `module.json`.
`DockWindow.qml` crea la ventana del Dock opcional en cada pantalla y carga
`shell/modules/tasks/Dock.qml`.
La validación del contrato visual no confina el código cargado.

El menú está en `shell/modules/startmenu/`; sus acciones de mantenimiento se
implementan en `maintenance.py`. `TaskbarService.qml` comparte el modelo de
aplicaciones y anclados con el menú, la barra de tareas y el Dock.

## Datos y estado

| Dato | Ubicación habitual | Función |
| --- | --- | --- |
| Configuración | `~/.config/swayshell/config.json` | Preferencias y módulos habilitados. |
| Módulos externos | `~/.config/swayshell/modules/<id>/` | Contenido instalado pendiente de autorización o ya revisado. |
| Estado resuelto | `~/.local/state/swayshell/resolved.json` | Modelo generado para la interfaz. |
| Confianza | `~/.local/state/swayshell/module-trust/` | Registros y copias verificadas del contenido autorizado. |
| Origen de los módulos | `~/.local/state/swayshell/module-origin/` | Dirección, commit y SHA-256 de lo que el instalador descargó, para la ventana de autorización. |
| Recuperación | `~/.local/state/swayshell/last-working.json` | Commit anterior, ruta del checkout y estado generado previo. |
| Disposición Eleven | `~/.local/state/swayshell/eleven-layout.json` | Barra y módulos anteriores, para `eleven-layout undo`. |
| Disposición Crystal | `~/.local/state/swayshell/crystal-layout.json` | Barra, módulos y dock anteriores, para `crystal-layout undo`. |

`XDG_CONFIG_HOME` y `XDG_STATE_HOME` sustituyen las bases correspondientes.
Los catálogos de `i18n/` sirven a la CLI y a la interfaz; `themes/` contiene los
temas incluidos y `config/config.default.json` los valores iniciales.

## Instalación y actualización

`scripts/bootstrap.sh` obtiene y verifica una publicación antes de ejecutar
su instalador. `scripts/install.sh` administra enlaces, las unidades de usuario
`swayshell.service` y `swayshell-polkit.service` y bloques de configuración. Al
desinstalar solo quita los enlaces que apuntan a este repositorio y las unidades
que reconoce como publicadas por el proyecto; una unidad editada o enlazada se
retira, con copia previa, únicamente si el enlace `app` es de este repositorio, y
en otro caso se conserva con un aviso.
Ambos rechazan root al principio, antes de las llamadas auxiliares.

`lib/swayshell/shell_update.py` gestiona las actualizaciones del checkout Git:
previsualiza, fija un commit, solicita confirmación, guarda el checkpoint y aplica
con comprobación de salud y reinicio. Un bloqueo serializa actualización y rollback.
Las instalaciones extraídas de una publicación se actualizan reinstalando otra
publicación verificada, no mediante ese flujo Git.

Los módulos externos autorizados comparten proceso y autoridad con el shell.
La unidad de usuario aporta restricciones, pero ciertas acciones se ejecutan
mediante procesos externos y pueden requerir autorización administrativa.
Consulta el [modelo de amenazas](MODELO-AMENAZAS.md), la
[recuperación](RECUPERACION.md) y el [diseño detallado](DISENO.md).
