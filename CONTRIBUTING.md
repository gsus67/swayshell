# Contribuir

## Flujo de cambios

Describe el problema en una incidencia y prepara una rama con un cambio acotado.
Revisa el código vigente y los tests antes de modificarlo. Para vulnerabilidades,
sigue primero [SECURITY.md](SECURITY.md), sin publicar una reproducción sensible.

Abre un PR con el problema, el comportamiento resultante, la incidencia asociada,
las pruebas ejecutadas y los límites conocidos. Añade una regresión para cambios
de comportamiento y actualiza las guías afectadas. Evita mezclar refactorizaciones
con correcciones no relacionadas. Revisa el diff para excluir secretos, registros
y archivos personales. Atiende la revisión y los resultados de CI antes de integrar.

## Pruebas

Desde la raíz del repositorio, ejecuta la suite con la biblioteca estándar:

```sh
python3 -m unittest discover -s tests/unit -t .
```

Importar el paquete `tests` da a la ejecución su propio `XDG_DATA_HOME`, `XDG_STATE_HOME`,
`XDG_CACHE_HOME` y `XDG_CONFIG_HOME` en un directorio temporal que se borra al terminar (también
con `SIGTERM`, `SIGHUP` o `SIGQUIT`; lo dejan `SIGKILL`, un fallo como `SIGSEGV` o `SIGABRT`,
`os._exit` y las demás señales cuya acción por defecto termina el proceso y que Python no cambia,
por ejemplo `SIGUSR1`, `SIGUSR2`, `SIGALRM`, `SIGXCPU`, `SIGVTALRM` y `SIGPROF`; no lo dejan
`SIGINT`, que Python convierte en `KeyboardInterrupt` y deja correr la limpieza final, ni `SIGPIPE`
y `SIGXFSZ`, que Python ignora, así que no detienen la ejecución). Eso es todo lo que se garantiza:
solo cambian esas cuatro variables, en el entorno de la ejecución y en el de lo que ella lance.
No se garantiza que ninguna prueba escriba en tu perfil:
- `HOME` y `XDG_RUNTIME_DIR` no cambian, así que una ruta fija bajo `$HOME` sigue siendo la de tu
  perfil.
- Una prueba que vacía el entorno (`patch.dict(os.environ, {}, clear=True)`) deja de ver la
  redirección mientras dura.
- `MISE_DATA_DIR` y `MISE_CONFIG_DIR` siguen apuntando a tu perfil para que una ejecución lanzada
  desde un shim de mise encuentre su intérprete, y mise puede escribir ahí (por ejemplo, al
  instalar una herramienta o al cambiar sus ajustes). Su estado y su caché sí se mueven, y la
  confianza que da a un `mise.toml` vive en su estado, así que queda en el directorio temporal y
  no en tu perfil.

Por eso el comando lleva `-t .`: sin él el paquete puede no importarse y la ejecución usaría tu
perfil. Para un módulo concreto, desde la raíz del repositorio, usa
`python3 -m unittest tests.unit.<módulo>` o `python3 -m unittest tests/unit/<módulo>.py` (unittest
convierte esa ruta relativa en el nombre con puntos): ambos importan el paquete.
`python3 tests/unit/<módulo>.py` ejecuta el archivo como guion y no lo garantiza. Las pruebas no
deben apoyarse en este aislamiento para ejecutar un `flatpak` real: simulan el programa.

Las pruebas de la lógica de la barra en JavaScript se ejecutan con Node.js:

```sh
node tests/unit/layout.test.js
node tests/unit/drag.test.js
```

Para una regresión concreta, por ejemplo la política de CI:

```sh
python3 -m unittest tests.unit.test_ci_workflows
```

Revisa las omisiones: ciertas pruebas de interfaz necesitan ejecutables y una
sesión gráfica adecuados. Un test omitido no valida ese comportamiento.
Los dobles de procesos verifican decisiones locales, sin probar la instalación
real ni la política de autorización del equipo.

## Depurar la interfaz

Quickshell 0.2.1 oculta la salida de `console.log` de QML. Para verla, arranca el
shell con `QT_LOGGING_RULES=qml.debug=true`. Como `systemd` arranca la unidad
`swayshell.service`, una variable antepuesta al comando no le llega: añádela con
`systemctl --user edit swayshell.service` (sección `[Service]`, línea
`Environment=QT_LOGGING_RULES=qml.debug=true`) y reinicia la unidad con
`systemctl --user restart swayshell.service`. Lee la salida con
`journalctl --user -u swayshell.service -f`. Para deshacerlo, ejecuta
`systemctl --user revert swayshell.service` y reinicia la unidad.

## Comprobaciones

Usa las herramientas disponibles y registra su versión y resultado en el PR.
La configuración de CI está en `.github/workflows/`; `ruff` está fijado a
`0.17.7` en `security.yml`.

```sh
gitleaks detect --no-banner --redact --source .
osv-scanner scan --recursive .
shellcheck scripts/*.sh tests/smoke/*.sh
ruff check --select S .
```

Amplía ShellCheck a los scripts afectados que estén fuera de esos patrones.
No publiques valores secretos si una herramienta los detecta. Un análisis de
dependencias puede necesitar red; informa de fallos de consulta y de herramientas
ausentes. Las etiquetas de parche no eximen de los trabajos de CI.

Para documentación, comprueba enlaces locales, términos restringidos y los tests
que lean las guías. No presentes planes o resultados históricos de la
[auditoría](docs/AUDITORIA.md) como propiedades actuales sin verificar el código.
