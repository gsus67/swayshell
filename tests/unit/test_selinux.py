import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

from swayshell import selinux as se

BINARIES = {"sestatus": "/usr/sbin/sestatus", "getenforce": "/usr/sbin/getenforce",
            "getsebool": "/usr/sbin/getsebool"}
USER = dict(euid=lambda: 1000)

SESTATUS_ENFORCING = """SELinux status:                 enabled
SELinuxfs mount:                /sys/fs/selinux
SELinux root directory:         /etc/selinux
Loaded policy name:             targeted
Current mode:                   enforcing
Mode from config file:          enforcing
Policy MLS status:              enabled
Policy deny_unknown status:     allowed
Memory protection checking:     actual (secure)
Max kernel policy version:      33

Process contexts:
Current context:                unconfined_u:unconfined_r:unconfined_t:s0-s0:c0.c1023
"""
SESTATUS_PERMISSIVE = SESTATUS_ENFORCING.replace("Current mode:                   enforcing",
                                                 "Current mode:                   permissive")
SESTATUS_DISABLED = "SELinux status:                 disabled\n"
GETSEBOOL_NORMAL = ("virt_use_usb --> on\nhttpd_can_network_connect --> on\n"
                    "abrt_anon_write --> off\nssh_sysadm_login --> off\n")


def done(stdout="", returncode=0, **flags):
    return se.CommandResult(returncode, stdout, **flags)


def runner(outputs):
    """A run() that answers by program path and records every argv; a missing path fails the test."""
    calls = []

    def run(argv):
        calls.append(list(argv))
        result = outputs[argv[0]]
        if isinstance(result, Exception):
            raise result
        return result

    run.calls = calls
    return run


def no_run(argv):
    raise AssertionError(f"nothing may run: {argv}")


def summary(getenforce=None, sestatus=None, binaries=BINARIES):
    outputs = {}
    if getenforce is not None:
        outputs[BINARIES["getenforce"]] = getenforce
    if sestatus is not None:
        outputs[BINARIES["sestatus"]] = sestatus
    return se.read_summary(binaries=binaries, run=runner(outputs), **USER)


def booleans(result, getenforce=None):
    outputs, binaries = {BINARIES["getsebool"]: result}, {**BINARIES, "getenforce": ""}
    if getenforce is not None:
        outputs[BINARIES["getenforce"]], binaries = getenforce, BINARIES
    return se.read_booleans(binaries=binaries, run=runner(outputs), **USER)


