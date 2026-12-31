# Integración continua

Todos los PR ejecutan todas las verificaciones de `.github/workflows/`
(`codeql.yml`, `osv.yml`, `privacy.yml`, `security.yml` y `unit.yml`), independientemente de
sus etiquetas. `release.yml` no es una verificación: solo se dispara al subir
un tag `v*` (véase más abajo) y no se ejecuta en los PR:

- **Seguridad**: `forbidden-words`,
  `gitleaks`, `ruff-s` y `shellcheck`, todos en `security.yml`. `ruff-s`
  ejecuta dos comprobaciones con `ruff==0.17.7`: `ruff check --select S .`
  (solo las reglas de seguridad) y `ruff check .`
  (todas las reglas de `ruff.toml`, incluidas `S` y el orden de las
  importaciones).
- **Privacidad**: `privacy`, en `privacy.yml`.
- **Análisis y pruebas**: `Analyze (python)` de
  `codeql.yml`, `osv-scan` de `osv.yml` y `unit` de `unit.yml`, incluida la
  suite completa de pruebas unitarias. `unit` es el resumen que exige que
  pasen los ocho shards, de `unit-shard (1/8)` a `unit-shard (8/8)` (véase
  más abajo). `unit` conserva el nombre del check como resumen estable: falla si
  algún shard falla, se cancela o se omite.

Los `push` a `main` también ejecutan todas las verificaciones. Las
revisiones programadas semanales (`codeql.yml`, `osv.yml` y `security.yml`)
también ejecutan todo; `unit.yml` no tiene ejecución programada.

Estos son los flujos de trabajo de `.github/workflows/`; los de verificación
validan cada cambio y algunos ejecutan revisiones semanales:

- `unit.yml`: pruebas unitarias de Python y validación de estado QML/JS. La
  suite (26-30 minutos en un solo job) se reparte en una matriz de 8 shards
  (`unit-shard`) que corren en paralelo, cada uno en su contenedor de Fedora y
  con el usuario sin privilegios de siempre. `tests/ci_shards.py` descubre los
  módulos `tests/unit/test*.py`, pesa los lentos de forma explícita (`WEIGHTS`)
  y reparte el resto de forma determinista: cada módulo corre en exactamente un
  shard y uno nuevo entra solo, sin tocar el workflow. Los módulos de
  `SPLIT_MODULES` (`test_install`, más de un tercio de la suite, #529, y
  `test_display`) se reparten prueba a prueba (`módulo.Clase.test_x`, leídas del código con `ast`)
  y también entran solas las clases y pruebas nuevas; `test_ci_shards` exige que
  la unión de los ocho shards sea exactamente el conjunto de pruebas de
  `tests/unit`, sin repeticiones; además exige que ningún shard pase de 15 min
  en CI (la mitad del límite de 30), calculados con el peso local de cada unidad
  por 2,1 (en general) o por 3,6 (pruebas de `test_install`, partido o entero,
  que en CI es bastante más lento que el resto). Los factores están calibrados
  con el run 52865974623: con 4 shards el más lento tardó 22,35 min con unos
  9 min locales de carga, y los anteriores (1,45 y 2,5) preveían unos 16 min,
  así que la prueba no avisó. Con 8 shards la estimación del más lento ronda los
  12 min; con 4 pasa de 22 min y la prueba falla. El equilibrio depende de
  los tiempos de `WEIGHTS`, medidos en local en #500. Un shard sin unidades
  falla. El trabajo `unit` espera a los ocho y falla si alguno no termina en éxito,
  también si se cancela o se omite (`if: always()` impide que un shard fallido
  deje el resumen omitido, que no bloquearía la integración). Tras añadir un
  módulo muy lento, añádelo a `WEIGHTS` para mantener el equilibrio; `python3
  tests/ci_shards.py SHARD 8` muestra las unidades (módulos o pruebas) de un
  shard.
