import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT / "lib"))
from swayshell.config import (
    ConfigError, DEFAULT_THEME, THEME_MAX_BYTES, discover_themes, find_theme_path,
    load_json, load_theme, load_theme_strict, valid_theme_name, validate_config, validate_theme,
)


class ThemeTests(unittest.TestCase):
    def test_theme_source_and_bar_background_validation(self):
        defaults = validate_config(load_json(ROOT / "config/config.default.json"))
        self.assertEqual(validate_config({}, defaults)["theme"], {"source": "swayshell", "name": "catppuccin-mocha"})
        for source in ("swayshell", "builtin"):
            self.assertEqual(validate_config({"theme": {"source": source}})["theme"]["source"], source)
        self.assertEqual(validate_config({"theme": "catppuccin-mocha"})["theme"],
                         {"source": "swayshell", "name": "catppuccin-mocha"})
        for mode in ("transparent", "glass", "solid"):
            for color in ("auto", "black", "#aBc012"):
                background = {"mode": mode, "color": color}
                config = validate_config({"bar": {"background": background}}, defaults)
                self.assertEqual(config["bar"]["background"], background)
        for raw in ({"theme": {"source": None}}, {"bar": {"background": None}},
                    {"bar": {"background": {"mode": "blur"}}},
                    {"bar": {"background": {"color": "#aabbcc\nexec id"}}},
                    {"bar": {"background": {"color": "#aabbccff"}}},
                    {"bar": {"background": {"color": True}}},
                    {"bar": {"groups": [["clock"], ["clock"]]}}, {"bar": {"groups": [[]]}}):
            with self.subTest(raw=raw), self.assertRaises(ConfigError):
                validate_config(raw, defaults)

    def test_sway_client_colors_validate_every_argument(self):
        commands = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))["client_colors"]
        palette = {key: "#abcdef" for key in ("base", "surface", "text", "muted", "accent", "critical")}
        focused = commands({**palette, "accent": "#aB1234"})[0]
        self.assertEqual(focused, b"client.focused #aB1234 #abcdef #abcdef #aB1234 #aB1234")
        for key in palette:
            for value in ("#abcdef\n", "#abcdef00", "#abcdef; exec id", "#xyzxyz", 1):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    commands({**palette, key: value})

    def test_sway_palette_uses_custom_theme_named_accents(self):
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        bundled = load_json(ROOT / "themes" / f"{DEFAULT_THEME}.json")
        self.assertNotIn("coral", bundled["namedAccents"])
        with tempfile.TemporaryDirectory() as directory:
            config_dir = Path(directory) / "swayshell"
            user_themes = config_dir / "themes"
            user_themes.mkdir(parents=True)
            custom = {
                "base": "#101010", "surface": "#1c1c1c", "text": "#f0f0f0", "muted": "#999999",
                "accent": "#22aa88", "warning": "#ffbb00", "critical": "#ee3344",
                "namedAccents": {"coral": ["#ff5533", "#cc2200"]},
            }
            (user_themes / "mi-tema.json").write_text(json.dumps(custom), encoding="utf-8")
            for mode, expected in (("dark", "#ff5533"), ("light", "#cc2200")):
                with self.subTest(mode=mode):
                    (config_dir / "config.json").write_text(json.dumps({
                        "version": 1,
                        "theme": {"source": "builtin", "name": "mi-tema"},
                        "bar": {"panelMode": mode, "accent": "coral"},
                    }), encoding="utf-8")
                    palette = autostart["sway_palette"](config_dir)
                    self.assertEqual(palette["accent"], expected)
                    focused = autostart["client_colors"](palette)[0]
                    self.assertTrue(focused.startswith(f"client.focused {expected} ".encode("ascii")))

    @unittest.skipUnless(QS, "quickshell requerido para probar la recarga de la paleta")
    def test_quickshell_watches_palette_and_applies_background_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "swayshell").mkdir()
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core