class SummaryTests(unittest.TestCase):
    def test_enforcing_reports_mode_policy_and_configured_mode(self):
        result = summary(done("Enforcing\n"), done(SESTATUS_ENFORCING))
        self.assertEqual(result, {
            "ok": True, "status": "ok", "mode": "enforcing", "policy": "targeted", "configMode": "enforcing",
            "binaries": {"sestatus": True, "getenforce": True, "getsebool": True}, "messageKey": ""})

    def test_permissive_is_reported_as_it_is(self):
        result = summary(done("Permissive\n"), done(SESTATUS_PERMISSIVE))
        self.assertEqual((result["status"], result["mode"], result["policy"], result["configMode"]),
                         ("ok", "permissive", "targeted", "enforcing"))

    def test_disabled_skips_sestatus_and_has_no_policy(self):
        run = runner({BINARIES["getenforce"]: done("Disabled\n")})
        result = se.read_summary(binaries=BINARIES, run=run, **USER)
        self.assertEqual((result["ok"], result["status"], result["mode"], result["policy"]),
                         (True, "ok", "disabled", ""))
        self.assertEqual(run.calls, [[BINARIES["getenforce"]]])

    def test_commands_are_fixed_argv_with_absolute_paths(self):
        run = runner({BINARIES["getenforce"]: done("Enforcing\n"), BINARIES["sestatus"]: done(SESTATUS_ENFORCING)})
        se.read_summary(binaries=BINARIES, run=run, **USER)
        self.assertEqual(run.calls, [[BINARIES["getenforce"]], [BINARIES["sestatus"]]])

    def test_sestatus_alone_is_enough_and_the_disabled_form_is_understood(self):
        only = {**BINARIES, "getenforce": ""}
        result = summary(None, done(SESTATUS_ENFORCING), only)
        self.assertEqual((result["status"], result["mode"], result["policy"]), ("ok", "enforcing", "targeted"))
        self.assertFalse(result["binaries"]["getenforce"])
        self.assertEqual(summary(None, done(SESTATUS_DISABLED), only)["mode"], "disabled")

    def test_sestatus_failure_keeps_the_mode_from_getenforce(self):
        result = summary(done("Enforcing\n"), done(returncode=1))
        self.assertEqual((result["ok"], result["status"], result["mode"], result["policy"]),
                         (True, "ok", "enforcing", ""))

    def test_absent_binaries_are_unavailable_without_running_or_raising(self):
        absent = {"sestatus": "", "getenforce": "", "getsebool": ""}
        result = se.read_summary(binaries=absent, run=no_run, **USER)
        self.assertEqual(result, {
            "ok": True, "status": "unavailable", "mode": "unknown", "policy": "", "configMode": "",
            "binaries": {"sestatus": False, "getenforce": False, "getsebool": False},
            "messageKey": "selinux.unavailable"})
        only_getsebool = {**absent, "getsebool": BINARIES["getsebool"]}
        result = se.read_summary(binaries=only_getsebool, run=no_run, **USER)
        self.assertEqual((result["status"], result["binaries"]["getsebool"]), ("unavailable", True))

    def test_detection_happens_when_called_not_before(self):
        with patch.object(se, "detect_binaries", return_value={"sestatus": "", "getenforce": "", "getsebool": ""}) as detect:
            result = se.read_summary(run=no_run, **USER)
        detect.assert_called_once_with()
        self.assertEqual(result["status"], "unavailable")

    def test_garbage_from_getenforce_is_never_trusted(self):
        for garbage in ("enforcing\n", "ENFORCING", "Enforcing\x1b[31m\n", "Enforcing\x00", "Enforcing\r\n",
                        "Enforcing extra", "", "\n", "Enforcing\n\n", "Mode: Enforcing", "Enforcing\x1f"):
            with self.subTest(garbage=garbage):
                result = summary(done(garbage), None, {**BINARIES, "sestatus": ""})
                self.assertEqual((result["ok"], result["status"], result["mode"]), (False, "error", "unknown"))
                self.assertEqual(result["messageKey"], "selinux.read_failed")

    def test_garbage_from_getenforce_falls_back_to_sestatus(self):
        result = summary(done("Enforcing\x1b\n"), done(SESTATUS_PERMISSIVE))
        self.assertEqual((result["status"], result["mode"]), ("ok", "permissive"))

    def test_sestatus_values_are_validated(self):
        text = SESTATUS_ENFORCING.replace("targeted", "bad name\x1b[0m").replace(
            "Mode from config file:          enforcing", "Mode from config file:          maybe")
        result = summary(done("Enforcing\n"), done(text))
        self.assertEqual((result["mode"], result["policy"], result["configMode"]), ("enforcing", "", ""))
        for policy in ("-targeted", "a" * 65, "tar/geted", "tár"):
            with self.subTest(policy=policy):
                text = SESTATUS_ENFORCING.replace("targeted", policy)
                self.assertEqual(summary(done("Enforcing\n"), done(text))["policy"], "")
        for policy in ("targeted", "mls", "minimum", "a.b_c-1"):
            with self.subTest(policy=policy):
                text = SESTATUS_ENFORCING.replace("targeted", policy)
                self.assertEqual(summary(done("Enforcing\n"), done(text))["policy"], policy)

    def test_sestatus_only_the_first_occurrence_of_a_key_counts(self):
        text = SESTATUS_ENFORCING + "Loaded policy name:             other\n"
        self.assertEqual(summary(done("Enforcing\n"), done(text))["policy"], "targeted")

    def test_timeout_os_error_and_nonzero_exit_are_errors_not_exceptions(self):
        cases = {
            "timeout": (done(returncode=-1, timed_out=True), "selinux.timeout"),
            "os_error": (done(returncode=-2, os_error=True), "selinux.read_failed"),
            "exit": (done("Enforcing\n", returncode=1), "selinux.read_failed"),
        }
        for name, (result, key) in cases.items():
            with self.subTest(name=name):
                answer = summary(result, None, {**BINARIES, "sestatus": ""})
                self.assertEqual((answer["ok"], answer["status"], answer["mode"], answer["messageKey"]),
                                 (False, "error", "unknown", key))

    def test_huge_output_is_rejected(self):
        answer = summary(done(truncated=True), None, {**BINARIES, "sestatus": ""})
        self.assertEqual((answer["ok"], answer["messageKey"]), (False, "selinux.output_too_large"))

    def test_root_is_refused_before_anything_runs(self):
        for read in (se.read_summary, se.read_booleans):
            with self.subTest(read=read.__name__), self.assertRaises(se.SelinuxError) as raised:
                read(binaries=BINARIES, run=no_run, euid=lambda: 0)
            self.assertEqual(str(raised.exception), "selinux.root_unsupported")

    def test_an_explicit_integer_zero_is_root_even_when_the_real_euid_is_not(self):
        with patch("os.geteuid", return_value=1000):
            for read in (se.read_summary, se.read_booleans):
                with self.subTest(read=read.__name__), self.assertRaises(se.SelinuxError) as raised:
                    read(binaries=BINARIES, run=no_run, euid=0)
                self.assertEqual(str(raised.exception), "selinux.root_unsupported")

    def test_root_check_uses_the_real_effective_uid_by_default(self):
        with patch("os.geteuid", return_value=0), self.assertRaises(se.SelinuxError):
            se.read_summary(binaries=BINARIES, run=no_run)
        with patch("os.geteuid", return_value=0), self.assertRaises(se.SelinuxError):
            se.read_booleans(binaries=BINARIES, run=no_run)


