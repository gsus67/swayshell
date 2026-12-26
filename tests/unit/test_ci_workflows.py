"""Las verificaciones obligatorias corren en todo PR, incluidas las etiquetas patch."""
import fnmatch
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

# isort: split
from tests.unit.test_project_rules import (
    tracked_files,  # rutas versionadas (git ls-files): un solo listado
)

WORKFLOWS = ROOT / ".github" / "workflows"

# Verificaciones de seguridad y trabajos obligatorios adicionales.
FAST = {"security.yml": ["gitleaks", "ruff-s", "shellcheck", "forbidden-words"]}
SLOW = {"codeql.yml": ["analyze"], "osv.yml": ["osv-scan"], "unit.yml": ["unit-shard", "unit"]}

# Único `if:` de nivel job que se admite: el resumen `unit` debe correr aunque falle un shard (un check omitido
# no bloquea la integración). Ninguna condición depende de etiquetas.
ALWAYS = {("unit.yml", "unit"): ["if: ${{ always() }}"]}

RELEASE = {"release.yml": ["release"]}

PULL_REQUEST_TYPES = "types: [opened, synchronize, reopened, labeled, unlabeled]"

JOBS = re.compile(r"^jobs:\n(.*?)(?=^\S|\Z)", re.MULTILINE | re.DOTALL)
JOB_KEY = re.compile(r"^  ([A-Za-z0-9_-]+):$", re.MULTILINE)

# Un archivo versionado es un script de shell si termina en una de estas extensiones o su primera línea es una
# shebang de sh, bash, dash, ash, ksh, mksh o zsh (directa o mediante env, con cualquier opción y asignaciones).
SHELL_SUFFIXES = {".sh", ".bash", ".zsh", ".ksh"}
SHELL_NAMES = {b"sh", b"bash", b"dash", b"ash", b"ksh", b"mksh", b"zsh"}
# Sintaxis de GNU env: `env [OPCIÓN]... [-] [NOMBRE=VALOR]... [COMANDO [ARG]...]`. Las opciones solo se admiten antes
# del comando (getopt con `+`) y las largas se pueden abreviar con un prefijo único.
#   flag:     sin valor (-i, -0, -v, --help, --version, --list-signal-handling...)
#   value:    valor obligatorio, pegado (`-uVAR`, `--unset=VAR`) o en la palabra siguiente (`-u VAR`, `--unset VAR`)
#   optional: valor solo con `=` (`--block-signal[=SEÑAL]`, `--default-signal[=SEÑAL]`, `--ignore-signal[=SEÑAL]`)
#   split:    `-S CADENA` / `--split-string=CADENA`: la cadena se divide en palabras y se sigue analizando
ENV_LONG_OPTIONS = {
    b"ignore-environment": "flag",
    b"null": "flag",
    b"debug": "flag",
    b"list-signal-handling": "flag",
    b"help": "flag",
    b"version": "flag",
    b"unset": "value",
    b"chdir": "value",
    b"argv0": "value",
    b"block-signal": "optional",
    b"default-signal": "optional",
    b"ignore-signal": "optional",
    b"split-string": "split",
}
ENV_SHORT_WITH_VALUE = b"uCa"  # -u NOMBRE, -C DIR, -a ARG0 (las demás letras no llevan valor, salvo -S)


def env_long_kind(name: bytes) -> str:
    """Tipo de una opción larga de env (nombre completo o prefijo único); desconocida o ambigua cuenta como flag."""
    if name in ENV_LONG_OPTIONS:
        return ENV_LONG_OPTIONS[name]
    kinds = {kind for option, kind in ENV_LONG_OPTIONS.items() if name and option.startswith(name)}
    return kinds.pop() if len(kinds) == 1 else "flag"


def env_command_words(words: list[bytes]) -> list[bytes]:
    """Palabras del comando que ejecuta `env` (words va sin `env`): salta opciones, `--`, `-` y asignaciones."""
    words = list(words)
    while words and words[0] not in (b"-", b"--") and words[0].startswith(b"-"):
        word = words.pop(0)
        if word.startswith(b"--"):
            name, equals, attached = word[2:].partition(b"=")
            kind = env_long_kind(name)
            if kind == "value" and not equals and words:
                words.pop(0)
            elif kind == "split" and attached:
                words.insert(0, attached)
            continue
        for index in range(1, len(word)):  # opciones cortas agrupadas: -iSbash, -vS bash, -iuVAR
            letter, rest = word[index:index + 1], word[index + 1:]
            if letter in ENV_SHORT_WITH_VALUE:
                if not rest and words:
                    words.pop(0)
                break
            if letter == b"S":
                if rest:
                    words.insert(0, rest)
                break
    if words and words[0] == b"--":
        words.pop(0)
    if words and words[0] == b"-":
        words.pop(0)
    while words and b"=" in words[0]:
        words.pop(0)
    return words


