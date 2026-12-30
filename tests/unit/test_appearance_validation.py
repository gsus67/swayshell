"""Appearance values are checked before anything is saved (config.invalid_appearance) and ids are shown trimmed."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from swayshell.config import (
    ConfigError,
    bundled_accents,
    change_appearance,
    identifier,
    invalid_appearance,
)
from swayshell.i18n import t, using_language


class AppearanceValidationTests(unittest.TestCase):
    def setUp(self):
        manager = using_language("es")
        manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)

    def expected_choices(self, *choices):
        return t("cli.expected_choices", choices=", ".join(choices))

    def test_every_choice_key_accepts_its_values_and_rejects_anything_else(self):
        cases = {
            "panelMode": (("auto", "dark", "light"), "sepia"),
            "panels.startMenuPosition": (("button", "center"), "left"),
            "position": (("top", "right", "bottom", "left"), "diagonal"),
            "dock.position": (("top", "right", "bottom", "left"), "center"),
            "dock.enabled": (("true", "false"), "maybe"),
            "dock.autohide": (("true", "false"), "maybe"),
            "panels.animation": (("true", "false"), "maybe"),
            "taskbarGrouping": (("combined", "independent"), "x"),
            "style": (("auto", "plano", "gotas"), "nope"),
            "theme.source": (("swayshell", "builtin"), "bogus"),
            "background.mode": (("auto", "solid", "glass", "transparent"), "opaque"),
            "panels.background.mode": (("auto", "solid", "glass", "transparent"), "opaque"),
        }
        for key, (valid, invalid) in cases.items():
            with self.subTest(key=key):
                for value in valid:
                    self.assertIsNone(invalid_appearance(key, value), (key, value))
                self.assertEqual(invalid_appearance(key, invalid), self.expected_choices(*valid))
                for value in ("", None, 5, valid[0].upper()):
                    self.assertIsNotNone(invalid_appearance(key, value), (key, value))

    def test_folder_color_is_auto_or_a_hex_color(self):
        for value in ("auto", "#1a2B3c"):
            with self.subTest(value=value):
                self.assertIsNone(invalid_appearance("folderColor", value))
        for value in ("", "green", "#12345", "#001122ff", "#aaaaaa\n", None, 5):
            with self.subTest(value=value):
                self.assertEqual(invalid_appearance("folderColor", value), t("cli.expected_folder_color"))

    def test_theme_name_is_a_lowercase_slug_of_at_most_forty_characters(self):
        expected = t("cli.expected_theme_name")
        for value in ("retro-terminal", "eleven", "a", "a1-b2", "x" * 40):
            with self.subTest(value=value):
                self.assertIsNone(invalid_appearance("theme", value))
        for value in ("", "Bad", "bad_name", "bad name", "x" * 41, "../etc", None, 5):
            with self.subTest(value=value):
                self.assertEqual(invalid_appearance("theme", value), expected)

    def test_icon_font_and_font_accept_up_to_sixty_four_safe_characters(self):
        expected = t("cli.expected_font")
        for key in ("iconFont", "font"):
            for value in ("", "Nerd Font 2", "JetBrains-Mono", "a" * 64):
                with self.subTest(key=key, value=value):
                    self.assertIsNone(invalid_appearance(key, value))
            for value in ("a" * 65, "bad;font", "bad_font", "tab\tfont", None, 5):
                with self.subTest(key=key, value=value):
                    self.assertEqual(invalid_appearance(key, value), expected)

    def test_text_scale_accepts_only_the_four_percentages_and_is_stored_as_a_number(self):
        for value in ("100", "115", "130", "150"):
            with self.subTest(value=value):
                self.assertIsNone(invalid_appearance("textScale", value))
                self.assertEqual(change_appearance({}, [("textScale", value)])["textScale"], int(value))
        for value in ("", "99", "120", "1.3", "150%", 130, None):
            with self.subTest(value=value):
                self.assertIn("100", invalid_appearance("textScale", value))

    def test_background_color_accepts_auto_black_or_six_digit_hex(self):
        expected = t("cli.expected_color")
        for value in ("auto", "black", "#aabbcc", "#AABBCC", "#012345"):
            with self.subTest(value=value):
                self.assertIsNone(invalid_appearance("background.color", value))
        # `black` is a literal the code accepts; any other colour name is not, nor is a short or alpha hex.
        for value in ("white", "Black", "red", "#12", "#aabbccdd", "aabbcc", "", None, 5):
            with self.subTest(value=value):
                self.assertEqual(invalid_appearance("background.color", value), expected)

    def test_accent_honours_the_named_accents_of_the_theme(self):
        expected = t("cli.expected_accent")
        named = {"teal": "#008080"}
        self.assertIsNone(invalid_appearance("accent", "teal", named))
        self.assertEqual(invalid_appearance("accent", "teal", {}), expected)
        self.assertEqual(invalid_appearance("accent", "mauve", named), expected)
        for value in ("auto", "#112233"):
            self.assertIsNone(invalid_appearance("accent", value, {}))
        for value in ("#12", "#11223344", "not a color", None, 5):
            self.assertEqual(invalid_appearance("accent", value, named), expected)
        # Without the theme's own accents the bundled ones apply, and an unknown name is still rejected.
        bundled = next(iter(bundled_accents()))
        self.assertIsNone(invalid_appearance("accent", bundled))
        self.assertEqual(invalid_appearance("accent", "zzz-not-an-accent"), expected)

    def test_change_appearance_passes_the_named_accents_to_the_check(self):
        changed = change_appearance({}, [("accent", "teal")], named_accents={"teal": "#008080"})
        self.assertEqual(changed["bar"]["accent"], "teal")
        with self.assertRaises(ConfigError) as caught:
            change_appearance({}, [("accent", "teal")], named_accents={})
        self.assertIn("Valor inválido para el ajuste accent", str(caught.exception))
        self.assertIn(t("cli.expected_accent"), str(caught.exception))

    def test_change_appearance_rejects_invalid_values_without_touching_the_original(self):
        original = {"bar": {"style": "plano"}}
        for key, value in (("panels.startMenuPosition", "left"), ("dock.position", "center"),
                           ("background.mode", "opaque"), ("panels.background.mode", "opaque"),
                           ("theme", "Bad Theme"), ("iconFont", "bad;font"), ("background.color", "red")):
            with self.subTest(key=key):
                with self.assertRaises(ConfigError) as caught:
                    change_appearance(original, [(key, value)])
                self.assertIn(f"Valor inválido para el ajuste {key}", str(caught.exception))
                self.assertEqual(original, {"bar": {"style": "plano"}})
        self.assertEqual(change_appearance(original, [("background.color", "black")])["bar"]["background"],
                         {"color": "black"})

    def test_change_appearance_rejects_a_section_that_is_not_an_object(self):
        # A hand-written value of the wrong type is a ConfigError naming the section, never a TypeError.
        cases = (
            ("style", "plano", "bar", ("bar",)),
            ("background.mode", "solid", "bar", ("bar",)),
            ("background.mode", "solid", "bar.background", ("bar", "background")),
            ("panels.animation", "true", "panels", ("panels",)),
            ("panels.startMenuPosition", "center", "panels", ("panels",)),
            ("panels.background.mode", "solid", "panels", ("panels",)),
            ("panels.background.mode", "solid", "panels.background", ("panels", "background")),
            ("dock.enabled", "true", "dock", ("dock",)),
        )
        for key, value, label, path in cases:
            for invalid in (None, 5, "x", [], [1], True):
                original = {}
                target = original
                for step in path[:-1]:
                    target = target.setdefault(step, {})
                target[path[-1]] = invalid
                with self.subTest(key=key, label=label, invalid=invalid):
                    with self.assertRaises(ConfigError) as caught:
                        change_appearance(original, [(key, value)])
                    self.assertEqual(str(caught.exception), t("config.expected_object", label=label))

    def test_change_appearance_rejects_a_theme_that_is_neither_an_object_nor_a_text(self):
        for key, value in (("theme", "eleven"), ("theme.source", "builtin")):
            for invalid in (None, 5, [], [1], True):
                original = {"theme": invalid}
                with self.subTest(key=key, invalid=invalid):
                    with self.assertRaises(ConfigError) as caught:
                        change_appearance(original, [(key, value)])
                    self.assertEqual(str(caught.exception), t("config.expected_object", label="theme"))
                    self.assertEqual(original, {"theme": invalid})

    def test_change_appearance_migrates_the_legacy_text_theme_keeping_its_name(self):
        # validate_config still accepts `"theme": "name"`, so it is a legitimate value to change.
        self.assertEqual(change_appearance({"theme": "eleven"}, [("theme.source", "builtin")])["theme"],
                         {"name": "eleven", "source": "builtin"})
        self.assertEqual(change_appearance({"theme": "eleven"}, [("theme", "cielo")])["theme"], {"name": "cielo"})
        self.assertEqual(change_appearance({}, [("theme.source", "builtin")])["theme"], {"source": "builtin"})
        self.assertEqual(change_appearance({"theme": {"name": "eleven", "source": "swayshell"}},
                                           [("theme.source", "builtin")])["theme"],
                         {"name": "eleven", "source": "builtin"})

    def test_an_invalid_id_is_shown_trimmed_to_eighty_characters_of_its_repr(self):
        value = "B" * 100
        with self.assertRaises(ConfigError) as caught:
            identifier(value)
        message = str(caught.exception)
        self.assertIn(repr(value)[:80] + ".", message)
        self.assertNotIn(repr(value)[:81], message)
        # A short value is shown whole, quotes included, and so is a value that is not text.
        with self.assertRaises(ConfigError) as caught:
            identifier("Bad Id")
        self.assertIn("'Bad Id'.", str(caught.exception))
        with self.assertRaises(ConfigError) as caught:
            identifier(5)
        self.assertIn("ID inválido: 5.", str(caught.exception))
        self.assertEqual(identifier("good-id"), "good-id")

    def test_an_unknown_setting_is_named_and_is_not_reported_as_an_invalid_value(self):
        original = {"bar": {"style": "plano"}}
        for language, expected in (("es", "ajuste desconocido: nope"), ("en", "unknown setting: nope")):
            with self.subTest(language=language), using_language(language):
                with self.assertRaises(ConfigError) as caught:
                    change_appearance(original, [("style", "gotas"), ("nope", "x")])
                self.assertEqual(str(caught.exception), expected)
        self.assertEqual(original, {"bar": {"style": "plano"}})
        # A key that only looks like a known one (case, a prefix, an empty name) is unknown too.
        for key in ("Style", "styles", "dock", "background.", ""):
            with self.subTest(key=key):
                with self.assertRaises(ConfigError) as caught:
                    change_appearance({}, [(key, "x")])
                self.assertEqual(str(caught.exception), t("cli.unknown_appearance", key=key))

    def test_a_repeated_setting_is_named_even_when_its_second_value_is_invalid(self):
        original = {"bar": {"style": "plano"}}
        for language, expected in (("es", "ajuste repetido: style"), ("en", "repeated setting: style")):
            with self.subTest(language=language), using_language(language):
                for second in ("gotas", "plano", "not-a-style"):
                    with self.assertRaises(ConfigError) as caught:
                        change_appearance(original, [("style", "plano"), ("style", second)])
                    self.assertEqual(str(caught.exception), expected)
        self.assertEqual(original, {"bar": {"style": "plano"}})
        # Different keys, each given once, are all applied.
        changed = change_appearance({}, [("style", "gotas"), ("panelMode", "dark")])
        self.assertEqual(changed["bar"], {"style": "gotas", "panelMode": "dark"})

    def test_a_setting_that_fails_the_value_check_keeps_its_own_error(self):
        # Unknown and repeated are checked first; a known, first-time key with a bad value says what it expected.
        with self.assertRaises(ConfigError) as caught:
            change_appearance({}, [("style", "round")])
        self.assertEqual(str(caught.exception), t(
            "cli.invalid_appearance", key="style", expected=self.expected_choices("auto", "plano", "gotas")))


if __name__ == "__main__":
    unittest.main()
