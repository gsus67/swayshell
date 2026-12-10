import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[2]


class ThemeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node requerido para evaluar el color del panel")
    def test_panel_background_is_opaque_by_default_and_configurable(self):
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        expression = re.search(r"property color panelBackground:\s*(Qt\.rgba\([^)]*\))", theme)
        self.assertIsNotNone(expression)
        palette = json.loads((ROOT / "themes/catppuccin-mocha.json").read_text(encoding="utf-8"))
        # QML colors encode alpha first: #AARRGGBB.
        base = dict(zip(("a", "r", "g", "b"),
                        (int(palette["base"][i:i + 2], 16) / 255 for i in (1, 3, 5, 7))))
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local expression evaluator
            [shutil.which("node"), "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const {expression, base} = JSON.parse(fs.readFileSync(0, 'utf8'));
                const Qt = {rgba: (r, g, b, a) => ({r, g, b, a})};
                console.log(JSON.stringify([0, 0.5, 1].map(panelOpacity =>
                    vm.runInNewContext(expression, {Qt, base, panelOpacity}))));
            """],
            input=json.dumps({"expression": expression[1], "base": base}),
            text=True, capture_output=True, check=True,
        )
        for opacity, actual in zip((0, 0.5, 1), json.loads(result.stdout)):
            with self.subTest(opacity=opacity):
                self.assertEqual([actual[key] for key in ("r", "g", "b")],
                                 [base[key] for key in ("r", "g", "b")])
                self.assertAlmostEqual(actual["a"], opacity)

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
