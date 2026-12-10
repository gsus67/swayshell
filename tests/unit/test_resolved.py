import json
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node requerido para ejercitar el validador usado por QML")
class ResolvedTests(unittest.TestCase):
    def sanitize(self, value):
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local validation script
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const context = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
                const value = JSON.parse(fs.readFileSync(0, 'utf8'));
                console.log(JSON.stringify(context.sanitize(value)));
            """, str(ROOT / "shell/core/Resolved.js")],
            input=json.dumps(value), text=True, capture_output=True, check=True,
        )
        return json.loads(result.stdout)

    def candidate(self):
        return {"version": 1, "revision": "new", "theme": {},
                "bar": {"position": "top", "height": 34, "margin": 8, "style": "islands"},
                "layout": {"left": [["clock"]], "center": [], "right": []},
                "modules": {"clock": {"id": "clock", "name": "Reloj", "settings": {},
                                      "widget": "file:///clock/Widget.qml", "panel": ""}}}

    def test_valid_runtime_survives(self):
        value = self.candidate()
        self.assertEqual(self.sanitize(value), value)

    def test_bar_styles_survive_sanitization(self):
        for style in ("islands", "flat"):
            value = self.candidate()
            value["bar"]["style"] = style
            self.assertEqual(self.sanitize(value)["bar"]["style"], style)

    def test_legacy_bar_defaults_to_islands(self):
        value = self.candidate()
        del value["bar"]["style"]
        self.assertEqual(self.sanitize(value)["bar"]["style"], "islands")

    def test_invalid_bar_style_rejects_runtime(self):
        for style in ("unknown", "Flat", "", None, True, 1, [], {}):
            value = self.candidate()
            value["bar"]["style"] = style
            with self.subTest(style=style):
                self.assertIsNone(self.sanitize(value))

    def test_bad_layout_sections_and_missing_ids_are_discarded(self):
        value = self.candidate()
        value["layout"] = {"left": {}, "center": [None, "clock", ["absent", "clock", "clock"]],
                           "right": [["clock"], [], ["toString"], ["__proto__"]]}
        actual = self.sanitize(value)
        self.assertEqual(actual["layout"], {"left": [], "center": [["clock"]], "right": []})

    def test_remote_widgets_are_discarded_and_remote_panels_are_removed(self):
        value = self.candidate()
        value["modules"]["clock"]["panel"] = "https://example.invalid/Panel.qml"
        self.assertEqual(self.sanitize(value)["modules"]["clock"]["panel"], "")
        for widget in ("https://example.invalid/Widget.qml", None, {}, "file://remote/Widget.qml"):
            value["modules"]["clock"]["widget"] = widget
            self.assertEqual(self.sanitize(value)["modules"], {})
            self.assertEqual(self.sanitize(value)["layout"]["left"], [])

    def test_invalid_state_or_bar_is_rejected(self):
        for value in (None, [], {}, {"version": 1}):
            self.assertIsNone(self.sanitize(value))
        for bar in ([], "top", {"position": "left"},
                    {"position": "top", "height": "34", "margin": 8}):
            value = self.candidate()
            value["bar"] = bar
            self.assertIsNone(self.sanitize(value))

    def test_malformed_modules_are_discarded(self):
        for entry in (None, [], {}, {"id": "other", "widget": "file:///Widget.qml"}):
            value = self.candidate()
            value["modules"]["clock"] = entry
            self.assertEqual(self.sanitize(value)["modules"], {})
