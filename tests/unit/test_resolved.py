import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node requerido para ejercitar el validador usado por QML")
class ResolvedTests(unittest.TestCase):
    def sanitize(self, value, validator="sanitize", warnings=None):
        """The validator's result; the warning keys it raised are appended to `warnings` when given."""
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local validation script
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const context = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
                const value = JSON.parse(fs.readFileSync(0, 'utf8'));
                const accents = JSON.parse(fs.readFileSync(process.argv[3], 'utf8')).namedAccents;
                const warned = [];
                const result = context[process.argv[2]](value, key => warned.push(key), accents);
                console.log(JSON.stringify({result, warned}));
            """, str(ROOT / "shell/core/Resolved.js"), validator, str(ROOT / "themes/retro-terminal.json")],
            input=json.dumps(value), text=True, capture_output=True, check=True, timeout=60,
        )
        output = json.loads(result.stdout)
        if warnings is not None:
            warnings.extend(output["warned"])
        return output["result"]

    def candidate(self):
        return {"version": 1, "revision": "new", "theme": {}, "lang": "es",
                "panels": {"background": {"mode": "auto"}}, "font": "", "textScale": 100,
                "dock": {"enabled": False, "position": "bottom", "autohide": False},
                "bar": {"position": "top", "height": 26, "margin": 4, "look": "swayshell", "style": "islands",
                        "opacity": 1, "panelOpacity": 1, "color": "", "iconSet": "unicode", "iconFont": "",
                        "dragReorder": True, "panelMode": "dark", "accent": "auto", "taskbarGrouping": "combined",
                        "folderColor": "auto"},
                "layout": {"left": [["clock"]], "center-left": [], "center": [],
                           "center-right": [], "right": []},
                "modules": {"clock": {"id": "clock", "name": "Reloj", "settings": {},
                                      "external": False, "trusted": True,
                                      "widget": "file:///clock/Widget.qml", "panel": ""}}}

    def test_taskbar_grouping_survives_and_defaults(self):
        value = self.candidate()
        for mode in ("combined", "independent"):
            value["bar"]["taskbarGrouping"] = mode
            self.assertEqual(self.sanitize(value)["bar"]["taskbarGrouping"], mode)
            self.assertEqual(self.sanitize(value, "layoutState")["bar"]["taskbarGrouping"], mode)
        for invalid in (None, "invalid", True, []):
            value["bar"]["taskbarGrouping"] = invalid
            self.assertEqual(self.sanitize(value)["bar"]["taskbarGrouping"], "combined")
        del value["bar"]["taskbarGrouping"]
        self.assertEqual(self.sanitize(value)["bar"]["taskbarGrouping"], "combined")

    def test_valid_runtime_survives(self):
        value = self.candidate()
        self.assertEqual(self.sanitize(value), value)

    def test_dock_survives_and_defaults_without_discarding_the_runtime(self):
        value = self.candidate()
        value["dock"] = {"enabled": True, "position": "left", "autohide": True}
        self.assertEqual(self.sanitize(value), value)
        defaults = self.candidate()["dock"]
        for invalid in (None, [], "true", {"enabled": "true", "position": "center", "autohide": 1}):
            with self.subTest(dock=invalid):
                value["dock"] = invalid
                self.assertEqual(self.sanitize(value), self.candidate())
        del value["dock"]
        self.assertEqual(self.sanitize(value)["dock"], defaults)
        self.assertNotIn("dock", self.sanitize(value, "layoutState"))

    def test_legacy_module_defaults_to_non_external_and_untrusted(self):
        value = self.candidate()
        del value["modules"]["clock"]["external"], value["modules"]["clock"]["trusted"]
        expected = self.candidate()
        expected["modules"]["clock"]["trusted"] = False
        self.assertEqual(self.sanitize(value), expected)

    def test_module_trust_flags_survive_and_require_literal_true(self):
        for external in (False, True):
            for trusted in (False, True):
                with self.subTest(external=external, trusted=trusted):
                    value = self.candidate()
                    value["modules"]["clock"].update(external=external, trusted=trusted)
                    self.assertEqual(self.sanitize(value), value)
        for key in ("external", "trusted"):
            for invalid in (None, 0, 1, "true", "false", [], {}):
                with self.subTest(key=key, invalid=invalid):
                    value = self.candidate()
                    value["modules"]["clock"][key] = invalid
                    expected = self.candidate()
                    expected["modules"]["clock"][key] = False
                    self.assertEqual(self.sanitize(value), expected)

    def test_live_theme_and_background_are_validated(self):
        value = self.candidate()
        value["themeSource"] = "builtin"
        value["bar"].update(style="gotas", groups=[["clock"]])
        for mode in ("auto", "transparent", "glass", "solid"):
            value["bar"]["background"] = {"mode": mode, "color": "black"}
            self.assertEqual(self.sanitize(value), value)
        for background in ({"mode": "blur", "color": "auto"}, {"mode": "solid", "color": "#112233\n"},
                           {"mode": "glass", "color": "#112233ff"}, {"mode": "glass", "color": False}):
            value["bar"]["background"] = background
            self.assertIsNone(self.sanitize(value))
        value["bar"]["background"] = {"mode": "solid", "color": "auto"}
        value["bar"]["groups"] = [["clock"], ["clock"]]
        self.assertIsNone(self.sanitize(value))
        value["bar"]["groups"] = [["clock\n"]]
        self.assertIsNone(self.sanitize(value))

    def test_panel_background_and_interface_font_have_backward_compatible_defaults(self):
        value = self.candidate()
        del value["panels"], value["font"]
        self.assertEqual(self.sanitize(value), self.candidate())
        value.update(panels={"background": {"mode": "glass"}}, font="JetBrainsMono Nerd Font")
        self.assertEqual(self.sanitize(value), value)
        self.assertIsNone(self.sanitize({**value, "font": "<b>Bad</b>"}))
        self.assertIsNone(self.sanitize({**value, "panels": {"background": {"mode": "blur"}}}))

    def test_text_scale_survives_and_is_null_when_config_json_does_not_declare_it(self):
        value = self.candidate()
        for scale in (100, 115, 130, 150):
            warned = []
            self.assertEqual(self.sanitize({**value, "textScale": scale}, warnings=warned)["textScale"], scale)
            self.assertEqual(warned, [])
        for undeclared in ("null", "missing"):
            with self.subTest(textScale=undeclared):
                candidate = dict(value)
                del candidate["textScale"]
                if undeclared == "null":
                    candidate["textScale"] = None
                warned = []
                result = self.sanitize(candidate, warnings=warned)
                self.assertEqual(result, {**value, "textScale": None})
                self.assertEqual(warned, [])

    def scaled_bar_height(self, height, text_scale):
        """What the shell gives Theme.barHeight and the bar window: Resolved.scaledBarHeight()."""
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local validation script
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const context = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
                const [height, textScale] = JSON.parse(process.argv[2]);
                console.log(JSON.stringify(context.scaledBarHeight(height, textScale)));
            """, str(ROOT / "shell/core/Resolved.js"), json.dumps([height, text_scale])],
            text=True, capture_output=True, check=True, timeout=60,
        )
        return json.loads(result.stdout)

    def test_the_drawn_bar_grows_with_the_text_scale_up_to_ninety_six_and_is_unchanged_without_it(self):
        for height, scale, grown in ((26, 100, 26), (26, 115, 30), (26, 130, 34), (26, 150, 39),
                                     (40, 150, 60), (64, 150, 96), (96, 130, 96), (24, 115, 28),
                                     (26, None, 26), (96, None, 96)):
            with self.subTest(height=height, textScale=scale):
                self.assertEqual(self.scaled_bar_height(height, scale), grown)

    def test_the_runtime_and_the_layout_state_keep_the_configured_bar_height_whatever_the_text_scale(self):
        value = self.candidate()
        for scale in (None, 100, 115, 130, 150):
            with self.subTest(textScale=scale):
                value["textScale"] = scale
                runtime = self.sanitize(value)
                self.assertEqual(runtime["bar"]["height"], 26)
                self.assertEqual(self.sanitize(runtime, "layoutState")["bar"]["height"], 26)

    def test_changing_only_the_text_scale_does_not_change_the_layout_state_so_settings_stays_open(self):
        # shell.qml compares this state with JSON.stringify and unloads the open panel when it differs: a text
        # size chosen in Settings must not look like a layout change.
        value = self.candidate()
        states = []
        for scale in (100, 115, 130, 150, None):
            value["textScale"] = scale
            states.append(json.dumps(self.sanitize(self.sanitize(value), "layoutState"), sort_keys=True))
        self.assertEqual(len(set(states)), 1)
        # A real bar change still differs.
        value["bar"]["height"] = 40
        self.assertNotIn(json.dumps(self.sanitize(self.sanitize(value), "layoutState"), sort_keys=True), states)

    def test_the_raw_bar_height_is_validated_before_it_is_scaled(self):
        value = self.candidate()
        value["textScale"] = 150
        for height in (23, 97, 26.5, "26"):
            with self.subTest(height=height):
                value["bar"]["height"] = height
                self.assertIsNone(self.sanitize(value))

    def test_an_invalid_text_scale_falls_back_with_a_warning_and_keeps_the_rest_of_the_runtime(self):
        value = self.candidate()
        for bad in (0, 99, 120, 151, "130", 1.15, 130.5, True, [], {}):
            with self.subTest(scale=bad):
                warned = []
                result = self.sanitize({**value, "textScale": bad}, warnings=warned)
                self.assertEqual(result, {**value, "textScale": None})
                self.assertEqual(warned, ["config.text_scale_fallback"])

    def test_panel_animation_survives_and_requires_a_boolean(self):
        value = self.candidate()
        for enabled in (True, False):
            value["panels"]["animation"] = enabled
            self.assertEqual(self.sanitize(value), value)
        for invalid in (None, 0, "false"):
            with self.subTest(animation=invalid):
                value["panels"]["animation"] = invalid
                self.assertIsNone(self.sanitize(value))

    def test_unknown_theme_source_falls_back_without_discarding_the_runtime(self):
        for source in ("legacy", "", "../builtin"):
            with self.subTest(source=source):
                value = {**self.candidate(), "themeSource": source}
                self.assertEqual(self.sanitize(value), {**value, "themeSource": "swayshell"})

    def test_background_transparency_requires_a_bounded_integer_or_auto(self):
        value = self.candidate()
        value["bar"]["background"] = {"mode": "transparent", "color": "auto"}
        value["panels"]["background"]["mode"] = "glass"
        for background in (value["bar"]["background"], value["panels"]["background"]):
            for level in ("auto", 0, 80, 100):
                background["transparency"] = level
                self.assertEqual(self.sanitize(value), value)
            for level in (-1, 101, 40.5, "40", None, True):
                background["transparency"] = level
                self.assertIsNone(self.sanitize(value))
            del background["transparency"]

    def test_live_palette_parser_rejects_invalid_colors_and_markup(self):
        self.assertEqual(self.sanitize('{"text":"#Aa1234","base":"#12345600","font":"<i>test</i>"}',
                                       "paletteOverrides"), {"text": "#Aa1234"})

    def test_appearance_defaults_and_invalid_values_leave_the_layout_intact(self):
        value = self.candidate()
        del value["bar"]["panelMode"], value["bar"]["accent"]
        self.assertEqual(self.sanitize(value), self.candidate())
        value["bar"].update(panelMode="light", accent="#aBc123")
        self.assertEqual(self.sanitize(value), value)
        value["bar"]["accent"] = "green"
        self.assertEqual(self.sanitize(value), value)
        for accent in ("red", "toString", "#aaaaaa\n", "#001122ff", False):
            value["bar"].update(panelMode="sepia", accent=accent)
            with self.subTest(accent=accent):
                self.assertEqual(self.sanitize(value), self.candidate())

    def test_folder_color_defaults_validates_and_survives(self):
        value = self.candidate()
        del value["bar"]["folderColor"]
        self.assertEqual(self.sanitize(value), self.candidate())
        value["bar"]["folderColor"] = "#aBc123"
        self.assertEqual(self.sanitize(value), value)
        for color in ("green", "#aaaaaa\n", "#001122ff", "../x", False):
            value["bar"]["folderColor"] = color
            with self.subTest(color=color):
                self.assertEqual(self.sanitize(value), self.candidate())

    def test_legacy_runtime_defaults_to_spanish(self):
        value = self.candidate()
        del value["lang"]
        self.assertEqual(self.sanitize(value)["lang"], "es")

    def test_icon_set_defaults_validates_and_survives(self):
        value = self.candidate()
        del value["bar"]["iconSet"]
        self.assertEqual(self.sanitize(value)["bar"]["iconSet"], "unicode")
        for icon_set in ("auto", "unicode", "nerd"):
            value["bar"]["iconSet"] = icon_set
            self.assertEqual(self.sanitize(value)["bar"]["iconSet"], icon_set)
        for invalid in ("", "Nerd", None, True, 1, [], {}):
            value["bar"]["iconSet"] = invalid
            with self.subTest(invalid=invalid):
                self.assertIsNone(self.sanitize(value))

    def test_icon_font_defaults_validates_and_survives(self):
        value = self.candidate()
        del value["bar"]["iconFont"]
        self.assertEqual(self.sanitize(value)["bar"]["iconFont"], "")
        for font in ("", "CaskaydiaMono NF", "JetBrainsMono Nerd Font", "a" * 64):
            value["bar"]["iconFont"] = font
            self.assertEqual(self.sanitize(value)["bar"]["iconFont"], font)
        for invalid in ("a" * 65, "x/y", "Font\n", "Fönt", None, True, 1, [], {}):
            value["bar"]["iconFont"] = invalid
            with self.subTest(invalid=invalid):
                self.assertIsNone(self.sanitize(value))

    def test_drag_reorder_defaults_survives_and_falls_back(self):
        value = self.candidate()
        del value["bar"]["dragReorder"]
        self.assertIs(self.sanitize(value)["bar"]["dragReorder"], True)
        for flag in (True, False):
            value["bar"]["dragReorder"] = flag
            self.assertIs(self.sanitize(value)["bar"]["dragReorder"], flag)
        for bad in (None, 0, 1, "false", "", [], {}):
            value["bar"]["dragReorder"] = bad
            actual = self.sanitize(value)
            with self.subTest(bad=bad):
                self.assertIs(actual["bar"]["dragReorder"], True)
                self.assertEqual(actual["modules"], value["modules"])

    def test_unknown_look_falls_back_without_discarding_the_runtime(self):
        value = self.candidate()
        value["bar"]["look"] = "other"
        self.assertEqual(self.sanitize(value), self.candidate())
        value["bar"]["look"] = "catppuccin"
        self.assertEqual(self.sanitize(value), value)

    def test_bar_look_and_theme_source_require_strings(self):
        for invalid in (None, True, 1, [], {}):
            with self.subTest(value=invalid):
                value = {**self.candidate(), "themeSource": invalid}
                self.assertIsNone(self.sanitize(value))
                value = self.candidate()
                value["bar"]["look"] = invalid
                self.assertIsNone(self.sanitize(value))

    def test_legacy_runtime_style_selects_catppuccin_without_explicit_look(self):
        value = self.candidate()
        for key in ("look", "style", "color", "opacity"):
            del value["bar"][key]
        self.assertEqual(self.sanitize(value)["bar"]["look"], "swayshell")
        for key, option in (("style", "islands"), ("color", "#112233"), ("opacity", 1)):
            with self.subTest(key=key):
                legacy = {**value, "bar": {**value["bar"], key: option}}
                bar = self.sanitize(legacy)["bar"]
                self.assertEqual((bar["look"], bar[key]), ("catppuccin", option))
                legacy["bar"]["look"] = "swayshell"
                self.assertEqual(self.sanitize(legacy)["bar"]["look"], "swayshell")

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
            input=json.dumps(self.candidate()), text=True, capture_output=True, check=True, timeout=60,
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
            input=json.dumps(self.candidate()), text=True, capture_output=True, check=True, timeout=60,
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
        self.assertEqual(actual["layout"], {
            "left": [], "center-left": [], "center": [["clock"]], "center-right": [], "right": [],
        })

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
        for bar in ([], "top", {**self.candidate()["bar"], "position": "diagonal"},
                    {"position": "top", "height": "34", "margin": 8}):
            value = self.candidate()
            value["bar"] = bar
            self.assertIsNone(self.sanitize(value))

    def test_bar_accepts_each_edge(self):
        for position in ("top", "right", "bottom", "left"):
            with self.subTest(position=position):
                value = self.candidate()
                value["bar"]["position"] = position
                actual = self.sanitize(value)
                self.assertIsNotNone(actual)
                self.assertEqual(actual["bar"]["position"], position)

    def test_malformed_modules_are_discarded(self):
        for entry in (None, [], {}, {"id": "other", "widget": "file:///Widget.qml"}):
            value = self.candidate()
            value["modules"]["clock"] = entry
            self.assertEqual(self.sanitize(value)["modules"], {})
