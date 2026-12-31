import json
import math
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from itertools import combinations, pairwise
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT / "lib"))
from tests.unit.probe_process import run_in_group

from swayshell.config import (
    DEFAULT_THEME,
    THEME_MAX_BYTES,
    ConfigError,
    discover_themes,
    find_theme_path,
    load_json,
    load_theme,
    load_theme_strict,
    valid_theme_name,
    validate_config,
    validate_theme,
)


class ThemeTests(unittest.TestCase):
    def test_theme_source_and_bar_background_validation(self):
        defaults = validate_config(load_json(ROOT / "config/config.default.json"))
        self.assertEqual(validate_config({}, defaults)["theme"], {"source": "swayshell", "name": "retro-terminal"})
        for source in ("swayshell", "builtin"):
            self.assertEqual(validate_config({"theme": {"source": source}})["theme"]["source"], source)
        self.assertEqual(validate_config({"theme": "retro-terminal"})["theme"],
                         {"source": "swayshell", "name": "retro-terminal"})
        for mode in ("auto", "transparent", "glass", "solid"):
            for color in ("auto", "black", "#aBc012"):
                background = {"mode": mode, "color": color}
                config = validate_config({"bar": {"background": background}}, defaults)
                self.assertEqual(config["bar"]["background"], background)
                self.assertEqual(config["panels"], {"background": {"mode": "auto"}, "startMenuPosition": "button",
                                                    "animation": True})
            panels = {"background": {"mode": mode}}
            self.assertEqual(validate_config({"panels": panels}, defaults)["panels"],
                             {**panels, "startMenuPosition": "button", "animation": True})
        for raw in ({"theme": {"source": None}}, {"bar": {"background": None}},
                    {"bar": {"background": {"mode": "blur"}}},
                    {"bar": {"background": {"color": "#aabbcc\nexec id"}}},
                    {"bar": {"background": {"color": "#aabbccff"}}},
                    {"bar": {"background": {"color": True}}},
                    {"bar": {"groups": [["clock"], ["clock"]]}}, {"bar": {"groups": [[]]}},
                    {"panels": None}, {"panels": {"background": {"mode": "blur"}}}):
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

    def test_sway_refresh_adds_utility_and_panel_appearance_rules(self):
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        rule = b'for_window [app_id="^swayshell-(task-manager|system-information)$"] floating enable'
        border = b'for_window [app_id="^swayshell-(maintenance-[a-z-]+|task-manager|system-information)$"] border csd'
        legacy_border = b'for_window [app_id="^swayshell-(task-manager|system-information)$"] border pixel'
        legacy_maintenance = b'for_window [app_id="^swayshell-maintenance$"] floating enable'
        before = b"\n".join((legacy_border, autostart["BEGIN"], legacy_maintenance, legacy_border, autostart["END"], b""))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config"
            path.write_bytes(before)
            refresh = autostart["update_client_colors"]
            colors = [b"client.focused #abcdef #abcdef #abcdef #abcdef #abcdef"]
            fresh = autostart["with_block"](b"", Path("keys"), colors, [], bindings=[])
            self.assertIn(rule + b"\n" + border + b"\n", fresh)
            self.assertNotIn(b"layer_effects", fresh)
            refresh(path, colors)
            refresh(path, colors)
            expected = b"\n".join((legacy_border, autostart["BEGIN"], autostart["FLOAT_ABOUT"], autostart["FLOAT_MAINTENANCE"],
                                  autostart["END"], b""))
            self.assertEqual(path.read_bytes(), expected.replace(autostart["END"], b"\n".join((
                rule, border, autostart["TILE_WINDOWS_VM"], autostart["TILE_WINDOWS_VM_X11"], *colors,
                autostart["END"],
            ))))

    def test_sway_refresh_removes_the_panel_effects_of_earlier_releases(self):
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        colors = [b"client.focused #abcdef #abcdef #abcdef #abcdef #abcdef"]
        for old in autostart["LEGACY_PANEL_EFFECTS"]:
            with self.subTest(old=old), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "config"
                path.write_bytes(b"\n".join((autostart["BEGIN"], old, autostart["END"], b"")))
                autostart["update_client_colors"](path, colors)
                updated = path.read_bytes()
                self.assertNotIn(b"layer_effects", updated)
                self.assertNotIn(b"blur", updated)
                self.assertIn(autostart["FLOAT_ABOUT"], updated)

    def test_sway_refresh_keeps_the_colors_where_the_installer_wrote_them(self):
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        old = [b"client.focused #111111 #111111 #111111 #111111 #111111",
               b"client.urgent #222222 #222222 #222222 #222222 #222222"]
        new = [b"client.focused #abcdef #abcdef #abcdef #abcdef #abcdef",
               b"client.urgent #fedcba #fedcba #fedcba #fedcba #fedcba"]
        wallpaper = [b"# swayshell default wallpaper", b"output * bg #000000 solid_color"]
        for legacy in (None, *autostart["LEGACY_PANEL_EFFECTS"]):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "config"
                clean = autostart["with_block"](b"set $mod Mod4\n", Path("keys"), old, wallpaper, bindings=[])
                expected = autostart["with_block"](b"set $mod Mod4\n", Path("keys"), new, wallpaper, bindings=[])
                end = clean.index(autostart["END"])
                path.write_bytes(clean if legacy is None else clean[:end] + legacy + b"\n" + clean[end:])
                autostart["update_client_colors"](path, new)
                self.assertEqual(path.read_bytes(), expected)
                autostart["update_client_colors"](path, new)
                self.assertEqual(path.read_bytes(), expected)

    def test_terminal_overrides_use_theme_and_valid_foot_options(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node requerido")
        source = ROOT / "shell/core/ThemedTerminal.js"
        script = """
const fs = require('node:fs');
const vm = require('node:vm');
const terminal = vm.createContext({});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8').replace(/^\\.pragma library/, ''), terminal);
const theme = {base: '#101820', surface: '#202830', text: '#f4f2ed', muted: '#aaaaaa', accent: '#efcc40',
    accentText: '#121212', warning: '#fdbe40', critical: '#fc6060', panelAlpha: 0.8,
    spacing: 7, rowHeight: 28, fontFamily: 'DejaVu Sans Mono', bodyFontSize: 14};
console.log(JSON.stringify({
    information: terminal.systemInformation(theme, 'System information'),
    tasks: terminal.command('swayshell-task-manager', 'Task Manager', {...theme, panelAlpha: 0.72}),
    maintenance: terminal.command('swayshell-maintenance-install', 'Install', theme),
}));
"""
        result = subprocess.run(  # noqa: S603 - resolved Node and fixed local test script
            [node, "-e", script, str(source)], capture_output=True, text=True, timeout=10, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        commands = json.loads(result.stdout)
        program, *args = commands["information"]
        self.assertIn("colors-dark.alpha=0.72", commands["tasks"])
        self.assertFalse(any(option.startswith("colors-dark.alpha=") for option in commands["maintenance"]))
        self.assertEqual(program, "/usr/bin/foot")
        self.assertEqual(args[:6], ["-a", "swayshell-system-information", "-T", "System information",
                                    "-f", "DejaVu Sans Mono:pixelsize=14"])
        overrides = {value for flag, value in pairwise(args) if flag == "-o"}
        self.assertTrue({"locked-title=yes", "csd.preferred=client", "csd.size=28", "csd.button-width=28",
                         "csd.hide-when-maximized=no", "csd.color=ff202830", "csd.button-color=fff4f2ed",
                         "csd.button-close-color=ff101820", "pad=7x7",
                         "colors-dark.cursor=121212 efcc40", "colors-dark.selection-foreground=121212",
                         "colors-dark.selection-background=efcc40", "colors-dark.alpha=0.8"}.issubset(overrides), overrides)
        foot = shutil.which("foot")
        if foot:
            checked = subprocess.run(  # noqa: S603 - resolved foot, validating the generated argv only
                [foot, "--check-config", "--config=/dev/null", *args],
                capture_output=True, text=True, timeout=10, check=False,
            )
            self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_each_bundled_theme_names_a_bundled_wallpaper(self):
        for path in sorted((ROOT / "themes").glob("*.json")):
            with self.subTest(theme=path.stem):
                wallpaper = validate_theme(load_json(path))["wallpaper"]
                self.assertTrue((ROOT / "assets/wallpapers" / wallpaper).is_file())

    def test_theme_wallpaper_is_a_bundled_file_name(self):
        theme = load_json(ROOT / "themes" / f"{DEFAULT_THEME}.json")
        for value in ("/etc/x.png", "../x.png", "x.png; exec id", "x.png\n", "x.svg", 1, None):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                validate_theme({**theme, "wallpaper": value})

    def test_a_theme_without_its_own_picture_shows_the_default_image(self):
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        line, image = autostart["default_desktop_line"], autostart["DEFAULT_IMAGE"]
        self.assertEqual(autostart["theme_wallpaper"]({"wallpaper": "missing.png"}), line(image))
        with tempfile.TemporaryDirectory() as directory:
            config_dir = Path(directory) / "swayshell"
            (config_dir / "themes").mkdir(parents=True)
            custom = load_json(ROOT / "themes" / f"{DEFAULT_THEME}.json")
            del custom["wallpaper"]
            (config_dir / "themes/mi-tema.json").write_text(json.dumps(custom), encoding="utf-8")
            (config_dir / "config.json").write_text(json.dumps(
                {"version": 1, "theme": {"source": "builtin", "name": "mi-tema"}}), encoding="utf-8")
            palette = autostart["sway_palette"](config_dir)
        # The bundled theme that fills the gaps must not lend its picture.
        self.assertNotIn("wallpaper", palette)
        self.assertEqual(autostart["theme_wallpaper"](palette), line(image))

    def test_installing_writes_the_wallpaper_of_the_theme_in_use(self):
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        line, image = autostart["default_desktop_line"], autostart["DEFAULT_IMAGE"]
        with tempfile.TemporaryDirectory() as directory:
            path, config_dir = Path(directory) / "config", Path(directory) / "swayshell"
            config_dir.mkdir()
            path.write_bytes(b"set $mod Mod4\n")
            (config_dir / "config.json").write_text(json.dumps({"version": 1, "theme": "eleven"}), encoding="utf-8")

            autostart["update"](path, uninstall=False, dry_run=False, keybindings=config_dir / "keybindings.conf")

            self.assertIn(line(image.with_name("eleven-horizon.png")), path.read_bytes().splitlines())

    def test_theme_change_replaces_only_the_default_wallpaper(self):
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        begin, end, marker = autostart["BEGIN"], autostart["END"], autostart["DEFAULT_WALLPAPER"]
        old, new, own = b"output * bg /a.png fill", b"output * bg /b.png fill", b"output * bg /own.png fill"
        cases = {
            "default": (b"", [marker, old], True, new),
            "picture chosen by the user": (b"", [marker, old, own], False, new),
            "wallpaper outside the block": (own + b"\n", [marker, old], False, new),
            "block without the marker": (b"", [own], False, own),
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config"
            for name, (outside, block, shown, expected) in cases.items():
                with self.subTest(case=name):
                    path.write_bytes(outside + b"\n".join((begin, *block, end, b"")))
                    effective = autostart["update_client_colors"](path, [], wallpaper=new)
                    lines = path.read_bytes().splitlines()
                    self.assertIn(expected, lines)
                    self.assertEqual(own in lines, own in block or own in outside)
                    self.assertEqual(new in effective, shown)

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
                "panelMode": "light",
                "namedAccents": {"coral": ["#ff5533", "#cc2200"]},
            }
            (user_themes / "mi-tema.json").write_text(json.dumps(custom), encoding="utf-8")
            for mode, expected in (("dark", "#ff5533"), ("light", "#cc2200"), ("auto", "#cc2200")):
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
                                                       Theme.barRadius, Theme.barFontFamily, Theme.accent.toString(),
                                                       Theme.barBackground.a, Theme.barContrastLimit]));
                Theme.barStyle = "plano";
                Theme.background = {mode: "solid", color: "black"};
                console.log("SOLID " + JSON.stringify([Theme.barBackground.toString(), Theme.flatBar, Theme.barBorderWidth]));
                Theme.background = {mode: "transparent", color: "#112233"};
                console.log("CLEAR " + JSON.stringify([Theme.barBackground.a, Theme.barContrastLimit]));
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
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            outputs = {}
            for line in output.splitlines():
                for label in ("GLASS", "SOLID", "CLEAR", "FALLBACK", "INVALID", "LOCAL", "BUILTIN"):
                    if f"{label} " in line:
                        outputs[label] = line.split(f"{label} ", 1)[1]
            self.assertEqual(set(outputs), {"GLASS", "SOLID", "CLEAR", "FALLBACK", "INVALID", "LOCAL", "BUILTIN"}, output)
            # The bar keeps only the glass its colors can read through (Theme.barContrastLimit, tested apart):
            # the default levels (40 % glass, 70 % transparent) are cut to that limit.
            glass = json.loads(outputs["GLASS"])
            self.assertEqual(glass[1:5], [False, 13, "DejaVu Sans", "#aabbcc"])
            # Qt writes #RRGGBB for a fully opaque color and #AARRGGBB otherwise: the color is the base either way.
            self.assertEqual(glass[0][-6:], "234567")
            self.assertTrue(0 <= glass[6] <= 100)
            self.assertAlmostEqual(glass[5], 1 - min(40, glass[6]) / 100, places=3)
            self.assertEqual(json.loads(outputs["SOLID"]), ["#000000", True, 0])
            clear_alpha, clear_limit = json.loads(outputs["CLEAR"])
            self.assertTrue(0 <= clear_limit <= 100)
            self.assertAlmostEqual(clear_alpha, 1 - min(70, clear_limit) / 100, places=3)
            self.assertEqual((outputs["FALLBACK"], outputs["LOCAL"]), ("#a7e3a0", "#765432"))
            self.assertEqual(outputs["INVALID"], outputs["BUILTIN"])

    def test_named_accents_keep_colors_in_theme(self):
        palette = json.loads((ROOT / "themes/retro-terminal.json").read_text())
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

    def test_bar_position_defaults_to_top_and_rejects_unknown_edges(self):
        defaults = load_json(ROOT / "config/config.default.json")
        self.assertEqual(validate_config({})["bar"]["position"], "top")
        self.assertEqual(validate_config({}, defaults)["bar"]["position"], "top")
        for position in ("diagonal", "RIGHT", "", None, [], 1):
            with self.subTest(position=position), self.assertRaisesRegex(ConfigError, "bar.position"):
                validate_config({"bar": {"position": position}}, defaults)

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
                return run_in_group(
                    [*cli, *args], timeout=10, env=env,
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
            for position in ("right", "left", "top", "bottom"):
                with self.subTest(position=position):
                    result = run("appearance", "position", position)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(config.read_text()), {"bar": {**expected, "position": position}})
                    self.assertEqual(json.loads(runtime.read_text())["bar"]["position"], position)
            before = (config.read_bytes(), runtime.read_bytes())
            self.assertEqual(run("appearance", "position", "diagonal").returncode, 1)
            self.assertEqual((config.read_bytes(), runtime.read_bytes()), before)

    @unittest.skipUnless(shutil.which("node"), "node requerido para evaluar el alfa de los fondos")
    def test_panel_background_and_control_fills_use_the_effective_level(self):
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        limit = re.search(r"function transparencyLimit\(mode: string, panel: bool\): int (\{[^}]+\})", theme)
        percent = re.search(r"(function transparencyPercent\([^}]+\})", theme)
        alpha = re.search(r"property real panelAlpha:\s*(1 - transparencyPercent\([^)]*\) / 100)", theme)
        expressions = {
            key: re.search(rf"property color {key}:\s*(Qt\.rgba\([^)]*\))", theme)[1]
            for key in ("panelBackground", "surfaceGlass", "accentGlass")
        }
        self.assertIsNotNone(limit)
        self.assertIsNotNone(percent)
        self.assertIsNotNone(alpha)
        cases = [
            {"mode": "solid", "level": 100, "legacy": 0, "alpha": 1},
            {"mode": "glass", "level": "auto", "legacy": 0, "alpha": 0.8},
            {"mode": "transparent", "level": "auto", "legacy": 0, "alpha": 0.72},
            {"mode": "glass", "level": 0, "legacy": 0, "alpha": 1},
            {"mode": "glass", "level": 100, "legacy": 1, "alpha": 0.75},
            {"mode": "transparent", "level": 100, "legacy": 1, "alpha": 0.68},
            {"mode": "transparent", "level": 25, "legacy": 1, "alpha": 0.75},
            {"mode": "glass", "legacy": 0, "alpha": 0.75},
            {"mode": "transparent", "legacy": 0.5, "alpha": 0.68},
            {"mode": "glass", "level": "auto", "legacy": 0, "alpha": 0.84, "crystal": True},
            {"mode": "glass", "level": 25, "legacy": 1, "alpha": 0.75, "crystal": True},
            {"mode": "transparent", "level": "auto", "legacy": 0, "alpha": 0.72, "crystal": True},
        ]
        colors = {name: dict(zip(("r", "g", "b"), values))
                  for name, values in (("base", (0.1, 0.2, 0.3)), ("surface", (0.2, 0.3, 0.4)),
                                       ("accent", (0.3, 0.4, 0.5)))}
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local expression evaluator
            [shutil.which("node"), "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const {functions, expressions, alpha, colors, cases} = JSON.parse(fs.readFileSync(0, 'utf8'));
                const Qt = {rgba: (r, g, b, a) => ({r, g, b, a})};
                const results = cases.map(({mode, level, legacy, crystal = false}) => {
                    const ctx = vm.createContext({Qt, ...colors, effectivePanelBackgroundMode: mode,
                                                  panelTransparency: level, panelOpacity: legacy, crystal,
                                                  glassContrastLimit: 100, barContrastLimit: 100});
                    vm.runInContext(functions, ctx);
                    ctx.panelAlpha = vm.runInContext(alpha, ctx);
                    return Object.values(expressions).map(expression => vm.runInContext(expression, ctx));
                });
                console.log(JSON.stringify(results));
            """],
            input=json.dumps({"functions": f"function transparencyLimit(mode, panel) {limit[1]}\n{percent[1]}",
                              "expressions": expressions, "alpha": alpha[1], "colors": colors, "cases": cases}),
            text=True, capture_output=True, check=True, timeout=60,
        )
        for case, fills in zip(cases, json.loads(result.stdout)):
            with self.subTest(case=case):
                for color, fill in zip(colors.values(), fills):
                    self.assertEqual({key: fill[key] for key in color}, color)
                    self.assertAlmostEqual(fill["a"], case["alpha"])

    def test_network_and_quick_settings_sizes_use_theme(self):
        expected = {
            "modules/audio/Panel.qml": ("audioPanelWidth", "audioPanelMaxHeight", "audioMarkerSize"),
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
            islandAlpha: island.color.a,
            limit: Theme.barContrastLimit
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
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=10,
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
            # Without blur the bar keeps only the glass its colors can read through (Theme.barContrastLimit,
            # proven apart): the level a mode asks for (40 % glass, 70 % transparent) is cut to that limit.
            # Qt writes #RRGGBB when the alpha is 1 and #AARRGGBB otherwise, so the color and the alpha are
            # checked apart.
            for state in states[2:]:
                self.assertTrue(0 <= state["limit"] <= 100)

            def alpha(state, asked):
                return 1 - min(asked, state["limit"]) / 100

            self.assertEqual(states[2]["islandColor"][-6:], "224466")
            self.assertAlmostEqual(states[2]["islandAlpha"], alpha(states[2], 40), places=3)
            self.assertAlmostEqual(states[3]["islandAlpha"], alpha(states[3], 70), places=3)
            # plano + glass / transparent black
            self.assertIs(states[4]["stripVisible"], True)
            self.assertEqual(states[4]["stripColor"][-6:], "000000")
            self.assertAlmostEqual(states[4]["stripAlpha"], alpha(states[4], 40), places=3)
            self.assertEqual(states[4]["islandAlpha"], 0)
            self.assertIs(states[5]["stripVisible"], True)
            self.assertAlmostEqual(states[5]["stripAlpha"], alpha(states[5], 70), places=3)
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
            barAlpha: Theme.barBackground.a,
            panelLimit: Theme.glassContrastLimit,
            barLimit: Theme.barContrastLimit,
            ink: String(Theme.text),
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
            Theme.palette = {base: "#224466", barBackgroundMode: "glass", panelMode: "light",
                light: {base: "#f3f3f3", text: "#1b1b1b"}};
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
                ["light", {mode: "transparent", color: "auto"}, 0.5],
                ["dark", {mode: "transparent", color: "auto"}, 1.0, "solid"],
                ["dark", {mode: "solid", color: "auto"}, 1.0, "transparent"],
                ["dark", {mode: "auto", color: "auto"}, 1.0],
                ["light", {mode: "solid", color: "auto"}, 1.0, "glass"],
                ["auto", {mode: "solid", color: "auto"}, 1.0, "transparent"]
            ]) {
                Theme.panelMode = step[0];
                Theme.background = step[1];
                Theme.panelOpacity = step[2];
                Theme.panelBackgroundMode = step[3] ?? "auto";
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
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)
            states = json.loads(next(line.split("PANEL_STATES ", 1)[1]
                                     for line in output.splitlines() if "PANEL_STATES " in line))
            # The alpha each mode asks for. Without blur the glass is cut to what the colors keep readable
            # (Theme.glassContrastLimit for the panels, Theme.barContrastLimit for the bar; both are proven
            # apart): the level asked for (100 - alpha, in percent) never goes past that limit.
            expected = (1, 1, 1, 1, 0.8, 0.75, 0.72, 0.68, 1, 1, 0.75, 0.68,
                        1, 0.72, 0.8, 0.8, 0.72)
            self.assertEqual(len(states), len(expected))
            for index, (state, asked) in enumerate(zip(states, expected)):
                self.assertTrue(0 <= state["panelLimit"] <= 32 and 0 <= state["barLimit"] <= 100)
                alpha = 1 - min(round((1 - asked) * 100), state["panelLimit"]) / 100
                with self.subTest(index=index, asked=asked, limit=state["panelLimit"]):
                    self.assertAlmostEqual(state["panelAlpha"], alpha, places=6)
                    self.assertAlmostEqual(state["a"], alpha, places=3)
                    self.assertAlmostEqual(state["r"], state["baseR"], places=3)
                    self.assertAlmostEqual(state["g"], state["baseG"], places=3)
                    self.assertAlmostEqual(state["b"], state["baseB"], places=3)
            for state, asked in zip(states[12:15], (0.3, 1, 0.6)):
                self.assertAlmostEqual(state["barAlpha"],
                                       1 - min(round((1 - asked) * 100), state["barLimit"]) / 100, places=3)
            for state in states[15:]:
                self.assertEqual(state["ink"], "#1b1b1b")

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
            ListRow { id: card; width: 200; label: "Tarjeta"; switchVisible: true; switchChecked: true }
            IconButton { id: panelSelected; label: "Cableado"; icon: "E"; highlighted: true }
            IconButton { id: barSelected; label: "1"; icon: "E"; compact: true; highlighted: true }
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

    function foreground(button) {
        const glyph = findByName(button, "glyph");
        const caption = findByName(button, "caption");
        return [button.opacity, button.border.color.a, glyph.opacity, glyph.color.a,
            caption.opacity, caption.color.a];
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
            barBtnA: barSelected.color.a,
            barA: Theme.barBackground.a,
            panelA: Theme.panelBackground.a,
            panelLimit: Theme.glassContrastLimit,
            barLimit: Theme.barContrastLimit,
            barForeground: foreground(barSelected),
            panelForeground: foreground(panelSelected),
            fieldBorderAlpha: field.border.color.a,
            cardFill: findByName(card, "rowBackground").color.a,
            cardBorder: findByName(card, "rowBackground").border.color.a,
            switchFill: findByName(card, "switchTrack").color.a
        };
    }

    Timer {
        interval: 50
        running: true
        onTriggered: {
            try {
                Theme.barLook = "catppuccin";
                Theme.palette = {
                    base: "#224466", surface: "#112233", accent: "#4488cc",
                    shape: {rowStyle: "card"},
                    light: {base: "#f3f3f3", surface: "#ffffff", accent: "#0067c0"}
                };
                const states = [];
                for (const step of [
                    ["dark", null, 1.0],
                    ["dark", {mode: "solid", color: "auto"}, 1.0],
                    ["dark", {mode: "glass", color: "auto"}, 1.0],
                    ["dark", {mode: "transparent", color: "auto"}, 1.0],
                    ["light", {mode: "solid", color: "auto"}, 1.0],
                    ["light", {mode: "glass", color: "auto"}, 1.0],
                    ["light", {mode: "transparent", color: "auto"}, 1.0]
                ]) {
                    Theme.panelMode = step[0];
                    Theme.background = step[1];
                    Theme.panelOpacity = step[2];
                    states.push(snapshot());
                }
                console.log("GLASS_STATES " + JSON.stringify(states));
                Theme.background = {mode: "transparent", color: "black", transparency: 100};
                Theme.panelBackgroundMode = "glass";
                Theme.panelTransparency = 100;
                const clearBar = snapshot();
                Theme.background = {mode: "glass", color: "black", transparency: 0};
                Theme.panelBackgroundMode = "transparent";
                const clearPanels = snapshot();
                console.log("INDEPENDENT " + JSON.stringify([clearBar, clearPanels]));
            } finally {
                Qt.quit();
            }
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)
            clear_bar, clear_panels = json.loads(next(line.split("INDEPENDENT ", 1)[1]
                                                       for line in output.splitlines() if "INDEPENDENT " in line))
            for state in (clear_bar, clear_panels):
                self.assertEqual(state["barForeground"], [1] * 6)
                self.assertEqual(state["panelForeground"], [1] * 6)
                self.assertEqual(state["fieldBorderAlpha"], 1)
                self.assertEqual(state["cardBorder"], 1)
            # A level asked for (100 %) is cut to the limit of what the colors keep readable without blur:
            # the panels to Theme.glassContrastLimit (25 % glass at most, 32 % transparent), the bar to
            # Theme.barContrastLimit (100 % transparent at most). Both limits are proven apart.
            for state in (clear_bar, clear_panels):
                self.assertTrue(0 <= state["panelLimit"] <= 32 and 0 <= state["barLimit"] <= 100)
            bar_alpha = 1 - clear_bar["barLimit"] / 100
            self.assertAlmostEqual(clear_bar["barA"], bar_alpha, places=3)
            self.assertAlmostEqual(clear_bar["barBtnA"], bar_alpha, places=3)
            glass_alpha = 1 - min(25, clear_bar["panelLimit"]) / 100
            self.assertAlmostEqual(clear_bar["panelA"], glass_alpha, places=3)
            for fill in ("fieldA", "panelBtnA", "cardFill", "switchFill"):
                self.assertAlmostEqual(clear_bar[fill], glass_alpha, places=3)
            self.assertEqual((clear_panels["barA"], clear_panels["barBtnA"]), (1, 1))
            transparent_alpha = 1 - min(32, clear_panels["panelLimit"]) / 100
            for fill in ("panelA", "fieldA", "panelBtnA", "cardFill", "switchFill"):
                self.assertAlmostEqual(clear_panels[fill], transparent_alpha, places=3)
            states = json.loads(next(line.split("GLASS_STATES ", 1)[1]
                                     for line in output.splitlines() if "GLASS_STATES " in line))
            # What each mode asks for, before the contrast limits cut it (see above).
            expected = (1, 1, 0.8, 0.72, 1, 0.8, 0.72)
            expected_bar = (1, 1, 0.6, 0.3, 1, 0.6, 0.3)
            self.assertEqual(len(states), len(expected))
            for index, (state, asked) in enumerate(zip(states, expected)):
                self.assertTrue(0 <= state["panelLimit"] <= 32 and 0 <= state["barLimit"] <= 100)
                alpha = 1 - min(round((1 - asked) * 100), state["panelLimit"]) / 100
                bar_alpha = 1 - min(round((1 - expected_bar[index]) * 100), state["barLimit"]) / 100
                with self.subTest(index=index, asked=asked, limits=(state["panelLimit"], state["barLimit"])):
                    self.assertAlmostEqual(state["surfaceA"], alpha, places=3)
                    self.assertAlmostEqual(state["fieldA"], alpha, places=3)
                    self.assertAlmostEqual(state["surfaceR"], state["rawSurfaceR"], places=3)
                    self.assertAlmostEqual(state["surfaceG"], state["rawSurfaceG"], places=3)
                    self.assertAlmostEqual(state["surfaceB"], state["rawSurfaceB"], places=3)
                    self.assertAlmostEqual(state["accentA"], alpha, places=3)
                    self.assertAlmostEqual(state["panelBtnA"], alpha, places=3)
                    self.assertAlmostEqual(state["accentR"], state["rawAccentR"], places=3)
                    self.assertAlmostEqual(state["accentG"], state["rawAccentG"], places=3)
                    self.assertAlmostEqual(state["accentB"], state["rawAccentB"], places=3)
                    self.assertAlmostEqual(state["barBtnA"], bar_alpha, places=3)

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
        palette = json.loads((ROOT / "themes/retro-terminal.json").read_text(encoding="utf-8"))
        self.assertEqual(palette["name"], "retro-terminal")
        self.assertEqual(palette["font"], "JetBrainsMono Nerd Font")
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
            text=True, capture_output=True, timeout=10, check=False,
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
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=15,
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
        self.assertEqual(cielo["accent"], "#3b9eea")
        self.assertEqual(cielo["warning"], "#ffb900")
        self.assertEqual(cielo["critical"], "#ff6b6b")
        self.assertEqual((cielo["radius"], cielo["spacing"]), (8, 8))
        self.assertEqual((cielo["font"], cielo["iconFont"]), ("JetBrainsMono Nerd Font", ""))
        self.assertEqual(cielo["shape"], {
            "switch": "pill", "controlRadius": 4, "panelRadius": 8, "borderWidth": 1, "rowStyle": "card",
        })
        self.assertEqual(cielo["light"], {
            "base": "#f3f3f3", "surface": "#ffffff", "text": "#1b1b1b", "muted": "#5d5d5d",
            "accent": "#0067c0", "warning": "#9d5d00", "critical": "#c42b1c",
        })
        self.assertTrue({"blue", "green", "orange", "pink", "purple"} <= set(cielo["namedAccents"]))
        self.assertEqual(load_theme_strict(DEFAULT_THEME)["shape"], {"switch": "square"})

    def test_eleven_theme_validates_and_matches_spec(self):
        eleven = load_theme_strict("eleven")
        self.assertEqual((eleven["base"], eleven["surface"]), ("#f3f3f3", "#ffffff"))
        self.assertEqual((eleven["text"], eleven["muted"]), ("#1b1b1b", "#626c78"))
        self.assertEqual((eleven["accent"], eleven["warning"], eleven["critical"]),
                         ("#0067c0", "#805b00", "#b42318"))
        self.assertEqual(eleven["panelMode"], "light")
        self.assertEqual(eleven["light"], {
            "base": "#f3f3f3", "surface": "#ffffff", "text": "#1b1b1b", "muted": "#626c78",
            "accent": "#0067c0", "warning": "#805b00", "critical": "#b42318",
        })
        self.assertEqual((eleven["radius"], eleven["spacing"]), (8, 8))
        self.assertEqual((eleven["font"], eleven["iconFont"]), ("sans-serif", ""))
        self.assertEqual((eleven["barHeight"], eleven["barStyle"]), (48, "plano"))
        self.assertEqual(eleven["shape"], {
            "switch": "pill", "controlRadius": 4, "panelRadius": 8, "borderWidth": 1, "rowStyle": "card",
        })
        self.assertEqual(eleven["namedAccents"], {
            "blue": ["#0067c0", "#0067c0"],
            "brown": ["#532f28", "#532f28"],
            "cyan": ["#0e6a7c", "#0e6a7c"],
            "green": ["#00753f", "#00753f"],
            "magenta": ["#842a92", "#842a92"],
            "orange": ["#b34700", "#b34700"],
            "red": ["#b8144b", "#b8144b"],
            "yellow": ["#726403", "#726403"],
        })

    def test_eleven_bar_defaults_yield_to_the_user_choice(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {**os.environ, "HOME": directory, "XDG_CONFIG_HOME": str(root / "config"),
                   "XDG_STATE_HOME": str(root / "state"), "XDG_RUNTIME_DIR": directory}
            for key in ("SWAYSOCK", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
                env.pop(key, None)
            config = root / "config/swayshell/config.json"
            config.parent.mkdir(parents=True)

            def resolve(raw):
                config.write_text(json.dumps({"version": 1, **raw}), encoding="utf-8")
                result = run_in_group(
                    [sys.executable, str(ROOT / "bin/swayshellctl"), "apply"],
                    timeout=10, env=env,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads((root / "state/swayshell/resolved.json").read_text())

            for name, height in (("eleven", 48), ("cielo", 26), ("retro-terminal", 26)):
                with self.subTest(theme=name):
                    state = resolve({"theme": {"name": name}})
                    self.assertEqual((state["bar"]["height"], state["bar"]["style"]), (height, "plano"))
            state = resolve({"theme": {"name": "eleven"}, "bar": {"height": 30}, "font": "DejaVu Serif"})
            self.assertEqual((state["bar"]["height"], state["font"]), (30, "DejaVu Serif"))

    @unittest.skipUnless(QS, "quickshell requerido para probar las medidas de la barra")
    def test_quickshell_only_eleven_rescales_bar_text_and_icons(self):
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
    Timer {
        interval: 50
        running: true
        onTriggered: {
            const sizes = {};
            for (const name of ["retro-terminal", "cielo", "eleven"]) {
                for (const height of [26, 48]) {
                    Theme.themeName = name;
                    Theme.barHeight = height;
                    sizes[name + "-" + height] = [Theme.eleven, Theme.barFontSize, Theme.barIconSlot,
                        Theme.barIconCanvas, Theme.barIconInk, Theme.barStatusSlot, Theme.workspaceSlot,
                        Theme.workspaceMarkerSize];
                }
            }
            Theme.barLook = "catppuccin";
            for (const name of ["retro-terminal", "eleven"]) {
                Theme.themeName = name;
                Theme.barHeight = 48;
                sizes[name + "-catppuccin"] = [Theme.eleven, Theme.barFontSize, Theme.barIconSlot,
                    Theme.barIconCanvas, Theme.barIconInk, Theme.barStatusSlot, Theme.workspaceSlot,
                    Theme.workspaceMarkerSize];
            }
            settled.sizes = sizes;
            settled.start();
        }
    }
    // The theme file reloads asynchronously after a switch: until then
    // FileView still returns the previous theme's text.
    Timer {
        id: settled
        property var sizes
        property int tries: 0
        interval: 20
        repeat: true
        onTriggered: {
            if (Theme.fontFamily !== "sans-serif" && ++tries < 100)
                return;
            const family = Theme.fontFamily;
            Theme.configuredFont = "DejaVu Serif";
            console.log("BAR_SIZES " + JSON.stringify({sizes: sizes, family: family, chosen: Theme.fontFamily}));
            Qt.quit();
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            report = json.loads(next(line.split("BAR_SIZES ", 1)[1]
                                     for line in output.splitlines() if "BAR_SIZES " in line))
            sizes = report["sizes"]
            for name in ("retro-terminal", "cielo"):
                self.assertEqual(sizes[f"{name}-26"], [False, 12, 27, 16, 13, 21, 19, 10])
                self.assertEqual(sizes[f"{name}-48"], [False, 23, 27, 16, 13, 21, 19, 10])
            self.assertEqual(sizes["eleven-26"], [True, 12, 27, 16, 13, 21, 19, 10])
            self.assertEqual(sizes["eleven-48"], [True, 15, 41, 24, 20, 32, 29, 15])
            self.assertEqual(sizes["retro-terminal-catppuccin"], [False, 23, 40, 40, 31, 44, 44, 0])
            self.assertEqual(sizes["eleven-catppuccin"], [True, 23, 40, 40, 31, 44, 44, 0])
            self.assertEqual((report["family"], report["chosen"]), ("sans-serif", "DejaVu Serif"))

    @unittest.skipUnless(QS, "quickshell requerido para probar las medidas de la barra")
    def test_quickshell_swayshell_bar_sizes_follow_the_text_scale_without_scaling_twice(self):
        """#461: the fixed SwaySH sizes grow with textScale in every theme; at 100 % nothing changes."""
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
    Timer {
        interval: 50
        running: true
        onTriggered: {
            const sizes = {};
            const measure = () => [Theme.barPadding, Theme.barIconSlot, Theme.barIconCanvas, Theme.barIconInk,
                Theme.barStatusSlot, Theme.workspaceSlot, Theme.workspaceMarkerSize];
            // The shell gives Theme.barHeight the configured height scaled by the text size (Resolved.scaledBarHeight).
            const cases = [["retro-terminal", 26, 100], ["retro-terminal", 26, 150], ["cielo", 26, 130],
                ["eleven", 24, 100], ["eleven", 24, 150], ["eleven", 48, 100], ["eleven", 48, 150]];
            for (const [name, height, scale] of cases) {
                Theme.themeName = name;
                Theme.textScale = scale;
                Theme.barHeight = Math.min(96, Math.round(height * scale / 100));
                sizes[name + "-" + height + "-" + scale] = measure();
            }
            Theme.barLook = "catppuccin";
            for (const scale of [100, 150]) {
                Theme.themeName = "retro-terminal";
                Theme.textScale = scale;
                Theme.barHeight = Math.round(26 * scale / 100);
                sizes["catppuccin-" + scale] = measure().concat([Theme.barControlSpacing]);
            }
            console.log("BAR_SCALE " + JSON.stringify(sizes));
            Qt.quit();
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            sizes = json.loads(next(line.split("BAR_SCALE ", 1)[1]
                                    for line in output.splitlines() if "BAR_SCALE " in line))
            # [padding, icon slot, icon canvas, icon ink, status slot, workspace slot, workspace marker]
            self.assertEqual(sizes["retro-terminal-26-100"], [8, 27, 16, 13, 21, 19, 10])
            self.assertEqual(sizes["retro-terminal-26-150"], [12, 41, 24, 20, 32, 29, 15])
            self.assertEqual(sizes["cielo-26-130"], [10, 35, 21, 17, 27, 25, 13])
            # Eleven below 32 px is not enlarged at 100 % but follows the text size above it.
            self.assertEqual(sizes["eleven-24-100"], [8, 27, 16, 13, 21, 19, 10])
            self.assertEqual(sizes["eleven-24-150"], [12, 41, 24, 20, 32, 29, 15])
            # From the height it already grows with: the text size is counted once, not twice (72 / 32).
            # The padding follows only the text size, so the taller bar leaves it at 8 (12 = 8 * 1.5).
            self.assertEqual(sizes["eleven-48-100"], [8, 41, 24, 20, 32, 29, 15])
            self.assertEqual(sizes["eleven-48-150"], [12, 61, 36, 29, 47, 43, 23])
            # The other look derives its slots from the bar height, which is already scaled,
            # and scales its padding, the spacing between controls and the 4 px margin of the controls
            # and their icons with the text size (the control is 39 - 6 = 33 px, its icon 33 - 6 = 27 px).
            self.assertEqual(sizes["catppuccin-100"], [4, 18, 18, 14, 22, 22, 0, 2])
            self.assertEqual(sizes["catppuccin-150"], [6, 27, 27, 21, 33, 33, 0, 3])

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_proportional_theme_font_keeps_terminals_monospaced(self):
        theme_ini = runpy.run_path(str(ROOT / "lib/swayshell/foot_theme.py"))["theme_ini"]
        eleven = load_theme_strict("eleven")
        self.assertIn("\nfont=JetBrainsMono Nerd Font:pixelsize=14\n", theme_ini(eleven))
        self.assertIn("\nfont=DejaVu Sans Mono:pixelsize=14\n",
                      theme_ini({**eleven, "font": "DejaVu Sans Mono"}))
        script = """
const fs = require('node:fs');
const vm = require('node:vm');
const terminal = vm.createContext({});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8').replace(/^\\.pragma library/, ''), terminal);
console.log(JSON.stringify(['sans-serif', 'DejaVu Sans Mono'].map(fontFamily =>
    terminal.command('app', 'Title', {fontFamily: fontFamily, bodyFontSize: 13})[6])));
"""
        result = subprocess.run(  # noqa: S603 - resolved Node and fixed local test script
            [shutil.which("node"), "-e", script, str(ROOT / "shell/core/ThemedTerminal.js")],
            capture_output=True, text=True, timeout=10, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout),
                         ["JetBrainsMono Nerd Font:pixelsize=13", "DejaVu Sans Mono:pixelsize=13"])

    # Contrast of every bundled theme (#150): WCAG 4.5:1 for text, 3:1 for what is not text (fills, borders).
    TEXT_CONTRAST = 4.5
    NON_TEXT_CONTRAST = 3.0
    INK_KEYS = ("text", "muted", "warning", "critical")
    # Same rule as Theme.contrastingInk: black over a fill lighter than this luminance, white otherwise.
    INK_LUMINANCE_PIVOT = 0.179

    @classmethod
    def bundled_theme_names(cls):
        return sorted(path.stem for path in (ROOT / "themes").glob("*.json"))

    @classmethod
    def theme_palettes(cls, name):
        """Yield (mode, palette, accents) for one theme: dark then light, automatic accent plus every named one.

        A named accent is a [dark, light] pair, so index 0 belongs to dark mode and 1 to light mode.
        """
        theme = load_json(ROOT / "themes" / f"{name}.json")
        for index, mode in enumerate(("dark", "light")):
            palette = theme if mode == "dark" else theme["light"]
            accents = {"auto": palette["accent"]}
            accents.update({accent: pair[index] for accent, pair in theme.get("namedAccents", {}).items()})
            yield mode, palette, accents

    @staticmethod
    def channels(color):
        # Like Theme.contrast, only r, g and b count: "#aarrggbb" keeps its last six digits.
        return [int(color[-6:][index:index + 2], 16) / 255 for index in (0, 2, 4)]

    @staticmethod
    def channels_luminance(channels):
        red, green, blue = (value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
                            for value in channels)
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    @classmethod
    def channels_contrast(cls, first, second):
        lighter, darker = sorted((cls.channels_luminance(first), cls.channels_luminance(second)), reverse=True)
        return (lighter + 0.05) / (darker + 0.05)

    @classmethod
    def ink_on(cls, fill):
        """Return the channels of Theme.contrastingInk(fill)."""
        return [0.0] * 3 if cls.channels_luminance(fill) > cls.INK_LUMINANCE_PIVOT else [1.0] * 3

    @staticmethod
    def blend(top, alpha, below):
        return [alpha * front + (1 - alpha) * back for front, back in zip(top, below)]

    def assert_palette_contrast(self, label, palette, accents, surfaces, status_surface):
        """Check one palette against its backgrounds; `surfaces` maps a name to the channels the ink sits on.

        `surfaces` holds "base" (the window) and "surface" (a card), solid or already blended with a desktop.
        `status_surface` is the opaque surface the status tokens pick their ink against (Theme.qml does the same).
        """
        inks = {key: palette[key] for key in self.INK_KEYS}
        inks.update({f"accent {name}": value for name, value in accents.items()})
        for key, ink in inks.items():
            for background, channels in surfaces.items():
                with self.subTest(case=label, text=key, background=background):
                    self.assertGreaterEqual(self.channels_contrast(self.channels(ink), channels), self.TEXT_CONTRAST)
        for name, inks_by_mode in self.status_inks().items():
            ink = self.channels(self.status_pick(inks_by_mode, self.solid_rgb(status_surface)))
            for background, channels in surfaces.items():
                with self.subTest(case=label, status=name, background=background):
                    self.assertGreaterEqual(self.channels_contrast(ink, channels), self.TEXT_CONTRAST)

    def test_every_theme_text_contrast_is_readable(self):
        names = self.bundled_theme_names()
        self.assertGreaterEqual(len(names), 4)
        for name in names:
            for mode, palette, accents in self.theme_palettes(name):
                label = f"{name} {mode}"
                base, surface = self.channels(palette["base"]), self.channels(palette["surface"])
                self.assert_palette_contrast(label, palette, accents, {"base": base, "surface": surface},
                                             palette["surface"])
                for accent, value in accents.items():
                    fill = self.channels(value)
                    with self.subTest(case=label, accent=accent, check="fill against the card"):
                        self.assertGreaterEqual(self.channels_contrast(fill, surface), self.NON_TEXT_CONTRAST)
                    with self.subTest(case=label, accent=accent, check="text over the accent"):
                        self.assertGreaterEqual(self.channels_contrast(self.ink_on(fill), fill),
                                                self.TEXT_CONTRAST)

    def test_window_stack_cards_keep_3_to_1_in_every_theme_and_mode(self):
        # The cards behind a grouped icon take the ink of the button at less than full opacity: what is
        # seen is that ink blended with what is under it.
        source = (ROOT / "shell/modules/tasks/WindowStack.qml").read_text(encoding="utf-8")
        self.assertIn("enabled: Theme.panelAnimation", source)
        opacities = re.search(r"opacity: stack\.lifted \? ([\d.]+) : index === 0 \? ([\d.]+) : ([\d.]+)", source)
        self.assertIsNotNone(opacities)
        lifted, front, back = map(float, opacities.groups())
        resting = min(front, back)
        self.assertGreaterEqual(resting, 0.75)
        for name in self.bundled_theme_names():
            for mode, palette, accents in self.theme_palettes(name):
                base, text = self.channels(palette["base"]), self.channels(palette["text"])
                # Under the pointer: the outline of the dock (16 %), a bit darker than the bar hover (15 %).
                hover = self.blend(text, 0.16, base)
                # The quiet fill of the active button of the Eleven taskbar.
                soft = self.blend(text, 0.09, base)
                cases = [("ink", text, base, resting), ("ink under the pointer", text, hover, lifted)]
                for accent, value in accents.items():
                    color = self.channels(value)
                    cases += [(f"{accent} active", color, base, resting),
                              (f"{accent} under the pointer", color, hover, lifted),
                              (f"{accent} fill", self.ink_on(color), color, resting)]
                    if name == "eleven":
                        cases.append((f"{accent} soft fill", color, soft, resting))
                for case, ink, under, opacity in cases:
                    with self.subTest(theme=name, mode=mode, case=case):
                        seen = self.blend(ink, opacity, under)
                        self.assertGreaterEqual(self.channels_contrast(seen, under), self.NON_TEXT_CONTRAST)

    # Smallest CIELAB distance (dE76) between two named accents of a theme: folders are painted with them too,
    # so every pair has to look like two colors, not two shades of one.
    ACCENT_DISTANCE = 45

    @classmethod
    def cielab(cls, color):
        red, green, blue = (value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
                            for value in cls.channels(color))
        ratios = ((0.4124564 * red + 0.3575761 * green + 0.1804375 * blue) / 0.95047,
                  0.2126729 * red + 0.7151522 * green + 0.0721750 * blue,
                  (0.0193339 * red + 0.1191920 * green + 0.9503041 * blue) / 1.08883)
        x, y, z = (value ** (1 / 3) if value > 216 / 24389 else (24389 / 27 * value + 16) / 116
                   for value in ratios)
        return 116 * y - 16, 500 * (x - y), 200 * (y - z)

    @unittest.skipUnless(shutil.which("node"), "node requerido para evaluar la tinta de las tarjetas")
    def test_window_stack_cards_keep_3_to_1_on_a_translucent_bar_and_dock(self):
        # Neither the bar nor the dock has blur: at every level the interface allows, a black or a white
        # desktop shows through. The cards of the active application take the accent; under the pointer or
        # the focus Theme.markInk replaces it where it would drop under 3:1 on the hover fill.
        for path, call in (
                ("Widget.qml", (r"Theme\.markInk\(Theme\.barAccent, Theme\.barForeground,\s*"
                                r"Theme\.barTint, Theme\.barAlpha, Theme\.barHover\)")),
                ("Dock.qml", (r"Theme\.markInk\(Theme\.accent, Theme\.text, Theme\.base, "
                              r"Theme\.panelAlpha, Theme\.panelOutline\)"))):
            self.assertRegex((ROOT / "shell/modules/tasks" / path).read_text(encoding="utf-8"), call)
        cases = []
        for name in self.bundled_theme_names():
            for mode, palette, accents in self.theme_palettes(name):
                status = {token: self.channels(self.status_pick(inks, self.solid_rgb(palette["surface"])))
                          for token, inks in self.status_inks().items()}
                panel_limit = 0
                while panel_limit < 32 and not self.glass_failures(palette, accents, status, panel_limit + 1):
                    panel_limit += 1
                bar_limit = self.bar_limit_percent(palette, accents)
                for accent, value in accents.items():
                    cases.append({"label": f"{name} {mode} {accent}", "theme": name,
                                  "base": self.channels(palette["base"]), "text": self.channels(palette["text"]),
                                  "accent": self.channels(value),
                                  "levels": {"bar": list(range(bar_limit + 1)),
                                             "dock": list(range(panel_limit + 1))}})
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        functions = "\n".join(self.qml_function(theme, name) for name in (
            "luminance", "contrast", "mixOver", "markInk"))
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local expression evaluator
            [shutil.which("node"), "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const {functions, cases} = JSON.parse(fs.readFileSync(0, 'utf8'));
                const color = ([r, g, b], a = 1) => ({r, g, b, a});
                console.log(JSON.stringify(cases.map(item => {
                    const ctx = vm.createContext({
                        Qt: {rgba: (r, g, b, a) => ({r, g, b, a})}, black: color([0, 0, 0]), white: color([1, 1, 1]),
                    });
                    vm.runInContext(functions, ctx);
                    const inks = (percents, fillAlpha) => percents.map(percent => {
                        const alpha = 1 - percent / 100;
                        const kept = ctx.markInk(color(item.accent), color(item.text), color(item.base), alpha,
                            color(item.text, fillAlpha(alpha)));
                        return [kept.r, kept.g, kept.b];
                    });
                    // The alpha of Theme.barHover and of Theme.panelOutline.
                    return {bar: inks(item.levels.bar, alpha => 0.15 * alpha),
                            dock: inks(item.levels.dock, () => 0.16)};
                })));
            """],
            input=json.dumps({"functions": functions, "cases": cases}),
            text=True, capture_output=True, check=True, timeout=60,
        )
        evaluated = json.loads(result.stdout)
        self.assertEqual(len(evaluated), len(cases))
        source = (ROOT / "shell/modules/tasks/WindowStack.qml").read_text(encoding="utf-8")
        resting = min(map(float, re.search(r"index === 0 \? ([\d.]+) : ([\d.]+)", source).groups()))
        replaced = set()
        for case, kept in zip(cases, evaluated):
            text, accent = case["text"], case["accent"]
            for surface in ("bar", "dock"):
                for percent, lifted in zip(case["levels"][surface], kept[surface]):
                    alpha = 1 - percent / 100
                    if lifted != accent:
                        replaced.add(surface)
                    for behind in (0.0, 1.0):
                        under = self.blend(case["base"], alpha, [behind] * 3)
                        hover = self.blend(text, 0.15 * alpha if surface == "bar" else 0.16, under)
                        seen = [("under the pointer", lifted, hover, 1), ("active", accent, under, resting),
                                ("ink", text, under, resting)]
                        # The quiet fill of the active button of the Eleven taskbar.
                        if surface == "bar" and case["theme"] == "eleven":
                            seen.append(("soft fill", accent, self.blend(text, 0.09 * alpha, under), resting))
                        for state, ink, background, opacity in seen:
                            with self.subTest(case=case["label"], surface=surface, percent=percent,
                                              desktop=behind, state=state):
                                shown = self.blend(ink, opacity, background)
                                self.assertGreaterEqual(self.channels_contrast(shown, background),
                                                        self.NON_TEXT_CONTRAST)
        # The accent alone would not do: both surfaces need the replacement somewhere.
        self.assertEqual(replaced, {"bar", "dock"})

    @unittest.skipUnless(shutil.which("node"), "node requerido para evaluar la tinta de las tarjetas")
    def test_window_stack_accent_at_rest_gives_way_on_a_custom_bar_color_where_it_would_not_be_seen(self):
        for path, call in (
                ("Widget.qml", (r"!lifted \? Theme\.fadedMarkInk\(Theme\.barAccent, Theme\.barForeground, "
                                r"Theme\.barTint,\s*Theme\.barAlpha, "
                                r"Theme\.eleven \? Theme\.barSoftFill : Theme\.clear, 0\.8\)")),
                ("Dock.qml", (r"!lifted \? Theme\.fadedMarkInk\(Theme\.accent, Theme\.text, Theme\.base, "
                              r"Theme\.panelAlpha,\s*Theme\.clear, 0\.8\)"))):
            self.assertRegex((ROOT / "shell/modules/tasks" / path).read_text(encoding="utf-8"), call)
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        functions = "\n".join(self.qml_function(theme, name) for name in (
            "luminance", "contrast", "mixOver", "fadedMarkInk"))
        # A grey accent on a white bar, on a bar of nearly the same grey, and on a black one, where it
        # keeps 3:1 (3.9) only while fully opaque: blended at 0.8 it falls to 2.9.
        accent, text = [0.42, 0.42, 0.42], [1.0, 1.0, 1.0]
        tints = [[1.0, 1.0, 1.0], [0.4, 0.4, 0.4], [0.0, 0.0, 0.0]]
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local expression evaluator
            [shutil.which("node"), "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const {functions, accent, text, tints} = JSON.parse(fs.readFileSync(0, 'utf8'));
                const color = ([r, g, b], a = 1) => ({r, g, b, a});
                const ctx = vm.createContext({
                    Qt: {rgba: (r, g, b, a) => ({r, g, b, a})}, black: color([0, 0, 0]), white: color([1, 1, 1]),
                });
                vm.runInContext(functions, ctx);
                console.log(JSON.stringify(tints.map(tint => [1, 0.8].map(opacity => {
                    const ink = ctx.fadedMarkInk(color(accent), color(text), color(tint), 1, color(text, 0), opacity);
                    return [ink.r, ink.g, ink.b];
                }))));
            """],
            input=json.dumps({"functions": functions, "accent": accent, "text": text, "tints": tints}),
            text=True, capture_output=True, check=True, timeout=60,
        )
        self.assertEqual(json.loads(result.stdout), [[accent, accent], [text, text], [accent, text]])

    def test_named_accents_are_told_apart_in_every_theme_and_mode(self):
        # The accent is painted as the theme writes it, in glass and solid alike, so the table of each
        # theme is what has to be told apart. Contrast is checked by the test above and the glass limits.
        for name in self.bundled_theme_names():
            for mode, _palette, accents in self.theme_palettes(name):
                named = sorted(accent for accent in accents if accent != "auto")
                for first, second in combinations(named, 2):
                    with self.subTest(case=f"{name} {mode}", accents=f"{first}-{second}"):
                        self.assertGreaterEqual(
                            math.dist(self.cielab(accents[first]), self.cielab(accents[second])),
                            self.ACCENT_DISTANCE)

    def test_bar_layout_chips_ink_keeps_4_5_to_1_on_the_opaque_card_and_on_the_accent_fill(self):
        # BarLayoutEditor chips: idle they write text (active module) or muted (not active) over the panel,
        # inside a card; under the pointer or the focus they take the solid accent and accentText. Neither
        # text nor muted keeps 4.5:1 over an accent fill, so the ink must be the one the accent brings.
        # This measures the opaque panel and card and the solid accent fill. The translucent panel (idle
        # chip over panelBackground and the card) is measured by test_panel_transparency_limit_keeps_every_
        # theme_readable, which checks text and muted over the panel and the card at every level up to the limit.
        # Focus on a chip with the accent fill is told from the pointer by a ring in the chip's own ink.
        editor = (ROOT / "shell/modules/startmenu/BarLayoutEditor.qml").read_text(encoding="utf-8")
        self.assertIn("color: hovered || activeFocus ? Theme.accent : Theme.panelBackground", editor)
        self.assertIn("focusRing: Theme.accentText", editor)
        self.assertIn("contentColor: hovered || activeFocus ? Theme.accentText", editor)
        self.assertIn("readonly property color accentText: contrastingInk(accent)",
                      (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8"))
        for name in self.bundled_theme_names():
            for mode, palette, accents in self.theme_palettes(name):
                label = f"{name} {mode}"
                for background in ("base", "surface"):
                    for key in ("text", "muted"):
                        with self.subTest(case=label, state="idle", ink=key, background=background):
                            self.assertGreaterEqual(self.channels_contrast(
                                self.channels(palette[key]), self.channels(palette[background])),
                                self.TEXT_CONTRAST)
                for accent, value in accents.items():
                    fill = self.channels(value)
                    with self.subTest(case=label, state="hover and focus", accent=accent):
                        # The focus ring (accentText) is a non-text mark over the same fill and needs only 3:1,
                        # which the 4.5:1 of its text already holds: it shows as its own edge, unlike the
                        # accent ring that melted into the fill.
                        self.assertGreaterEqual(self.channels_contrast(self.ink_on(fill), fill),
                                                self.TEXT_CONTRAST)

    def test_security_card_border_is_visible_on_every_theme(self):
        # SecurityCard paints a solid `Theme.muted` border: it must stand out (3:1) from the card and the window.
        card = (ROOT / "shell/core/SecurityCard.qml").read_text(encoding="utf-8")
        self.assertRegex(card, r"(?m)^\s*border\.color: Theme\.muted\s*$")
        self.assertNotRegex(card, r"border\.color:[^\n]*(?:Qt\.alpha|Qt\.rgba|Qt\.darker|Qt\.lighter)")
        for name in self.bundled_theme_names():
            for mode, palette, _accents in self.theme_palettes(name):
                for background in ("base", "surface"):
                    with self.subTest(theme=name, mode=mode, background=background):
                        self.assertGreaterEqual(
                            self.channels_contrast(self.channels(palette["muted"]),
                                                   self.channels(palette[background])),
                            self.NON_TEXT_CONTRAST)

    def test_security_views_use_status_tokens_for_state(self):
        # One meaning, one token (#150): the Security views never mix Theme.warning with Theme.statusWarn.
        for name in ("FirewallView", "SelinuxSummaryView", "SelinuxBooleansView", "SelinuxAlertsView",
                     "SelinuxContextsView"):
            source = (ROOT / f"shell/core/{name}.qml").read_text(encoding="utf-8")
            with self.subTest(view=name):
                self.assertNotIn("Theme.warning", source)

    def test_crystalshell_theme_validates_and_matches_spec(self):
        crystal = load_theme_strict("crystalshell")
        dark = {"base": "#1b1d24", "surface": "#2b2e38", "text": "#f3f4f8", "muted": "#aab0bf",
                "accent": "#8fb4ff", "warning": "#f0c36a", "critical": "#ff9d96"}
        self.assertEqual({key: crystal[key] for key in dark}, dark)
        self.assertEqual(crystal["light"], {
            "base": "#eef0f5", "surface": "#ffffff", "text": "#1d2029", "muted": "#4a5163",
            "accent": "#304c9e", "warning": "#654700", "critical": "#9a1f19",
        })
        self.assertEqual((crystal["radius"], crystal["spacing"]), (14, 8))
        self.assertEqual((crystal["font"], crystal["iconFont"]), ("sans-serif", ""))
        self.assertEqual((crystal["barHeight"], crystal["barStyle"], crystal["barBackgroundMode"]),
                         (30, "plano", "glass"))
        self.assertEqual(crystal["shape"], {
            "switch": "pill", "controlRadius": 10, "panelRadius": 16, "borderWidth": 1, "rowStyle": "card",
        })
        self.assertEqual(crystal["namedAccents"], {
            "blue": ["#8ab1ff", "#005dc7"],
            "brown": ["#edcd9b", "#40251c"],
            "cyan": ["#4dd6e6", "#0a607f"],
            "green": ["#85e09a", "#036d46"],
            "magenta": ["#f894ff", "#6c0070"],
            "orange": ["#ff9d2e", "#a33c00"],
            "red": ["#ff94a9", "#b52656"],
            "yellow": ["#f6eb55", "#6b6000"],
        })

    @unittest.skipUnless(shutil.which("node"), "node requerido para evaluar el alfa de los fondos")
    def test_crystalshell_glass_levels_are_thinner_by_default(self):
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        limit = re.search(r"function transparencyLimit\(mode: string, panel: bool\): int (\{[^}]+\})", theme)
        percent = re.search(r"(function transparencyPercent\([^}]+\})", theme)
        self.assertIsNotNone(limit)
        self.assertIsNotNone(percent)
        functions = f"function transparencyLimit(mode, panel) {limit[1]}\n{percent[1]}"
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local expression evaluator
            [shutil.which("node"), "-e", """
                const vm = require('vm');
                const functions = require('fs').readFileSync(0, 'utf8');
                const percent = (crystal, ...args) => {
                    // The contrast caps of the theme (glassContrastLimit, barContrastLimit) are tested apart: here
                    // they are out of the way.
                    const ctx = vm.createContext({crystal, glassContrastLimit: 100, barContrastLimit: 100});
                    vm.runInContext(functions, ctx);
                    return ctx.transparencyPercent(...args);
                };
                console.log(JSON.stringify({
                    bar: percent(true, 'glass', 'auto'), unset: percent(true, 'glass', undefined),
                    panel: percent(true, 'glass', 'auto', 1, true), chosen: percent(true, 'glass', 40),
                    others: [percent(false, 'glass', 'auto'), percent(false, 'glass', 'auto', 1, true)],
                }));
            """],
            input=functions, text=True, capture_output=True, check=True, timeout=60,
        )
        levels = json.loads(result.stdout)
        # Crystal lowers only the automatic value; an explicit one is kept.
        self.assertEqual(levels, {"bar": 16, "unset": 16, "panel": 16, "chosen": 40, "others": [40, 20]})

    @staticmethod
    def qml_function(source, name):
        """Return one Theme.qml function as plain JavaScript (type annotations dropped)."""
        header = re.search(rf"function {name}\(([^)]*)\)(?:: \w+)? \{{", source)
        end, depth = header.end(), 1
        while depth:
            depth += {"{": 1, "}": -1}.get(source[end], 0)
            end += 1
        params = re.sub(r": \w+", "", header[1])
        return f"function {name}({params}) {{{source[header.end():end]}"

    def glass_failures(self, palette, accents, status, percent):
        """List the inks that drop under 4.5:1 on a panel `percent` % transparent, on a black or a white desktop.

        Independent of Theme.glassFits: it checks the panel (panelBackground), a card (surfaceGlass), an inset
        fill (panelInsetSurface, at panelInsetAlpha = alpha^4) and the ink of the accent fills.
        """
        alpha = 1 - percent / 100
        inset_alpha = alpha ** 4
        base, surface = self.channels(palette["base"]), self.channels(palette["surface"])
        inks = {key: self.channels(palette[key]) for key in self.INK_KEYS}
        inks.update({f"accent {name}": self.channels(value) for name, value in accents.items()})
        inks.update(status)
        failures = []
        for behind in (0.0, 1.0):
            panel = self.blend(base, alpha, [behind] * 3)
            backgrounds = {"panel": panel, "card": self.blend(surface, alpha, panel),
                           "inset": self.blend(surface, inset_alpha, panel)}
            for key, ink in inks.items():
                for background, channels in backgrounds.items():
                    if self.channels_contrast(ink, channels) < self.TEXT_CONTRAST:
                        failures.append(f"{key} on the {background}, desktop {behind}")
            for name, value in accents.items():
                fill = self.channels(value)
                if self.channels_contrast(self.ink_on(fill), self.blend(fill, alpha, panel)) < self.TEXT_CONTRAST:
                    failures.append(f"text over accentGlass {name}, desktop {behind}")
                inset_ink = self.ink_on(self.blend(fill, inset_alpha, base))
                if self.channels_contrast(inset_ink, self.blend(fill, inset_alpha, panel)) < self.TEXT_CONTRAST:
                    failures.append(f"text over panelInsetAccent {name}, desktop {behind}")
        return failures

    @unittest.skipUnless(shutil.which("node"), "node requerido para evaluar el límite de transparencia")
    def test_panel_transparency_limit_keeps_every_theme_readable(self):
        # The panel has no blur, so the desktop shows through: whatever level the interface lets the user pick
        # (Theme.transparencyLimit) keeps 4.5:1 on every bundled theme, in dark and light, over black or white.
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        self.assertRegex(theme, r"Math\.min\(panel \? glassContrastLimit : barContrastLimit,")
        functions = "\n".join(self.qml_function(theme, name) for name in (
            "luminance", "contrast", "contrastingInk", "mixOver", "glassFits", "glassLimit"))
        cases = []
        for name in self.bundled_theme_names():
            for mode, palette, accents in self.theme_palettes(name):
                # Theme.status* pick their ink against the opaque surface, whatever the glass.
                status = {token: self.channels(self.status_pick(inks, self.solid_rgb(palette["surface"])))
                          for token, inks in self.status_inks().items()}
                cases.append((f"{name} {mode}", palette, accents, status))
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local expression evaluator
            [shutil.which("node"), "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const {functions, cases} = JSON.parse(fs.readFileSync(0, 'utf8'));
                const color = ([r, g, b]) => ({r, g, b, a: 1});
                console.log(JSON.stringify(cases.map(item => {
                    const ctx = vm.createContext({
                        Qt: {rgba: (r, g, b, a) => ({r, g, b, a})}, black: color([0, 0, 0]), white: color([1, 1, 1]),
                        glassAccents: item.accents.map(color),
                        ...Object.fromEntries(Object.entries(item.colors).map(([key, value]) => [key, color(value)])),
                    });
                    vm.runInContext(functions, ctx);
                    return vm.runInContext('glassLimit()', ctx);
                })));
            """],
            input=json.dumps({"functions": functions, "cases": [
                {"accents": [self.channels(value) for value in accents.values()],
                 "colors": {**{key: self.channels(palette[key]) for key in ("base", "surface", *self.INK_KEYS)},
                            **status}}
                for _label, palette, accents, status in cases]}),
            text=True, capture_output=True, check=True, timeout=60,
        )
        limits = json.loads(result.stdout)
        self.assertEqual(len(limits), len(cases))
        # docs/MODULOS.md, docs/STARTMENU.md, docs/TEMAS.md and CHANGELOG.md state this range for the bundled
        # themes; it stays under the fixed maxima (25 % glass, 32 % transparent), so both modes share the limit.
        self.assertEqual((min(limits), max(limits)), (2, 12))
        for limit, (label, palette, accents, status) in zip(limits, cases):
            with self.subTest(case=label, limit=limit):
                self.assertTrue(0 <= limit <= 32)
                for percent in range(limit + 1):
                    self.assertEqual(self.glass_failures(palette, accents, status, percent), [],
                                     f"{percent} % is under the limit")
                # The limit is not needlessly low: one more percent breaks a contrast (32 is the widest level).
                if limit < 32:
                    self.assertNotEqual(self.glass_failures(palette, accents, status, limit + 1), [])

    def bar_failures(self, palette, accents, percent):
        """List the inks that drop under 4.5:1 on a bar `percent` % transparent, on a black or a white desktop.

        Independent of Theme.barFits. The bar tints with `base` (background color "auto") and writes with
        `text` (Theme.barForeground; a bundled theme keeps 4.5:1 between them, so it is never swapped).
        """
        alpha = 1 - percent / 100
        tint, foreground = self.channels(palette["base"]), self.channels(palette["text"])
        inks = {key: self.channels(palette[key]) for key in self.INK_KEYS}
        inks.update({f"accent {name}": self.channels(value) for name, value in accents.items()})
        failures = []
        for behind in (0.0, 1.0):
            bar = self.blend(tint, alpha, [behind] * 3)
            for key, ink in inks.items():
                if self.channels_contrast(ink, bar) < self.TEXT_CONTRAST:
                    failures.append(f"{key} on the bar, desktop {behind}")
            # Theme.barHover: the foreground at 15 % of the bar alpha.
            if self.channels_contrast(foreground, self.blend(foreground, 0.15 * alpha, bar)) < self.TEXT_CONTRAST:
                failures.append(f"text on the hover fill, desktop {behind}")
            for name, value in accents.items():
                fill = self.channels(value)
                over = self.blend(fill, alpha, [behind] * 3)
                if self.channels_contrast(self.ink_on(fill), over) < self.TEXT_CONTRAST:
                    failures.append(f"text over barAccentFill {name}, desktop {behind}")
        return failures

    @unittest.skipUnless(shutil.which("node"), "node requerido para evaluar el límite de transparencia")
    def test_bar_transparency_limit_keeps_every_theme_readable(self):
        # The bar has no blur either: whatever level the interface lets the user pick (Theme.transparencyLimit)
        # keeps 4.5:1 on every bundled theme, in dark and light, over a black or a white desktop.
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        functions = "\n".join(self.qml_function(theme, name) for name in (
            "luminance", "contrast", "contrastingInk", "mixOver", "barFits", "barLimit"))
        cases = [(f"{name} {mode}", palette, accents) for name in self.bundled_theme_names()
                 for mode, palette, accents in self.theme_palettes(name)]
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local expression evaluator
            [shutil.which("node"), "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const {functions, cases} = JSON.parse(fs.readFileSync(0, 'utf8'));
                const color = ([r, g, b]) => ({r, g, b, a: 1});
                console.log(JSON.stringify(cases.map(item => {
                    const ctx = vm.createContext({
                        Qt: {rgba: (r, g, b, a) => ({r, g, b, a})}, black: color([0, 0, 0]), white: color([1, 1, 1]),
                        barTint: color(item.base), barForeground: color(item.text), muted: color(item.muted),
                        warning: color(item.warning), critical: color(item.critical),
                        glassAccents: item.accents.map(color),
                    });
                    vm.runInContext(functions, ctx);
                    return vm.runInContext('barLimit()', ctx);
                })));
            """],
            input=json.dumps({"functions": functions, "cases": [
                {"accents": [self.channels(value) for value in accents.values()],
                 **{key: self.channels(palette[key]) for key in ("base", *self.INK_KEYS)}}
                for _label, palette, accents in cases]}),
            text=True, capture_output=True, check=True, timeout=60,
        )
        limits = json.loads(result.stdout)
        self.assertEqual(len(limits), len(cases))
        # The documented range for the bundled themes (see the panel test); it stays under the fixed maxima
        # (80 % glass, 100 % transparent), so both modes share the limit.
        self.assertEqual((min(limits), max(limits)), (2, 24))
        for limit, (label, palette, accents) in zip(limits, cases):
            with self.subTest(case=label, limit=limit):
                self.assertTrue(0 <= limit <= 100)
                # 0 % is the opaque bar; it also keeps the foreground over its own hover fill (the only ink
                # IconButton paints there), which test_every_theme_text_contrast_is_readable does not measure.
                for percent in range(limit + 1):
                    self.assertEqual(self.bar_failures(palette, accents, percent), [],
                                     f"{percent} % is under the limit")
                # The limit is not needlessly low: one more percent breaks a contrast (100 is the widest level).
                if limit < 100:
                    self.assertNotEqual(self.bar_failures(palette, accents, limit + 1), [])

    def bar_limit_percent(self, palette, accents):
        """The widest bar transparency (percent) at which bar_failures finds nothing (what Theme.barLimit gives)."""
        limit = 0
        while limit < 100 and not self.bar_failures(palette, accents, limit + 1):
            limit += 1
        return limit

    def hover_fill(self, palette, percent, behind):
        """The channels of Theme.barHover over a bar `percent` % transparent on a desktop of grey `behind`."""
        alpha = 1 - percent / 100
        bar = self.blend(self.channels(palette["base"]), alpha, [behind] * 3)
        return self.blend(self.channels(palette["text"]), 0.15 * alpha, bar)

    @unittest.skipUnless(shutil.which("node"), "node requerido para evaluar la tinta bajo el puntero")
    def test_bar_state_ink_under_the_pointer_stays_only_where_it_reads_and_is_marked_otherwise(self):
        # A compact bar control under the pointer or the focus sits on barHover. Its state ink (urgent and
        # warning, critical, muted, the accent) is kept only where it keeps 4.5:1 there, on a black and on a
        # white desktop (Theme.barHoverFits); everywhere else the caption takes the foreground, which always
        # reads, and IconButton draws the state mark (stateMarked). Independent of Theme: the contrast is
        # computed here from the palette, and the QML functions are evaluated and compared with it.
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        functions = "\n".join(self.qml_function(theme, name) for name in (
            "luminance", "contrast", "mixOver", "barHoverFits", "barHoverInk"))
        percents = (0, 12, 24, 50, 100)
        cases = [(f"{name} {mode}", palette, accents) for name in self.bundled_theme_names()
                 for mode, palette, accents in self.theme_palettes(name)]
        request = [{"base": self.channels(palette["base"]), "text": self.channels(palette["text"]),
                    "inks": {**{key: self.channels(palette[key]) for key in ("muted", "warning", "critical", "text")},
                             **{f"accent {accent}": self.channels(value) for accent, value in accents.items()},
                             # Theme.clear: the ink a module gives the glyph it hides. It has no opacity.
                             "clear": [0.0, 0.0, 0.0]}}
                   for _label, palette, accents in cases]
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local expression evaluator
            [shutil.which("node"), "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const {functions, cases, percents} = JSON.parse(fs.readFileSync(0, 'utf8'));
                const color = ([r, g, b], a = 1) => ({r, g, b, a});
                console.log(JSON.stringify(cases.map(item => percents.map(percent => {
                    const ctx = vm.createContext({
                        Qt: {rgba: (r, g, b, a) => ({r, g, b, a})}, black: color([0, 0, 0]), white: color([1, 1, 1]),
                        barTint: color(item.base), barForeground: color(item.text), barAlpha: 1 - percent / 100,
                    });
                    vm.runInContext(functions, ctx);
                    ctx.inks = Object.fromEntries(Object.entries(item.inks).map(
                        ([key, value]) => [key, color(value, key === 'clear' ? 0 : 1)]));
                    return vm.runInContext(`Object.fromEntries(Object.entries(inks).map(([key, ink]) => {
                        const kept = barHoverInk(ink);
                        return [key, [barHoverFits(ink), kept.r, kept.g, kept.b, kept.a]];
                    }))`, ctx);
                }))));
            """],
            input=json.dumps({"functions": functions, "cases": request, "percents": percents}),
            text=True, capture_output=True, check=True, timeout=60,
        )
        evaluated = json.loads(result.stdout)
        self.assertEqual(len(evaluated), len(cases))
        for (label, palette, accents), by_percent in zip(cases, evaluated):
            foreground = self.channels(palette["text"])
            limit = self.bar_limit_percent(palette, accents)
            for percent, inks in zip(percents, by_percent):
                for key, (fits, *kept) in inks.items():
                    alpha = kept.pop()
                    if key == "clear":
                        # No opacity, nothing to read: it fits and stays transparent, never the foreground.
                        with self.subTest(case=label, percent=percent, ink=key):
                            self.assertTrue(fits)
                            self.assertEqual(alpha, 0)
                            self.assertEqual([round(value, 6) for value in kept], [0.0, 0.0, 0.0])
                        continue
                    ink = (self.channels(palette[key]) if key in palette
                           else self.channels(accents[key.removeprefix("accent ")]))
                    with self.subTest(case=label, percent=percent, ink=key):
                        expected = all(
                            self.channels_contrast(ink, self.hover_fill(palette, percent, behind)) >= self.TEXT_CONTRAST
                            for behind in (0.0, 1.0))
                        self.assertEqual(fits, expected)
                        # Kept where it reads; the foreground, which the bar guarantees, where it does not.
                        self.assertEqual([round(value, 6) for value in kept],
                                         [round(value, 6) for value in (ink if expected else foreground)])
                # The foreground reads on every level the bar allows (it is what the control falls back on).
                if percent <= limit:
                    with self.subTest(case=label, percent=percent, ink="foreground fallback"):
                        self.assertTrue(inks["text"][0])

    def test_icon_button_marks_the_state_that_the_hover_fill_would_hide(self):
        # urgent and warning (and every other state ink) under the pointer: kept or marked, never lost.
        source = re.sub(r"//[^\n]*", "", (ROOT / "shell/ui/IconButton.qml").read_text(encoding="utf-8"))
        self.assertRegex(source, r"stateInk:\s*urgent \? Theme\.warning : contentColor")
        self.assertRegex(source, r"button\.onBarHover \? Theme\.barHoverInk\(button\.stateInk\)\s*:\s*button\.stateInk")
        self.assertRegex(source, r"stateMarked:\s*onBarHover && !showWorkspaceMarker && stateShape !== \"\"\s*"
                                 r"&& !Theme\.barHoverFits\(stateInk\)")
        # The mark takes the ink of the caption, which under the pointer is the foreground when stateMarked (the
        # one ink the bar keeps at 4.5:1 over barHover; 3:1 is enough for a line),
        # and its form (double, single, dot; none for muted) tells the state without color.
        self.assertRegex(source, r'objectName: "stateMark"[\s\S]*?visible: button\.stateMarked[\s\S]*?'
                                 r'color: caption\.color')
        # Each module hands its state ink and its kind to the button (BarModule passes them on to IconButton,
        # whose stateInk the caption follows and whose stateKind gives the form of the mark); the offscreen probe
        # in test_bar_modules_theme loads temperature, battery, vpn and both menus and checks what is drawn.
        module = re.sub(r"//[^\n]*", "", (ROOT / "shell/core/BarModule.qml").read_text(encoding="utf-8"))
        self.assertRegex(module, r"contentColor:\s*module\.contentColor")
        self.assertRegex(module, r"stateKind:\s*module\.stateKind")
        for path, state, kind in (("temperature", "Theme.warning", "warning"), ("temperature", "Theme.critical", "critical"),
                                  ("battery", "Theme.critical", "critical"), ("vpn", "Theme.warning", "warning"),
                                  ("vpn", "Theme.barAccent", "accent")):
            with self.subTest(module=path, state=state):
                widget = re.sub(r"//[^\n]*", "", (ROOT / "shell/modules" / path / "Widget.qml").read_text(encoding="utf-8"))
                self.assertRegex(widget, r"contentColor:[^;{}]*?" + re.escape(state))
                self.assertRegex(widget, r"stateKind:[^;{}]*?\"" + kind + "\"")
        # The muted ink of the workspaces is no state.
        workspaces = (ROOT / "shell/modules/workspaces/Widget.qml").read_text(encoding="utf-8")
        self.assertRegex(workspaces, r"contentColor:[^;{}]*?Theme\.muted")
        self.assertNotIn("stateKind", workspaces)

    def test_eleven_taskbar_marks_over_the_hover_fill_keep_3_to_1(self):
        # tasks/Widget.qml paints the indicator of a window (muted, the accent when active, warning when urgent)
        # over barHover, on Eleven's taskbar surface under the pointer or the focus. They are non-text marks:
        # 3:1 over that fill, on a black and on a white desktop, at every bar level the interface allows
        # (the comment in Theme.barFits states it).
        tasks = (ROOT / "shell/modules/tasks/Widget.qml").read_text(encoding="utf-8")
        self.assertIn("color: button.urgent ? Theme.warning : button.highlighted ? Theme.barAccent : Theme.muted", tasks)
        self.assertIn("visible: Theme.eleven", tasks)
        for mode, palette, accents in self.theme_palettes("eleven"):
            marks = {"muted": self.channels(palette["muted"]), "warning": self.channels(palette["warning"]),
                     **{f"accent {name}": self.channels(value) for name, value in accents.items()}}
            for percent in range(self.bar_limit_percent(palette, accents) + 1):
                for behind in (0.0, 1.0):
                    fill = self.hover_fill(palette, percent, behind)
                    for key, ink in marks.items():
                        with self.subTest(mode=mode, percent=percent, desktop=behind, mark=key):
                            self.assertGreaterEqual(self.channels_contrast(ink, fill), self.NON_TEXT_CONTRAST)

    def test_crystalshell_bar_defaults_do_not_move_the_bar(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {**os.environ, "HOME": directory, "XDG_CONFIG_HOME": str(root / "config"),
                   "XDG_STATE_HOME": str(root / "state"), "XDG_RUNTIME_DIR": directory}
            for key in ("SWAYSOCK", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
                env.pop(key, None)
            config = root / "config/swayshell/config.json"
            config.parent.mkdir(parents=True)

            def resolve(raw):
                config.write_text(json.dumps({"version": 1, **raw}), encoding="utf-8")
                result = run_in_group(
                    [sys.executable, str(ROOT / "bin/swayshellctl"), "apply"],
                    timeout=10, env=env,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads((root / "state/swayshell/resolved.json").read_text(encoding="utf-8"))

            cielo = resolve({"theme": {"name": "cielo"}})["bar"]
            crystal = resolve({"theme": {"name": "crystalshell"}})["bar"]
            self.assertEqual((crystal["height"], crystal["style"]), (30, "plano"))
            self.assertEqual((crystal["position"], crystal["margin"]), (cielo["position"], cielo["margin"]))
            chosen = resolve({"theme": {"name": "crystalshell"}, "bar": {"height": 26}})["bar"]
            self.assertEqual(chosen["height"], 26)

    @unittest.skipUnless(QS, "quickshell requerido para probar el indicador del tema")
    def test_quickshell_crystal_flag_keeps_the_common_bar_sizes(self):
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
    Timer {
        interval: 50
        running: true
        onTriggered: {
            const report = {};
            Theme.barHeight = 30;
            const menu = Qt.createComponent(WIDGET_URL).createObject(null,
                {settings: {}, screen: null, services: {}});
            for (const name of ["retro-terminal", "cielo", "eleven", "crystalshell"]) {
                Theme.themeName = name;
                report[name] = {flags: [Theme.eleven, Theme.crystal],
                    menu: [Qt.colorEqual(menu.contentColor, Theme.accent), menu.minimumWidth],
                    sizes: [Theme.barFontSize, Theme.barIconSlot, Theme.barIconCanvas, Theme.barIconInk,
                        Theme.barStatusSlot, Theme.workspaceSlot, Theme.workspaceMarkerSize]};
            }
            console.log("CRYSTAL " + JSON.stringify(report));
            Qt.quit();
        }
    }
}
""".replace("WIDGET_URL", json.dumps((ROOT / "shell/modules/startmenu/Widget.qml").as_uri())), encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            report = json.loads(next(line.split("CRYSTAL ", 1)[1]
                                     for line in output.splitlines() if "CRYSTAL " in line))
            for name in ("retro-terminal", "cielo"):
                self.assertEqual(report[name]["flags"], [False, False])
                # Classic themes keep the start button without accent or minimum width.
                self.assertEqual(report[name]["menu"], [False, 0])
            self.assertEqual(report["eleven"]["flags"], [True, False])
            self.assertEqual(report["crystalshell"]["flags"], [False, True])
            self.assertEqual(report["crystalshell"]["sizes"], report["cielo"]["sizes"])
            self.assertEqual(report["eleven"]["menu"], [True, 44])
            self.assertEqual(report["crystalshell"]["menu"], [True, 40])

    def test_bundled_theme_names_are_unique_and_translated(self):
        bundled = sorted(path.stem for path in (ROOT / "themes").glob("*.json"))
        self.assertEqual(bundled, sorted(set(bundled)))
        self.assertEqual(bundled, ["cielo", "crystalshell", "eleven", "retro-terminal"])
        for name in bundled:
            self.assertTrue(valid_theme_name(name))
        accents = {theme: list(load_theme_strict(theme)["namedAccents"]) for theme in bundled}
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            labels = {name: catalog[f"startmenu.opt_{name}"] for name in bundled}
            with self.subTest(language=language):
                self.assertEqual(len(set(labels.values())), len(labels), labels)
                for theme, names in accents.items():
                    for accent in names:
                        self.assertIn(f"startmenu.accent_{accent}", catalog, f"{theme}:{accent}")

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
            self.assertEqual(found, ["cielo", "crystalshell", "eleven", "mi-tema", "retro-terminal"])
            self.assertEqual(find_theme_path("cielo", config_dir), user_themes / "cielo.json")
            self.assertEqual(find_theme_path("retro-terminal", config_dir), ROOT / "themes/retro-terminal.json")

            loaded, active = load_theme("cielo", config_dir)
            self.assertEqual(active, "cielo")
            self.assertEqual(loaded["accent"], "#123456")
            self.assertNotIn("extraUnknown", loaded)
            self.assertNotIn("unknownShape", loaded["shape"])
            self.assertNotIn("extraLight", loaded["light"])

    def test_theme_name_validation_and_config_compatibility(self):
        for good in ("a", "cielo", "retro-terminal", "tema-2", "a" * 40):
            with self.subTest(good=good):
                self.assertTrue(valid_theme_name(good))
                self.assertEqual(validate_config({"theme": {"name": good}})["theme"]["name"], good)
        for bad in ("", "Cielo", "a_b", "../etc", "a/b", "tema.json", "a" * 41, " ", "a b"):
            with self.subTest(bad=bad):
                self.assertFalse(valid_theme_name(bad))
                with self.assertLogs("swayshell.config", level="WARNING"):
                    cfg = validate_config({"theme": {"name": bad}, "bar": {"height": 30}})
                self.assertEqual(cfg["theme"], {"source": "swayshell", "name": "cielo"})
                self.assertEqual(cfg["bar"]["height"], 30)
        for non_string in (None, True, 1, [], {}):
            with self.subTest(non_string=non_string), self.assertRaises(ConfigError):
                validate_config({"theme": {"name": non_string}})
        # Configs without theme.name preserve existing theme.source and default to retro-terminal.
        self.assertEqual(validate_config({"theme": {"source": "builtin"}})["theme"],
                         {"source": "builtin", "name": DEFAULT_THEME})
        self.assertEqual(validate_config({"theme": "catppuccin-mocha"})["theme"],
                         {"source": "swayshell", "name": "retro-terminal"})
        self.assertEqual(validate_config({"theme": {"name": "catppuccin-mocha", "source": "builtin"}})["theme"],
                         {"source": "builtin", "name": "retro-terminal"})
        self.assertEqual(load_theme("catppuccin-mocha")[1], "retro-terminal")
        with self.assertLogs("swayshell.config", level="WARNING"):
            self.assertEqual(load_theme("windows")[1], "cielo")

    def test_oversized_symlink_and_invalid_themes_fall_back_with_warning(self):
        valid = {
            "base": "#202020", "surface": "#2d2d2d", "text": "#ffffff", "muted": "#a1a1a1",
            "accent": "#0078d4", "warning": "#ffb900", "critical": "#e81123",
        }
        with tempfile.TemporaryDirectory() as directory:
            config_dir = Path(directory) / "swayshell"
            user_themes = config_dir / "themes"
            user_themes.mkdir(parents=True)

            # A file >= 64 KiB is rejected and Cielo is used with a warning.
            oversized = {**valid, "padding": "x" * THEME_MAX_BYTES}
            (user_themes / "huge.json").write_text(json.dumps(oversized), encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_theme_strict("huge", config_dir)
            with self.assertLogs("swayshell.config", level="WARNING"):
                data, active = load_theme("huge", config_dir)
            self.assertEqual(active, "cielo")
            self.assertEqual(data["base"], "#202020")
            self.assertNotIn("huge", discover_themes(config_dir))

            # Symlinked theme file is rejected.
            real = Path(directory) / "outside.json"
            real.write_text(json.dumps(valid), encoding="utf-8")
            (user_themes / "linked.json").symlink_to(real)
            with self.assertRaises(ConfigError):
                load_theme_strict("linked", config_dir)
            with self.assertLogs("swayshell.config", level="WARNING"):
                _, active = load_theme("linked", config_dir)
            self.assertEqual(active, "cielo")
            self.assertNotIn("linked", discover_themes(config_dir))

            # Malformed JSON and strict field validation failures.
            (user_themes / "broken.json").write_text("{broken", encoding="utf-8")
            with self.assertLogs("swayshell.config", level="WARNING"):
                _, active = load_theme("broken", config_dir)
            self.assertEqual(active, "cielo")

            # A corrupt Cielo override falls back to the bundled Cielo file.
            (user_themes / "cielo.json").write_text('{"base": "bad"}', encoding="utf-8")
            with self.assertLogs("swayshell.config", level="WARNING"):
                data, active = load_theme("cielo", config_dir)
            self.assertEqual(active, "cielo")
            self.assertEqual(data["base"], "#202020")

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
            {**valid, "barBackgroundMode": "auto"},
            {**valid, "panelMode": "auto"},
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
                return run_in_group(
                    [*cli, *args], timeout=10, env=env,
                )

            # List themes before activation: default theme is marked active.
            listed = run("appearance", "theme")
            self.assertEqual(listed.returncode, 0, listed.stderr)
            self.assertEqual(listed.stdout.splitlines(), [
                "  cielo", "  crystalshell", "  eleven", "  mi-tema", "* retro-terminal",
            ])

            # Activate cielo theme.
            activate = run("appearance", "theme", "cielo")
            self.assertEqual(activate.returncode, 0, activate.stderr)
            self.assertEqual(json.loads(config.read_text())["theme"], {"name": "cielo"})
            state = json.loads(runtime.read_text())
            self.assertEqual(state["themeName"], "cielo")
            self.assertEqual(state["theme"]["accent"], "#3b9eea")
            self.assertEqual(state["theme"]["shape"]["switch"], "pill")

            # Listing now marks cielo active.
            listed = run("appearance", "theme")
            self.assertEqual(listed.returncode, 0, listed.stderr)
            self.assertEqual(listed.stdout.splitlines(), [
                "* cielo", "  crystalshell", "  eleven", "  mi-tema", "  retro-terminal",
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

            # Applying a config with a missing theme falls back to Cielo with a warning.
            config.write_text(json.dumps({"version": 1, "theme": {"name": "desaparecido"}}), encoding="utf-8")
            applied = run("apply")
            self.assertEqual(applied.returncode, 0, applied.stderr)
            self.assertIn("desaparecido", applied.stderr)
            fallback_state = json.loads(runtime.read_text())
            self.assertEqual(fallback_state["themeName"], "cielo")
            self.assertEqual(fallback_state["theme"]["base"], "#202020")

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
            assert.equal(cielo.accent, '#3b9eea');
            assert.equal(cielo.font, 'JetBrainsMono Nerd Font');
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
            assert.equal(context.sanitize({...baseRuntime, themeName: '../bad'}).themeName, 'cielo');
            assert.equal(context.sanitize({...baseRuntime, themeName: 'catppuccin-mocha'}).themeName, 'retro-terminal');
            assert.equal(context.sanitize({...baseRuntime, themeName: 123}), null);
        """
        result = subprocess.run(  # noqa: S603 - resolved node, local Resolved.js validation
            [shutil.which("node"), "-e", script,
             str(ROOT / "shell/core/Resolved.js"),
             str(ROOT / "themes/cielo.json"),
             str(ROOT / "themes/retro-terminal.json")],
            text=True, capture_output=True, timeout=10, check=False,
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
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)
            data = json.loads(next(line.split("CIELO ", 1)[1]
                                   for line in output.splitlines() if "CIELO " in line))
            self.assertEqual(data["dark"], {
                "base": "#202020", "surface": "#2d2d2d", "accent": "#3b9eea", "font": "JetBrainsMono Nerd Font",
                "switchShape": "pill", "controlRadius": 4, "panelRadius": 8, "rowStyle": "card",
            })
            self.assertEqual(data["light"], {"base": "#f3f3f3", "accent": "#0067c0"})
            self.assertEqual(data["overridden"], {"base": "#202020", "accent": "#123456"})

    # Status tokens (#182). Theme.qml keeps two literal inks per token (for dark and for light surfaces) and
    # picks, with Theme.contrast, the one that reads better against the real `surface`. The tests mirror that.
    STATUS_NAMES = ("statusGood", "statusWarn", "statusBad")
    THEME_QML = ROOT / "shell/core/Theme.qml"
    STATUS_FORBIDDEN_WORDS = ("palette", "livePalette", "selectedTheme", "bundled", "themes", "tone", "accent", "light")
    # Closed list of Security/Firewall/SELinux QML files allowed to hold fixed colors: empty, none does today.
    FIXED_COLOR_EXCEPTIONS = frozenset()

    @classmethod
    def theme_qml_lines(cls):
        return cls.THEME_QML.read_text(encoding="utf-8").splitlines()

    @classmethod
    def status_inks(cls):
        """Return {token: {"dark": hex, "light": hex}} read from the literal declarations in Theme.qml."""
        lines = cls.theme_qml_lines()
        found = {}
        for name in cls.STATUS_NAMES:
            for variant, suffix in (("dark", "ForDark"), ("light", "ForLight")):
                pattern = re.compile(rf'^\s*readonly property color {name}{suffix}: "(#[0-9a-f]{{6}})"\s*$')
                matches = [m.group(1) for m in map(pattern.match, lines) if m]
                if len(matches) == 1:
                    found.setdefault(name, {})[variant] = matches[0]
        return found

    @staticmethod
    def relative_luminance(color):
        # Same formula as Theme.luminance in shell/core/Theme.qml.
        channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        r, g, b = (value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    @classmethod
    def contrast_ratio(cls, first, second):
        # Same formula as Theme.contrast in shell/core/Theme.qml.
        a = cls.relative_luminance(first) + 0.05
        b = cls.relative_luminance(second) + 0.05
        return max(a, b) / min(a, b)

    @classmethod
    def status_pick(cls, inks, surface):
        # Same rule as Theme.qml: `contrast(dark, surface) >= contrast(light, surface) ? dark : light`.
        if cls.contrast_ratio(inks["dark"], surface) >= cls.contrast_ratio(inks["light"], surface):
            return inks["dark"]
        return inks["light"]

    @staticmethod
    def solid_rgb(color):
        # Theme.contrast only reads r, g and b: "#aarrggbb" (or "#rrggbb") keeps its last six digits.
        return "#" + color[-6:].lower()

    @classmethod
    def effective_tones(cls, theme, light, palette=None, live=None):
        """Return the solid {base, surface} colors Theme.qml paints for a theme in dark or light mode.

        Mirrors Theme.tone() with source "swayshell". Per key the first value found wins: the user's live
        palette (`live`, Theme.livePalette, in any mode), the resolved `palette` (Theme.palette), the selected
        theme, then the bundled retro-terminal one. Light mode reads each source's `light` object, dark mode its
        top-level keys, whatever the theme's own `panelMode`. A palette that owns a `base` is a resolved theme
        (Theme.hasResolvedTheme): the selected theme is then the bundled one and `theme` is ignored. A missing
        base is white or black and a missing surface is the base. `light` is true for panelMode "light" or for
        "auto" on a theme whose panelMode is "light".
        """
        bundled = load_json(ROOT / "themes/retro-terminal.json")
        palette = palette if isinstance(palette, dict) else {}
        live = live if isinstance(live, dict) else {}
        selected = bundled if "base" in palette else theme

        def layer(data):
            part = data.get("light") if light else data
            return part if isinstance(part, dict) else {}

        def tone(key):
            chain = (live.get(key), layer(palette).get(key), layer(selected).get(key), layer(bundled).get(key))
            return next((value for value in chain if value), None)

        base = tone("base") or ("#ffffff" if light else "#000000")
        surface = tone("surface") or base
        return {"base": cls.solid_rgb(base), "surface": cls.solid_rgb(surface)}

    # Quoted names Qt reads as colors (SVG color keywords); "transparent" is deliberately not one of them.
    COLOR_NAMES = frozenset("""
        aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet brown
        burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan
        darkgoldenrod darkgray darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid
        darkred darksalmon darkseagreen darkslateblue darkslategray darkslategrey darkturquoise darkviolet
        deeppink deepskyblue dimgray dimgrey dodgerblue firebrick floralwhite forestgreen fuchsia gainsboro
        ghostwhite gold goldenrod gray green greenyellow grey honeydew hotpink indianred indigo ivory khaki
        lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan lightgoldenrodyellow
        lightgray lightgreen lightgrey lightpink lightsalmon lightseagreen lightskyblue lightslategray
        lightslategrey lightsteelblue lightyellow lime limegreen linen magenta maroon mediumaquamarine
        mediumblue mediumorchid mediumpurple mediumseagreen mediumslateblue mediumspringgreen mediumturquoise
        mediumvioletred midnightblue mintcream mistyrose moccasin navajowhite navy oldlace olive olivedrab
        orange orangered orchid palegoldenrod palegreen paleturquoise palevioletred papayawhip peachpuff peru
        pink plum powderblue purple rebeccapurple red rosybrown royalblue saddlebrown salmon sandybrown
        seagreen seashell sienna silver skyblue slateblue slategray slategrey snow springgreen steelblue tan
        teal thistle tomato turquoise violet wheat white whitesmoke yellow yellowgreen
    """.split())  # noqa: SIM905 - keep the multi-line literal, easier to review than one huge list
    NUMBER_LITERAL = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
    QUOTED_NAME = re.compile(r"""(["'])([A-Za-z]+)\1""")

    @staticmethod
    def skip_string(text, start):
        """Return the index just past the string literal that opens at text[start] (a lone quote ends at EOL)."""
        quote, index = text[start], start + 1
        while index < len(text) and text[index] != quote and (quote == "`" or text[index] != "\n"):
            index += 2 if text[index] == "\\" else 1
        return min(index + 1, len(text))

    @classmethod
    def strip_qml_comments(cls, text):
        """Drop // and /* */ comments but keep string literals whole (a `//` inside "https://x" is not one)."""
        out, index = [], 0
        while index < len(text):
            if text[index] in "\"'`":
                end = cls.skip_string(text, index)
                out.append(text[index:end])
                index = end
            elif text.startswith("//", index):
                end = text.find("\n", index)
                index = len(text) if end < 0 else end
            elif text.startswith("/*", index):
                end = text.find("*/", index + 2)
                index = len(text) if end < 0 else end + 2
                out.append(" ")
            else:
                out.append(text[index])
                index += 1
        return "".join(out)

    @classmethod
    def call_arguments(cls, text, open_paren):
        """Return (top-level arguments, index of the closing paren) of the call opened at text[open_paren]."""
        depth, arguments, current, index = 0, [], [], open_paren
        while index < len(text):
            char = text[index]
            if char in "\"'`":
                end = cls.skip_string(text, index)
                current.append(text[index:end])
                index = end
                continue
            if char in "([{":
                depth += 1
                if depth > 1:
                    current.append(char)
            elif char in ")]}":
                depth -= 1
                if depth == 0:
                    arguments.append("".join(current).strip())
                    return arguments, index
                current.append(char)
            elif char == "," and depth == 1:
                arguments.append("".join(current).strip())
                current = []
            else:
                current.append(char)
            index += 1
        return None

    @classmethod
    def is_quoted_color_name(cls, argument):
        named = cls.QUOTED_NAME.fullmatch(argument)
        return bool(named) and named.group(2).lower() != "transparent"

    @classmethod
    def fixed_calls_in(cls, text):
        """Qt.rgba/hsla/hsva with a literal color channel; Qt.tint/lighter/darker given a quoted color name."""
        found = []
        for match in re.finditer(r"\bQt\.(rgba|hsla|hsva|tint|lighter|darker)\s*\(", text):
            parsed = cls.call_arguments(text, match.end() - 1)
            if parsed is None:
                continue
            arguments, end = parsed
            if match.group(1) in ("rgba", "hsla", "hsva"):
                # The first three arguments are the color channels; a literal alpha stays allowed.
                fixed = any(cls.NUMBER_LITERAL.fullmatch(argument) for argument in arguments[:3])
            else:
                # Hex literals are reported by the hex rule.
                colors = arguments[:2] if match.group(1) == "tint" else arguments[:1]
                fixed = any(cls.is_quoted_color_name(argument) for argument in colors)
            if fixed:
                found.append(text[match.start():end + 1])
        return found

    @classmethod
    def fixed_colors_in(cls, text):
        """Hex colors, quoted color names (as the value of a `color` or `*Color` property, or as a ternary
        branch) and Qt color calls that hold a literal channel or color name."""
        text = cls.strip_qml_comments(text)
        found = re.findall(r"#[0-9a-fA-F]{3,8}\b", text)
        pattern = r"""\b(?:property\s+color\s+\w+|\w*[Cc]olor)\s*:\s*(["'])([A-Za-z]+)\1"""
        found += [m.group(0) for m in re.finditer(pattern, text) if m.group(2).lower() != "transparent"]
        for match in cls.QUOTED_NAME.finditer(text):
            if match.group(2).lower() not in cls.COLOR_NAMES:
                continue
            before = text[text.rfind("\n", 0, match.start()) + 1:match.start()].strip()
            # A ternary branch: right after `?`, or after the `:` of a line that holds the `?` (or that starts
            # with the `:` of a continued ternary).
            if before.endswith("?") or (before.endswith(":") and ("?" in before or before == ":")):
                found.append(match.group(0))
        return found + cls.fixed_calls_in(text)

    def test_status_tokens_are_literals_and_pick_only_by_surface_contrast(self):
        inks = self.status_inks()
        self.assertEqual(set(inks), set(self.STATUS_NAMES))
        for name, pair in inks.items():
            self.assertEqual(set(pair), {"dark", "light"}, name)
            self.assertNotEqual(pair["dark"], pair["light"], f"{name} needs distinct dark and light inks")
        lines = self.theme_qml_lines()
        # The premise of the rule: `surface` is the theme's own surface tone, nothing derived from the status.
        self.assertIn('    readonly property color surface: tone("surface", base)', lines)
        self.assertTrue(any(re.match(r"\s*function contrast\(first: color, second: color\): real \{", line)
                            for line in lines))
        declared = set()
        for name in self.STATUS_NAMES:
            dark, light = f"{name}ForDark", f"{name}ForLight"
            expression = (rf"contrast\({dark}, surface\) >= contrast\({light}, surface\) "
                          rf"\? {dark} : {light}")
            pattern = re.compile(rf"^\s*readonly property color {name}: ({expression})\s*$")
            lines_found = [m for m in map(pattern.match, lines) if m]
            self.assertEqual(len(lines_found), 1, f"{name} must pick between its two literal inks by contrast")
            # Only literals (by name), `surface` and `contrast` appear in the expression.
            identifiers = set(re.findall(r"[A-Za-z_]\w*", lines_found[0].group(1)))
            self.assertEqual(identifiers, {"contrast", "surface", dark, light}, name)
            for word in self.STATUS_FORBIDDEN_WORDS:
                self.assertNotIn(word, lines_found[0].group(0), f"{name} must not read the theme or the palette")
            declared.update((name, dark, light))
        # Nothing else in Theme.qml or in the shell's JS reads, assigns or derives them.
        mentions = {word for line in lines for word in re.findall(r"\bstatus(?:Good|Warn|Bad)\w*", line)}
        self.assertEqual(mentions, declared)
        for path in sorted((ROOT / "shell/core").glob("*.js")):
            self.assertNotRegex(path.read_text(encoding="utf-8"), r"status(Good|Warn|Bad)", path.name)

    def test_status_tokens_reach_contrast_4_5_on_the_effective_surface_of_every_theme_and_mode(self):
        inks = self.status_inks()
        self.assertEqual(set(inks), set(self.STATUS_NAMES))
        themes = sorted((ROOT / "themes").glob("*.json"))
        self.assertGreaterEqual(len(themes), 4)
        checked = 0
        for path in themes:
            theme = load_json(path)
            for mode, light in (("dark", False), ("light", True)):
                tones = self.effective_tones(theme, light)
                for name, pair in inks.items():
                    chosen = self.status_pick(pair, tones["surface"])
                    # The pick follows the surface, then must also read on the panel base under it.
                    for where in ("surface", "base"):
                        with self.subTest(theme=path.stem, mode=mode, token=name, on=where):
                            ratio = self.contrast_ratio(chosen, tones[where])
                            self.assertGreaterEqual(ratio, 4.5, f"{chosen} on {tones[where]}: {ratio:.2f}")
                            checked += 1
        self.assertEqual(checked, len(themes) * 2 * len(inks) * 2)

    def test_status_pick_follows_a_surface_that_does_not_match_the_mode(self):
        # Eleven's own tones are light while the default panelMode is dark: the dark mode paints a light surface,
        # so choosing by `light` would put the dark-surface inks on white. The surface decides instead.
        self.assertEqual(load_json(ROOT / "config/config.default.json")["bar"]["panelMode"], "dark")
        eleven = load_json(ROOT / "themes/eleven.json")
        self.assertEqual(eleven.get("panelMode"), "light")
        surface = self.effective_tones(eleven, False)["surface"]
        self.assertGreater(self.relative_luminance(surface), 0.5)
        for name, pair in self.status_inks().items():
            self.assertEqual(self.status_pick(pair, surface), pair["light"], name)
            self.assertLess(self.contrast_ratio(pair["dark"], surface), 4.5, name)
        # And the opposite: a dark surface picks the dark inks.
        cielo = self.effective_tones(load_json(ROOT / "themes/cielo.json"), False)["surface"]
        for name, pair in self.status_inks().items():
            self.assertEqual(self.status_pick(pair, cielo), pair["dark"], name)

    def test_status_pick_follows_the_palette_and_the_live_palette_over_the_theme(self):
        inks = self.status_inks()
        cielo = load_json(ROOT / "themes/cielo.json")
        eleven = load_json(ROOT / "themes/eleven.json")
        # (theme, light, palette, live, surface that must be painted, ink side that must win). Each case flips
        # what the theme alone would pick, so the rule is checked against the surface actually painted.
        cases = {
            "palette surface light over a dark theme": (cielo, False, {"base": "#101010", "surface": "#fafafa"}, None,
                                                          "#fafafa", "light"),
            "live surface dark over a light theme": (eleven, False, None, {"surface": "#000000"}, "#000000", "dark"),
            "palette light surface dark in light mode": (eleven, True, {"base": "#ffffff", "light": {"surface": "#0b0b0b"}},
                                                          None, "#0b0b0b", "dark"),
            "live wins over the palette": (cielo, False, {"base": "#101010", "surface": "#050505"},
                                           {"surface": "#f0f0f0"}, "#f0f0f0", "light"),
        }
        for label, (theme, light, palette, live, surface, side) in cases.items():
            tones = self.effective_tones(theme, light, palette, live)
            self.assertEqual(tones["surface"], surface, label)
            alone = self.effective_tones(theme, light)["surface"]
            for name, pair in inks.items():
                with self.subTest(case=label, token=name):
                    chosen = self.status_pick(pair, tones["surface"])
                    other = pair["dark" if side == "light" else "light"]
                    self.assertEqual(chosen, pair[side])
                    # The pick is the better of the two inks on that surface and it reads (>= 4.5).
                    self.assertGreaterEqual(self.contrast_ratio(chosen, tones["surface"]),
                                            self.contrast_ratio(other, tones["surface"]))
                    self.assertGreaterEqual(self.contrast_ratio(chosen, tones["surface"]), 4.5)
                    # Without the palette the theme alone would have picked the other side.
                    self.assertEqual(self.status_pick(pair, alone), other)

    def test_resolved_palette_replaces_the_selected_theme_and_a_plain_one_does_not(self):
        eleven = load_json(ROOT / "themes/eleven.json")
        bundled = load_json(ROOT / "themes/retro-terminal.json")
        # A palette that owns `base` is a resolved theme: eleven's own keys are not read, the bundled ones are.
        resolved = self.effective_tones(eleven, False, {"base": "#202020"})
        self.assertEqual(resolved, {"base": "#202020", "surface": self.solid_rgb(bundled["surface"])})
        self.assertEqual(self.effective_tones(eleven, True, {"base": "#202020"})["surface"],
                         self.solid_rgb(bundled["light"]["surface"]))
        # Without `base` the palette is not resolved: the theme still supplies what the palette does not.
        plain = self.effective_tones(eleven, False, {"text": "#ffffff"})
        self.assertEqual(plain, self.effective_tones(eleven, False))
        self.assertEqual(self.effective_tones(eleven, False, {"surface": "#010101"})["surface"], "#010101")
        # The live palette beats both; a theme without a surface gets the bundled one, not its own base.
        self.assertEqual(self.effective_tones(eleven, False, {"base": "#202020"}, {"surface": "#0a0a0a"})["surface"],
                         "#0a0a0a")
        self.assertEqual(self.effective_tones(bundled, False, {"base": "#202020"}, {"base": "#303030"}),
                         {"base": "#303030", "surface": self.solid_rgb(bundled["surface"])})
        self.assertEqual(self.effective_tones({"base": "#abcdef"}, False)["surface"],
                         self.solid_rgb(bundled["surface"]))

    def test_two_inks_cannot_cover_every_surface(self):
        # The 4.5 guarantee covers only the surfaces of the bundled themes (above), not every surface a user may
        # paint: grays between about #343434 and #d8d8d8 and colored surfaces are not guaranteed; a mid gray leaves
        # every token under 4.5 with either ink.
        for name, pair in self.status_inks().items():
            best = max(self.contrast_ratio(ink, "#808080") for ink in pair.values())
            self.assertLess(best, 4.5, name)

    def test_fixed_color_detector_finds_what_it_must(self):
        self.assertEqual(self.fixed_colors_in('color: "#4ade80"; x: #abc'), ["#4ade80", "#abc"])
        self.assertEqual(self.fixed_colors_in("no colors, // issue #123 here\n/* #fff */"), [])
        self.assertEqual(self.fixed_colors_in('color: "red"'), ['color: "red"'])
        self.assertEqual(self.fixed_colors_in("color: Qt.rgba(0, 0, 0, 0.35)"), ["Qt.rgba(0, 0, 0, 0.35)"])
        self.assertEqual(self.fixed_colors_in("color: Theme.statusGood"), [])
        self.assertEqual(self.fixed_colors_in('color: "transparent"'), [])
        self.assertEqual(self.fixed_colors_in('color: "Transparent"'), [])
        # Named colors in a `property color` declaration and in any `color` or `*Color` property.
        self.assertEqual(self.fixed_colors_in('property color x: "green"'), ['property color x: "green"'])
        self.assertEqual(self.fixed_colors_in('border.color: "red"'), ['color: "red"'])
        self.assertEqual(self.fixed_colors_in("selectionColor: 'navy'"), ["selectionColor: 'navy'"])
        self.assertEqual(self.fixed_colors_in('labelColor: "transparent"'), [])
        # Named colors as the branch of a ternary, on one line or continued on the next.
        self.assertEqual(self.fixed_colors_in('x: ok ? "green" : Theme.text'), ['"green"'])
        self.assertEqual(self.fixed_colors_in('x: ok ? Theme.text : "red"'), ['"red"'])
        self.assertEqual(self.fixed_colors_in('x: ok ? Theme.text\n    : "red"'), ['"red"'])
        self.assertEqual(self.fixed_colors_in('x: ok ? Theme.text : "transparent"'), [])
        # Strings that are not colors, even in a ternary or next to a color word, are not reported.
        self.assertEqual(self.fixed_colors_in('x: ok ? "allow" : "deny"; y: z === "red" ? 1 : 2'), [])
        # Color calls: a literal channel (alpha excepted) or a quoted color name is a fixed color.
        self.assertEqual(self.fixed_colors_in("color: Qt.rgba(0,0,0,Theme.x)"), ["Qt.rgba(0,0,0,Theme.x)"])
        self.assertEqual(self.fixed_colors_in("color: Qt.rgba(Theme.base.r, Theme.base.g, 0, 0.35)"),
                         ["Qt.rgba(Theme.base.r, Theme.base.g, 0, 0.35)"])
        self.assertEqual(self.fixed_colors_in("color: Qt.rgba(Theme.base.r, Theme.base.g, Theme.base.b, 0.35)"), [])
        self.assertEqual(self.fixed_colors_in("color: Qt.hsla(0.5, Theme.s, Theme.l, Theme.a)"),
                         ["Qt.hsla(0.5, Theme.s, Theme.l, Theme.a)"])
        self.assertEqual(self.fixed_colors_in("color: Qt.hsva(Theme.h, Theme.s, Theme.v, 1)"), [])
        self.assertEqual(self.fixed_colors_in("color: Qt.hsva(Theme.h, 1, Theme.v, Theme.a)"),
                         ["Qt.hsva(Theme.h, 1, Theme.v, Theme.a)"])
        self.assertEqual(self.fixed_colors_in('color: Qt.lighter("red", 1.2)'), ['Qt.lighter("red", 1.2)'])
        self.assertEqual(self.fixed_colors_in('color: Qt.darker("green")'), ['Qt.darker("green")'])
        self.assertEqual(self.fixed_colors_in("color: Qt.darker(Theme.accent, 1.2)"), [])
        self.assertEqual(self.fixed_colors_in('color: Qt.tint(Theme.base, "blue")'), ['Qt.tint(Theme.base, "blue")'])
        self.assertEqual(self.fixed_colors_in('color: Qt.tint("blue", Theme.base)'), ['Qt.tint("blue", Theme.base)'])
        self.assertEqual(self.fixed_colors_in("color: Qt.tint(Theme.base, Qt.rgba(1, 0, 0, Theme.a))"),
                         ["Qt.rgba(1, 0, 0, Theme.a)"])
        self.assertEqual(self.fixed_colors_in("color: Qt.tint(Theme.base, Theme.accent)"), [])
        # Comments: a `//` inside a string is not a comment, and what follows it stays visible.
        self.assertEqual(self.fixed_colors_in('url: "https://example.org/a"; color: Theme.text // #fff'), [])
        self.assertEqual(self.fixed_colors_in('url: "https://example.org/a"; color: "red"'), ['color: "red"'])
        self.assertEqual(self.fixed_colors_in('x: "a//b" + "#fff"'), ["#fff"])
        self.assertEqual(self.fixed_colors_in("x: 1 /* color: \"red\" */ // color: 'red'\ny: 2"), [])

    def test_no_fixed_colors_in_any_security_qml(self):
        # Any QML under shell/ whose path mentions security, firewall or selinux: Theme tokens only.
        # PolkitPromptWindow.qml:61 (Qt.rgba(0, 0, 0, 0.35)) is a neutral veil of the polkit prompt, not
        # Security UI, so it stays outside this glob on purpose.
        pattern = re.compile(r"security|firewall|selinux", re.IGNORECASE)
        # Shared Security components whose names do not match the glob.
        components = {"CommandConfirmationCard.qml", "MissingPackageCard.qml", "AuthorizationNotice.qml"}
        paths = sorted(path for path in (ROOT / "shell").rglob("*.qml")
                       if pattern.search(str(path.relative_to(ROOT / "shell"))) or path.name in components)
        names = {path.name for path in paths}
        self.assertNotIn("PolkitPromptWindow.qml", names)
        self.assertTrue({"FirewallView.qml", "SecurityWindow.qml", "SecurityWindowBody.qml", "FirewallService.qml", "SecurityPage.qml",
                         "SecurityCard.qml", "SelinuxService.qml", "SelinuxSummaryView.qml"} | components <= names,
                        "the glob must reach shell/core/Firewall*.qml, Selinux*.qml, SecurityWindow.qml, shell/ui/SecurityPage.qml and the cards")
        for path in paths:
            relative = str(path.relative_to(ROOT))
            with self.subTest(path=relative):
                if relative in self.FIXED_COLOR_EXCEPTIONS:
                    continue
                self.assertEqual(self.fixed_colors_in(path.read_text(encoding="utf-8")), [],
                                 "Security QML uses only Theme tokens, never literal colors")
