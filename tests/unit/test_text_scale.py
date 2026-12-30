"""Desktop text size (#214): how the QML reads textScale, sizes its panels from it and tells GTK."""
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group
from tests.unit.qml_source import code

SHELL = ROOT / "shell"
DOCS = ROOT / "docs"
QS = shutil.which("quickshell") or shutil.which("qs")


class ThemeScalingTests(unittest.TestCase):
    source = code(SHELL / "core/Theme.qml")

    def test_font_sizes_follow_the_text_scale_from_the_sizes_at_one_hundred_percent(self):
        self.assertIn("property int textScale: 100", self.source)
        self.assertIn("readonly property int bodyFontSize: Math.round(13 * textScale / 100)", self.source)
        self.assertIn("readonly property int labelFontSize: Math.round(11 * textScale / 100)", self.source)

    def test_scaled_rounds_a_size_by_the_text_scale_and_leaves_it_alone_at_one_hundred(self):
        self.assertIn("function scaled(size: real): int { return Math.round(size * textScale / 100); }", self.source)

    def test_the_panels_grow_with_the_text_and_stay_what_they_were_at_one_hundred(self):
        for name, size in (("clockPanelWidth", None), ("notificationListMaxHeight", 220), ("audioPanelWidth", 360),
                           ("audioPanelMaxHeight", 540), ("powerPanelWidth", 360), ("quickSettingsWidth", 390),
                           ("quickSettingsMaxHeight", 440), ("networkPanelWidth", 380),
                           ("networkPanelMaxHeight", 540)):
            with self.subTest(name=name):
                line = re.search(rf"property int {name}:[^\n]*", self.source)
                self.assertIsNotNone(line)
                self.assertIn("scaled(", line.group(0))
                if size is not None:
                    self.assertIn(f"scaled({size})", line.group(0))

    def test_the_text_fields_are_scaled_too(self):
        self.assertIn("readonly property int fieldWidth: scaled(200)", self.source)

    def test_the_bar_font_does_not_depend_on_the_text_scale(self):
        line = re.search(r"property int barFontSize:[^\n]*\n[^\n]*", self.source)
        self.assertIsNotNone(line)
        self.assertNotIn("textScale", line.group(0))
        self.assertNotIn("scaled(", line.group(0))
        self.assertNotIn("bodyFontSize", line.group(0))
        self.assertNotIn("labelFontSize", line.group(0))


class BarAndPanelScalingTests(unittest.TestCase):
    def test_the_battery_percentage_in_the_bar_follows_the_bar_not_the_text_scale(self):
        strip = code(SHELL / "modules/quicksettings/ElevenStatusIcons.qml")
        self.assertIn("font.pixelSize: Theme.barFontSize", strip)
        self.assertNotIn("labelFontSize", strip)
        self.assertNotIn("bodyFontSize", strip)

    def test_the_fixed_swayshell_bar_sizes_follow_the_text_scale_once(self):
        """#461: the larger of the text scale and Eleven's height factor, never both multiplied."""
        theme = code(SHELL / "core/Theme.qml")
        self.assertIn("readonly property real barScale: Math.max(textScale / 100, eleven ? barHeight / 32 : 1)", theme)
        self.assertIn("barPadding: swayLook ? scaled(8) : Math.max(2, scaled(spacing / 2))", theme)
        self.assertIn("return Math.max(workspaceSlot, contentWidth + scaled(4));", theme)
        for name, size in (("barIconSlot", 27), ("barIconCanvas", 16), ("barIconInk", 13), ("barStatusSlot", 21),
                           ("workspaceSlot", 19), ("workspaceMarkerSize", 10)):
            with self.subTest(name=name):
                line = re.search(rf"property int {name}:[^\n]*", theme)
                self.assertIsNotNone(line)
                self.assertIn(f"swayLook ? Math.round({size} * barScale)", line.group(0))

    def test_the_fixed_minimums_and_caps_of_the_bar_modules_are_scaled(self):
        icon = "Math.max(Theme.scaled(12), Math.min(Theme.scaled(24), Theme.controlHeight - Theme.scaled(8)))"
        pill = ("anchors.margins: Theme.scaled(2)", "Math.min(Theme.scaled(4),",
                "height: Theme.scaled(Theme.eleven ? 3 : 2)",
                "width: Theme.scaled(button.highlighted ? (Theme.eleven ? 16 : 12) : 6)")
        for path, scaled in (("modules/quicksettings/ElevenStatusIcons.qml", (icon,)),
                             ("modules/tasks/Widget.qml", (icon, "iconSize + Theme.scaled(16)", *pill)),
                             ("modules/quicksettings/Widget.qml", ("Math.max(Theme.scaled(44),",)),
                             ("modules/systemmenu/Widget.qml", ("minimumWidth: Theme.scaled(40)",)),
                             ("modules/startmenu/Widget.qml", ("Theme.scaled(44)", "Theme.scaled(40)"))):
            source = code(SHELL / path)
            with self.subTest(module=path):
                for expected in scaled:
                    self.assertIn(expected, source)
                self.assertNotRegex(source, r"Math\.(?:min|max)\((?:24|44),|minimumWidth: (?:40|44)\b|iconSize \+ 16"
                                            r"|Math\.max\(12, Math\.min|controlHeight - 8\b|Theme\.barScale")

    def test_the_panels_that_had_fixed_sizes_are_scaled(self):
        for path, width in (("modules/bluetooth/Panel.qml", "360"), ("modules/cpu/Panel.qml", "380"),
                            ("modules/gpu/Panel.qml", "380"), ("modules/memory/Panel.qml", "380"),
                            ("modules/temperature/Panel.qml", "380"), ("modules/display/Panel.qml", None)):
            source = code(SHELL / path)
            with self.subTest(panel=path):
                if width:
                    self.assertIn(f"implicitWidth: Theme.scaled({width})", source)
                self.assertIn("Math.min(Theme.scaled(520), contents.implicitHeight", source)
                self.assertNotRegex(source, r"Math\.min\(520\b")
                self.assertNotRegex(source, r"implicitWidth:\s*(?:360|380)\b")

    def test_the_display_panel_width_comes_from_the_scaled_field_width(self):
        self.assertIn("implicitWidth: Math.round(Theme.fieldWidth * 1.9)", code(SHELL / "modules/display/Panel.qml"))

    def test_the_task_view_tiles_are_scaled(self):
        source = code(SHELL / "core/TaskViewPanel.qml")
        self.assertIn("readonly property int tileWidth: Theme.scaled(168)", source)
        self.assertIn("readonly property int tileHeight: Theme.scaled(96)", source)


