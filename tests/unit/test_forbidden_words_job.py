"""El control forbidden-words exceptúa archivos por coincidencia, no archivos enteros."""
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
        return subprocess.run(["/usr/bin/bash", "-c", job_script()], cwd=tmp, capture_output=True,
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
        result = subprocess.run(["/usr/bin/bash", "-c", job_script()], cwd=ROOT, capture_output=True,
                                text=True, timeout=120, check=False)
        self.assertEqual(0, result.returncode, result.stderr)


if __name__ == "__main__":
    unittest.main()
