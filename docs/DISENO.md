# Diseño de swayshell

La barra usará Quickshell y mostrará islas redondeadas y translúcidas con
Catppuccin Mocha. La distribución objetivo es Fedora 45 con Sway y el paquete
oficial de Quickshell. La fase 0 vive en `tests/smoke/`. La arquitectura de
producción queda para fases posteriores.

## Estructura objetivo

```text
bin/swayshellctl
lib/swayshell/
i18n/
  es.json
  en.json
shell/
  shell.qml
  core/
    qmldir
    I18n.qml
    Theme.qml
    ModuleHost.qml
    PanelHost.qml
    BarModule.qml
    Command.qml
  ui/
    qmldir
  modules/<id>/
    module.json
    Widget.qml
    Panel.qml
themes/catppuccin-mocha.json
config/config.default.json
systemd/swayshell.service
scripts/install.sh
tests/
  unit/
  fixtures/
  smoke/
```

La interfaz se implementa íntegramente en Quickshell/QML. `shell.qml` monta las
islas y organiza las ventanas. Los módulos de barra importan exclusivamente
`qs.core` y `qs.ui`. `qs.core` es la única capa que encapsula `Quickshell.*` y
los módulos usan los tipos que expone, como `Command`, `Theme` y `BarModule`.
`BarModule` define el contrato de un módulo. Si un módulo necesita APIs de
Quickshell como PipeWire o Bluetooth, `qs.core` las expone mediante sus propios tipos.
Cada uno declara sus metadatos en `module.json`. `ModuleHost` carga cada widget
mediante su propio `Loader` y `PanelHost` carga el panel del módulo bajo demanda.
En caso de error se omite la instancia fallida y las demás siguen activas.

## Configuración y control

`~/.config/swayshell/config.json` admite los grupos de islas
`layout.left`, `layout.center-left`, `layout.center`, `layout.center-right` y
`layout.right`. Cada grupo es una lista
ordenada de islas y cada isla enumera sus módulos por ID. La clave
`modules.<id>.enabled` controla la participación de un módulo. El archivo
`config/config.default.json` aporta los valores iniciales. La barra carece de
módulo de actualizaciones.

`bin/swayshellctl` es una herramienta de gestión externa a la interfaz.
Usa la biblioteca estándar de Python y pone la validación
y gestión de archivos en `lib/swayshell/`. Expone `list`, `move`, `enable`, `disable`,
`set lang`, `apply`, `doctor` y `restart`. `doctor` comprueba el paquete, la sesión, la
configuración y el IPC. `restart` reinicia el servicio systemd del usuario.

`apply` serializa cambios, valida el candidato y conserva la última copia
válida. Publica mediante reemplazo atómico en el mismo directorio. La barra
confirma por IPC que ha activado esa revisión de la configuración. Si no
responde dentro de 5 s, la CLI restaura atómicamente la copia anterior y
solicita que la barra vuelva a cargarla. Si era la primera aplicación, recupera
el estado con los valores por defecto.

La CLI y el singleton `I18n` comparten los catálogos JSON de `i18n/`.
La configuración resuelta incluye `lang`, que la barra observa para actualizar
los textos y el calendario. Los estados escritos por versiones anteriores
usan español, igual que una clave de idioma inválida.

## Seguridad

- Dependencias de los repositorios oficiales de Fedora. La barra y su servicio
  se ejecutan con los permisos del usuario. La instalación de paquetes se hace
  fuera de la barra.
- `Command.qml` usa ejecutables de una lista cerrada y argumentos separados en
  una lista, sin intérprete de shell. Aplica un tiempo límite y un límite de bytes
  durante la lectura de stdout y stderr. Al alcanzar un límite, termina el
  proceso y descarta cualquier resultado parcial.
- Los widgets muestran texto externo con `Text.PlainText`, limitan su longitud y
  filtran caracteres de control. El layout selecciona IDs registrados. Las
  rutas QML se resuelven dentro del árbol de módulos y se rechazan saltos de
  directorio y enlaces simbólicos.
- La barra opera localmente por defecto, mediante los sockets de la sesión.
  Los archivos de configuración y de ejecución carecen de credenciales.
  Configuración, temporales y copias se crean con permisos `0600` en directorios
  privados `0700`.
- Los paneles emergentes se abren con una capa de fondo temporal que solicita foco de
  teclado exclusivo mientras está visible. El `PopupWindow` se ancla a esa capa
  y se abre sin `grabFocus`, así también funciona por IPC sin un evento de entrada
  previo. La capa reenvía las teclas al campo de texto y captura el clic
  exterior. Escape o el clic exterior cierran ambas ventanas y liberan el teclado.
