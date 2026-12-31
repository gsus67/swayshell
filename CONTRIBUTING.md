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

Las etiquetas solo clasifican: `bug` para la corrección de un fallo, `feature`
para una función nueva y `patch` para un cambio pequeño de mantenimiento. Ninguna
omite comprobaciones (`patch` ya no omite nada), y ponerla o quitarla no reinicia
el CI.

Si el cambio se anota en `CHANGELOG.md`, la entrada nueva va al principio de
«## Sin publicar»: la sección se lee de la más reciente a la más antigua.

## Pruebas

Desde la raíz del repositorio, ejecuta la suite con la biblioteca estándar:

```sh
python3 -m unittest discover -s tests/unit -t .
```

Las pruebas de Python tienen dos capas de aislamiento. La primera la da el paquete `tests`:
importarlo da a la ejecución su propio `XDG_DATA_HOME`, `XDG_STATE_HOME`,
`XDG_CACHE_HOME` y `XDG_CONFIG_HOME` en un directorio temporal que se borra al terminar (también
con `SIGTERM`, `SIGHUP` o `SIGQUIT`; lo dejan `SIGKILL`, un fallo como `SIGSEGV` o `SIGABRT`,
`os._exit` y las demás señales cuya acción por defecto termina el proceso y que Python no cambia,
por ejemplo `SIGUSR1`, `SIGUSR2`, `SIGALRM`, `SIGXCPU`, `SIGVTALRM` y `SIGPROF`; no lo dejan
`SIGINT`, que Python convierte en `KeyboardInterrupt` y deja correr la limpieza final, ni `SIGPIPE`
y `SIGXFSZ`, que Python ignora, así que no detienen la ejecución). Esta capa, por sí sola, solo
garantiza eso: solo cambian esas cuatro variables, en el entorno de la ejecución y en el de lo que
ella lance. Con solo esta capa no se garantiza que ninguna prueba escriba en tu perfil:
- `HOME` y `XDG_RUNTIME_DIR` no cambian, así que una ruta fija bajo `$HOME` sigue siendo la de tu
  perfil.
- Una prueba que vacía el entorno (`patch.dict(os.environ, {}, clear=True)`) deja de ver la
  redirección mientras dura.
- `MISE_DATA_DIR` y `MISE_CONFIG_DIR` siguen apuntando a tu perfil para que una ejecución lanzada
  desde un shim de mise encuentre su intérprete, y mise puede escribir ahí (por ejemplo, al
  instalar una herramienta o al cambiar sus ajustes). Su estado y su caché sí se mueven, y la
  confianza que da a un `mise.toml` vive en su estado, así que queda en el directorio temporal y
  no en tu perfil.

La segunda capa es el paquete `tests.unit` (véase «Perfil desechable»): al importarlo (lo que
importa también `tests`) mueve toda la ejecución a una `HOME` temporal, sin ninguna variable
`XDG_*` heredada. Las cuatro de la primera capa dejan de usarse (las carpetas XDG pasan a ser las
de por defecto dentro de esa `HOME`), aunque la primera capa sigue creando y borrando la suya.
Así queda cubierto `HOME` y se da a la ejecución un `XDG_RUNTIME_DIR` privado; no lo están una
prueba que vacíe el entorno ni las carpetas de mise.

Toda ejecución de las pruebas de Python carga las dos capas, porque cada módulo importa
`tests.unit.profile_env` antes de importar código del proyecto y
`tests/unit/test_profile_isolation.py` falla si uno no lo hace: da igual cómo se lance. El comando
lleva `-t .` para que `discover` importe los módulos como `tests.unit.<módulo>`, con ambos paquetes
cargados antes de cualquiera. Para un módulo concreto, desde la raíz del repositorio, sirven
`python3 -m unittest tests.unit.<módulo>`, `python3 -m unittest tests/unit/<módulo>.py` (unittest
convierte esa ruta relativa en el nombre con puntos) y `python3 tests/unit/<módulo>.py` (el archivo
se ejecuta como guion, pero su primera importación carga las capas). Un programa que no sea un
módulo de pruebas y solo importe `tests` obtiene únicamente la primera. Las pruebas no deben
apoyarse en este aislamiento para ejecutar un `flatpak` real: simulan el programa.

Las pruebas de la lógica de la barra en JavaScript se ejecutan con Node.js:

