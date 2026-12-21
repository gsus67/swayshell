import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shlex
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
    calls, options_seen = [], []

    def run(argv, **options):
        calls.append(list(argv))
        options_seen.append(options)
        result = outputs[argv[0]]
        if isinstance(result, Exception):
            raise result
        return result

    run.calls = calls
    run.options = options_seen
    return run


def no_run(argv, **options):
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

    def test_an_explicit_environment_replaces_the_minimal_one_as_a_copy(self):
        given = {"LC_ALL": "C", "LANG": "C", "XDG_RUNTIME_DIR": "/run/user/1000"}
        with patch("subprocess.Popen", side_effect=FileNotFoundError("missing")) as popen:
            se.run_argv(["/usr/bin/systemd-run", "--user"], env=given)
        self.assertEqual(popen.call_args.kwargs["env"], given)
        self.assertIsNot(popen.call_args.kwargs["env"], given)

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

    def test_a_child_that_cannot_be_killed_is_still_a_timeout_result(self):
        # A privileged child owned by root refuses the signal (PermissionError); one that is gone
        # already raises ProcessLookupError. Neither may escape from run_argv.
        for error in (PermissionError(1, "denied"), ProcessLookupError(3, "gone")):
            reader, writer = os.pipe()
            self.addCleanup(os.close, writer)
            events = []

            class Child:
                stdout = os.fdopen(reader, "rb")
                returncode = None

                def poll(self):
                    return None

                def kill(self):
                    events.append("kill")
                    raise error

                def wait(self, timeout=None):
                    events.append(("wait", timeout))
                    if timeout is None:
                        raise AssertionError("unbounded wait on a child that may survive")
                    raise subprocess.TimeoutExpired("child", timeout)

            child = Child()
            with self.subTest(error=type(error).__name__), patch("subprocess.Popen", return_value=child):
                result = se.run_argv(["/usr/bin/pkexec", "x"], timeout=0.1)
            self.assertEqual((result.timed_out, result.returncode, result.os_error), (True, -1, False))
            self.assertEqual(events[0], "kill")
            self.assertTrue(child.stdout.closed)
            self.assertEqual(events[1][0], "wait")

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
        self.assertEqual(set(se.BINARY_PATHS),
                         {"sestatus", "getenforce", "getsebool", "setsebool", "pkexec", "systemd_run"})
        for name, paths in se.BINARY_PATHS.items():
            for path in paths:
                with self.subTest(path=path):
                    program = name.replace("_", "-")
                    self.assertIn(path, (f"/usr/sbin/{program}", f"/usr/bin/{program}"))
        self.assertEqual(se.BINARY_PATHS["systemd_run"], ("/usr/bin/systemd-run",))
        self.assertEqual(se.BINARY_PATHS["setsebool"], ("/usr/sbin/setsebool", "/usr/bin/setsebool"))
        self.assertEqual(se.BINARY_PATHS["pkexec"], ("/usr/bin/pkexec",))

    def test_first_existing_path_wins_and_absent_is_empty(self):
        present = {"/usr/bin/sestatus", "/usr/sbin/getenforce", "/usr/bin/getenforce", "/usr/bin/setsebool",
                   "/usr/bin/pkexec", "/usr/bin/systemd-run"}
        found = se.detect_binaries(exists=present.__contains__)
        self.assertEqual(found, {"sestatus": "/usr/bin/sestatus", "getenforce": "/usr/sbin/getenforce",
                                 "getsebool": "", "setsebool": "/usr/bin/setsebool", "pkexec": "/usr/bin/pkexec",
                                 "systemd_run": "/usr/bin/systemd-run"})
        self.assertEqual(se.detect_binaries(exists=lambda path: False),
                         {"sestatus": "", "getenforce": "", "getsebool": "", "setsebool": "", "pkexec": "",
                          "systemd_run": ""})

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

    def test_there_is_no_way_to_change_the_mode(self):
        for path in ("lib/swayshell/selinux.py", "shell/core/selinux_cli.py"):
            source = (ROOT / path).read_text()
            for word in ("setenforce", "semanage", "restorecon",
                         "enforce 0", "selinux=0", "/etc/selinux", "shell=True"):
                with self.subTest(path=path, word=word):
                    self.assertNotIn(word, source)
        # The session variables (for the transient unit and for its client) are read in exactly one place.
        self.assertIn("def _session_source", (ROOT / "lib/swayshell/selinux.py").read_text())
        self.assertEqual((ROOT / "lib/swayshell/selinux.py").read_text().count("os.environ"), 1)
        self.assertNotIn("os.environ", (ROOT / "shell/core/selinux_cli.py").read_text())
        # The only writer is the boolean one; there is no function that names the mode or SELinux itself.
        self.assertEqual([name for name in dir(se) if name.startswith(("set_", "disable", "enable", "write", "perform"))],
                         ["set_boolean"])

    def test_only_the_official_binaries_are_named_with_a_path(self):
        source = (ROOT / "lib/swayshell/selinux.py").read_text()
        paths = set(re.findall(r"(?<![\w.~-])/(?:usr/)?s?bin/[\w.+-]*", source))
        self.assertEqual(paths, {f"/usr/{directory}/{name}" for directory in ("sbin", "bin")
                                 for name in ("sestatus", "getenforce", "getsebool", "setsebool")}
                         | {"/usr/bin/pkexec", "/usr/bin/systemd-run"})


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
                "selinux.output_too_large", "selinux.action_invalid", "selinux.boolean_invalid",
                "selinux.boolean_unknown", "selinux.privilege_unavailable", "selinux.apply_failed",
                "selinux.boolean_unchanged"}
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
        keys = set(se.ERROR_KEYS) | {"selinux.boolean_applied"}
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