class FloatingTerminalAndDocsTests(unittest.TestCase):
    def test_the_floating_terminals_take_the_body_font_and_the_docs_say_so(self):
        source = (SHELL / "core/ThemedTerminal.js").read_text(encoding="utf-8")
        self.assertIn('":pixelsize=" + theme.bodyFontSize', source)
        themes = (DOCS / "TEMAS.md").read_text(encoding="utf-8")
        self.assertIn("`Theme.bodyFontSize` como `pixelsize` de `foot`, de 13 a 20 píxeles", themes)
        self.assertIn("llega a `20` con 150 %", themes)

    def test_the_docs_do_not_promise_the_factor_the_user_had_before(self):
        for name in ("TEMAS.md", "INSTALACION.md"):
            text = " ".join((DOCS / name).read_text(encoding="utf-8").split())
            with self.subTest(doc=name):
                self.assertNotIn("como al principio", text)
                self.assertIn("1.00 o al valor del sistema", text)


class StartMenuScalingTests(unittest.TestCase):
    def test_the_menu_and_the_palette_are_sized_with_the_text_scale(self):
        panel = code(SHELL / "modules/startmenu/Panel.qml")
        for size in (640, 720, 440, 600):
            with self.subTest(size=size):
                self.assertIn(f"Theme.scaled({size})", panel)
        self.assertNotRegex(panel, r"(?<![\w.(])(?:640|720)(?![\w)])")

    def test_the_tiles_and_rows_are_measured_from_the_font_not_fixed(self):
        for name, fixed in (("ElevenLayout", ("86", "56", "48", "52")), ("CrystalLayout", ("72", "60", "92"))):
            source = code(SHELL / f"modules/startmenu/{name}.qml")
            with self.subTest(layout=name):
                self.assertIn("FontMetrics", source)
                self.assertIn("lineSpacing", source)
                self.assertIn("tileHeight", source)
                for value in fixed:
                    # A fixed pixel height survives only as the minimum of a measured one.
                    for found in re.finditer(rf"\bheight:\s*{value}\b", source):
                        self.fail(f"{name}: fixed height {found.group(0)}")
                self.assertIn("Theme.scaled(", source)

    def test_the_eleven_tile_text_sits_in_a_block_that_follows_its_own_height(self):
        tile = code(SHELL / "modules/startmenu/ElevenTile.qml")
        self.assertIn("id: nameText", tile)
        self.assertIn("id: subtitleText", tile)
        self.assertIn("y: nameText.y + nameText.height", tile)