```sh
node tests/unit/layout.test.js
node tests/unit/drag.test.js
```

Para una regresión concreta, por ejemplo la política de CI:

```sh
python3 -m unittest tests.unit.test_ci_workflows
```

En CI la suite se reparte en 8 shards (`unit-shard` en `.github/workflows/unit.yml`) para que
tarde menos: `tests/ci_shards.py` descubre los módulos `tests/unit/test*.py` y cada uno corre
en exactamente un shard, así que un módulo nuevo entra solo. Los módulos de `SPLIT_MODULES` (hoy
`test_install`, más de un tercio de la suite, y `test_display`) se reparten prueba a prueba (`módulo.Clase.test_x`,
leídas del código con `ast`), de modo que una clase o una prueba nueva de esos módulos también entra
sola. Para ver o ejecutar lo que corre un shard:

```bash
# Cambia el 1 por el shard (de 1 a 8). Si el reparto falla o el shard queda vacío, avisa y se
# detiene sin ejecutar nada (una sustitución vacía ejecutaría la suite entera).
(
  set -euo pipefail
  selection=$(python3 -B tests/ci_shards.py 1 8)
  mapfile -t modules <<< "$selection"
  if [[ ${#modules[@]} -eq 0 || -z ${modules[0]} ]]; then
    echo "El shard no recibe ningún módulo: no se ejecuta nada." >&2
    exit 1
  fi
  python3 -m unittest "${modules[@]}"
)
```

El check `unit` es el resumen de los ocho shards: falla si algún shard falla, se cancela o se
omite. Si añades un módulo muy lento (decenas de segundos), apunta su duración en `WEIGHTS` de
`tests/ci_shards.py` para mantener los shards equilibrados; si pesa tanto que un shard con él solo
se pasaría del tiempo, añádelo también a `SPLIT_MODULES` (`tests/unit/test_ci_shards.py` lo avisa).

Revisa las omisiones: ciertas pruebas de interfaz necesitan ejecutables que
pueden faltar en el equipo. Un test omitido no valida ese comportamiento.
Los dobles de procesos verifican decisiones locales, sin probar la instalación
real ni la política de autorización del equipo.

### Perfil desechable

Las pruebas de Python no usan tu perfil: `tests/unit/profile_env.py` las pasa a
una `HOME` temporal, sin ninguna variable `XDG_*` heredada (solo define un
`XDG_RUNTIME_DIR` privado) y sin las variables que llevan a tu sesión o a tus
archivos, entre ellas `DBUS_SESSION_BUS_ADDRESS`, `SWAYSOCK`, `WINEPREFIX`,
`PULSE_*`, `PIPEWIRE_*`, `SSH_AUTH_SOCK`, `GNUPGHOME`, `GIT_CONFIG_GLOBAL`,
`PYTHONUSERBASE` y `NOTIFY_SOCKET`.
Solo `MISE_DATA_DIR` y `MISE_CONFIG_DIR` siguen apuntando a tus carpetas, para
que los ejecutables gestionados con mise encuentren sus herramientas.

