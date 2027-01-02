import ast
import json
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))
from tests.unit.probe_process import run_in_group

from swayshell.config import configured_language, default_settings, validate_config
from swayshell.i18n import LANGUAGES, confirm, system_language, t, using_language
from swayshell.manifest import discover
from swayshell.resolve import resolve
from swayshell.system_information import fastfetch_config


class I18nTests(unittest.TestCase):
    def test_dbus_failure_messages_are_translated_in_both_catalogs(self):
        for language in LANGUAGES:
            with self.subTest(language=language), using_language(language):
                for key in ("firewall.denied", "firewall.unavailable", "firewall.timeout",
                            "firewall.runtime_denied", "firewall.runtime_cancelled",
                            "firewall.runtime_already_exists", "firewall.runtime_not_enabled",
                            "firewall.change_uncertain", "firewall.confirm_zone",
                            "firewall.runtime_uncertain", "firewall.rule_partial", "firewall.rule_uncertain",
                            "firewall.until_restart", "firewall.per_rule_permanent",
                            "firewall.runtime_only", "firewall.permanent_only",
                            "firewall.runtime_and_permanent", "firewall.permanent_unavailable",
                            "firewall.authorization_required", "firewall.authorization_unavailable",
                            "firewall.rules_auth_hint_unavailable", "firewall.rules_unavailable"):
                    self.assertNotEqual(t(key), key)

    def test_system_language_is_the_rule_of_the_installer(self):
        # scripts/install.sh: the first of LC_ALL, LC_MESSAGES and LANG with a value (empty is unset);
        # English only for en, en_*, en-*, en.* and en@*, Spanish for anything else or nothing.
        cases = (({}, "es"), ({"LANG": "en"}, "en"), ({"LANG": "en_US.UTF-8"}, "en"), ({"LANG": "en-GB"}, "en"),
                 ({"LANG": "en.UTF-8"}, "en"), ({"LANG": "en@euro"}, "en"), ({"LANG": "english"}, "es"),
                 ({"LANG": "eng"}, "es"), ({"LANG": "C"}, "es"), ({"LANG": "POSIX"}, "es"),
                 ({"LANG": "fr_FR.UTF-8"}, "es"), ({"LANG": "es_ES.UTF-8"}, "es"), ({"LANG": "EN_US"}, "es"),
                 ({"LC_ALL": "", "LC_MESSAGES": "", "LANG": "en_US"}, "en"),
                 ({"LC_ALL": "C", "LANG": "en_US"}, "es"), ({"LC_ALL": "es", "LC_MESSAGES": "en"}, "es"),
                 ({"LC_MESSAGES": "en", "LANG": "es_ES"}, "en"), ({"LANGUAGE": "en"}, "es"))
        for variables, expected in cases:
            with self.subTest(variables=variables), patch.dict(os.environ, variables):
                for name in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
                    if name not in variables:
                        os.environ.pop(name, None)
                self.assertEqual(system_language(), expected)

    def test_system_language_agrees_with_the_function_written_in_install_sh(self):
        script = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        detector = re.search(r"^system_language\(\) \{.*?^\}", script, re.MULTILINE | re.DOTALL).group(0)
        for variables in ({}, {"LANG": ""}, {"LANG": "en"}, {"LANG": "en_US.UTF-8"}, {"LANG": "en-GB"},
                          {"LANG": "en.UTF-8"}, {"LANG": "en@euro"}, {"LANG": "english"}, {"LANG": "EN"},
                          {"LANG": "C"}, {"LANG": "fr_FR"}, {"LC_ALL": "C", "LANG": "en"},
                          {"LC_ALL": "", "LC_MESSAGES": "en", "LANG": "es"}, {"LC_MESSAGES": "es", "LANG": "en"}):
            with self.subTest(variables=variables):
                environment = {"PATH": os.defpath, **variables}
                shell = subprocess.run(  # noqa: S603 - fixed local shell and the function copied from install.sh
                    ["/usr/bin/bash", "-c", f"{detector}\nsystem_language"], env=environment,
                    capture_output=True, text=True, check=False, timeout=10)
                self.assertEqual(shell.returncode, 0, shell.stderr)
                with patch.dict(os.environ, environment, clear=True):
                    self.assertEqual(system_language(), shell.stdout.strip())

    def test_configured_language_falls_back_to_the_system_language_when_none_is_fixed(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config = home / "config.json"
            damaged = (None, b"{broken", b"", b"\xff\xfe", b"[]", b'{"a": 1, "a": 2}', b'{"x": 1e999}',
                       b'{"lang": "fr"}', b'{"lang": 1}', b'{"lang": "es", "lang": "es"}', b"[" * 2000 + b"]" * 2000)
            for content in damaged:
                for locale, expected in (("en_US.UTF-8", "en"), ("fr_FR.UTF-8", "es"), ("", "es")):
                    with self.subTest(content=content, locale=locale), patch.dict(
                            os.environ, {"LANG": locale, "LC_ALL": "", "LC_MESSAGES": ""}):
                        config.unlink(missing_ok=True)
                        if content is not None:
                            config.write_bytes(content)
                        self.assertEqual(configured_language(home), expected)
            # An explicit fallback still wins over the system, and a fixed language over both.
            with patch.dict(os.environ, {"LANG": "en_US.UTF-8", "LC_ALL": "", "LC_MESSAGES": ""}):
                config.write_bytes(b"{broken")
                self.assertEqual(configured_language(home, fallback="es"), "es")
                config.write_bytes(b'{"lang": "es", "bar": 5}')
                self.assertEqual(configured_language(home), "es")

    def test_catalog_lines_put_a_space_after_the_colon(self):
        for language in LANGUAGES:
            with self.subTest(language=language):
                lines = (ROOT / f"i18n/{language}.json").read_text(encoding="utf-8").splitlines()
                self.assertEqual([line for line in lines if re.match(r'\s*"(?:[^"\\]|\\.)*":(?! )', line)], [])

    def test_zone_confirmation_warns_about_remote_connection(self):
        for language, warning in (("es", "conexión remota"), ("en", "remote connection")):
            with self.subTest(language=language), using_language(language):
                message = t("firewall.confirm_zone", zone="home")
                self.assertIn(warning, message)
                self.assertIn("home", message)

    def test_system_shortcut_labels_are_translated_in_both_catalogs(self):
        expected = {
            "es": "Inicio de sesión automático",
            "en": "Automatic login",
        }
        for language, label in expected.items():
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text())
            self.assertEqual(messages["startmenu.autologin"], label)
            self.assertNotIn("startmenu.automount", messages)

    def test_confirm_declines_when_stdin_is_closed(self):
        with patch("sys.stdin", None), patch("builtins.input") as prompt:
            self.assertFalse(confirm("startmenu.terminal_confirm"))
        prompt.assert_not_called()

    def test_confirm_discards_what_was_typed_before_the_question(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        with open(slave) as terminal:
            def pending():
                return bool(select.select([terminal], [], [], 0)[0])

            os.write(master, b"\n")
            self.assertTrue(select.select([terminal], [], [], 5)[0])
            # An Enter left in the input would answer yes; after it is discarded the user says no.
            with patch("sys.stdin", terminal), \
                    patch("builtins.input", side_effect=lambda _prompt: "" if pending() else "n"):
                self.assertFalse(confirm("startmenu.terminal_confirm"))

    def test_confirm_only_accepts_enter_and_explicit_yes(self):
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input") as prompt:
            for accepted, answers in ((True, ("", "  ", "s", "SI", "Sí", "Y", " yes ")),
                                      (False, ("n", "NO", "maybe", "ss", "1"))):
                for answer in answers:
                    with self.subTest(answer=answer):
                        prompt.return_value = answer
                        self.assertEqual(confirm("startmenu.terminal_confirm"), accepted)
            for interruption in (EOFError, KeyboardInterrupt):
                with self.subTest(interruption=interruption):
                    prompt.side_effect = interruption
                    self.assertFalse(confirm("startmenu.terminal_confirm"))
        with patch("sys.stdin.isatty", return_value=False), patch("builtins.input") as prompt:
            self.assertFalse(confirm("startmenu.terminal_confirm"))
        prompt.assert_not_called()

    def test_fastfetch_and_proton_flathub_labels_exist_in_both_catalogs(self):
        with patch("swayshell.system_information.t", side_effect=lambda key: key):
            config = fastfetch_config({"accent": "#112233", "text": "#eeeeee", "muted": "#444444"}, "7", "2026-01-01")
        required = {"startmenu.proton_flathub_missing"}
        for module in config["modules"]:
            if isinstance(module, dict):
                required.update([module["key"]] if "key" in module else re.findall(r"startmenu\.info_\w+", module.get("format", "")))
        for language in ("es", "en"):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text())
            with self.subTest(language=language):
                self.assertFalse(required - messages.keys(), sorted(required - messages.keys()))

    def test_fastfetch_report_shows_the_themed_distribution_logo_beside_the_sections(self):
        config = fastfetch_config({"accent": "#112233", "text": "#eeeeee", "muted": "#444444"}, "7", "2026-01-01")
        self.assertEqual(config["logo"]["type"], "builtin")
        self.assertNotIn("source", config["logo"])
        self.assertEqual(config["logo"]["color"]["1"], "38;2;17;34;51")
        self.assertEqual(config["logo"]["color"]["2"], "38;2;68;68;68")
        self.assertEqual(config["logo"]["color"]["7"], "38;2;238;238;238")
        headings = [module["format"] for module in config["modules"]
                    if isinstance(module, dict) and module["type"] == "custom" and "─" in module["format"]]
        self.assertEqual(len(headings), 3)
        self.assertTrue(all(h.startswith("{#38;2;17;34;51;1}") and "{#38;2;68;68;68}" in h for h in headings))
        self.assertEqual(config["modules"][-1]["type"], "colors")
        self.assertEqual(next(module["folders"] for module in config["modules"]
                              if isinstance(module, dict) and module["type"] == "disk"), "/")
        self.assertEqual(next(module["folders"] for module in config["modules"]
                              if isinstance(module, dict) and module["type"] == "disk"), "/")

    def test_fastfetch_translated_labels_fit_the_key_column(self):
        palette = {"accent": "#112233", "text": "#eeeeee", "muted": "#444444"}
        for language in LANGUAGES:
            with self.subTest(language=language), using_language(language):
                config = fastfetch_config(palette, "7", "2026-01-01")
                labels = (module["key"] for module in config["modules"]
                          if isinstance(module, dict) and "key" in module)
                longest = max(labels, key=lambda label: len(label.encode("utf-8")))
                self.assertLess(len(longest.encode("utf-8")), config["display"]["key"]["width"], longest)

    def test_catalog_covers_python_qml_and_bundled_names(self):
        spanish = json.loads((ROOT / "i18n/es.json").read_text())
        english = json.loads((ROOT / "i18n/en.json").read_text())
        used = set()
        python_files = [*ROOT.glob("lib/swayshell/*.py"), ROOT / "scripts/sway-autostart.py",
                        ROOT / "bin/sway-barctl", ROOT / "bin/swayshellctl"]
        for path in python_files:
            for node in ast.walk(ast.parse(path.read_text())):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                        and node.func.id == "t" and isinstance(node.args[0], ast.Constant)):
                    used.add(node.args[0].value)
        for path in ROOT.glob("shell/**/*.qml"):
            source = path.read_text()
            used.update(re.findall(r'I18n\.t\("([^"]+)"', source))
            for line in source.splitlines():
                if re.search(r'(?:messageKey|errorKey|statusKey)\s*[:=]|(?:set\w*Error|replace\w*Warning)\(', line):
                    used.update(re.findall(r'"([a-z_]+\.[a-z_.]+)"', line))
            if path.name == "NetworkService.qml":
                used.update(re.findall(r'\babort\("([^"]+)"', source))
        for path in ROOT.glob("shell/modules/*/module.json"):
            used.add(json.loads(path.read_text())["nameKey"])
        installer = (ROOT / "scripts/install.sh").read_text()
        used.update(re.findall(r'\b(?:message|fail|ui_warn) (install\.\w+)', installer))
        # Un prefijo dinámico ("startmenu.accent_" + valor) debe tener claves en el catálogo.
        prefixes = {key for key in used if key.endswith("_")}
        used -= prefixes
        for prefix in prefixes:
            self.assertTrue(any(key.startswith(prefix) for key in spanish), prefix)
        self.assertFalse(used - spanish.keys(), sorted(used - spanish.keys()))
        self.assertFalse(english.keys() - spanish.keys())
        for key, value in english.items():
            with self.subTest(key=key):
                self.assertCountEqual(re.findall(r"\{\w+\}", value), re.findall(r"\{\w+\}", spanish[key]))

    def test_appearance_labels_and_catalog_keys_are_unique(self):
        def unique(pairs):
            catalog = dict(pairs)
            self.assertEqual(len(pairs), len(catalog))
            return catalog

        for language, sections in (("es", ("Barra", "Paneles", "Tema", "Fuentes", "Fondos")),
                                   ("en", ("Bar", "Panels", "Theme", "Fonts", "Wallpapers"))):
            with self.subTest(language=language):
                catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(), object_pairs_hook=unique)
                keys = ("startmenu.appearance_bar", "startmenu.appearance_panels", "startmenu.theme",
                        "startmenu.appearance_fonts", "wallpaper.title")
                self.assertEqual(tuple(catalog[key] for key in keys), sections)
                position_keys = ("startmenu.bar_position", "startmenu.opt_top", "startmenu.opt_right",
                                 "startmenu.opt_bottom", "startmenu.opt_left", "startmenu.menu_position",
                                 "startmenu.opt_button", "startmenu.opt_center")
                positions = (("Posición barra", "Arriba", "Derecha", "Abajo", "Izquierda",
                              "Posición menú", "Junto al botón", "Centrado")
                             if language == "es" else ("Bar position", "Top", "Right", "Bottom", "Left",
                                                       "Menu position", "Next to button", "Centered"))
                self.assertEqual(tuple(catalog[key] for key in position_keys), positions)
                self.assertIn("top, right, bottom", catalog["config.bar_position"])
                self.assertIn("left", catalog["config.bar_position"])
                self.assertEqual(catalog["startmenu.opt_retro-terminal"],
                                 "Terminal retro" if language == "es" else "Retro terminal")
                self.assertEqual(catalog["startmenu.accent_auto"], "Automático" if language == "es" else "Auto")
                for removed in ("startmenu.theme_source", "startmenu.opt_swayshell", "startmenu.opt_builtin",
                                "startmenu.background_color", "startmenu.background_color_description",
                                "startmenu.bar_font", "startmenu.bar_font_description", "startmenu.hex_hint",
                                "startmenu.menu_position_button_description", "startmenu.menu_position_center_description",
                                "wallpaper.path_hint", "wallpaper.color_hint"):
                    self.assertNotIn(removed, catalog)

    def test_startmenu_visible_strings_omit_package_manager_and_aur_helper_names(self):
        neutral_keys = (
            "startmenu.ai_package_install",
            "startmenu.ai_package_install_window",
            "startmenu.ai_installer_required",
            "startmenu.aur_helper_missing",
            "startmenu.aur_build_helper",
        )
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text())
            self.assertNotIn("startmenu.ai_dnf_install", catalog)
            for key in neutral_keys:
                with self.subTest(language=language, key=key):
                    self.assertIn(key, catalog)
                    self.assertNotRegex(catalog[key], r"(?i)\b(?:rpm|dnf|yay|paru)\b")

    def test_invalid_language_is_the_system_language_and_missing_translation_falls_back(self):
        # One rule everywhere: a lang that is not es or en (absent, "fr", wrong type) is the system's.
        for locale, system in (("en_US.UTF-8", "en"), ("es_ES.UTF-8", "es"), ("fr_FR.UTF-8", "es"), ("", "es")):
            with patch.dict(os.environ, {"LANG": locale, "LC_ALL": "", "LC_MESSAGES": ""}):
                defaults = validate_config({"lang": "en"})
                self.assertEqual(validate_config({})["lang"], system)
                self.assertEqual(validate_config({}, defaults)["lang"], "en")
                for invalid in ("fr", "../en", "", None, 42, [], {}):
                    with self.subTest(locale=locale, invalid=invalid):
                        self.assertEqual(validate_config({"lang": invalid}, defaults)["lang"], system)
                        self.assertEqual(validate_config({"lang": invalid})["lang"], system)
                        runtime, _ = resolve({**defaults, "lang": invalid}, {}, {}, {})
                        self.assertEqual(runtime["lang"], system)
        for invalid in ("fr", "../en", "", None, 42, [], {}):
            with self.subTest(invalid=invalid), using_language(invalid):
                self.assertEqual(t("clock.today"), "Hoy")
        catalogs = {"es": {"greeting": "Hola, {name}"}, "en": {}}
        with patch("swayshell.i18n.catalog", side_effect=catalogs.__getitem__), using_language("en"):
            self.assertEqual(t("greeting", name="Ana"), "Hola, Ana")

    def test_bundled_names_and_reports_follow_resolved_language(self):
        modules, errors = discover(ROOT / "shell/modules", official_roots=(ROOT / "shell/modules",))
        for lang, name, reason in (("es", "Reloj", "activo"), ("en", "Clock", "active")):
            with self.subTest(lang=lang):
                runtime, report = resolve(validate_config({"lang": lang}), modules, errors, {})
                self.assertEqual(runtime["modules"]["clock"]["name"], name)
                self.assertEqual(next(entry for entry in report if entry["id"] == "clock")["reason"], reason)

    def test_cli_set_applies_language_and_preserves_partial_config(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            # Without config.json the language is the system's: fix it, so that it is not the machine's.
            env = {**os.environ, "HOME": directory, "XDG_CONFIG_HOME": directory,
                   "XDG_STATE_HOME": directory, "XDG_RUNTIME_DIR": directory,
                   "LC_ALL": "", "LC_MESSAGES": "", "LANG": "es_ES.UTF-8"}
            for variable in ("SWAYSOCK", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
                env.pop(variable, None)
            cli = [sys.executable, str(ROOT / "bin/swayshellctl")]

            def run(*args):
                result = subprocess.run(  # noqa: S603 - fixed local CLI and test arguments
                    [*cli, *args], text=True, capture_output=True, check=False, timeout=10, env=env,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout

            self.assertIn("uso:", run("--help"))
            self.assertIn("Configuration applied.", run("set", "lang", "en"))
            self.assertIn("usage:", run("--help"))
            self.assertIn("clock: active", run("list"))
            config_file = base / "swayshell/config.json"
            runtime_file = config_file.with_name("resolved.json")
            defaults = json.loads((ROOT / "config/config.default.json").read_text())
            self.assertEqual(json.loads(config_file.read_text()), {
                "lang": "en", "layout": defaults["layout"], "modules": defaults["modules"],
                "bar": {"background": {"mode": "solid", "color": "auto"}},
            })
            self.assertEqual(json.loads(runtime_file.read_text())["lang"], "en")
            self.assertEqual(json.loads(run("list", "--settings"))["bar"]["background"]["mode"], "solid")
            config_file.write_text('{"lang":"en","bar":{"position":"bottom"}}')
            previous_config = config_file.read_bytes()
            previous_runtime = runtime_file.read_bytes()
            for invalid in ("fr", "../en"):
                with self.subTest(invalid=invalid):
                    rejected = subprocess.run(  # noqa: S603 - fixed local CLI and test arguments
                        [*cli, "set", "lang", invalid], text=True, capture_output=True, check=False,
                        timeout=10, env=env,
                    )
                    self.assertEqual(rejected.returncode, 2)
                    self.assertIn("invalid choice", rejected.stderr)
                    self.assertIn(repr(invalid), rejected.stderr)
                    self.assertEqual(config_file.read_bytes(), previous_config)
                    self.assertEqual(runtime_file.read_bytes(), previous_runtime)
            self.assertIn("Configuración aplicada.", run("set", "lang", "es"))
            self.assertEqual(json.loads(config_file.read_text()), {"lang": "es", "bar": {"position": "bottom"}})
            self.assertEqual(json.loads(runtime_file.read_text())["lang"], "es")
            self.assertIn("clock: activo", run("list"))

    def test_bundled_defaults_take_the_system_language_not_the_one_of_the_file(self):
        bundled = json.loads((ROOT / "config/config.default.json").read_text())
        for locale, expected in (("en_US.UTF-8", "en"), ("es_ES.UTF-8", "es"), ("fr_FR.UTF-8", "es"), ("", "es")):
            with self.subTest(locale=locale), patch.dict(
                    os.environ, {"LC_ALL": "", "LC_MESSAGES": "", "LANG": locale}):
                defaults = default_settings(bundled)
                self.assertEqual(defaults["lang"], expected)
                self.assertEqual(validate_config({}, defaults)["lang"], expected)
                # A language written in config.json still wins over the defaults.
                self.assertEqual(validate_config({"lang": "es"}, defaults)["lang"], "es")
                self.assertEqual(validate_config({"lang": "en"}, defaults)["lang"], "en")

    def test_shell_runtime_without_a_saved_language_follows_the_system_language(self):
        # config.json absent, or valid but without `lang`: resolved.json carries the system language
        # (the installer's rule), not the `es` of config.default.json; a saved language wins.
        cases = ((None, "en_US.UTF-8", "en"), (None, "fr_FR.UTF-8", "es"), (None, "", "es"),
                 (b'{"bar":{"position":"bottom"}}', "en_US.UTF-8", "en"),
                 (b'{"bar":{"position":"bottom"}}', "es_ES.UTF-8", "es"),
                 (b'{"lang":"es"}', "en_US.UTF-8", "es"), (b'{"lang":"en"}', "es_ES.UTF-8", "en"))
        for content, locale, expected in cases:
            with self.subTest(content=content, locale=locale), tempfile.TemporaryDirectory() as directory:
                env = {**os.environ, "HOME": directory, "XDG_CONFIG_HOME": directory,
                       "XDG_STATE_HOME": directory, "XDG_RUNTIME_DIR": directory,
                       "LC_ALL": "", "LC_MESSAGES": "", "LANG": locale}
                for variable in ("SWAYSOCK", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
                    env.pop(variable, None)
                config_file = Path(directory) / "swayshell/config.json"
                if content is not None:
                    config_file.parent.mkdir()
                    config_file.write_bytes(content)
                result = subprocess.run(  # noqa: S603 - fixed local CLI
                    [sys.executable, str(ROOT / "bin/swayshellctl"), "apply"],
                    text=True, capture_output=True, timeout=20, env=env, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                runtime = json.loads((config_file.parent / "resolved.json").read_text())
                self.assertEqual(runtime["lang"], expected)

    @unittest.skipUnless(QS, "quickshell requerido para probar la recarga de idioma")
    def test_shell_loads_resolved_language_and_uses_spanish_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell"
            shell.mkdir()
            for name in ("core", "ui", "modules"):
                (shell / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (base / "i18n").mkdir()
            shutil.copy(ROOT / "i18n/es.json", base / "i18n")
            (base / "i18n/en.json").write_text('{"clock.today":"Today"}')
            state = base / "swayshell"
            state.mkdir()
            runtime = {"version": 1, "revision": "first", "lang": "en", "theme": {},
                       "bar": {"position": "top", "height": 26, "margin": 4}, "layout": {}, "modules": {}}
            (state / "resolved.json").write_text(json.dumps(runtime))
            runtime["bar"].update(panelMode="light", accent="#123456")
            runtime["revision"] = "theme"
            theme = state / "theme.json"
            theme.write_text(json.dumps(runtime))
            runtime.update(revision="second", lang="../en")
            language = state / "language.json"
            language.write_text(json.dumps(runtime))
            source = (ROOT / "shell/shell.qml").read_text()
            startup = source[source.index("    property var runtime:"):source.index("    readonly property var services:")]
            loader = source[source.index("    FileView {"):source.index("    IpcHandler {")]
            probe = '''
    Process {
        id: publisher
        readonly property var commands: REPLACE_RUNTIME
    }
    Timer {
        interval: 50
        running: true
        repeat: true
        property int phase: 0
        property int attempts: 0
        onTriggered: {
            if (++attempts > 100) {
                console.log("TIMEOUT " + root.loadedRevision + " " + I18n.selectedLanguage);
                Qt.quit();
            }
            if (phase === 0 && root.loadedRevision === "first" && I18n.selectedLanguage === "en") {
                console.log("FIRST " + JSON.stringify([
                    I18n.t("clock.today"), I18n.t("module.load_error", {name: "$& {name}"}),
                    new Date(2026, 0, 1).toLocaleDateString(I18n.locale, "MMMM")]));
                publisher.command = publisher.commands[phase++];
                publisher.running = true;
            } else if (phase === 1 && root.loadedRevision === "theme" && !publisher.running) {
                console.log("THEME " + JSON.stringify([
                    Theme.panelMode, Theme.accent.toString(), panelHost.closeCalls]));
                publisher.command = publisher.commands[phase++];
                publisher.running = true;
            } else if (root.loadedRevision === "second" && I18n.selectedLanguage === "es") {
                console.log("SECOND " + JSON.stringify([I18n.t("clock.today"),
                    new Date(2026, 0, 1).toLocaleDateString(I18n.locale, "MMMM")]));
                Qt.quit();
            }
        }
    }
'''
            fixture = '''
import QtQuick
import QtCore
import Quickshell
import Quickshell.Io
import qs.core
import "core/Resolved.js" as Resolved
ShellRoot {
    id: root
    QtObject {
        id: panelHost
        property int closeCalls: 0
        function close() { closeCalls++; }
        // A layout change unloads the panel without its exit animation.
        function unload() { closeCalls++; }
    }
''' + startup + loader + probe.replace("REPLACE_RUNTIME", json.dumps([
                [sys.executable, "-c", "import os, sys; os.replace(sys.argv[1], sys.argv[2])",
                 str(replacement), str(state / "resolved.json")] for replacement in (theme, language)
            ])) + "}\n"
            (shell / "shell.qml").write_text(fixture)
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env,
                timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn('FIRST ["Today","Error al cargar $& {name}","January"]', output)
            self.assertIn('THEME ["light","#123456",1]', output)
            self.assertIn('SECOND ["Hoy","enero"]', output)
            self.assertNotIn("ReferenceError", output)
