# SELinux

## Backend de solo lectura (resumen y booleanos)

`lib/swayshell/selinux.py` lee el estado de SELinux como usuario normal. El puente
`shell/core/selinux_cli.py` lo expone en JSON con dos subcomandos, `summary` y
`booleans`; cualquier otro argumento se rechaza. Todavía no hay interfaz que lo use y
este módulo no puede cambiar nada: no existe ninguna función ni argv que modifique el
modo o un booleano, y SELinux nunca se desactiva desde swayshell.

### Qué ejecuta

Una lista cerrada de binarios oficiales de Fedora, buscados por ruta absoluta en
`/usr/sbin` y `/usr/bin` (nunca por `PATH`): `sestatus`, `getenforce` y `getsebool`.
La búsqueda y las lecturas se hacen solo cuando se pide la información; importar el
módulo o arrancar la sesión no ejecuta nada (regla 2 de `AGENTS.md`).

Cada orden se lanza sin shell, con argv fijo (`getenforce`, `sestatus`,
`getsebool -a`), sin entrada, con un entorno mínimo (`LC_ALL=C` y `LANG=C`, sin heredar
el del usuario), con un tiempo límite de 10 s y con la salida acotada a 256 KiB. Si la
salida supera el límite se rechaza entera, nunca se trunca ni se analiza a medias.

### Resultado

`read_summary()` devuelve `status` (`ok`, `unavailable` o `error`), `mode`
(`enforcing`, `permissive`, `disabled` o `unknown`), `policy` (política cargada, vacía
si no se conoce o si SELinux está desactivado), `configMode` (modo de arranque
configurado, si `sestatus` lo da) y `binaries` (cuáles de los tres existen). El modo sale
de `getenforce`; `sestatus` aporta la política y sirve de respaldo.

`read_booleans()` devuelve `booleans`, una lista ordenada por nombre de `{name, value}`
con `value` igual a `on` o `off`, más `total`, `enabled` y `skipped` (líneas
descartadas). Solo es el valor actual: la persistencia («permanente», «modificado») no
se infiere porque `getsebool -a` no la da.

Si falta `getenforce` y `sestatus`, o falta `getsebool`, el estado es `unavailable` con
la clave `selinux.unavailable`, sin excepción. Si `getsebool` falla porque el núcleo
arrancó sin SELinux, `read_booleans()` lo indica con el estado `disabled`, pero solo si
`getenforce` existe y responde `Disabled`; sin `getenforce` (aunque haya `sestatus`) ese
fallo se informa como error `selinux.read_failed`.

### Análisis estricto

- `getenforce` solo se acepta si es exactamente `Enforcing`, `Permissive` o `Disabled`.
- De `sestatus` solo se leen cuatro claves (`SELinux status`, `Loaded policy name`,
  `Current mode`, `Mode from config file`) y sus valores se validan; el resto se ignora.
- De `getsebool -a` solo se acepta la forma exacta `nombre --> on` o `nombre --> off`,
  con nombre `^[A-Za-z][A-Za-z0-9_]{0,127}$`. Una línea con caracteres de control, un
  nombre inválido, otra forma o un nombre repetido se descarta entera: nunca se
  «repara» un nombre quitándole caracteres. Más de 2048 booleanos se rechaza.
- Con UID 0 se rechaza con `selinux.root_unsupported`: la interfaz nunca corre como root.

Los fallos (tiempo agotado, salida demasiado grande, binario que no arranca o que
falla) devuelven una clave `selinux.*` presente en `i18n/es.json` y `i18n/en.json`.

### Pruebas

`tests/unit/test_selinux.py` usa salidas simuladas de los tres binarios (modos
`Enforcing`, `Permissive` y `Disabled`, listas normales, vacías, mal formadas, con
nombres inválidos, con caracteres de control y enormes), UID 0, binarios ausentes, tiempo
agotado y comprueba que importar el módulo no lanza ningún proceso.