Tampoco heredan tu idioma (#397): sin `lang` en `config.json` los programas
usan el del sistema (la primera de `LC_ALL`, `LC_MESSAGES` y `LANG` con valor),
así que un `en_US` heredado cambiaría al inglés los mensajes en español que
esperan las pruebas. La ejecución quita `LC_ALL`, `LC_MESSAGES` y `LANGUAGE` y
fija `LANG=C.UTF-8` (español). Una prueba que compruebe otro idioma lo fija
ella misma, y un proceso hijo de la ejecución conserva el que ella le dio.

Las pruebas no usan tu sesión gráfica, aunque la tengas abierta: se eliminan
`DISPLAY` y `WAYLAND_DISPLAY` y Qt dibuja fuera de pantalla
(`QT_QPA_PLATFORM=offscreen`).

Todo módulo de pruebas nuevo debe cargar ese aislamiento antes de importar o
ejecutar código del proyecto, porque al lanzar un solo archivo no se carga por
sí solo:

```python
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
```

`ruff.toml` no aplica E402 (importaciones fuera de lugar) a `tests/`: ni esa línea
ni las importaciones que la siguen necesitan `noqa: E402`; la línea solo lleva
`F401` porque `profile_env` se importa por su efecto.

La sección `ayudas-de-pruebas` de `[lint.isort]` en `ruff.toml` agrupa `tests` en
un bloque propio, justo tras la biblioteca estándar, así que ruff ya coloca
`tests...` antes de `swayshell` y `maintenance` y `profile_env` se carga antes del
código del proyecto. El comentario `# isort: split` sirve para conservar el orden
entre importaciones de la MISMA sección: p. ej. `from tests.unit import profile_env`
debe ir antes de `from tests import ci_shards`, y sin el `split` ruff las
reordenaría alfabéticamente.

Antes de esa importación solo puede haber la documentación del módulo,
importaciones de la biblioteca estándar, `ROOT` y rutas derivadas de él, textos
literales, `shutil.which("…")` y `sys.path.insert` con una ruta del repositorio.
`tests/unit/test_profile_isolation.py` falla si un módulo no lo cumple. Si una
prueba necesita además un perfil vacío para ella sola, usa `isolate_profile` o
`isolated_environment` de `tests/unit/profile_env.py`.

Un proceso hijo de una ejecución ya aislada reutiliza su perfil: así, si una
prueba lo detiene con una señal, no quedan carpetas temporales sin borrar. La
ejecución principal borra su perfil al terminar y también cuando la interrumpen
`SIGTERM`, `SIGHUP` o `SIGQUIT` (por ejemplo un tiempo máximo); un fallo al
borrarlo se escribe en la salida de errores. Solo `SIGKILL` y un fallo del propio
proceso (como `SIGSEGV`) lo dejan en el directorio temporal (`sws-*`).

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

Autor y confirmante de cada commit deben usar una dirección noreply de GitHub
(la tuya está en Settings > Emails; ponla en `git config user.email`). El job
`privacy` rechaza cualquier otra.

```sh
gitleaks detect --no-banner --redact --source .
osv-scanner scan --recursive .
shellcheck scripts/*.sh tests/smoke/*.sh shell/modules/startmenu/run-exe.sh
ruff check --select S .
ruff check .
```

La CI ejecuta las dos pasadas de ruff. `ruff.toml` activa además E402 y E731 (para
que RUF100 no marque sus `noqa`) y ordena las importaciones con la sección
`[lint.isort]`.

Conjunto de reglas de ruff que se exige: el de `ruff.toml` (`ruff check .`: las
reglas por defecto de ruff, que incluyen entre otras RUF100, BLE001, C408, PLW1510,
SIM, FLY e I, más `S`, `E402` y `E731` por `extend-select`; E402 no aplica a
`tests/**`). La CI ejecuta esa pasada y además `ruff check --select S .`
(solo las reglas de seguridad). No se activan más reglas.
`ruff.toml` fija `required-version = ">=0.17.7,<0.18"` porque el conjunto por
defecto cambia entre versiones menores (la CI usa `0.17.7` en `security.yml`).
Como RUF100 forma parte de ese conjunto, un `noqa` de una regla que no está activa
(p. ej. `PTH123`) se marca como «no usado»: quítalo y deja el motivo en un comentario
normal. Un `noqa` de una regla activa (p. ej. `BLE001`, `E402`, `E731` o `S…`) debe
llevar su motivo tras ` - `; en un manejador que relanza la excepción o que registra su
traza con `logging.exception(...)` o `logging.error(..., exc_info=True)` no hace falta
`noqa` (ruff no lo marca) y basta el comentario `# reraises - motivo` o `# logs - motivo`.
`tests/unit/test_startmenu_security.py` comprueba esos comentarios con las mismas reglas que
ruff, pero solo en `shell/modules/startmenu/security.py`: en el resto del proyecto solo ruff lo vigila.

Amplía ShellCheck a los scripts afectados que estén fuera de esos patrones: añade cada
script nuevo a `files=(...)` en `.github/workflows/security.yml`, como exige el test
`test_shellcheck_covers_every_versioned_shell_script`.
No publiques valores secretos si una herramienta los detecta. Un análisis de
dependencias puede necesitar red; informa de fallos de consulta y de herramientas
ausentes. Las etiquetas de parche no eximen de los trabajos de CI.

Para documentación, comprueba enlaces locales, términos restringidos y los tests
que lean las guías. No presentes planes o resultados históricos de la
[auditoría](docs/AUDITORIA.md) como propiedades actuales sin verificar el código.
