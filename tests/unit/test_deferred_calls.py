"""Deferred calls must die with the object that asked for them (issue #267).

Qt.callLater keeps a closure alive after its panel, row or window is destroyed, and it then fails with a
TypeError. A child Timer with interval 0 does the same work and is destroyed with its owner.
"""
import re
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHELL = ROOT / "shell"

# Objects that live as long as the shell process: nothing can be destroyed before the call runs.
PROCESS_LIFETIME = {
    "shell.qml": 3,
    "core/LockScreen.qml": 2,
    "core/PanelHost.qml": 1,
    "core/PackageWindow.qml": 1,
    "core/ExeSavesWindow.qml": 1,
    "modules/quicksettings/QuickSettings.qml": 1,
}


def code(path):
    """The file without its comments."""
    pattern = r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)|//[^\n]*|/\*[\s\S]*?\*/"""
    return re.sub(pattern, lambda match: match.group(1) or "", path.read_text(encoding="utf-8"))


def sources():
    return sorted([*SHELL.rglob("*.qml"), *SHELL.rglob("*.js")])


class DeferredCallTests(unittest.TestCase):
    def test_only_objects_that_live_as_long_as_the_shell_use_call_later(self):
        found = Counter()
        for path in sources():
            count = len(re.findall(r"\bcallLater\b", code(path)))
            if count:
                found[path.relative_to(SHELL).as_posix()] = count
        self.assertEqual(dict(found), PROCESS_LIFETIME,
                         "use a child Timer with interval 0: it dies with the object")

    def test_the_deferred_calls_of_the_shell_file_are_those_of_its_root_functions(self):
        # The count alone would let one move to a per-screen bar, which dies with its screen.
        shell = code(SHELL / "shell.qml")
        names = ("openTaskManager", "openStartPage", "openModule")
        self.assertEqual(len(names), PROCESS_LIFETIME["shell.qml"])
        for name in names:
            with self.subTest(function=name):
                body = re.search(rf"^    function {name}\([^)]*\) \{{$(.*?)^    \}}$", shell, re.M | re.S)
                self.assertIsNotNone(body)
                self.assertEqual(len(re.findall(r"\bcallLater\b", body.group(1))), 1)

    def test_an_image_grabbed_for_a_drag_checks_that_the_drag_still_exists(self):
        self.assertIn("drag?.dragging", code(SHELL / "core/BarDrag.qml"))


if __name__ == "__main__":
    unittest.main()
