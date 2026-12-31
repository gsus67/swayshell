"""Tema generado de foot: escrituras, garantías de no pisar e integración con sway-autostart."""

import json
import os
import runpy
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))
from swayshell.foot_theme import (
    apply_foot_theme,
    foot_colors,
    ink,
    stub_ini,
    theme_ini,
    write_new,
)
from swayshell.i18n import t

PALETTE = {"base": "#202020", "surface": "#2d2d2d", "text": "#ffffff", "muted": "#a1a1a1",
           "accent": "#4c1d95", "warning": "#ffb900", "critical": "#e81123",
           "font": "JetBrainsMono Nerd Font", "spacing": 8}


class FootThemeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root),
                                                  "HOME": str(self.root)}))
        self.config_dir = self.root / "swayshell"
        self.foot_dir = self.root / "foot"

    def run_autostart(self, *args):
        """Run scripts/sway-autostart.py with every writable location in the temp root."""
        env = {"HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root),
               "XDG_STATE_HOME": str(self.root / "state"), "XDG_RUNTIME_DIR": str(self.root / "run"),
               "PATH": os.environ.get("PATH", "")}
        return subprocess.run(  # noqa: S603 - fixed local test script and arguments
            [sys.executable, str(ROOT / "scripts/sway-autostart.py"), *args],
            env=env, capture_output=True, text=True, check=False, timeout=60)

    def test_theme_ini_uses_the_theme_font_spacing_and_an_opaque_background(self):
        ini = theme_ini(PALETTE)
        self.assertIn("font=JetBrainsMono Nerd Font:pixelsize=14", ini)
        self.assertIn("pad=8x8", ini)
        self.assertIn("[main]", ini)
        self.assertIn("[colors-dark]", ini)
        self.assertIn("alpha=1.0", ini)
        custom = dict(PALETTE, font="Test Mono", spacing=12)
        self.assertIn("font=Test Mono:pixelsize=14", theme_ini(custom))
        self.assertIn("pad=12x12", theme_ini(custom))

    def test_theme_ini_falls_back_to_the_default_font_when_the_font_is_empty(self):
        without = {key: value for key, value in PALETTE.items() if key != "font"}
        for palette in (dict(PALETTE, font=""), without):
            with self.subTest(palette=palette):
                self.assertIn("font=JetBrainsMono Nerd Font:pixelsize=14\n", theme_ini(palette))

    def test_theme_ini_font_size_follows_the_text_scale(self):
        for scale, size in ((100, 14), (115, 16), (130, 18), (150, 21)):
            with self.subTest(textScale=scale):
                ini = theme_ini(dict(PALETTE, textScale=scale))
                self.assertIn(f"font=JetBrainsMono Nerd Font:pixelsize={size}\n", ini)
                self.assertEqual(ini.count("pixelsize="), 1)

    def test_theme_ini_keeps_fourteen_pixels_without_a_valid_text_scale(self):
        for scale in (None, 99, 0, -130, True, "130", 130.0, [130]):
            with self.subTest(textScale=scale):
                palette = dict(PALETTE) if scale is None else dict(PALETTE, textScale=scale)
                self.assertIn("font=JetBrainsMono Nerd Font:pixelsize=14\n", theme_ini(palette))

    def test_apply_writes_the_scaled_font_size_into_the_fragment(self):
        self.assertEqual(apply_foot_theme(self.config_dir, dict(PALETTE, textScale=150)), ("written", True))
        fragment = (self.foot_dir / "swayshell-theme.ini").read_text()
        self.assertIn("font=JetBrainsMono Nerd Font:pixelsize=21\n", fragment)
        self.assertEqual(fragment.count("pixelsize="), 1)

    def test_changing_the_text_scale_rewrites_the_fragment_and_leaves_the_user_file_alone(self):
        self.foot_dir.mkdir(parents=True)
        fragment = self.foot_dir / "swayshell-theme.ini"
        # A foot.ini of the user that already includes the fragment and adds their own setting.
        user_text = f"include={fragment}\n[main]\nfont=Comic:pixelsize=22\n"
        user_ini = self.foot_dir / "foot.ini"
        user_ini.write_text(user_text)
        self.assertEqual(apply_foot_theme(self.config_dir, dict(PALETTE, textScale=100)), ("edited", True))
        self.assertIn("pixelsize=14\n", fragment.read_text())
        self.assertEqual(apply_foot_theme(self.config_dir, dict(PALETTE, textScale=130)), ("edited", True))
        self.assertIn("pixelsize=18\n", fragment.read_text())
        self.assertEqual(apply_foot_theme(self.config_dir, dict(PALETTE, textScale=130)), ("edited", False))
        self.assertEqual(user_ini.read_text(), user_text)

    def test_theme_ini_maps_the_sixteen_ansi_colors_from_the_palette(self):
        ini = theme_ini(PALETTE)
        regular = ("202020", "e81123", "4c1d95", "ffb900", "4c1d95", "4c1d95", "4c1d95", "ffffff")
        expected = {
            "background": "202020", "foreground": "ffffff",
            "selection-foreground": "ffffff", "selection-background": "4c1d95",
            **{f"regular{index}": value for index, value in enumerate(regular)},
            "bright0": "a1a1a1",
            **{f"bright{index}": value for index, value in enumerate(regular) if index},
        }
        for name, value in expected.items():
            with self.subTest(name=name):
                self.assertIn(f"{name}={value}\n", ini)
        self.assertEqual(set(expected), set(foot_colors(PALETTE)) - {"cursor"})

    def test_cursor_uses_the_accent_with_its_contrasting_ink(self):
        self.assertIn("cursor=ffffff 4c1d95\n", theme_ini(PALETTE))
        light_accent = dict(PALETTE, accent="#ffd166")
        self.assertIn("cursor=000000 ffd166\n", theme_ini(light_accent))

    def test_ink_matches_the_theme_accent_text_for_more_colors(self):
        # Expected values follow contrastingInk/luminance in shell/core/Theme.qml:283-296.
        for accent, expected in (("4c1d95", "ffffff"), ("ffd166", "000000"), ("0067c0", "ffffff"),
                                 ("202020", "ffffff"), ("f3f3f3", "000000"), ("e81123", "ffffff"),
                                 ("4cc2ff", "000000"), ("0f7b0f", "ffffff"), ("c42b1c", "ffffff"),
                                 ("f468a2", "000000"), ("757575", "ffffff"), ("767676", "000000")):
            with self.subTest(accent=accent):
                self.assertEqual(ink(accent), expected)

    def test_eight_digit_palette_colors_drop_the_alpha_prefix(self):
        palette = dict(PALETTE, base="#ff202020")
        self.assertIn("background=202020\n", theme_ini(palette))

    def test_values_that_would_break_the_fragment_are_refused(self):
        for change in ({"critical": "zzzzzz"}, {"base": "#202020\nshell=x"}, {"font": "Mono\nshell=x"},
                       {"font": "Mono:size=99"}, {"spacing": "8"}, {"spacing": 65}, {"spacing": -1}):
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    theme_ini(dict(PALETTE, **change))
                with redirect_stderr(StringIO()):
                    self.assertEqual(apply_foot_theme(self.config_dir, dict(PALETTE, **change)), ("palette", False))
                self.assertFalse(self.foot_dir.exists())

    def test_apply_writes_the_fragment_and_a_stub_only_when_foot_ini_is_missing(self):
        self.assertEqual(apply_foot_theme(self.config_dir, PALETTE), ("written", True))
        fragment = self.foot_dir / "swayshell-theme.ini"
        foot_ini = self.foot_dir / "foot.ini"
        self.assertTrue(fragment.is_absolute())
        self.assertIn("alpha=1.0", fragment.read_text())
        self.assertEqual(foot_ini.read_text(), stub_ini(fragment))
        self.assertIn(f"include={fragment}", foot_ini.read_text())
        for path in (fragment, foot_ini):
            with self.subTest(path=path):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)

    def test_apply_never_overwrites_a_user_foot_ini(self):
        self.foot_dir.mkdir()
        user_ini = self.foot_dir / "foot.ini"
        user_ini.write_text("[main]\nfont=Comic:pixelsize=22\n")
        self.assertEqual(apply_foot_theme(self.config_dir, PALETTE), ("kept", True))
        self.assertEqual(user_ini.read_text(), "[main]\nfont=Comic:pixelsize=22\n")
        self.assertIn("background=202020", (self.foot_dir / "swayshell-theme.ini").read_text())

    def test_apply_regenerates_the_fragment_but_keeps_the_generated_stub(self):
        apply_foot_theme(self.config_dir, PALETTE)
        stub = self.foot_dir / "foot.ini"
        before = stub.read_bytes()
        changed = dict(PALETTE, base="#f3f3f3", text="#1b1b1b")
        self.assertEqual(apply_foot_theme(self.config_dir, changed), ("stub", True))
        self.assertEqual(stub.read_bytes(), before)
        self.assertIn("background=f3f3f3", (self.foot_dir / "swayshell-theme.ini").read_text())

    def test_apply_is_idempotent_and_reports_when_nothing_changed(self):
        self.assertEqual(apply_foot_theme(self.config_dir, PALETTE), ("written", True))
        fragment = (self.foot_dir / "swayshell-theme.ini").read_bytes()
        stub = (self.foot_dir / "foot.ini").read_bytes()
        self.assertEqual(apply_foot_theme(self.config_dir, PALETTE), ("stub", False))
        self.assertEqual((self.foot_dir / "swayshell-theme.ini").read_bytes(), fragment)
        self.assertEqual((self.foot_dir / "foot.ini").read_bytes(), stub)

    def test_apply_keeps_symlinked_and_dangling_foot_ini_without_touching_them(self):
        self.foot_dir.mkdir()
        outside = self.root / "outside.ini"
        outside.write_text("[main]\nfont=Comic:pixelsize=22\n")
        foot_ini = self.foot_dir / "foot.ini"
        for target in (outside, self.root / "missing.ini"):
            with self.subTest(target=target):
                foot_ini.unlink(missing_ok=True)
                foot_ini.symlink_to(target)
                self.assertEqual(apply_foot_theme(self.config_dir, PALETTE)[0], "kept")
                self.assertTrue(foot_ini.is_symlink())
                self.assertEqual(outside.read_text(), "[main]\nfont=Comic:pixelsize=22\n")

    def test_write_new_creates_the_file_and_never_replaces_one(self):
        self.foot_dir.mkdir()
        target = self.foot_dir / "foot.ini"
        self.assertTrue(write_new(target, b"first", 0o644))
        self.assertEqual(target.read_bytes(), b"first")
        for later in (b"second", b"third"):
            with self.subTest(later=later):
                self.assertFalse(write_new(target, later, 0o644))
                self.assertEqual(target.read_bytes(), b"first")
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)

    def test_apply_raises_when_the_foot_path_is_a_file(self):
        (self.root / "foot").write_text("not a directory")
        with self.assertRaises(OSError):
            apply_foot_theme(self.config_dir, PALETTE)

    def test_stub_contains_the_literal_include_line_with_the_absolute_path(self):
        fragment = self.foot_dir / "swayshell-theme.ini"
        self.assertTrue(fragment.is_absolute())
        self.assertEqual(stub_ini(fragment).splitlines()[2], f"include={fragment}")

    def test_theme_warning_uses_the_system_language_when_the_configured_one_is_invalid(self):
        sway_palette = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))["sway_palette"]
        self.config_dir.mkdir()
        for lang, locale, fragment in (("fr", "en_US.UTF-8", "Invalid theme"), (5, "en_US.UTF-8", "Invalid theme"),
                                       ("fr", "es_ES.UTF-8", "inválido"), (None, "es_ES.UTF-8", "inválido"),
                                       ("es", "en_US.UTF-8", "inválido"), ("en", "es_ES.UTF-8", "Invalid theme")):
            with self.subTest(lang=lang, locale=locale):
                (self.config_dir / "config.json").write_text(json.dumps({"lang": lang, "theme": "no-such-theme"}))
                env = {"LC_ALL": "", "LC_MESSAGES": "", "LANG": locale}
                with patch.dict(os.environ, env), self.assertLogs("swayshell.config", "WARNING") as logs:
                    sway_palette(self.config_dir)
                self.assertTrue(any(fragment in line for line in logs.output), logs.output)

    def test_colors_only_writes_the_foot_theme(self):
        result = self.run_autostart("--colors-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        fragment = self.foot_dir / "swayshell-theme.ini"
        foot_ini = self.foot_dir / "foot.ini"
        self.assertIn("alpha=1.0", fragment.read_text())
        self.assertEqual(foot_ini.read_text(), stub_ini(fragment))
        self.assertNotIn(t("cli.foot_user_config"), result.stderr + result.stdout)
        self.assertNotIn(t("cli.foot_theme_failed"), result.stderr + result.stdout)

    def test_preview_modes_do_not_write_the_foot_theme(self):
        for flag in ("--dry-run", "--check"):
            with self.subTest(flag=flag):
                result = self.run_autostart("--colors-only", flag)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse((self.root / "foot").exists())

    def test_foot_failure_is_reported_on_stderr(self):
        (self.root / "foot").write_text("not a directory")
        result = self.run_autostart("--colors-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(t("cli.foot_theme_failed"), result.stderr)
        self.assertNotIn(t("cli.foot_theme_failed"), result.stdout)

    def test_kept_warns_on_stderr_only_when_something_changed(self):
        self.foot_dir.mkdir()
        user_ini = self.foot_dir / "foot.ini"
        user_ini.write_text("[main]\nfont=Comic:pixelsize=22\n")
        first = self.run_autostart("--colors-only")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn(t("cli.foot_user_config"), first.stderr)
        self.assertNotIn(t("cli.foot_user_config"), first.stdout)
        again = self.run_autostart("--colors-only")
        self.assertNotIn(t("cli.foot_user_config"), again.stderr + again.stdout)
        self.config_dir.mkdir()
        (self.config_dir / "config.json").write_text(json.dumps({"version": 1, "font": "DejaVu Sans Mono"}))
        changed = self.run_autostart("--colors-only")
        self.assertIn(t("cli.foot_user_config"), changed.stderr)
        self.assertEqual(user_ini.read_text(), "[main]\nfont=Comic:pixelsize=22\n")

    def test_configured_font_wins_over_the_theme_font_in_the_fragment(self):
        self.config_dir.mkdir()
        result = self.run_autostart("--colors-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        fragment = self.foot_dir / "swayshell-theme.ini"
        self.assertIn("font=JetBrainsMono Nerd Font:pixelsize=14\n", fragment.read_text())
        (self.config_dir / "config.json").write_text(json.dumps({"version": 1, "font": "DejaVu Sans Mono"}))
        result = self.run_autostart("--colors-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("font=DejaVu Sans Mono:pixelsize=14\n", fragment.read_text())

    def test_autostart_scales_the_foot_font_size_when_config_declares_a_text_scale(self):
        self.config_dir.mkdir()
        # The custom font proves config.json validated with textScale=150 instead of falling back to defaults.
        (self.config_dir / "config.json").write_text(
            json.dumps({"version": 1, "textScale": 150, "font": "DejaVu Sans Mono"}))
        result = self.run_autostart("--colors-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        fragment = (self.foot_dir / "swayshell-theme.ini").read_text()
        self.assertIn("font=DejaVu Sans Mono:pixelsize=21\n", fragment)
        self.assertEqual(fragment.count("pixelsize="), 1)

    def test_autostart_keeps_fourteen_pixels_when_config_does_not_declare_a_text_scale(self):
        self.config_dir.mkdir()
        (self.config_dir / "config.json").write_text(json.dumps({"version": 1, "font": "DejaVu Sans Mono"}))
        result = self.run_autostart("--colors-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("font=DejaVu Sans Mono:pixelsize=14\n", (self.foot_dir / "swayshell-theme.ini").read_text())

    def test_explicit_path_leaves_the_real_foot_alone(self):
        target = self.root / "other" / "config"
        target.parent.mkdir()
        result = self.run_autostart("--colors-only", str(target))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "foot").exists())


if __name__ == "__main__":
    unittest.main()
