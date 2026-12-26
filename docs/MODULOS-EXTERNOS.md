# Módulos externos: confianza explícita

Los externos son programas QML de confianza, ejecutados **dentro del proceso
del shell**, con la autoridad del usuario. Sus declaraciones no son un sandbox,
una lista de permisos impuesta ni una garantía de comportamiento. `network: false`
no impide abrir conexiones. El contrato visual se comprueba después de crear
el objeto y tampoco constituye una frontera de seguridad.

## Instalar y autorizar

Los módulos oficiales siguen en `shell/modules/`; los externos se instalan en
`${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/modules/<id>`. La lista de CLI y la
vista de ajustes los marcan como externos. Todos quedan desactivados inicialmente,
incluso si el manifiesto declara `defaultEnabled: true` o ya hay un ajuste que
solicita activarlos.

```sh
swayshellctl module install ./mi-modulo
swayshellctl module trust mi-modulo
swayshellctl enable mi-modulo
```

`module trust` muestra ID, origen, paquetes, red, otras capacidades declaradas,
el SHA-256 y el aviso de riesgo. Hay que escribir exactamente el ID para aceptar;
Intro cancela. No acepta entrada sin terminal. `install --enable` solicita esta
misma autorización después de copiar. `--yes` acepta instalar o actualizar,
pero nunca autoriza ejecutar QML. La activación desde CLI o ajustes se rechaza
si falta la autorización. No se ejecuta QML al validar, instalar ni autorizar.

El esquema 1 rechaza claves y tipos desconocidos. Además de `network` y
`packages`, admite `permissions`, una lista opcional sin duplicados con valores
`files`, `process`, `network`, `credentials`, `auth`, `firewall`, `admin`.
Son información para decidir si confiar, no restricciones efectivas.
Declarar credenciales, autenticación, firewall o administración no habilita nada
antes de autorizar: ningún código externo se instancia ni recibe servicios.
Autorizar acepta **toda la autoridad real del código**, incluidas capacidades
que haya omitido o descrito de forma falsa en el manifiesto.

## Instalar desde la ventana gráfica

En el menú de inicio, página de módulos, la entrada «Instalar módulos y controladores»
abre una ventana que hace lo mismo que `module install`, `module trust`, `enable`,
`disable` y `module remove`, siempre como usuario y llamando solo a `swayshellctl`
con argumentos en lista. El origen es una URL `https` o una carpeta local. Un
repositorio o carpeta puede contener varios módulos en subcarpetas (también dentro
de `drivers/`); `swayshellctl module scan ORIGEN` los lista como JSON sin ejecutar
código y sin seguir enlaces simbólicos fuera del árbol.

Antes de instalar la ventana muestra origen, subcarpeta, paquetes, capacidades
declaradas y SHA-256. La confirmación queda ligada a ese SHA-256: se pasa como
`--sha256` a `module install` (junto con `--no-overwrite`, para que la CLI misma
se niegue a reemplazar un módulo instalado aunque la ventana no haya podido leer
su lista), y si el contenido ya no coincide la instalación se aborta antes de
publicar. Para listar, `module scan` copia cada candidato una sola vez a una
carpeta privada (modo 0700) y toma de esa copia los datos mostrados y el SHA-256,
de modo que no pueden diferir; una ruta que no se puede mostrar tal cual (demasiado
larga o con caracteres de control) se rechaza con un error en vez de recortarla.
Instalar **nunca autoriza** el código. Para autorizarlo la ventana abre una
terminal (el mismo `foot` temático y `systemd-run --user` que usan otras páginas,
con los argumentos en lista y sin shell) que ejecuta
`swayshellctl module trust ID --sha256=HASH`: ahí hay que teclear el ID, como
siempre. `--sha256` solo sirve para abortar si el contenido cambió desde la
revisión; nunca sustituye esa confirmación en terminal. Si se marcó «Activar
tras autorizar», la ventana activa el módulo solo cuando la terminal termina
con éxito.
Todo texto de un tercero (nombres, rutas, errores) se muestra como texto plano.
Si un módulo necesita un paso de sistema, la ventana solo avisa de que se consulte
su README; no eleva privilegios. No se consulta nada al arrancar.

## Registro y cambios