WRITE_BINARIES = {**BINARIES, "setsebool": "/usr/sbin/setsebool", "pkexec": "/usr/bin/pkexec"}
KNOWN = ["virt_use_usb", "httpd_can_network_connect", "abrt_anon_write", "a" * 128]
SETSEBOOL = "/usr/sbin/setsebool"
PKEXEC = "/usr/bin/pkexec"
SYSTEMD_RUN = "/usr/bin/systemd-run"
WRAPPED = {**WRITE_BINARIES, "systemd_run": SYSTEMD_RUN}


def forbidden_io():
    """Patches that make any subprocess, shell, file or environment access fail the test."""
    def forbidden(*args, **kwargs):
        raise AssertionError(f"input or output in a pure function: {args}")

    stack = [patch(target, forbidden) for target in (
        "subprocess.Popen", "subprocess.run", "subprocess.call", "subprocess.check_call",
        "subprocess.check_output", "os.system", "os.popen", "os.posix_spawn", "os.execv", "os.path.isfile",
        "os.path.exists", "os.access", "os.getenv", "builtins.open", "io.open", "os.open", "os.read",
        "os.write", "os.pipe", "os.stat", "os.lstat", "os.listdir", "os.scandir", "os.remove", "os.unlink",
        "os.mkdir", "os.rename", "os.kill", "os.fork", "os.execve", "os.spawnv", "os.putenv")]
    # The environment mapping is a trap too: any read of it fails.
    stack.append(patch.object(os, "environ", ForbiddenEnvironment()))
    return stack


class ForbiddenEnvironment(dict):
    def _fail(self, *args, **kwargs):
        raise AssertionError("environment access in a pure function")

    __getitem__ = get = __contains__ = __iter__ = keys = items = copy = _fail


class PureBooleanTests(unittest.TestCase):
    def setUp(self):
        for patcher in forbidden_io():
            patcher.start()
            self.addCleanup(patcher.stop)

    def reject(self, key, *args, **kwargs):
        with self.assertRaises(se.SelinuxError) as raised:
            se.validate_boolean(*args, **kwargs)
        self.assertEqual(str(raised.exception), key)

    def test_accepts_a_listed_name_with_on_or_off(self):
        self.assertEqual(se.validate_boolean("httpd_can_network_connect", "on", KNOWN),
                         ("httpd_can_network_connect", "on"))
        self.assertEqual(se.validate_boolean("virt_use_usb", "off", tuple(KNOWN)), ("virt_use_usb", "off"))
        self.assertEqual(se.validate_boolean("a" * 128, "on", set(KNOWN)), ("a" * 128, "on"))

    def test_value_is_exactly_on_or_off(self):
        for value in ("1", "0", "true", "false", "True", "On", "ON", "OFF", "Off", "", " on", "on ", "on\n",
                      "yes", "enable", "-P", "on;off", None, 1, 0, True, b"on", ["on"]):
            with self.subTest(value=value):
                self.reject("selinux.boolean_invalid", "virt_use_usb", value, KNOWN)

    def test_name_must_have_the_token_shape(self):
        for name in ("", "has space", "virt use usb", "-P", ";", "virt_use_usb;reboot", "virt_use_usb ",
                     " virt_use_usb", "virt_use_usb\n", "1virt", "_virt", "../etc", "a/b", "$(id)", "`id`",
                     "vírt", "a" * 129, "a" * 500, None, 5, b"virt_use_usb", ["virt_use_usb"],
                     "virt_use_usb=on", "name=value", "=", "-N", "--help", "-", "--", "virt\nuse_usb",
                     "virt_use_usb\nhttpd_can_network_connect", "\nvirt_use_usb", "virt\r\nuse"):
            with self.subTest(name=name):
                # Even when the very same text is in the list, the shape is checked first.
                self.reject("selinux.boolean_invalid", name, "on", KNOWN + [name] if isinstance(name, str) else KNOWN)

    def test_name_must_be_in_the_list_exactly(self):
        for name in ("not_a_boolean", "VIRT_USE_USB", "virt_use_usb2", "virt_use_us", "httpd", "b" * 128):
            with self.subTest(name=name):
                self.reject("selinux.boolean_unknown", name, "on", KNOWN)
        self.reject("selinux.boolean_unknown", "virt_use_usb", "on", [])
        self.reject("selinux.boolean_unknown", "virt_use_usb", "on", None)
        self.reject("selinux.boolean_unknown", "virt_use_usb", "on", "virt_use_usb")
        self.reject("selinux.boolean_unknown", "virt_use_usb", "on", [b"virt_use_usb", 5, None])

    def test_builds_exactly_the_privileged_argv(self):
        self.assertEqual(se.build_set_boolean("httpd_can_network_connect", "on", True, KNOWN, WRITE_BINARIES),
                         [PKEXEC, SETSEBOOL, "-P", "httpd_can_network_connect", "on"])
        self.assertEqual(se.build_set_boolean("httpd_can_network_connect", "off", False, KNOWN, WRITE_BINARIES),
                         [PKEXEC, SETSEBOOL, "httpd_can_network_connect", "off"])
        usr_bin = {"pkexec": PKEXEC, "setsebool": "/usr/bin/setsebool"}
        self.assertEqual(se.build_set_boolean("virt_use_usb", "off", True, KNOWN, usr_bin),
                         [PKEXEC, "/usr/bin/setsebool", "-P", "virt_use_usb", "off"])

    def test_persistent_must_be_a_real_bool(self):
        for persistent in (1, 0, "True", "true", "-P", "", None, [], [True]):
            with self.subTest(persistent=persistent), self.assertRaises(se.SelinuxError) as raised:
                se.build_set_boolean("virt_use_usb", "on", persistent, KNOWN, WRITE_BINARIES)
            self.assertEqual(str(raised.exception), "selinux.boolean_invalid")

    def test_the_builder_applies_the_same_validation(self):
        for name, value, key in (("virt_use_usb", "1", "selinux.boolean_invalid"), ("-P", "on", "selinux.boolean_invalid"),
                                 ("virt_use_usb;x", "on", "selinux.boolean_invalid"),
                                 ("nope", "on", "selinux.boolean_unknown"), ("a" * 129, "on", "selinux.boolean_invalid")):
            with self.subTest(name=name, value=value), self.assertRaises(se.SelinuxError) as raised:
                se.build_set_boolean(name, value, False, KNOWN, WRITE_BINARIES)
            self.assertEqual(str(raised.exception), key)

    def test_missing_relative_or_unofficial_programs_are_refused(self):
        for binaries in ({}, None, {"pkexec": PKEXEC}, {"setsebool": SETSEBOOL}, {"pkexec": "", "setsebool": SETSEBOOL},
                         {"pkexec": PKEXEC, "setsebool": ""}, {"pkexec": "pkexec", "setsebool": SETSEBOOL},
                         {"pkexec": PKEXEC, "setsebool": "setsebool"}, {"pkexec": None, "setsebool": 5},
                         # Absolute but not an official path: a planted program is never run.
                         {"pkexec": "/tmp/x", "setsebool": SETSEBOOL}, {"pkexec": PKEXEC, "setsebool": "/tmp/x"},
                         {"pkexec": "/usr/sbin/pkexec", "setsebool": SETSEBOOL},
                         {"pkexec": PKEXEC, "setsebool": "/usr/local/bin/setsebool"},
                         {"pkexec": PKEXEC, "setsebool": "/usr/bin/../bin/setsebool"},
                         {"pkexec": "/usr/bin/pkexec ", "setsebool": SETSEBOOL},
                         {"pkexec": "/home/user/bin/pkexec", "setsebool": "/home/user/bin/setsebool"}):
            with self.subTest(binaries=binaries), self.assertRaises(se.SelinuxError) as raised:
                se.build_set_boolean("virt_use_usb", "on", False, KNOWN, binaries)
            self.assertEqual(str(raised.exception), "selinux.privilege_unavailable")

    def test_the_preview_is_shlex_join_of_the_same_argv(self):
        for persistent in (False, True):
            argv = se.build_set_boolean("virt_use_usb", "on", persistent, KNOWN, WRITE_BINARIES)
            before = list(argv)
            self.assertEqual(se.preview_command(argv), shlex.join(argv))
            self.assertEqual(argv, before)
        self.assertEqual(se.preview_command(["/usr/bin/pkexec", "/usr/sbin/setsebool", "-P", "a_b", "on"]),
                         "/usr/bin/pkexec /usr/sbin/setsebool -P a_b on")
        # Quoting is display only: the argv itself never contains quotes or spaces.
        self.assertEqual(se.preview_command(["a b", "c'd"]), shlex.join(["a b", "c'd"]))
        self.assertEqual(shlex.split(se.preview_command(["a b", "c'd"])), ["a b", "c'd"])
        for part in se.build_set_boolean("virt_use_usb", "on", True, KNOWN, WRITE_BINARIES):
            self.assertNotRegex(part, r"[\s'\"]")


