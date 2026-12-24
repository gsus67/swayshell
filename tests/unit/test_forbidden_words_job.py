"""El control forbidden-words exceptúa archivos por coincidencia, no archivos enteros."""
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.test_ci_workflows import jobs

# Las palabras vigiladas se construyen por partes para que este archivo no las contenga.
WORD_A = "goo" + "gle"
WORD_B = "cloud" + "flare"
OTHER_SYSTEM = "o" + "marchy"
FONT = f"{WORD_A}-noto-color-emoji-fonts"


def job_script() -> str:
    """Devuelve el script del paso «Check forbidden terms» tal como lo ejecuta el CI."""
    text = (ROOT / ".github" / "workflows" / "security.yml").read_text(encoding="utf-8")
    block = jobs(text)["forbidden-words"]
    run = block.split("        run: |\n", 1)[1]
    return textwrap.dedent(run)


def run_check(files: dict[str, str]) -> subprocess.CompletedProcess:
    """Ejecuta el control sobre un árbol temporal con esos archivos."""
    with tempfile.TemporaryDirectory(prefix="sws-forbidden-") as tmp:
        for name, content in files.items():
            path = Path(tmp) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return subprocess.run(  # noqa: S603 - fixed bash, script read from the repo workflow
            ["/usr/bin/bash", "-c", job_script()], cwd=tmp, capture_output=True,
            text=True, timeout=60, check=False)


