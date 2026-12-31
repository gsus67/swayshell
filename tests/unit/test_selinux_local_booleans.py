"""The booleans with a saved change (`semanage boolean -l -C`): one explicit privileged read (#465).

Nothing here runs a real program: every run() is scripted and the real semanage is never started. The
interface half reads the sources (the harness of the window needs Qt) and runs the JS of the filters
with node when it exists.
"""
import importlib.util
import json
import re
import shlex
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from swayshell import selinux as se

PKEXEC = "/usr/bin/pkexec"
SEMANAGE = "/usr/sbin/semanage"
BINARIES = {"sestatus": "/usr/sbin/sestatus", "getenforce": "/usr/sbin/getenforce",
            "getsebool": "/usr/sbin/getsebool", "pkexec": PKEXEC, "semanage": SEMANAGE}
USER = {"euid": lambda: 1000}
COMMAND = [PKEXEC, SEMANAGE, "boolean", "-l", "-C"]
OUTPUT = ("SELinux boolean                State  Default Description\n\n"
          "httpd_can_network_connect      (on   ,  off)  Allow httpd to can network connect\n"
          "virt_use_usb                   (off  ,   on)  Allow virt to use usb devices\n")
NAMES = ["httpd_can_network_connect", "virt_use_usb"]
HEADER = "SELinux boolean                State  Default Description\n"


def done(stdout="", returncode=0, **flags):
    return se.CommandResult(returncode, stdout, **flags)


class Scripted:
    """A run() that records every call and answers with one scripted result."""

    def __init__(self, result):
        self.result, self.calls, self.options = result, [], []

    def __call__(self, argv, **options):
        self.calls.append(list(argv))
        self.options.append(options)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def no_run(argv, **options):
    raise AssertionError(f"nothing may run: {argv}")


class ParseLocalBooleansTests(unittest.TestCase):
    def test_reads_the_names_of_the_table_and_the_empty_output(self):
        self.assertEqual(se.parse_local_booleans(OUTPUT), NAMES)
        self.assertEqual(se.parse_local_booleans(""), [])
        self.assertEqual(se.parse_local_booleans("\n  \n"), [])
        self.assertEqual(se.parse_local_booleans(HEADER), [])
        self.assertEqual(se.parse_local_booleans(HEADER + "\nx_y (on , on)\n"), ["x_y"])
        # The names come back sorted, whatever the order of the table.
        self.assertEqual(se.parse_local_booleans(HEADER + "b_b (on, off)  d\na_a (off, on)  d\n"),
                         ["a_a", "b_b"])

    def test_a_tab_in_the_description_of_the_policy_does_not_break_the_list(self):
        rows = "x_y (on, off)  Allow x\tto y\ny_z (off, off)\t\tdescription\n"
        self.assertEqual(se.parse_local_booleans(HEADER + rows), ["x_y", "y_z"])

    def test_an_output_that_cannot_be_understood_is_never_none(self):
        for text in ("httpd_can_network_connect (on, off) d\n",  # a row before the header
                     HEADER + "not a name! (on, off) d\n",
                     HEADER + "9digit_first (on, off) d\n",
                     HEADER + "a" * 129 + " (on, off) d\n",
                     HEADER + "x_y (maybe, off) d\n",
                     HEADER + "x_y on off d\n",
                     HEADER + "x_y (on, off) d\x01d\n",  # a control character other than a tab
                     HEADER + "x_y (on, off) d\x7fd\n",
                     HEADER + "x_y (on, off) d\nx_y (on, off) d\n",  # a repeated name
                     "ValueError: no policy\n",
                     HEADER + "/etc/passwd (on, off) d\n"):
            with self.subTest(text=text), self.assertRaises(se.SelinuxError) as raised:
                se.parse_local_booleans(text)
            self.assertEqual(str(raised.exception), "selinux.boolean_local_read_failed")

    def test_has_a_limit(self):
        lines = "".join(f"b{number}_x (on, off) d\n" for number in range(se.MAX_BOOLEANS))
        self.assertEqual(len(se.parse_local_booleans(HEADER + lines)), se.MAX_BOOLEANS)
        with self.assertRaises(se.SelinuxError) as raised:
            se.parse_local_booleans(HEADER + lines + "extra_x (on, off) d\n")
        self.assertEqual(str(raised.exception), "selinux.output_too_large")

    def test_the_key_of_the_failure_is_a_listed_error_key(self):
        self.assertIn("selinux.boolean_local_read_failed", se.ERROR_KEYS)
        self.assertEqual(se.error_key("selinux.boolean_local_read_failed"),
                         "selinux.boolean_local_read_failed")


