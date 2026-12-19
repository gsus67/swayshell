# Integración continua

Todos los PR ejecutan todas las verificaciones de `.github/workflows/`,
independientemente de sus etiquetas:

- **Seguridad**: `forbidden-words`,
  `gitleaks`, `ruff-s` y `shellcheck`, todos en `security.yml`.
- **Análisis y pruebas**: `Analyze (python)` de
  `codeql.yml`, `osv-scan` de `osv.yml` y `unit` de `unit.yml`, incluida la
  suite completa de pruebas unitarias.

Los `push` a `main` también ejecutan todas las verificaciones. Las
revisiones programadas semanales (`codeql.yml`, `osv.yml` y `security.yml`)
también ejecutan todo; `unit.yml` no tiene ejecución programada.

Los flujos de trabajo en `.github/workflows/` validan cada cambio y ejecutan
revisiones semanales:

- `unit.yml`: pruebas unitarias de Python y validación de estado QML/JS.
- `security.yml`: detección de secretos con Gitleaks, reglas de seguridad de
  Python con Ruff (`--select S`), revisión de scripts shell con ShellCheck y
  control de términos prohibidos en el árbol.
- `osv.yml`: análisis de vulnerabilidades conocidas en dependencias mediante
  OSV-Scanner.
- `codeql.yml`: análisis estático de seguridad sobre el código Python con CodeQL.
- `.github/dependabot.yml`: mantiene actualizadas semanalmente las acciones de CI.

La etiqueta `patch` no omite comprobaciones ni modifica esta política.