- `security.yml`: detección de secretos con Gitleaks, Ruff sobre Python
  (`ruff check --select S .` y `ruff check .`, con las reglas de `ruff.toml`), revisión de scripts shell con ShellCheck y
  control de términos prohibidos en el árbol. El trabajo `shellcheck` revisa
  `scripts/*.sh`, `tests/smoke/*.sh` y `shell/modules/startmenu/run-exe.sh`.
  La prueba `test_shellcheck_covers_every_versioned_shell_script`
  (`tests/unit/test_ci_workflows.py`) falla si un script de shell versionado
  (extensión `.sh`, `.bash`, `.zsh` o `.ksh`, o primera línea con shebang de
  shell) no coincide con la lista del trabajo; al añadir un script fuera de esas
  rutas, añádelo a la lista `files=(...)` de `security.yml`.

  Para declarar una excepción de las palabras vigiladas, añade una entrada al
  mapa `allowed` del paso «Check forbidden terms»: la ruta del archivo y la
  expresión regular completa de los únicos tokens que puede contener. El token
  es la secuencia máxima sin espacios que contiene la palabra, con su
  puntuación exacta (comillas, comas, paréntesis, corchetes, `;`): una URL
  permitida con algo pegado, como `…/;v=2`, es otro token y falla. Cada
  excepción se escribe como el literal que existe hoy, sin alternativas que
  combinen nombres, terminaciones o puntuación que no aparecen juntos (por
  ejemplo, `"network.dns_…": "…",` con su coma final, o cada URL de la prueba
  de velocidad con la puntuación de su propia línea). La única salvedad es el SHA
  fijado en `.github/workflows/osv.yml`: su excepción acepta cualquier SHA de 40
  cifras hexadecimales, porque cambia con cada actualización. Si lo
  permitido necesita espacios (un par clave/valor de i18n, una frase de la
  licencia), el token solo se acepta además en la línea exacta que declara
  `allowed_line` para ese archivo. Ningún archivo queda exento, tampoco el
  workflow, donde las palabras se escriben con corchetes. Los archivos con
  bytes NUL se revisan igual que el resto (cada NUL cuenta como un carácter
  más del token y de la línea exacta). Como un NUL entre letras parte la
  palabra (UTF-16: `o\0m\0a…`), cada archivo se cuenta además con los NUL
  eliminados, y si salen más apariciones de las palabras vigiladas (las dos
  comprobaciones) que con los NUL conservados, el paso falla por palabra
  oculta. Del nombre del otro sistema y de las apariciones no permitidas, el
  registro muestra como máximo 5 fragmentos por archivo y comprobación, más
  una línea `... y N mas` con los fragmentos restantes (el paso falla igual,
  aunque no se muestren todos). En la comprobación del nombre del otro sistema
  cada fragmento puede reunir varias apariciones cercanas, así que N cuenta
  fragmentos, no apariciones; en la de la lista de excepciones cada elemento es
  un token, que también puede contener la palabra más de una vez. Cada
  fragmento lleva su etiqueta `archivo:línea`, con el
  nombre saneado en ambas comprobaciones por una única función y cortado a 200
  bytes (lo que se conserva siempre es el número de línea y el separador), y
  solo un trozo acotado de la coincidencia (40 caracteres a cada lado), con lo
  no imprimible escapado (`cat -vT`: los bytes de control salen como `^X` y
  también los bytes ≥ 0x80, así que el UTF-8 imprimible sale en notación `M-`,
  por ejemplo `ñá` como `M-CM-1M-CM-!`; el registro es solo ASCII a propósito).
  Un NUL y un byte `\001` real salen igual, como `<NUL|^A>`. La búsqueda
  del nombre del otro sistema se aplica a todos los archivos, imágenes
  incluidas. Solo tres fondos de pantalla
  (`assets/wallpapers/swayshell-aurora-acantilado.jpeg`,
  `swayshell-aurora-fiordo.jpeg` y `swayshell-cristal-fluido.jpeg`), y solo si
  sus tres primeros bytes son la firma JPEG (`ffd8ff`), quedan fuera de la
  lista de excepciones: son binarios opacos y sus metadatos pueden nombrar a
  la herramienta que los generó. Cualquier otra imagen, esté donde esté y
  tenga la firma que tenga, esas rutas sin la firma o un binario de otro tipo
  también se revisan contra esa lista como texto. Un
  archivo que no se puede leer, o un fallo de lectura o de grep (todo salvo
  «sin coincidencias»), hace fallar el paso. Lo comprueba
  `tests/unit/test_forbidden_words_job.py`, que ejecuta el script del
  workflow sobre árboles de prueba y sobre el propio repositorio.
- `privacy.yml`: falla si hay un correo electrónico o un enlace o dato de
  sesión de un asistente de IA en los archivos versionados o, en un PR, en los
  mensajes y nombres de sus commits y en su título y cuerpo; además, autor y
  confirmante de cada commit deben usar una dirección noreply de GitHub. El
  registro solo dice archivo y línea o hash del commit, nunca el valor; por eso
  el título y el cuerpo se leen del JSON del evento y no pasan por el `env:` del
  paso, que GitHub Actions imprime. En los textos, las únicas direcciones
  `noreply` admitidas son las de la lista exacta del script y las de
  `users.noreply.github.com`. En las
  imágenes PNG, JPEG y WEBP revisa los metadatos, no los píxeles comprimidos; un
  texto o perfil de color comprimido de un PNG dañado o cortado también lo hace
  fallar. La
  lógica y las excepciones explícitas están en `tests/privacy_check.py` y las
  comprueba `tests/unit/test_privacy_check.py`. Solo detecta las formas de
  enlace y de identificador de sesión que enumera el script; otras no se ven.
  No revisa el contenido que un commit intermedio añade y otro posterior quita.
- `osv.yml`: análisis de vulnerabilidades conocidas en dependencias mediante
  OSV-Scanner.
- `codeql.yml`: análisis estático de seguridad sobre el código Python con CodeQL.
- `release.yml`: publicación de la versión, solo con un `push` de un tag `v*`
  (no en PR, en `push` a `main` ni programada). Comprueba que el tag coincide
  con `VERSION` (`vX.Y.Z`) y publica el archivo `swayshell-<tag>.tar.gz` y
  `SHA256SUMS` en la release de GitHub.
- `.github/dependabot.yml`: mantiene actualizadas semanalmente las acciones de CI.

La etiqueta `patch` no omite comprobaciones ni modifica esta política. Poner o
quitar una etiqueta en un PR no lanza, reinicia ni cancela ninguna verificación:
`pull_request` solo reacciona a `opened`, `synchronize` y `reopened` (y en
`privacy.yml`, además, a `edited`, para volver a revisar el título y el cuerpo).