class BooleanTests(unittest.TestCase):
    def test_normal_output_is_sorted_with_current_values_only(self):
        run = runner({BINARIES["getsebool"]: done(GETSEBOOL_NORMAL)})
        result = se.read_booleans(binaries=BINARIES, run=run, **USER)
        self.assertEqual(run.calls, [[BINARIES["getsebool"], "-a"]])
        self.assertEqual(result, {
            "ok": True, "status": "ok", "total": 4, "enabled": 2, "skipped": 0, "messageKey": "",
            "booleans": [{"name": "abrt_anon_write", "value": "off"},
                         {"name": "httpd_can_network_connect", "value": "on"},
                         {"name": "ssh_sysadm_login", "value": "off"},
                         {"name": "virt_use_usb", "value": "on"}]})

    def test_persistence_is_never_inferred(self):
        result = booleans(done(GETSEBOOL_NORMAL))
        for entry in result["booleans"]:
            self.assertEqual(set(entry), {"name", "value"})
        for key in result:
            self.assertNotIn("persist", key.lower())

    def test_empty_output_is_a_valid_empty_list(self):
        for text in ("", "\n"):
            with self.subTest(text=text):
                result = booleans(done(text))
                self.assertEqual((result["ok"], result["status"], result["booleans"], result["total"]),
                                 (True, "ok", [], 0))

    def test_malformed_lines_are_discarded_and_counted(self):
        text = ("good_one --> on\n"
                "no arrow\n"
                "good_two-->off\n"
                "good_three --> maybe\n"
                "good_four --> ON\n"
                "good_five -->  on\n"
                " good_six --> on\n"
                "good_seven --> on \n"
                "good_eight --> on extra\n"
                "--> on\n"
                "good_nine --> off\n")
        result = booleans(done(text))
        self.assertEqual([entry["name"] for entry in result["booleans"]], ["good_nine", "good_one"])
        self.assertEqual(result["skipped"], 9)

    def test_invalid_names_are_rejected(self):
        invalid = ["1abc", "_abc", "a-b", "a.b", "a b", "a/b", "a;b", "a$(b)", "naïve", "a" * 129, "名前", "a\u200bb"]
        valid = ["a", "A1_b", "a" * 128]
        text = "".join(f"{name} --> on\n" for name in invalid + valid)
        result = booleans(done(text))
        self.assertEqual(sorted(entry["name"] for entry in result["booleans"]), sorted(valid))
        self.assertEqual(result["skipped"], len(invalid))

    def test_lines_with_control_characters_are_discarded_whole(self):
        controls = ["\x00", "\x01", "\x07", "\x08", "\x0b", "\x0c", "\r", "\x1b", "\x1f", "\x7f", "\x80", "\x85", "\x9f"]
        lines = ["safe_one --> on"]
        for control in controls:
            lines += [f"ab{control}cd --> on", f"abcd{control} --> on", f"abcd --> o{control}n",
                      f"abcd --> on{control}", f"{control}abcd --> on"]
        lines.append("\x1b[31mred --> on")
        lines.append("tab\t--> on")
        lines.append("safe_two --> off")
        result = booleans(done("\n".join(lines) + "\n"))
        self.assertEqual([entry["name"] for entry in result["booleans"]], ["safe_one", "safe_two"])
        self.assertEqual(result["skipped"], len(lines) - 2)
        text = json.dumps(result)
        self.assertNotRegex(text, r"\\u00|\\x")

    def test_a_repeated_name_keeps_the_first_line(self):
        result = booleans(done("dup --> on\ndup --> off\nother --> off\n"))
        self.assertEqual(result["booleans"], [{"name": "dup", "value": "on"}, {"name": "other", "value": "off"}])
        self.assertEqual(result["skipped"], 1)

    def test_huge_output_is_rejected_not_truncated(self):
        answer = booleans(done("a --> on\n", truncated=True))
        self.assertEqual((answer["ok"], answer["status"], answer["booleans"], answer["messageKey"]),
                         (False, "error", [], "selinux.output_too_large"))

    def test_more_booleans_than_the_limit_are_rejected(self):
        text = "".join(f"b{index} --> on\n" for index in range(se.MAX_BOOLEANS + 1))
        self.assertLess(len(text), se.OUTPUT_LIMIT)
        answer = booleans(done(text))
        self.assertEqual((answer["ok"], answer["booleans"], answer["messageKey"]),
                         (False, [], "selinux.output_too_large"))
        text = "".join(f"b{index} --> on\n" for index in range(se.MAX_BOOLEANS))
        self.assertEqual(booleans(done(text))["total"], se.MAX_BOOLEANS)

    def test_absent_getsebool_is_unavailable_without_running(self):
        for binaries in ({**BINARIES, "getsebool": ""}, {}):
            with self.subTest(binaries=binaries):
                result = se.read_booleans(binaries=binaries, run=no_run, **USER)
                self.assertEqual((result["ok"], result["status"], result["booleans"], result["messageKey"]),
                                 (True, "unavailable", [], "selinux.unavailable"))

    def test_timeout_and_failures_are_errors_not_exceptions(self):
        cases = {
            "timeout": (done(returncode=-1, timed_out=True), "selinux.timeout"),
            "os_error": (done(returncode=-2, os_error=True), "selinux.read_failed"),
            "exit": (done(GETSEBOOL_NORMAL, returncode=255), "selinux.read_failed"),
        }
        for name, (result, key) in cases.items():
            with self.subTest(name=name):
                answer = booleans(result)
                self.assertEqual((answer["ok"], answer["status"], answer["booleans"], answer["messageKey"]),
                                 (False, "error", [], key))

    def test_disabled_is_only_detected_through_getenforce(self):
        # Without getenforce the failure stays an error: sestatus is not consulted for the booleans.
        answer = booleans(done(returncode=255))
        self.assertEqual((answer["ok"], answer["status"], answer["messageKey"]),
                         (False, "error", "selinux.read_failed"))

    def test_failure_on_a_kernel_without_selinux_is_disabled_not_an_error(self):
        result = booleans(done(returncode=255), getenforce=done("Disabled\n"))
        self.assertEqual((result["ok"], result["status"], result["booleans"], result["messageKey"]),
                         (True, "disabled", [], ""))
        for getenforce in (done("Enforcing\n"), done(returncode=1), done(returncode=-1, timed_out=True)):
            with self.subTest(getenforce=getenforce):
                answer = booleans(done(returncode=255), getenforce=getenforce)
                self.assertEqual((answer["ok"], answer["status"], answer["messageKey"]),
                                 (False, "error", "selinux.read_failed"))


