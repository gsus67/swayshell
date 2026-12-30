"""swayshellctl: messages, help and validation reported in review (B1-B12) and the V-items of the shell."""

import argparse
import json
import os
import re
import runpy
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

CLI = runpy.run_path(str(ROOT / "bin/swayshellctl"))
GLOBALS = CLI["publish"].__globals__
ConfigError = CLI["ConfigError"]
from swayshell.config import screen_off_minutes
from swayshell.i18n import using_language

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
            # A closed stdin: a command that starts asking must fail here, not wait at the terminal.
            stack.enter_context(patch("sys.stdin", StringIO()))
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

    def test_first_steps_stays_away_once_dismissed_and_returns_when_shown_again(self):
        asked = []

        def answer(*args, **kwargs):
            asked.append(args)
            return subprocess.CompletedProcess([], 0, stdout="true\n", stderr="")

        # Not dismissed yet: the shell is asked once.
        code, _ = self.run_cli("first-steps", which=lambda _name: "/usr/bin/quickshell", patches={"shell_ipc": answer})
        self.assertEqual((code, len(asked)), (0, 1), self.err.getvalue())
        # The user's choice is saved in the user's configuration file.
        code, _ = self.run_cli("set", "first-steps", "dismissed")
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(json.loads(self.config_path().read_text())["firstSteps"], {"dismissed": True})
        # From then on every session start exits cleanly without looking for the shell or asking it.
        asked.clear()
        for _ in range(2):
            code, _ = self.run_cli("first-steps", which=lambda _name: None, patches={"shell_ipc": answer})
            self.assertEqual((code, asked), (0, []), self.err.getvalue())
        self.assertEqual(self.calls, [])
        # Showing it again is a choice too.
        code, _ = self.run_cli("set", "first-steps", "shown")
        self.assertEqual(code, 0, self.err.getvalue())
        code, _ = self.run_cli("first-steps", which=lambda _name: "/usr/bin/quickshell", patches={"shell_ipc": answer})
        self.assertEqual((code, len(asked)), (0, 1), self.err.getvalue())

    def test_dismissed_first_steps_keeps_the_rest_of_the_configuration_and_is_reported_to_the_shell(self):
        self.write_config({"version": 1, "theme": "dark"})
        code, _ = self.run_cli("set", "first-steps", "dismissed")
        self.assertEqual(code, 0, self.err.getvalue())
        saved = json.loads(self.config_path().read_text())
        self.assertEqual((saved["theme"], saved["firstSteps"]), ("dark", {"dismissed": True}))
        code, output = self.run_cli("list", "--settings")
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertIs(json.loads(output)["firstStepsDismissed"], True)

    # B2
    def test_restart_failure_is_reported_in_the_selected_language_with_the_systemctl_detail(self):
        stderr = "Failed to connect to bus:\n\tNo medium found\x1b\x07"
        failed = subprocess.CompletedProcess([], 1, stdout="", stderr=stderr)
        code, _ = self.run_cli("restart", which=lambda _name: "/usr/bin/systemctl", run=lambda *a, **k: failed)
        self.assertEqual(code, 1)
        message = self.err.getvalue()
        # Translated message first, then the systemctl text on one line and without control characters.
        self.assertIn("No se pudo reiniciar swayshell.service: Failed to connect to bus: No medium found", message)
        self.assertNotIn("\x1b", message)
        self.assertNotIn("\x07", message)
        self.assertEqual(self.calls[-1].kwargs["stdin"], subprocess.DEVNULL)
        self.assertTrue(self.calls[-1].kwargs["capture_output"])
        self.assertEqual(self.calls[-1].kwargs["timeout"], 60)
        self.assertEqual(self.calls[-1].args[0][1:], ["--user", "restart", "swayshell.service"])
        self.write_config({"lang": "en"})
        with using_language("en"):
            code, _ = self.run_cli("restart", which=lambda _name: "/usr/bin/systemctl", run=lambda *a, **k: failed)
        self.assertEqual(code, 1)
        self.assertIn("Could not restart swayshell.service: Failed to connect to bus: No medium found",
                      self.err.getvalue())
        self.assertNotIn("No se pudo", self.err.getvalue())

    def test_restart_failure_without_stderr_keeps_the_plain_message(self):
        failed = subprocess.CompletedProcess([], 1, stdout="", stderr="  \n ")
        code, _ = self.run_cli("restart", which=lambda _name: "/usr/bin/systemctl", run=lambda *a, **k: failed)
        self.assertEqual(code, 1)
        self.assertIn("No se pudo reiniciar swayshell.service", self.err.getvalue())
        self.assertNotIn("swayshell.service:", self.err.getvalue())

    def test_restart_timeout_and_success(self):
        def hang(*args, **kwargs):
            raise subprocess.TimeoutExpired(args[0], 60)

        code, _ = self.run_cli("restart", which=lambda _name: "/usr/bin/systemctl", run=hang)
        self.assertEqual(code, 1)
        self.assertIn("tardó demasiado", self.err.getvalue())
        code, _ = self.run_cli("restart", which=lambda _name: "/usr/bin/systemctl")
        self.assertEqual(code, 0, self.err.getvalue())

    def test_a_failed_agent_restart_still_restarts_the_bar_and_is_reported(self):
        unit = self.root / "config/systemd/user/swayshell-polkit.service"
        unit.parent.mkdir(parents=True)
        unit.write_text("[Service]\n# mine\n")
        (self.root / "config/swayshell").mkdir()
        (self.root / "config/swayshell/app").symlink_to(Path(__file__).resolve().parents[2])

        def systemctl(args, **options):
            return subprocess.CompletedProcess(args, int("try-restart" in args), stdout="", stderr="")

        code, _ = self.run_cli("restart", which=lambda _name: "/usr/bin/systemctl", run=systemctl)
        self.assertEqual(code, 1)
        self.assertIn("try-restart swayshell-polkit.service", self.err.getvalue())
        self.assertEqual(self.calls[-1].args[0][1:], ["--user", "restart", "swayshell.service"])

    def test_restart_as_root_is_refused_before_touching_anything(self):
        with patch("os.geteuid", return_value=0):
            code, _ = self.run_cli("restart", which=lambda _name: "/usr/bin/systemctl")
        self.assertEqual(code, 1)
        self.assertIn("como root", self.err.getvalue())
        self.assertEqual(self.calls, [])
        self.assertFalse((self.root / "config").exists())

    def test_update_and_rollback_as_root_are_refused_before_touching_anything(self):
        for args in (("update",), ("update", "--yes"), ("update", "--rollback", "--yes")):
            with self.subTest(args=args), patch("os.geteuid", return_value=0):
                code, output = self.run_cli(*args)
                self.assertEqual(code, 1)
                self.assertIn("como root", output)
                self.assertEqual(self.calls, [])
                # Nothing is created: neither the state lock nor the configuration.
                self.assertEqual(list(self.root.iterdir()), [])

    def test_a_second_signal_during_a_restart_does_not_cut_the_undo_short(self):
        steps = []

        @contextmanager
        def refreshed(_root):
            try:
                yield
            except BaseException:  # reraises - record the undo and send the signals, then let the failure go on.
                # What the user or the service manager may send while the units are being put back.
                for signum in (signal.SIGINT, signal.SIGTERM):
                    os.kill(os.getpid(), signum)
                steps.append("undone")
                raise

        def interrupted(*args, **kwargs):
            os.kill(os.getpid(), signal.SIGTERM)

        handlers = [signal.getsignal(signum) for signum in CLI["TRANSACTION_SIGNALS"]]
        with patch("swayshell.units.refreshed", refreshed):
            code, _ = self.run_cli("restart", which=lambda _name: "/usr/bin/systemctl", run=interrupted)
        self.assertEqual((code, steps), (1, ["undone"]), self.err.getvalue())
        self.assertEqual([signal.getsignal(signum) for signum in CLI["TRANSACTION_SIGNALS"]], handlers)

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
                # "never" is a literal value of screen-off: it may only appear as that accepted literal.
                self.assertNotIn("never", text.replace("nunca o never", ""))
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
        self.assertIn("nunca o never (0)", self.help_of("set", "screen-off"))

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

    # Items of the second review: each test fails if the behaviour it names is removed or inverted.
    def make_external_module(self):
        module = self.root / "config/swayshell/modules/probemod"
        module.mkdir(parents=True)
        (module / "module.json").write_text(json.dumps({
            "schema": 1, "id": "probemod", "name": "Probe", "widget": "Widget.qml", "network": False,
            "defaultEnabled": False, "defaultSection": "right",
        }))
        (module / "Widget.qml").write_text("import QtQuick\nimport qs.core\nBarModule {}\n")

    def test_the_pending_authorization_notice_depends_on_what_the_command_changes(self):
        unrelated = CLI["unrelated_to_modules"]
        base = {"if_missing": False, "appearance": [], "enable": [], "disable": [], "setting": []}

        def case(action, **changes):
            return argparse.Namespace(action=action, **{**base, **changes})

        style = [("style", "plano")]
        for args in (case("appearance"), case("set"), case("apply", appearance=style)):
            with self.subTest(action=args.action, appearance=args.appearance):
                self.assertTrue(unrelated(args))
        for args in (case("enable"), case("disable"), case("list"), case("move"), case("apply"),
                     case("apply", appearance=style, enable=["clock"]),
                     case("apply", appearance=style, disable=["clock"]),
                     case("apply", appearance=style, setting=[("clock", "key", "value")]),
                     case("apply", appearance=style, if_missing=True),
                     case("apply", enable=["clock"])):
            with self.subTest(action=args.action, changes={k: v for k, v in vars(args).items() if v}):
                self.assertFalse(unrelated(args))

    def test_the_pending_authorization_notice_is_shown_after_module_changes_only(self):
        self.make_external_module()
        for command in (("enable", "clock"), ("disable", "clock"), ("apply",),
                        ("apply", "--enable", "clock"),
                        ("apply", "--appearance", "style", "plano", "--enable", "clock"),
                        ("apply", "--appearance", "style", "gotas", "--disable", "clock")):
            with self.subTest(command=command):
                code, output = self.run_cli(*command)
                self.assertEqual(code, 0, self.err.getvalue())
                self.assertIn("probemod", output)
        for command in (("set", "lang", "es"), ("appearance", "style", "gotas"),
                        ("apply", "--appearance", "style", "plano")):
            with self.subTest(command=command):
                code, output = self.run_cli(*command)
                self.assertEqual(code, 0, self.err.getvalue())
                self.assertNotIn("probemod", output + self.err.getvalue())

    def test_the_integer_type_name_in_argparse_errors_follows_the_language(self):
        code, _ = self.run_cli("move", "clock", "left", "--index", "abc")
        self.assertEqual(code, 2)
        self.assertIn("valor inválido para el tipo entero: 'abc'", self.err.getvalue())
        self.write_config({"lang": "en"})
        code, _ = self.run_cli("move", "clock", "left", "--index", "abc")
        self.assertEqual(code, 2)
        self.assertIn("invalid integer value: 'abc'", self.err.getvalue())
        self.assertNotIn("entero", self.err.getvalue())

    def test_a_group_of_subcommands_is_named_by_its_choices_in_the_required_error(self):
        # The internal destination (operation, key, module_action, action) must not leak into the message.
        top = "update,list,enable,disable,move,bar-layout,overflow,"
        for arguments, choices, internal in (
            (("overflow",), "{add,remove,list}", "operation"),
            (("set",), "{lang,screen-off,first-steps}", "key"),
            (("module",), "{install,scan,update,validate,trust,new,remove,udev-plan,udev-apply,setup}", "module_action"),
            ((), "{" + top, "action"),
        ):
            with self.subTest(arguments=arguments):
                code, _ = self.run_cli(*arguments)
                self.assertEqual(code, 2)
                required = next(line for line in self.err.getvalue().splitlines() if "requieren" in line)
                self.assertIn(choices, required)
                self.assertNotRegex(required, r"\b" + internal + r"\b")
        # The top-level list names every command, the last ones included.
        code, _ = self.run_cli()
        required = next(line for line in self.err.getvalue().splitlines() if "requieren" in line)
        for name in ("crystal-layout", "set", "first-steps", "appearance", "doctor", "restart", "module"):
            self.assertIn(name, required)

    def test_first_steps_needs_both_a_clean_exit_and_the_true_answer(self):
        def answers(returncode, stdout):
            return lambda *a, **k: subprocess.CompletedProcess([], returncode, stdout=stdout, stderr="")

        for returncode, stdout in ((0, "false\n"), (0, ""), (0, "true false"), (1, "true\n"), (2, "true")):
            with self.subTest(returncode=returncode, stdout=stdout):
                with patch.dict(GLOBALS, FIRST_STEPS_ATTEMPTS=1):
                    code, _ = self.run_cli("first-steps", which=lambda _name: "/usr/bin/quickshell",
                                           patches={"shell_ipc": answers(returncode, stdout)})
                self.assertEqual(code, 1)
                self.assertIn("no responde", self.err.getvalue())
        # A shell that answers late is still reached, and the wait between attempts is one second.
        replies = iter((subprocess.CompletedProcess([], 1, stdout="", stderr=""),
                        subprocess.CompletedProcess([], 0, stdout=" true \n", stderr="")))
        with patch.dict(GLOBALS, FIRST_STEPS_ATTEMPTS=3), patch("time.sleep") as sleeping:
            code, _ = self.run_cli("first-steps", which=lambda _name: "/usr/bin/quickshell",
                                   patches={"shell_ipc": lambda *a, **k: next(replies)})
        self.assertEqual(code, 0, self.err.getvalue())
        sleeping.assert_called_once_with(1)

    def test_a_bar_layout_that_cannot_be_read_gives_no_invented_position(self):
        for label, arguments in (("anterior", ("[" * 200000, "{}")), ("nueva", ("{}", "[" * 200000))):
            with self.subTest(label=label):
                code, _ = self.run_cli("bar-layout", *arguments)
                self.assertEqual(code, 1)
                self.assertIn(f"La distribución {label} de la barra no es un JSON válido.", self.err.getvalue())
                self.assertNotIn("línea", self.err.getvalue())
                self.assertNotIn("columna", self.err.getvalue())
        # A syntax error does know where it is.
        code, _ = self.run_cli("bar-layout", "{}", "[1,")
        self.assertRegex(self.err.getvalue(), r"\(línea \d+, columna \d+\)")
        self.write_config({"lang": "en"})
        code, _ = self.run_cli("bar-layout", "{}", "[" * 200000)
        self.assertEqual(code, 1)
        self.assertIn("The new bar layout is not valid JSON.", self.err.getvalue())
        self.assertNotIn("line", self.err.getvalue())

    def test_a_bar_layout_with_an_integer_over_the_digit_limit_gives_no_invented_position(self):
        # json.loads raises a plain ValueError (not JSONDecodeError) for an integer above the
        # interpreter's limit; the limit is pinned so the case does not depend on the environment.
        if not hasattr(sys, "set_int_max_str_digits"):
            self.skipTest("this Python has no integer digit limit")
        previous = sys.get_int_max_str_digits()
        sys.set_int_max_str_digits(4300)
        self.addCleanup(sys.set_int_max_str_digits, previous)
        huge = "1" * 4301
        with self.assertRaises(ValueError) as raised:
            json.loads(huge)
        self.assertNotIsInstance(raised.exception, json.JSONDecodeError)
        for label, arguments in (("anterior", (huge, "{}")), ("nueva", ("{}", huge))):
            with self.subTest(label=label):
                code, _ = self.run_cli("bar-layout", *arguments)
                self.assertEqual(code, 1)
                self.assertIn(f"La distribución {label} de la barra no es un JSON válido.", self.err.getvalue())
                self.assertNotIn("línea", self.err.getvalue())
        self.write_config({"lang": "en"})
        code, _ = self.run_cli("bar-layout", "{}", huge)
        self.assertEqual(code, 1)
        self.assertIn("The new bar layout is not valid JSON.", self.err.getvalue())
        self.assertNotIn("line", self.err.getvalue())

    def test_restart_detail_is_cut_at_300_characters(self):
        stderr = "a" * 299 + "BC" + " tail"
        failed = subprocess.CompletedProcess([], 1, stdout="", stderr=stderr)
        code, _ = self.run_cli("restart", which=lambda _name: "/usr/bin/systemctl", run=lambda *a, **k: failed)
        self.assertEqual(code, 1)
        self.assertIn("No se pudo reiniciar swayshell.service: " + "a" * 299 + "B", self.err.getvalue())
        self.assertNotIn("BC", self.err.getvalue())
        self.assertNotIn("tail", self.err.getvalue())

    def test_an_invalid_bar_layout_repeats_what_is_wrong_with_it(self):
        with self.assertRaises(ConfigError) as expected:
            CLI["validate_layout"]([])
        detail = str(expected.exception)
        self.assertTrue(detail)
        for label, arguments in (("anterior", ("[]", "{}")), ("nueva", ("{}", "[]"))):
            with self.subTest(label=label):
                code, _ = self.run_cli("bar-layout", *arguments)
                self.assertEqual(code, 1)
                self.assertIn(f"La distribución {label} de la barra no es válida: {detail[:160]}",
                              self.err.getvalue())

    def test_apply_help_describes_enable_and_disable_in_both_languages(self):
        catalogs = {language: json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
                    for language in ("es", "en")}
        for language, catalog in catalogs.items():
            if language == "en":
                self.write_config({"lang": "en"})
            text = self.help_of("apply")
            for option, key in (("--enable", "cli.apply_enable_help"), ("--disable", "cli.apply_disable_help")):
                with self.subTest(language=language, option=option):
                    self.assertTrue(catalog[key])
                    self.assertRegex(text, re.escape(option) + r"( \S+)?\s+" + re.escape(catalog[key]))

    def test_screen_off_help_names_both_literals_and_appearance_help_the_transparency_values(self):
        self.assertIn("nunca o never (0)", self.help_of("set", "screen-off"))
        self.assertIn("para la transparencia, usa auto o un entero de 0 a 100", self.help_of("appearance"))
        self.write_config({"lang": "en"})
        self.assertIn("never or nunca (0)", self.help_of("set", "screen-off"))
        self.assertIn("for transparency, use auto or an integer from 0 to 100", self.help_of("appearance"))
        # The literals really are accepted.
        for literal in ("never", "nunca", "0"):
            with self.subTest(literal=literal):
                self.assertEqual(screen_off_minutes(literal), 0)

    def test_the_ipc_error_names_wayland_display_only_when_it_is_missing(self):
        # Quickshell is expected to answer (the service is active) but the IPC does not.
        patches = {"service_active": lambda: True, "revision": lambda *a: None}
        which = lambda _name: "/usr/bin/quickshell"  # noqa: E731
        code, _ = self.run_cli("appearance", "style", "gotas", patches=patches, which=which,
                               env={"SWAYSOCK": "/run/sway.sock"})
        self.assertEqual(code, 1)
        self.assertIn("WAYLAND_DISPLAY", self.err.getvalue())
        self.assertIn("No se aplicaron cambios", self.err.getvalue())
        code, _ = self.run_cli("appearance", "style", "gotas", patches=patches, which=which,
                               env={"WAYLAND_DISPLAY": "wayland-1"})
        self.assertEqual(code, 1)
        self.assertNotIn("WAYLAND_DISPLAY", self.err.getvalue())
        self.assertIn("No se aplicaron cambios", self.err.getvalue())
        self.write_config({"lang": "en"})
        code, _ = self.run_cli("appearance", "style", "gotas", patches=patches, which=which, env={})
        self.assertEqual(code, 1)
        self.assertIn("WAYLAND_DISPLAY variable is not set", self.err.getvalue())
        self.assertIn("No changes were applied", self.err.getvalue())

    def test_version_reads_the_version_file_of_the_installed_project(self):
        code, output = self.run_cli("--version")
        self.assertEqual(code, 0, self.err.getvalue())
        expected = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(expected, r"^\d+\.\d+\.\d+$")
        self.assertEqual(output.strip(), f"swayshell {expected}")
        self.assertNotEqual(output.strip(), "swayshell 1")

    def test_version_follows_another_project_directory_and_reports_a_missing_file(self):
        (self.root / "VERSION").write_text("7.8.9\n", encoding="utf-8")
        with patch.dict(GLOBALS, ROOT=self.root):
            code, output = self.run_cli("--version")
        self.assertEqual((code, output.strip()), (0, "swayshell 7.8.9"))
        (self.root / "VERSION").write_text("no es una version\n", encoding="utf-8")
        self.write_config({"lang": "en"})
        with patch.dict(GLOBALS, ROOT=self.root):
            code, output = self.run_cli("--version")
        self.assertEqual((code, output.strip()), (0, "swayshell unknown"))
        (self.root / "VERSION").unlink()
        self.write_config({"lang": "es"})
        with patch.dict(GLOBALS, ROOT=self.root):
            code, output = self.run_cli("--version")
        self.assertEqual((code, output.strip()), (0, "swayshell desconocida"))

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
