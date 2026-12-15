# Política de seguridad

## Cómo reportar

Comunica una posible vulnerabilidad a los mantenedores mediante un aviso privado
de seguridad del repositorio, si está habilitado. Si no existe un canal privado,
abre una incidencia solicitando uno, sin publicar detalles de explotación.
No hay un correo de seguridad ni un plazo de respuesta comprometido documentados.

Incluye la versión o commit, la ruta afectada, las precondiciones, el impacto
esperado y pasos mínimos para reproducir con datos ficticios. Indica qué has
observado y qué sigue siendo una hipótesis. No adjuntes credenciales, datos
personales ni registros completos de la sesión. Coordina con los mantenedores
la publicación de detalles y de la corrección.

## Alcance

El alcance incluye el bootstrap, el instalador y la desinstalación, la CLI,
la actualización y recuperación, la interfaz, el bloqueo de sesión y la carga
de módulos. Los programas y servicios externos tienen sus propios mantenedores;
los errores de integración de swayshell sí pertenecen a este proyecto.

Autorizar un módulo externo permite ejecutar su código con la autoridad del
proceso. Su comportamiento malicioso no queda contenido por el manifiesto.
Los posibles fallos que eludan la autorización o la validación deben reportarse.
Consulta el [modelo de amenazas](docs/MODELO-AMENAZAS.md) y la
[política de módulos externos](docs/MODULOS-EXTERNOS.md).

## Versiones soportadas

Esta política centra las correcciones en la última versión estable publicada
(v0.1.14 en esta revisión). No se comprometen parches retroactivos para v0.1.8
a v0.1.13 ni versiones anteriores; actualiza antes de comprobar una regresión.
La rama de desarrollo permite validar cambios, pero no constituye una línea
estable con soporte separado. No hay un calendario de mantenimiento garantizado.

El [historial](CHANGELOG.md) recoge las correcciones publicadas. Una comprobación
de salud o un análisis sin hallazgos no demuestra ausencia de vulnerabilidades.
La [auditoría](docs/AUDITORIA.md) describe una revisión anterior a varias de esas
correcciones: sus hallazgos deben contrastarse con la versión utilizada.
