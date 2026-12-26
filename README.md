# swayshell

swayshell es un shell de escritorio modular para Sway en Fedora, antes llamado
`sway-bar`. La barra, los paneles, el menú de inicio, los ajustes rápidos y las
notificaciones están hechos con Quickshell. Los módulos se activan, desactivan
y reordenan en vivo, y hay cuatro temas: Retro terminal, Cielo, CrystalShell y
Eleven.

## Instalación rápida

Requisito: Fedora con `git`. Copia y pega este único bloque en una terminal
dentro de tu sesión gráfica:

```sh
git clone --depth 1 https://github.com/gsus67/swayshell.git ~/.local/share/swayshell-src && ~/.local/share/swayshell-src/scripts/install.sh
```

Instala siempre la última versión: el comando clona el repositorio oficial sin
fijar ninguna versión y la copia queda en la rama `main`, en
`~/.local/share/swayshell-src`, para que el menú pueda actualizarla. El
instalador pide la contraseña de `sudo` en la terminal, abre una ventana donde
eliges idioma, tema, módulos y paquetes opcionales, y muestra el avance. Al
terminar, cierra la sesión y entra con Sway.

Versión con firmas: [verificada](docs/INSTALACION.md#instalación-verificada-firmas).
Si prefieres una ISO, swayshell no publica ninguna: la creas tú en tu equipo con
la oficial de Fedora, para tu uso propio (no la redistribuyas): [Instalar desde la
ISO](docs/INSTALACION.md#instalar-desde-la-iso). Más: [guía](docs/INSTALACION.md).

## Primeros pasos

La barra predeterminada incluye el menú de inicio y los espacios de trabajo a la
izquierda, el brillo, la luz nocturna y el reloj en el centro, y CPU, memoria,
Bluetooth, red, audio y batería a la derecha. Añade los ajustes rápidos y revisa
el resto:

```sh
swayshellctl enable quicksettings
swayshellctl list                 # módulos, estado y dependencias
swayshellctl appearance theme     # lista y cambia el tema
swayshellctl set lang en          # idioma de la interfaz (es por defecto)
```

- Pulsa el reloj para abrir el calendario; Esc o un clic fuera lo cierra.
- El menú de inicio busca y lanza aplicaciones, instala y elimina programas y
  ofrece **Actualizar swayshell**, Apariencia, Sistema y Energía.
- La configuración está en `~/.config/swayshell/config.json`; aplica los
  cambios con `swayshellctl apply`.

## Documentación

- [Funciones, configuración y uso de la CLI](docs/FUNCIONES.md), con el índice completo
- [Instalación, actualización, recuperación y desinstalación](docs/INSTALACION.md)
- [Menú de inicio](docs/STARTMENU.md), [módulos](docs/MODULOS.md) y [temas](docs/TEMAS.md)
- [Diseño y arquitectura](docs/DISENO.md) y [seguridad](SECURITY.md)
- [Contribuir y ejecutar las pruebas](CONTRIBUTING.md) y [historial de cambios](CHANGELOG.md)

## Licencia

swayshell se distribuye bajo la [licencia MIT](LICENSE).
