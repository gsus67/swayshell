"""Every Quickshell root turns off the hot reload of its files (issue #521).

An update ends in `swayshellctl restart`; a reload while the files are half written would load a mixed tree and
show Quickshell's own English "Config reloaded" popup."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.qml_source import bare, block_end

SHELL = ROOT / "shell"
OPTION = re.compile(r"^[ \t]*settings\.watchFiles[ \t]*:[ \t]*false[ \t]*;?[ \t]*$", re.MULTILINE)
<<<<<<< HEAD
# Roots the repository ships: the bar, the Polkit agent, the installer window and the window of a long task.
EXPECTED = {"shell/shell.qml", "shell/polkit.qml", "shell/installer/installer.qml", "shell/task.qml"}
=======
# Roots the repository ships: the bar, the Polkit agent, the installer window and the module authorization.
EXPECTED = {"shell/shell.qml", "shell/polkit.qml", "shell/installer/installer.qml", "shell/trust.qml"}
>>>>>>> origin/main


def roots_without_option(source: str) -> int:
    """How many ShellRoot of the source lack `settings.watchFiles: false` directly in their own body."""
    text = bare(source)
    missing = 0
    for match in re.finditer(r"\bShellRoot\s*\{", text):
        start = match.end() - 1
        body = text[start + 1:block_end(text, start)]
        own, depth = [], 0
        for char in body:
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
            elif depth == 0:
                own.append(char)
        if not OPTION.search("".join(own)):
            missing += 1
    return missing


class ShellWatchFilesTest(unittest.TestCase):
    def test_every_shell_root_disables_watch_files(self):
        roots = {
            path.relative_to(ROOT).as_posix(): path
            for path in sorted(SHELL.rglob("*.qml"))
            if re.search(r"\bShellRoot\s*\{", bare(path.read_text(encoding="utf-8")))
        }
        self.assertEqual(set(roots), EXPECTED, "a ShellRoot appeared or disappeared: review this list")
        offenders = [name for name, path in roots.items()
                     if roots_without_option(path.read_text(encoding="utf-8"))]
        self.assertEqual(offenders, [], "ShellRoot without `settings.watchFiles: false`")

    def test_detector_rejects_missing_commented_or_nested_option(self):
        good = "ShellRoot {\n    id: root\n    settings.watchFiles: false\n}\n"
        self.assertEqual(roots_without_option(good), 0)
        self.assertEqual(roots_without_option("ShellRoot {\n    id: root\n}\n"), 1)
        self.assertEqual(roots_without_option("ShellRoot {\n    // settings.watchFiles: false\n}\n"), 1)
        self.assertEqual(roots_without_option("ShellRoot {\n    settings.watchFiles: true\n}\n"), 1)
        self.assertEqual(roots_without_option("ShellRoot {\n    Item {\n        settings.watchFiles: false\n    }\n}\n"), 1)
        self.assertEqual(roots_without_option(good + "ShellRoot {\n}\n"), 1)


if __name__ == "__main__":
    unittest.main()
