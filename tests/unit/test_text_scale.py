"""Desktop text size (#214): how the QML reads textScale, sizes its panels from it and tells GTK."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.qml_source import code

SHELL = ROOT / "shell"
DOCS = ROOT / "docs"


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
        self.assertIn("barPadding: swayLook ? Math.round(8 * textScale / 100) : Math.max(2, scaled(spacing / 2))", theme)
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
        self.assertIn("Math.round(Theme.fieldWidth * 1.5)", code(SHELL / "modules/display/Panel.qml"))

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