class ForbiddenWordsJobTest(unittest.TestCase):
    def test_listed_match_in_listed_file_passes(self):
        result = run_check({"docs/MODULOS.md": f"sudo dnf install {FONT}\n"})
        self.assertEqual(0, result.returncode, result.stderr)

    def test_new_watched_word_in_listed_file_fails(self):
        for extra in (f"{WORD_A}-analytics", WORD_B, f"https://{WORD_A}.com/x", f"{FONT}x"):
            with self.subTest(extra=extra):
                result = run_check({"docs/MODULOS.md": f"sudo dnf install {FONT}\n{extra}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./docs/MODULOS.md:2: {extra}", result.stderr)
                self.assertNotIn(f"./docs/MODULOS.md:1: {FONT}\n", result.stderr)

    def test_match_allowed_for_another_file_fails(self):
        result = run_check({"docs/MODULOS.md": f"https://antigravity.{WORD_A}/cli/install.sh\n"})
        self.assertEqual(1, result.returncode, result.stderr)

    def test_watched_word_in_unlisted_file_fails(self):
        result = run_check({"README.md": f"{FONT}\n"})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn(f"./README.md:1: {FONT}", result.stderr)

    def test_the_repository_passes_its_own_check(self):
        listed = subprocess.run(  # noqa: S603 - fixed git, no user input
            ["/usr/bin/git", "ls-files", "-z"], cwd=ROOT, capture_output=True,
            text=True, timeout=60, check=True).stdout.split("\0")
        with tempfile.TemporaryDirectory(prefix="sws-forbidden-") as tmp:
            for name in filter(None, listed):
                source = ROOT / name
                if not source.is_file():
                    continue
                target = Path(tmp) / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target, follow_symlinks=False)
            result = subprocess.run(  # noqa: S603 - fixed bash, script read from the repo workflow
                ["/usr/bin/bash", "-c", job_script()], cwd=tmp, capture_output=True,
                text=True, timeout=120, check=False)
        self.assertEqual(0, result.returncode, result.stderr)

    def test_different_case_in_listed_file_fails(self):
        for extra in (FONT.upper(), FONT.capitalize(), f"{WORD_A.capitalize()}-noto-color-emoji-fonts"):
            with self.subTest(extra=extra):
                result = run_check({"docs/MODULOS.md": f"sudo dnf install {FONT}\n{extra}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./docs/MODULOS.md:2: {extra}", result.stderr)

    def test_workflow_itself_is_not_exempt(self):
        for content in (f"echo {WORD_A}\n", f"echo {WORD_B}\n", f"echo {FONT}\n"):
            with self.subTest(content=content):
                result = run_check({".github/workflows/security.yml": content})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn("./.github/workflows/security.yml:1: ", result.stderr)

    def test_other_system_name_in_workflow_fails(self):
        for word in (OTHER_SYSTEM, OTHER_SYSTEM.capitalize(), OTHER_SYSTEM.upper()):
            with self.subTest(word=word):
                result = run_check({".github/workflows/security.yml": f"# x\necho {word}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./.github/workflows/security.yml:2:echo {word}", result.stderr)

    def test_error_names_file_line_and_token(self):
        result = run_check({"docs/MODULOS.md": f"uno\ndos\nsudo dnf install {FONT}\n{WORD_B}: x\n"})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn(f"./docs/MODULOS.md:4: {WORD_B}:\n", result.stderr)
        self.assertNotIn("./docs/MODULOS.md:3:", result.stderr)

    def test_backslash_belongs_to_the_token(self):
        # Texto tal como aparece en tests/unit/test_speed_test.py: barras invertidas literales.
        body = f"https://speed\\.{WORD_B}\\.com/__down\\?bytes=\\d+"
        line = f're.fullmatch(r"{body}", url)\n'
        ok = run_check({"tests/unit/test_speed_test.py": line})
        self.assertEqual(0, ok.returncode, ok.stderr)
        bad = run_check({"tests/unit/test_speed_test.py": f'{line}r = "{body}x"\n'})
        self.assertEqual(1, bad.returncode, bad.stderr)
        self.assertIn(f'./tests/unit/test_speed_test.py:2: "{body}x"', bad.stderr)

    def test_bracketed_words_in_workflow_do_not_trigger(self):
        text = (ROOT / ".github" / "workflows" / "security.yml").read_text(encoding="utf-8")
        result = run_check({".github/workflows/security.yml": text})
        self.assertEqual(0, result.returncode, result.stderr)

    def test_token_is_not_cut_by_url_characters(self):
        speed = f"https://speed.{WORD_B}.com"
        for tail in ("%2F@otro.host", "?x=1", "#frag", "=y", "+z", "~u", "/__up?bytes=1", "&a=b"):
            with self.subTest(tail=tail):
                result = run_check({"shell/core/SpeedModel.js": f'var BASE_URL = "{speed}";\n'
                                    f"var X = {speed}{tail}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./shell/core/SpeedModel.js:2: {speed}{tail}", result.stderr)

    def test_any_punctuation_glued_to_an_allowed_url_fails(self):
        # El token es la secuencia maxima sin espacios: ni ; , ' ( ) [ ] ni nada pegado a una
        # direccion permitida la corta para dejar pasar lo que sigue.
        cases = {
            "shell/icons/CREDITS": (f"https://antigravity.{WORD_A}/", "  antigravity.svg -> {}\n"),
            "docs/STARTMENU.md": (f"https://antigravity.{WORD_A}/cli/install.sh", "`{}`,\n"),
            "shell/modules/startmenu/maintenance.py": (
                f"https://antigravity.{WORD_A}/", '    "antigravity": "{}",\n'),
        }
        for name, (url, template) in cases.items():
            ok = run_check({name: template.format(url)})
            self.assertEqual(0, ok.returncode, f"{name}: {ok.stderr}")
            for char in ";,'()[]":
                for token in (f"{url}{char}", f"{char}{url}", f"{url}{char}v=2",
                              f"{url}{char}https://otro.host/"):
                    with self.subTest(name=name, token=token):
                        result = run_check({name: template.format(url) + f"x {token}\n"})
                        self.assertEqual(1, result.returncode, result.stderr)
                        self.assertIn(f"./{name}:2: {token}\n", result.stderr)
                        self.assertNotIn(f"./{name}:1:", result.stderr)

    def test_punctuation_changes_which_token_is_allowed(self):
        # Cada excepcion es el token exacto con su puntuacion: sin la coma o con otra, falla.
        for name, text in (("docs/STARTMENU.md", f"`https://antigravity.{WORD_A}/cli/install.sh`"),
                           ("shell/core/SwayKeys.js", f'"{WORD_A}-chrome-stable"'),
                           ("tests/unit/test_install.py", f'"{WORD_A}-chrome"')):
            with self.subTest(name=name):
                result = run_check({name: f"{text}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./{name}:1: {text}\n", result.stderr)

    def test_trailing_colon_is_kept_in_the_token(self):
        result = run_check({"docs/MODULOS.md": f"sudo dnf install {FONT}\n{FONT}:\n"})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn(f"./docs/MODULOS.md:2: {FONT}:", result.stderr)

    def test_bare_word_does_not_inherit_a_listed_value(self):
        key = f'"network.dns_{WORD_A}": "{WORD_A.capitalize()}"'
        ok = run_check({"i18n/en.json": f"{{\n  {key},\n  \"x\": \"y\"\n}}\n"})
        self.assertEqual(0, ok.returncode, ok.stderr)
        for line in (f'"x": "{WORD_A.capitalize()} Drive"', f'"x": "{WORD_A.capitalize()}"',
                     f'"x": "Powered by {WORD_B.capitalize()}"'):
            with self.subTest(line=line):
                result = run_check({"i18n/en.json": f"{{\n  {key},\n  {line}\n}}\n"})
                self.assertEqual(1, result.returncode, result.stderr)

    def test_license_only_allows_the_exact_no_endorsement_clause(self):
        name = "shell/icons/licenses/BSD-3-Clause-chromium.txt"
        clause = f"//    * Neither the name of {WORD_A.capitalize()} LLC nor the names of its"
        ok = run_check({name: f"// uno\n{clause}\n// dos\n"})
        self.assertEqual(0, ok.returncode, ok.stderr)
        for other in (f"// Copyright {WORD_A.capitalize()} LLC", f"// {WORD_A.capitalize()}",
                      f"{clause} x", f"// {clause}", f"// otra frase con {WORD_A.capitalize()} dentro"):
            with self.subTest(other=other):
                result = run_check({name: f"{clause}\n{other}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./{name}:2: ", result.stderr)
                self.assertNotIn(f"./{name}:1:", result.stderr)


if __name__ == "__main__":
    unittest.main()
