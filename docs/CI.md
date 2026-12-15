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

La etiqueta `patch` no omite comprobaciones ni modifica esta política.
