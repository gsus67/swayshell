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
                "bar": {"position": "top", "height": 34, "margin": 8, "style": "islands",
                        "opacity": 1, "panelOpacity": 1, "color": "", "iconSet": "unicode"},
                "layout": {"left": [["clock"]], "center": [], "right": []},
                "modules": {"clock": {"id": "clock", "name": "Reloj", "settings": {},
                                      "widget": "file:///clock/Widget.qml", "panel": ""}}}

    def test_valid_runtime_survives(self):
        value = self.candidate()
        self.assertEqual(self.sanitize(value), value)

    def test_icon_set_defaults_validates_and_survives(self):
        value = self.candidate()
        del value["bar"]["iconSet"]
        self.assertEqual(self.sanitize(value)["bar"]["iconSet"], "unicode")
        for icon_set in ("unicode", "nerd"):
            value["bar"]["iconSet"] = icon_set
            self.assertEqual(self.sanitize(value)["bar"]["iconSet"], icon_set)
        for invalid in ("", "Nerd", None, True, 1, [], {}):
            value["bar"]["iconSet"] = invalid
            with self.subTest(invalid=invalid):
                self.assertIsNone(self.sanitize(value))

    def test_bar_styles_survive_sanitization(self):
        for style in ("islands", "flat"):
            value = self.candidate()
            value["bar"]["style"] = style
            self.assertEqual(self.sanitize(value)["bar"]["style"], style)

    def test_legacy_background_defaults_in_both_styles(self):
        for style in ("islands", "flat"):
            value = self.candidate()
            value["bar"]["style"] = style
            for key in ("opacity", "panelOpacity", "color"):
                del value["bar"][key]
            bar = self.sanitize(value)["bar"]
            self.assertEqual((bar["opacity"], bar["panelOpacity"], bar["color"]), (1, 1, ""))

    def test_background_values_survive_including_zero(self):
        for style in ("islands", "flat"):
            for opacity in (0, 0.4, 1):
                for color in ("#123456", "#aBcDeF80"):
                    value = self.candidate()
                    value["bar"].update(style=style, opacity=opacity,
                                        panelOpacity=1 - opacity, color=color)
                    self.assertEqual(self.sanitize(value), value)

    def test_invalid_background_values_fall_back_without_losing_modules(self):
        for key in ("opacity", "panelOpacity", "color"):
            invalid = (None, True, False, [], {}, "0.5", -0.1, 1.1)
            if key == "color":
                invalid += ("red", "#abc", "#1234567", "#123456\n", "#123456\r", "#gggggg")
            for bad in invalid:
                value = self.candidate()
                value["bar"][key] = bad
                actual = self.sanitize(value)
                with self.subTest(key=key, bad=bad):
                    self.assertEqual(actual["bar"][key], "" if key == "color" else 1)
                    self.assertEqual(actual["modules"], value["modules"])

    def test_non_finite_opacities_fall_back(self):
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local validation script
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const context = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
                const candidate = JSON.parse(fs.readFileSync(0, 'utf8'));
                const results = [];
                for (const key of ['opacity', 'panelOpacity']) {
                    for (const bad of [NaN, Infinity, -Infinity]) {
                        candidate.bar[key] = bad;
                        results.push(context.sanitize(candidate).bar[key]);
                    }
                }
                console.log(JSON.stringify(results));
            """, str(ROOT / "shell/core/Resolved.js")],
            input=json.dumps(self.candidate()), text=True, capture_output=True, check=True,
        )
        self.assertEqual(json.loads(result.stdout), [1] * 6)

    def test_inherited_background_options_use_defaults(self):
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local validation script
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const context = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
                const candidate = JSON.parse(fs.readFileSync(0, 'utf8'));
                for (const key of ['style', 'opacity', 'panelOpacity'])
                    delete candidate.bar[key];
                Object.setPrototypeOf(candidate.bar,
                    {style: 'flat', opacity: 0.25, panelOpacity: 0.5});
                console.log(JSON.stringify(context.sanitize(candidate).bar));
            """, str(ROOT / "shell/core/Resolved.js")],
            input=json.dumps(self.candidate()), text=True, capture_output=True, check=True,
        )
        bar = json.loads(result.stdout)
        self.assertEqual((bar["style"], bar["opacity"], bar["panelOpacity"]), ("islands", 1, 1))

    def test_color_regex_rejects_line_terminators(self):
        for color in ("#123456", "#12345680"):
            for ending in ("\n", "\r", "\r\n", "\u2028", "\u2029"):
                with self.subTest(color=color, ending=repr(ending)):
                    value = self.candidate()
                    value["bar"]["color"] = color + ending
                    self.assertEqual(self.sanitize(value)["bar"]["color"], "")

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
