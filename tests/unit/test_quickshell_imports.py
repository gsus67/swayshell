"""Keep Quickshell imports at the shell entry point and in core adapters."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

SHELL = ROOT / "shell"
IMPORT = re.compile(r"^[ \t]*\.?import[ \t]+Quickshell(?:\.[A-Za-z0-9_]+)*(?=[ \t;\r\n]|$)")
<<<<<<< HEAD
# Only the main shell, the standalone Polkit agent, the installer window and the window of a long task are
# entry points outside core.
ENTRY_POINTS = {SHELL / "shell.qml", SHELL / "polkit.qml", SHELL / "installer" / "installer.qml",
                SHELL / "task.qml"}
=======
# Only the main shell, the standalone Polkit agent, the installer and the module authorization windows are entry
# points outside core.
ENTRY_POINTS = {SHELL / "shell.qml", SHELL / "polkit.qml", SHELL / "installer" / "installer.qml", SHELL / "trust.qml"}
>>>>>>> origin/main


class QuickshellImportsTest(unittest.TestCase):
    def test_quickshell_imports_are_confined_to_core_and_shell(self):
        offenders = [
            f"{path.relative_to(SHELL.parent)}:{number}"
            for path in sorted(SHELL.rglob("*"))
            if path.suffix in {".qml", ".js", ".mjs"}
            and path not in ENTRY_POINTS
            and not path.is_relative_to(SHELL / "core")
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
            if IMPORT.match(line)
        ]
        self.assertEqual(offenders, [])
