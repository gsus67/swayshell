"""swayshellctl: messages, help and validation reported in review (B1-B12) and the V-items of the shell."""

import json
import os
import re
import runpy
import subprocess
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
CLI = runpy.run_path(str(ROOT / "bin/swayshellctl"))
GLOBALS = CLI["publish"].__globals__
ConfigError = CLI["ConfigError"]
from swayshell.i18n import using_language  # noqa: E402 - the CLI run puts lib on sys.path

LOCKED = subprocess.CompletedProcess([], 0)


class CliReportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.env = {"XDG_STATE_HOME": str(self.root / "state"), "XDG_CONFIG_HOME": str(self.root / "config")}

    def run_cli(self, *args, env=None, patches=None, run=None, which=None, installed=lambda _: False):
        output, self.err = StringIO(), StringIO()
        patched = {"service_active": lambda: False, "revision": lambda *a: None, "package_installed": installed,
                   **(patches or {})}
        extra = {"return_value": LOCKED} if run is None else {"side_effect": run}
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {**self.env, **(env or {})}, clear=True))
            stack.enter_context(patch("sys.argv", ["swayshellctl", *args]))
            stack.enter_context(patch.dict(GLOBALS, patched))
            runner = stack.enter_context(patch("subprocess.run", **extra))
            if which:
                stack.enter_context(patch("shutil.which", side_effect=which))
            stack.enter_context(redirect_stdout(output))
            stack.enter_context(redirect_stderr(self.err))
            try:
                code = CLI["main"]()
            except (ConfigError, SystemExit) as error:
                self.err.write(str(error))
                code = error.code if isinstance(error, SystemExit) else 1
        self.calls = runner.call_args_list
        return code, output.getvalue()

    def help_of(self, *args):
        code, output = self.run_cli(*args, "--help")
        self.assertEqual(code, 0, self.err.getvalue())
        return " ".join(output.split())

    def config_path(self):
        return self.root / "config/swayshell/config.json"

    def write_config(self, data):
        self.config_path().parent.mkdir(parents=True, exist_ok=True)
        self.config_path().write_text(json.dumps(data))

    # B1
    def test_first_steps_without_quickshell_or_answer_explains_itself(self):
        code, _ = self.run_cli("first-steps", which=lambda _name: None)
        self.assertEqual(code, 1)
        self.assertIn("Quickshell", self.err.getvalue())
        failed = subprocess.CompletedProcess([], 1, stdout="", stderr="")
        with patch.dict(GLOBALS, FIRST_STEPS_ATTEMPTS=1):
            code, _ = self.run_cli("first-steps", which=lambda _name: "/usr/bin/quickshell",
                                   patches={"shell_ipc": lambda *a, **k: failed})
        self.assertEqual(code, 1)
        self.assertIn("Primeros pasos", self.err.getvalue())
        self.assertIn("no responde", self.err.getvalue())

    def test_first_steps_succeeds_when_the_shell_answers_true(self):
        answered = subprocess.CompletedProcess([], 0, stdout="true\n", stderr="")
        code, _ = self.run_cli("first-steps", which=lambda _name: "/usr/bin/quickshell",
                               patches={"shell_ipc": lambda *a, **k: answered})
        self.assertEqual(code, 0, self.err.getvalue())

    # B2
    def test_restart_failure_is_reported_in_the_selected_language_without_the_dbus_text(self):
        failed = subprocess.CompletedProcess([], 1, stdout="", stderr="Failed to connect to bus: No medium found")
        code, _ = self.run_cli("restart", which=lambda _name: "/usr/bin/systemctl", run=lambda *a, **k: failed)
        self.assertEqual(code, 1)
        self.assertIn("No se pudo reiniciar swayshell.service", self.err.getvalue())
        self.assertNotIn("Failed to connect", self.err.getvalue())
        self.assertEqual(self.calls[-1].kwargs["stdin"], subprocess.DEVNULL)
        self.assertTrue(self.calls[-1].kwargs["capture_output"])

    def test_restart_timeout_and_success(self):
        def hang(*args, **kwargs):
            raise subprocess.TimeoutExpired(args[0], 60)

        code, _ = self.run_cli("restart", which=lambda _name: "/usr/bin/systemctl", run=hang)
        self.assertEqual(code, 1)
        self.assertIn("tardó demasiado", self.err.getvalue())
        code, _ = self.run_cli("restart", which=lambda _name: "/usr/bin/systemctl")
        self.assertEqual(code, 0, self.err.getvalue())

    # B3
    def test_installer_preview_without_a_display_does_not_start_qt(self):
        code, _ = self.run_cli("installer-preview")
        self.assertEqual(code, 1)
        self.assertIn("No hay pantalla gráfica", self.err.getvalue())
        self.assertEqual(self.calls, [])
        for variable in ("WAYLAND_DISPLAY", "DISPLAY", "QT_QPA_PLATFORM"):
            with self.subTest(variable=variable):
                code, _ = self.run_cli("installer-preview", env={variable: "x"})
                self.assertEqual(code, 0, self.err.getvalue())
                self.assertEqual(len(self.calls), 1)

    # B4 and B5
    def test_invalid_appearance_values_are_rejected_without_saving(self):
        for key, value in (("theme.source", "bogus"), ("style", "nope"), ("position", "diagonal"),
                           ("panelMode", "sepia"), ("dock.enabled", "maybe"), ("taskbarGrouping", "x"),
                           ("accent", "not a color"), ("background.color", "#12"), ("font", "bad;font")):
            with self.subTest(key=key):
                code, _ = self.run_cli("appearance", key, value)
                self.assertEqual(code, 1)
                self.assertIn("Valor inválido para el ajuste " + key, self.err.getvalue())
                self.assertIn("se esperaba", self.err.getvalue())
                if self.config_path().exists():
                    self.assertNotIn(value, self.config_path().read_text())

    def test_apply_appearance_tells_unknown_invalid_and_repeated_apart(self):
        code, _ = self.run_cli("apply", "--appearance", "nosuch", "x")
        self.assertEqual(code, 1)
        self.assertIn("ajuste desconocido: nosuch", self.err.getvalue())
        code, _ = self.run_cli("apply", "--appearance", "style", "nope")
        self.assertEqual(code, 1)
        self.assertIn("Valor inválido para el ajuste style", self.err.getvalue())
        code, _ = self.run_cli("apply", "--appearance", "style", "gotas", "--appearance", "style", "plano")
        self.assertEqual(code, 1)
        self.assertIn("ajuste repetido: style", self.err.getvalue())

    def test_appearance_errors_follow_the_language(self):
        self.write_config({"lang": "en"})
        with using_language("en"):
            code, _ = self.run_cli("apply", "--appearance", "nosuch", "x")
        self.assertEqual(code, 1)
        self.assertIn("unknown", self.err.getvalue())
        self.assertNotIn("desconocido", self.err.getvalue())

    # B8
    def test_unauthorized_external_modules_are_not_reported_after_appearance_changes(self):
        module = self.root / "config/swayshell/modules/probemod"
        module.mkdir(parents=True)
        (module / "module.json").write_text(json.dumps({
            "schema": 1, "id": "probemod", "name": "Probe", "widget": "Widget.qml", "network": False,
            "defaultEnabled": False, "defaultSection": "right",
        }))
        (module / "Widget.qml").write_text("import QtQuick\nimport qs.core\nBarModule {}\n")
        code, output = self.run_cli("appearance", "style", "gotas")
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertNotIn("probemod", output + self.err.getvalue())
        code, output = self.run_cli("apply", "--appearance", "style", "plano")
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertNotIn("probemod", output + self.err.getvalue())
        code, output = self.run_cli("list")
        self.assertIn("probemod", output)

    # B9 and B11
    def test_help_hides_internal_names_and_english_text(self):
        internal = re.compile(r"\b(value|operation|section|action|module_action|key)\b")
        for command in ((), ("set",), ("module",), ("move",), ("overflow",), ("appearance",), ("eleven-layout",),
                        ("apply",), ("set", "lang"), ("set", "screen-off"), ("module", "remove")):
            with self.subTest(command=command):
                text = self.help_of(*command)
                self.assertIsNone(internal.search(text), text)
                self.assertNotIn("show program", text)
                self.assertNotIn("never", text)
        self.assertIn("{left,center-left,center,center-right,right}", self.help_of("move"))
        self.assertIn("{apply,undo,tiles}", self.help_of("crystal-layout"))

    def test_incomplete_help_now_covers_every_command_and_option(self):
        set_help = self.help_of("set")
        for name in ("lang", "screen-off", "first-steps"):
            self.assertIn(name, set_help)
        top = self.help_of()
        for name in ("enable", "disable", "bar-layout", "exe-icons", "exe-saves-startup", "restart", "doctor"):
            self.assertIn(name, top)
        self.assertIn("activa uno o varios módulos", top)
        self.assertIn("distribución", self.help_of("bar-layout"))
        self.assertIn("--yes", self.help_of("update"))
        self.assertRegex(self.help_of("update"), r"--yes\s+\S+")
        self.assertRegex(self.help_of("list"), r"--json\s+\S+")
        move = self.help_of("move")
        for option in ("--before", "--after", "--index"):
            self.assertRegex(move, option + r"( \S+)?\s+\S+")
        apply = self.help_of("apply")
        self.assertIn("theme.source", apply)
        self.assertIn("panelMode", apply)

    def test_argparse_version_help_and_screen_off_help_are_spanish(self):
        self.assertNotIn("version number", self.help_of())
        self.assertIn("nunca (0)", self.help_of("set", "screen-off"))

    # B12
    def test_messages_are_capitalised_and_say_what_failed(self):
        self.assertEqual(self.run_cli("appearance", "style", "gotas")[0], 0, self.err.getvalue())
        code, _ = self.run_cli("bar-layout", "{", "{}")
        self.assertEqual(code, 1)
        self.assertIn("La distribución anterior de la barra no es un JSON válido (línea 1, columna 2)",
                      self.err.getvalue())
        code, _ = self.run_cli("bar-layout", "{}", "[1,")
        self.assertIn("La distribución nueva de la barra no es un JSON válido", self.err.getvalue())
        code, _ = self.run_cli("bar-layout", "[]", "{}")
        self.assertEqual(code, 1)
        self.assertIn("La distribución anterior de la barra no es válida: ", self.err.getvalue())

    def test_catalog_messages_start_uppercase_and_have_no_internal_phrases(self):
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for key in ("cli.bar_layout_stale", "cli.bar_layout_members", "config.invalid_id"):
                self.assertTrue(catalog[key][:1].isupper(), key)
        es = json.loads((ROOT / "i18n/es.json").read_text(encoding="utf-8"))
        self.assertNotIn("se esperaba un objeto", es["config.expected_object"])

    def test_an_invalid_id_names_the_value_and_the_rule(self):
        code, _ = self.run_cli("module", "trust", "Bad Id")
        self.assertEqual(code, 1)
        self.assertIn("Bad Id", self.err.getvalue())
        self.assertIn("minúsculas", self.err.getvalue())
        code, _ = self.run_cli("appearance", "groups", "3")
        self.assertEqual(code, 1)
        self.assertIn("'3'", self.err.getvalue())
        self.assertIn("minúsculas", self.err.getvalue())

    # V2
    def test_blur_is_only_sent_after_swayfx_was_detected(self):
        source = (ROOT / "shell/core/WindowService.qml").read_text(encoding="utf-8")
        self.assertRegex(source, r"property bool blurSupported: false")
        self.assertRegex(source, r"parse_error")
        guard = source.index("if (!service.blurSupported)")
        self.assertLess(guard, source.index('I3.dispatch("[con_id="'))

    # V4
    def test_default_theme_never_shows_the_loose_modules_and_the_tiles_together(self):
        default = json.loads((ROOT / "config/config.default.json").read_text(encoding="utf-8"))
        manifest = json.loads((ROOT / "shell/modules/quicksettings/module.json").read_text(encoding="utf-8"))
        self.assertFalse(manifest["defaultEnabled"])
        self.assertNotIn("quicksettings", json.dumps(default["bar"]))
        self.assertNotIn("quicksettings", default["modules"])
        self.assertNotIn(default["theme"]["name"], ("eleven", "crystalshell"))

    # V8
    def test_the_optional_packages_notice_accepts_either_night_light_tool(self):
        self.write_config({"modules": {"quicksettings": {"enabled": True}}})
        _, output = self.run_cli("list", installed=lambda name: name == "gammastep")
        self.assertNotIn("wlsunset", output)
        self.assertNotIn("gammastep", output)
        _, output = self.run_cli("list", installed=lambda name: name == "wlsunset")
        self.assertNotIn("wlsunset", output)
        self.assertNotIn("gammastep", output)
        _, output = self.run_cli("list", installed=lambda _name: False)
        self.assertIn("wlsunset", output)
        self.assertIn("gammastep", output)

    # V6
    def test_spanish_catalog_translates_needless_english_labels(self):
        es = json.loads((ROOT / "i18n/es.json").read_text(encoding="utf-8"))
        en = json.loads((ROOT / "i18n/en.json").read_text(encoding="utf-8"))
        expected = {
            "about.row.kernel": ("Núcleo", "Kernel"), "about.section.hardware": ("Componentes", "Hardware"),
            "startmenu.info_hardware": ("Componentes", "Hardware"), "network.speed_jitter": ("Variación de latencia", "Jitter"),
            "network.stat_ping": ("Tiempo de respuesta", "Ping"), "network.tab_hotspot": ("Punto de acceso", "Hotspot"),
            "network.hotspot": ("Punto de acceso", "Hotspot"), "startmenu.web_apps": ("Aplicaciones web", "Web apps"),
            "startmenu.gaming": ("Juegos", "Gaming"), "startmenu.firmware": ("Microprograma", "Firmware"),
            "startmenu.accent_auto": ("Automático", "Auto"), "startmenu.opt_retro-terminal": ("Terminal retro", "Retro terminal"),
        }
        for key, (spanish, english) in expected.items():
            with self.subTest(key=key):
                self.assertEqual(es[key], spanish)
                self.assertEqual(en[key], english)


if __name__ == "__main__":
    unittest.main()
