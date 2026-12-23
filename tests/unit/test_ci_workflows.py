"""Las verificaciones obligatorias corren en todo PR, incluidas las etiquetas patch."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

WORKFLOWS = ROOT / ".github" / "workflows"

# Verificaciones de seguridad y trabajos obligatorios adicionales.
FAST = {"security.yml": ["gitleaks", "ruff-s", "shellcheck", "forbidden-words"]}
SLOW = {"codeql.yml": ["analyze"], "osv.yml": ["osv-scan"], "unit.yml": ["unit-shard", "unit"]}

# Único `if:` de nivel job que se admite: el resumen `unit` debe correr aunque falle un shard (un check omitido
# no bloquea la integración). Ninguna condición depende de etiquetas.
ALWAYS = {("unit.yml", "unit"): ["if: ${{ always() }}"]}

RELEASE = {"release.yml": ["release"]}

PULL_REQUEST_TYPES = "types: [opened, synchronize, reopened, labeled, unlabeled]"

JOBS = re.compile(r"^jobs:\n(.*?)(?=^\S|\Z)", re.M | re.S)
JOB_KEY = re.compile(r"^  ([A-Za-z0-9_-]+):$", re.M)


def jobs(text: str) -> dict[str, str]:
    """Devuelve {job: bloque} del mapa jobs:, con claves indentadas 2 espacios."""
    section = JOBS.search(text)
    if section is None:
        raise ValueError("seccion jobs: no encontrada")
    body = section.group(1)
    keys = list(JOB_KEY.finditer(body))
    return {
        m.group(1): body[m.end(): keys[i + 1].start() if i + 1 < len(keys) else len(body)]
        for i, m in enumerate(keys)
    }


def job_level_ifs(block: str) -> list[str]:
    """Devuelve los `if:` de nivel job (4 espacios) del bloque, sin comentarios ni steps."""
    return [line.strip() for line in block.splitlines() if line.startswith("    if:")]


class CiPolicyTest(unittest.TestCase):
    def test_every_workflow_and_job_is_classified(self):
        for path in sorted(WORKFLOWS.glob("*.yml")):
            self.assertIn(path.name, {**FAST, **SLOW, **RELEASE}, f"{path.name} sin clasificar")
            listed = set(FAST.get(path.name, RELEASE.get(path.name, ())))
            listed.update(SLOW.get(path.name, ()))
            self.assertEqual(set(jobs(path.read_text(encoding="utf-8"))), listed, path.name)

    def test_release_is_tag_only_and_actions_are_pinned(self):
        text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
        self.assertIn("tags: ['v*']", text)
        self.assertNotIn("pull_request", text)
        self.assertIn("permissions:\n  contents: read", text)
        self.assertIn("permissions:\n      contents: write", jobs(text)["release"])
        actions = re.findall(r"uses:\s*(\S+)", text)
        self.assertTrue(actions)
        for action in actions:
            self.assertRegex(action, r"@[a-f0-9]{40}$")
        self.assertIn('sha256sum "$archive" > SHA256SUMS', text)
        self.assertIn('"$work/$archive" "$work/SHA256SUMS"', text)

    def test_release_fails_when_tag_differs_from_version(self):
        text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
        self.assertIn("< VERSION", text)
        self.assertIn('[[ $RELEASE_TAG == "v$version" ]]', text)
        self.assertLess(text.index('"v$version"'), text.index("gh release create"))
        self.assertNotIn("git tag", text)
        self.assertNotIn("git push", text)

    def test_unit_runs_in_official_fedora_with_quickshell(self):
        text = (WORKFLOWS / "unit.yml").read_text(encoding="utf-8")
        self.assertRegex(text, r"image: registry\.fedoraproject\.org/fedora:\S+")
        self.assertRegex(text, r"dnf install -y [^\n]*\\\n(?:[^\n]*\\\n)*[^\n]*\bquickshell\b")
        self.assertIn("command -v quickshell", text)
        for forbidden in ("copr", "curl", "wget", "--add-repo", "addrepo", "rpmfusion"):
            self.assertNotIn(forbidden, text.lower())
        self.assertLess(text.index("dnf install"), text.index("python3 -m unittest"))

    def test_unit_installs_the_tools_that_register_the_windows_program_launcher(self):
        # Sin ellas el instalador no escribe el lanzador ni el generador de miniaturas y no se comprueban.
        text = (WORKFLOWS / "unit.yml").read_text(encoding="utf-8")
        commands = [line.strip() for line in text.replace("\\\n", " ").splitlines()]
        install, = [line for line in commands if line.startswith("dnf install ")]
        for package in ("xdg-utils", "desktop-file-utils"):
            self.assertIn(package, install.split())
        for tool in ("xdg-mime", "update-desktop-database"):
            self.assertIn(f"command -v {tool}", commands)

    def test_unit_tells_the_tests_they_run_in_ci(self):
        # La prueba del lanzador falla en lugar de omitirse solo cuando sabe que corre en el workflow.
        text = (WORKFLOWS / "unit.yml").read_text(encoding="utf-8")
        commands = [line.strip() for line in text.replace("\\\n", " ").splitlines()]
        run, = [line for line in commands if "python3 -m unittest" in line]
        self.assertIn('GITHUB_ACTIONS="$GITHUB_ACTIONS"', run)

    def test_unit_runs_without_root(self):
        # El instalador y las operaciones del proyecto rechazan root.
        text = (WORKFLOWS / "unit.yml").read_text(encoding="utf-8")
        commands = [line.strip() for line in text.replace("\\\n", " ").splitlines()]
        runs = [line for line in commands if "python3 -m unittest" in line]
        self.assertEqual(len(runs), 1)
        self.assertRegex(
            runs[0],
            r'^runuser -u runner-test -- env .*\bHOME=/home/runner-test +python3 -m unittest "\$\{modules\[@\]\}"$',
        )
        self.assertLess(text.index("useradd -m runner-test"), text.index("runuser -u runner-test"))

    def test_unit_does_not_configure_what_the_test_profile_replaces(self):
        # Las pruebas llevan HOME, XDG_RUNTIME_DIR y la configuración global de Git a un perfil propio.
        text = (WORKFLOWS / "unit.yml").read_text(encoding="utf-8")
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        for ineffective in ("XDG_RUNTIME_DIR", "safe.directory", "git config"):
            self.assertNotIn(ineffective, code)

    def test_unit_shows_qml_console_log(self):
        # Sin esta regla, el Quickshell de Fedora calla console.log y las pruebas QML no ven sus marcas.
        text = (WORKFLOWS / "unit.yml").read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^ +QT_LOGGING_RULES: qml\.debug=true$")
        commands = [line.strip() for line in text.replace("\\\n", " ").splitlines()]
        run, = [line for line in commands if "python3 -m unittest" in line]
        self.assertIn('QT_LOGGING_RULES="$QT_LOGGING_RULES"', run)

    def test_unit_jobs_have_bounded_timeout(self):
        # Sin límite propio un panel colgado retiene el runner hasta el tope de GitHub (6 h).
        blocks = jobs((WORKFLOWS / "unit.yml").read_text(encoding="utf-8"))
        for job in ("unit-shard", "unit"):
            declared = re.findall(r"(?m)^    timeout-minutes: (\d+)\s*$", blocks[job])
            self.assertEqual(len(declared), 1, f"{job} debe declarar timeout-minutes a nivel de job")
            self.assertGreater(int(declared[0]), 0, job)
            self.assertLessEqual(int(declared[0]), 60, job)

    def test_unit_is_split_in_three_shards_that_cannot_diverge_from_the_split(self):
        # El reparto (tests/ci_shards.py) recibe el número de shard y el tamaño de la matriz: el workflow no
        # repite el total en ningún otro sitio, y el nombre del job (que da el del check) lo muestra.
        block = jobs((WORKFLOWS / "unit.yml").read_text(encoding="utf-8"))["unit-shard"]
        self.assertRegex(block, r"(?m)^    strategy:\n(?:      .*\n)*?      matrix:\n        shard: \[1, 2, 3\]\n")
        self.assertRegex(block, r"(?m)^      fail-fast: false$")
        self.assertRegex(block, r"(?m)^          SHARD: \$\{\{ matrix\.shard \}\}$")
        self.assertRegex(block, r"(?m)^          TOTAL: \$\{\{ strategy\.job-total \}\}$")
        self.assertRegex(block, r"(?m)^    name: unit-shard \(\$\{\{ matrix\.shard \}\}/\$\{\{ strategy\.job-total \}\}\)$")
        self.assertRegex(block, r'(?m)^          selection=\$\(python3 -B tests/ci_shards\.py "\$SHARD" "\$TOTAL"\)$')

    def test_unit_shard_fails_when_it_receives_no_module(self):
        # Un shard sin módulos ejecutaría cero pruebas y saldría en verde: el paso debe fallar antes.
        block = jobs((WORKFLOWS / "unit.yml").read_text(encoding="utf-8"))["unit-shard"]
        self.assertIn("set -euo pipefail", block)
        self.assertIn("mapfile -t modules <<< \"$selection\"", block)
        self.assertIn("[[ ${#modules[@]} -gt 0 && -n ${modules[0]} ]]", block)
        self.assertLess(block.index("[[ ${#modules[@]} -gt 0"), block.index("runuser -u runner-test"))
        # Ninguna lista fija de módulos ni filtro alternativo: lo que corre es lo que reparte el script.
        self.assertNotIn("tests.unit.test_", block)
        self.assertNotIn("discover", block)

    def test_unit_summary_job_keeps_the_check_name_and_requires_every_shard(self):
        # El check `unit` es el nombre estable que resume los shards: falla si algún shard no termina en
        # success (falla, se cancela o se omite).
        block = jobs((WORKFLOWS / "unit.yml").read_text(encoding="utf-8"))["unit"]
        self.assertRegex(block, r"(?m)^    needs: \[unit-shard\]$")
        self.assertEqual(job_level_ifs(block), ALWAYS[("unit.yml", "unit")])
        self.assertRegex(block, r"(?m)^          SHARDS_RESULT: \$\{\{ needs\.unit-shard\.result \}\}$")
        self.assertIn("[[ $SHARDS_RESULT == success ]]", block)
        self.assertNotIn("container:", block)

    def test_unit_jobs_and_steps_never_continue_on_error(self):
        # `continue-on-error` en un shard, en el resumen o en cualquiera de sus pasos dejaría pasar un fallo en verde.
        text = (WORKFLOWS / "unit.yml").read_text(encoding="utf-8")
        blocks = jobs(text)
        self.assertEqual(sorted(blocks), ["unit", "unit-shard"])
        for job in ("unit-shard", "unit"):
            self.assertNotRegex(blocks[job], r"continue-on-error", job)
        self.assertNotRegex(text, r"continue-on-error")

    def test_unit_actions_are_pinned_by_sha(self):
        text = (WORKFLOWS / "unit.yml").read_text(encoding="utf-8")
        actions = re.findall(r"uses:\s*(\S+)", text)
        self.assertTrue(actions)
        for action in actions:
            self.assertRegex(action, r"@[a-f0-9]{40}$")

    def test_pull_request_types_react_to_labels(self):
        for name in list(FAST) + list(SLOW):
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            self.assertIn(PULL_REQUEST_TYPES, text, name)

    def test_required_jobs_run_on_patch_pull_requests(self):
        for name, names in SLOW.items():
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            self.assertNotIn("labels.*.name", text, name)
            for job in names:
                self.assertEqual(job_level_ifs(jobs(text)[job]), ALWAYS.get((name, job), []), f"{name}:{job}")

    def test_ruff_version_is_pinned(self):
        block = jobs((WORKFLOWS / "security.yml").read_text(encoding="utf-8"))["ruff-s"]
        self.assertRegex(block, r"install --disable-pip-version-check ruff==\d+\.\d+\.\d+\s*\n")

    def test_fast_jobs_run_on_patch_pull_requests(self):
        for name, jobs_ in FAST.items():
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            self.assertNotIn("labels.*.name", text, name)
            for job in jobs_:
                self.assertEqual(job_level_ifs(jobs(text)[job]), [], f"{name}:{job}")

    def test_push_to_main_runs_everything(self):
        for name in list(FAST) + list(SLOW):
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            push = re.search(r"^  push:\n((?:    .*\n)*)", text, re.M)
            self.assertIsNotNone(push, name)
            self.assertIn("branches: [main]", push.group(1), name)


if __name__ == "__main__":
    unittest.main()