def is_shell_shebang(first_line: bytes) -> bool:
    """True si la primera línea es una shebang de shell, directa o mediante `env` (opciones y VAR=valor incluidos)."""
    if not first_line.startswith(b"#!"):
        return False
    words = first_line[2:].split()
    if not words:
        return False
    if words[0].rsplit(b"/", 1)[-1] == b"env":
        words = env_command_words(words[1:])
        if not words:
            return False
    return words[0].rsplit(b"/", 1)[-1] in SHELL_NAMES


def glob_matches(pattern: str, tracked) -> set[str]:
    """Rutas versionadas que cubre un glob de bash sin dotglob: `*` no cruza `/` ni cubre nombres ocultos."""
    parts = pattern.split("/")
    found = set()
    for name in tracked:
        segments = name.split("/")
        if len(segments) != len(parts):
            continue
        if all(
            fnmatch.fnmatchcase(seg, part) and (not seg.startswith(".") or part.startswith("."))
            for seg, part in zip(segments, parts)
        ):
            found.add(name)
    return found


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

    def release_steps(self):
        text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
        body = jobs(text)["release"]
        parts = re.split(r"^      - ", body.split("    steps:\n", 1)[1], flags=re.MULTILINE)
        return text, [part for part in parts if part.strip()]

    def test_release_publishes_only_the_tarball_and_one_sha256sums(self):
        text, steps = self.release_steps()
        self.assertEqual(len(re.findall(r'sha256sum "\$archive" > SHA256SUMS', text)), 1)
        self.assertEqual(text.count("gh release create"), 1)
        self.assertEqual(len([s for s in steps if "gh release create" in s]), 1)

    def test_release_has_nothing_to_do_with_an_iso(self):
        # The project neither downloads nor publishes an ISO (AGENTS.md rule 1, item f): each user builds it.
        text, _ = self.release_steps()
        for forbidden in (".iso", "build-iso", "test-iso-boot", "ISO_FULL_INSTALL_TESTED", "docker", "podman",
                          "qemu", "upload-artifact", "fedoraproject", "vars.", "curl", "wget", "workflow_dispatch"):
            self.assertNotIn(forbidden, text.lower() if forbidden.islower() else text, forbidden)
        self.assertNotRegex(text, r"(?i)\biso\b")
        for name in ("scripts/test-iso-boot.sh", "tests/unit/test_iso_boot.py", "config/iso/base.env"):
            self.assertFalse((ROOT / name).exists(), name)

    def test_release_only_the_last_step_has_the_token(self):
        _, steps = self.release_steps()
        for step in steps[:-1]:
            self.assertNotIn("GH_TOKEN", step)
            self.assertNotIn("github.token", step)
            self.assertNotIn("secrets.", step)
        self.assertIn("GH_TOKEN: ${{ github.token }}", steps[-1])
        self.assertIn("gh release create", steps[-1])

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

    def test_shellcheck_covers_every_versioned_shell_script(self):
        """Un script de shell versionado fuera de la lista del trabajo `shellcheck` hace fallar la prueba."""
        block = jobs((WORKFLOWS / "security.yml").read_text(encoding="utf-8"))["shellcheck"]
        declared = re.search(r"^\s+files=\((.*)\)\s*$", block, re.MULTILINE)
        self.assertIsNotNone(declared, "lista files=(...) del trabajo shellcheck no encontrada")
        patterns = declared.group(1).split()
        self.assertTrue(patterns)
        self.assertIn('shellcheck "${files[@]}"', block)
        tracked = list(tracked_files())  # generador: se recorre varias veces
        symlinks = {name for name in tracked if (ROOT / name).is_symlink()}
        covered = set()
        for pattern in patterns:
            matches = glob_matches(pattern, tracked)
            self.assertTrue(matches, f"el patrón {pattern} de shellcheck no coincide con ningún archivo versionado")
            covered |= matches - symlinks  # los enlaces simbólicos quedan fuera en ambos lados
        scripts = set()
        for name in tracked:
            path = ROOT / name
            if name in symlinks or not path.is_file():
                continue
            if path.suffix in SHELL_SUFFIXES:
                scripts.add(name)
                continue
            with path.open("rb") as handle:
                first = handle.read(256).split(b"\n", 1)[0]
            if is_shell_shebang(first):
                scripts.add(name)
        self.assertTrue(scripts)
        self.assertEqual(sorted(scripts - covered), [], "scripts de shell sin revisar en el trabajo shellcheck")
        self.assertEqual(sorted(covered - scripts), [], "archivos revisados que no son scripts de shell versionados")

    def test_shell_shebangs_are_recognised_and_other_interpreters_are_not(self):
        shells = [
            b"#!/bin/sh", b"#!/bin/bash -e", b"#! /usr/bin/dash", b"#!/bin/ash", b"#!/bin/ksh", b"#!/bin/mksh",
            b"#!/usr/bin/zsh -f", b"#!bash", b"#!/bin/bash\r",
            b"#!/usr/bin/env bash", b"#!/usr/bin/env sh", b"#!/usr/bin/env mksh", b"#!/usr/bin/env ash",
            b"#!/usr/bin/env -S bash -e", b"#!/usr/bin/env -i bash", b"#!/usr/bin/env -u VAR bash",
            b"#!/usr/bin/env -iu VAR bash", b"#!/usr/bin/env --unset=VAR bash", b"#!/usr/bin/env -C /tmp bash",
            b"#!/usr/bin/env VAR=x bash", b"#!/usr/bin/env -i VAR=x OTHER=y bash", b"#!/bin/env -u VAR VAR=x zsh",
            # -S con la cadena pegada, separada o agrupada con opciones sin valor; el resto son más palabras.
            b"#!/usr/bin/env -Sbash -e", b"#!/usr/bin/env -S bash", b"#!/usr/bin/env --split-string=bash",
            b"#!/usr/bin/env --split-string=bash -e", b"#!/usr/bin/env --split-string bash -e",
            b"#!/usr/bin/env --split=bash", b"#!/usr/bin/env -iSbash", b"#!/usr/bin/env -vS bash",
            b"#!/usr/bin/env -i0vS bash -e", b"#!/usr/bin/env -S-i bash", b"#!/usr/bin/env -S VAR=x bash",
            # Opciones con valor, pegado o separado, cortas y largas (también abreviadas).
            b"#!/usr/bin/env -uVAR bash", b"#!/usr/bin/env -C/tmp bash", b"#!/usr/bin/env -C=/tmp bash",
            b"#!/usr/bin/env --unset VAR bash", b"#!/usr/bin/env --chdir=/tmp bash",
            b"#!/usr/bin/env --chdir /tmp bash", b"#!/usr/bin/env --uns=VAR bash",
            b"#!/usr/bin/env --unset VAR -i bash", b"#!/usr/bin/env -a name bash", b"#!/usr/bin/env -aname bash",
            b"#!/usr/bin/env --argv0=name bash", b"#!/usr/bin/env --argv0 name bash",
            b"#!/usr/bin/env -iC /tmp bash", b"#!/usr/bin/env -vu VAR bash",
            # Opciones sin valor y con valor opcional (solo con `=`: sin él, la palabra siguiente es el comando).
            b"#!/usr/bin/env -0 bash", b"#!/usr/bin/env -v bash", b"#!/usr/bin/env -i0v bash",
            b"#!/usr/bin/env --ignore-environment bash", b"#!/usr/bin/env --null bash",
            b"#!/usr/bin/env --debug bash", b"#!/usr/bin/env --list-signal-handling bash",
            b"#!/usr/bin/env --block-signal bash", b"#!/usr/bin/env --block-signal=INT bash",
            b"#!/usr/bin/env --default-signal=PIPE bash", b"#!/usr/bin/env --ignore-signal bash",
            b"#!/usr/bin/env --ignore-signal=INT bash",
            # `--` termina las opciones y `-` equivale a -i; después van las asignaciones y el comando.
            b"#!/usr/bin/env -- bash", b"#!/usr/bin/env - bash", b"#!/usr/bin/env -i - VAR=x bash",
            b"#!/usr/bin/env -- VAR=x bash", b"#!/usr/bin/env -i -- - VAR=x bash", b"#!/usr/bin/env VAR= bash",
        ]
        for line in shells:
            self.assertTrue(is_shell_shebang(line), line)
        others = [
            b"", b"#!", b"# bash", b"bash", b"#!/usr/bin/python3", b"#!/usr/bin/env python3",
            b"#!/usr/bin/env -S python3 -u", b"#!/usr/bin/env -i python3", b"#!/usr/bin/env VAR=x python3",
            b"#!/usr/bin/env -u bash python3", b"#!/usr/bin/env", b"#!/usr/bin/env -i VAR=x",
            b"#!/usr/bin/perl", b"#!/usr/bin/awk -f", b"#!/usr/bin/fish", b"#!/usr/bin/shellcheck",
            b"#!/usr/bin/env bashful", b"#!/usr/bin/qml",
            b"#!/usr/bin/env -S", b"#!/usr/bin/env -u", b"#!/usr/bin/env --", b"#!/usr/bin/env -",
            # El valor de -S, -u, -C y -a nunca es el intérprete, y la cadena de -S se analiza palabra a palabra.
            b"#!/usr/bin/env -Spython3 bash", b"#!/usr/bin/env -Spython3 -e", b"#!/usr/bin/env -S python3 bash",
            b"#!/usr/bin/env --split-string=python3 bash", b"#!/usr/bin/env --split-string python3 bash",
            b"#!/usr/bin/env --split=python3 bash", b"#!/usr/bin/env -iSpython3 bash",
            b"#!/usr/bin/env -vS python3 bash", b"#!/usr/bin/env -i0vS python3 -S bash",
            b"#!/usr/bin/env -S-i python3", b"#!/usr/bin/env -ubash python3", b"#!/usr/bin/env -Cbash python3",
            b"#!/usr/bin/env -abash python3", b"#!/usr/bin/env -C bash python3", b"#!/usr/bin/env -a bash python3",
            b"#!/usr/bin/env -iu bash python3", b"#!/usr/bin/env --unset bash python3",
            b"#!/usr/bin/env --unset=bash python3", b"#!/usr/bin/env --uns bash python3",
            b"#!/usr/bin/env --chdir bash python3", b"#!/usr/bin/env --chdir=bash python3",
            b"#!/usr/bin/env --argv0 bash python3", b"#!/usr/bin/env --argv0=bash python3",
            b"#!/usr/bin/env --unset bash", b"#!/usr/bin/env --block-signal python3 bash",
            b"#!/usr/bin/env --default-signal=INT python3 bash", b"#!/usr/bin/env --ignore-signal python3 bash",
            # Tras `--`, `-` o las asignaciones ya no hay opciones: lo que sigue es el comando.
            b"#!/usr/bin/env -- python3 bash", b"#!/usr/bin/env - python3 bash", b"#!/usr/bin/env -- -i bash",
            b"#!/usr/bin/env VAR=x -i bash", b"#!/usr/bin/env -i VAR=x -S bash",
            b"#!/usr/bin/env VAR=x python3 bash",
        ]
        for line in others:
            self.assertFalse(is_shell_shebang(line), line)

    def test_glob_matches_only_tracked_files_like_bash_without_dotglob(self):
        tracked = {"scripts/a.sh", "scripts/.hidden.sh", "scripts/sub/b.sh", ".github/x.sh", "tests/smoke/c.sh", "a.sh"}
        # Solo cuenta lo versionado: lo que no está en la lista (sin versionar o ignorado) no coincide.
        self.assertEqual(glob_matches("scripts/*.sh", tracked), {"scripts/a.sh"})
        self.assertEqual(glob_matches("scripts/untracked.sh", tracked), set())
        self.assertEqual(glob_matches("scripts/a.sh", tracked), {"scripts/a.sh"})
        # `*` no cubre archivos ni directorios ocultos, como bash sin dotglob; un punto literal sí.
        self.assertEqual(glob_matches("scripts/*", tracked), {"scripts/a.sh"})
        self.assertEqual(glob_matches("*/x.sh", tracked), set())
        self.assertEqual(glob_matches("scripts/.hidden.sh", tracked), {"scripts/.hidden.sh"})
        self.assertEqual(glob_matches(".github/*.sh", tracked), {".github/x.sh"})
        # `*` no cruza directorios.
        self.assertEqual(glob_matches("*.sh", tracked), {"a.sh"})
        self.assertEqual(glob_matches("scripts/*/b.sh", tracked), {"scripts/sub/b.sh"})

    def test_fast_jobs_run_on_patch_pull_requests(self):
        for name, jobs_ in FAST.items():
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            self.assertNotIn("labels.*.name", text, name)
            for job in jobs_:
                self.assertEqual(job_level_ifs(jobs(text)[job]), [], f"{name}:{job}")

    def test_push_to_main_runs_everything(self):
        for name in list(FAST) + list(SLOW):
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            push = re.search(r"^  push:\n((?:    .*\n)*)", text, re.MULTILINE)
            self.assertIsNotNone(push, name)
            self.assertIn("branches: [main]", push.group(1), name)


if __name__ == "__main__":
    unittest.main()
