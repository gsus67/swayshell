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
                self.assertIn(f"./docs/MODULOS.md: {extra}", result.stderr)
                self.assertNotIn(f"./docs/MODULOS.md: {FONT}\n", result.stderr)

    def test_match_allowed_for_another_file_fails(self):
        result = run_check({"docs/MODULOS.md": f"https://antigravity.{WORD_A}/cli/install.sh\n"})
        self.assertEqual(1, result.returncode, result.stderr)

    def test_watched_word_in_unlisted_file_fails(self):
        result = run_check({"README.md": f"{FONT}\n"})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn(f"./README.md: {FONT}", result.stderr)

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
                self.assertIn(f"./docs/MODULOS.md: {extra}", result.stderr)

    def test_workflow_itself_is_not_exempt(self):
        for content in (f"echo {WORD_A}\n", f"echo {WORD_B}\n", f"echo {FONT}\n"):
            with self.subTest(content=content):
                result = run_check({".github/workflows/security.yml": content})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn("./.github/workflows/security.yml: ", result.stderr)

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
                self.assertIn(f"./shell/core/SpeedModel.js: {speed}{tail}", result.stderr)

    def test_trailing_colon_is_kept_in_the_token(self):
        result = run_check({"docs/MODULOS.md": f"sudo dnf install {FONT}\n{FONT}:\n"})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn(f"./docs/MODULOS.md: {FONT}:", result.stderr)

    def test_bare_word_does_not_inherit_a_listed_value(self):
        key = f'"network.dns_{WORD_A}": "{WORD_A.capitalize()}"'
        ok = run_check({"i18n/en.json": f"{{\n  {key},\n  \"x\": \"y\"\n}}\n"})
        self.assertEqual(0, ok.returncode, ok.stderr)
        for line in (f'"x": "{WORD_A.capitalize()} Drive"', f'"x": "{WORD_A.capitalize()}"',
                     f'"x": "Powered by {WORD_B.capitalize()}"'):
            with self.subTest(line=line):
                result = run_check({"i18n/en.json": f"{{\n  {key},\n  {line}\n}}\n"})
                self.assertEqual(1, result.returncode, result.stderr)


if __name__ == "__main__":
    unittest.main()
