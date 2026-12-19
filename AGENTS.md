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
9. **Sin comparaciones con otros sistemas o escritorios.** El código, los
   comentarios, los textos i18n y la documentación no comparan ni nombran
   Windows 11, macOS u otros sistemas como referencia de diseño («como en
   Windows», «as in macOS», «like Windows»): esto es Linux, Fedora y Sway. Se
   permiten las funciones legítimas que tratan programas de Windows (`.exe`,
   máquina virtual de Windows, Wine/Proton).

`tests/unit/test_project_rules.py` comprueba automáticamente la regla 1 sobre los
archivos versionados de `.github/`, `bin/`, `config/`, `docs/`, `examples/`,
`i18n/`, `lib/`, `scripts/`, `shell/`, `systemd/`, `themes/` y de la raíz. Quedan
fuera `AGENTS.md` y `CHANGELOG.md` (deben citar los términos prohibidos para
enunciar las reglas y su historial) y `tests/` (esa prueba cita los patrones que
detecta). No omite ningún archivo en silencio: los que no son UTF-8 se leen con
`errors="replace"`. Detecta SwayFX (`swayfx`, `layer_effects`, `blur_radius`),
cualquier activación de COPR (`dnf copr enable`, también en listas, con
tabuladores o con `config-manager addrepo`) y descargas ejecutadas por un shell
(`curl … | sh`, `bash <(curl …)`, `sh -c "$(curl …)"`, descargar a un fichero y
ejecutarlo en la misma línea lógica). Una tubería sin descarga previa (`x | sh`)
ejecuta contenido local y no es un hallazgo. La única excepción de COPR es
`jdxcode/mise`, limitada a `shell/modules/startmenu/maintenance.py` y a sus
literales exactos con límites de token (`jdxcode/mise-evil`, `evil/jdxcode/mise`
o `…:jdxcode:mise-evil` fallan). También comprueba la regla 9 en los mismos
archivos: detecta `macOS`, `Windows 11` y las comparaciones («como en», «igual
que en», «al estilo de», «like», «as in», «similar to»… seguidas de `Windows` o
`macOS`); no es un hallazgo hablar de programas, de la máquina virtual o de
ventanas de Windows (`Select a Windows program`). No comprueba la regla 2
(sondeos): eso lo cubre la revisión (regla 7).