class ShellPropagationTests(unittest.TestCase):
    source = code(SHELL / "shell.qml")

    def test_the_theme_takes_the_declared_scale_or_one_hundred(self):
        self.assertIn("Theme.textScale = candidate.textScale ?? 100;", self.source)
        self.assertIn("root.textScaleDeclared = candidate.textScale !== null;", self.source)
        self.assertIn("property bool textScaleDeclared: false", self.source)

    def test_gtk_gets_the_factor_as_a_fifth_argument_only_when_config_json_declares_it(self):
        self.assertRegex(self.source, r"readonly property string textScale: root\.loadedRevision && root\.textScaleDeclared\s*"
                                      r"\? \(Theme\.textScale / 100\)\.toFixed\(2\) : \"\"")
        self.assertIn('"theme", gtkTheme.palette, gtkTheme.mode, gtkTheme.windowOpacity,', self.source)
        self.assertIn("...(gtkTheme.textScale ? [gtkTheme.textScale] : [])];", self.source)


class BarFootAndInstallerTests(unittest.TestCase):
    """The bar, the foot theme and the installer follow the same textScale, without a second setting."""

    def test_the_bar_height_is_scaled_only_for_the_theme_and_the_bar_window_and_stays_capped(self):
        resolved = (SHELL / "core/Resolved.js").read_text(encoding="utf-8")
        self.assertIn("Math.min(96, Math.round(height * (textScale ?? 100) / 100))", resolved)
        # The runtime keeps the configured height (the layout state must not change with the text size).
        self.assertNotIn("scaledBarHeight(bar.height", resolved)
        shell = code(SHELL / "shell.qml")
        self.assertIn("Theme.barHeight = Resolved.scaledBarHeight(candidate.bar.height, candidate.textScale);", shell)
        self.assertIn("implicitWidth: vertical ? Theme.barHeight : 0", shell)
        self.assertIn("implicitHeight: vertical ? 0 : Theme.barHeight", shell)
        self.assertNotIn("options.height", shell)

    def test_changing_the_text_scale_regenerates_the_foot_fragment(self):
        source = (ROOT / "bin/swayshellctl").read_text(encoding="utf-8")
        self.assertIn('{"theme", "theme.source", "accent", "panelMode", "font", "textScale"}', source)

    def test_the_foot_palette_carries_the_text_scale_only_when_config_json_declares_it(self):
        source = (ROOT / "scripts/sway-autostart.py").read_text(encoding="utf-8")
        self.assertIn('if "textScale" in config:', source)
        self.assertIn('palette["textScale"] = config["textScale"]', source)

    def test_the_docs_say_the_bar_foot_and_installer_follow_the_text_scale(self):
        themes = " ".join((DOCS / "TEMAS.md").read_text(encoding="utf-8").split())
        self.assertNotIn("la altura de la barra no cambia", themes.lower())
        self.assertIn("16, 18 y 21", themes)
        install = " ".join((DOCS / "INSTALACION.md").read_text(encoding="utf-8").split())
        self.assertIn("textScale", install)


