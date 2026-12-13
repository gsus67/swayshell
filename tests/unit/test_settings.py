"""Panel Ajustes: lectura/guardado por swayshellctl, validación de color, i18n y tema."""

import json
import os
import re
import runpy
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = ROOT / "shell/modules/settings"
CLI = runpy.run_path(str(ROOT / "bin/swayshellctl"))
GLOBALS = CLI["publish"].__globals__
ConfigError = CLI["ConfigError"]
change_appearance = CLI["change_appearance"]


class SettingsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.env = {"XDG_STATE_HOME": str(self.root / "state"), "XDG_CONFIG_HOME": str(self.root / "config")}

    def run_cli(self, *args, refresh=None):
        output, self.err = StringIO(), StringIO()
        # Package probes depend on the host and would share the color-refresh subprocess mock.
        with patch.dict(os.environ, self.env, clear=True), patch("sys.argv", ["swayshellctl", *args]), \
                patch.dict(GLOBALS, service_active=lambda: False, revision=lambda *a: None,
                           package_installed=lambda _: False), \
                patch("subprocess.run", side_effect=refresh, return_value=subprocess.CompletedProcess([], 0)) as runner, \
                redirect_stdout(output), redirect_stderr(self.err):
            try:
                code = CLI["main"]()
            except (ConfigError, SystemExit) as error:
                self.err.write(str(error))
                code = error.code if isinstance(error, SystemExit) and error.code else 1
        self.refresh_calls = runner.call_args_list
        return code, output.getvalue()

    def config(self):
        return json.loads((self.root / "config/swayshell/config.json").read_text())

    def test_list_settings_reads_bar_theme_and_all_modules(self):
        code, out = self.run_cli("list", "--settings")
        data = json.loads(out)
        self.assertEqual(code, 0)
        self.assertTrue({"bar", "themeSource", "themeName", "themes", "modules"} <= data.keys())
        self.assertEqual(data["themeName"], "catppuccin-mocha")
        self.assertTrue({"catppuccin-mocha", "windows"} <= set(data["themes"]))
        ids = {row["id"] for row in data["modules"]}
        self.assertIn("clock", ids)
        self.assertFalse({"about", "settings"} & ids)

    def test_apply_saves_appearance_and_modules_keeping_foreign_settings(self):
        config = self.root / "config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"version": 1, "modules": {"clock": {"settings": {"show-date": True}}}}))
        code, _ = self.run_cli("apply", "--appearance", "accent", "#aabbcc", "--appearance", "panelMode", "light",
                               "--disable", "clock")
        self.assertEqual(code, 0)
        saved = self.config()
        self.assertEqual(saved["bar"]["accent"], "#aabbcc")
        self.assertEqual(saved["bar"]["panelMode"], "light")
        self.assertIs(saved["modules"]["clock"]["enabled"], False)
        self.assertEqual(saved["modules"]["clock"]["settings"], {"show-date": True})
        self.assertEqual(self.refresh_calls[0].args[0][1:], [
            str(ROOT / "scripts/sway-autostart.py"), "--colors-only",
        ])

    def test_appearance_refreshes_sway_colors_only_for_palette_changes(self):
        for key, value in (("accent", "#aabbcc"), ("theme", "windows"), ("theme.source", "builtin"), ("panelMode", "light")):
            with self.subTest(key=key):
                self.assertEqual(self.run_cli("appearance", key, value)[0], 0, self.err.getvalue())
                self.assertEqual(len(self.refresh_calls), 1)
                self.assertEqual(self.refresh_calls[0].args[0][1:], [
                    str(ROOT / "scripts/sway-autostart.py"), "--colors-only",
                ])
        self.assertEqual(self.run_cli("appearance", "style", "gotas")[0], 0)
        self.assertEqual(self.refresh_calls, [])
        self.assertEqual(self.run_cli("apply", "--disable", "clock")[0], 0)
        self.assertEqual(self.refresh_calls, [])

    def test_color_refresh_failure_warns_after_publishing_both_files(self):
        attempts = (
            ("appearance", "accent", "#aabbcc"),
            ("apply", "--appearance", "accent", "#bbccdd"),
            ("appearance", "accent", "#ccddee"),
        )
        failures = (subprocess.CompletedProcess([], 1), OSError(), subprocess.TimeoutExpired([], 10))
        runtime_path = self.root / "state/swayshell/resolved.json"
        for args, failure in zip(attempts, failures, strict=True):
            with self.subTest(args=args):
                def refresh(command, **options):
                    self.assertEqual(command[1:], [str(ROOT / "scripts/sway-autostart.py"), "--colors-only"])
                    self.assertEqual(self.config()["bar"]["accent"], args[-1])
                    self.assertEqual(json.loads(runtime_path.read_text())["bar"]["accent"], args[-1])
                    if isinstance(failure, Exception):
                        raise failure
                    return failure

                code, _ = self.run_cli(*args, refresh=refresh)
                self.assertEqual(code, 0, self.err.getvalue())
                self.assertIn(CLI["t"]("cli.sway_colors_failed"), self.err.getvalue())

    def test_color_must_be_rrggbb(self):
        for bad in ("#abc", "aabbcc", "#gggggg", "#aabbccdd", "red", "", "#aabbcc;x"):
            with self.subTest(value=bad), self.assertRaises(ConfigError):
                change_appearance({}, [("accent", bad)])
        for good in ("#AABBCC", "#a1b2c3", "auto"):
            self.assertEqual(change_appearance({}, [("accent", good)])["bar"]["accent"], good)
        code, _ = self.run_cli("apply", "--appearance", "accent", "#abc")
        self.assertNotEqual(code, 0)
        self.assertFalse((self.root / "config/swayshell/config.json").exists())

    def test_unknown_key_duplicates_and_unknown_modules_are_rejected(self):
        for fields in ([("bogus", "x")], [("accent", "auto"), ("accent", "auto")], [("panelMode", "neon")]):
            with self.subTest(fields=fields), self.assertRaises(ConfigError):
                change_appearance({}, fields)
        code, _ = self.run_cli("apply", "--disable", "no-such-module")
        self.assertNotEqual(code, 0)

    def test_settings_module_is_retired_and_cannot_be_toggled(self):
        # Ajustes y Acerca de se retiraron de la barra: viven en el menú de inicio.
        for module in ("settings", "about"):
            with self.subTest(module=module):
                self.assertNotEqual(self.run_cli("apply", "--disable", module)[0], 0)
                self.assertNotEqual(self.run_cli("enable", module)[0], 0)

    def test_i18n_parity_for_settings_keys(self):
        spanish = json.loads((ROOT / "i18n/es.json").read_text())
        english = json.loads((ROOT / "i18n/en.json").read_text())
        self.assertEqual(spanish.keys(), english.keys())
        used = set()
        for path in SETTINGS.glob("*.qml"):
            used.update(re.findall(r'I18n\.t\("([^"]+)"', path.read_text()))
        used = {key for key in used if not key.endswith("_")}
        self.assertFalse(used - spanish.keys(), sorted(used - spanish.keys()))

    def test_qml_uses_theme_not_hardcoded_style(self):
        for path in SETTINGS.glob("*.qml"):
            source = path.read_text()
            with self.subTest(file=path.name):
                self.assertIsNone(re.search(r'"#[0-9a-fA-F]{3,8}"', source))
                self.assertIsNone(re.search(r'font\.family:\s*"', source))
                self.assertIsNone(re.search(r'(?:radius|border\.width|pixelSize):\s*\d', source))
                self.assertNotIn("sudo", source)

    def test_appearance_lives_only_in_start_menu(self):
        self.assertFalse((SETTINGS / "Appearance.qml").exists())
        self.assertNotIn("appearance", (SETTINGS / "Panel.qml").read_text().lower())
        menu = (ROOT / "shell/modules/startmenu/Panel.qml").read_text()
        for key in ("theme", "accent", "theme.source", "style", "background.mode", "background.color"):
            self.assertIn(f'key: "{key}"', menu)
        self.assertIn('"groups"', menu)

    def test_timezone_goes_through_maintenance_terminal(self):
        source = (SETTINGS / "Panel.qml").read_text()
        self.assertIn('maintenance.run("timezone"', source)
        self.assertNotIn("set-timezone", source)

    def test_node_suite(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node no disponible")
        result = subprocess.run([node, str(ROOT / "tests/unit/settings.test.js")],  # noqa: S603
                                capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