class RunArgvTests(unittest.TestCase):
    def test_popen_gets_a_fixed_argv_no_shell_no_stdin_and_a_minimal_environment(self):
        with patch("subprocess.Popen", side_effect=FileNotFoundError("missing")) as popen:
            result = se.run_argv(["/usr/sbin/getsebool", "-a"])
        self.assertTrue(result.os_error)
        args, kwargs = popen.call_args
        self.assertEqual(args, (["/usr/sbin/getsebool", "-a"],))
        self.assertIs(kwargs["shell"], False)
        self.assertEqual(kwargs["env"], {"LC_ALL": "C", "LANG": "C"})
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)

    def test_a_missing_executable_is_a_result_not_an_exception(self):
        result = se.run_argv(["/nonexistent/swayshell-selinux-test"])
        self.assertEqual((result.os_error, result.returncode), (True, -2))

    def test_output_exit_status_and_clean_environment(self):
        code = "import os, sys; sys.stdout.write(os.environ.get('LC_ALL', '') + ',' + str(sorted(k for k in os.environ if k in ('HOME', 'PATH', 'LD_PRELOAD', 'USER'))))"
        with patch.dict(os.environ, {"HOME": "/home/x", "LD_PRELOAD": "/tmp/x.so", "USER": "x"}):
            result = se.run_argv([sys.executable, "-I", "-c", code])
        self.assertEqual((result.returncode, result.stdout), (0, "C,[]"))
        result = se.run_argv([sys.executable, "-I", "-c", "import sys; sys.exit(3)"])
        self.assertEqual((result.returncode, result.stdout, result.truncated, result.timed_out), (3, "", False, False))

    def test_timeout_kills_the_command(self):
        started = time.monotonic()
        result = se.run_argv([sys.executable, "-I", "-c", "import time; time.sleep(30)"], timeout=0.5)
        self.assertTrue(result.timed_out)
        self.assertLess(time.monotonic() - started, 10)

    def test_output_over_the_limit_is_cut_off_and_flagged(self):
        code = "import sys; sys.stdout.write('x' * 2000000)"
        result = se.run_argv([sys.executable, "-I", "-c", code], limit=1000)
        self.assertTrue(result.truncated)
        self.assertEqual(result.stdout, "")
        code = "import sys; sys.stdout.write('x' * 1000)"
        result = se.run_argv([sys.executable, "-I", "-c", code], limit=1000)
        self.assertEqual((result.truncated, len(result.stdout)), (False, 1000))

    def test_invalid_utf8_is_replaced_not_raised(self):
        result = se.run_argv([sys.executable, "-I", "-c", "import sys; sys.stdout.buffer.write(b'a\\xff\\xfeb')"])
        self.assertEqual(result.stdout, "a\ufffd\ufffdb")