class BarMarginsAndGapTests(unittest.TestCase):
    """#461: the 4 px margin of the controls, the gap between the bar sections and the state mark follow the text."""

    @staticmethod
    def gap_expressions():
        """The spacing argument that shell.qml and BarDrag.qml give to DragModel, as written in the shipped code."""
        shell = code(SHELL / "shell.qml")
        drag = code(SHELL / "core/BarDrag.qml")
        patterns = (
            (shell, r"DragModel\.fittedBar\(groups, widths, \{width: bar\.length, spacing: ([^\n]+?),$", 1),
            (shell, r"DragModel\.sideLimit\(bar\.length, ([^\n]+)\)$", 2),
            (shell, r"DragModel\.innerLimit\(gap, ([^\n]+)\)$", 2),
            (shell, r"DragModel\.centerLimit\(bar\.length, leftSection\.length, rightSection\.length, ([^\n]+)\)$", 1),
            (drag, r"const metrics = \{width: vertical \? height : width, spacing: ([^\n]+?), padding:", 1),
        )
        found = []
        for source, pattern, count in patterns:
            matches = re.findall(pattern, source, re.MULTILINE)
            if len(matches) != count:
                raise ValueError(f"{pattern}: {matches}")
            found.extend(matches)
        return found

    def test_the_gap_between_the_sections_is_scaled_in_the_fit_and_in_every_limit(self):
        expressions = self.gap_expressions()
        self.assertEqual(len(expressions), 7)
        for expression in expressions:
            self.assertEqual(expression, "Theme.scaled(Theme.spacing)")

    def test_the_state_mark_line_grows_with_the_text_and_is_one_pixel_at_one_hundred(self):
        source = code(SHELL / "ui/IconButton.qml")
        self.assertIn("readonly property int line: Math.max(1, Theme.scaled(1))", source)
        self.assertIn("height: 2 * line + 1", source)

    def test_the_docs_describe_the_scaled_gap_margin_and_mark(self):
        themes = " ".join((DOCS / "TEMAS.md").read_text(encoding="utf-8").split())
        self.assertIn("la mitad de `spacing`, 4 px en los temas incluidos", themes)
        self.assertIn("los márgenes del fondo y la pastilla crecen solo con el tamaño del texto", themes)
        modules = " ".join((DOCS / "MODULOS.md").read_text(encoding="utf-8").split())
        self.assertIn("(2 px y 5×5 px con 150 %)", modules)
        self.assertIn("los huecos y los iconos de los controles crecen también con su altura", themes)
        self.assertIn("los anchos mínimos de los botones de Inicio (con Eleven y Crystal), del menú del sistema (con Crystal) y de Ajustes rápidos", themes)

    def test_the_taskbar_indicator_radius_is_capped_by_half_its_height(self):
        source = code(SHELL / "modules/tasks/Widget.qml")
        self.assertIn("radius: Math.min(height / 2, (Theme.eleven ? 1.5 : 1) * Theme.textScale / 100)", source)

    @unittest.skipUnless(QS, "quickshell requerido para probar las medidas de la barra")
    def test_quickshell_control_height_and_section_gap_follow_the_text_scale_at_one_hundred_and_one_fifty(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            gaps = ", ".join(self.gap_expressions())
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core
import "core/DragModel.js" as DragModel

ShellRoot {
    Timer {
        interval: 50
        running: true
        onTriggered: {
            const report = {};
            Theme.themeName = "retro-terminal";
            Theme.barLook = "catppuccin";
            for (const scale of [100, 150]) {
                Theme.textScale = scale;
                // The shell gives Theme.barHeight the configured height scaled by the text size.
                Theme.barHeight = Math.round(26 * scale / 100);
                // Every spacing argument that shell.qml and BarDrag.qml hand to DragModel, evaluated here.
                const gaps = [GAPS];
                report[scale] = {controlHeight: Theme.controlHeight, iconSlot: Theme.barIconSlot, gaps: gaps,
                    side: DragModel.sideLimit(1000, gaps[1]), inner: DragModel.innerLimit(100, gaps[3]),
                    center: DragModel.centerLimit(1000, 200, 300, gaps[5])};
            }
            console.log("BAR_MARGINS " + JSON.stringify(report));
            Qt.quit();
        }
    }
}
""".replace("GAPS", gaps), encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group([QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env, timeout=10)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            report = json.loads(next(line.split("BAR_MARGINS ", 1)[1]
                                     for line in output.splitlines() if "BAR_MARGINS " in line))
            # 100 %: nothing changes (26 - 4 = 22 px control, 22 - 4 = 18 px icon, 8 px gap).
            self.assertEqual(report["100"]["controlHeight"], 22)
            self.assertEqual(report["100"]["iconSlot"], 18)
            self.assertEqual(report["100"]["gaps"], [8] * 7)
            self.assertEqual((report["100"]["side"], report["100"]["inner"], report["100"]["center"]),
                             (496, 84, 384))
            # 150 %: the bar is 39 px, the margin 6 px (not 4) and the gap 12 px (not 8).
            self.assertEqual(report["150"]["controlHeight"], 33)
            self.assertEqual(report["150"]["iconSlot"], 27)
            self.assertEqual(report["150"]["gaps"], [12] * 7)
            self.assertEqual((report["150"]["side"], report["150"]["inner"], report["150"]["center"]),
                             (494, 76, 376))


class SettingsButtonsTests(unittest.TestCase):
    source = code(SHELL / "modules/settings/Panel.qml")

    def test_one_button_per_choice_saves_the_percentage_and_marks_the_current_one(self):
        self.assertIn("model: [100, 115, 130, 150]", self.source)
        self.assertIn('snapshot.writer.save("textScale", String(percent))', self.source)
        self.assertIn("highlighted: (snapshot.data?.textScale ?? 100) === percent", self.source)
        self.assertIn('I18n.t(percent === 100 ? "settings.text_size_default" : "settings.text_size_percent"', self.source)
        self.assertIn("interactive: !snapshot.busy && !!snapshot.writer && !snapshot.failed", self.source)
        for key in ("settings.text_size", "settings.text_size_note"):
            self.assertIn(f'I18n.t("{key}")', self.source)


if __name__ == "__main__":
    unittest.main()
