"""Quickshell's QML JS engine rejects object spread/rest ({...x}); array and call spread are fine."""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile
SHELL = Path(__file__).resolve().parents[2] / "shell"
TOKEN = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|`(?:\\.|[^`\\])*`|\.\.\.|[\[\](){}]', re.S)
PAIRS = {"]": "[", ")": "(", "}": "{"}


def object_spreads(text: str) -> list[int]:
    stack, found = [], []
    for match in TOKEN.finditer(text):
        piece = match.group()
        if piece in ("[", "(", "{"):
            stack.append(piece)
        elif piece in PAIRS:
            if stack:
                stack.pop()
        elif piece == "..." and stack and stack[-1] == "{":
            found.append(text.count("\n", 0, match.start()) + 1)
    return found


class ObjectSpreadTest(unittest.TestCase):
    def test_scanner_detects_object_spread_only(self):
        self.assertEqual(object_spreads("const a = {...b};"), [1])
        self.assertEqual(object_spreads("f(...a); [...b]; '{...x}'; // {...y}"), [])

    def test_shell_sources_have_no_object_spread(self):
        offenders = [
            f"{path.relative_to(SHELL.parent)}:{line}"
            for path in sorted(SHELL.rglob("*"))
            if path.suffix in {".qml", ".js"}
            for line in object_spreads(path.read_text(encoding="utf-8"))
        ]
        self.assertEqual(offenders, [])