class ListLocalBooleansTests(unittest.TestCase):
    def test_the_command_only_lists(self):
        self.assertEqual(se.build_list_local_booleans(BINARIES), COMMAND)
        for flag in ("-a", "-d", "-m", "-D", "-N", "--on", "--off"):
            self.assertNotIn(flag, COMMAND)

    def test_the_preview_runs_nothing(self):
        self.assertEqual(se.preview_list_local_booleans(binaries=BINARIES, run=no_run, **USER),
                         {"ok": True, "messageKey": "", "command": shlex.join(COMMAND)})

    def test_one_privileged_read_with_the_command_and_its_names(self):
        run = Scripted(done(OUTPUT))
        result = se.list_local_booleans(binaries=BINARIES, run=run, **USER)
        self.assertEqual(run.calls, [COMMAND])
        self.assertEqual(run.options, [{"timeout": 75}])
        self.assertEqual(result, {"ok": True, "messageKey": "", "command": shlex.join(COMMAND),
                                  "names": NAMES})
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_the_unit_that_carries_the_read_fixes_the_language_of_semanage(self):
        # The parser expects the English header: gettext reads LANGUAGE before LC_ALL, so it is emptied too.
        run = Scripted(done(OUTPUT))
        wrapped = {**BINARIES, "systemd_run": "/usr/bin/systemd-run"}
        result = se.list_local_booleans(binaries=wrapped, run=run, env={}, **USER)
        self.assertEqual(result["names"], NAMES)
        call = run.calls[0]
        separator = call.index("--")
        self.assertEqual(call[separator + 1:], COMMAND)
        for flag in ("--setenv=LC_ALL=C", "--setenv=LANG=C", "--setenv=LANGUAGE="):
            self.assertIn(flag, call[:separator])

    def test_a_read_that_found_none_is_ok_with_an_empty_list(self):
        result = se.list_local_booleans(binaries=BINARIES, run=Scripted(done("")), **USER)
        self.assertEqual(result, {"ok": True, "messageKey": "", "command": shlex.join(COMMAND),
                                  "names": []})

    def test_every_failure_is_an_error_with_a_listed_key_and_no_names(self):
        for outcome, key in ((done("", returncode=-1, timed_out=True), "selinux.timeout"),
                             (done("", returncode=-1, truncated=True), "selinux.output_too_large"),
                             (done("", returncode=1), "selinux.boolean_local_read_failed"),
                             (done("", returncode=126), "selinux.boolean_local_read_failed"),
                             (done(OUTPUT, returncode=1), "selinux.boolean_local_read_failed"),
                             (done("", returncode=-1, os_error=True), "selinux.boolean_local_read_failed"),
                             (done("", returncode=-1, interrupted=True),
                              "selinux.boolean_local_read_failed"),
                             (done("garbage\n"), "selinux.boolean_local_read_failed")):
            with self.subTest(key=key, outcome=outcome):
                result = se.list_local_booleans(binaries=BINARIES, run=Scripted(outcome), **USER)
                self.assertEqual(result, {"ok": False, "messageKey": key, "command": shlex.join(COMMAND)})
                self.assertIn(key, se.ERROR_KEYS)

    def test_refused_for_root_and_without_the_programs(self):
        with self.assertRaises(se.SelinuxError) as raised:
            se.list_local_booleans(binaries=BINARIES, run=no_run, euid=lambda: 0)
        self.assertEqual(str(raised.exception), "selinux.root_unsupported")
        for binaries in ({**BINARIES, "pkexec": ""}, {**BINARIES, "semanage": ""}):
            run = Scripted(done(""))
            with self.assertRaises(se.SelinuxError) as raised:
                se.list_local_booleans(binaries=binaries, run=run, **USER)
            self.assertEqual(str(raised.exception), "selinux.privilege_unavailable")
            self.assertEqual(run.calls, [])


class LocalBooleansBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("swayshell_selinux_cli_local_booleans",
                                                      ROOT / "shell/core/selinux_cli.py")
        cls.cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cli)

    def test_the_actions_take_no_argument_and_are_never_run_by_the_terminal(self):
        for name, function in (("preview-list-local-booleans", se.preview_list_local_booleans),
                               ("list-local-booleans", se.list_local_booleans)):
            self.assertEqual(self.cli.CONTEXT_ACTIONS[name], (function, 0, 0))
            self.assertNotIn(name, self.cli.TERMINAL_ACTIONS)

    def test_the_cli_answers_with_the_names_and_refuses_arguments(self):
        run = Scripted(done(OUTPUT))
        result = self.cli.main(["list-local-booleans"], binaries=BINARIES, run=run, **USER)
        self.assertEqual((result["ok"], result["names"]), (True, NAMES))
        self.assertEqual(run.calls, [COMMAND])
        result = self.cli.main(["preview-list-local-booleans"], binaries=BINARIES, run=no_run, **USER)
        self.assertEqual(result["command"], shlex.join(COMMAND))
        result = self.cli.main(["list-local-booleans", "x"], binaries=BINARIES, run=no_run, **USER)
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.action_invalid"})


class LocalBooleansInterfaceTests(unittest.TestCase):
    """What the interface promises, read from the sources (the harness of the window needs Qt)."""

    def read(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def catalogs(self):
        return {language: json.loads(self.read(f"i18n/{language}.json")) for language in ("es", "en")}

    def test_the_texts_exist_in_both_languages_with_the_same_placeholders(self):
        catalogs = self.catalogs()
        prefixes = ("selinux.booleans_modified", "selinux.bool_modified", "selinux.bool_default",
                    "selinux.booleans_local_")
        keys = [key for key in catalogs["en"] if key.startswith(prefixes)]
        self.assertGreaterEqual(len(keys), 8)
        for key in keys + ["selinux.boolean_local_read_failed", "selinux.cat_modified"]:
            with self.subTest(key=key):
                self.assertTrue(catalogs["en"].get(key) and catalogs["es"].get(key))
                self.assertEqual(sorted(re.findall(r"\{(\w+)\}", catalogs["en"][key])),
                                 sorted(re.findall(r"\{(\w+)\}", catalogs["es"][key])))

    def test_the_services_know_the_new_error_key(self):
        for relative in ("shell/core/SelinuxService.qml", "shell/core/SelinuxContextsService.qml"):
            source = self.read(relative)
            start = source.index("readonly property var errorKeys")
            self.assertIn('"selinux.boolean_local_read_failed"', source[start:source.index("]", start)])

    def test_the_read_is_explicit_previewed_and_never_started_by_itself(self):
        service = self.read("shell/core/SelinuxService.qml")
        view = self.read("shell/core/SelinuxBooleansView.qml")
        self.assertIn('"preview-list-local-booleans"', service)
        self.assertIn('"list-local-booleans"', service)
        self.assertEqual(view.count("selinux.loadLocalBooleans()"), 1)
        self.assertEqual(view.count("selinux.requestLocalBooleansPreview()"), 1)
        self.assertIn("function confirmLocalRead()", view)
        self.assertNotIn("Component.onCompleted", view)
        self.assertNotIn("loadLocalBooleans()", service.replace("function loadLocalBooleans()", ""))

    def test_the_read_and_the_changes_never_ask_for_authorization_at_once(self):
        service = self.read("shell/core/SelinuxService.qml")
        for function in ("function requestLocalBooleansPreview()", "function loadLocalBooleans()"):
            start = service.index(function)
            guard = service[start:service.index("return false;", start)]
            for running in ("applying", "actionApplying", "terminal.running", "permissiveLoading",
                            "permissiveRunning"):
                self.assertIn(running, guard, function)
        for function in ("function applyBoolean(", "function applyActionRequest(",
                         "readonly property bool canRetryInTerminal", "function requestPermissivePreview()",
                         "function loadPermissive()"):
            start = service.index(function)
            guard = service[start:service.index("\n\n", start)]
            self.assertIn("localBooleansLoading", guard, function)
            self.assertIn("localBooleansRunning", guard, function)
        self.assertEqual(service.count("localBooleansProcess.running = true;"), 1)
        window = self.read("shell/core/SecurityWindow.qml")
        self.assertIn("selinux.localBooleansLoading || selinux.localBooleansRunning", window)

    def test_the_view_filters_by_modified_and_describes_each_boolean(self):
        view = self.read("shell/core/SelinuxBooleansView.qml")
        self.assertIn('"modified"', self.read("shell/core/SelinuxBooleans.js"))
        for name in ("selinuxBooleansLocalLoad", "selinuxBooleansLocalConfirmation",
                     "selinuxBooleansFilter_", "selinuxBooleansLocalNote"):
            self.assertIn(name, view)
        # The row says "Cambio guardado" or "Sin cambio guardado" only once the read was made, never
        # before.
        self.assertIn("selinux.bool_modified", view)
        self.assertIn("selinux.bool_default", view)
        self.assertIn("view.localLoaded", view)

    def test_the_marks_and_the_note_say_that_only_saved_changes_are_read(self):
        # `semanage boolean -l -C` lists what is in the policy store (setsebool -P): a change made until the
        # restart is not there, so no text may call the others "default" or say that none was modified.
        catalogs = self.catalogs()
        session = {language: catalogs[language]["selinux.scope_session"] for language in catalogs}
        for language, catalog in catalogs.items():
            for key in ("selinux.bool_modified", "selinux.bool_default", "selinux.cat_modified"):
                self.assertRegex(catalog[key].lower(), r"guardado|saved", (language, key))
            for key in ("selinux.booleans_local_confirm", "selinux.booleans_local_note_loaded",
                        "selinux.booleans_local_none"):
                self.assertIn(session[language], catalog[key], (language, key))
        for language, word in (("es", "Por defecto"), ("en", "Default")):
            self.assertNotIn(word, (catalogs[language]["selinux.bool_default"]))
        self.assertNotIn("valor por defecto", catalogs["es"]["selinux.booleans_local_none"])
        self.assertNotIn("default value", catalogs["en"]["selinux.booleans_local_none"])

    def test_the_note_counts_what_the_filter_shows(self):
        view = self.read("shell/core/SelinuxBooleansView.qml")
        self.assertIn('I18n.t("selinux.booleans_local_note_loaded", {count: categoryCounts.modified || 0})',
                      view)
        self.assertNotIn("localNames.length", view)

    def test_no_change_is_armed_while_the_card_of_the_read_is_open(self):
        view = self.read("shell/core/SelinuxBooleansView.qml")
        start = view.index("readonly property bool canChange:")
        can_change = view[start:view.index("readonly property bool canReload")]
        self.assertIn("!localReadConfirming", can_change)
        arm = view[view.index("function arm(name: string"):view.index("function armChange(")]
        self.assertIn("localReadConfirming", arm.split("return;")[0])

    def test_a_signal_the_service_lacks_is_not_ignored(self):
        view = self.read("shell/core/SelinuxBooleansView.qml")
        self.assertNotIn("ignoreUnknownSignals", view)
        self.assertIn("signal localBooleansForgotten()", self.read("shell/core/SelinuxService.qml"))
        self.assertIn("signal localBooleansForgotten()", self.read("tests/unit/test_security_window.py"))

    def test_the_description_of_the_policy_lock_names_what_it_blocks_on_this_page(self):
        for language, catalog in self.catalogs().items():
            text = catalog["selinux.booldesc_secure_mode_policyload"]
            self.assertRegex(text, r"booleanos|booleans", language)
            self.assertRegex(text, r"modo|mode", language)


NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is not installed")
class BooleansScriptTests(unittest.TestCase):
    """The filters and the descriptions of SelinuxBooleans.js, run as the interface runs them."""

    def run_script(self, body):
        source = (ROOT / "shell/core/SelinuxBooleans.js").read_text(encoding="utf-8")
        program = source.replace(".pragma library", "") + "\n" + body
        # The argv is fixed and the program is the library of this repository.
        completed = subprocess.run(  # noqa: S603
            [NODE, "-e", program], capture_output=True, text=True, timeout=30, check=True)
        return json.loads(completed.stdout)

    def test_the_catalog_of_descriptions_is_exactly_the_catalog_of_the_texts(self):
        script = self.run_script("console.log(JSON.stringify(described));")
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            keys = {key[len("selinux.booldesc_"):] for key in catalog
                    if key.startswith("selinux.booldesc_")}
            self.assertEqual(set(script), keys, language)
            for name in keys:
                self.assertRegex(name, r"^[A-Za-z][A-Za-z0-9_]{0,127}$")
                self.assertTrue(catalog["selinux.booldesc_" + name].strip(), (language, name))
                self.assertNotRegex(catalog["selinux.booldesc_" + name], r"[<>]")
        self.assertGreaterEqual(len(script), 60)
        self.assertEqual(len(script), len(set(script)))

    def test_only_the_names_getsebool_prints_are_described(self):
        # `getsebool -a` prints the canonical names: allow_polyinstantiation and allow_ypbind are aliases
        # (of polyinstantiation_enabled and nis_enabled) and never come out of it, so a text for them would
        # never be seen while the canonical boolean had none.
        script = self.run_script("console.log(JSON.stringify(described));")
        for name in ("polyinstantiation_enabled", "nis_enabled", "secure_mode_policyload"):
            self.assertIn(name, script)
        for alias in ("allow_polyinstantiation", "allow_ypbind"):
            self.assertNotIn(alias, script)
        self.assertEqual(len(script), 111)

    def test_the_description_key_exists_only_for_the_catalog(self):
        result = self.run_script(
            'console.log(JSON.stringify([descriptionKey("httpd_can_network_connect"),'
            ' descriptionKey("nope_x"), descriptionKey("../x"), descriptionKey(""),'
            ' descriptionKey(null)]));')
        self.assertEqual(result, ["selinux.booldesc_httpd_can_network_connect", "", "", "", ""])

    def filter_names(self, query, category="all", modified=None, describe=None):
        options = {"modified": modified, "describe": describe}
        body = ('const list = [{name: "httpd_can_network_connect", value: "on"},'
                '{name: "virt_use_usb", value: "off"}, {name: "ssh_sysadm_login", value: "off"}];'
                'const describe = {httpd_can_network_connect:'
                ' "Permitir al servidor web conectar a la red",'
                ' virt_use_usb: "Permitir acceso USB a máquinas virtuales"};'
                f'const options = {{modified: {json.dumps(options["modified"])}, '
                '                   describe: name => describe[name] || ""};'
                f'console.log(JSON.stringify(filter(list, {json.dumps(query)}, '
                f'{json.dumps(category)}, options)'
                '.map(entry => entry.name)));')
        return self.run_script(body)

    def test_the_search_also_reads_the_plain_language_description(self):
        self.assertEqual(self.filter_names("servidor web"), ["httpd_can_network_connect"])
        self.assertEqual(self.filter_names("MAQUINAS virtuales"), ["virt_use_usb"])  # case and accents
        self.assertEqual(self.filter_names("máquinas"), ["virt_use_usb"])
        self.assertEqual(self.filter_names("usb"), ["virt_use_usb"])
        self.assertEqual(self.filter_names("network_connect"), ["httpd_can_network_connect"])
        self.assertEqual(self.filter_names("network connect"), ["httpd_can_network_connect"])
        self.assertEqual(self.filter_names("zzz"), [])
        self.assertEqual(len(self.filter_names("")), 3)

    def test_the_modified_filter_keeps_only_the_booleans_the_read_found(self):
        self.assertEqual(self.filter_names("", "modified", ["virt_use_usb"]), ["virt_use_usb"])
        self.assertEqual(self.filter_names("", "modified", []), [])
        # Before the read nothing is known: the filter shows nothing, it never guesses.
        self.assertEqual(self.filter_names("", "modified", None), [])
        self.assertEqual(self.filter_names("usb", "modified", ["virt_use_usb", "ssh_sysadm_login"]),
                         ["virt_use_usb"])
        self.assertEqual(len(self.filter_names("", "all", ["virt_use_usb"])), 3)

    def test_the_modified_group_is_offered_after_the_groups_of_the_name(self):
        result = self.run_script(
            'const list = [{name: "httpd_can_network_connect", value: "on"}];'
            'console.log(JSON.stringify([available(list), available(list, true),'
            ' counts(list, ["httpd_can_network_connect", "gone_x"]), counts(list)]));')
        self.assertEqual(result[0][:2], ["all", "modified"])
        self.assertEqual(result[1][:2], ["all", "modified"])
        self.assertEqual(result[2]["modified"], 1)
        self.assertNotIn("modified", result[3])


if __name__ == "__main__":
    unittest.main()
