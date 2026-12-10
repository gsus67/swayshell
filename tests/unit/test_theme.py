from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]


class ThemeTests(unittest.TestCase):
    def test_all_shell_theme_members_exist(self):
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        declared = set(re.findall(r"\bproperty\s+\w+\s+(\w+)\s*:", theme))
        declared.update(re.findall(r"\bfunction\s+(\w+)\s*\(", theme))
        for path in sorted((ROOT / "shell").rglob("*")):
            if path.suffix not in {".qml", ".js"}:
                continue
            used = set(re.findall(r"\bTheme\.(\w+)", path.read_text(encoding="utf-8")))
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertEqual(used - declared, set(), "Undefined Theme members")
