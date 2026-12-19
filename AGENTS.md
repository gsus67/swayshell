# Reglas del proyecto

Reglas obligatorias para cualquier persona o agente que cambie este repositorio.

1. **Solo componentes oficiales.** Únicamente Sway y los repositorios oficiales de
   Fedora. Prohibido SwayFX, forks, COPR o repositorios de terceros, descargas
   externas y `curl | sh` (o equivalentes). Excepciones aprobadas por el usuario:
   (a) COPR `jdxcode/mise` (mise no existe en Fedora oficial), solo por acción
   explícita del usuario con aviso; (b) umu-launcher, solo por instalación fácil
   iniciada por el usuario, con SHA256 fijado, nunca automática.
2. **Sin sondeos.** Ningún comando de prueba al arrancar para detectar
   capacidades: la configuración declara lo que hay, no se averigua ejecutando.
3. **Sin telemetría ni conexiones externas.** Nunca desactivar SELinux,
   firewalld ni Polkit, ni ejecutar como root.
4. **Ningún error es menor.** Todo hallazgo se corrige.
5. **Sin texto ni dependencias de otras distribuciones o entornos de escritorio**
   (solo Fedora y Sway; en particular, nada del entorno de escritorio del autor).
6. **Sin merge con CI en rojo ni sin revisión independiente.**
7. **Toda revisión comprueba las reglas 1 y 2.**
8. **El código específico de otra distribución (Arch) no puede ejecutarse en
   Fedora:** debe quedar protegido por la detección de distribución y no
   mostrarse.

`tests/unit/test_project_rules.py` comprueba automáticamente la regla 1 sobre los
archivos versionados (con la única excepción de COPR `jdxcode/mise`, limitada a
`shell/modules/startmenu/maintenance.py` y a sus literales exactos).
