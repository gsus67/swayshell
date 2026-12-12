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
from swayshell.config import ConfigError, load_json, parse_palette_toml, validate_config


class ThemeTests(unittest.TestCase):
    def test_theme_source_and_bar_background_validation(self):
        defaults = validate_config(load_json(ROOT / "config/config.default.json"))
        self.assertEqual(validate_config({}, defaults)["theme"], {"source": "swayshell"})
        for source in ("swayshell", "builtin", "omarchy"):
            self.assertEqual(validate_config({"theme": {"source": source}})["theme"]["source"], source)
        self.assertEqual(validate_config({"theme": "catppuccin-mocha"})["theme"], {"source": "swayshell"})
        for mode in ("transparent", "glass", "solid"):
            for color in ("auto", "black", "#aBc012"):
                background = {"mode": mode, "color": color}
                config = validate_config({"bar": {"background": background}}, defaults)
                self.assertEqual(config["bar"]["background"], background)
        for raw in ({"theme": {"source": "../omarchy"}}, {"theme": {"source": None}},
                    {"bar": {"background": None}}, {"bar": {"background": {"mode": "blur"}}},
                    {"bar": {"background": {"color": "#aabbcc\nexec id"}}},
                    {"bar": {"background": {"color": "#aabbccff"}}},
                    {"bar": {"background": {"color": True}}},
                    {"bar": {"groups": [["clock"], ["clock"]]}}, {"bar": {"groups": [[]]}}):
            with self.subTest(raw=raw), self.assertRaises(ConfigError):
                validate_config(raw, defaults)

    def test_minimal_toml_parser(self):
        self.assertEqual(parse_palette_toml('  # comment\r\naccent = "#aaBBcc" # tone\r\ncolor0 = \'#123456\''),
                         {"accent": "#aaBBcc", "color0": "#123456"})
        for value in ('accent = "#abcdef"\naccent = "#123456"', '[palette]\naccent = "#abcdef"',
                      'accent = "#abcd"', 'accent = "#aabbcc"; exec id', 'accent = 5'):
            with self.subTest(value=value):
                self.assertEqual(parse_palette_toml(value), {})

    def test_sway_client_colors_validate_every_argument(self):
        commands = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))["client_colors"]
        palette = {key: "#abcdef" for key in ("base", "surface", "text", "muted", "accent", "critical")}
        focused = commands({**palette, "accent": "#aB1234"})[0]
        self.assertEqual(focused, b"client.focused #aB1234 #abcdef #abcdef #aB1234 #aB1234")
        for key in palette:
            for value in ("#abcdef\n", "#abcdef00", "#abcdef; exec id", "#xyzxyz", 1):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    commands({**palette, key: value})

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
            omarchy = root / ".config/omarchy/current/theme/colors.toml"
            omarchy.parent.mkdir(parents=True)
            omarchy.write_text('background = "#765432"\naccent = "#893425"\n')
            next_theme = omarchy.parent.with_name("next-theme")
            next_theme.mkdir()
            (next_theme / "colors.toml").write_text('accent = "#123987"\n')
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

    Process {
        id: swapTheme
        command: ["python3", "-c",
            "from pathlib import Path; import sys; root = Path(sys.argv[1]); "
            + "(root / 'theme').rename(root / 'old-theme'); (root / 'next-theme').rename(root / 'theme'); "
            + "(root / 'theme.name').write_text('next')",
            Theme.home + "/.config/omarchy/current"]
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
                Theme.accentChoice = "auto";
                Theme.source = "omarchy";
                step = 3;
            } else if (step === 3 && Theme.base.toString() === "#765432") {
                console.log("OMARCHY " + Theme.accent.toString());
                swapTheme.running = true;
                step = 4;
            } else if (step === 4 && Theme.accent.toString() === "#123987") {
                console.log("SWAP " + Theme.base.toString());
                Theme.source = "swayshell";
                step = 5;
            } else if (step === 5 && Theme.accent.toString() !== "#123987") {
                console.log("LOCAL " + Theme.accent.toString());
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
                for label in ("GLASS", "SOLID", "CLEAR", "FALLBACK", "INVALID", "OMARCHY", "SWAP", "LOCAL"):
                    if f"{label} " in line:
                        outputs[label] = line.split(f"{label} ", 1)[1]
            self.assertEqual(set(outputs), {"GLASS", "SOLID", "CLEAR", "FALLBACK", "INVALID", "OMARCHY", "SWAP", "LOCAL"}, output)
            self.assertEqual(json.loads(outputs["GLASS"]), ["#80234567", False, 13, "DejaVu Sans", "#aabbcc"])
            self.assertEqual(json.loads(outputs["SOLID"]), ["#000000", True, 0])
            self.assertEqual((outputs["CLEAR"], outputs["FALLBACK"], outputs["OMARCHY"]), ("0", "#a6e3a1", "#893425"))
            self.assertEqual(outputs["SWAP"], "#e6000000")
            self.assertEqual(outputs["INVALID"], outputs["LOCAL"])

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