Cada autorización se escribe atómicamente, con modo 0600, en
`${XDG_STATE_HOME:-$HOME/.local/state}/swayshell/module-trust/<id>.json`.
Contiene SHA-256 de nombres relativos y bytes de todos los archivos instalados,
incluido el manifiesto, y las declaraciones de permisos. El directorio de
confianza es privado, modo 0700. No se guardan secretos.

Se crea una copia verificada bajo `module-trust/code/<id>/<sha256>/`, separada
del código oficial y de la instalación editable. Solo esa copia se entrega a
los hosts QML. Una edición del original no se carga automáticamente como código
nuevo. Al resolver la configuración se validan tanto la instalación como la
copia y la autorización. El arranque no reutiliza el estado sin comprobar los
externos, aunque se use `apply --if-missing`.

Un cambio de contenido o declaraciones revoca la autorización; restaurar los
bytes anteriores después de detectar el cambio no restaura la confianza.
Actualizar o reemplazar un módulo lo desactiva y publica esa desactivación.
Hay que autorizarlo y activarlo de nuevo. Los cambios manuales se detectan en
la siguiente resolución (`apply`, arranque o consulta de la lista). La consulta
revoca el registro, pero no interrumpe objetos que ya estaban ejecutándose:
aplica la configuración para descargarlos. Una copia ya ejecutada puede haber
iniciado otros procesos; desactivar no revierte sus efectos.

## Validación y límites

Antes de copiar y de cargar se comprueban el esquema y la contención de rutas.
Los nombres QML no pueden contener rutas absolutas ni `..`. Se rechazan enlaces
simbólicos en los archivos instalados, también los que apunten dentro del árbol,
y archivos especiales. Máximos por módulo: 500 archivos, 500 subdirectorios,
8 niveles de directorios y 5 MiB en total. Los archivos se crean con exclusión
sin sobrescribir archivos existentes; la instalación se publica desde un árbol
nuevo. El reemplazo de una instalación existente requiere confirmación explícita
(o `--yes`) y usa intercambio atómico de directorios, sin mezclar archivos.
Las copias autorizadas existentes nunca se sobrescriben.

Esto valida el paquete, no analiza ni confina su comportamiento. El QML puede
importar interfaces del sistema o acceder a rutas fuera de su paquete una vez
autorizado. No hay análisis estático que demuestre que sus declaraciones son
verdaderas. El hash identifica bytes; no demuestra autoría ni ausencia de malware.
El registro no protege frente a otro programa con el mismo usuario que pueda
modificar el estado, las copias o el propio shell. No es una defensa frente a
modificaciones concurrentes deliberadas realizadas con esa misma autoridad.

## Autoridad real y aislamiento por proceso

Un módulo autorizado puede usar procesos, archivos, red, servicios compartidos,
credenciales legibles por el usuario y las interfaces de autenticación o firewall
accesibles desde el shell. Puede solicitar operaciones administrativas; no recibe
por ello privilegios adicionales ni evita las comprobaciones y autorizaciones
del sistema. Puede bloquear el bucle de eventos, alterar la interfaz o comprometer
el proceso que aloja el bloqueo de sesión. Reducir el objeto `services` no
eliminaría estas capacidades mientras el código comparta proceso.

Investigación documental, 2026-12-14: Quickshell permite seleccionar una
[configuración independiente](https://quickshell.org/docs/v0.3.2/guide/introduction/)
y expone [IPC de funciones](https://quickshell.org/docs/v0.3.2/types/Quickshell.Io/IpcHandler/).
Eso permite estudiar módulos con ventanas propias en otro proceso. Su
[FAQ](https://quickshell.org/docs/v0.2.0/guide/faq/) advierte del coste de memoria
de un proceso por widget. No se ha probado aquí un prototipo de aislamiento.

El contrato actual entrega objetos visuales y servicios del mismo motor QML a
`Loader`; no hay en esas interfaces documentadas una forma de incrustar de manera
transparente un `Item` remoto dentro de la barra existente. Por tanto, separar
procesos es viable como rediseño con ventanas independientes o un protocolo de
datos y representación local; no es un cambio directo compatible con estos
módulos. Harían falta una interfaz IPC mínima validada, ciclo de vida, límites y
pruebas con compositor. Un proceso separado con el mismo usuario aún puede leer
sus archivos y acceder a sus servicios: la restricción de credenciales, red y
administración necesitaría además aislamiento del sistema e interfaces mediadas.
Nada de ese aislamiento está implementado ni se promete en esta versión.
