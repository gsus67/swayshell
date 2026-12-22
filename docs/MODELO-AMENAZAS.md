# Modelo de amenazas

## Activos y fronteras

Se pretende proteger la configuración y los archivos del usuario, la integridad
del código instalado, la sesión y el consentimiento antes de ejecutar contenido
externo o solicitar operaciones administrativas. Las entradas incluyen descargas,
repositorios, manifiestos, configuración y datos de aplicaciones.

Se consideran orígenes comprometidos, paquetes o módulos hostiles, rutas enlazadas
y cambios concurrentes de archivos. No se presupone que el código autorizado sea
inofensivo. Un atacante con control administrativo del equipo o del propio
intérprete puede superar las comprobaciones locales descritas.

## Controles y límites

| Frontera | Control observado | Límite |
| --- | --- | --- |
| Publicación descargada | Verificación SHA-256 antes de extraer y ejecutar; opciones de firma. | `SHA256SUMS` del mismo origen solo detecta corrupción. Un origen comprometido puede sustituir archivo y resumen. La firma requiere una clave de confianza obtenida por separado. |
| Actualización Git | Origen admitido, checkout limpio, avance rápido, canal estable y commit fijado tras la previsualización. | Los tags no se verifican por firma. El control del origen permite publicar contenido hostil. |
| Módulos externos | Confirmación explícita del contenido, hash y copia verificada antes de habilitar. | Se ejecutan con la autoridad del proceso. Las capacidades declaradas no son permisos impuestos ni aislamiento. |
| Paquete descargado por el menú | Ausencia del verificador o fallo de firma bloquean antes de privilegios; revalidación de identidad y metadatos. | Depende de la confianza del verificador y del gestor. No se fija aquí una identidad independiente de editor. |
| Instalación y retirada | Rechazo temprano de root, comprobaciones de enlaces y pertenencia de archivos. | Ejecutar un script ya manipulado sigue implicando confiar en él. La pertenencia no equivale a una transacción de todo el sistema. |
| Máquina virtual de Windows | Podman sin root y sin capacidades añadidas; visor y RDP solo en `127.0.0.1`; visor con contraseña; contraseña como secreto de Podman; solo se tocan objetos con la etiqueta propia; imagen fijada por digest. | La imagen es de terceros y descarga Windows por su cuenta: el digest fija el contenido, no la confianza. Otro proceso de tu usuario puede leer el secreto. Desinstalar swayshell conserva la máquina y sus datos. |
| Emparejamiento Bluetooth | Solo al pedirlo el usuario; agente propio que solo contesta a la conexión de `bluetoothd` y solo por el equipo elegido; rechaza las autorizaciones de servicio; los nombres ajenos se limpian, se acortan y se muestran como texto plano; los códigos se confirman o escriben en el panel. | Un equipo sin pantalla ni teclado puede emparejarse sin preguntar («Just Works»), sin protección frente a un intermediario. El nombre lo elige el otro equipo y no prueba su identidad. Tras emparejar se marca como de confianza: puede volver a conectarse sin preguntar hasta que se olvida. |
| Recuperación | Checkpoint, bloqueo, restauración del commit y del estado generado. | No revierte efectos externos, paquetes instalados o datos que el código autorizado haya cambiado. |

Un módulo autorizado puede acceder a archivos y credenciales legibles, procesos,
red e interfaces disponibles para el shell. También puede alterar la interfaz,
bloquear su ejecución o afectar al proceso que aloja el bloqueo de sesión.
No recibe automáticamente privilegios administrativos, pero puede solicitar
operaciones sujetas a la autorización del sistema.

## Carreras y confianza local

Existe riesgo residual de TOCTOU (cambio entre comprobación y uso) frente a un
proceso deliberadamente hostil con el mismo UID. Las comprobaciones de identidad,
permisos, copias y bloqueos reducen determinadas carreras, pero ese proceso puede
modificar código y estado accesibles al usuario. Los hashes y registros locales
no establecen una frontera contra esa misma autoridad.

## Evidencia y uso

La [auditoría](AUDITORIA.md) recoge hallazgos históricos y pruebas aisladas;
el [historial](../CHANGELOG.md) identifica correcciones posteriores. Los tests
con dobles y los analizadores no sustituyen pruebas de sesión gráfica ni
demuestran ausencia de fallos. La salud de actualización comprueba importaciones,
configuración y manifiestos, sin validar toda la sesión.

Revisa el contenido antes de autorizar módulos, conserva copias independientes
de tus datos y consulta la [política de seguridad](../SECURITY.md) para reportar
posibles elusiones de estos controles. Los procedimientos operativos están en
[actualizaciones](ACTUALIZACIONES.md), [módulos externos](MODULOS-EXTERNOS.md)
y [recuperación](RECUPERACION.md).