class BinaryDetectionTests(unittest.TestCase):
    def test_closed_list_of_absolute_official_paths(self):
        self.assertEqual(set(se.BINARY_PATHS), {"sestatus", "getenforce", "getsebool"})
        for name, paths in se.BINARY_PATHS.items():
            for path in paths:
                with self.subTest(path=path):
                    self.assertIn(path, (f"/usr/sbin/{name}", f"/usr/bin/{name}"))

    def test_first_existing_path_wins_and_absent_is_empty(self):
        present = {"/usr/bin/sestatus", "/usr/sbin/getenforce", "/usr/bin/getenforce"}
        found = se.detect_binaries(exists=present.__contains__)
        self.assertEqual(found, {"sestatus": "/usr/bin/sestatus", "getenforce": "/usr/sbin/getenforce",
                                 "getsebool": ""})
        self.assertEqual(se.detect_binaries(exists=lambda path: False),
                         {"sestatus": "", "getenforce": "", "getsebool": ""})

    def test_detection_never_consults_the_path_variable(self):
        with patch.dict(os.environ, {"PATH": "/tmp/evil"}), patch("shutil.which", side_effect=AssertionError):
            se.detect_binaries(exists=lambda path: False)


class ImportAndSurfaceTests(unittest.TestCase):
    def test_importing_the_module_runs_nothing(self):
        def forbidden(*args, **kwargs):
            raise AssertionError(f"executed on import: {args}")

        spec = importlib.util.spec_from_file_location("swayshell_selinux_import_probe", ROOT / "lib/swayshell/selinux.py")
        module = importlib.util.module_from_spec(spec)
        with patch("subprocess.Popen", forbidden), patch("subprocess.run", forbidden), \
                patch("subprocess.call", forbidden), patch("subprocess.check_call", forbidden), \
                patch("subprocess.check_output", forbidden), patch("os.system", forbidden), \
                patch("os.popen", forbidden), patch("os.posix_spawn", forbidden), patch("os.execv", forbidden), \
                patch("os.path.isfile", forbidden), patch("os.access", forbidden):
            spec.loader.exec_module(module)
        self.assertTrue(callable(module.read_summary))

    def test_importing_the_bridge_runs_nothing(self):
        def forbidden(*args, **kwargs):
            raise AssertionError(f"executed on import: {args}")

        spec = importlib.util.spec_from_file_location("swayshell_selinux_cli_probe", ROOT / "shell/core/selinux_cli.py")
        module = importlib.util.module_from_spec(spec)
        with patch("subprocess.Popen", forbidden), patch("subprocess.run", forbidden), \
                patch("os.system", forbidden):
            spec.loader.exec_module(module)
        self.assertTrue(callable(module.main))

    def test_there_is_no_way_to_change_selinux(self):
        for path in ("lib/swayshell/selinux.py", "shell/core/selinux_cli.py"):
            source = (ROOT / path).read_text()
            for word in ("setenforce", "setsebool", "semanage", "restorecon", "pkexec", "systemd-run",
                         "enforce 0", "selinux=0", "/etc/selinux", "os.environ", "shell=True"):
                with self.subTest(path=path, word=word):
                    self.assertNotIn(word, source)
        self.assertEqual([name for name in dir(se) if name.startswith(("set_", "disable", "enable", "write", "perform"))], [])

    def test_only_the_three_read_binaries_are_named_with_a_path(self):
        source = (ROOT / "lib/swayshell/selinux.py").read_text()
        paths = set(re.findall(r"(?<![\w.~-])/(?:usr/)?s?bin/[\w.+-]*", source))
        self.assertEqual(paths, {f"/usr/{directory}/{name}" for directory in ("sbin", "bin")
                                 for name in ("sestatus", "getenforce", "getsebool")})


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("swayshell_selinux_cli", ROOT / "shell/core/selinux_cli.py")
        cls.cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cli)

    def call(self, arguments, outputs=None, **options):
        options.setdefault("euid", lambda: 1000)
        return self.cli.main(arguments, binaries=BINARIES, run=runner(outputs or {}), **options)

    def test_summary_and_booleans_emit_json_serializable_results(self):
        outputs = {BINARIES["getenforce"]: done("Enforcing\n"), BINARIES["sestatus"]: done(SESTATUS_ENFORCING),
                   BINARIES["getsebool"]: done(GETSEBOOL_NORMAL)}
        result = self.call(["summary"], outputs)
        self.assertEqual((result["ok"], result["mode"], result["policy"]), (True, "enforcing", "targeted"))
        self.assertEqual(json.loads(json.dumps(result)), result)
        result = self.call(["booleans"], outputs)
        self.assertEqual((result["ok"], result["total"]), (True, 4))
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_invalid_arguments_are_refused_without_running(self):
        for arguments in ([], ["status"], ["summary", "extra"], ["booleans", "-P"], ["set", "x", "on"],
                          ["setenforce", "0"], [""], ["--terminal"]):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.call(arguments), {"ok": False, "messageKey": "selinux.action_invalid"})

    def test_root_is_refused_by_the_bridge_and_the_library(self):
        self.assertEqual(self.call(["summary"], euid=lambda: 0), {"ok": False, "messageKey": "selinux.root_unsupported"})
        self.assertEqual(self.call(["booleans"], euid=lambda: 0), {"ok": False, "messageKey": "selinux.root_unsupported"})
        with patch("os.geteuid", return_value=0):
            result = self.cli.main(["summary"], binaries=BINARIES, run=no_run)
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.root_unsupported"})

    def test_absent_binaries_report_unavailable(self):
        result = self.cli.main(["summary"], binaries={}, run=no_run, euid=lambda: 1000)
        self.assertEqual((result["ok"], result["status"], result["messageKey"]), (True, "unavailable", "selinux.unavailable"))

    def test_unexpected_failures_become_a_message_key(self):
        outputs = {BINARIES["getenforce"]: RuntimeError("boom")}
        self.assertEqual(self.call(["summary"], outputs), {"ok": False, "messageKey": "selinux.read_failed"})

    def test_only_listed_error_keys_leave_the_bridge(self):
        keys = {"selinux.root_unsupported", "selinux.unavailable", "selinux.read_failed", "selinux.timeout",
                "selinux.output_too_large", "selinux.action_invalid"}
        self.assertEqual(set(se.ERROR_KEYS), keys)
        for key in keys:
            self.assertEqual(se.error_key(key), key)
        # An unknown key, the key of a text that is not an error, and anything that is not a string.
        for value in ("selinux.nonsense", "selinux.title", "selinux.loading", "../etc/passwd", "", None, 5,
                      ["selinux.timeout"], {"k": 1}):
            with self.subTest(value=value):
                self.assertEqual(se.error_key(value), "selinux.read_failed")

        def failing(message):
            def reader(**options):
                raise se.SelinuxError(message)
            return reader

        for message, expected in (("selinux.timeout", "selinux.timeout"), ("selinux.title", "selinux.read_failed"),
                                  ("whatever", "selinux.read_failed")):
            with self.subTest(error=message), patch.dict(self.cli.READERS, {"summary": failing(message)}):
                self.assertEqual(self.call(["summary"]), {"ok": False, "messageKey": expected})
        # A reader that reports a failure with a key outside the list is sanitised too.
        for value in ("selinux.nonsense", "selinux.title", None, 7):
            with self.subTest(reported=value), patch.dict(
                    self.cli.READERS, {"summary": lambda **options: {"ok": False, "messageKey": value}}):
                self.assertEqual(self.call(["summary"]), {"ok": False, "messageKey": "selinux.read_failed"})

    def test_message_keys_exist_in_both_catalogs(self):
        keys = {"selinux.root_unsupported", "selinux.unavailable", "selinux.read_failed", "selinux.timeout",
                "selinux.output_too_large", "selinux.action_invalid"}
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text())
            with self.subTest(language=language):
                self.assertFalse(keys - catalog.keys())
                for key in keys:
                    self.assertTrue(catalog[key].strip())
        used = set()
        for path in ("lib/swayshell/selinux.py", "shell/core/selinux_cli.py"):
            used.update(re.findall(r'"(selinux\.[a-z_]+)"', (ROOT / path).read_text()))
        self.assertEqual(used, keys)


if __name__ == "__main__":
    unittest.main()