counted = runner  # records the argv of every call and answers by program path


class BooleanBackendTests(unittest.TestCase):
    OUTPUTS = {BINARIES["getsebool"]: done(GETSEBOOL_NORMAL), PKEXEC: done("")}

    def run_action(self, function, name, value, scope, outputs=None, **options):
        run = counted(outputs or self.OUTPUTS)
        options.setdefault("binaries", WRITE_BINARIES)
        return function(name, value, scope, run=run, **USER, **options), run

    def test_preview_only_reads_the_list_and_shows_the_exact_command(self):
        result, run = self.run_action(se.preview_boolean, "httpd_can_network_connect", "off", "permanent")
        self.assertEqual(run.calls, [[BINARIES["getsebool"], "-a"]])
        self.assertEqual(result, {"ok": True, "messageKey": "", "previousValue": "on",
                                  "command": f"{PKEXEC} {SETSEBOOL} -P httpd_can_network_connect off"})
        result, run = self.run_action(se.preview_boolean, "abrt_anon_write", "on", "session")
        self.assertEqual((result["command"], result["previousValue"]), (f"{PKEXEC} {SETSEBOOL} abrt_anon_write on", "off"))
        self.assertEqual(run.calls, [[BINARIES["getsebool"], "-a"]])

    def test_set_runs_the_previewed_argv_after_reading_the_previous_value(self):
        result, run = self.run_action(se.set_boolean, "httpd_can_network_connect", "off", "permanent")
        self.assertEqual(run.calls, [[BINARIES["getsebool"], "-a"],
                                     [PKEXEC, SETSEBOOL, "-P", "httpd_can_network_connect", "off"]])
        self.assertEqual(result, {"ok": True, "messageKey": "selinux.boolean_applied", "previousValue": "on",
                                  "command": shlex.join(run.calls[1])})
        preview, _ = self.run_action(se.preview_boolean, "httpd_can_network_connect", "off", "permanent")
        self.assertEqual(preview["command"], result["command"])
        result, run = self.run_action(se.set_boolean, "abrt_anon_write", "on", "session")
        self.assertEqual(run.calls[1], [PKEXEC, SETSEBOOL, "abrt_anon_write", "on"])
        self.assertEqual(result["previousValue"], "off")

    def test_deadlines_are_75_seconds_for_session_and_160_for_permanent(self):
        self.assertEqual((se.SESSION_TIMEOUT_SECONDS, se.PERMANENT_TIMEOUT_SECONDS), (75, 160))
        for scope, seconds in (("session", 75), ("permanent", 160)):
            calls = []

            def spy(argv, **options):
                calls.append((list(argv), options))
                return done(GETSEBOOL_NORMAL if argv[-1] == "-a" else "")

            with self.subTest(scope=scope), patch.object(se, "run_argv", spy):
                result = se.set_boolean("virt_use_usb", "off", scope, binaries=WRITE_BINARIES, **USER)
            self.assertTrue(result["ok"])
            self.assertEqual([entry[0][0] for entry in calls], [BINARIES["getsebool"], PKEXEC])
            self.assertEqual(calls[1][1], {"timeout": seconds})
            self.assertNotIn("timeout", calls[0][1])

    def test_the_deadline_also_applies_to_an_injected_run(self):
        for scope, seconds in (("session", 75), ("permanent", 160)):
            _, run = self.run_action(se.set_boolean, "virt_use_usb", "off", scope)
            with self.subTest(scope=scope):
                self.assertEqual(run.options, [{}, {"timeout": seconds}])

    def test_the_privileged_command_runs_inside_a_transient_user_unit(self):
        session_env = {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway-ipc.sock", "OTHER": "x",
                       "XDG_RUNTIME_DIR": "/run/user/1000", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}
        for scope, flags in (("session", []), ("permanent", ["-P"])):
            validated = [PKEXEC, SETSEBOOL, *flags, "virt_use_usb", "off"]
            run = counted({BINARIES["getsebool"]: done(GETSEBOOL_NORMAL), SYSTEMD_RUN: done("")})
            with self.subTest(scope=scope):
                result = se.set_boolean("virt_use_usb", "off", scope, binaries=WRAPPED, run=run, env=session_env, **USER)
                self.assertEqual(run.calls[0], [BINARIES["getsebool"], "-a"])
                wrapped = run.calls[1]
                self.assertEqual(wrapped[0], SYSTEMD_RUN)
                self.assertEqual(wrapped.count("--"), 1)
                separator = wrapped.index("--")
                # What runs is exactly the validated argv; the unit is only transport.
                self.assertEqual(wrapped[separator + 1:], validated)
                self.assertEqual(result["command"], shlex.join(validated))
                for flag in ("--user", "--wait", "--pipe", "--collect", "--expand-environment=no",
                             "--setenv=WAYLAND_DISPLAY=wayland-1", "--setenv=SWAYSOCK=/run/user/1000/sway-ipc.sock",
                             "--setenv=LC_ALL=C"):
                    self.assertIn(flag, wrapped[:separator])
                self.assertFalse([part for part in wrapped[:separator] if "OTHER" in part])
                # Only the wrapped command carries the environment; the read keeps the minimal one.
                self.assertEqual(run.options[0], {})
                self.assertEqual(run.options[1], {"timeout": 75 if scope == "session" else 160, "env": {
                    "LC_ALL": "C", "LANG": "C", "XDG_RUNTIME_DIR": "/run/user/1000",
                    "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}})
                preview = se.preview_boolean("virt_use_usb", "off", scope, binaries=WRAPPED, run=run, **USER)
                self.assertEqual(preview["command"], result["command"])
                self.assertNotIn("systemd-run", preview["command"])

    def popen_environments(self, binaries, env=None):
        """The environment each real `run_argv` launch gets; the read is answered without launching."""
        seen = []

        def popen(argv, **kwargs):
            seen.append((list(argv), kwargs["env"]))
            raise FileNotFoundError("never launched")

        def run(argv, **options):
            if argv == [BINARIES["getsebool"], "-a"]:
                return done(GETSEBOOL_NORMAL)
            return se.run_argv(argv, **options)

        with patch("subprocess.Popen", popen):
            result = se.set_boolean("virt_use_usb", "off", "session", binaries=binaries, run=run, env=env, **USER)
        self.assertEqual(result["messageKey"], "selinux.apply_failed")
        return seen

    def test_the_wrapped_command_gets_the_user_bus_variables_in_its_own_environment(self):
        bus = {"XDG_RUNTIME_DIR": "/run/user/1000", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}
        seen = self.popen_environments(WRAPPED, {**bus, "WAYLAND_DISPLAY": "wayland-1", "PATH": "/tmp/evil"})
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0][0], SYSTEMD_RUN)
        self.assertEqual(seen[0][1], {"LC_ALL": "C", "LANG": "C", **bus})

    def test_the_wrapped_environment_defaults_to_the_process_environment(self):
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/run/user/7", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/x",
                                     "LD_PRELOAD": "/tmp/x.so"}):
            seen = self.popen_environments(WRAPPED)
        self.assertEqual(seen[0][1], {"LC_ALL": "C", "LANG": "C", "XDG_RUNTIME_DIR": "/run/user/7",
                                      "DBUS_SESSION_BUS_ADDRESS": "unix:path=/x"})

    def test_missing_bus_variables_are_not_invented(self):
        for env, expected in (({}, {}), ({"XDG_RUNTIME_DIR": ""}, {}),
                              ({"XDG_RUNTIME_DIR": "/run/user/1000"}, {"XDG_RUNTIME_DIR": "/run/user/1000"}),
                              ({"DBUS_SESSION_BUS_ADDRESS": "unix:path=/b"}, {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/b"})):
            with self.subTest(env=env):
                seen = self.popen_environments(WRAPPED, env)
                self.assertEqual(seen[0][1], {"LC_ALL": "C", "LANG": "C", **expected})

    def test_an_unwrapped_command_and_every_read_keep_the_minimal_environment(self):
        bus = {"XDG_RUNTIME_DIR": "/run/user/1000", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}
        seen = self.popen_environments(WRITE_BINARIES, bus)
        self.assertEqual([entry[1] for entry in seen], [{"LC_ALL": "C", "LANG": "C"}])
        with patch.dict(os.environ, bus), patch("subprocess.Popen", side_effect=FileNotFoundError("x")) as popen:
            se.read_booleans(binaries=WRAPPED, **USER)
        self.assertEqual(popen.call_args.kwargs["env"], {"LC_ALL": "C", "LANG": "C"})
        self.assertIsNone(se.wrapped_environment(WRITE_BINARIES, bus))
        self.assertIsNone(se.wrapped_environment(None, bus))

    def test_without_a_known_systemd_run_the_validated_argv_runs_as_it_is(self):
        for unit_runner in ("", None, "/tmp/x", "systemd-run", "/usr/sbin/systemd-run", 7):
            run = counted(self.OUTPUTS)
            with self.subTest(systemd_run=unit_runner):
                se.set_boolean("virt_use_usb", "off", "session", binaries={**WRITE_BINARIES, "systemd_run": unit_runner},
                               run=run, **USER)
                self.assertEqual(run.calls[1], [PKEXEC, SETSEBOOL, "virt_use_usb", "off"])

    def test_a_timeout_reports_the_command_the_previous_value_and_that_it_may_have_applied(self):
        for scope, flags in (("session", []), ("permanent", ["-P"])):
            run = counted({BINARIES["getsebool"]: done(GETSEBOOL_NORMAL),
                           PKEXEC: done("", returncode=-1, timed_out=True)})
            with self.subTest(scope=scope):
                result = se.set_boolean("virt_use_usb", "off", scope, binaries=WRITE_BINARIES, run=run, **USER)
                self.assertEqual(result, {"ok": False, "messageKey": "selinux.timeout", "previousValue": "on",
                                          "command": shlex.join([PKEXEC, SETSEBOOL, *flags, "virt_use_usb", "off"])})
        texts = {language: json.loads((ROOT / f"i18n/{language}.json").read_text())["selinux.timeout"]
                 for language in ("es", "en")}
        self.assertIn("pudo aplicarse", texts["es"])
        self.assertIn("may have been applied", texts["en"])

    def test_a_session_boolean_that_already_has_the_value_is_not_changed(self):
        for name, value, current in (("virt_use_usb", "on", "on"), ("abrt_anon_write", "off", "off")):
            for function in (se.set_boolean, se.preview_boolean):
                with self.subTest(name=name, function=function.__name__):
                    run = counted(self.OUTPUTS)
                    result = function(name, value, "session", binaries=WRAPPED, run=run, **USER)
                    self.assertEqual(result, {"ok": False, "messageKey": "selinux.boolean_unchanged",
                                              "previousValue": current})
                    self.assertEqual(run.calls, [[BINARIES["getsebool"], "-a"]])

    def test_a_permanent_change_runs_even_when_the_running_value_is_the_same(self):
        # The running value says nothing about the persistent one: `setsebool -P` always runs.
        for name, value in (("virt_use_usb", "on"), ("abrt_anon_write", "off")):
            validated = [PKEXEC, SETSEBOOL, "-P", name, value]
            preview = se.preview_boolean(name, value, "permanent", binaries=WRAPPED,
                                         run=counted(self.OUTPUTS), **USER)
            with self.subTest(name=name):
                self.assertEqual(preview, {"ok": True, "messageKey": "", "previousValue": value,
                                           "command": shlex.join(validated)})
                run = counted({**self.OUTPUTS, SYSTEMD_RUN: done("")})
                result = se.set_boolean(name, value, "permanent", binaries=WRAPPED, run=run, **USER)
                self.assertEqual(result, {"ok": True, "messageKey": "selinux.boolean_applied",
                                          "previousValue": value, "command": shlex.join(validated)})
                self.assertEqual(run.calls[1][0], SYSTEMD_RUN)
                self.assertEqual(run.calls[1][run.calls[1].index("--") + 1:], validated)

    def test_the_unchanged_message_texts_exist_and_the_key_is_known(self):
        self.assertIn("selinux.boolean_unchanged", se.ERROR_KEYS)
        self.assertEqual(se.error_key("selinux.boolean_unchanged"), "selinux.boolean_unchanged")
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text())
            self.assertTrue(catalog["selinux.boolean_unchanged"].strip())

    def test_nothing_privileged_runs_when_the_validation_fails(self):
        for name, value, scope, key in (
                ("nope", "on", "session", "selinux.boolean_unknown"),
                ("virt_use_usb", "1", "session", "selinux.boolean_invalid"),
                ("virt_use_usb", "On", "permanent", "selinux.boolean_invalid"),
                ("-P", "on", "session", "selinux.boolean_invalid"),
                ("virt_use_usb;reboot", "on", "session", "selinux.boolean_invalid"),
                ("virt_use_usb", "on", "forever", "selinux.action_invalid"),
                ("virt_use_usb", "on", "", "selinux.action_invalid"),
                ("virt_use_usb", "on", None, "selinux.action_invalid")):
            for function in (se.set_boolean, se.preview_boolean):
                with self.subTest(name=name, value=value, scope=scope, function=function.__name__):
                    run = counted(self.OUTPUTS)
                    with self.assertRaises(se.SelinuxError) as raised:
                        function(name, value, scope, binaries=WRITE_BINARIES, run=run, **USER)
                    self.assertEqual(str(raised.exception), key)
                    self.assertNotIn(PKEXEC, [call[0] for call in run.calls])

    def test_a_missing_program_blocks_before_running_anything_privileged(self):
        for binaries in ({**WRITE_BINARIES, "pkexec": ""}, {**WRITE_BINARIES, "setsebool": ""}):
            run = counted(self.OUTPUTS)
            with self.subTest(binaries=binaries), self.assertRaises(se.SelinuxError) as raised:
                se.set_boolean("virt_use_usb", "on", "session", binaries=binaries, run=run, **USER)
            self.assertEqual(str(raised.exception), "selinux.privilege_unavailable")
            self.assertEqual(run.calls, [[BINARIES["getsebool"], "-a"]])

    def test_the_list_is_read_again_so_a_boolean_that_vanished_is_refused(self):
        outputs = {BINARIES["getsebool"]: done("abrt_anon_write --> off\n"), PKEXEC: done("")}
        run = counted(outputs)
        with self.assertRaises(se.SelinuxError) as raised:
            se.set_boolean("virt_use_usb", "on", "session", binaries=WRITE_BINARIES, run=run, **USER)
        self.assertEqual(str(raised.exception), "selinux.boolean_unknown")
        self.assertEqual(run.calls, [[BINARIES["getsebool"], "-a"]])

    def test_an_unreadable_list_blocks_the_change(self):
        for output, key in ((done("", returncode=1), "selinux.read_failed"),
                            (done("", timed_out=True, returncode=-1), "selinux.timeout"),
                            (done("", truncated=True, returncode=-1), "selinux.output_too_large")):
            run = counted({BINARIES["getsebool"]: output, PKEXEC: done("")})
            with self.subTest(key=key), self.assertRaises(se.SelinuxError) as raised:
                se.set_boolean("virt_use_usb", "on", "session", binaries={**WRITE_BINARIES, "getenforce": ""},
                               run=run, **USER)
            self.assertEqual(str(raised.exception), key)
            self.assertEqual(run.calls, [[BINARIES["getsebool"], "-a"]])
        run = counted({})
        with self.assertRaises(se.SelinuxError) as raised:
            se.set_boolean("virt_use_usb", "on", "session", binaries={**WRITE_BINARIES, "getsebool": ""}, run=run, **USER)
        self.assertEqual(str(raised.exception), "selinux.unavailable")
        self.assertEqual(run.calls, [])

    def test_failures_of_the_privileged_command_are_reported_with_the_command(self):
        for outcome, key in ((done("", returncode=126), "selinux.apply_failed"),
                             (done("", returncode=1), "selinux.apply_failed"),
                             (done("", returncode=-2, os_error=True), "selinux.apply_failed"),
                             (done("", returncode=-1, timed_out=True), "selinux.timeout")):
            result, run = self.run_action(se.set_boolean, "virt_use_usb", "off", "session",
                                          {BINARIES["getsebool"]: done(GETSEBOOL_NORMAL), PKEXEC: outcome})
            with self.subTest(key=key, returncode=outcome.returncode):
                self.assertEqual(result, {"ok": False, "messageKey": key, "previousValue": "on",
                                          "command": f"{PKEXEC} {SETSEBOOL} virt_use_usb off"})

    def test_root_is_refused_before_anything_runs(self):
        for function in (se.set_boolean, se.preview_boolean):
            with self.subTest(function=function.__name__), self.assertRaises(se.SelinuxError) as raised:
                function("virt_use_usb", "on", "session", binaries=WRITE_BINARIES, run=no_run, euid=lambda: 0)
            self.assertEqual(str(raised.exception), "selinux.root_unsupported")

    def test_the_mode_is_never_touched(self):
        source = (ROOT / "lib/swayshell/selinux.py").read_text()
        self.assertEqual(sorted(set(re.findall(r'"(setenforce|semanage|restorecon)"', source))), [])
        calls = []
        for name, value in (("virt_use_usb", "off"), ("abrt_anon_write", "on")):
            for scope in ("session", "permanent"):
                _, run = self.run_action(se.set_boolean, name, value, scope)
                self.assertEqual(len(run.calls), 2)
                calls.extend(run.calls)
        for call in calls:
            self.assertIn(call[0], (BINARIES["getsebool"], PKEXEC))
            if call[0] == PKEXEC:
                self.assertEqual(call[1], SETSEBOOL)
                self.assertLessEqual(set(call[2:-2]), {"-P"})


class BooleanBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("swayshell_selinux_cli_boolean", ROOT / "shell/core/selinux_cli.py")
        cls.cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cli)

    OUTPUTS = {BINARIES["getsebool"]: done(GETSEBOOL_NORMAL), PKEXEC: done("")}

    def call(self, arguments, outputs=None, run=None, **options):
        options.setdefault("euid", lambda: 1000)
        run = run or runner(self.OUTPUTS if outputs is None else outputs)
        return self.cli.main(arguments, binaries=WRITE_BINARIES, run=run, **options), run

    def test_preview_shows_the_command_and_only_reads_the_list(self):
        result, run = self.call(["preview-boolean", "httpd_can_network_connect", "off", "permanent"])
        self.assertEqual(result, {"ok": True, "messageKey": "", "previousValue": "on",
                                  "command": f"{PKEXEC} {SETSEBOOL} -P httpd_can_network_connect off"})
        self.assertEqual(run.calls, [[BINARIES["getsebool"], "-a"]])
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_set_boolean_runs_pkexec_setsebool_and_reports_the_previous_value(self):
        result, run = self.call(["set-boolean", "abrt_anon_write", "on", "session"])
        self.assertEqual(result, {"ok": True, "messageKey": "selinux.boolean_applied", "previousValue": "off",
                                  "command": f"{PKEXEC} {SETSEBOOL} abrt_anon_write on"})
        self.assertEqual(run.calls, [[BINARIES["getsebool"], "-a"], [PKEXEC, SETSEBOOL, "abrt_anon_write", "on"]])
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_set_boolean_is_not_run_when_the_validation_fails(self):
        for arguments, key in ((["set-boolean", "nope", "on", "session"], "selinux.boolean_unknown"),
                               (["set-boolean", "virt_use_usb", "1", "session"], "selinux.boolean_invalid"),
                               (["set-boolean", "virt_use_usb", "ON", "permanent"], "selinux.boolean_invalid"),
                               (["set-boolean", "-P", "on", "session"], "selinux.boolean_invalid"),
                               (["set-boolean", "a;b", "on", "session"], "selinux.boolean_invalid"),
                               (["set-boolean", "a" * 129, "on", "session"], "selinux.boolean_invalid"),
                               (["preview-boolean", "nope", "on", "session"], "selinux.boolean_unknown")):
            with self.subTest(arguments=arguments):
                result, run = self.call(arguments)
                self.assertEqual(result, {"ok": False, "messageKey": key})
                self.assertNotIn(PKEXEC, [call[0] for call in run.calls])

    def test_only_the_exact_actions_and_argument_counts_are_accepted(self):
        for arguments in (["set-boolean"], ["set-boolean", "virt_use_usb"], ["set-boolean", "virt_use_usb", "on"],
                          ["set-boolean", "virt_use_usb", "on", "session", "extra"],
                          ["set-boolean", "virt_use_usb", "on", "session", "-P"],
                          ["preview-boolean", "virt_use_usb", "on"],
                          ["preview-boolean", "virt_use_usb", "on", "session", "x"],
                          ["set-boolean", "virt_use_usb", "on", "forever"], ["set-boolean", "virt_use_usb", "on", ""],
                          ["set-boolean", "virt_use_usb", "on", "Session"],
                          ["set_boolean", "virt_use_usb", "on", "session"],
                          ["Set-Boolean", "virt_use_usb", "on", "session"],
                          ["setsebool", "-P", "virt_use_usb", "on"], ["setenforce", "0", "x", "y"],
                          ["set-enforcing"], ["set-enforcing", "1"], ["apply", "virt_use_usb", "on", "session"],
                          ["summary", "virt_use_usb", "on", "session"], ["booleans", "x"], ["--terminal"],
                          ["--terminal", "en", "set-boolean", "virt_use_usb", "on", "session"],
                          [""], []):
            with self.subTest(arguments=arguments):
                result, _ = self.call(arguments, run=no_run)
                self.assertEqual(result, {"ok": False, "messageKey": "selinux.action_invalid"})

    def test_root_is_refused_for_the_new_actions_without_running(self):
        for action in ("preview-boolean", "set-boolean"):
            with self.subTest(action=action):
                result, _ = self.call([action, "virt_use_usb", "on", "session"], run=no_run, euid=lambda: 0)
                self.assertEqual(result, {"ok": False, "messageKey": "selinux.root_unsupported"})
        with patch("os.geteuid", return_value=0):
            result = self.cli.main(["set-boolean", "virt_use_usb", "on", "session"], binaries=WRITE_BINARIES, run=no_run)
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.root_unsupported"})

    def test_failures_of_the_command_leave_the_bridge_with_a_listed_key(self):
        outputs = {BINARIES["getsebool"]: done(GETSEBOOL_NORMAL), PKEXEC: done("", returncode=126)}
        result, _ = self.call(["set-boolean", "virt_use_usb", "off", "session"], outputs)
        self.assertEqual((result["ok"], result["messageKey"], result["previousValue"]),
                         (False, "selinux.apply_failed", "on"))
        for value in ("selinux.nonsense", "selinux.title", None, 7):
            with self.subTest(reported=value), patch.dict(
                    self.cli.BOOLEAN_ACTIONS, {"set-boolean": lambda *args, **options: {"ok": False, "messageKey": value}}):
                result, _ = self.call(["set-boolean", "virt_use_usb", "off", "session"], run=no_run)
                self.assertEqual(result, {"ok": False, "messageKey": "selinux.read_failed"})
        with patch.dict(self.cli.BOOLEAN_ACTIONS, {"set-boolean": lambda *args, **options: 1 / 0}):
            result, _ = self.call(["set-boolean", "virt_use_usb", "off", "session"], run=no_run)
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.read_failed"})

    def test_terminal_mode_only_accepts_set_boolean_from_a_terminal_as_a_user(self):
        class Terminal:
            def __init__(self, tty):
                self.tty = tty

            def isatty(self):
                return self.tty

        arguments = ["en", "set-boolean", "virt_use_usb", "on", "session"]
        with patch.object(self.cli, "main", side_effect=AssertionError("must not run")):
            with patch("sys.stdin", Terminal(False)), patch("os.geteuid", return_value=1000):
                self.assertEqual(self.cli.terminal_main(arguments), 2)
            with patch("sys.stdin", Terminal(True)), patch("os.geteuid", return_value=0):
                self.assertEqual(self.cli.terminal_main(arguments), 2)
            with patch("sys.stdin", Terminal(True)), patch("os.geteuid", return_value=1000):
                for bad in ([], ["en"], ["en", "set-boolean"], arguments[:-1], arguments + ["x"],
                            ["en", "preview-boolean", "virt_use_usb", "on", "session"],
                            ["en", "summary"], ["en", "booleans"], ["en", "setenforce", "0", "x", "y"]):
                    with self.subTest(arguments=bad):
                        self.assertEqual(self.cli.terminal_main(bad), 2)

    def test_terminal_mode_only_accepts_a_known_language_code(self):
        class Terminal:
            @staticmethod
            def isatty():
                return True

        action = ["set-boolean", "virt_use_usb", "on", "session"]
        for language in ("", "xx", "EN", "en_US", "es_ES", "../en", "en\n", "en ", "-h", "set-boolean", "fr", "e", "ENG"):
            with self.subTest(language=language), patch("sys.stdin", Terminal()), \
                    patch("os.geteuid", return_value=1000), \
                    patch.object(self.cli, "main", side_effect=AssertionError("must not run")), \
                    patch.object(self.cli, "detect_binaries", side_effect=AssertionError("must not detect")):
                self.assertEqual(self.cli.terminal_main([language, *action]), 2)
        for language in self.cli.LANGUAGES:
            with self.subTest(language=language), patch("sys.stdin", Terminal()), \
                    patch("os.geteuid", return_value=1000), \
                    patch.object(self.cli, "main", return_value={"ok": True, "messageKey": ""}), \
                    patch.object(self.cli, "detect_binaries", return_value=WRITE_BINARIES), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(self.cli.terminal_main([language, *action]), 0)
        self.assertEqual(set(self.cli.LANGUAGES), {"es", "en"})

    def test_unchanged_session_value_is_reported_through_the_bridge_without_running_the_command(self):
        for action in ("preview-boolean", "set-boolean"):
            with self.subTest(action=action):
                result, run = self.call([action, "virt_use_usb", "on", "session"])
                self.assertEqual(result, {"ok": False, "messageKey": "selinux.boolean_unchanged",
                                          "previousValue": "on"})
                self.assertEqual(run.calls, [[BINARIES["getsebool"], "-a"]])
                self.assertEqual(json.loads(json.dumps(result)), result)

    def test_a_permanent_change_to_the_running_value_still_previews_and_runs_through_the_bridge(self):
        command = f"{PKEXEC} {SETSEBOOL} -P virt_use_usb on"
        result, run = self.call(["preview-boolean", "virt_use_usb", "on", "permanent"])
        self.assertEqual(result, {"ok": True, "messageKey": "", "previousValue": "on", "command": command})
        self.assertEqual(run.calls, [[BINARIES["getsebool"], "-a"]])
        result, run = self.call(["set-boolean", "virt_use_usb", "on", "permanent"])
        self.assertEqual(result, {"ok": True, "messageKey": "selinux.boolean_applied", "previousValue": "on",
                                  "command": command})
        self.assertEqual(run.calls, [[BINARIES["getsebool"], "-a"], [PKEXEC, SETSEBOOL, "-P", "virt_use_usb", "on"]])

    def test_names_with_an_equals_sign_option_or_newline_are_refused_without_running(self):
        for name in ("virt_use_usb=on", "-N", "--help", "virt\nuse_usb", "a=b"):
            for action in ("preview-boolean", "set-boolean"):
                with self.subTest(name=name, action=action):
                    result, run = self.call([action, name, "on", "session"])
                    self.assertEqual(result, {"ok": False, "messageKey": "selinux.boolean_invalid"})
                    self.assertNotIn(PKEXEC, [call[0] for call in run.calls])

    def test_terminal_mode_prints_the_command_and_the_translated_message(self):
        class Terminal:
            @staticmethod
            def isatty():
                return True

        for language, text, ok, code in (("en", "The SELinux boolean was changed.", True, 0),
                                         ("es", "Se cambió el booleano de SELinux.", True, 0),
                                         ("en", "The SELinux boolean was not changed", False, 1)):
            seen = []
            message = "selinux.boolean_applied" if ok else "selinux.apply_failed"

            def fake_main(arguments, **options):
                seen.append((arguments, sorted(options)))
                # The terminal helper must keep the controlling terminal for pkexec: no systemd-run.
                self.assertEqual(options["binaries"], {**WRITE_BINARIES, "systemd_run": ""})
                return {"ok": ok, "messageKey": message, "command": f"{PKEXEC} {SETSEBOOL} virt_use_usb on",
                        "previousValue": "off"}

            output = io.StringIO()
            with self.subTest(language=language, ok=ok), patch("sys.stdin", Terminal()), \
                    patch("os.geteuid", return_value=1000), patch.object(self.cli, "main", fake_main), \
                    patch.object(self.cli, "detect_binaries", return_value=WRAPPED), \
                    contextlib.redirect_stdout(output):
                self.assertEqual(self.cli.terminal_main([language, "set-boolean", "virt_use_usb", "on", "session"]), code)
            self.assertEqual(seen, [(["set-boolean", "virt_use_usb", "on", "session"], ["binaries"])])
            lines = output.getvalue().splitlines()
            self.assertEqual(lines[0], f"{PKEXEC} {SETSEBOOL} virt_use_usb on")
            self.assertTrue(lines[1].startswith(text), lines)


if __name__ == "__main__":
    unittest.main()
