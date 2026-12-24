"""Desktop text size (#214): how the QML reads textScale, sizes its panels from it and tells GTK."""
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.qml_source import code

SHELL = ROOT / "shell"
CHOICES = (100, 115, 130, 150)


def rounded(size, percent):
    """Math.round(size * percent / 100) as JavaScript rounds it (halves go up)."""
    return int(size * percent / 100 + 0.5)


class ThemeScalingTests(unittest.TestCase):
    source = code(SHELL / "core/Theme.qml")

    def test_font_sizes_follow_the_text_scale_from_the_sizes_at_one_hundred_percent(self):
        self.assertIn("property int textScale: 100", self.source)
        self.assertIn("readonly property int bodyFontSize: Math.round(13 * textScale / 100)", self.source)
        self.assertIn("readonly property int labelFontSize: Math.round(11 * textScale / 100)", self.source)
        self.assertEqual([rounded(13, percent) for percent in CHOICES], [13, 15, 17, 20])
        self.assertEqual([rounded(11, percent) for percent in CHOICES], [11, 13, 14, 17])

    def test_scaled_rounds_a_size_by_the_text_scale_and_leaves_it_alone_at_one_hundred(self):
        self.assertIn("function scaled(size: real): int { return Math.round(size * textScale / 100); }", self.source)
        for size in (28, 66, 88, 100, 220, 280, 340, 360, 380, 390, 440, 540, 600, 640, 720):
            self.assertEqual(rounded(size, 100), size)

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