ShellRoot {
    FileView {
        id: editor
        path: Theme.configHome + "/swayshell/palette.json"
    }

    Timer {
        property int step: 0
        interval: 50
        repeat: true
        running: true
        onTriggered: {
            if (step === 0 && Theme.base.toString() === "#e6000000") {
                editor.setText('{"base":"#234567","accent":"#aabbcc","font":"DejaVu Sans"}');
                step = 1;
            } else if (step === 1 && Theme.base.toString() === "#234567") {
                Theme.barStyle = "gotas";
                Theme.background = {mode: "glass", color: "auto"};
                console.log("GLASS " + JSON.stringify([Theme.barBackground.toString(), Theme.flatBar,
                                                       Theme.barRadius, Theme.barFontFamily, Theme.accent.toString()]));
                Theme.barStyle = "plano";
                Theme.background = {mode: "solid", color: "black"};
                console.log("SOLID " + JSON.stringify([Theme.barBackground.toString(), Theme.flatBar, Theme.barBorderWidth]));
                Theme.background = {mode: "transparent", color: "#112233"};
                console.log("CLEAR " + Theme.barBackground.a);
                editor.setText("broken JSON");
                step = 2;
            } else if (step === 2 && Theme.base.toString() === "#e6000000") {
                Theme.accentChoice = "green";
                console.log("FALLBACK " + Theme.accent.toString());
                Theme.accentChoice = "#abcd00ff";
                console.log("INVALID " + Theme.accent.toString());
                editor.setText('{"base":"#765432","accent":"#123987"}');
                step = 3;
            } else if (step === 3 && Theme.accent.toString() === "#123987") {
                console.log("LOCAL " + Theme.base.toString());
                Theme.source = "builtin";
                step = 4;
            } else if (step === 4 && Theme.base.toString() === "#e6000000") {
                console.log("BUILTIN " + Theme.accent.toString());
                Qt.quit();
            }
        }
    }
    Timer {
        interval: 4000
        running: true
        onTriggered: Qt.quit()
    }
}
""")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved quickshell, fixed local QML test
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, capture_output=True, text=True, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            outputs = {}
            for line in output.splitlines():
                for label in ("GLASS", "SOLID", "CLEAR", "FALLBACK", "INVALID", "LOCAL", "BUILTIN"):
                    if f"{label} " in line:
                        outputs[label] = line.split(f"{label} ", 1)[1]
            self.assertEqual(set(outputs), {"GLASS", "SOLID", "CLEAR", "FALLBACK", "INVALID", "LOCAL", "BUILTIN"}, output)
            self.assertEqual(json.loads(outputs["GLASS"]), ["#80234567", False, 13, "DejaVu Sans", "#aabbcc"])
            self.assertEqual(json.loads(outputs["SOLID"]), ["#000000", True, 0])
            self.assertEqual((outputs["CLEAR"], outputs["FALLBACK"], outputs["LOCAL"]), ("0", "#a6e3a1", "#765432"))
            self.assertEqual(outputs["INVALID"], outputs["BUILTIN"])

    def test_named_accents_keep_colors_in_theme(self):
        palette = json.loads((ROOT / "themes/catppuccin-mocha.json").read_text())
        resolved = (ROOT / "shell/core/Resolved.js").read_text()
        self.assertEqual(list(palette["namedAccents"]), ["blue", "green", "orange", "pink", "purple"])
        for colors in palette["namedAccents"].values():
            for color in colors:
                self.assertNotIn(color, resolved)

    def test_panel_mode_and_accent_validation(self):
        self.assertEqual(validate_config({})["bar"]["panelMode"], "dark")
        self.assertEqual(validate_config({})["bar"]["accent"], "auto")
        defaults = {"bar": {"panelMode": "light", "accent": "purple"}}
        for accent in ("auto", "blue", "green", "orange", "pink", "purple", "#aBcDef"):
            with self.subTest(accent=accent):
                bar = validate_config({"bar": {"accent": accent}}, defaults)["bar"]
                self.assertEqual((bar["panelMode"], bar["accent"]), ("light", accent))
        for invalid in ("", "unknown", "#abcd", "#abcdef00", "#abcdefgh", "#aBcDef\n", [], True, None):
            with self.subTest(invalid=invalid), self.assertLogs("swayshell.config", level="WARNING") as log:
                bar = validate_config({"bar": {"accent": invalid}}, defaults)["bar"]
                self.assertEqual((bar["panelMode"], bar["accent"]), ("light", "auto"))
                self.assertIn("bar.accent", log.output[0])
        with self.assertLogs("swayshell.config", level="WARNING"):
            self.assertEqual(validate_config({"bar": {"panelMode": "sepia"}})["bar"]["panelMode"], "dark")

    def test_appearance_cli_atomically_publishes_user_config_and_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {**os.environ, "HOME": directory, "XDG_CONFIG_HOME": str(root / "config"),
                   "XDG_STATE_HOME": str(root / "state"), "XDG_RUNTIME_DIR": directory}
            for key in ("SWAYSOCK", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
                env.pop(key, None)
            config = root / "config/swayshell/config.json"
            runtime = root / "state/swayshell/resolved.json"
            config.parent.mkdir(parents=True)
            config.write_text('{"bar": {"position": "bottom"}}')
            cli = [sys.executable, str(ROOT / "bin/swayshellctl")]

            def run(*args):
                return subprocess.run(  # noqa: S603 - fixed local CLI and test arguments
                    [*cli, *args], text=True, capture_output=True, timeout=10, env=env,
                )

            with config.open() as previous:
                result = run("appearance", "panelMode", "light")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.load(previous), {"bar": {"position": "bottom"}})
            result = run("appearance", "accent", "#aBc123")
            self.assertEqual(result.returncode, 0, result.stderr)
            expected = {"position": "bottom", "panelMode": "light", "accent": "#aBc123"}
            self.assertEqual(json.loads(config.read_text()), {"bar": expected})
            settings = json.loads(runtime.read_text())["bar"]
            self.assertEqual({key: settings[key] for key in expected}, expected)
            for path in (config, runtime):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            before = (config.read_bytes(), runtime.read_bytes())
            result = run("appearance", "accent", "#0000")
            self.assertEqual(result.returncode, 1)
            self.assertEqual((config.read_bytes(), runtime.read_bytes()), before)

    @unittest.skipUnless(shutil.which("node"), "node requerido para evaluar el color del panel")
    def test_panel_background_is_opaque_by_default_and_configurable(self):
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        alpha_expression = re.search(r"property real panelAlpha:\s*([^\n]+)", theme)
        expression = re.search(r"property color panelBackground:\s*(Qt\.rgba\([^)]*\))", theme)
        self.assertIsNotNone(alpha_expression)
        self.assertIsNotNone(expression)
        palette = json.loads((ROOT / "themes/catppuccin-mocha.json").read_text(encoding="utf-8"))
        # QML colors encode alpha first: #AARRGGBB.
        base = dict(zip(("a", "r", "g", "b"),
                        (int(palette["base"][i:i + 2], 16) / 255 for i in (1, 3, 5, 7))))
        cases = [
            {"light": False, "background": None, "panelOpacity": opacity, "expected": opacity}
            for opacity in (0, 0.5, 1)
        ] + [
            {"light": False, "background": {"mode": mode, "color": "auto"},
             "panelOpacity": opacity, "expected": factor * opacity}
            for mode, factor in (("solid", 1.0), ("glass", 0.6), ("transparent", 0.3))
            for opacity in (0, 0.5, 1)
        ] + [
            {"light": True, "background": background, "panelOpacity": opacity, "expected": 1.0}
            for background in (None, {"mode": "solid", "color": "auto"},
                               {"mode": "glass", "color": "auto"},
                               {"mode": "transparent", "color": "auto"})
            for opacity in (0, 0.5, 1)
        ]
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local expression evaluator
            [shutil.which("node"), "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const {alphaExpression, expression, base, cases} = JSON.parse(fs.readFileSync(0, 'utf8'));
                const Qt = {rgba: (r, g, b, a) => ({r, g, b, a})};
                console.log(JSON.stringify(cases.map(({light, background, panelOpacity}) => {
                    const panelAlpha = vm.runInNewContext(alphaExpression, {light, background, panelOpacity});
                    return {
                        panelAlpha,
                        color: vm.runInNewContext(expression, {Qt, base, panelOpacity, panelAlpha}),
                    };
                })));
            """],
            input=json.dumps({
                "alphaExpression": alpha_expression[1].strip(),
                "expression": expression[1],
                "base": base,
                "cases": cases,
            }),
            text=True, capture_output=True, check=True,
        )
        for case, actual in zip(cases, json.loads(result.stdout)):
            with self.subTest(light=case["light"], background=case["background"],
                              opacity=case["panelOpacity"]):
                self.assertAlmostEqual(actual["panelAlpha"], case["expected"])
                self.assertEqual([actual["color"][key] for key in ("r", "g", "b")],
                                 [base[key] for key in ("r", "g", "b")])
                self.assertAlmostEqual(actual["color"]["a"], case["expected"])

    @unittest.skipUnless(shutil.which("node"), "node requerido para evaluar surfaceGlass y accentGlass")
    def test_surface_and_accent_glass_follow_panel_alpha_and_light(self):
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        alpha_expression = re.search(r"property real panelAlpha:\s*([^\n]+)", theme)
        surface_expression = re.search(r"property color surfaceGlass:\s*(Qt\.rgba\([^)]*\))", theme)
        accent_expression = re.search(r"property color accentGlass:\s*(Qt\.rgba\([^)]*\))", theme)
        self.assertIsNotNone(alpha_expression)
        self.assertIsNotNone(surface_expression)
        self.assertIsNotNone(accent_expression)
        palette = json.loads((ROOT / "themes/catppuccin-mocha.json").read_text(encoding="utf-8"))
        surface = dict(zip(("r", "g", "b"),
                           (int(palette["surface"][i:i + 2], 16) / 255 for i in (1, 3, 5))))
        accent = dict(zip(("r", "g", "b"),
                          (int(palette["accent"][i:i + 2], 16) / 255 for i in (1, 3, 5))))

        def expected_accent_alpha(panel_alpha):
            if panel_alpha >= 1:
                return 1.0
            if panel_alpha <= 0:
                return 0.0
            return 0.35 + panel_alpha / 3

        cases = [
            {"light": False, "background": None, "panelOpacity": opacity, "panel": opacity}
            for opacity in (0, 0.5, 1)
        ] + [
            {"light": False, "background": {"mode": mode, "color": "auto"},
             "panelOpacity": opacity, "panel": factor * opacity}
            for mode, factor in (("solid", 1.0), ("glass", 0.6), ("transparent", 0.3))
            for opacity in (0, 0.5, 1)
        ] + [
            {"light": True, "background": background, "panelOpacity": opacity, "panel": 1.0}
            for background in (None, {"mode": "solid", "color": "auto"},
                               {"mode": "glass", "color": "auto"},
                               {"mode": "transparent", "color": "auto"})
            for opacity in (0, 0.5, 1)
        ]
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local expression evaluator
            [shutil.which("node"), "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const {
                    alphaExpression, surfaceExpression, accentExpression, surface, accent, cases,
                } = JSON.parse(fs.readFileSync(0, 'utf8'));
                const Qt = {rgba: (r, g, b, a) => ({r, g, b, a})};
                console.log(JSON.stringify(cases.map(({light, background, panelOpacity}) => {
                    const panelAlpha = vm.runInNewContext(alphaExpression, {light, background, panelOpacity});
                    return {
                        surfaceGlass: vm.runInNewContext(surfaceExpression, {Qt, surface, panelAlpha}),
                        accentGlass: vm.runInNewContext(accentExpression, {Qt, accent, panelAlpha}),
                    };
                })));
            """],
            input=json.dumps({
                "alphaExpression": alpha_expression[1].strip(),
                "surfaceExpression": surface_expression[1],
                "accentExpression": accent_expression[1],
                "surface": surface,
                "accent": accent,
                "cases": cases,
            }),
            text=True, capture_output=True, check=True,
        )
        for case, actual in zip(cases, json.loads(result.stdout)):
            with self.subTest(light=case["light"], background=case["background"],
                              opacity=case["panelOpacity"]):
                self.assertEqual([actual["surfaceGlass"][k] for k in ("r", "g", "b")],
                                 [surface[k] for k in ("r", "g", "b")])
                self.assertAlmostEqual(actual["surfaceGlass"]["a"], case["panel"])
                self.assertEqual([actual["accentGlass"][k] for k in ("r", "g", "b")],
                                 [accent[k] for k in ("r", "g", "b")])
                self.assertAlmostEqual(actual["accentGlass"]["a"], expected_accent_alpha(case["panel"]))

    def test_network_and_quick_settings_sizes_use_theme(self):
        expected = {
            "modules/network/Panel.qml": ("networkPanelWidth", "networkPanelMaxHeight"),
            "modules/quicksettings/Panel.qml": ("quickSettingsWidth", "quickSettingsMaxHeight", "audioMarkerSize"),
            "ui/ThemedSlider.qml": ("sliderHeight", "sliderTrackHeight", "sliderHandleSize", "disabledControlOpacity"),
            "ui/ThemedField.qml": ("fieldWidth",),
        }
        for path, tokens in expected.items():
            source = (ROOT / "shell" / path).read_text(encoding="utf-8")
            for token in tokens:
                with self.subTest(path=path, token=token):
                    self.assertIn(f"Theme.{token}", source)

    def test_bar_window_keeps_transparent_surface_for_gotas_and_live_background(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        bar_window = shell[shell.index("        PanelWindow {"):shell.index("            Section {")]
        island = shell[shell.index("            Rectangle {\n                id: island"):]
        self.assertIn("surfaceFormat.opaque: false", bar_window)
        self.assertIn("color: Theme.clear", bar_window)
        self.assertNotIn("color: Theme.flatBar ? Theme.barBackground : Theme.clear", bar_window)
        self.assertRegex(
            bar_window,
            r"Rectangle\s*\{\s*id:\s*flatBackground\b[\s\S]*?visible:\s*Theme\.flatBar\b[\s\S]*?color:\s*Theme\.barBackground\b",
        )
        self.assertIn("color: Theme.flatBar ? Theme.clear : Theme.barBackground", island)

    @unittest.skipUnless(QS, "quickshell requerido para probar el cambio en vivo del fondo de la barra")
    def test_quickshell_bar_live_switches_gotas_and_background_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    FloatingWindow {
        id: bar
        visible: true
        implicitWidth: 400
        implicitHeight: 26
        surfaceFormat.opaque: false
        color: Theme.clear

        Rectangle {
            id: flatBackground
            anchors.fill: parent
            visible: Theme.flatBar
            color: Theme.barBackground
        }

        Rectangle {
            id: island
            width: 80
            height: parent.height
            radius: Theme.barRadius
            color: Theme.flatBar ? Theme.clear : Theme.barBackground
            border.width: Theme.barBorderWidth
            border.color: Theme.barBorder
        }
    }

    function snapshot() {
        return {
            opaque: bar.surfaceFormat.opaque,
            windowAlpha: bar.color.a,
            stripVisible: flatBackground.visible,
            stripColor: flatBackground.color.toString(),
            stripAlpha: flatBackground.color.a,
            islandColor: island.color.toString(),
            islandAlpha: island.color.a
        };
    }

    Timer {
        interval: 50
        running: true
        onTriggered: {
            const states = [];
            for (const step of [
                ["plano", "solid", "#224466"],
                ["gotas", "solid", "#224466"],
                ["gotas", "glass", "#224466"],
                ["gotas", "transparent", "#224466"],
                ["plano", "glass", "black"],
                ["plano", "transparent", "black"]
            ]) {
                Theme.barStyle = step[0];
                Theme.background = {mode: step[1], color: step[2]};
                states.push(snapshot());
            }
            console.log("BAR_STATES " + JSON.stringify(states));
            Qt.quit();
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved quickshell, fixed local QML test
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, capture_output=True, text=True, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)
            states = json.loads(next(line.split("BAR_STATES ", 1)[1]
                                     for line in output.splitlines() if "BAR_STATES " in line))
            self.assertEqual(len(states), 6)
            for state in states:
                self.assertIs(state["opaque"], False)
                self.assertEqual(state["windowAlpha"], 0)
            # plano + solid #224466
            self.assertIs(states[0]["stripVisible"], True)
            self.assertEqual(states[0]["stripColor"], "#224466")
            self.assertEqual(states[0]["islandAlpha"], 0)
            # gotas + solid / glass / transparent #224466
            for state in states[1:4]:
                self.assertIs(state["stripVisible"], False)
            self.assertEqual(states[1]["islandColor"], "#224466")
            self.assertEqual(states[2]["islandColor"], "#80224466")
            self.assertEqual(states[3]["islandAlpha"], 0)
            # plano + glass / transparent black
            self.assertIs(states[4]["stripVisible"], True)
            self.assertEqual(states[4]["stripColor"], "#80000000")
            self.assertEqual(states[4]["islandAlpha"], 0)
            self.assertIs(states[5]["stripVisible"], True)
            self.assertEqual(states[5]["stripAlpha"], 0)
            self.assertEqual(states[5]["islandAlpha"], 0)

    @unittest.skipUnless(QS, "quickshell requerido para probar el fondo translúcido de los paneles")
    def test_quickshell_panel_background_follows_background_modes_and_light(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    FloatingWindow {
        visible: true
        implicitWidth: 200
        implicitHeight: 120
        surfaceFormat.opaque: false
        color: Theme.clear

        Rectangle {
            id: panelSurface
            anchors.fill: parent
            color: Theme.panelBackground
        }
    }

    function snapshot() {
        return {
            panelAlpha: Theme.panelAlpha,
            r: panelSurface.color.r,
            g: panelSurface.color.g,
            b: panelSurface.color.b,
            a: panelSurface.color.a,
            baseR: Theme.base.r,
            baseG: Theme.base.g,
            baseB: Theme.base.b
        };
    }

    Timer {
        interval: 50
        running: true
        onTriggered: {
            Theme.palette = {base: "#224466", light: {base: "#f3f3f3"}};
            const states = [];
            for (const step of [
                ["dark", null, 1.0],
                ["dark", null, 0.5],
                ["dark", {mode: "solid", color: "auto"}, 1.0],
                ["dark", {mode: "solid", color: "auto"}, 0.5],
                ["dark", {mode: "glass", color: "auto"}, 1.0],
                ["dark", {mode: "glass", color: "auto"}, 0.5],
                ["dark", {mode: "transparent", color: "auto"}, 1.0],
                ["dark", {mode: "transparent", color: "auto"}, 0.5],
                ["light", null, 0.5],
                ["light", {mode: "solid", color: "auto"}, 0.5],
                ["light", {mode: "glass", color: "auto"}, 0.5],
                ["light", {mode: "transparent", color: "auto"}, 0.5]
            ]) {
                Theme.panelMode = step[0];
                Theme.background = step[1];
                Theme.panelOpacity = step[2];
                states.push(snapshot());
            }
            console.log("PANEL_STATES " + JSON.stringify(states));
            Qt.quit();
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved quickshell, fixed local QML test
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, capture_output=True, text=True, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)
            states = json.loads(next(line.split("PANEL_STATES ", 1)[1]
                                     for line in output.splitlines() if "PANEL_STATES " in line))
            expected = (1.0, 0.5, 1.0, 0.5, 0.6, 0.3, 0.3, 0.15, 1.0, 1.0, 1.0, 1.0)
            self.assertEqual(len(states), len(expected))
            for index, (state, alpha) in enumerate(zip(states, expected)):
                with self.subTest(index=index, alpha=alpha):
                    self.assertAlmostEqual(state["panelAlpha"], alpha, places=6)
                    self.assertAlmostEqual(state["a"], alpha, places=3)
                    self.assertAlmostEqual(state["r"], state["baseR"], places=3)
                    self.assertAlmostEqual(state["g"], state["baseG"], places=3)
                    self.assertAlmostEqual(state["b"], state["baseB"], places=3)

    @unittest.skipUnless(QS, "quickshell requerido para probar surfaceGlass y accentGlass en controles de panel")
    def test_quickshell_glass_surfaces_and_selected_controls(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core
import qs.ui

ShellRoot {
    FloatingWindow {
        visible: true
        implicitWidth: 260
        implicitHeight: 160
        surfaceFormat.opaque: false
        color: Theme.clear

        Column {
            ThemedField { id: field; width: 200 }
            IconButton { id: panelSelected; label: "Cableado"; highlighted: true }
            IconButton { id: barSelected; label: "1"; compact: true; highlighted: true }
        }
    }

    function snapshot() {
        return {
            surfaceA: Theme.surfaceGlass.a,
            surfaceR: Theme.surfaceGlass.r,
            surfaceG: Theme.surfaceGlass.g,
            surfaceB: Theme.surfaceGlass.b,
            rawSurfaceR: Theme.surface.r,
            rawSurfaceG: Theme.surface.g,
            rawSurfaceB: Theme.surface.b,
            accentA: Theme.accentGlass.a,
            accentR: Theme.accentGlass.r,
            accentG: Theme.accentGlass.g,
            accentB: Theme.accentGlass.b,
            rawAccentR: Theme.accent.r,
            rawAccentG: Theme.accent.g,
            rawAccentB: Theme.accent.b,
            fieldA: field.color.a,
            panelBtnA: panelSelected.color.a,
            barBtnA: barSelected.color.a
        };
    }

    Timer {
        interval: 50
        running: true
        onTriggered: {
            Theme.barLook = "catppuccin";
            Theme.palette = {
                base: "#224466", surface: "#112233", accent: "#4488cc",
                light: {base: "#f3f3f3", surface: "#ffffff", accent: "#0067c0"}
            };
            const states = [];
            for (const step of [
                ["dark", null, 1.0],
                ["dark", {mode: "solid", color: "auto"}, 1.0],
                ["dark", {mode: "glass", color: "auto"}, 1.0],
                ["dark", {mode: "transparent", color: "auto"}, 1.0],
                ["light", {mode: "solid", color: "auto"}, 0.5],
                ["light", {mode: "glass", color: "auto"}, 0.5],
                ["light", {mode: "transparent", color: "auto"}, 0.5]
            ]) {
                Theme.panelMode = step[0];
                Theme.background = step[1];
                Theme.panelOpacity = step[2];
                states.push(snapshot());
            }
            console.log("GLASS_STATES " + JSON.stringify(states));
            Qt.quit();
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved quickshell, fixed local QML test
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, capture_output=True, text=True, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)
            states = json.loads(next(line.split("GLASS_STATES ", 1)[1]
                                     for line in output.splitlines() if "GLASS_STATES " in line))
            expected = (
                (1.0, 1.0),
                (1.0, 1.0),
                (0.6, 0.55),
                (0.3, 0.45),
                (1.0, 1.0),
                (1.0, 1.0),
                (1.0, 1.0),
            )
            self.assertEqual(len(states), len(expected))
            for index, (state, (surface_alpha, accent_alpha)) in enumerate(zip(states, expected)):
                with self.subTest(index=index, surface_alpha=surface_alpha, accent_alpha=accent_alpha):
                    self.assertAlmostEqual(state["surfaceA"], surface_alpha, places=3)
                    self.assertAlmostEqual(state["fieldA"], surface_alpha, places=3)
                    self.assertAlmostEqual(state["surfaceR"], state["rawSurfaceR"], places=3)
                    self.assertAlmostEqual(state["surfaceG"], state["rawSurfaceG"], places=3)
                    self.assertAlmostEqual(state["surfaceB"], state["rawSurfaceB"], places=3)
                    self.assertAlmostEqual(state["accentA"], accent_alpha, places=3)
                    self.assertAlmostEqual(state["panelBtnA"], accent_alpha, places=3)
                    self.assertAlmostEqual(state["accentR"], state["rawAccentR"], places=3)
                    self.assertAlmostEqual(state["accentG"], state["rawAccentG"], places=3)
                    self.assertAlmostEqual(state["accentB"], state["rawAccentB"], places=3)
                    self.assertAlmostEqual(state["barBtnA"], 1.0, places=3)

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

    def test_default_theme_sets_square_switch_shape(self):
        palette = json.loads((ROOT / "themes/catppuccin-mocha.json").read_text(encoding="utf-8"))
        self.assertEqual(palette.get("shape"), {"switch": "square"})

    @unittest.skipUnless(shutil.which("node"), "node requerido para validar tokens shape de Resolved.js")
    def test_shape_tokens_validation_and_defaults(self):
        script = r"""
            const assert = require('node:assert/strict');
            const fs = require('node:fs');
            const vm = require('node:vm');
            const context = vm.createContext({});
            vm.runInContext(fs.readFileSync(fs.readFileSync(0, 'utf8').trim(), 'utf8'), context);
            const clean = value => JSON.parse(JSON.stringify(value));

            // Defaults without shape and compatibility with legacy radius.
            assert.deepEqual(clean(context.resolveShape({}, {}, {}, 0)),
                {switchShape: 'square', controlRadius: 0, panelRadius: 0, borderWidth: 1, rowStyle: 'flat'});
            assert.deepEqual(clean(context.resolveShape({}, {}, {}, 6)),
                {switchShape: 'square', controlRadius: 6, panelRadius: 6, borderWidth: 1, rowStyle: 'flat'});

            // Valid lower and upper bounds, including explicit zeros overriding fallbacks.
            assert.deepEqual(clean(context.resolveShape({}, {shape: {
                switch: 'square', controlRadius: 0, panelRadius: 0, borderWidth: 0, rowStyle: 'flat'
            }}, {}, 10)),
                {switchShape: 'square', controlRadius: 0, panelRadius: 0, borderWidth: 0, rowStyle: 'flat'});
            assert.deepEqual(clean(context.resolveShape({}, {shape: {
                switch: 'pill', controlRadius: 24, panelRadius: 32, borderWidth: 3, rowStyle: 'card'
            }}, {}, 0)),
                {switchShape: 'pill', controlRadius: 24, panelRadius: 32, borderWidth: 3, rowStyle: 'card'});

            // Non-object shape values are ignored.
            for (const badShape of [null, undefined, [], 'pill', 42, true]) {
                assert.deepEqual(clean(context.parseShape(badShape)), {});
                assert.deepEqual(clean(context.resolveShape({shape: badShape}, {shape: badShape}, {}, 5)),
                    {switchShape: 'square', controlRadius: 5, panelRadius: 5, borderWidth: 1, rowStyle: 'flat'});
            }

            // Out-of-range and wrong-type values per key are ignored and fall back to defaults.
            const invalidCases = {
                switch: ['', 'round', 'SQUARE', 'PILL', true, 0, null, [], {}],
                controlRadius: [-1, 25, 1.5, '4', true, false, null, [], {}],
                panelRadius: [-1, 33, 2.5, '8', true, false, null, [], {}],
                borderWidth: [-1, 4, 1.5, '2', true, false, null, [], {}],
                rowStyle: ['', 'glass', 'CARD', 1, true, null, [], {}]
            };
            for (const [key, values] of Object.entries(invalidCases)) {
                for (const value of values) {
                    assert.deepEqual(clean(context.parseShape({[key]: value})), {}, `${key}=${JSON.stringify(value)}`);
                    assert.deepEqual(clean(context.resolveShape({}, {shape: {[key]: value}}, {}, 7)),
                        {switchShape: 'square', controlRadius: 7, panelRadius: 7, borderWidth: 1, rowStyle: 'flat'});
                }
            }

            // Valid sibling keys survive alongside invalid or unknown keys.
            assert.deepEqual(clean(context.parseShape({
                switch: 'pill', controlRadius: 99, panelRadius: 10, borderWidth: '2', rowStyle: 'card', extra: 'x'
            })), {switch: 'pill', panelRadius: 10, rowStyle: 'card'});

            // Live overrides parse shape and respect precedence: bundled < palette < live.
            const live = context.paletteOverrides(JSON.stringify({
                shape: {controlRadius: 8, borderWidth: 2, panelRadius: 999}
            }));
            assert.deepEqual(clean(live.shape), {controlRadius: 8, borderWidth: 2});
            assert.equal('shape' in context.paletteOverrides(JSON.stringify({shape: {switch: 'bad'}})), false);
            assert.deepEqual(clean(context.resolveShape(
                live,
                {shape: {switch: 'pill', controlRadius: 4}},
                {shape: {switch: 'square'}},
                6
            )), {switchShape: 'pill', controlRadius: 8, panelRadius: 6, borderWidth: 2, rowStyle: 'flat'});
        """
        result = subprocess.run(  # noqa: S603 - resolved node, local Resolved.js validation
            [shutil.which("node"), "-e", script],
            input=str(ROOT / "shell/core/Resolved.js"),
            text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_shared_components_use_shape_tokens(self):
        expected = {
            "ui/ListRow.qml": ("switchShape", "controlRadius", "rowStyle", "borderWidth"),
            "ui/ThemedField.qml": ("controlRadius", "borderWidth"),
            "ui/IconButton.qml": ("controlRadius", "borderWidth"),
            "ui/ThemedSlider.qml": ("controlRadius", "borderWidth"),
            "core/PanelHost.qml": ("panelRadius", "borderWidth"),
            "modules/network/HotspotTab.qml": ("switchShape",),
        }
        for path, tokens in expected.items():
            source = (ROOT / "shell" / path).read_text(encoding="utf-8")
            for token in tokens:
                with self.subTest(path=path, token=token):
                    self.assertIn(f"Theme.{token}", source)
        for path in sorted((ROOT / "shell").rglob("*.qml")):
            source = path.read_text(encoding="utf-8")
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertIsNone(
                    re.search(r"\bradius:\s*height\s*/\s*2\b", source),
                    "Hardcoded pill radius must use Theme.switchShape",
                )

    @unittest.skipUnless(QS, "quickshell requerido para probar tokens de forma y switchShape")
    def test_quickshell_shape_tokens_and_switch_shape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core
import qs.ui

ShellRoot {
    Window {
        visible: true
        width: 360
        height: 320

        Column {
            width: 240
            ListRow {
                id: row
                width: parent.width
                label: "Wi-Fi"
                switchVisible: true
                switchChecked: true
                switchInteractive: true
            }
            ThemedField { id: field; width: parent.width }
            IconButton { id: button; label: "OK" }
            ConfirmationButtons { id: confirm; active: true }
            ThemedSlider { id: slider; width: parent.width; value: 0.5 }
        }
    }

    function findByName(item, name) {
        if (item.objectName === name)
            return item;
        const list = item.children || [];
        for (let i = 0; i < list.length; i++) {
            const found = findByName(list[i], name);
            if (found)
                return found;
        }
        return null;
    }

    function snapshot() {
        const bg = findByName(row, "rowBackground");
        const track = findByName(row, "switchTrack");
        const thumb = findByName(row, "switchThumb");
        return {
            switchShape: Theme.switchShape,
            controlRadius: Theme.controlRadius,
            panelRadius: Theme.panelRadius,
            borderWidth: Theme.borderWidth,
            rowStyle: Theme.rowStyle,
            trackHeight: track.height,
            trackRadius: track.radius,
            thumbHeight: thumb.height,
            thumbRadius: thumb.radius,
            rowBgRadius: bg.radius,
            rowBgBorder: bg.border.width,
            fieldRadius: field.radius,
            fieldBorder: field.border.width,
            buttonRadius: button.radius,
            confirmRadii: [confirm.children[0].radius, confirm.children[1].radius],
            sliderBgRadius: slider.background.radius,
            sliderHandleRadius: slider.handle.radius
        };
    }

    Timer {
        interval: 80
        running: true
        onTriggered: {
            const defaults = snapshot();
            Theme.palette = {radius: 8};
            const legacy = snapshot();
            Theme.palette = {
                radius: 2,
                shape: {switch: "pill", controlRadius: 6, panelRadius: 12, borderWidth: 2, rowStyle: "card"}
            };
            const pill = snapshot();
            Theme.palette = {
                radius: 4,
                shape: {switch: "invalid", controlRadius: 99, panelRadius: -1, borderWidth: 5, rowStyle: "invalid"}
            };
            const invalid = snapshot();
            console.log("SHAPE " + JSON.stringify({defaults, legacy, pill, invalid}));
            Qt.quit();
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved quickshell, fixed local QML test
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, capture_output=True, text=True, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)
            payload = next(line.split("SHAPE ", 1)[1] for line in output.splitlines() if "SHAPE " in line)
            data = json.loads(payload)

            defaults = data["defaults"]
            self.assertEqual(defaults["switchShape"], "square")
            self.assertEqual((defaults["controlRadius"], defaults["panelRadius"], defaults["borderWidth"]), (0, 0, 1))
            self.assertEqual(defaults["rowStyle"], "flat")
            self.assertEqual((defaults["trackRadius"], defaults["thumbRadius"]), (0, 0))
            self.assertEqual((defaults["rowBgRadius"], defaults["rowBgBorder"]), (0, 0))
            self.assertEqual((defaults["fieldRadius"], defaults["fieldBorder"], defaults["buttonRadius"]), (0, 1, 0))
            self.assertEqual(defaults["confirmRadii"], [0, 0])
            self.assertEqual((defaults["sliderBgRadius"], defaults["sliderHandleRadius"]), (0, 0))

            legacy = data["legacy"]
            self.assertEqual(legacy["switchShape"], "square")
            self.assertEqual((legacy["controlRadius"], legacy["panelRadius"], legacy["borderWidth"]), (8, 8, 1))
            self.assertEqual(legacy["rowStyle"], "flat")
            self.assertEqual((legacy["trackRadius"], legacy["thumbRadius"]), (0, 0))
            self.assertEqual((legacy["rowBgRadius"], legacy["rowBgBorder"]), (8, 0))
            self.assertEqual((legacy["fieldRadius"], legacy["buttonRadius"]), (8, 8))
            self.assertEqual(legacy["confirmRadii"], [8, 8])
            self.assertEqual((legacy["sliderBgRadius"], legacy["sliderHandleRadius"]), (8, 8))

            pill = data["pill"]
            self.assertEqual(pill["switchShape"], "pill")
            self.assertEqual((pill["controlRadius"], pill["panelRadius"], pill["borderWidth"]), (6, 12, 2))
            self.assertEqual(pill["rowStyle"], "card")
            self.assertGreater(pill["trackHeight"], 0)
            self.assertAlmostEqual(pill["trackRadius"], pill["trackHeight"] / 2)
            self.assertAlmostEqual(pill["thumbRadius"], pill["thumbHeight"] / 2)
            self.assertEqual((pill["rowBgRadius"], pill["rowBgBorder"]), (6, 2))
            self.assertEqual((pill["fieldRadius"], pill["fieldBorder"], pill["buttonRadius"]), (6, 2, 6))
            self.assertEqual(pill["confirmRadii"], [6, 6])
            self.assertEqual((pill["sliderBgRadius"], pill["sliderHandleRadius"]), (6, 6))

            invalid = data["invalid"]
            self.assertEqual(invalid["switchShape"], "square")
            self.assertEqual((invalid["controlRadius"], invalid["panelRadius"], invalid["borderWidth"]), (4, 4, 1))
            self.assertEqual(invalid["rowStyle"], "flat")
            self.assertEqual((invalid["trackRadius"], invalid["thumbRadius"]), (0, 0))
            self.assertEqual((invalid["rowBgRadius"], invalid["rowBgBorder"]), (4, 0))
            self.assertEqual((invalid["fieldRadius"], invalid["fieldBorder"], invalid["buttonRadius"]), (4, 1, 4))
            self.assertEqual(invalid["confirmRadii"], [4, 4])
            self.assertEqual((invalid["sliderBgRadius"], invalid["sliderHandleRadius"]), (4, 4))

    def test_cielo_theme_validates_and_matches_spec(self):
        self.assertFalse((ROOT / "themes/cielo-claro.json").exists())
        with tempfile.TemporaryDirectory() as directory:
            self.assertNotIn("windows", discover_themes(Path(directory)))
        cielo = load_theme_strict("cielo")
        self.assertEqual(cielo["base"], "#202020")
        self.assertEqual(cielo["surface"], "#2d2d2d")
        self.assertEqual(cielo["text"], "#ffffff")
        self.assertEqual(cielo["muted"], "#a1a1a1")
        self.assertEqual(cielo["accent"], "#0078d4")
        self.assertEqual(cielo["warning"], "#ffb900")
        self.assertEqual(cielo["critical"], "#e81123")
        self.assertEqual((cielo["radius"], cielo["spacing"]), (8, 8))
        self.assertEqual((cielo["font"], cielo["iconFont"]), ("Noto Sans", ""))
        self.assertEqual(cielo["shape"], {
            "switch": "pill", "controlRadius": 4, "panelRadius": 8, "borderWidth": 1, "rowStyle": "card",
        })
        self.assertEqual(cielo["light"], {
            "base": "#f3f3f3", "surface": "#ffffff", "text": "#1b1b1b", "muted": "#5d5d5d",
            "accent": "#0067c0", "warning": "#9d5d00", "critical": "#c42b1c",
        })
        self.assertTrue({"blue", "green", "orange", "pink", "purple"} <= set(cielo["namedAccents"]))
        self.assertEqual(load_theme_strict(DEFAULT_THEME)["shape"], {"switch": "square"})

    def test_theme_discovery_user_priority_and_unknown_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            config_dir = Path(directory) / "swayshell"
            user_themes = config_dir / "themes"
            user_themes.mkdir(parents=True)
            base_theme = {
                "base": "#111111", "surface": "#222222", "text": "#eeeeee", "muted": "#aaaaaa",
                "accent": "#336699", "warning": "#ffaa00", "critical": "#cc2222",
                "extraUnknown": "ignored",
                "shape": {"switch": "pill", "unknownShape": 99},
                "light": {"base": "#fafafa", "extraLight": "#000000"},
            }
            (user_themes / "mi-tema.json").write_text(json.dumps(base_theme), encoding="utf-8")
            override = {**base_theme, "accent": "#123456"}
            (user_themes / "cielo.json").write_text(json.dumps(override), encoding="utf-8")
            # Invalid filenames must be ignored by discovery.
            (user_themes / "Bad_Name.json").write_text(json.dumps(base_theme), encoding="utf-8")

            found = discover_themes(config_dir)
            self.assertEqual(found, ["catppuccin-mocha", "cielo", "mi-tema"])
            self.assertEqual(find_theme_path("cielo", config_dir), user_themes / "cielo.json")
            self.assertEqual(find_theme_path("catppuccin-mocha", config_dir), ROOT / "themes/catppuccin-mocha.json")

            loaded, active = load_theme("cielo", config_dir)
            self.assertEqual(active, "cielo")
            self.assertEqual(loaded["accent"], "#123456")
            self.assertNotIn("extraUnknown", loaded)
            self.assertNotIn("unknownShape", loaded["shape"])
            self.assertNotIn("extraLight", loaded["light"])

    def test_theme_name_validation_and_config_compatibility(self):
        for good in ("a", "cielo", "catppuccin-mocha", "tema-2", "a" * 40):
            with self.subTest(good=good):
                self.assertTrue(valid_theme_name(good))
                self.assertEqual(validate_config({"theme": {"name": good}})["theme"]["name"], good)
        for bad in ("", "Cielo", "a_b", "../etc", "a/b", "tema.json", "a" * 41, " ", "a b"):
            with self.subTest(bad=bad):
                self.assertFalse(valid_theme_name(bad))
                with self.assertLogs("swayshell.config", level="WARNING"):
                    cfg = validate_config({"theme": {"name": bad}, "bar": {"height": 30}})
                self.assertEqual(cfg["theme"], {"source": "swayshell", "name": DEFAULT_THEME})
                self.assertEqual(cfg["bar"]["height"], 30)
        for non_string in (None, True, 1, [], {}):
            with self.subTest(non_string=non_string), self.assertRaises(ConfigError):
                validate_config({"theme": {"name": non_string}})
        # Configs without theme.name preserve existing theme.source and default to catppuccin-mocha.
        self.assertEqual(validate_config({"theme": {"source": "builtin"}})["theme"],
                         {"source": "builtin", "name": DEFAULT_THEME})

    def test_oversized_symlink_and_invalid_themes_fall_back_with_warning(self):
        valid = {
            "base": "#202020", "surface": "#2d2d2d", "text": "#ffffff", "muted": "#a1a1a1",
            "accent": "#0078d4", "warning": "#ffb900", "critical": "#e81123",
        }
        with tempfile.TemporaryDirectory() as directory:
            config_dir = Path(directory) / "swayshell"
            user_themes = config_dir / "themes"
            user_themes.mkdir(parents=True)

            # File >= 64 KiB rejected and falls back to default with warning.
            oversized = {**valid, "padding": "x" * THEME_MAX_BYTES}
            (user_themes / "huge.json").write_text(json.dumps(oversized), encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_theme_strict("huge", config_dir)
            with self.assertLogs("swayshell.config", level="WARNING"):
                data, active = load_theme("huge", config_dir)
            self.assertEqual(active, DEFAULT_THEME)
            self.assertEqual(data["base"], "#e6000000")
            self.assertNotIn("huge", discover_themes(config_dir))

            # Symlinked theme file is rejected.
            real = Path(directory) / "outside.json"
            real.write_text(json.dumps(valid), encoding="utf-8")
            (user_themes / "linked.json").symlink_to(real)
            with self.assertRaises(ConfigError):
                load_theme_strict("linked", config_dir)
            with self.assertLogs("swayshell.config", level="WARNING"):
                _, active = load_theme("linked", config_dir)
            self.assertEqual(active, DEFAULT_THEME)
            self.assertNotIn("linked", discover_themes(config_dir))

            # Malformed JSON and strict field validation failures.
            (user_themes / "broken.json").write_text("{broken", encoding="utf-8")
            with self.assertLogs("swayshell.config", level="WARNING"):
                _, active = load_theme("broken", config_dir)
            self.assertEqual(active, DEFAULT_THEME)

            # Corrupt user override of default theme falls back to bundled default.
            (user_themes / f"{DEFAULT_THEME}.json").write_text('{"base": "bad"}', encoding="utf-8")
            with self.assertLogs("swayshell.config", level="WARNING"):
                data, active = load_theme(DEFAULT_THEME, config_dir)
            self.assertEqual(active, DEFAULT_THEME)
            self.assertEqual(data["base"], "#e6000000")

        invalid_payloads = (
            [],
            {k: v for k, v in valid.items() if k != "accent"},
            {**valid, "surface": "#12345678"},
            {**valid, "base": "red"},
            {**valid, "radius": -1},
            {**valid, "radius": 49},
            {**valid, "radius": True},
            {**valid, "spacing": 1},
            {**valid, "spacing": 25},
            {**valid, "barHeight": 23},
            {**valid, "barHeight": 97},
            {**valid, "barStyle": "rounded"},
            {**valid, "panelOpacity": -0.1},
            {**valid, "panelOpacity": 1.1},
            {**valid, "panelOpacity": True},
            {**valid, "font": "Bad\nFont"},
            {**valid, "iconFont": "a" * 65},
            {**valid, "shape": "pill"},
            {**valid, "shape": {"switch": "round"}},
            {**valid, "shape": {"controlRadius": 25}},
            {**valid, "shape": {"panelRadius": 33}},
            {**valid, "shape": {"borderWidth": 4}},
            {**valid, "shape": {"rowStyle": "glass"}},
            {**valid, "light": "white"},
            {**valid, "light": {"text": "invalid"}},
            {**valid, "namedAccents": {"blue": ["#112233"]}},
            {**valid, "namedAccents": {"auto": ["#112233", "#445566"]}},
            {**valid, "namedAccents": {"BAD": ["#112233", "#445566"]}},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload), self.assertRaises(ConfigError):
                validate_theme(payload)

    def test_cli_appearance_theme_lists_activates_and_rejects_invalid(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {**os.environ, "HOME": directory, "XDG_CONFIG_HOME": str(root / "config"),
                   "XDG_STATE_HOME": str(root / "state"), "XDG_RUNTIME_DIR": directory}
            for key in ("SWAYSOCK", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
                env.pop(key, None)
            config = root / "config/swayshell/config.json"
            runtime = root / "state/swayshell/resolved.json"
            user_themes = root / "config/swayshell/themes"
            user_themes.mkdir(parents=True)
            custom = {
                "base": "#101010", "surface": "#1c1c1c", "text": "#f0f0f0", "muted": "#999999",
                "accent": "#22aa88", "warning": "#ffbb00", "critical": "#ee3344",
                "barStyle": "gotas", "barHeight": 32, "panelOpacity": 0.9,
            }
            (user_themes / "mi-tema.json").write_text(json.dumps(custom), encoding="utf-8")
            (user_themes / "roto.json").write_text('{"base": "nope"}', encoding="utf-8")
            cli = [sys.executable, str(ROOT / "bin/swayshellctl")]

            def run(*args):
                return subprocess.run(  # noqa: S603 - fixed local CLI and test arguments
                    [*cli, *args], text=True, capture_output=True, timeout=10, env=env,
                )

            # List themes before activation: default theme is marked active.
            listed = run("appearance", "theme")
            self.assertEqual(listed.returncode, 0, listed.stderr)
            self.assertEqual(listed.stdout.splitlines(), [
                "* catppuccin-mocha", "  cielo", "  mi-tema",
            ])

            # Activate cielo theme.
            activate = run("appearance", "theme", "cielo")
            self.assertEqual(activate.returncode, 0, activate.stderr)
            self.assertEqual(json.loads(config.read_text())["theme"], {"name": "cielo"})
            state = json.loads(runtime.read_text())
            self.assertEqual(state["themeName"], "cielo")
            self.assertEqual(state["theme"]["accent"], "#0078d4")
            self.assertEqual(state["theme"]["shape"]["switch"], "pill")

            # Listing now marks cielo active.
            listed = run("appearance", "theme")
            self.assertEqual(listed.returncode, 0, listed.stderr)
            self.assertEqual(listed.stdout.splitlines(), [
                "  catppuccin-mocha", "* cielo", "  mi-tema",
            ])

            # Changing theme.source preserves theme.name.
            source_change = run("appearance", "theme.source", "builtin")
            self.assertEqual(source_change.returncode, 0, source_change.stderr)
            self.assertEqual(json.loads(config.read_text())["theme"],
                             {"name": "cielo", "source": "builtin"})

            # Theme optional barStyle/barHeight/panelOpacity apply when not overridden in config.
            custom_result = run("appearance", "theme", "mi-tema")
            self.assertEqual(custom_result.returncode, 0, custom_result.stderr)
            custom_state = json.loads(runtime.read_text())
            self.assertEqual(custom_state["themeName"], "mi-tema")
            self.assertEqual(custom_state["bar"]["style"], "gotas")
            self.assertEqual(custom_state["bar"]["height"], 32)
            self.assertAlmostEqual(custom_state["bar"]["panelOpacity"], 0.9)

            # Reject unknown, invalid-name, or broken theme without altering config/runtime.
            before = (config.read_bytes(), runtime.read_bytes())
            for bad in ("no-existe", "BAD_NAME", "../etc", "roto"):
                with self.subTest(bad=bad):
                    rejected = run("appearance", "theme", bad)
                    self.assertNotEqual(rejected.returncode, 0)
                    self.assertEqual((config.read_bytes(), runtime.read_bytes()), before)

            # Missing value for non-theme appearance key still fails argparse.
            missing_val = run("appearance", "accent")
            self.assertEqual(missing_val.returncode, 2)

            # Applying a config with a missing theme falls back to default with warning.
            config.write_text(json.dumps({"version": 1, "theme": {"name": "desaparecido"}}), encoding="utf-8")
            applied = run("apply")
            self.assertEqual(applied.returncode, 0, applied.stderr)
            self.assertIn("desaparecido", applied.stderr)
            fallback_state = json.loads(runtime.read_text())
            self.assertEqual(fallback_state["themeName"], DEFAULT_THEME)
            self.assertEqual(fallback_state["theme"]["base"], "#e6000000")

    @unittest.skipUnless(shutil.which("node"), "node requerido para validar parseTheme en Resolved.js")
    def test_resolved_js_parses_themes_and_sanitizes_theme_name(self):
        script = r"""
            const assert = require('node:assert/strict');
            const fs = require('node:fs');
            const vm = require('node:vm');
            const [resolvedPath, cieloPath, defaultPath] = process.argv.slice(1);
            const context = vm.createContext({});
            vm.runInContext(fs.readFileSync(resolvedPath, 'utf8'), context);
            const clean = value => JSON.parse(JSON.stringify(value));

            const cielo = clean(context.parseTheme(fs.readFileSync(cieloPath, 'utf8')));
            assert.equal(cielo.base, '#202020');
            assert.equal(cielo.accent, '#0078d4');
            assert.equal(cielo.font, 'Noto Sans');
            assert.equal(cielo.iconFont, '');
            assert.deepEqual(cielo.shape, {switch: 'pill', controlRadius: 4, panelRadius: 8, borderWidth: 1, rowStyle: 'card'});
            assert.equal(cielo.light.base, '#f3f3f3');

            const def = clean(context.parseTheme(fs.readFileSync(defaultPath, 'utf8')));
            assert.equal(def.base, '#e6000000');

            // Unknown keys ignored; oversized or malformed rejected.
            const withExtra = JSON.parse(fs.readFileSync(cieloPath, 'utf8'));
            withExtra.unknownField = 'ignored';
            const parsedExtra = clean(context.parseTheme(JSON.stringify(withExtra)));
            assert.equal('unknownField' in parsedExtra, false);
            assert.equal(context.parseTheme(' '.repeat(65536)), null);
            assert.equal(context.parseTheme('{"base":"#202020"}'), null);
            assert.equal(context.validThemeName('cielo'), true);
            assert.equal(context.validThemeName('Bad_Name'), false);

            // sanitize keeps valid themeName and falls back invalid themeName.
            const baseRuntime = {
                version: 1, revision: 'r1', lang: 'es', theme: cielo, themeName: 'cielo',
                bar: {position: 'top', height: 26, margin: 4, look: 'swayshell', style: 'plano',
                      iconSet: 'auto', iconFont: '', panelMode: 'dark', accent: 'blue'},
                layout: {left: [], 'center-left': [], center: [], 'center-right': [], right: []},
                modules: {}
            };
            assert.equal(context.sanitize(baseRuntime).themeName, 'cielo');
            assert.equal(context.sanitize({...baseRuntime, themeName: '../bad'}).themeName, 'catppuccin-mocha');
            assert.equal(context.sanitize({...baseRuntime, themeName: 123}), null);
        """
        result = subprocess.run(  # noqa: S603 - resolved node, local Resolved.js validation
            [shutil.which("node"), "-e", script,
             str(ROOT / "shell/core/Resolved.js"),
             str(ROOT / "themes/cielo.json"),
             str(ROOT / "themes/catppuccin-mocha.json")],
            text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(QS, "quickshell requerido para probar cambio de tema y palette.json")
    def test_quickshell_theme_name_switches_to_cielo_and_keeps_palette_overrides(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root / "swayshell").mkdir()
            (root / "swayshell/palette.json").write_text('{"accent":"#123456"}', encoding="utf-8")
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    Timer {
        property int ticks: 0
        interval: 40
        repeat: true
        running: true
        onTriggered: {
            if (++ticks > 80) {
                console.error("TIMEOUT " + Theme.accent.toString());
                Qt.exit(1);
                return;
            }
            if (Theme.accent.toString() !== "#123456")
                return;
            stop();
            Theme.themeName = "cielo";
            const overridden = {base: Theme.base.toString(), accent: Theme.accent.toString()};
            Theme.source = "builtin";
            const dark = {
                base: Theme.base.toString(), surface: Theme.surface.toString(),
                accent: Theme.accent.toString(), font: Theme.fontFamily,
                switchShape: Theme.switchShape, controlRadius: Theme.controlRadius,
                panelRadius: Theme.panelRadius, rowStyle: Theme.rowStyle
            };
            Theme.panelMode = "light";
            const light = {base: Theme.base.toString(), accent: Theme.accent.toString()};
            console.log("CIELO " + JSON.stringify({dark, light, overridden}));
            Qt.quit();
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved quickshell, fixed local QML test
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, capture_output=True, text=True, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)
            data = json.loads(next(line.split("CIELO ", 1)[1]
                                   for line in output.splitlines() if "CIELO " in line))
            self.assertEqual(data["dark"], {
                "base": "#202020", "surface": "#2d2d2d", "accent": "#0078d4", "font": "Noto Sans",
                "switchShape": "pill", "controlRadius": 4, "panelRadius": 8, "rowStyle": "card",
            })
            self.assertEqual(data["light"], {"base": "#f3f3f3", "accent": "#0067c0"})
            self.assertEqual(data["overridden"], {"base": "#202020", "accent": "#123456"})
