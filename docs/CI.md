# Integración continua

Los flujos de trabajo de `.github/workflows/` se dividen en dos grupos:

- **Rápidos** (corren siempre, también en PR de parche): `forbidden-words`,
  `gitleaks`, `ruff-s` y `shellcheck`, todos en `security.yml`.
- **Lentos** (solo en PR que no son de parche): `Analyze (python)` de
  `codeql.yml`, `osv-scan` de `osv.yml` y `unit` de `unit.yml`. En un PR de
  parche **no se ejecuta la suite de pruebas unitarias**.

Los `push` a `main` ejecutan siempre ambos grupos, como red de seguridad. Las
revisiones programadas semanales (`codeql.yml`, `osv.yml` y `security.yml`)
también ejecutan todo; `unit.yml` no tiene ejecución programada.

## Cómo marcar un PR como parche

Un PR se considera de parche (cambios pequeños de mantenimiento) si lleva la
etiqueta de GitHub `patch`:

1. Abre el PR y, en la barra lateral derecha, sección *Labels*, añade la
   etiqueta `patch`. Si no existe en el repositorio, créala primero (cualquier
   color, sin descripción obligatoria).
2. Al añadir o quitar la etiqueta, GitHub reejecuta las comprobaciones
   automáticamente: los eventos `pull_request` escuchan
   `opened, synchronize, reopened, labeled, unlabeled`.
3. Con la etiqueta `patch`, solo se ejecutan las comprobaciones rápidas; los
   jobs lentos se omiten mediante
   `if: ${{ !contains(github.event.pull_request.labels.*.name, 'patch') }}`.
4. Sin etiqueta, el PR se trata como versión menor o mayor y se ejecuta todo
   (comportamiento por defecto y más seguro).

Quita la etiqueta `patch` cuando el cambio deje de ser un parche, y el PR
volverá a pasar la suite completa antes de fusionar. La etiqueta es la única
señal: aunque un parche toque `.github/` o `tests/`, no se ejecuta la suite
completa, así que usa la etiqueta solo en cambios realmente pequeños y de
bajo riesgo.
