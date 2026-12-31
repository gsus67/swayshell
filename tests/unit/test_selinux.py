import ast
import contextlib
import importlib.util
import io
import itertools
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from tests.unit import fake_accounts
from tests.unit.fake_accounts import FakeAccounts
from tests.unit.probe_process import popen_in_group

from swayshell import selinux as se
from swayshell import selinux_preflight as preflight

BINARIES = {"sestatus": "/usr/sbin/sestatus", "getenforce": "/usr/sbin/getenforce",
            "getsebool": "/usr/sbin/getsebool"}
USER = {"euid": lambda: 1000}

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


_accounts_patch = None


def setUpModule():
    # The tests judge rules over a made-up machine without accounts, never over the real one.
    global _accounts_patch
    _accounts_patch = fake_accounts.use()


def tearDownModule():
    _accounts_patch.stop()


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
        self.assertTrue(callable(kwargs["preexec_fn"]))

    def test_an_explicit_environment_replaces_the_minimal_one_as_a_copy(self):
        given = {"LC_ALL": "C", "LANG": "C", "XDG_RUNTIME_DIR": "/run/user/1000"}
        with patch("subprocess.Popen", side_effect=FileNotFoundError("missing")) as popen:
            se.run_argv(["/usr/bin/systemd-run", "--user"], env=given)
        self.assertEqual(popen.call_args.kwargs["env"], given)
        self.assertIsNot(popen.call_args.kwargs["env"], given)
        # The wrapped privileged command has its own unit and limits.
        self.assertIsNone(popen.call_args.kwargs["preexec_fn"])

    def test_the_command_dies_with_a_helper_that_is_killed(self):
        # The interface cancels a read with SIGKILL: sealert must not go on alone.
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from swayshell import selinux; "
                "selinux.run_argv(['/usr/bin/sleep', '30'])")

        def state(pid):
            try:
                return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
            except (FileNotFoundError, ProcessLookupError):
                return "gone"

        def command_of(pid):
            try:
                return Path(f"/proc/{pid}/cmdline").read_bytes()
            except (FileNotFoundError, ProcessLookupError):
                return b""

        # The group is ended only when the block does: the command has to die on its own before that.
        with popen_in_group([sys.executable, "-I", "-c", code, str(ROOT / "lib")]) as helper:
            child, deadline = 0, time.monotonic() + 10
            while not child and time.monotonic() < deadline:
                found = Path(f"/proc/{helper.pid}/task/{helper.pid}/children").read_text().split()
                child = next((int(pid) for pid in found if command_of(pid).startswith(b"/usr/bin/sleep\0")), 0)
                time.sleep(0.02)
            self.assertTrue(child, "the command never started")
            helper.kill()
            helper.wait(timeout=10)
            deadline = time.monotonic() + 10
            while state(child) not in ("gone", "Z", "X") and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertIn(state(child), ("gone", "Z", "X"))

    def test_a_missing_executable_is_a_result_not_an_exception(self):
        result = se.run_argv(["/nonexistent/swayshell-selinux-test"])
        self.assertEqual((result.os_error, result.returncode), (True, -2))

    def test_output_exit_status_and_clean_environment(self):
        code = "import os, sys; sys.stdout.write(os.environ.get('LC_ALL', '') + ',' + str(sorted(k for k in os.environ if k in ('HOME', 'PATH', 'LD_PRELOAD', 'USER'))))"
        with patch.dict(os.environ, {"HOME": "/home/x", "LD_PRELOAD": "/tmp/x.so", "USER": "x"}):  # noqa: S108 - hostile value, never written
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

                def kill(self, *, events=events, error=error):
                    events.append("kill")
                    raise error

                def wait(self, timeout=None, *, events=events):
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

    def test_a_command_ended_by_a_signal_is_cut_off_never_a_refusal(self):
        result = se.run_argv([sys.executable, "-I", "-c", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"])
        self.assertEqual((result.interrupted, result.os_error, result.returncode), (True, False, -1))
        self.assertEqual(se._step_failure(result, "selinux.apply_failed"), "selinux.interrupted")

    def test_an_error_while_reading_a_started_command_is_not_a_failure_to_start_it(self):
        class Broken(se.selectors.DefaultSelector):
            def select(self, timeout=None):
                raise OSError(5, "I/O error")

        with patch.object(se.selectors, "DefaultSelector", Broken):
            result = se.run_argv([sys.executable, "-I", "-c", "import time; time.sleep(30)"])
        self.assertEqual((result.interrupted, result.os_error, result.returncode), (True, False, -1))
        # For a read it is still a failed read.
        with self.assertRaisesRegex(se.SelinuxError, "selinux.read_failed"):
            se._output(result)

    def test_output_over_the_limit_is_cut_off_and_flagged(self):
        code = "import sys; sys.stdout.write('x' * 2000000)"
        result = se.run_argv([sys.executable, "-I", "-c", code], limit=1000)
        self.assertTrue(result.truncated)
        self.assertEqual(result.stdout, "")
        code = "import sys; sys.stdout.write('x' * 1000)"
        result = se.run_argv([sys.executable, "-I", "-c", code], limit=1000)
        self.assertEqual((result.truncated, len(result.stdout)), (False, 1000))

    def test_partial_output_over_the_limit_keeps_exactly_the_first_bytes(self):
        code = "import sys; sys.stdout.write('abcdefghij' * 200000)"
        result = se.run_argv([sys.executable, "-I", "-c", code], limit=1000, partial=True)
        self.assertEqual((result.truncated, result.timed_out, result.returncode), (True, False, -1))
        self.assertEqual(result.stdout, "abcdefghij" * 100)
        code = "import sys; sys.stdout.write('x' * 1000)"
        result = se.run_argv([sys.executable, "-I", "-c", code], limit=1000, partial=True)
        self.assertEqual((result.truncated, len(result.stdout)), (False, 1000))

    def test_discarded_output_is_drained_never_limited_and_never_kills_the_command(self):
        # `restorecon -R` over a big tree prints a lot: with a limit the command would be killed half
        # way (it was a partial relabel). In `discard` mode the output is read and dropped instead.
        code = f"import sys; sys.stdout.write('x' * {se.OUTPUT_LIMIT * 3}); sys.exit(4)"
        result = se.run_argv([sys.executable, "-I", "-c", code])
        self.assertTrue(result.truncated)  # the default still cuts it off ...
        result = se.run_argv([sys.executable, "-I", "-c", code], discard=True)
        # ... and the discard mode lets it finish: the exit status is the command's own.
        self.assertEqual((result.returncode, result.stdout, result.truncated, result.timed_out, result.os_error),
                         (4, "", False, False, False))

    def test_discarded_output_still_has_its_deadline(self):
        started = time.monotonic()
        result = se.run_argv([sys.executable, "-I", "-c", "import time; time.sleep(30)"], timeout=0.5, discard=True)
        self.assertTrue(result.timed_out)
        self.assertLess(time.monotonic() - started, 10)

    def test_invalid_utf8_is_replaced_not_raised(self):
        result = se.run_argv([sys.executable, "-I", "-c", "import sys; sys.stdout.buffer.write(b'a\\xff\\xfeb')"])
        self.assertEqual(result.stdout, "a\ufffd\ufffdb")


class BinaryDetectionTests(unittest.TestCase):
    def test_closed_list_of_absolute_official_paths(self):
        self.assertEqual(set(se.BINARY_PATHS), {"sestatus", "getenforce", "getsebool", "setsebool", "semanage",
                                                "restorecon", "matchpathcon", "pkexec", "systemd_run",
                                                "sealert", "setenforce"})
        for name, paths in se.BINARY_PATHS.items():
            for path in paths:
                with self.subTest(path=path):
                    program = name.replace("_", "-")
                    self.assertIn(path, (f"/usr/sbin/{program}", f"/usr/bin/{program}"))
        self.assertEqual(se.BINARY_PATHS["systemd_run"], ("/usr/bin/systemd-run",))
        self.assertEqual(se.BINARY_PATHS["setsebool"], ("/usr/sbin/setsebool", "/usr/bin/setsebool"))
        self.assertEqual(se.BINARY_PATHS["pkexec"], ("/usr/bin/pkexec",))
        self.assertEqual(se.BINARY_PATHS["semanage"], ("/usr/sbin/semanage", "/usr/bin/semanage"))
        self.assertEqual(se.BINARY_PATHS["restorecon"], ("/usr/sbin/restorecon", "/usr/bin/restorecon"))
        self.assertEqual(se.BINARY_PATHS["matchpathcon"], ("/usr/sbin/matchpathcon", "/usr/bin/matchpathcon"))
        self.assertEqual(se.BINARY_PATHS["sealert"], ("/usr/bin/sealert",))
        self.assertEqual(se.BINARY_PATHS["setenforce"], ("/usr/sbin/setenforce", "/usr/bin/setenforce"))
        # The label check reads as the user: it is not one of the programs of the read-only status.
        self.assertNotIn("matchpathcon", se.READ_BINARIES)

    def test_first_existing_path_wins_and_absent_is_empty(self):
        present = {"/usr/bin/sestatus", "/usr/sbin/getenforce", "/usr/bin/getenforce", "/usr/bin/setsebool",
                   "/usr/bin/semanage", "/usr/sbin/restorecon", "/usr/bin/matchpathcon", "/usr/bin/pkexec",
                   "/usr/bin/systemd-run", "/usr/bin/sealert", "/usr/sbin/setenforce"}
        found = se.detect_binaries(exists=present.__contains__)
        self.assertEqual(found, {"sestatus": "/usr/bin/sestatus", "getenforce": "/usr/sbin/getenforce",
                                 "getsebool": "", "setsebool": "/usr/bin/setsebool",
                                 "semanage": "/usr/bin/semanage", "restorecon": "/usr/sbin/restorecon",
                                 "matchpathcon": "/usr/bin/matchpathcon",
                                 "pkexec": "/usr/bin/pkexec", "systemd_run": "/usr/bin/systemd-run",
                                 "sealert": "/usr/bin/sealert", "setenforce": "/usr/sbin/setenforce"})
        self.assertEqual(se.detect_binaries(exists=lambda path: False),
                         {"sestatus": "", "getenforce": "", "getsebool": "", "setsebool": "", "semanage": "",
                          "restorecon": "", "matchpathcon": "", "pkexec": "", "systemd_run": "", "sealert": "",
                          "setenforce": ""})

    def test_detection_never_consults_the_path_variable(self):
        with patch.dict(os.environ, {"PATH": "/tmp/evil"}), patch("shutil.which", side_effect=AssertionError):  # noqa: S108 - hostile PATH, never written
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

    def test_the_mode_only_ever_goes_to_enforcing(self):
        library = (ROOT / "lib/swayshell/selinux.py").read_text()
        # The only argv with setenforce ends in the constant 1: no value of the caller reaches it.
        self.assertEqual(library.count('[pkexec, setenforce, "1"]'), 1)
        self.assertNotRegex(library, r'setenforce, (?!"1"\])')
        for path in ("lib/swayshell/selinux.py", "lib/swayshell/selinux_preflight.py", "shell/core/selinux_cli.py"):
            source = (ROOT / path).read_text()
            # Only the library names the program: the preflight and the bridge never do, in any form.
            program = "setenforce 0" if path.endswith("/selinux.py") else "setenforce"
            for word in (program, "enforce 0", "selinux=0", "shell=True"):
                with self.subTest(path=path, word=word):
                    self.assertNotIn(word, source)
            # The policy files are read (never written) by the unprivileged preflight and by nothing else.
            with self.subTest(path=path, word="/etc/selinux"):
                if path.endswith("selinux_preflight.py"):
                    self.assertIn("/etc/selinux", source)
                    self.assertEqual(source.count('"rb"'), 2)  # both opens are read-only binary
                    self.assertNotRegex(source, r'open\([^)]*"[wax+]')
                else:
                    self.assertNotIn("/etc/selinux", source)
        # The session variables (for the transient unit and for its client) are read in exactly one place.
        self.assertIn("def _session_source", (ROOT / "lib/swayshell/selinux.py").read_text())
        self.assertEqual((ROOT / "lib/swayshell/selinux.py").read_text().count("os.environ"), 1)
        self.assertNotIn("os.environ", (ROOT / "shell/core/selinux_cli.py").read_text())
        self.assertNotIn("os.environ", (ROOT / "lib/swayshell/selinux_preflight.py").read_text())
        # The writers are the boolean, the file context and the port ones (the others have their own
        # names: remove_*, relabel, apply_alert_fix) and the one-way return to enforcing.
        self.assertEqual([name for name in dir(se) if name.startswith(("set_", "disable", "enable", "write", "perform"))],
                         ["set_boolean", "set_context", "set_enforcing", "set_port"])

    def test_only_the_official_binaries_are_named_with_a_path(self):
        for path in ("lib/swayshell/selinux.py", "lib/swayshell/selinux_preflight.py", "shell/core/selinux_cli.py",
                     "lib/swayshell/privileged_unit.py"):
            source = (ROOT / path).read_text()
            paths = set(re.findall(r"(?<![\w.~-])/(?:usr/)?s?bin/[\w.+-]*", source))
            if path.endswith("/privileged_unit.py"):  # the stop of the transient unit and the call it stops
                self.assertEqual(paths, {"/usr/bin/systemctl", "/usr/bin/systemd-run"})
            elif path.endswith("/selinux.py"):
                self.assertEqual(paths, {f"/usr/{directory}/{name}" for directory in ("sbin", "bin")
                                         for name in ("sestatus", "getenforce", "getsebool", "setsebool",
                                                      "semanage", "restorecon", "matchpathcon", "setenforce")}
                                 | {"/usr/bin/pkexec", "/usr/bin/systemd-run", "/usr/bin/sealert"})
            else:  # the preflight and the bridge take every program from the detected binaries
                self.assertEqual(paths, set(), path)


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
                "selinux.boolean_unchanged", "selinux.boolean_session_only", "selinux.path_invalid", "selinux.type_invalid",
                "selinux.port_invalid", "selinux.home_type_refused", "selinux.home_scan_refused",
                "selinux.path_too_long", "selinux.context_failed", "selinux.relabel_failed",
                "selinux.port_failed", "selinux.path_symlink", "selinux.preflight.symlink",
                "selinux.preflight.path_missing",
                "selinux.preflight.conflict", "selinux.preflight.nested_mount",
                "selinux.preflight.rule_missing", "selinux.preflight.disabled",
                "selinux.preflight.read_failed", "selinux.preflight.ports_not_loaded",
                "selinux.alerts_missing", "selinux.alerts_unreadable",
                "selinux.alert_not_applicable", "selinux.enforcing_unchanged", "selinux.mode_failed",
                "selinux.interrupted", "selinux.permissive_read_failed",
                "selinux.boolean_local_read_failed"}
        self.assertEqual(set(se.ERROR_KEYS), keys)
        self.assertEqual({key for key in keys if key.startswith("selinux.preflight.")},
                         set(preflight.PREFLIGHT_KEYS))
        # A finished change is not an error: its key never leaves the bridge as one.
        for key in se.APPLIED_KEYS:
            self.assertEqual(se.error_key(key), "selinux.read_failed")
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
                    self.cli.READERS,
                    {"summary": lambda *, value=value, **options: {"ok": False, "messageKey": value}}):
                self.assertEqual(self.call(["summary"]), {"ok": False, "messageKey": "selinux.read_failed"})

    def test_every_file_type_says_who_gains_access_in_both_catalogs(self):
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text())
            for name in se.FILE_CONTEXT_TYPES:
                with self.subTest(language=language, file_type=name):
                    self.assertTrue(catalog.get("selinux.ctx_access_" + name, "").strip())
            with self.subTest(language=language, over="home"):
                # A whole home is refused with any type, so no warning is left for it.
                self.assertNotIn("selinux.ctx_access_user_home_t_over_home", catalog)

    def test_the_access_warning_of_user_home_t_says_what_each_service_needs_and_can_do(self):
        # httpd_read_user_content is enough for the web server to read home files, and Samba with its
        # own boolean also changes and deletes them. Whole clauses: the names alone would also be
        # there in a text that asked for both web booleans.
        clauses = {
            "es": (("el servidor web, que lee con httpd_read_user_content aunque httpd_enable_homedirs "
                    "esté desactivado"),
                   "Samba, que con samba_enable_home_dirs puede leer, cambiar y borrar"),
            "en": (("the web server, which reads with httpd_read_user_content even when "
                    "httpd_enable_homedirs is off"),
                   "Samba, which with samba_enable_home_dirs can read, change and delete"),
        }
        for language, needed_clauses in clauses.items():
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text())
            key = "selinux.ctx_access_user_home_t"
            for needed in needed_clauses:
                with self.subTest(language=language, key=key, needed=needed):
                    self.assertIn(needed, catalog[key])
            with self.subTest(language=language, key=key, claim="both web booleans"):
                self.assertNotRegex(catalog[key], r"a la vez|\bboth\b")

    def test_the_texts_on_homes_do_not_claim_that_the_key_labels_kept_services_out(self):
        # ssh_home_t and gpg_secret_t are home content too: the same booleans already let the web
        # server and Samba in, so no text may say the keys were protected before or that
        # relabelling widens who reaches them.
        texts = {}
        guide = (ROOT / "docs/SELINUX.md").read_text(encoding="utf-8")
        start = guide.index("- **Carpetas personales:**")
        texts["SELINUX.md"] = guide[start:guide.index("\n- **", start + 1)]
        design = (ROOT / "docs/DISENO-SELINUX-FIREWALL.md").read_text(encoding="utf-8")
        texts["DISENO-SELINUX-FIREWALL.md"] = next(
            line for line in design.splitlines() if line.startswith("| **Carpetas personales**"))
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        start = changelog.index("- **SELinux: un tipo de servicio ya no abre")
        texts["CHANGELOG.md"] = changelog[start:changelog.index("\n- **", start + 1)]
        for where, text in texts.items():
            flat = " ".join(text.split())
            with self.subTest(where=where):
                self.assertNotRegex(flat, "más restrictivas|more restrictive")
                self.assertNotRegex(flat, "estaban protegid|were protected|ampliar quién|widen who|"
                                          "ampliarse quién|no des por hecho|do not assume|"
                                          "etiqueta anterior|previous label")

    def test_the_access_warning_of_the_web_content_type_says_it_can_also_change_and_delete(self):
        # Checked with sesearch on the targeted policy: CGI scripts (httpd_sys_script_t) read, write
        # and delete httpd_sys_content_t with httpd_unified && httpd_enable_cgi, while httpd_t
        # itself needs httpd_builtin_scripting too. The text must not say less than that.
        clauses = {"es": "con httpd_unified y httpd_enable_cgi activados, los scripts CGI "
                         "(httpd_sys_script_t) también podrán cambiarlos y borrarlos, y el propio "
                         "servidor, si además está activado httpd_builtin_scripting",
                   "en": "with httpd_unified and httpd_enable_cgi on, CGI scripts "
                         "(httpd_sys_script_t) will also be able to change and delete them, and "
                         "so will the server itself if httpd_builtin_scripting is on too"}
        for language, needed in clauses.items():
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text())
            with self.subTest(language=language):
                self.assertIn(needed, catalog["selinux.ctx_access_httpd_sys_content_t"])

    def test_the_texts_on_home_rules_say_that_single_hidden_files_are_refused_too(self):
        with self.assertRaisesRegex(Exception, "selinux.home_type_refused"):
            se.validate_file_context("/home/ana/.netrc", "httpd_sys_content_t")
        texts = {language: json.loads((ROOT / f"i18n/{language}.json").read_text())["selinux.home_type_refused"]
                 for language in ("es", "en")}
        guide = (ROOT / "docs/SELINUX.md").read_text(encoding="utf-8")
        start = guide.index("- **Carpetas personales:**")
        texts["SELINUX.md"] = guide[start:guide.index("\n- **", start + 1)]
        design = (ROOT / "docs/DISENO-SELINUX-FIREWALL.md").read_text(encoding="utf-8")
        texts["DISENO-SELINUX-FIREWALL.md"] = next(
            line for line in design.splitlines() if line.startswith("| **Carpetas personales**"))
        for where, text in texts.items():
            with self.subTest(where=where):
                self.assertIn(".netrc", text)

    def test_the_texts_on_returning_to_enforcing_say_it_lasts_until_the_restart(self):
        # `setenforce 1` is not written to the boot configuration: with SELINUX=permissive in it the
        # computer comes back as permissive, and both the confirmation and the result must say so.
        for language, word in (("es", "reiniciar"), ("en", "restart")):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text())
            for key in ("selinux.enforcing_confirm_restart", "selinux.enforcing_applied_until_restart"):
                with self.subTest(language=language, key=key):
                    self.assertIn(word, catalog[key])
                    self.assertIn("permissive", catalog[key])
            # With SELINUX=disabled in the boot configuration the computer starts with SELinux off.
            for key in ("selinux.enforcing_confirm_disabled", "selinux.enforcing_applied_disabled"):
                with self.subTest(language=language, key=key):
                    self.assertIn(word, catalog[key])
                    self.assertIn("disabled", catalog[key])

    def test_the_document_names_every_error_the_bridge_may_answer(self):
        text = (ROOT / "docs/SELINUX.md").read_text(encoding="utf-8")
        start = text.index("Una respuesta de error solo puede traer")
        paragraph = text[start:text.index("cualquier otra", start)]
        preflight_keys = {key for key in se.ERROR_KEYS if key.startswith("selinux.preflight.")}
        self.assertEqual(set(re.findall(r"`(selinux\.[a-z_]+)`", paragraph)), se.ERROR_KEYS - preflight_keys)
        counts = re.findall(r"las\s+(?:mismas\s+)?(\d+)\s+(?:del|que)\s+`ERROR_KEYS`", text)
        self.assertEqual(counts, [str(len(se.ERROR_KEYS))] * 2)

    def test_message_keys_exist_in_both_catalogs(self):
        keys = set(se.ERROR_KEYS) | set(se.APPLIED_KEYS) | set(se.WARNING_KEYS)
        self.assertEqual(len(se.APPLIED_KEYS), 9)
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text())
            with self.subTest(language=language):
                self.assertFalse(keys - catalog.keys())
                for key in keys:
                    self.assertTrue(catalog[key].strip())
        used = set()
        for path in ("lib/swayshell/selinux.py", "lib/swayshell/selinux_preflight.py", "shell/core/selinux_cli.py"):
            used.update(re.findall(r'"(selinux\.[a-z_.]+)"', (ROOT / path).read_text()))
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


class NoIOTestCase(unittest.TestCase):
    """The traps of `forbidden_io()` are set only while the code of a test runs. unittest formats an
    error as soon as a test or a subtest fails, before any cleanup, and reads the source for the
    traceback: with the traps still set, the whole run would abort without a report."""

    traps = ()

    def io_patches(self):
        return forbidden_io()

    def set_traps(self):
        self.traps = self.io_patches()
        for patcher in self.traps:
            patcher.start()

    def lift_traps(self):
        for patcher in reversed(self.traps):
            patcher.stop()
        self.traps = ()

    def _callTestMethod(self, method):
        self.set_traps()
        try:
            super()._callTestMethod(method)
        finally:
            self.lift_traps()

    @contextlib.contextmanager
    def subTest(self, *args, **params):
        with super().subTest(*args, **params):
            try:
                yield
            finally:
                self.lift_traps()
        self.set_traps()  # unittest has recorded the outcome: the rest of the test is trapped again


class NoIOTestCaseTests(unittest.TestCase):
    def test_a_failure_is_reported_and_the_traps_stay_on_for_the_test_code(self):
        seen = []

        class Sample(NoIOTestCase):
            def test_subtests(self):
                for index in range(2):
                    with self.subTest(index=index):
                        seen.append(open)
                        self.fail("in a subtest")
                seen.append(open)
                os.stat("/")

            def test_method(self):
                seen.append(open)
                self.fail("in the method")

        real_open, real_stat = open, os.stat
        result = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromTestCase(Sample).run(result)
        # Two subtests, the trap hit after them and the plain method: four failures, no crash.
        self.assertEqual((result.testsRun, len(result.failures), len(result.errors)), (2, 4, 0))
        self.assertEqual(len(seen), 4)
        self.assertNotIn(real_open, seen)
        self.assertIn("input or output in a pure function", result.failures[-1][1])
        self.assertEqual((open, os.stat), (real_open, real_stat))


class PureBooleanTests(NoIOTestCase):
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
                         {"pkexec": "/tmp/x", "setsebool": SETSEBOOL}, {"pkexec": PKEXEC, "setsebool": "/tmp/x"},  # noqa: S108 - rejected path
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
    OUTPUTS: ClassVar[dict[str, object]] = {BINARIES["getsebool"]: done(GETSEBOOL_NORMAL), PKEXEC: done("")}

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

            def spy(argv, *, calls=calls, **options):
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
                             "--setenv=LC_ALL=C", "--setenv=LANG=C", "--setenv=LANGUAGE="):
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
        seen = self.popen_environments(WRAPPED, {**bus, "WAYLAND_DISPLAY": "wayland-1", "PATH": "/tmp/evil"})  # noqa: S108 - hostile PATH, never written
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0][0], SYSTEMD_RUN)
        self.assertEqual(seen[0][1], {"LC_ALL": "C", "LANG": "C", **bus})

    def test_the_wrapped_environment_defaults_to_the_process_environment(self):
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/run/user/7", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/x",
                                     "LD_PRELOAD": "/tmp/x.so"}):  # noqa: S108 - hostile value, never written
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
        for unit_runner in ("", None, "/tmp/x", "systemd-run", "/usr/sbin/systemd-run", 7):  # noqa: S108 - rejected path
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

    def test_a_change_whose_output_was_cut_off_is_uncertain_never_a_plain_failure(self):
        # The client is killed and the unit stopped: the change may already have been made.
        for flag in ("truncated", "interrupted"):
            cut = done(returncode=-1, **{flag: True})
            for scope in ("session", "permanent"):
                run = counted({BINARIES["getsebool"]: done(GETSEBOOL_NORMAL), PKEXEC: cut})
                with self.subTest(flag=flag, scope=scope):
                    result = se.set_boolean("virt_use_usb", "off", scope, binaries=WRITE_BINARIES, run=run, **USER)
                    self.assertEqual((result["ok"], result["messageKey"], result["previousValue"]),
                                     (False, "selinux.interrupted", "on"))
        self.assertEqual(se.error_key("selinux.interrupted"), "selinux.interrupted")
        for language, words in (("es", ("Resultado incierto", "pudo aplicarse")),
                                ("en", ("Uncertain result", "may have been applied"))):
            text = json.loads((ROOT / f"i18n/{language}.json").read_text())["selinux.interrupted"]
            for word in words:
                self.assertIn(word, text)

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
            result, _ = self.run_action(se.set_boolean, "virt_use_usb", "off", "session",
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
        # The module names `setenforce` in one place only, and that place builds a fixed argv
        # towards enforcing: no other code path can run it, neither with "0" nor "Permissive".
        tree = ast.parse((ROOT / "lib/swayshell/selinux.py").read_text())
        mentions = []
        for top in tree.body:
            if isinstance(top, ast.Expr) and isinstance(top.value, ast.Constant):
                continue  # the module docstring
            target = top.targets[0] if isinstance(top, ast.Assign) else top
            owner = getattr(target, "id", getattr(target, "name", ""))
            for node in ast.walk(top):
                if isinstance(node, ast.Constant) and "setenforce" in str(node.value).lower():
                    mentions.append((owner, node.value))
                elif isinstance(node, ast.Name) and node.id == "SETENFORCE_PATHS":
                    mentions.append((owner, node.id))
        self.assertEqual(sorted(mentions), sorted([
            ("SETENFORCE_PATHS", "SETENFORCE_PATHS"),
            ("SETENFORCE_PATHS", "/usr/sbin/setenforce"), ("SETENFORCE_PATHS", "/usr/bin/setenforce"),
            ("BINARY_PATHS", "setenforce"), ("BINARY_PATHS", "SETENFORCE_PATHS"),
            ("build_set_enforcing", "setenforce"), ("build_set_enforcing", "SETENFORCE_PATHS")]))
        build = next(node for node in tree.body if getattr(node, "name", "") == "build_set_enforcing")
        expected = ast.parse('pkexec, setenforce = _privileged_tools(binaries, "setenforce", SETENFORCE_PATHS)\n'
                             'return [pkexec, setenforce, "1"]')
        self.assertEqual([ast.dump(node) for node in build.body[1:]],  # body[0] is the docstring
                         [ast.dump(node) for node in expected.body])
        run = ScriptedRun("Permissive\n")
        se.set_enforcing(binaries=ALERT_BINARIES, run=run, **USER)
        self.assertEqual(run.privileged(), [ENFORCE])
        # The booleans never run it: only getsebool and `pkexec setsebool`.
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

    OUTPUTS: ClassVar[dict[str, object]] = {BINARIES["getsebool"]: done(GETSEBOOL_NORMAL), PKEXEC: done("")}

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
                          ["set-enforcing", "1"], ["set-enforcing", "0"], ["set-enforcing", ""],
                          ["set-enforcing", "virt_use_usb", "on", "session"],
                          ["Set-Enforcing"], ["SET-ENFORCING"], ["set_enforcing"],
                          ["preview-set-enforcing", "1"], ["preview-set-enforcing", "0"],
                          ["preview-set-enforcing", "x", "y"],
                          ["Preview-Set-Enforcing"], ["preview_set_enforcing"],
                          ["apply", "virt_use_usb", "on", "session"],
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
                    self.cli.BOOLEAN_ACTIONS,
                    {"set-boolean": lambda *args, value=value, **options: {"ok": False, "messageKey": value}}):
                result, _ = self.call(["set-boolean", "virt_use_usb", "off", "session"], run=no_run)
                self.assertEqual(result, {"ok": False, "messageKey": "selinux.read_failed"})
        with patch.dict(self.cli.BOOLEAN_ACTIONS, {"set-boolean": lambda *args, **options: 1 / 0}):
            result, _ = self.call(["set-boolean", "virt_use_usb", "off", "session"], run=no_run)
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.interrupted"})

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

            def fake_main(arguments, *, seen=seen, message=message, ok=ok, **options):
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


SEMANAGE = "/usr/sbin/semanage"
RESTORECON = "/usr/sbin/restorecon"
GETENFORCE = BINARIES["getenforce"]
CONTEXT_BINARIES = {**BINARIES, "pkexec": PKEXEC, "semanage": SEMANAGE, "restorecon": RESTORECON}
CONTEXT_WRAPPED = {**CONTEXT_BINARIES, "systemd_run": SYSTEMD_RUN}
PATTERN = "/srv/web(/.*)?"
BASE = "/srv/web"
HTTPD = "httpd_sys_content_t"
# The files the unprivileged preflight reads (the formats of the real ones: comments, `pattern [flag] context`,
# `source target`), keyed by path. Nothing here is the output of a command.
POLICY_FILES = "/etc/selinux/targeted/contexts/files/"
FILE_RULES = {
    "/etc/selinux/config": "SELINUX=enforcing\nSELINUXTYPE=targeted\n",
    POLICY_FILES + "file_contexts.local": (
        "# This file is auto-generated by libsemanage\n# Please use the semanage command to make changes\n"
        "/srv/other(/.*)?\tsystem_u:object_r:samba_share_t:s0\n"
        "/srv/dir(/.*)?    -d    system_u:object_r:etc_t:s0\n"),
    POLICY_FILES + "file_contexts.subs": "/srv/copy /srv/target\n",
    POLICY_FILES + "file_contexts.subs_dist": "/run /var/run\n",
}
# What `semanage port -l -C` prints (only the privileged list-local-ports action reads it) and its rules.
PORT_LOCAL = (
    "SELinux Port Type                    Proto    Port Number\n\n"
    "http_port_t                          tcp      8888\n"
    "ssh_port_t                           tcp      2222, 22\n"
    "vnc_port_t                           udp      5900-5910\n")
LOCAL_PORTS = [("http_port_t", "tcp", "8888"), ("ssh_port_t", "tcp", "2222"), ("ssh_port_t", "tcp", "22"),
               ("vnc_port_t", "udp", "5900-5910")]
# A short `semanage port -l`: a generic range over every free port and two ports of services.
POLICY_PORTS = [("unreserved_port_t", "tcp", "1024-32767"), ("unreserved_port_t", "udp", "1024-32767"),
                ("http_port_t", "tcp", "80"), ("http_cache_port_t", "tcp", "8080-8081")]
# Both lists of a new port that nothing uses, for the tests about something else.
NO_PORTS = {"local_ports": [], "policy_ports": []}
# The lists each port change needs, by its function.
PORT_OPTIONS = {se.set_port: NO_PORTS, se.remove_port: {"local_ports": LOCAL_PORTS}}


def file_reader(files=None):
    """A read_text(path) over FILE_RULES (or `files`): a missing path is FileNotFoundError."""
    table = FILE_RULES if files is None else files
    seen = []

    def read(path):
        seen.append(path)
        if path not in table:
            raise FileNotFoundError(path)
        return table[path]

    read.seen = seen
    return read
MOUNTS_PLAIN = "proc /proc proc rw 0 0\n/dev/sda1 /srv ext4 rw 0 0\n/dev/sda2 /srv/webx ext4 rw 0 0\n"
MOUNTS_NESTED = MOUNTS_PLAIN + "/dev/sdb1 /srv/web/data ext4 rw 0 0\n"


def lstat_reader(links=(), missing=()):
    """An lstat that answers from sets: a link, a missing path, or a folder. It records every path."""
    seen = []

    def lstat(path):
        seen.append(path)
        if path in missing:
            raise FileNotFoundError(path)
        return types.SimpleNamespace(st_mode=(stat.S_IFLNK if path in links else stat.S_IFDIR) | 0o755)

    lstat.seen = seen
    return lstat


def readers(links=(), missing=(), mounts=MOUNTS_PLAIN, files=None):
    return {"lstat": lstat_reader(links, missing), "read_mounts": lambda: mounts, "read_text": file_reader(files)}


# The backend functions that take the injected readers (lstat, mounts, the rules files).
READER_FUNCTIONS = (se.set_context, se.preview_context, se.remove_context, se.preview_remove_context,
                    se.relabel, se.preview_relabel)


class ScriptedRun:
    """A run() for the context tests: getenforce is answered, anything privileged by a script.

    The unprivileged preflight may only run getenforce: any other program that is not wrapped in pkexec
    or systemd-run is a failure of the test (semanage is never run as the user).
    """

    def __init__(self, mode="Enforcing\n", writes=()):
        self.calls, self.options = [], []
        self.mode, self.writes = mode, list(writes)

    def __call__(self, argv, **options):
        self.calls.append(list(argv))
        self.options.append(options)
        if argv[0] == GETENFORCE:
            return self.mode if isinstance(self.mode, se.CommandResult) else done(self.mode)
        if argv[0] not in (PKEXEC, SYSTEMD_RUN):
            raise AssertionError(f"an unprivileged run of {argv}")
        return self.writes.pop(0) if self.writes else done("")

    def privileged(self):
        return [call for call in self.calls if call[0] in (PKEXEC, SYSTEMD_RUN)]

    def privileged_options(self):
        return [option for call, option in zip(self.calls, self.options) if call[0] in (PKEXEC, SYSTEMD_RUN)]


class PureContextTests(NoIOTestCase):
    def reject(self, key, function, *args):
        with self.assertRaises(se.SelinuxError) as raised:
            function(*args)
        self.assertEqual(str(raised.exception), key)

    def test_accepts_exactly_the_patterns_of_the_grammar(self):
        for pattern in ("/srv/web", "/srv/web(/.*)?", "/srv/a/b/c", "/mnt/disk-1/data.d(/.*)?", "/var/www/site",
                        "/var/www/html(/.*)?", "/home/user/pub", "/media/user/USB_stick", "/srv/a@b-c", "/srv/.hidden",
                        "/srv/site.example.com(/.*)?",
                        "/srv/-x", "/srv/" + "a" * 255, "/mnt/x/y/z/w/v/u"):
            with self.subTest(pattern=pattern):
                self.assertEqual(se.validate_file_pattern(pattern), pattern)
                self.assertEqual(se.validate_remove_file_context(pattern), pattern)
                self.assertEqual(se.pattern_base(pattern), pattern.removesuffix("(/.*)?"))
                self.assertEqual(se.validate_path(pattern.removesuffix("(/.*)?")), pattern.removesuffix("(/.*)?"))

    def test_everything_else_is_rejected_never_normalised(self):
        class Lying(str):
            pass

        too_long = "/srv/" + "/".join(["a" * 200] * 21)
        for pattern in ("", "/", "//", "/srv", "/srv/", "/srv/web/", "/srv//web", "/srv/web//", "/srv/../etc",
                        "/srv/web/..", "/srv/./web", "/srv/web/.", "/srv/web/../x", "/srv/ web", "/srv/we b",
                        "/srv/web ", " /srv/web", "/srv/web\n", "/srv/web\t", "/srv/web\x00", "/srv/vé",
                        "/srv/web;id", "/srv/web&x", "/srv/web|x", "/srv/web$(id)", "/srv/web`id`", "/srv/$HOME",
                        "/srv/we*b", "/srv/we?b", "/srv/we[b]", "/srv/we{b}", "/srv/we(b)", "/srv/we\\b",
                        "/srv/we'b", '/srv/we"b', "/srv/we<b", "/srv/we>b", "/srv/we=b", "/srv/we,b", "/srv/we:b",
                        "/srv/we~b", "/srv/we!b", "/srv/we#b", "/srv/we%b", "/srv/we^b",
                        "srv/web", "./srv/web", "~/web", "-t", "--help", "web",
                        # Roots compared by components, not by prefix: equal to a root, or only alike.
                        "/mnt", "/media", "/home", "/var", "/var/www", "/var/www/", "/srvx", "/srvx/web",
                        "/srv-x/web", "/mnt2/x", "/medi/x", "/homes/x", "/var/wwwx/a", "/var/ww/x", "/var/log/x",
                        "/var/lib/x", "/etc/passwd", "/etc", "/usr/share/x", "/bin/x", "/boot/x", "/dev/x",
                        "/proc/self", "/sys/x", "/run/x", "/root/x", "/tmp/x", "/opt/x", "/lib/x", "/sbin/x",  # noqa: S108 - rejected path
                        # The suffix is one literal, once, at the end.
                        "/srv/web(/.*)", "/srv/web(/.*)?(/.*)?", "/srv/web(/.*)?/x", "/srv/(/.*)?", "/srv(/.*)?",
                        "(/.*)?", "/srv/web(/.+)?", "/srv/web(/.*)? ", "/srv/web(/.*)?\n", "/srv/web/(/.*)?",
                        "/srv/web(/.*)?x", "/srv/web(.*)?", "/srv/web(/*)?", "/srv/web/.*", "/srv/web(/.*)?(/.*)?",
                        "/srv/" + "a" * 256, too_long, Lying("/srv/web"),
                        # The literal negative cases of 2.4.1: a repeated suffix, a class, a `..` in the middle
                        # of an allowed root, and a root that is not allowed.
                        "/srv/web(/.*)*", "/srv/[a-z]", "/home/../etc", "/usr/x",
                        # A `+` right after a `.` is a wildcard (and `.` also matches `/`): `/srv/.+` would
                        # label everything below `/srv` at any depth.
                        "/srv/.+", "/srv/a.+", "/srv/..+", "/srv/.+x", "/srv/x.+y", "/srv/web/.+",
                        "/srv/.+/x", "/srv/.+(/.*)?", "/home/.+", "/mnt/disk/a.+b",
                        # A `+` anywhere in a pattern is the repetition of the regular expression of
                        # `semanage` (`/srv/c++` would label `/srv/cc`), never the character.
                        "/srv/c++", "/srv/c++(/.*)?", "/srv/my+dir", "/srv/+x", "/srv/a@b+c", "/mnt/x+/y",
                        "/home/u/a+", "/var/www/x+y(/.*)?",
                        None, 5, True, b"/srv/web", ["/srv/web"], ("/srv/web",), {"/srv/web": 1}):
            with self.subTest(pattern=pattern):
                self.reject("selinux.path_invalid", se.validate_file_pattern, pattern)
                self.reject("selinux.path_invalid", se.validate_remove_file_context, pattern)
                self.reject("selinux.path_invalid", se.pattern_base, pattern)
        self.assertGreater(len(too_long), se.PATH_MAX_LENGTH)

    # A whole home, and hidden folders of a home with whatever they hold.
    WHOLE_HOMES = ("/home/ana", "/home/ana(/.*)?")
    HIDDEN_IN_HOMES = ("/home/ana/.ssh", "/home/ana/.ssh(/.*)?", "/home/ana/.gnupg(/.*)?",
                       "/home/ana/.config/app(/.*)?", "/home/ana/docs/.git(/.*)?", "/home/.snapshots/x")
    EXPOSING_HOMES = WHOLE_HOMES + HIDDEN_IN_HOMES
    OPEN_PATTERNS = ("/home/ana/web", "/home/ana/web(/.*)?", "/home/ana/www/site.example.com(/.*)?",
                     "/srv/.hidden(/.*)?", "/srv/ana", "/var/www/.well-known(/.*)?", "/mnt/disk")

    def test_no_type_ever_covers_a_whole_home_or_a_hidden_folder_of_one(self):
        # user_home_t too: over /home/ana(/.*)? the restorecon -R that follows would replace
        # ssh_home_t of .ssh and gpg_secret_t of .gnupg with it.
        self.assertIn("user_home_t", se.FILE_CONTEXT_TYPES)
        for pattern in self.EXPOSING_HOMES:
            for file_type in se.FILE_CONTEXT_TYPES:
                with self.subTest(pattern=pattern, file_type=file_type):
                    self.reject("selinux.home_type_refused", se.validate_file_context, pattern, file_type)
                    self.reject("selinux.home_type_refused", se.build_set_file_context, pattern, file_type,
                                CONTEXT_BINARIES)
            # A rule already there can still be removed, whatever its type was.
            with self.subTest(pattern=pattern):
                self.assertEqual(se.validate_remove_file_context(pattern), pattern)
        for pattern in self.OPEN_PATTERNS:
            for file_type in se.FILE_CONTEXT_TYPES:
                with self.subTest(pattern=pattern, file_type=file_type):
                    self.assertEqual(se.validate_file_context(pattern, file_type), (pattern, file_type))

    def test_a_plus_is_a_name_for_restorecon_but_not_for_a_pattern(self):
        # `restorecon` takes the path literally, so `+` is a character of a name there; in the
        # pattern it would be a repetition of `semanage` and would label other folders.
        for path in ("/srv/c++", "/srv/my+dir", "/srv/+x", "/srv/a@b+c", "/home/u/a+"):
            with self.subTest(path=path):
                self.assertEqual(se.validate_path(path), path)
                self.assertEqual(se.validate_relabel(path, True), (path, True))
                self.assertEqual(se.build_restorecon(path, True, CONTEXT_BINARIES),
                                 [PKEXEC, RESTORECON, "-R", path])
                self.reject("selinux.path_invalid", se.validate_file_pattern, path)
                self.reject("selinux.path_invalid", se.validate_remove_file_context, path + "(/.*)?")
                self.reject("selinux.path_invalid", se.pattern_base, path)
                self.reject("selinux.path_invalid", se.fcontext_regex, path)
                self.reject("selinux.path_invalid", se.build_set_file_context, path, HTTPD, CONTEXT_BINARIES)
                self.reject("selinux.path_invalid", se.build_remove_file_context, path, CONTEXT_BINARIES)

    def test_semanage_receives_the_pattern_with_its_dots_escaped(self):
        # A bare `.` of the expression of file_contexts matches any character, `/` included:
        # `/srv/a.b` would label `/srv/axb` and `/srv/a/b` too. The interface keeps the literal path;
        # only the `argv` of `semanage` has `\.`, and the suffix is written as it is.
        for pattern, regex in (("/srv/web", "/srv/web"), ("/srv/web(/.*)?", "/srv/web(/.*)?"),
                               ("/srv/a.b", "/srv/a\\.b"), ("/srv/a.b(/.*)?", "/srv/a\\.b(/.*)?"),
                               ("/srv/.hidden", "/srv/\\.hidden"), ("/srv/u/.config(/.*)?", "/srv/u/\\.config(/.*)?"),
                               ("/var/www/site.example.com", "/var/www/site\\.example\\.com"),
                               ("/srv/a..b/c.d(/.*)?", "/srv/a\\.\\.b/c\\.d(/.*)?")):
            with self.subTest(pattern=pattern):
                self.assertEqual(se.fcontext_regex(pattern), regex)
                self.assertEqual(se.build_set_file_context(pattern, HTTPD, CONTEXT_BINARIES),
                                 [PKEXEC, SEMANAGE, "fcontext", "-a", "-t", HTTPD, regex])
                self.assertEqual(se.build_remove_file_context(pattern, CONTEXT_BINARIES),
                                 [PKEXEC, SEMANAGE, "fcontext", "-d", regex])
                # The pattern itself, its base and the path `restorecon` gets stay literal.
                self.assertEqual(se.validate_file_pattern(pattern), pattern)
                self.assertEqual(se.pattern_base(pattern), pattern.removesuffix("(/.*)?"))
                self.assertEqual(se.build_restorecon(se.pattern_base(pattern), True, CONTEXT_BINARIES),
                                 [PKEXEC, RESTORECON, "-R", pattern.removesuffix("(/.*)?")])
        for pattern in ("/srv/web\\.x", "/srv/a\\.b", "/srv/..", "/srv/a/./b", "/srv/web(/.*)?(/.*)?", None, 5):
            with self.subTest(pattern=pattern):
                self.reject("selinux.path_invalid", se.fcontext_regex, pattern)

    def test_a_path_for_restorecon_never_has_the_suffix(self):
        for path in ("/srv/web(/.*)?", "/srv", "/srv/", "/srv/web/", "/srv/web/..", "/srv/we*b", "", None, 5,
                     "/srv/.+", "/srv/a.+", "/srv/..+"):
            with self.subTest(path=path):
                self.reject("selinux.path_invalid", se.validate_path, path)
        self.assertEqual(se.validate_relabel("/srv/web", True), ("/srv/web", True))
        self.assertEqual(se.validate_relabel("/srv/web", False), ("/srv/web", False))
        for recursive in (1, 0, "True", None, "-R", "-v", [True]):
            with self.subTest(recursive=recursive):
                self.reject("selinux.action_invalid", se.validate_relabel, "/srv/web", recursive)
        self.reject("selinux.path_invalid", se.validate_relabel, "/srv/web(/.*)?", True)
        # There is no verbose flag any more: a third argument is not accepted.
        with self.assertRaises(TypeError):
            se.validate_relabel("/srv/web", True, False)
        with self.assertRaises(TypeError):
            se.build_restorecon("/srv/web", True, False, CONTEXT_BINARIES)

    def test_the_file_type_is_literally_in_the_closed_list(self):
        self.assertEqual(se.FILE_CONTEXT_TYPES, (
            "httpd_sys_content_t", "httpd_sys_rw_content_t", "httpd_cache_t", "samba_share_t", "public_content_t",
            "public_content_rw_t", "user_home_t", "container_file_t", "virt_image_t"))
        for file_type in se.FILE_CONTEXT_TYPES:
            self.assertEqual(se.validate_file_type(file_type), file_type)
            self.assertEqual(se.validate_file_context(PATTERN, file_type), (PATTERN, file_type))
        for file_type in ("", "httpd_t", "HTTPD_SYS_CONTENT_T", "httpd_sys_content_t ", " httpd_sys_content_t",
                          "httpd_sys_content_t\n", "bin_t", "etc_t", "shadow_t", "user_home_dir_t", "unlabeled_t",
                          "httpd_sys_content_t:s0", "system_u:object_r:httpd_sys_content_t:s0", "any_t", "_t",
                          "-t", "httpd_sys_content", "ssh_port_t", None, 5, b"user_home_t", ["user_home_t"]):
            with self.subTest(file_type=file_type):
                self.reject("selinux.type_invalid", se.validate_file_type, file_type)
                self.reject("selinux.type_invalid", se.validate_file_context, PATTERN, file_type)

    def test_the_path_is_judged_before_the_type(self):
        self.reject("selinux.path_invalid", se.validate_file_context, "/etc", "not_a_type")
        self.reject("selinux.path_invalid", se.build_set_file_context, "/etc", "not_a_type", {})
        self.reject("selinux.type_invalid", se.build_set_file_context, PATTERN, "not_a_type", {})

    def test_ports_and_protocols_are_exact(self):
        for protocol, port in (("tcp", "1"), ("tcp", "80"), ("udp", "8080"), ("tcp", "65535"), ("udp", "1-65535"),
                               ("tcp", "8000-8010"), ("tcp", "10-11"), ("udp", "65534-65535")):
            with self.subTest(protocol=protocol, port=port):
                self.assertEqual(se.validate_remove_port(protocol, port), (protocol, port))
                self.assertEqual(se.validate_port(protocol, port, "http_port_t"), (protocol, port, "http_port_t"))
        for port in ("", "0", "65536", "99999", "100000", "01", "001", "-1", "+80", "80 ", " 80", "80\n", "8e1",
                     "0x50", "８０", "1-1", "10-9", "1-", "-80", "1--2", "1-2-3", "0-5", "5-65536", "01-5", "5-06",
                     "1,2", "80:90", "80;81", "80.0", "1_0", "-", "--", "tcp", None, 80, True, b"80", ["80"], 8000.0,
                     # The literal negative cases of 2.4.1: a leading zero and a range that goes backwards.
                     "08080", "9000-8000"):
            with self.subTest(port=port):
                self.reject("selinux.port_invalid", se.validate_port_spec, port)
                self.reject("selinux.port_invalid", se.validate_remove_port, "tcp", port)
                self.reject("selinux.port_invalid", se.validate_port, "tcp", port, "http_port_t")
        for protocol in ("TCP", "Tcp", "UDP", "tcp ", " tcp", "tcp\n", "sctp", "dccp", "", "tcp,udp", "t", "-p",
                         None, 6, b"tcp", ["tcp"]):
            with self.subTest(protocol=protocol):
                self.reject("selinux.port_invalid", se.validate_protocol, protocol)
                self.reject("selinux.port_invalid", se.validate_remove_port, protocol, "80")

    def test_the_port_type_is_literally_in_the_closed_list(self):
        self.assertEqual(se.PORT_TYPES, ("ssh_port_t", "http_port_t", "dns_port_t", "smtp_port_t", "vnc_port_t",
                                         "syncthing_port_t"))
        for port_type in se.PORT_TYPES:
            self.assertEqual(se.validate_port_type(port_type), port_type)
        for port_type in ("", "http_t", "HTTP_PORT_T", "http_port_t ", "http_port_t\n", "http_cache_port_t",
                          "reserved_port_t", "unreserved_port_t", "port_t", "user_home_t", "-t", None, 5,
                          b"http_port_t"):
            with self.subTest(port_type=port_type):
                self.reject("selinux.type_invalid", se.validate_port_type, port_type)
                self.reject("selinux.type_invalid", se.validate_port, "tcp", "80", port_type)
        # The protocol and the port are judged before the type.
        self.reject("selinux.port_invalid", se.validate_port, "sctp", "80", "nope")
        self.reject("selinux.port_invalid", se.validate_port, "tcp", "0", "nope")

    def test_builders_make_exactly_these_argv(self):
        self.assertEqual(se.build_set_file_context(PATTERN, HTTPD, CONTEXT_BINARIES),
                         [PKEXEC, SEMANAGE, "fcontext", "-a", "-t", HTTPD, PATTERN])
        self.assertEqual(se.build_remove_file_context(PATTERN, CONTEXT_BINARIES),
                         [PKEXEC, SEMANAGE, "fcontext", "-d", PATTERN])
        self.assertEqual(se.build_restorecon(BASE, True, CONTEXT_BINARIES), [PKEXEC, RESTORECON, "-R", BASE])
        self.assertEqual(se.build_restorecon(BASE, False, CONTEXT_BINARIES), [PKEXEC, RESTORECON, BASE])
        self.assertEqual(se.build_list_local_ports(CONTEXT_BINARIES), [PKEXEC, SEMANAGE, "port", "-l", "-C"])
        self.assertEqual(se.build_set_port("tcp", "8080", "http_port_t", CONTEXT_BINARIES),
                         [PKEXEC, SEMANAGE, "port", "-a", "-t", "http_port_t", "-p", "tcp", "8080"])
        self.assertEqual(se.build_set_port("udp", "5900-5910", "vnc_port_t", CONTEXT_BINARIES),
                         [PKEXEC, SEMANAGE, "port", "-a", "-t", "vnc_port_t", "-p", "udp", "5900-5910"])
        self.assertEqual(se.build_remove_port("tcp", "8080", CONTEXT_BINARIES),
                         [PKEXEC, SEMANAGE, "port", "-d", "-p", "tcp", "8080"])
        usr_bin = {"pkexec": PKEXEC, "semanage": "/usr/bin/semanage", "restorecon": "/usr/bin/restorecon"}
        self.assertEqual(se.build_remove_file_context(PATTERN, usr_bin), [PKEXEC, "/usr/bin/semanage", "fcontext",
                                                                          "-d", PATTERN])
        self.assertEqual(se.build_restorecon(BASE, False, usr_bin), [PKEXEC, "/usr/bin/restorecon", BASE])
        self.assertEqual(se.build_list_local_ports(usr_bin), [PKEXEC, "/usr/bin/semanage", "port", "-l", "-C"])
        for argv in (se.build_restorecon(BASE, True, CONTEXT_BINARIES), se.build_restorecon(BASE, False, CONTEXT_BINARIES)):
            self.assertNotIn("-v", argv)
        for argv in (se.build_set_file_context(PATTERN, HTTPD, CONTEXT_BINARIES),
                     se.build_set_port("tcp", "80", "http_port_t", CONTEXT_BINARIES)):
            for flag in ("-D", "-m", "-f", "-l", "--extract", "-N", "-S"):
                self.assertNotIn(flag, argv)

    def test_builders_validate_before_they_look_at_the_programs(self):
        self.reject("selinux.path_invalid", se.build_remove_file_context, "/etc/x", {})
        self.reject("selinux.path_invalid", se.build_restorecon, "/srv", True, None)
        self.reject("selinux.action_invalid", se.build_restorecon, BASE, 1, {})
        self.reject("selinux.port_invalid", se.build_set_port, "tcp", "0", "http_port_t", {})
        self.reject("selinux.type_invalid", se.build_set_port, "tcp", "80", "nope", {})
        self.reject("selinux.port_invalid", se.build_remove_port, "TCP", "80", {})

    def test_missing_relative_or_unofficial_programs_are_refused(self):
        for binaries in (None, {}, {"pkexec": PKEXEC}, {"semanage": SEMANAGE, "restorecon": RESTORECON},
                         {**CONTEXT_BINARIES, "pkexec": ""}, {**CONTEXT_BINARIES, "semanage": ""},
                         {**CONTEXT_BINARIES, "semanage": "semanage"}, {**CONTEXT_BINARIES, "semanage": "/tmp/semanage"},  # noqa: S108 - rejected path
                         {**CONTEXT_BINARIES, "semanage": "/usr/local/bin/semanage"},
                         {**CONTEXT_BINARIES, "semanage": "/usr/sbin/../sbin/semanage"},
                         {**CONTEXT_BINARIES, "semanage": "/usr/sbin/semanage "},
                         {**CONTEXT_BINARIES, "semanage": RESTORECON}, {**CONTEXT_BINARIES, "semanage": None},
                         {**CONTEXT_BINARIES, "pkexec": "/usr/sbin/pkexec"}, {**CONTEXT_BINARIES, "pkexec": 7}):
            with self.subTest(binaries=binaries):
                for builder, args in ((se.build_set_file_context, (PATTERN, HTTPD)),
                                      (se.build_remove_file_context, (PATTERN,)),
                                      (se.build_set_port, ("tcp", "80", "http_port_t")),
                                      (se.build_remove_port, ("tcp", "80")),
                                      (lambda *given: se.build_list_local_ports(given[-1]), (None,))):
                    if binaries and binaries.get("semanage") == SEMANAGE and binaries.get("pkexec") == PKEXEC:
                        continue
                    self.reject("selinux.privilege_unavailable", builder, *args, binaries)
        for binaries in ({**CONTEXT_BINARIES, "restorecon": ""}, {**CONTEXT_BINARIES, "restorecon": "/tmp/restorecon"},  # noqa: S108 - rejected path
                         {**CONTEXT_BINARIES, "restorecon": SEMANAGE}, {**CONTEXT_BINARIES, "restorecon": "restorecon"},
                         {**CONTEXT_BINARIES, "pkexec": ""}, {}, None):
            with self.subTest(restorecon=binaries):
                self.reject("selinux.privilege_unavailable", se.build_restorecon, BASE, True, binaries)

    def test_the_previews_are_shlex_join_of_the_same_argv(self):
        for argv in (se.build_set_file_context(PATTERN, HTTPD, CONTEXT_BINARIES),
                     se.build_remove_file_context(PATTERN, CONTEXT_BINARIES),
                     se.build_restorecon(BASE, True, CONTEXT_BINARIES),
                     se.build_list_local_ports(CONTEXT_BINARIES),
                     se.build_set_port("tcp", "8000-8010", "http_port_t", CONTEXT_BINARIES),
                     se.build_remove_port("udp", "53", CONTEXT_BINARIES)):
            before = list(argv)
            with self.subTest(argv=argv):
                self.assertEqual(se.preview_command(argv), shlex.join(argv))
                self.assertEqual(shlex.split(se.preview_command(argv)), argv)
                self.assertEqual(argv, before)
        # Quoting is display only: the pattern keeps its parentheses in the argv itself.
        self.assertIn("'/srv/web(/.*)?'", se.preview_command(se.build_remove_file_context(PATTERN, CONTEXT_BINARIES)))

    def test_the_rules_handed_back_decode_to_exactly_the_tuples_they_hold(self):
        text = json.dumps([{"type": kind, "protocol": protocol, "port": port} for kind, protocol, port in LOCAL_PORTS])
        self.assertEqual(se.decode_local_ports(text), LOCAL_PORTS)
        self.assertEqual(se.decode_local_ports("[]"), [])
        # The order of the keys does not matter; the set of keys does.
        self.assertEqual(se.decode_local_ports('[{"port":"80","protocol":"tcp","type":"http_port_t"}]'),
                         [("http_port_t", "tcp", "80")])

    def test_rules_that_are_not_exactly_a_list_of_type_protocol_port_are_refused(self):
        one = '{"type":"http_port_t","protocol":"tcp","port":"80"}'
        for bad in (None, 5, [], {}, b"[]", "", " ", "x", "[", "{}", "null", "[null]", "[1]", "[[]]", '"[]"',
                    "[" + one + ",]", "[" + one + "] x", "NaN", "[" + one.replace('"80"', "80") + "]",
                    "[" + one.replace('"type":"http_port_t",', "") + "]",
                    "[" + one.replace("}", ',"extra":"x"}') + "]",
                    "[" + one.replace("http_port_t", "bad type") + "]", "[" + one.replace("http_port_t", "") + "]",
                    "[" + one.replace('"tcp"', '"sctp"') + "]", "[" + one.replace('"tcp"', '"TCP"') + "]",
                    "[" + one.replace('"80"', '"0"') + "]", "[" + one.replace('"80"', '"08080"') + "]",
                    "[" + one.replace('"80"', '"9000-8000"') + "]", "[" + one.replace('"80"', '"65536"') + "]",
                    "[" + ",".join([one] * (se.MAX_LOCAL_PORTS + 1)) + "]",
                    "[" + " " * se.LOCAL_PORTS_ARGUMENT_LIMIT + "]", "[" * 100000):
            with self.subTest(bad=str(bad)[:40]):
                self.reject("selinux.action_invalid", se.decode_local_ports, bad)
        # The largest list still fits in the limit of one argument (so it fits in an argv).
        biggest = "[" + ",".join([one] * se.MAX_LOCAL_PORTS) + "]"
        self.assertLessEqual(len(biggest), se.LOCAL_PORTS_ARGUMENT_LIMIT)
        self.assertEqual(len(se.decode_local_ports(biggest)), se.MAX_LOCAL_PORTS)


class FileRuleLengthTests(unittest.TestCase):
    """Outside `PureContextTests`: the catalogs are read from disk."""

    def test_a_rule_is_only_created_when_its_escaped_expression_can_be_read_back(self):
        stem = "/srv/a" + ".b" * 100 + "/"
        self.assertEqual(len(se.fcontext_regex(stem + "x" * 205)), 512)
        se.validate_file_context(stem + "x" * 205, HTTPD)
        with self.assertRaisesRegex(se.SelinuxError, r"^selinux\.path_too_long$"):
            se.validate_file_context(stem + "x" * 206, HTTPD)
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text())
            self.assertIn("512", catalog["selinux.path_too_long"])
            self.assertIn("512", catalog["selinux.alert.reason_path_too_long"])


class AccountHomeTests(unittest.TestCase):
    """A rule over the home of any real account, nested or not, or over something hidden in it."""

    @staticmethod
    def judge(accounts, pattern, file_type):
        """What the plan of an action does with a rule: the pure validator, then the accounts."""
        se.validate_file_context(pattern, file_type)
        se.refuse_account_homes(pattern, accounts)

    def refused(self, accounts, pattern, key="selinux.home_type_refused"):
        for file_type in se.FILE_CONTEXT_TYPES:
            with self.subTest(pattern=pattern, file_type=file_type), self.assertRaises(se.SelinuxError) as raised:
                self.judge(accounts, pattern, file_type)
            self.assertEqual(str(raised.exception), key)

    def accepted(self, accounts, pattern):
        for file_type in se.FILE_CONTEXT_TYPES:
            with self.subTest(pattern=pattern, file_type=file_type):
                self.judge(accounts, pattern, file_type)

    def test_the_nested_home_of_a_listed_account_is_refused_with_any_type(self):
        accounts = FakeAccounts(listed=["/home/dominio/ana"])
        for pattern in ("/home/dominio/ana", "/home/dominio/ana(/.*)?", "/home/dominio/ana/.ssh(/.*)?",
                        "/home/dominio/ana/docs/.git"):
            self.refused(accounts, pattern)
        # A visible folder inside it, and a folder that is not a home, stay open.
        for pattern in ("/home/dominio/ana/web", "/home/dominio/ana/web(/.*)?", "/home/dominio/equipo",
                        "/home/dominio/equipo(/.*)?", "/home/dominio/anita", "/home/dominio/an"):
            self.accepted(accounts, pattern)

    def test_the_home_of_a_real_account_outside_home_is_refused_too(self):
        accounts = FakeAccounts(listed=["/srv/ana", "/media/usuarios/luis", "/srv/grupo/bea"])
        for pattern in ("/srv/ana", "/srv/ana(/.*)?", "/srv/ana/.ssh", "/srv/ana/.config/app(/.*)?",
                        "/media/usuarios/luis", "/media/usuarios/luis(/.*)?", "/srv/grupo/bea(/.*)?"):
            self.refused(accounts, pattern)
        for pattern in ("/srv/ana/web", "/srv/ana/web(/.*)?", "/srv/anaa", "/srv/an", "/media/usuarios/otro",
                        "/media/usuarios/luis/fotos(/.*)?", "/srv/web", "/srv/web(/.*)?"):
            self.accepted(accounts, pattern)

    def test_a_folder_with_the_suffix_that_holds_a_home_is_refused_without_it_stays_open(self):
        accounts = FakeAccounts(listed=["/srv/grupo/bea", "/home/dominio/ana"])
        self.refused(accounts, "/srv/grupo(/.*)?")
        self.accepted(accounts, "/srv/grupo")
        self.accepted(accounts, "/srv/grupo/compartida(/.*)?")
        self.accepted(accounts, "/srv/grupo2(/.*)?")

    def test_an_account_the_database_does_not_list_is_found_by_the_name_its_folder_suggests(self):
        for names in ({"ana": "/home/dominio/ana"}, {"ana@dominio": "/home/dominio/ana"},
                      {"dominio\\ana": "/home/dominio/ana"}):
            accounts = FakeAccounts(names=names)
            for pattern in ("/home/dominio/ana", "/home/dominio/ana(/.*)?"):
                self.refused(accounts, pattern)
            self.accepted(accounts, "/home/dominio/ana/web")
        # The same name with another home is another account: this folder is not its home.
        self.accepted(FakeAccounts(names={"ana": "/home/otro/ana"}), "/home/dominio/ana")
        # And so is a name outside /home.
        self.refused(FakeAccounts(names={"bea": "/srv/grupo/bea"}), "/srv/grupo/bea")
        self.accepted(FakeAccounts(names={"bea": "/srv/grupo/bea"}), "/srv/grupo/otra")

    def test_an_account_the_database_does_not_list_is_found_by_the_owner_of_its_folder(self):
        accounts = FakeAccounts(owners={"/home/dominio/ana": "/home/dominio/ana", "/srv/web": "/home/luis"})
        self.refused(accounts, "/home/dominio/ana(/.*)?")
        self.refused(accounts, "/home/dominio/ana")
        # The owner of /srv/web has its home elsewhere: the folder is not a home.
        self.accepted(accounts, "/srv/web")

    def test_the_accounts_are_read_only_when_the_rule_is_judged_and_never_for_the_path_alone(self):
        accounts = FakeAccounts()
        with patch.object(se, "_ACCOUNTS", accounts):
            for call in (lambda: se.validate_file_pattern("/srv/web(/.*)?"),
                         lambda: se.validate_remove_file_context("/home/dominio/ana"),
                         lambda: se.validate_file_context("/home/dominio/ana(/.*)?", "user_home_t"),
                         lambda: se.build_set_file_context("/home/dominio/ana", "user_home_t", CONTEXT_BINARIES),
                         lambda: se.pattern_base("/srv/web(/.*)?"),
                         lambda: se.fcontext_regex("/srv/a.b")):
                call()
            self.assertEqual(accounts.asked, [])
            with self.assertRaises(se.SelinuxError):
                se.validate_file_context("/home/ana", "user_home_t")
            with self.assertRaises(se.SelinuxError):
                se.validate_file_context("/home/ana/.ssh", "user_home_t")
            self.assertEqual(accounts.asked, [])
            # Judged as an action, the accounts are asked: the listed ones, and each folder of the path.
            se.refuse_account_homes("/srv/web")
            self.assertEqual(accounts.asked, ["homes", ("named", "web"), ("named", "web@srv"),
                                              ("named", "srv\\web"), ("owner", "/srv/web")])

    def test_the_removal_of_a_rule_is_never_limited_by_the_accounts(self):
        accounts = FakeAccounts(listed=["/home/dominio/ana"])
        with patch.object(se, "_ACCOUNTS", accounts):
            self.assertEqual(se.validate_remove_file_context("/home/dominio/ana(/.*)?"),
                             "/home/dominio/ana(/.*)?")
            argv = se.build_remove_file_context("/home/dominio/ana(/.*)?", CONTEXT_BINARIES)
        self.assertEqual(argv, [PKEXEC, SEMANAGE, "fcontext", "-d", "/home/dominio/ana(/.*)?"])
        self.assertEqual(accounts.asked, [])

    def test_a_folder_with_the_suffix_is_refused_when_a_home_is_found_below_it_even_if_unlisted(self):
        # SSSD does not enumerate: the walk of the folders below the base finds the home by its owner.
        accounts = FakeAccounts(below={"/srv/grupo": ["/srv/grupo/ana"], "/home/a/b": ["/home/a/b/ana"]})
        self.refused(accounts, "/srv/grupo(/.*)?")
        self.refused(accounts, "/home/a/b(/.*)?")
        # Without the suffix nothing below is walked, and a base with no home below stays open.
        self.accepted(accounts, "/srv/grupo")
        self.accepted(accounts, "/srv/otro(/.*)?")

    def test_the_walk_is_only_made_with_the_suffix_and_on_the_base_of_the_rule(self):
        accounts = FakeAccounts()
        se.refuse_account_homes("/srv/web", accounts)
        self.assertNotIn(("below", "/srv/web"), accounts.asked)
        se.refuse_account_homes("/srv/web(/.*)?", accounts)
        self.assertEqual(accounts.asked.count(("below", "/srv/web")), 1)

    def test_a_walk_that_cannot_finish_refuses_the_rule(self):
        accounts = FakeAccounts(below={"/srv/web": se.HomeScanRefused()})
        # The refusal says that the folders could not be checked, not that the path is a home.
        self.refused(accounts, "/srv/web(/.*)?", "selinux.home_scan_refused")
        # Without the suffix the walk is not needed, so its failure does not matter.
        self.accepted(accounts, "/srv/web")
        # A home found by the path or by the accounts keeps its own reason, walk or no walk.
        broken = FakeAccounts(listed=["/srv/git"], below={"/srv/git": se.HomeScanRefused()})
        self.refused(broken, "/srv/git(/.*)?")

    def test_the_pattern_of_a_removal_is_never_judged_by_the_walk(self):
        accounts = FakeAccounts(below={"/srv/web": se.HomeScanRefused()})
        with patch.object(se, "_ACCOUNTS", accounts):
            self.assertEqual(se.validate_remove_file_context("/srv/web(/.*)?"), "/srv/web(/.*)?")
        self.assertEqual(accounts.asked, [])

    def test_the_links_of_the_path_and_of_the_homes_are_resolved_when_the_rule_is_judged(self):
        # /home is a link to /var/home: the database says /var/home/dominio/ana, the rule says /home/...
        accounts = FakeAccounts(listed=["/var/home/dominio/ana"], links={"/home": "/var/home"})
        for pattern in ("/home/dominio/ana", "/home/dominio/ana(/.*)?", "/home/dominio/ana/.cache"):
            self.refused(accounts, pattern)
        self.accepted(accounts, "/home/dominio/ana/web")
        self.accepted(accounts, "/home/dominio/equipo(/.*)?")
        # The database keeps the name with the link and the rule too: still the same home.
        accounts = FakeAccounts(listed=["/home/dominio/ana"], links={"/home": "/var/home"})
        self.refused(accounts, "/home/dominio/ana")
        self.refused(accounts, "/home/dominio/ana(/.*)?")
        # A folder that is a link to a home outside /home.
        accounts = FakeAccounts(listed=["/mnt/datos/bea"], links={"/srv": "/mnt/datos"})
        self.refused(accounts, "/srv/bea(/.*)?")
        self.refused(accounts, "/srv/bea/.ssh")
        self.accepted(accounts, "/srv/bea/web")
        self.accepted(accounts, "/srv/otra(/.*)?")

    def test_a_link_to_a_home_is_refused_even_when_the_account_is_not_known(self):
        accounts = FakeAccounts(links={"/srv/enlace": "/home/ana"})
        self.refused(accounts, "/srv/enlace")
        self.refused(accounts, "/srv/enlace(/.*)?")
        self.refused(accounts, "/srv/enlace/.config")
        self.accepted(accounts, "/srv/enlace/web")

    def test_the_resolved_path_is_not_asked_for_when_there_is_no_link(self):
        accounts = FakeAccounts()
        se.refuse_account_homes("/srv/web", accounts)
        self.assertEqual(accounts.asked, ["homes", ("named", "web"), ("named", "web@srv"),
                                          ("named", "srv\\web"), ("owner", "/srv/web")])

    def test_the_snapshot_asks_each_question_once_and_keeps_a_refusal(self):
        accounts = FakeAccounts(listed=["/srv/grupo/bea"], below={"/srv/roto": se.HomeScanRefused()})
        snapshot = se.AccountsSnapshot(accounts)
        for pattern in ("/srv/web(/.*)?", "/srv/web(/.*)?", "/srv/web", "/srv/roto(/.*)?", "/srv/roto(/.*)?"):
            try:
                se.refuse_account_homes(pattern, snapshot)
            except se.SelinuxError:
                self.assertTrue(pattern.startswith("/srv/roto"))
        self.assertEqual(accounts.asked.count("homes"), 1)
        self.assertEqual(accounts.asked.count(("below", "/srv/web")), 1)
        self.assertEqual(accounts.asked.count(("below", "/srv/roto")), 1)
        self.assertEqual(accounts.asked.count(("owner", "/srv/web")), 1)

    def test_the_default_snapshot_wraps_the_accounts_of_the_machine_and_asks_nothing_at_creation(self):
        accounts = FakeAccounts()
        with patch.object(se, "_ACCOUNTS", accounts):
            snapshot = se.AccountsSnapshot()
            self.assertEqual(accounts.asked, [])
            snapshot.homes()
            snapshot.homes()
        self.assertEqual(accounts.asked, ["homes"])

    def test_the_home_of_a_service_account_is_protected_like_a_persons_whatever_its_id(self):
        # An account below the first uid of the people (a service such as git, with /srv/git and its
        # own .ssh) counts as much as any other: only the reserved ids at the top have no home.
        def entry(uid, home):
            return types.SimpleNamespace(pw_uid=uid, pw_dir=home)

        entries = {"root": entry(0, "/root"), "git": entry(499, "/srv/git"), "ftp": entry(14, "/var/ftp"),
                   "ana": entry(1000, "/home/ana"), "nobody": entry(65534, "/srv/nadie")}
        by_uid = {item.pw_uid: item for item in entries.values()}
        fake = types.SimpleNamespace(getpwall=lambda: list(entries.values()), getpwnam=lambda name: entries[name],
                                     getpwuid=lambda uid: by_uid[uid])
        accounts = se.SystemAccounts()
        with patch.object(se, "pwd", fake):
            self.assertEqual(accounts.homes(), [("root",), ("srv", "git"), ("var", "ftp"), ("home", "ana")])
            self.assertEqual(accounts.named("git"), ("srv", "git"))
            self.assertIsNone(accounts.named("nobody"))
            with patch.object(se.os, "lstat", return_value=types.SimpleNamespace(st_uid=499)):
                self.assertEqual(accounts.owner("/srv/git"), ("srv", "git"))
        # Through the rule: the whole home of the service and what it hides are refused with any type,
        # also when it is outside /home (the path alone cannot say it), and a visible folder is not.
        listed = FakeAccounts(listed=["/srv/git"])
        self.refused(listed, "/srv/git")
        self.refused(listed, "/srv/git(/.*)?")
        self.refused(listed, "/srv/git/.ssh(/.*)?")
        # A root itself is never a valid base (the path is refused before any account is asked), so a
        # folder below it that holds the home of a service is what the suffix reaches.
        self.refused(listed, "/srv(/.*)?", "selinux.path_invalid")
        self.refused(FakeAccounts(listed=["/srv/datos/git"]), "/srv/datos(/.*)?")
        self.accepted(listed, "/srv/git/repos(/.*)?")
        self.accepted(listed, "/srv/otro(/.*)?")
        # The same through the accounts the database does not list: by the name and by the owner.
        self.refused(FakeAccounts(names={"git": "/srv/git"}), "/srv/git/.ssh")
        self.refused(FakeAccounts(owners={"/srv/git": "/srv/git"}), "/srv/git/.ssh")

    def test_the_accounts_are_not_judged_by_any_file_but_their_database(self):
        # Nothing is read to know what an account is (no login.defs, no threshold): a read of any file
        # during the questions fails the test, and the answers cannot change halfway through.
        def entry(uid, home):
            return types.SimpleNamespace(pw_uid=uid, pw_dir=home)

        entries = [entry(499, "/srv/git"), entry(1000, "/home/ana")]
        by_uid = {item.pw_uid: item for item in entries}
        fake = types.SimpleNamespace(getpwall=lambda: entries, getpwnam=lambda name: entries[0],
                                     getpwuid=lambda uid: by_uid[uid])
        accounts = se.SystemAccounts()
        self.assertFalse(hasattr(se, "_first_real_uid") or hasattr(se, "LOGIN_DEFS"))

        def forbidden(*args, **kwargs):
            raise AssertionError(f"a file was read: {args}")

        with tempfile.TemporaryDirectory() as directory:
            base = os.path.realpath(directory)
            os.makedirs(os.path.join(base, "grupo", "ana"))
            with patch.object(se, "pwd", fake), patch("builtins.open", forbidden), patch("io.open", forbidden):
                self.assertEqual(len(accounts.homes()), 2)
                self.assertEqual(accounts.named("git"), ("srv", "git"))
                with patch.object(se.os, "lstat", return_value=types.SimpleNamespace(st_uid=1000)):
                    self.assertEqual(accounts.owner("/home/ana"), ("home", "ana"))
                accounts.homes_below(base)

    def test_the_system_accounts_resolve_links_and_walk_the_folders_below_a_base(self):
        class Entry:
            def __init__(self, uid, home):
                self.pw_uid, self.pw_dir = uid, home

        with tempfile.TemporaryDirectory() as directory:
            base = os.path.realpath(directory)
            for name in ("grupo/ana/web", "grupo/otro/dominio/luis", "grupo/vacia", "plano"):
                os.makedirs(os.path.join(base, name))
            open(os.path.join(base, "grupo", "fichero"), "w").close()
            os.symlink(os.path.join(base, "grupo", "ana"), os.path.join(base, "grupo", "enlace"))
            homes = {"ana": os.path.join(base, "grupo", "ana"), "luis": os.path.join(base, "grupo", "otro", "dominio", "luis"),
                     "nadie": "/home/nadie"}
            accounts = se.SystemAccounts()
            # Every folder is owned by the user that runs the test: that uid is the account chosen.
            for owner, home in homes.items():
                fake = types.SimpleNamespace(getpwuid=lambda value, home=home: Entry(value, home))
                with self.subTest(owner=owner), patch.object(se, "pwd", fake):
                    found = accounts.homes_below(os.path.join(base, "grupo"))
                    wanted = [] if owner == "nadie" else [tuple(home.strip("/").split("/"))]
                    self.assertEqual(found, wanted)
            # A base that does not exist, or is a file, has nothing below it.
            fake = types.SimpleNamespace(getpwuid=lambda value: Entry(value, homes["ana"]))
            with patch.object(se, "pwd", fake):
                self.assertEqual(accounts.homes_below(os.path.join(base, "no-existe")), [])
                self.assertEqual(accounts.homes_below(os.path.join(base, "grupo", "fichero")), [])
                # A link to the base is resolved first; below, a link is not entered.
                os.symlink(os.path.join(base, "grupo"), os.path.join(base, "plano", "lazo"))
                self.assertEqual(accounts.homes_below(os.path.join(base, "plano", "lazo")),
                                 [tuple(homes["ana"].strip("/").split("/"))])
                self.assertEqual(accounts.homes_below(os.path.join(base, "plano")), [])
            self.assertEqual(accounts.resolve(os.path.join(base, "plano", "lazo", "ana")),
                             tuple(homes["ana"].strip("/").split("/")))
            self.assertEqual(accounts.resolve(os.path.join(base, "nada", "aun")),
                             tuple(os.path.join(base, "nada", "aun").strip("/").split("/")))
            self.assertIsNone(accounts.resolve("/"))

    def test_a_base_inside_a_home_the_database_does_not_list_is_found_by_its_hidden_folders(self):
        class Entry:
            def __init__(self, uid, home):
                self.pw_uid, self.pw_dir = uid, home

        with tempfile.TemporaryDirectory() as directory:
            root = os.path.realpath(directory)
            home = os.path.join(root, "chroot")
            os.makedirs(os.path.join(home, ".ssh"))
            os.makedirs(os.path.join(home, "web", "img"))
            fake = types.SimpleNamespace(getpwuid=lambda value: Entry(value, home))
            with patch.object(se, "pwd", fake):
                accounts = se.SystemAccounts()
                # The base is the home itself: nothing below it is a home, and what is hidden is in it.
                self.assertEqual(accounts.homes_below(home), [tuple(home.strip("/").split("/"))])
                # A visible folder of the home stays open.
                self.assertEqual(accounts.homes_below(os.path.join(home, "web")), [])

    def test_the_walk_fails_closed_when_it_cannot_read_or_the_tree_is_over_the_limits(self):
        with tempfile.TemporaryDirectory() as directory:
            base = os.path.realpath(directory)
            for name in ("a/b/c", "a/d"):
                os.makedirs(os.path.join(base, name))
            accounts = se.SystemAccounts()
            fake = types.SimpleNamespace(getpwuid=lambda value: (_ for _ in ()).throw(KeyError(value)))
            with patch.object(se, "pwd", fake):
                self.assertEqual(accounts.homes_below(base), [])
                with patch.object(se, "MAX_SCAN_ENTRIES", 3), self.assertRaises(se.HomeScanRefused):
                    accounts.homes_below(base)
                with patch.object(se, "MAX_SCAN_ENTRIES", 4):
                    self.assertEqual(accounts.homes_below(base), [])
                with patch.object(se, "MAX_SCAN_DEPTH", 2), self.assertRaises(se.HomeScanRefused):
                    accounts.homes_below(base)
                with patch.object(se, "MAX_SCAN_DEPTH", 3):
                    self.assertEqual(accounts.homes_below(base), [])
                real_scandir = os.scandir

                def unreadable(path):
                    if str(path).endswith(os.path.join("a", "b")):
                        raise PermissionError(13, "denied")
                    return real_scandir(path)

                with patch.object(se.os, "scandir", unreadable), self.assertRaises(se.HomeScanRefused):
                    accounts.homes_below(base)

                def vanishes(path):
                    if str(path).endswith(os.path.join("a", "d")):
                        raise FileNotFoundError(2, "gone")
                    return real_scandir(path)

                with patch.object(se.os, "scandir", vanishes), self.assertRaises(se.HomeScanRefused):
                    accounts.homes_below(base)

    def test_only_the_base_of_the_walk_may_be_missing_what_vanishes_after_it_began_refuses_the_rule(self):
        # A folder of the first level that disappears between being listed and being looked at (its
        # owner is read after the listing) is not "no homes below": the walk could not finish.
        class Listing:
            def __init__(self, entries):
                self.entries = entries

            def __enter__(self):
                return iter(self.entries)

            def __exit__(self, *arguments):
                return False

        class Gone:
            name = "gone"

            def __init__(self, base, vanishes):
                self.path, self.vanishes = os.path.join(base, "gone"), vanishes

            def is_dir(self, follow_symlinks=True):
                if self.vanishes == "is_dir":
                    raise FileNotFoundError(2, "gone")
                return True

            def stat(self, follow_symlinks=True):
                raise FileNotFoundError(2, "gone")

        with tempfile.TemporaryDirectory() as directory:
            base = os.path.realpath(directory)
            os.makedirs(os.path.join(base, "a", "b"))
            accounts = se.SystemAccounts()
            fake = types.SimpleNamespace(getpwuid=lambda value: (_ for _ in ()).throw(KeyError(value)))
            real_scandir = os.scandir
            with patch.object(se, "pwd", fake):
                for vanishes in ("stat", "is_dir"):
                    def listed(path, vanishes=vanishes):
                        return Listing([Gone(base, vanishes)]) if str(path) == base else real_scandir(path)

                    with self.subTest(vanishes=vanishes), patch.object(se.os, "scandir", listed), \
                            self.assertRaises(se.HomeScanRefused):
                        accounts.homes_below(base)
                # The base itself missing, or not a folder, still has nothing below it.
                self.assertEqual(accounts.homes_below(os.path.join(base, "no-existe")), [])
                # What disappears on the first level is refused through the rule too: never accepted.
                database = types.SimpleNamespace(
                    getpwall=list, getpwnam=lambda name: (_ for _ in ()).throw(KeyError(name)),
                    getpwuid=lambda value: (_ for _ in ()).throw(KeyError(value)))
                snapshot = se.AccountsSnapshot(accounts)
                # The rule must be a valid one (a base strictly below an allowed root) to reach the
                # walk, so the folder that holds the temporary one is allowed for this check only.
                parent = tuple(os.path.dirname(base).strip("/").split("/"))
                with patch.object(se, "pwd", database), \
                        patch.object(se, "ALLOWED_ROOTS", se.ALLOWED_ROOTS + (parent,)), \
                        patch.object(se, "CRITICAL_FIRST_COMPONENTS", ()), \
                        patch.object(se.os, "scandir", lambda path: Listing([Gone(base, "stat")])
                                     if str(path) == base else real_scandir(path)), \
                        self.assertRaises(se.SelinuxError) as raised:
                    se.refuse_account_homes(base + "(/.*)?", snapshot)
                self.assertEqual(str(raised.exception), "selinux.home_scan_refused")

    def test_the_walk_counts_only_folders_so_a_tree_of_web_files_is_not_refused_for_its_size(self):
        with tempfile.TemporaryDirectory() as directory:
            base = os.path.realpath(directory)
            os.makedirs(os.path.join(base, "html", "modulos", "uno"))
            for number in range(30):
                open(os.path.join(base, "html", f"pagina{number}.html"), "w").close()
                open(os.path.join(base, "html", "modulos", f"codigo{number}.js"), "w").close()
            accounts = se.SystemAccounts()
            fake = types.SimpleNamespace(getpwuid=lambda value: (_ for _ in ()).throw(KeyError(value)))
            with patch.object(se, "pwd", fake):
                # Three folders (html, modulos, uno) and 60 files: only the folders count.
                with patch.object(se, "MAX_SCAN_ENTRIES", 3):
                    self.assertEqual(accounts.homes_below(base), [])
                with patch.object(se, "MAX_SCAN_ENTRIES", 2), self.assertRaises(se.HomeScanRefused):
                    accounts.homes_below(base)
        self.assertEqual(se.MAX_SCAN_ENTRIES, 20000)
        self.assertEqual(se.MAX_SCAN_DEPTH, 16)

    def test_the_trees_owned_by_root_or_a_web_server_are_not_homes_even_with_service_accounts_counted(self):
        # root (/root) and apache (/usr/share/httpd) are accounts with a home like any other, and a
        # web tree that they own is not refused: no folder of it is the home of its owner.
        class Entry:
            def __init__(self, uid, home):
                self.pw_uid, self.pw_dir = uid, home

        with tempfile.TemporaryDirectory() as directory:
            base = os.path.realpath(directory)
            for name in ("www/html/sitio/.git", "www/html/sitio/uploads", "www/html/node_modules/x/y"):
                os.makedirs(os.path.join(base, name))
            accounts = se.SystemAccounts()
            for owner, home in (("root", "/root"), ("apache", "/usr/share/httpd")):
                fake = types.SimpleNamespace(getpwuid=lambda value, home=home: Entry(value, home))
                with self.subTest(owner=owner), patch.object(se, "pwd", fake):
                    self.assertEqual(accounts.homes_below(os.path.join(base, "www")), [])
            # While a folder that is the home of a service, owned by it, is found.
            fake = types.SimpleNamespace(
                getpwuid=lambda value: Entry(value, os.path.join(base, "www", "html", "sitio")))
            with patch.object(se, "pwd", fake):
                self.assertEqual(accounts.homes_below(os.path.join(base, "www")),
                                 [tuple(os.path.join(base, "www", "html", "sitio").strip("/").split("/"))])

    def test_the_walk_stops_at_the_first_home_it_finds(self):
        class Entry:
            def __init__(self, uid, home):
                self.pw_uid, self.pw_dir = uid, home

        class Sorted:
            """The listing of a folder in alphabetical order, to know which folder comes first."""
            def __init__(self, path):
                self.entries = sorted(real_scandir(path), key=lambda entry: entry.name)

            def __enter__(self):
                return iter(self.entries)

            def __exit__(self, *arguments):
                return False

        real_scandir = os.scandir
        with tempfile.TemporaryDirectory() as directory:
            base = os.path.realpath(directory)
            for name in ("a-home", "b/c/d", "e/f"):
                os.makedirs(os.path.join(base, name))
            home = os.path.join(base, "a-home")
            fake = types.SimpleNamespace(getpwuid=lambda value: Entry(value, home))
            opened = []

            def listing(path):
                opened.append(str(path))
                return Sorted(path)

            with patch.object(se, "pwd", fake), patch.object(se.os, "scandir", listing):
                found = se.SystemAccounts().homes_below(base)
            self.assertEqual(found, [tuple(home.strip("/").split("/"))])
            # Only the base was listed: nothing below it was entered once the home was found.
            self.assertEqual(opened, [base])

    def test_the_system_accounts_keep_only_the_ones_with_a_plain_absolute_home_and_a_real_id(self):
        def entry(uid, home):
            return types.SimpleNamespace(pw_uid=uid, pw_dir=home)

        entries = [entry(0, "/root"), entry(999, "/srv/ftp"), entry(1000, "/home/ana"),
                   entry(1001, "//home//dominio/./luis/"), entry(1002, "relative/home"), entry(1003, "/"),
                   entry(1004, "/home/../etc"), entry(1005, ""), entry(1006, None), entry(65534, "/srv/nadie"),
                   entry(4294967294, "/srv/nfs"), entry(60001, "/home/homed")]
        fake = types.SimpleNamespace(
            getpwall=lambda: entries,
            getpwnam=lambda name: {"ana": entries[2], "ftp": entries[1], "ghost": entry(1007, "/home/x")}[name],
            getpwuid=lambda uid: {1000: entries[2], 999: entries[1]}[uid])
        accounts = se.SystemAccounts()
        # Every account counts, a service's and root's too; only the reserved ids (nobody, unassigned)
        # and a home that is not a plain absolute path are left out.
        with patch.object(se, "pwd", fake):
            self.assertEqual(accounts.homes(), [("root",), ("srv", "ftp"), ("home", "ana"),
                                                ("home", "dominio", "luis"), ("home", "homed")])
            self.assertEqual(accounts.named("ana"), ("home", "ana"))
            self.assertEqual(accounts.named("ftp"), ("srv", "ftp"))
            self.assertIsNone(accounts.named("nobody-here"))
            with patch.object(se.os, "lstat", return_value=types.SimpleNamespace(st_uid=1000)):
                self.assertEqual(accounts.owner("/home/ana"), ("home", "ana"))
            with patch.object(se.os, "lstat", return_value=types.SimpleNamespace(st_uid=999)):
                self.assertEqual(accounts.owner("/srv/ftp"), ("srv", "ftp"))
            with patch.object(se.os, "lstat", return_value=types.SimpleNamespace(st_uid=4242)):
                self.assertIsNone(accounts.owner("/srv/x"))
            with patch.object(se.os, "lstat", side_effect=FileNotFoundError):
                self.assertIsNone(accounts.owner("/srv/missing"))
        broken = types.SimpleNamespace(getpwall=lambda: (_ for _ in ()).throw(OSError("nss")))
        with patch.object(se, "pwd", broken):
            self.assertEqual(accounts.homes(), [])



class ContextBackendTests(unittest.TestCase):
    def plan(self, function, *args, run=None, binaries=CONTEXT_BINARIES, **options):
        run = run or ScriptedRun()
        if function in READER_FUNCTIONS:
            options.setdefault("readers", readers())
        return function(*args, binaries=binaries, run=run, **USER, **options), run

    def test_preview_shows_both_commands_and_runs_nothing_privileged(self):
        result, run = self.plan(se.preview_context, PATTERN, HTTPD, BASE)
        first = [PKEXEC, SEMANAGE, "fcontext", "-a", "-t", HTTPD, PATTERN]
        second = [PKEXEC, RESTORECON, "-R", BASE]
        revert = [[PKEXEC, SEMANAGE, "fcontext", "-d", PATTERN], [PKEXEC, RESTORECON, "-R", BASE]]
        self.assertEqual(result, {
            "ok": True, "messageKey": "", "command": shlex.join(first) + "\n" + shlex.join(second),
            "commands": [shlex.join(first), shlex.join(second)],
            "revert": {"action": "remove-context", "pattern": PATTERN},
            "revertCommands": [shlex.join(argv) for argv in revert]})
        self.assertEqual(run.privileged(), [])
        # The only command it runs is getenforce: the rules come from the files of the policy.
        self.assertEqual(run.calls, [[GETENFORCE]])
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_reverting_a_rule_whose_folder_does_not_exist_yet_does_not_relabel(self):
        # As the preview of the removal does: `remove-context` takes the pattern alone and relabels the
        # folder only if it exists, so the preview of the rule must not promise a `restorecon -R` then.
        result, run = self.plan(se.preview_context, PATTERN, HTTPD, readers=readers(missing=(BASE,)))
        self.assertEqual(result["revert"], {"action": "remove-context", "pattern": PATTERN})
        self.assertEqual(result["revertCommands"],
                         [shlex.join([PKEXEC, SEMANAGE, "fcontext", "-d", PATTERN])])
        # The same pattern with the folder there: both steps, and the same typed revert.
        with_folder, _ = self.plan(se.preview_context, PATTERN, HTTPD)
        self.assertEqual(with_folder["revert"], result["revert"])
        self.assertEqual(with_folder["revertCommands"][1], shlex.join([PKEXEC, RESTORECON, "-R", BASE]))
        self.assertEqual(run.privileged(), [])
        # The reversion the interface offers is the one the preview of `remove-context` shows.
        files = {**FILE_RULES, POLICY_FILES + "file_contexts.local":
                 FILE_RULES[POLICY_FILES + "file_contexts.local"] + f"{PATTERN}\tsystem_u:object_r:{HTTPD}:s0\n"}
        removal, _ = self.plan(se.preview_remove_context, PATTERN, readers=readers(missing=(BASE,), files=files))
        self.assertEqual(len(removal["commands"]), 1)

    def test_the_rule_alone_has_one_command(self):
        result, run = self.plan(se.preview_context, PATTERN, HTTPD)
        self.assertEqual(result["commands"], [shlex.join([PKEXEC, SEMANAGE, "fcontext", "-a", "-t", HTTPD, PATTERN])])
        self.assertEqual(result["command"], result["commands"][0])
        result, run = self.plan(se.set_context, PATTERN, HTTPD)
        self.assertEqual((result["ok"], result["messageKey"], result["partial"]), (True, "selinux.context_applied", False))
        self.assertEqual(run.privileged(), [[PKEXEC, SEMANAGE, "fcontext", "-a", "-t", HTTPD, PATTERN]])
        self.assertEqual(run.privileged_options(), [{"timeout": 160}])

    def test_a_pattern_with_dots_keeps_the_literal_path_everywhere_but_in_the_semanage_expression(self):
        pattern, base, regex = "/srv/site.d(/.*)?", "/srv/site.d", "/srv/site\\.d(/.*)?"
        add, relabel = [PKEXEC, SEMANAGE, "fcontext", "-a", "-t", HTTPD, regex], [PKEXEC, RESTORECON, "-R", base]
        remove = [PKEXEC, SEMANAGE, "fcontext", "-d", regex]
        preview, run = self.plan(se.preview_context, pattern, HTTPD, base)
        self.assertEqual(preview["commands"], [shlex.join(add), shlex.join(relabel)])
        # The reversion is asked for with the literal pattern; its commands are the escaped removal and
        # the relabel of the literal folder.
        self.assertEqual(preview["revert"], {"action": "remove-context", "pattern": pattern})
        self.assertEqual(preview["revertCommands"], [shlex.join(remove), shlex.join(relabel)])
        self.assertEqual(run.privileged(), [])
        _, run = self.plan(se.set_context, pattern, HTTPD, base)
        self.assertEqual(run.privileged(), [add, relabel])
        # The rule the machine has is the escaped one: `remove-context` finds it from the literal
        # pattern, and the reversion it offers puts the literal pattern back.
        files = {**FILE_RULES, POLICY_FILES + "file_contexts.local":
                 FILE_RULES[POLICY_FILES + "file_contexts.local"] + f"{regex}\tsystem_u:object_r:{HTTPD}:s0\n"}
        preview, run = self.plan(se.preview_remove_context, pattern, readers=readers(files=files))
        self.assertEqual(preview["commands"], [shlex.join(remove), shlex.join(relabel)])
        self.assertEqual(preview["revert"], {"action": "set-context", "pattern": pattern, "type": HTTPD,
                                             "relabelPath": base})
        self.assertEqual(preview["revertCommands"], [shlex.join(add), shlex.join(relabel)])
        _, run = self.plan(se.remove_context, pattern, readers=readers(files=files))
        self.assertEqual(run.privileged(), [remove, relabel])
        # A rule written with a bare dot (by hand) is another expression: it is not this pattern's.
        bare = {**FILE_RULES, POLICY_FILES + "file_contexts.local":
                FILE_RULES[POLICY_FILES + "file_contexts.local"] + f"{pattern}\tsystem_u:object_r:{HTTPD}:s0\n"}
        run = ScriptedRun()
        with self.assertRaises(se.SelinuxError) as raised:
            self.plan(se.remove_context, pattern, run=run, readers=readers(files=bare))
        self.assertEqual(str(raised.exception), "selinux.preflight.rule_missing")
        self.assertEqual(run.privileged(), [])
        # And the rule of the machine for this very pattern is a conflict when it is added again.
        with self.assertRaises(se.SelinuxError) as raised:
            self.plan(se.set_context, pattern, HTTPD, readers=readers(files=files))
        self.assertEqual(str(raised.exception), "selinux.preflight.conflict")

    def test_a_rule_too_long_to_be_created_is_removed_without_offering_a_reversion(self):
        pattern = "/srv/a" + ".b" * 100 + "/" + "x" * 206
        regex = se.fcontext_regex(pattern)
        files = {**FILE_RULES, POLICY_FILES + "file_contexts.local":
                 FILE_RULES[POLICY_FILES + "file_contexts.local"] + f"{regex}\tsystem_u:object_r:{HTTPD}:s0\n"}
        preview, _ = self.plan(se.preview_remove_context, pattern, readers=readers(files=files))
        self.assertEqual(preview["commands"][0], shlex.join([PKEXEC, SEMANAGE, "fcontext", "-d", regex]))
        self.assertIsNone(preview["revert"])

    def test_a_plus_in_a_pattern_stops_every_plan_before_the_system_is_read(self):
        for function, args in ((se.set_context, ("/srv/c++", HTTPD)), (se.preview_context, ("/srv/c++(/.*)?", HTTPD)),
                               (se.remove_context, ("/srv/my+dir",)), (se.preview_remove_context, ("/srv/+x",))):
            run = ScriptedRun()
            with self.subTest(function=function.__name__), self.assertRaises(se.SelinuxError) as raised:
                self.plan(function, *args, run=run)
            self.assertEqual(str(raised.exception), "selinux.path_invalid")
            self.assertEqual(run.calls, [])

    def test_set_runs_the_rule_and_then_the_relabel_each_with_its_own_deadline(self):
        result, run = self.plan(se.set_context, PATTERN, HTTPD, BASE)
        self.assertEqual(run.privileged(), [[PKEXEC, SEMANAGE, "fcontext", "-a", "-t", HTTPD, PATTERN],
                                            [PKEXEC, RESTORECON, "-R", BASE]])
        # The relabel output is drained and dropped, never limited (it would kill restorecon half way).
        self.assertEqual(run.privileged_options(), [{"timeout": 160}, {"timeout": 300, "discard": True}])
        self.assertEqual((se.CONTEXT_TIMEOUT_SECONDS, se.RELABEL_TIMEOUT_SECONDS), (160, 300))
        self.assertEqual((result["ok"], result["messageKey"], result["partial"]),
                         (True, "selinux.context_relabeled", False))
        preview, _ = self.plan(se.preview_context, PATTERN, HTTPD, BASE)
        self.assertEqual(result["command"], preview["command"])
        self.assertEqual(result["revert"], preview["revert"])
        # The system is observed again right before each change.
        self.assertEqual([call[0] for call in run.calls], [GETENFORCE, PKEXEC, GETENFORCE, PKEXEC])

    def test_a_relabel_may_be_a_folder_inside_the_pattern_never_wider(self):
        result, run = self.plan(se.set_context, PATTERN, HTTPD, "/srv/web/sub")
        self.assertEqual(run.privileged()[1], [PKEXEC, RESTORECON, "-R", "/srv/web/sub"])
        for path in ("/srv", "/srv/other", "/srv/webx", "/srv/we", "/mnt/web", "/srv/web(/.*)?", "/srv/web/", "/",
                     "/etc", "", "/srv/web/..", "/srv/web/../x", b"/srv/web", ["/srv/web"], 5):
            with self.subTest(path=path):
                with self.assertRaises(se.SelinuxError) as raised:
                    self.plan(se.set_context, PATTERN, HTTPD, path, run=ScriptedRun())
                self.assertEqual(str(raised.exception), "selinux.path_invalid")
        # None is not a path: it is the absence of a relabel, so only the rule runs.
        result, run = self.plan(se.set_context, PATTERN, HTTPD, None)
        self.assertEqual(len(run.privileged()), 1)
        self.assertEqual((result["ok"], result["messageKey"]), (True, "selinux.context_applied"))

    def test_if_the_rule_fails_the_relabel_never_runs(self):
        for outcome, key in ((done("", returncode=1), "selinux.context_failed"),
                             (done("", returncode=126), "selinux.context_failed"),
                             (done("", returncode=-2, os_error=True), "selinux.context_failed")):
            run = ScriptedRun(writes=[outcome, done("")])
            with self.subTest(key=key, returncode=outcome.returncode):
                result, run = self.plan(se.set_context, PATTERN, HTTPD, BASE, run=run)
                self.assertEqual((result["ok"], result["messageKey"], result["partial"]), (False, key, False))
                self.assertNotIn("retry", result)
                self.assertEqual(len(run.privileged()), 1)
                self.assertEqual(run.privileged()[0][1:3], [SEMANAGE, "fcontext"])
                self.assertIn("command", result)
                self.assertEqual(result["revert"]["action"], "remove-context")

    def test_a_rule_that_timed_out_may_have_been_applied_so_it_is_partial_with_a_retry(self):
        # `semanage fcontext -a` may have finished after the deadline: it is not "nothing changed". The
        # result keeps the command and the revert, says it may be applied and offers the same action again
        # (the preflight refuses it as a conflict if it did apply), and the relabel never runs.
        run = ScriptedRun(writes=[done("", returncode=-1, timed_out=True), done("")])
        result, run = self.plan(se.set_context, PATTERN, HTTPD, BASE, run=run)
        self.assertEqual((result["ok"], result["messageKey"], result["partial"]), (False, "selinux.timeout", True))
        self.assertEqual(result["retry"], {"action": "set-context", "pattern": PATTERN, "type": HTTPD,
                                           "relabelPath": BASE})
        self.assertEqual(result["revert"], {"action": "remove-context", "pattern": PATTERN})
        # If the rule did apply, repeating the action is refused: the relabel that never ran is offered too.
        self.assertEqual(result["relabelRetry"], {"action": "relabel", "path": BASE, "scope": "recursive"})
        self.assertIn("command", result)
        self.assertEqual(len(run.privileged()), 1)
        self.assertEqual(json.loads(json.dumps(result)), result)
        # The same happens without a relabel, and the retry has no path (nor a relabel to retry) then.
        run = ScriptedRun(writes=[done("", returncode=-1, timed_out=True)])
        result, _ = self.plan(se.set_context, PATTERN, HTTPD, run=run)
        self.assertEqual((result["ok"], result["messageKey"], result["partial"]), (False, "selinux.timeout", True))
        self.assertEqual(result["retry"]["relabelPath"], None)
        self.assertNotIn("relabelRetry", result)

    def test_a_rule_whose_output_was_cut_off_is_partial_like_a_timeout(self):
        run = ScriptedRun(writes=[done("", returncode=-1, truncated=True), done("")])
        result, run = self.plan(se.set_context, PATTERN, HTTPD, BASE, run=run)
        self.assertEqual((result["ok"], result["messageKey"], result["partial"]),
                         (False, "selinux.interrupted", True))
        self.assertEqual(result["retry"]["action"], "set-context")
        self.assertEqual(result["relabelRetry"], {"action": "relabel", "path": BASE, "scope": "recursive"})
        self.assertEqual(len(run.privileged()), 1)

    def test_a_timed_out_rule_is_refused_when_repeated_if_it_did_apply(self):
        # The retry goes through the whole preflight again: once the rule exists it is a conflict.
        files = {**FILE_RULES, POLICY_FILES + "file_contexts.local":
                 FILE_RULES[POLICY_FILES + "file_contexts.local"] + f"{PATTERN}\tsystem_u:object_r:{HTTPD}:s0\n"}
        with self.assertRaises(se.SelinuxError) as raised:
            self.plan(se.set_context, PATTERN, HTTPD, BASE, readers=readers(files=files))
        self.assertEqual(str(raised.exception), "selinux.preflight.conflict")

    def test_a_failed_relabel_after_the_rule_is_a_partial_change_with_a_retry(self):
        for outcome, key in ((done("", returncode=1), "selinux.relabel_failed"),
                             (done("", returncode=-1, timed_out=True), "selinux.timeout")):
            run = ScriptedRun(writes=[done(""), outcome])
            with self.subTest(key=key):
                result, run = self.plan(se.set_context, PATTERN, HTTPD, BASE, run=run)
                self.assertEqual((result["ok"], result["messageKey"], result["partial"]), (False, key, True))
                self.assertEqual(result["retry"], {"action": "relabel", "path": BASE, "scope": "recursive"})
                self.assertEqual(result["revert"], {"action": "remove-context", "pattern": PATTERN})
                self.assertEqual(len(run.privileged()), 2)
                self.assertEqual(json.loads(json.dumps(result)), result)

    def test_a_system_that_changed_between_the_rule_and_the_relabel_stops_the_second_step(self):
        mounts = iter([MOUNTS_PLAIN, MOUNTS_NESTED])
        options = {"readers": {"lstat": lstat_reader(), "read_mounts": lambda: next(mounts),
                               "read_text": file_reader()}}
        result, run = self.plan(se.set_context, PATTERN, HTTPD, BASE, **options)
        self.assertEqual((result["ok"], result["messageKey"], result["partial"]),
                         (False, "selinux.preflight.nested_mount", True))
        self.assertEqual(result["retry"]["action"], "relabel")
        self.assertEqual(len(run.privileged()), 1)

    def test_nothing_runs_and_nothing_is_read_when_the_validation_fails(self):
        for args in ((se.set_context, "/etc/x", HTTPD), (se.set_context, PATTERN, "bin_t"),
                     (se.preview_context, "/srv", HTTPD), (se.set_port, "tcp", "0", "http_port_t"),
                     (se.set_port, "sctp", "80", "http_port_t"), (se.set_port, "tcp", "80", "bin_t"),
                     (se.remove_port, "tcp", "99999"), (se.remove_context, "/srv"),
                     (se.relabel, "/srv/web(/.*)?", "recursive"), (se.relabel, BASE, "all"),
                     (se.preview_relabel, BASE, None), (se.relabel, "/etc", "single")):
            run, supplied = ScriptedRun(), readers()
            with self.subTest(args=args), self.assertRaises(se.SelinuxError):
                self.plan(*args, run=run, **({"readers": supplied} if args[0] in READER_FUNCTIONS else {}))
            self.assertEqual(run.calls, [])
            self.assertEqual(supplied["read_text"].seen, [])
            self.assertEqual(supplied["lstat"].seen, [])

    def test_missing_programs_block_before_anything_runs(self):
        for binaries in ({**CONTEXT_BINARIES, "pkexec": ""}, {**CONTEXT_BINARIES, "semanage": ""}):
            run = ScriptedRun()
            with self.subTest(binaries=binaries), self.assertRaises(se.SelinuxError) as raised:
                self.plan(se.set_context, PATTERN, HTTPD, BASE, run=run, binaries=binaries)
            self.assertEqual(str(raised.exception), "selinux.privilege_unavailable")
            self.assertEqual(run.calls, [])
        run = ScriptedRun()
        with self.assertRaises(se.SelinuxError) as raised:
            self.plan(se.relabel, BASE, "recursive", run=run, binaries={**CONTEXT_BINARIES, "restorecon": ""})
        self.assertEqual(str(raised.exception), "selinux.privilege_unavailable")
        self.assertEqual(run.calls, [])

    def test_root_is_refused_before_anything_runs(self):
        for function, args in ((se.set_context, (PATTERN, HTTPD)), (se.preview_context, (PATTERN, HTTPD)),
                               (se.remove_context, (PATTERN,)), (se.set_port, ("tcp", "80", "http_port_t")),
                               (se.preview_port, ("tcp", "80", "http_port_t")), (se.remove_port, ("tcp", "80")),
                               (se.relabel, (BASE, "recursive")), (se.preview_relabel, (BASE, "single"))):
            with self.subTest(function=function.__name__), self.assertRaises(se.SelinuxError) as raised:
                function(*args, binaries=CONTEXT_BINARIES, run=no_run, euid=lambda: 0)
            self.assertEqual(str(raised.exception), "selinux.root_unsupported")

    OTHER = "/srv/other(/.*)?"
    OTHER_REMOVAL: ClassVar[list[str]] = [PKEXEC, SEMANAGE, "fcontext", "-d", OTHER]
    OTHER_RELABEL: ClassVar[list[str]] = [PKEXEC, RESTORECON, "-R", "/srv/other"]

    def test_removing_a_rule_relabels_in_the_same_card_and_offers_to_put_it_back(self):
        # `-d` does not relabel: the restorecon is the second step of the same action, not a follow-up.
        preview, run = self.plan(se.preview_remove_context, self.OTHER)
        again = [PKEXEC, SEMANAGE, "fcontext", "-a", "-t", "samba_share_t", self.OTHER]
        commands = [shlex.join(self.OTHER_REMOVAL), shlex.join(self.OTHER_RELABEL)]
        # Putting the rule back relabels the folder too, as the reversion of the addition does.
        self.assertEqual(preview, {
            "ok": True, "messageKey": "", "command": "\n".join(commands), "commands": commands,
            "revert": {"action": "set-context", "pattern": self.OTHER, "type": "samba_share_t",
                       "relabelPath": "/srv/other"},
            "revertCommands": [shlex.join(again), shlex.join(self.OTHER_RELABEL)]})
        self.assertNotIn("followUp", preview)
        self.assertEqual(run.privileged(), [])
        self.assertEqual({call[0] for call in run.calls}, {GETENFORCE})
        result, run = self.plan(se.remove_context, self.OTHER)
        self.assertEqual(run.privileged(), [self.OTHER_REMOVAL, self.OTHER_RELABEL])
        self.assertEqual(run.privileged_options(), [{"timeout": 160}, {"timeout": 300, "discard": True}])
        self.assertEqual((result["ok"], result["messageKey"], result["partial"]),
                         (True, "selinux.context_removed_relabeled", False))
        self.assertEqual((result["revert"], result["command"]), (preview["revert"], preview["command"]))
        self.assertNotIn("followUp", result)
        self.assertEqual({call[0] for call in run.calls}, {GETENFORCE, PKEXEC})

    def test_a_rule_over_a_whole_home_or_a_hidden_folder_of_one_is_never_run(self):
        for pattern, file_type in (("/home/ana/.ssh(/.*)?", HTTPD), ("/home/ana(/.*)?", "user_home_t"),
                                   ("/home/ana", "user_home_t"), ("/home/ana(/.*)?", HTTPD)):
            for function in (se.preview_context, se.set_context):
                with self.subTest(function=function.__name__, pattern=pattern, file_type=file_type), \
                        self.assertRaises(se.SelinuxError) as raised:
                    self.plan(function, pattern, file_type, run=no_run)
                self.assertEqual(str(raised.exception), "selinux.home_type_refused")

    def test_an_old_user_home_rule_over_a_whole_home_is_removed_and_not_offered_back(self):
        # Putting it back would make restorecon -R replace ssh_home_t and gpg_secret_t again.
        pattern = "/home/ana(/.*)?"
        local = POLICY_FILES + "file_contexts.local"
        files = {**FILE_RULES, local: FILE_RULES[local] + f"{pattern}\tsystem_u:object_r:user_home_t:s0\n"}
        result, run = self.plan(se.remove_context, pattern, readers=readers(files=files))
        self.assertEqual((result["ok"], result["revert"]), (True, None))
        self.assertEqual(run.privileged()[0], [PKEXEC, SEMANAGE, "fcontext", "-d", pattern])

    def test_a_rule_over_the_nested_home_of_an_account_is_never_run(self):
        accounts = FakeAccounts(listed=["/home/dominio/ana", "/srv/bea"])
        for pattern in ("/home/dominio/ana(/.*)?", "/home/dominio/ana", "/srv/bea(/.*)?"):
            for function in (se.preview_context, se.set_context):
                with self.subTest(function=function.__name__, pattern=pattern), \
                        patch.object(se, "_ACCOUNTS", accounts), self.assertRaises(se.SelinuxError) as raised:
                    self.plan(function, pattern, "user_home_t", run=no_run)
                self.assertEqual(str(raised.exception), "selinux.home_type_refused")

    def test_an_old_rule_over_the_nested_home_of_an_account_is_removed_and_not_offered_back(self):
        pattern = "/home/dominio/ana(/.*)?"
        local = POLICY_FILES + "file_contexts.local"
        files = {**FILE_RULES, local: FILE_RULES[local] + f"{pattern}\tsystem_u:object_r:user_home_t:s0\n"}
        with patch.object(se, "_ACCOUNTS", FakeAccounts(listed=["/home/dominio/ana"])):
            result, run = self.plan(se.remove_context, pattern, readers=readers(files=files))
        self.assertEqual((result["ok"], result["revert"]), (True, None))
        self.assertEqual(run.privileged()[0], [PKEXEC, SEMANAGE, "fcontext", "-d", pattern])
        # Where no account has that home the same removal still offers the rule back.
        result, run = self.plan(se.remove_context, pattern, readers=readers(files=files))
        self.assertEqual(result["revert"]["action"], "set-context")

    def test_an_old_rule_whose_folders_cannot_be_walked_is_removed_and_not_offered_back(self):
        # The walk that fails closed refuses a new rule; it never stops the removal of an old one.
        pattern = "/srv/web(/.*)?"
        local = POLICY_FILES + "file_contexts.local"
        files = {**FILE_RULES, local: FILE_RULES[local] + f"{pattern}\tsystem_u:object_r:{HTTPD}:s0\n"}
        with patch.object(se, "_ACCOUNTS", FakeAccounts(below={"/srv/web": se.HomeScanRefused()})):
            result, run = self.plan(se.remove_context, pattern, readers=readers(files=files))
            with self.assertRaises(se.SelinuxError) as raised:
                self.plan(se.preview_context, pattern, HTTPD, run=no_run)
        self.assertEqual((result["ok"], result["revert"]), (True, None))
        self.assertEqual(run.privileged()[0], [PKEXEC, SEMANAGE, "fcontext", "-d", pattern])
        self.assertEqual(str(raised.exception), "selinux.home_scan_refused")

    def test_an_old_rule_over_a_hidden_home_folder_is_removed_and_not_offered_back(self):
        pattern = "/home/ana/.ssh(/.*)?"
        regex = "/home/ana/\\.ssh(/.*)?"
        local = POLICY_FILES + "file_contexts.local"
        files = {**FILE_RULES, local: FILE_RULES[local] + f"{regex}\tsystem_u:object_r:{HTTPD}:s0\n"}
        result, run = self.plan(se.remove_context, pattern, readers=readers(files=files))
        self.assertEqual((result["ok"], result["revert"]), (True, None))
        self.assertEqual(run.privileged(), [[PKEXEC, SEMANAGE, "fcontext", "-d", regex],
                                            [PKEXEC, RESTORECON, "-R", "/home/ana/.ssh"]])

    def test_if_the_removal_fails_the_relabel_never_runs(self):
        for outcome, key, partial in ((done("", returncode=1), "selinux.context_failed", False),
                                      (done("", returncode=-2, os_error=True), "selinux.context_failed", False),
                                      (done("", returncode=-1, timed_out=True), "selinux.timeout", True)):
            result, run = self.plan(se.remove_context, self.OTHER, run=ScriptedRun(writes=[outcome, done("")]))
            with self.subTest(key=key):
                self.assertEqual((result["ok"], result["messageKey"], result["partial"]), (False, key, partial))
                self.assertEqual(run.privileged(), [self.OTHER_REMOVAL])
                self.assertEqual(result["command"], "\n".join([shlex.join(self.OTHER_REMOVAL),
                                                               shlex.join(self.OTHER_RELABEL)]))
                self.assertIn("revert", result)
                # A removal that timed out may have applied: the same action is offered again (the
                # preflight then refuses it as a missing rule if it did apply).
                self.assertEqual(result.get("retry"), {"action": "remove-context", "pattern": self.OTHER}
                                 if partial else None)
                # The removal may have applied while the relabel never ran: that relabel is offered too.
                self.assertEqual(result.get("relabelRetry"), {"action": "relabel", "path": "/srv/other",
                                                              "scope": "recursive"} if partial else None)

    def test_a_removal_that_timed_out_without_a_folder_has_no_relabel_to_retry(self):
        run = ScriptedRun(writes=[done("", returncode=-1, timed_out=True)])
        result, _ = self.plan(se.remove_context, self.OTHER, run=run, readers=readers(missing=("/srv/other",)))
        self.assertEqual((result["ok"], result["messageKey"], result["partial"]), (False, "selinux.timeout", True))
        self.assertEqual(result["retry"], {"action": "remove-context", "pattern": self.OTHER})
        self.assertNotIn("relabelRetry", result)

    def test_putting_back_a_rule_whose_folder_is_gone_does_not_relabel(self):
        preview, _ = self.plan(se.preview_remove_context, self.OTHER, readers=readers(missing=("/srv/other",)))
        self.assertEqual(preview["revert"], {"action": "set-context", "pattern": self.OTHER,
                                             "type": "samba_share_t", "relabelPath": None})
        self.assertEqual(len(preview["revertCommands"]), 1)

    def test_a_failed_relabel_after_the_removal_is_partial_with_a_relabel_retry(self):
        for outcome, key in ((done("", returncode=1), "selinux.relabel_failed"),
                             (done("", returncode=-1, timed_out=True), "selinux.timeout")):
            result, run = self.plan(se.remove_context, self.OTHER, run=ScriptedRun(writes=[done(""), outcome]))
            with self.subTest(key=key):
                self.assertEqual((result["ok"], result["messageKey"], result["partial"]), (False, key, True))
                self.assertEqual(result["retry"], {"action": "relabel", "path": "/srv/other", "scope": "recursive"})
                self.assertEqual(result["revert"]["action"], "set-context")
                self.assertEqual(len(run.privileged()), 2)

    def test_a_system_that_changed_after_the_removal_stops_the_relabel(self):
        mounts = iter([MOUNTS_PLAIN, MOUNTS_PLAIN + "/dev/sdb1 /srv/other/data ext4 rw 0 0\n"])
        options = {"readers": {"lstat": lstat_reader(), "read_mounts": lambda: next(mounts),
                               "read_text": file_reader()}}
        result, run = self.plan(se.remove_context, self.OTHER, **options)
        self.assertEqual((result["ok"], result["messageKey"], result["partial"]),
                         (False, "selinux.preflight.nested_mount", True))
        self.assertEqual(result["retry"]["action"], "relabel")
        self.assertEqual(run.privileged(), [self.OTHER_REMOVAL])

    def test_a_removal_with_the_folder_gone_is_only_the_removal(self):
        preview, _ = self.plan(se.preview_remove_context, self.OTHER, readers=readers(missing=("/srv/other",)))
        self.assertEqual(preview["commands"], [shlex.join(self.OTHER_REMOVAL)])
        result, run = self.plan(se.remove_context, self.OTHER, readers=readers(missing=("/srv/other",)))
        self.assertEqual(run.privileged(), [self.OTHER_REMOVAL])
        self.assertEqual((result["ok"], result["messageKey"], result["partial"]),
                         (True, "selinux.context_removed", False))
        # A link or a mount inside the folder still blocks it: only a missing folder is let through.
        for options, key in (({"links": ("/srv/other",)}, "selinux.preflight.symlink"),
                             ({"mounts": MOUNTS_PLAIN + "/dev/sdb1 /srv/other/data ext4 rw 0 0\n"},
                              "selinux.preflight.nested_mount")):
            run = ScriptedRun()
            with self.subTest(key=key), self.assertRaises(se.SelinuxError) as raised:
                self.plan(se.remove_context, self.OTHER, run=run, readers=readers(**options))
            self.assertEqual(str(raised.exception), key)
            self.assertEqual(run.privileged(), [])

    def test_a_removed_rule_whose_type_left_the_list_is_not_offered_back(self):
        files = {**FILE_RULES, POLICY_FILES + "file_contexts.local":
                 "/srv/odd(/.*)?\tsystem_u:object_r:etc_t:s0\n"}
        preview, _ = self.plan(se.preview_remove_context, "/srv/odd(/.*)?", readers=readers(files=files))
        self.assertEqual((preview["ok"], preview["revert"], preview["revertCommands"]), (True, None, []))
        self.assertEqual(len(preview["commands"]), 2)

    def test_only_a_local_rule_for_all_files_can_be_removed(self):
        for pattern in (PATTERN, "/srv/dir(/.*)?", "/srv/other", "/srv/others(/.*)?"):
            run = ScriptedRun()
            with self.subTest(pattern=pattern), self.assertRaises(se.SelinuxError) as raised:
                self.plan(se.remove_context, pattern, run=run)
            self.assertEqual(str(raised.exception), "selinux.preflight.rule_missing")
            self.assertEqual(run.privileged(), [])

    def test_ports_are_added_with_one_validated_command(self):
        add = [PKEXEC, SEMANAGE, "port", "-a", "-t", "http_port_t", "-p", "tcp", "8080"]
        lists = {"local_ports": LOCAL_PORTS, "policy_ports": POLICY_PORTS[:2]}
        preview, run = self.plan(se.preview_port, "tcp", "8080", "http_port_t", **lists)
        self.assertEqual(preview, {
            "ok": True, "messageKey": "", "command": shlex.join(add), "commands": [shlex.join(add)],
            "revert": {"action": "remove-port", "protocol": "tcp", "port": "8080"},
            "revertCommands": [shlex.join([PKEXEC, SEMANAGE, "port", "-d", "-p", "tcp", "8080"])]})
        self.assertEqual(run.privileged(), [])
        # semanage is never run as the user: only getenforce is (the rules come as a parameter).
        self.assertEqual(run.calls, [[GETENFORCE]])
        # Applying never lists the rules again (no second Polkit): exactly one privileged command.
        result, run = self.plan(se.set_port, "tcp", "8080", "http_port_t", **lists)
        self.assertEqual(run.privileged(), [add])
        self.assertEqual(run.privileged_options(), [{"timeout": 160}])
        self.assertEqual((result["ok"], result["messageKey"]), (True, "selinux.port_applied"))
        self.assertEqual(result["command"], preview["command"])
        for outcome, key in ((done("", returncode=1), "selinux.port_failed"),
                             (done("", returncode=-2, os_error=True), "selinux.port_failed"),
                             (done("", returncode=-1, timed_out=True), "selinux.timeout")):
            result, _ = self.plan(se.set_port, "tcp", "8080", "http_port_t", run=ScriptedRun(writes=[outcome]),
                                  **lists)
            with self.subTest(key=key):
                self.assertEqual((result["ok"], result["messageKey"], result["command"]), (False, key, shlex.join(add)))

    def test_a_port_is_not_added_without_both_lists(self):
        for function in (se.preview_port, se.set_port):
            for lists in ({}, {"local_ports": LOCAL_PORTS}, {"policy_ports": POLICY_PORTS}):
                run = ScriptedRun()
                with self.subTest(function=function.__name__, lists=sorted(lists)), \
                        self.assertRaises(se.SelinuxError) as raised:
                    self.plan(function, "tcp", "9999", "http_port_t", run=run, **lists)
                self.assertEqual(str(raised.exception), "selinux.preflight.ports_not_loaded")
                self.assertEqual(run.privileged(), [])

    def test_a_port_that_an_existing_rule_already_uses_is_a_conflict(self):
        lists = {"local_ports": LOCAL_PORTS, "policy_ports": POLICY_PORTS}
        for protocol, port in (("tcp", "8888"), ("tcp", "2222"), ("tcp", "22"), ("udp", "5900-5910"),
                               ("udp", "5900-5911"), ("tcp", "8880-8890"), ("tcp", "80"), ("tcp", "8081"),
                               ("tcp", "70-90"), ("tcp", "1024-32767")):
            run = ScriptedRun()
            with self.subTest(protocol=protocol, port=port), self.assertRaises(se.SelinuxError) as raised:
                self.plan(se.set_port, protocol, port, "http_port_t", run=run, **lists)
            self.assertEqual(str(raised.exception), "selinux.preflight.conflict")
            self.assertEqual(run.privileged(), [])
        for protocol, port in (("udp", "8888"), ("tcp", "8889"), ("tcp", "5900-5910"), ("udp", "5911"),
                               ("tcp", "88"), ("tcp", "222"), ("udp", "80")):
            with self.subTest(protocol=protocol, port=port):
                result, _ = self.plan(se.preview_port, protocol, port, "http_port_t", **lists)
                self.assertTrue(result["ok"])

    def test_the_rules_handed_back_by_the_interface_are_validated_again(self):
        for bad in ("tcp 80", {"type": "http_port_t"}, [("http_port_t", "tcp")], [("bad type", "tcp", "80")],
                    [("http_port_t", "sctp", "80")], [("http_port_t", "tcp", "0")], [["x"] * 3],
                    [("http_port_t", "tcp", "80")] * (se.MAX_LOCAL_PORTS + 1), [None], 5):
            for function in (se.set_port, se.remove_port):
                args = ("tcp", "8080", "http_port_t") if function is se.set_port else ("tcp", "8080")
                run = ScriptedRun()
                with self.subTest(bad=str(bad)[:40], function=function.__name__), \
                        self.assertRaises(se.SelinuxError) as raised:
                    self.plan(function, *args, run=run, local_ports=bad)
                self.assertEqual(str(raised.exception), "selinux.action_invalid")
                self.assertEqual(run.privileged(), [])
            run = ScriptedRun()
            with self.subTest(bad=str(bad)[:40], list="policy"), self.assertRaises(se.SelinuxError) as raised:
                self.plan(se.set_port, "tcp", "8080", "http_port_t", run=run, local_ports=[], policy_ports=bad)
            self.assertEqual(str(raised.exception), "selinux.action_invalid")
            self.assertEqual(run.privileged(), [])

    def test_a_local_port_rule_is_removed_with_the_type_it_has(self):
        for protocol, port, port_type in (("tcp", "8888", "http_port_t"), ("tcp", "22", "ssh_port_t"),
                                          ("tcp", "2222", "ssh_port_t"), ("udp", "5900-5910", "vnc_port_t")):
            with self.subTest(protocol=protocol, port=port):
                result, run = self.plan(se.remove_port, protocol, port, local_ports=LOCAL_PORTS)
                self.assertEqual(run.privileged(), [[PKEXEC, SEMANAGE, "port", "-d", "-p", protocol, port]])
                self.assertEqual(result["revert"], {"action": "set-port", "protocol": protocol, "port": port,
                                                    "type": port_type})
                self.assertEqual(result["revertCommands"], [shlex.join(
                    [PKEXEC, SEMANAGE, "port", "-a", "-t", port_type, "-p", protocol, port])])
                self.assertEqual((result["ok"], result["messageKey"]), (True, "selinux.port_removed"))
        for protocol, port in (("udp", "8888"), ("tcp", "5900-5910"), ("tcp", "80"), ("tcp", "2222-2223")):
            run = ScriptedRun()
            with self.subTest(missing=(protocol, port)), self.assertRaises(se.SelinuxError) as raised:
                self.plan(se.remove_port, protocol, port, run=run, local_ports=LOCAL_PORTS)
            self.assertEqual(str(raised.exception), "selinux.preflight.rule_missing")
            self.assertEqual(run.privileged(), [])

    def test_a_port_is_not_removed_without_the_local_list(self):
        for function in (se.preview_remove_port, se.remove_port):
            run = ScriptedRun()
            with self.subTest(function=function.__name__), self.assertRaises(se.SelinuxError) as raised:
                self.plan(function, "tcp", "8888", run=run)
            self.assertEqual(str(raised.exception), "selinux.preflight.ports_not_loaded")
            self.assertEqual(run.privileged(), [])
        for outcome in (done("", returncode=1), done("", returncode=-2, os_error=True)):
            result, _ = self.plan(se.remove_port, "tcp", "8888", run=ScriptedRun(writes=[outcome]),
                                  local_ports=LOCAL_PORTS)
            self.assertEqual((result["ok"], result["messageKey"]), (False, "selinux.port_failed"))

    def test_a_removed_port_whose_type_left_the_list_is_not_offered_back(self):
        result, _ = self.plan(se.preview_remove_port, "tcp", "7777", local_ports=[("reserved_port_t", "tcp", "7777")])
        self.assertEqual((result["revert"], result["revertCommands"]), (None, []))

    def test_relabel_runs_one_restorecon_with_the_deadline_of_five_minutes(self):
        for scope, flags in (("recursive", ["-R"]), ("single", [])):
            with self.subTest(scope=scope):
                result, run = self.plan(se.relabel, BASE, scope)
                argv = [PKEXEC, RESTORECON, *flags, BASE]
                self.assertEqual(run.privileged(), [argv])
                # The output is drained and dropped: a big tree cannot kill restorecon half way.
                self.assertEqual(run.privileged_options(), [{"timeout": 300, "discard": True}])
                self.assertEqual(result, {"ok": True, "messageKey": "selinux.relabel_applied",
                                          "command": shlex.join(argv), "commands": [shlex.join(argv)],
                                          "revert": None, "revertCommands": []})
        for scope in ("Recursive", "RECURSIVE", "all", "-R", "", " single", None, True, ["single"]):
            with self.subTest(scope=scope), self.assertRaises(se.SelinuxError) as raised:
                self.plan(se.relabel, BASE, scope, run=ScriptedRun())
            self.assertEqual(str(raised.exception), "selinux.action_invalid")
        result, _ = self.plan(se.relabel, BASE, "recursive", run=ScriptedRun(writes=[done("", returncode=1)]))
        self.assertEqual((result["ok"], result["messageKey"]), (False, "selinux.relabel_failed"))
        result, _ = self.plan(se.relabel, BASE, "recursive",
                              run=ScriptedRun(writes=[done("", returncode=-1, timed_out=True)]))
        self.assertEqual((result["ok"], result["messageKey"]), (False, "selinux.timeout"))

    def test_the_local_port_rules_are_one_explicit_privileged_read(self):
        command = [PKEXEC, SEMANAGE, "port", "-l", "-C"]
        preview = se.preview_list_local_ports(binaries=CONTEXT_BINARIES, run=no_run, **USER)
        self.assertEqual(preview, {"ok": True, "messageKey": "", "command": shlex.join(command)})
        result, run = self.plan(se.list_local_ports, run=ScriptedRun(writes=[done(PORT_LOCAL)]))
        self.assertEqual(run.calls, [command])  # no getenforce: it reads, it never changes the system
        self.assertEqual(run.privileged_options(), [{"timeout": 75}])
        self.assertEqual(result, {"ok": True, "messageKey": "", "command": shlex.join(command),
                                  "rules": [{"type": kind, "protocol": protocol, "port": port}
                                            for kind, protocol, port in LOCAL_PORTS]})
        self.assertEqual(json.loads(json.dumps(result)), result)
        # What it returns is what the port actions take back: they accept it as it is.
        self.assertEqual(se.decode_local_ports(json.dumps(result["rules"])), LOCAL_PORTS)
        # Nothing at all (no local rules) is a valid answer, not an error.
        result, _ = self.plan(se.list_local_ports,
                              run=ScriptedRun(writes=[done("SELinux Port Type  Proto  Port Number\n\n")]))
        self.assertEqual((result["ok"], result["rules"]), (True, []))

    def test_the_local_port_rules_are_listed_through_the_transient_unit_like_every_privileged_command(self):
        run = ScriptedRun(writes=[done(PORT_LOCAL)])
        session_env = {"XDG_RUNTIME_DIR": "/run/user/1000", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
                       "WAYLAND_DISPLAY": "wayland-1"}
        result = se.list_local_ports(binaries=CONTEXT_WRAPPED, run=run, env=session_env, **USER)
        call = run.calls[0]
        self.assertEqual(call[0], SYSTEMD_RUN)
        self.assertEqual(call[call.index("--") + 1:], [PKEXEC, SEMANAGE, "port", "-l", "-C"])
        self.assertTrue(result["ok"])
        self.assertNotIn("systemd-run", result["command"])

    def test_the_local_port_rules_fail_with_listed_keys_and_the_command(self):
        command = shlex.join([PKEXEC, SEMANAGE, "port", "-l", "-C"])
        for outcome, key in ((done("", returncode=-1, timed_out=True), "selinux.timeout"),
                             (done("", returncode=-1, truncated=True), "selinux.output_too_large"),
                             (done("", returncode=-2, os_error=True), "selinux.preflight.read_failed"),
                             (done("", returncode=126), "selinux.preflight.read_failed"),
                             (done("", returncode=1), "selinux.preflight.read_failed"),
                             (done("http_port_t tcp\n"), "selinux.preflight.read_failed"),
                             (done("http_port_t tcp 99999\n"), "selinux.preflight.read_failed"),
                             (done("bad type tcp 80\n"), "selinux.preflight.read_failed")):
            result, _ = self.plan(se.list_local_ports, run=ScriptedRun(writes=[outcome]))
            with self.subTest(key=key, returncode=outcome.returncode):
                self.assertEqual(result, {"ok": False, "messageKey": key, "command": command})
                self.assertIn(key, se.ERROR_KEYS)
        # More rules than can be handed back as one argument is too much, not a partial list.
        lines = "".join(f"http_port_t tcp {number}\n" for number in range(1, se.MAX_LOCAL_PORTS + 2))
        result, _ = self.plan(se.list_local_ports, run=ScriptedRun(writes=[done(lines)]))
        self.assertEqual((result["ok"], result["messageKey"]), (False, "selinux.output_too_large"))

    def test_other_protocols_in_the_local_rules_do_not_block_tcp_and_udp(self):
        text = PORT_LOCAL + "sip_port_t                           sctp     5060\ndccp_port_t   dccp  5061\n"
        result, _ = self.plan(se.list_local_ports, run=ScriptedRun(writes=[done(text)]))
        self.assertTrue(result["ok"])
        self.assertEqual([rule["protocol"] for rule in result["rules"]], ["tcp", "tcp", "tcp", "udp"])

    def test_listing_the_local_ports_is_refused_for_root_and_without_the_programs(self):
        with self.assertRaises(se.SelinuxError) as raised:
            se.list_local_ports(binaries=CONTEXT_BINARIES, run=no_run, euid=lambda: 0)
        self.assertEqual(str(raised.exception), "selinux.root_unsupported")
        for binaries in ({**CONTEXT_BINARIES, "pkexec": ""}, {**CONTEXT_BINARIES, "semanage": ""}):
            run = ScriptedRun()
            with self.assertRaises(se.SelinuxError) as raised:
                self.plan(se.list_local_ports, run=run, binaries=binaries)
            self.assertEqual(str(raised.exception), "selinux.privilege_unavailable")
            self.assertEqual(run.calls, [])

    def test_a_relabel_with_a_huge_output_is_not_killed_and_runs_the_same_command_as_the_preview(self):
        # The command that is previewed is the command that runs, and it never asks for a listing of
        # every file (`-v`): a real restorecon over a big tree would otherwise exceed the output limit.
        preview, _ = self.plan(se.preview_relabel, BASE, "recursive")
        result, run = self.plan(se.relabel, BASE, "recursive")
        self.assertEqual(result["command"], preview["command"])
        self.assertEqual(run.privileged(), [[PKEXEC, RESTORECON, "-R", BASE]])
        self.assertEqual(run.privileged_options(), [{"timeout": 300, "discard": True}])
        # With the real runner a child that prints far more than the limit finishes with its own status.
        flood = f"import sys; sys.stdout.write('x' * {se.OUTPUT_LIMIT * 4}); sys.exit(0)"
        script = ScriptedRun()

        def run_flood(argv, **options):
            if argv[0] == GETENFORCE or not options.get("discard"):  # only the relabel step floods
                return script(argv, **options)
            return se.run_argv([sys.executable, "-I", "-c", flood], **options)

        result, _ = self.plan(se.relabel, BASE, "recursive", run=run_flood)
        self.assertEqual((result["ok"], result["messageKey"]), (True, "selinux.relabel_applied"))
        # The same happens in the second step of a rule + relabel and of a removal + relabel.
        result, _ = self.plan(se.set_context, PATTERN, HTTPD, BASE, run=run_flood)
        self.assertEqual((result["ok"], result["partial"]), (True, False))
        result, _ = self.plan(se.remove_context, "/srv/other(/.*)?", run=run_flood)
        self.assertEqual((result["ok"], result["messageKey"]), (True, "selinux.context_removed_relabeled"))

    def test_the_last_look_at_the_system_comes_right_before_each_privileged_step(self):
        # Between the check of the paths and `restorecon` only the start of the privileged command
        # (pkexec) is left: the mode is read first, the walk of the path and the read of the mounts
        # come after it, and nothing else runs in between (the read of the files of rules of a rule
        # that is added is instrumented too, and is the only other event). A rule + relabel looks
        # again before its second step, which has its own walk after its own read of the mode. The
        # removal of a rule and the fix of an alert that adds one go through the same two steps. The
        # number of privileged steps is fixed per case (a relabel has one, the others two), so a
        # step that lost its own look would show up as a different count or as a step without its
        # read.
        def alert_fix(*args, **options):
            return se.apply_alert_fix("false", FCONTEXT_FIX, *args, **options)

        alert_fix.__name__ = "apply_alert_fix"
        for function, args, recursive, expected in ((se.relabel, (BASE, "recursive"), True, 1),
                                                    (se.relabel, (BASE, "single"), False, 1),
                                                    (se.set_context, (PATTERN, HTTPD, BASE), True, 2),
                                                    (se.remove_context, (self.OTHER,), True, 2),
                                                    (alert_fix, (), True, 2)):
            with self.subTest(function=function.__name__, args=args):
                events, script, base = [], ScriptedRun(), readers()

                def lstat(path, events=events, base=base):
                    events.append("lstat")
                    return base["lstat"](path)

                def mounts(events=events):
                    events.append("mounts")
                    return MOUNTS_PLAIN

                def run(argv, events=events, script=script, **options):
                    events.append("privileged" if argv[0] in (PKEXEC, SYSTEMD_RUN) else "mode")
                    return script(argv, **options)

                def read_text(path, events=events, base=base):
                    events.append("rules")
                    return base["read_text"](path)

                result, _ = self.plan(function, *args, run=run,
                                      readers={**base, "lstat": lstat, "read_mounts": mounts,
                                               "read_text": read_text})
                self.assertTrue(result["ok"])
                steps = [index for index, event in enumerate(events) if event == "privileged"]
                self.assertEqual(len(steps), expected)
                self.assertEqual(len(script.privileged()), expected)
                for number, index in enumerate(steps):
                    self.assertEqual(events[index - 1], "mounts" if recursive else "lstat")
                    # Back to the last read of the mode before this step there is only the walk
                    # of the path and the mounts, in that order, nothing else runs in between. The
                    # only exception is the first step of a rule that is added: its check also
                    # reads the files of rules, after the walk of the folder of the pattern and
                    # before the walk of the path to relabel.
                    modes = [i for i in range(index) if events[i] == "mode"]
                    self.assertTrue(modes)
                    between = [event for event, _ in itertools.groupby(events[modes[-1] + 1:index])]
                    if function in (se.set_context, alert_fix) and number == 0:
                        self.assertEqual(between, ["lstat", "rules", "lstat", "mounts"])
                    else:
                        self.assertEqual(between, ["lstat", "mounts"] if recursive else ["lstat"])

    def test_a_recursive_relabel_with_something_mounted_inside_is_refused(self):
        run = ScriptedRun()
        with self.assertRaises(se.SelinuxError) as raised:
            self.plan(se.relabel, BASE, "recursive", run=run, readers=readers(mounts=MOUNTS_NESTED))
        self.assertEqual(str(raised.exception), "selinux.preflight.nested_mount")
        self.assertEqual(run.privileged(), [])
        # A single file or folder (no -R) never enters what is mounted below it.
        result, run = self.plan(se.relabel, BASE, "single", readers=readers(mounts=MOUNTS_NESTED))
        self.assertTrue(result["ok"])

    def test_the_wrapped_commands_run_the_validated_argv_in_a_transient_unit(self):
        session_env = {"WAYLAND_DISPLAY": "wayland-1", "XDG_RUNTIME_DIR": "/run/user/1000",
                       "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus", "OTHER": "x"}
        run = ScriptedRun()
        result = se.set_context(PATTERN, HTTPD, BASE, binaries=CONTEXT_WRAPPED, run=run, env=session_env,
                                readers=readers(), **USER)
        validated = [[PKEXEC, SEMANAGE, "fcontext", "-a", "-t", HTTPD, PATTERN], [PKEXEC, RESTORECON, "-R", BASE]]
        wrapped = run.privileged()
        self.assertEqual(len(wrapped), 2)
        for call, argv in zip(wrapped, validated):
            self.assertEqual(call[0], SYSTEMD_RUN)
            self.assertEqual(call.count("--"), 1)
            self.assertEqual(call[call.index("--") + 1:], argv)
            self.assertIn("--setenv=WAYLAND_DISPLAY=wayland-1", call)
            self.assertFalse([part for part in call if "OTHER" in part])
        bus = {"LC_ALL": "C", "LANG": "C", "XDG_RUNTIME_DIR": "/run/user/1000",
               "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}
        self.assertEqual(run.privileged_options(), [{"timeout": 160, "env": bus},
                                                    {"timeout": 300, "env": bus, "discard": True}])
        self.assertEqual(result["command"], "\n".join(shlex.join(argv) for argv in validated))
        self.assertNotIn("systemd-run", result["command"])
        # The reads keep the minimal environment: only the privileged command carries one.
        for call, options in zip(run.calls, run.options):
            if call[0] in (GETENFORCE, SEMANAGE):
                self.assertNotIn("env", options)

    def test_a_child_that_cannot_be_killed_is_a_timeout_result_for_every_new_command(self):
        class Child:
            returncode = None

            def __init__(self):
                # One pipe per child: run_argv closes the child's stdout, so it cannot be shared.
                reader, writer = os.pipe()
                self.stdout = os.fdopen(reader, "rb")
                self.writer = writer

            def poll(self):
                return None

            def kill(self):
                raise PermissionError(1, "denied")

            def wait(self, timeout=None):
                if timeout is None:
                    raise AssertionError("unbounded wait on a child that may survive")
                raise subprocess.TimeoutExpired("child", timeout)

        for function, args in ((se.set_context, (PATTERN, HTTPD)), (se.remove_context, ("/srv/other(/.*)?",)),
                               (se.set_port, ("tcp", "8080", "http_port_t")), (se.remove_port, ("tcp", "8888")),
                               (se.relabel, (BASE, "recursive"))):
            script = ScriptedRun()

            def run(argv, *, script=script, **options):
                if argv[0] == GETENFORCE:
                    return script(argv, **options)
                return se.run_argv(argv, **options)

            extra = {"readers": readers()} if function in READER_FUNCTIONS else {}
            child = Child()
            self.addCleanup(os.close, child.writer)
            with self.subTest(function=function.__name__), patch("subprocess.Popen", return_value=child), \
                    patch.object(se, "CONTEXT_TIMEOUT_SECONDS", 0.1), patch.object(se, "RELABEL_TIMEOUT_SECONDS", 0.1):
                result = function(*args, binaries=CONTEXT_BINARIES, run=run, **extra, **PORT_OPTIONS.get(function, {}),
                                  **USER)
                self.assertEqual((result["ok"], result["messageKey"]), (False, "selinux.timeout"))
                self.assertIn("command", result)
                self.assertTrue(child.stdout.closed)

    def test_the_mode_is_never_changed_by_any_command(self):
        for function, args in ((se.set_context, (PATTERN, HTTPD, BASE)), (se.remove_context, ("/srv/other(/.*)?",)),
                               (se.set_port, ("tcp", "8080", "http_port_t")), (se.remove_port, ("tcp", "8888")),
                               (se.relabel, (BASE, "recursive"))):
            extra = {"readers": readers()} if function in READER_FUNCTIONS else {}
            run = ScriptedRun()
            function(*args, binaries=CONTEXT_BINARIES, run=run, **extra, **PORT_OPTIONS.get(function, {}), **USER)
            for call in run.calls:
                with self.subTest(function=function.__name__, call=call):
                    # semanage is only ever run through pkexec: never as the user (it needs the store).
                    self.assertIn(call[0], (GETENFORCE, PKEXEC))
                    if call[0] == PKEXEC:
                        self.assertIn(call[1], (SEMANAGE, RESTORECON))
                    self.assertNotIn("setenforce", " ".join(call))

    def test_importing_the_preflight_runs_nothing(self):
        def forbidden(*args, **kwargs):
            raise AssertionError(f"executed on import: {args}")

        with patch("subprocess.Popen", forbidden), patch("subprocess.run", forbidden), \
                patch("os.system", forbidden), patch("os.path.isfile", forbidden), patch("os.access", forbidden):
            import importlib
            importlib.reload(preflight)
        self.assertTrue(callable(preflight.check_relabel))


MATCHPATHCON = "/usr/sbin/matchpathcon"
LABEL_BINARIES = {**CONTEXT_BINARIES, "matchpathcon": MATCHPATHCON}
LABEL_EXPECTED = "system_u:object_r:httpd_sys_content_t:s0"
LABEL_ACTUAL = "unconfined_u:object_r:user_home_t:s0"
LOCAL_FILE_RULES = [
    {"pattern": "/srv/other(/.*)?", "fileType": "all", "context": "system_u:object_r:samba_share_t:s0"},
    {"pattern": "/srv/dir(/.*)?", "fileType": "-d", "context": "system_u:object_r:etc_t:s0"}]
LOCAL_FILE = POLICY_FILES + "file_contexts.local"


# The interface of the file contexts (read once: the tests below forbid reading files).
CONTEXTS_JS = (ROOT / "shell/core/SelinuxContexts.js").read_text(encoding="utf-8")
CONTEXTS_QML = (ROOT / "shell/core/SelinuxContextsService.qml").read_text(encoding="utf-8")


def contexts_js_number(name):
    """The value of `const name = ...;` of SelinuxContexts.js: a number or a sum/product of other such constants."""
    constants = dict(re.findall(r"^const (\w+) =\s*([^;]+);", CONTEXTS_JS, re.MULTILINE))

    def value(node):
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return node.value
        if isinstance(node, ast.Name) and node.id in constants:
            return contexts_js_number(node.id)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mult)):
            left, right = value(node.left), value(node.right)
            return left + right if isinstance(node.op, ast.Add) else left * right
        raise AssertionError(f"not a plain number in SelinuxContexts.js: {name}")

    return value(ast.parse(constants[name], mode="eval").body)


class LabelRun:
    """A run() for `matchpathcon`: it answers the two reads in order and records argv and options."""

    def __init__(self, *answers):
        self.answers, self.calls, self.options = list(answers), [], []

    def __call__(self, argv, **options):
        self.calls.append(list(argv))
        self.options.append(options)
        if argv[0] != MATCHPATHCON:
            raise AssertionError(f"only matchpathcon may run: {argv}")
        return self.answers.pop(0)


def label_answers(verification, expected=LABEL_EXPECTED + "\n", code=None):
    """The two answers of matchpathcon: with `-V` it exits 0 when it prints `verified.` and 1 otherwise."""
    if isinstance(verification, str) and code is None:
        code = 0 if verification.rstrip("\n").endswith(" verified.") else 1
    return LabelRun(done(expected) if isinstance(expected, str) else expected,
                    done(verification, returncode=code) if isinstance(verification, str) else verification)


class ReadOnlyContextTests(NoIOTestCase):
    """The reads that need no privilege: the local file rules and the label of a path."""

    def io_patches(self):
        # The default reader of the path walk (os.lstat) is a machine with no links; a test that needs
        # links or missing parts injects its own reader, as the preflight tests do.
        return [*forbidden_io(), patch("os.lstat", lstat_reader())]

    def rules(self, files=None, **options):
        return se.list_file_rules(binaries=CONTEXT_BINARIES, run=no_run, readers=readers(files=files), **USER,
                                  **options)

    def with_local_file(self, text):
        return {**FILE_RULES, LOCAL_FILE: text}

    def test_the_local_file_rules_are_read_as_the_user_without_running_anything(self):
        result = self.rules()
        self.assertEqual(result, {"ok": True, "messageKey": "", "rules": LOCAL_FILE_RULES})
        self.assertEqual(json.loads(json.dumps(result)), result)
        reader = file_reader()
        se.list_file_rules(binaries=CONTEXT_BINARIES, run=no_run, readers={"read_text": reader}, **USER)
        self.assertEqual(reader.seen, ["/etc/selinux/config", LOCAL_FILE])

    def test_no_local_file_is_an_empty_list_not_an_error(self):
        files = {key: value for key, value in FILE_RULES.items() if key != LOCAL_FILE}
        self.assertEqual(self.rules(files), {"ok": True, "messageKey": "", "rules": []})
        self.assertEqual(self.rules(self.with_local_file("# only comments\n\n"))["rules"], [])

    def test_every_file_type_flag_and_the_none_context_are_listed(self):
        flags = ("--", "-d", "-c", "-b", "-s", "-l", "-p")
        text = "".join(f"/srv/t{number}\t{flag}\tsystem_u:object_r:etc_t:s0\n" for number, flag in enumerate(flags))
        text += "/srv/none\t<<none>>\n"
        result = self.rules(self.with_local_file(text))
        self.assertEqual([rule["fileType"] for rule in result["rules"]], [*flags, "all"])
        self.assertEqual(result["rules"][-1]["context"], "<<none>>")

    def test_the_list_of_file_rules_is_bounded_and_never_cut(self):
        line = "/srv/r{number}\tsystem_u:object_r:etc_t:s0\n"
        text = "".join(line.format(number=number) for number in range(se.MAX_FILE_RULES))
        self.assertEqual(len(self.rules(self.with_local_file(text))["rules"]), se.MAX_FILE_RULES)
        too_many = text + line.format(number=se.MAX_FILE_RULES)
        for body in (too_many, "/" + "a" * se.FILE_RULE_PATTERN_MAX + "\tsystem_u:object_r:etc_t:s0\n",
                     "/srv/x\tsystem_u:object_r:" + "t" * se.CONTEXT_MAX_LENGTH + ":s0\n"):
            with self.subTest(size=len(body)), self.assertRaises(se.SelinuxError) as raised:
                self.rules(self.with_local_file(body))
            self.assertEqual(str(raised.exception), "selinux.output_too_large")

    def test_the_limit_of_a_pattern_counts_characters_like_the_interface_does(self):
        context = "\tsystem_u:object_r:etc_t:s0\n"
        astral = "\U0001F600"  # one character, two UTF-16 units: the interface counts it once as well
        fits = "/" + astral * (se.FILE_RULE_PATTERN_MAX - 1)
        self.assertEqual(self.rules(self.with_local_file(fits + context))["rules"][0]["pattern"], fits)
        with self.assertRaises(se.SelinuxError) as raised:
            self.rules(self.with_local_file("/" + astral * se.FILE_RULE_PATTERN_MAX + context))
        self.assertEqual(str(raised.exception), "selinux.output_too_large")

    def test_the_longest_valid_list_of_file_rules_fits_the_response_limit_of_the_interface(self):
        # The helper prints its JSON with ensure_ascii: a character outside the BMP takes 12. The most
        # the bounds allow is every rule with the longest pattern of such characters and the longest context.
        astral = "\U0001F600"
        pattern = "/" + astral * (se.FILE_RULE_PATTERN_MAX - 1)
        context = "a:b:" + "c" * (se.CONTEXT_MAX_LENGTH - 4)
        text = f"{pattern}\t--\t{context}\n" * se.MAX_FILE_RULES
        result = self.rules(self.with_local_file(text))
        self.assertEqual(len(result["rules"]), se.MAX_FILE_RULES)
        answer = json.dumps(result)
        self.assertIn("\\ud83d\\ude00", answer)
        self.assertGreater(len(answer), 1048576)  # the limit the interface had
        self.assertLessEqual(len(answer), contexts_js_number("fileRulesResponseLimit"))
        # The value the interface test (test_security_window.py) refuses one character beyond.
        self.assertEqual(contexts_js_number("fileRulesResponseLimit"), 4752384)
        # The interface counts the same bounds as the helper.
        self.assertEqual((contexts_js_number("maxFileRules"), contexts_js_number("maxPatternLength"),
                          contexts_js_number("maxContextLength")),
                         (se.MAX_FILE_RULES, se.FILE_RULE_PATTERN_MAX, se.CONTEXT_MAX_LENGTH))

    def test_the_longest_valid_list_of_policy_ports_fits_the_response_limit_of_the_interface(self):
        kind = "p" * 128  # the longest type the grammar allows (LOCAL_TYPE_RE)
        self.assertIsNotNone(se.LOCAL_TYPE_RE.fullmatch(kind))
        self.assertIsNone(se.LOCAL_TYPE_RE.fullmatch(kind + "p"))
        lines = "".join(f"{kind} tcp {10000 + number}-65535\n" for number in range(se.MAX_POLICY_PORTS))
        result = se.list_policy_ports(binaries=CONTEXT_BINARIES, run=ScriptedRun(writes=[done(lines)]), **USER)
        self.assertEqual((result["ok"], len(result["rules"])), (True, se.MAX_POLICY_PORTS))
        answer = json.dumps(result)
        self.assertGreater(len(answer), 524288)  # the limit the interface had
        self.assertLessEqual(len(answer), contexts_js_number("policyPortsResponseLimit"))
        # The value the interface test (test_security_window.py) refuses one character beyond.
        self.assertEqual(contexts_js_number("policyPortsResponseLimit"), 6816768)
        self.assertEqual((contexts_js_number("maxPolicyPorts"), contexts_js_number("maxTypeLength")),
                         (se.MAX_POLICY_PORTS, 128))

    def test_the_interface_reads_its_response_limits_from_those_bounds(self):
        self.assertIn("Contexts.fileRulesResponseLimit", CONTEXTS_QML)
        self.assertIn("Contexts.policyPortsResponseLimit", CONTEXTS_QML)
        for number in ("1048576", "524288"):
            self.assertNotIn(number, CONTEXTS_QML)

    def test_a_pattern_that_does_not_start_with_a_slash_is_refused_as_the_interface_does(self):
        # `validFileRules` refuses it too: both sides take only absolute patterns.
        for pattern in ("relative", "srv/web(/.*)?", ".*", "(/srv)?", "~/x"):
            with self.subTest(pattern=pattern), self.assertRaises(se.SelinuxError) as raised:
                self.rules(self.with_local_file(f"{pattern}\tsystem_u:object_r:etc_t:s0\n"))
            self.assertEqual(str(raised.exception), "selinux.preflight.read_failed")

    def test_a_rule_that_is_not_text_of_the_grammar_is_a_failed_read(self):
        for body in ("/srv/a\x07b\tsystem_u:object_r:etc_t:s0\n", "/srv/x\tsystem_u;object_r\n",
                     "/srv/x\tnot a context\n", "/srv/x\tplain\n", "relative\tsystem_u:object_r:etc_t:s0\n",
                     "/srv/x\t-z\tsystem_u:object_r:etc_t:s0\n", "/srv/x\tsystem_u:object_r:\u00e9:s0\n"):
            with self.subTest(body=body), self.assertRaises(se.SelinuxError) as raised:
                self.rules(self.with_local_file(body))
            self.assertEqual(str(raised.exception), "selinux.preflight.read_failed")

    def test_listing_the_file_rules_is_refused_for_root_and_reads_no_other_file(self):
        with self.assertRaises(se.SelinuxError) as raised:
            se.list_file_rules(binaries=CONTEXT_BINARIES, run=no_run, readers=readers(), euid=lambda: 0)
        self.assertEqual(str(raised.exception), "selinux.root_unsupported")

    def test_the_label_is_asked_to_matchpathcon_twice_with_a_fixed_argv_and_bounds(self):
        run = label_answers(f"{BASE} verified.\n")
        result = se.check_label(BASE, binaries=LABEL_BINARIES, run=run, **USER)
        self.assertEqual(run.calls, [[MATCHPATHCON, "-N", "-n", BASE], [MATCHPATHCON, "-N", "-V", BASE]])
        self.assertEqual(run.options, [{"timeout": se.TIMEOUT_SECONDS, "limit": se.LABEL_OUTPUT_LIMIT}] * 2)
        # The comparison ignores the SELinux user: a match never claims what the label on disk is.
        self.assertEqual(result, {"ok": True, "messageKey": "", "path": BASE, "status": "match",
                                  "current": "", "expected": LABEL_EXPECTED})
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_a_different_label_is_a_mismatch_with_both_contexts(self):
        # The real program exits with 1 after a mismatch: it is an answer, not a failed read.
        run = label_answers(f"{BASE} has context {LABEL_ACTUAL}, should be {LABEL_EXPECTED}\n")
        self.assertEqual(run.answers[1].returncode, 1)
        result = se.check_label(BASE, binaries=LABEL_BINARIES, run=run, **USER)
        self.assertEqual((result["status"], result["current"], result["expected"]),
                         ("mismatch", LABEL_ACTUAL, LABEL_EXPECTED))

    def test_a_label_that_cannot_be_read_is_unknown_and_has_no_current_context(self):
        run = label_answers(f"actual context unknown: No such file or directory, should be {LABEL_EXPECTED}\n")
        self.assertEqual(run.answers[1].returncode, 1)
        result = se.check_label(BASE, binaries=LABEL_BINARIES, run=run, **USER)
        self.assertEqual((result["ok"], result["status"], result["current"], result["expected"]),
                         (True, "unknown", "", LABEL_EXPECTED))

    def test_a_path_that_does_not_exist_or_cannot_be_read_is_unknown_too(self):
        # `PATH error: REASON` (exit 1) is the fourth thing the program says: ENOENT or EACCES.
        for reason in ("No such file or directory", "Permission denied"):
            run = label_answers(f"{BASE} error: {reason}\n")
            self.assertEqual(run.answers[1].returncode, 1)
            result = se.check_label(BASE, binaries=LABEL_BINARIES, run=run, **USER)
            with self.subTest(reason=reason):
                self.assertEqual((result["ok"], result["status"], result["current"], result["expected"]),
                                 (True, "unknown", "", LABEL_EXPECTED))

    def test_the_reason_of_an_error_is_printable_and_bounded(self):
        for reason in ("", "x" * (se.LABEL_REASON_MAX + 1), "bad\x07reason", "tab\there"):
            with self.subTest(reason=reason), self.assertRaises(se.SelinuxError) as raised:
                se.check_label(BASE, binaries=LABEL_BINARIES,
                               run=label_answers(f"{BASE} error: {reason}\n"), **USER)
            self.assertEqual(str(raised.exception), "selinux.read_failed")
        run = label_answers(f"{BASE} error: " + "x" * se.LABEL_REASON_MAX + "\n")
        self.assertEqual(se.check_label(BASE, binaries=LABEL_BINARIES, run=run, **USER)["status"], "unknown")
        other = "/srv/other error: Permission denied\n"  # the line must be about the path that was asked
        with self.assertRaises(se.SelinuxError):
            se.check_label(BASE, binaries=LABEL_BINARIES, run=label_answers(other), **USER)

    def test_the_exit_code_must_be_the_one_of_the_line(self):
        # `verified.` is only ever exit 0 and everything else only ever exit 1; anything else is refused.
        mismatch = f"{BASE} has context {LABEL_ACTUAL}, should be {LABEL_EXPECTED}\n"
        unknown = f"actual context unknown: Permission denied, should be {LABEL_EXPECTED}\n"
        error = f"{BASE} error: No such file or directory\n"
        for text, code in ((f"{BASE} verified.\n", 1), (mismatch, 0), (unknown, 0), (error, 0),
                           (f"{BASE} verified.\n", 2), (mismatch, 2), (unknown, 255), (error, -9)):
            with self.subTest(text=text, code=code), self.assertRaises(se.SelinuxError) as raised:
                se.check_label(BASE, binaries=LABEL_BINARIES, run=label_answers(text, code=code), **USER)
            self.assertEqual(str(raised.exception), "selinux.read_failed")

    def test_the_expected_context_of_the_verification_is_the_one_that_was_asked(self):
        other = "system_u:object_r:samba_share_t:s0"
        for text in (f"{BASE} has context {LABEL_ACTUAL}, should be {other}\n",
                     f"actual context unknown: Permission denied, should be {other}\n",
                     # a mismatch whose label on disk is the expected one is not a mismatch
                     f"{BASE} has context {LABEL_EXPECTED}, should be {LABEL_EXPECTED}\n"):
            with self.subTest(text=text), self.assertRaises(se.SelinuxError) as raised:
                se.check_label(BASE, binaries=LABEL_BINARIES, run=label_answers(text), **USER)
            self.assertEqual(str(raised.exception), "selinux.read_failed")

    def test_a_rule_that_removes_the_label_is_a_valid_expected_context(self):
        run = label_answers(f"{BASE} verified.\n", expected="<<none>>\n")
        result = se.check_label(BASE, binaries=LABEL_BINARIES, run=run, **USER)
        self.assertEqual((result["status"], result["expected"]), ("match", "<<none>>"))

    def test_a_link_in_any_part_of_the_path_is_refused_before_matchpathcon_runs(self):
        # `matchpathcon -V` resolves the real path before it reads the label and the rule, while `-n` and
        # the `should be` of `-V` look the path up as it is written: with /srv/www -> /data/www the
        # answer would describe two different files. Nothing runs and no link is followed.
        for path, links, walked in (
                ("/srv/www/site/index.html", {"/srv/www"}, ["/srv", "/srv/www"]),
                ("/srv/www/site", {"/srv/www/site"}, ["/srv", "/srv/www", "/srv/www/site"]),
                ("/srv/www", {"/srv"}, ["/srv"]),
                ("/home/user/docs", {"/home/user"}, ["/home", "/home/user"])):
            run, lstat = LabelRun(), lstat_reader(links=links)
            with self.subTest(path=path), self.assertRaises(se.SelinuxError) as raised:
                se.check_label(path, binaries=LABEL_BINARIES, run=run, readers={"lstat": lstat}, **USER)
            self.assertEqual(str(raised.exception), "selinux.path_symlink")
            self.assertEqual((run.calls, lstat.seen), ([], walked))
        self.assertIn("selinux.path_symlink", se.ERROR_KEYS)
        self.assertEqual(se.error_key("selinux.path_symlink"), "selinux.path_symlink")

    def test_every_part_of_a_path_without_links_is_read_without_following_any_before_the_labels(self):
        path = "/srv/www/site/index.html"
        run, lstat = label_answers(f"{path} verified.\n"), lstat_reader()
        result = se.check_label(path, binaries=LABEL_BINARIES, run=run, readers={"lstat": lstat}, **USER)
        self.assertEqual(lstat.seen, ["/srv", "/srv/www", "/srv/www/site", path])
        self.assertEqual((result["status"], len(run.calls)), ("match", 2))

    def test_a_part_that_does_not_exist_ends_the_walk_and_matchpathcon_still_answers_unknown(self):
        run = label_answers(f"{BASE} error: No such file or directory\n")
        lstat = lstat_reader(missing={BASE})
        result = se.check_label(BASE, binaries=LABEL_BINARIES, run=run, readers={"lstat": lstat}, **USER)
        self.assertEqual((result["status"], len(run.calls), lstat.seen), ("unknown", 2, ["/srv", BASE]))

    def test_a_part_that_cannot_be_read_is_a_failed_read_and_nothing_runs(self):
        for error in (PermissionError("denied"), OSError("io"), ValueError("embedded null")):
            def lstat(path, error=error):
                raise error
            run = LabelRun()
            with self.subTest(error=type(error).__name__), self.assertRaises(se.SelinuxError) as raised:
                se.check_label(BASE, binaries=LABEL_BINARIES, run=run, readers={"lstat": lstat}, **USER)
            self.assertEqual(str(raised.exception), "selinux.read_failed")
            self.assertEqual(run.calls, [])

    def test_the_path_of_the_label_check_has_the_grammar_of_every_other_action(self):
        for path in ("", "relative", "/etc/passwd", "/srv", "/srv/../etc", "/srv/web(/.*)?", "/srv/a b", "-n",
                     "/srv/web\n", "/srv/" + "a" * 5000, None, 5):
            run = LabelRun()
            with self.subTest(path=path), self.assertRaises(se.SelinuxError) as raised:
                se.check_label(path, binaries=LABEL_BINARIES, run=run, **USER)
            self.assertEqual(str(raised.exception), "selinux.path_invalid")
            self.assertEqual(run.calls, [])

    def test_the_label_check_needs_the_official_program_and_refuses_root(self):
        for binaries in (CONTEXT_BINARIES, {**LABEL_BINARIES, "matchpathcon": ""},
                         {**LABEL_BINARIES, "matchpathcon": "/tmp/matchpathcon"}):  # noqa: S108 - rejected path
            run = LabelRun()
            with self.subTest(binaries=binaries.get("matchpathcon")), self.assertRaises(se.SelinuxError) as raised:
                se.check_label(BASE, binaries=binaries, run=run, **USER)
            self.assertEqual(str(raised.exception), "selinux.unavailable")
            self.assertEqual(run.calls, [])
        with self.assertRaises(se.SelinuxError) as raised:
            se.check_label(BASE, binaries=LABEL_BINARIES, run=LabelRun(), euid=lambda: 0)
        self.assertEqual(str(raised.exception), "selinux.root_unsupported")

    def test_a_failed_read_of_the_label_has_a_listed_key(self):
        verified = done(f"{BASE} verified.\n")
        for first, second, key in (
                (done("", returncode=-1, timed_out=True), verified, "selinux.timeout"),
                (done(LABEL_EXPECTED + "\n"), done("", returncode=-1, timed_out=True), "selinux.timeout"),
                (done("", returncode=-1, truncated=True), verified, "selinux.output_too_large"),
                (done(LABEL_EXPECTED + "\n"), done("x", returncode=-1, truncated=True), "selinux.output_too_large"),
                (done("", returncode=-2, os_error=True), verified, "selinux.read_failed"),
                (done(LABEL_EXPECTED + "\n"), done("", returncode=-2, os_error=True), "selinux.read_failed"),
                (done("", returncode=1), verified, "selinux.read_failed"),
                (done(LABEL_EXPECTED + "\n"), done("", returncode=1), "selinux.read_failed"),
                # Only exit 0 and 1 answer: any other code fails even with a line that would be accepted.
                (done(LABEL_EXPECTED + "\n", returncode=1), verified, "selinux.read_failed"),
                (done(LABEL_EXPECTED + "\n"), done(f"{BASE} verified.\n", returncode=2), "selinux.read_failed"),
                (done(LABEL_EXPECTED + "\n"),
                 done(f"{BASE} error: Permission denied\n", returncode=127), "selinux.read_failed")):
            with self.subTest(key=key, first=first.returncode, second=second.returncode):
                with self.assertRaises(se.SelinuxError) as raised:
                    se.check_label(BASE, binaries=LABEL_BINARIES, run=LabelRun(first, second), **USER)
                self.assertEqual(str(raised.exception), key)
                self.assertIn(key, se.ERROR_KEYS)

    def test_anything_matchpathcon_prints_that_is_not_exactly_the_known_lines_is_refused(self):
        for expected, verification in (
                ("", f"{BASE} verified.\n"), (LABEL_EXPECTED + "\nextra\n", f"{BASE} verified.\n"),
                ("not a context\n", f"{BASE} verified.\n"), ("system_u:object_r\n", f"{BASE} verified.\n"),
                (LABEL_EXPECTED + "\n", ""), (LABEL_EXPECTED + "\n", f"{BASE} verified.\nsecond line\n"),
                (LABEL_EXPECTED + "\n", "/srv/other verified.\n"),
                (LABEL_EXPECTED + "\n", f"{BASE} verified. and more\n"),
                (LABEL_EXPECTED + "\n", f"{BASE} has context {LABEL_ACTUAL} should be {LABEL_EXPECTED}\n"),
                (LABEL_EXPECTED + "\n", f"{BASE} has context bad context, should be {LABEL_EXPECTED}\n"),
                (LABEL_EXPECTED + "\n", f"{BASE} has context {LABEL_ACTUAL}, should be nonsense\n"),
                (LABEL_EXPECTED + "\n", f"actual context unknown: , should be {LABEL_EXPECTED}\n"),
                (LABEL_EXPECTED + "\n", "actual context unknown: boom, should be nonsense\n"),
                (LABEL_EXPECTED + "\n", "something unexpected\n")):
            with self.subTest(expected=expected, verification=verification), self.assertRaises(se.SelinuxError) as raised:
                se.check_label(BASE, binaries=LABEL_BINARIES, run=label_answers(verification, expected), **USER)
            self.assertEqual(str(raised.exception), "selinux.read_failed")

    def test_the_ports_of_the_policy_are_one_explicit_privileged_read_like_the_local_ones(self):
        command = [PKEXEC, SEMANAGE, "port", "-l"]
        self.assertEqual(se.build_list_policy_ports(CONTEXT_BINARIES), command)
        preview = se.preview_list_policy_ports(binaries=CONTEXT_BINARIES, run=no_run, **USER)
        self.assertEqual(preview, {"ok": True, "messageKey": "", "command": shlex.join(command)})
        run = ScriptedRun(writes=[done(PORT_LOCAL)])
        result = se.list_policy_ports(binaries=CONTEXT_BINARIES, run=run, **USER)
        self.assertEqual(run.calls, [command])  # nothing else runs: it only reads, as the local read does
        self.assertEqual(run.privileged_options(), [{"timeout": 75}])
        self.assertEqual(result, {"ok": True, "messageKey": "", "command": shlex.join(command),
                                  "rules": [{"type": kind, "protocol": protocol, "port": port}
                                            for kind, protocol, port in LOCAL_PORTS]})
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_the_ports_of_the_policy_have_their_own_larger_limit_and_fail_with_listed_keys(self):
        command = shlex.join([PKEXEC, SEMANAGE, "port", "-l"])
        lines = "".join(f"http_port_t tcp {number}\n" for number in range(1, se.MAX_LOCAL_PORTS + 2))
        result = se.list_policy_ports(binaries=CONTEXT_BINARIES, run=ScriptedRun(writes=[done(lines)]), **USER)
        self.assertEqual((result["ok"], len(result["rules"])), (True, se.MAX_LOCAL_PORTS + 1))
        lines = "".join(f"http_port_t tcp {number}\n" for number in range(1, se.MAX_POLICY_PORTS + 2))
        result = se.list_policy_ports(binaries=CONTEXT_BINARIES, run=ScriptedRun(writes=[done(lines)]), **USER)
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.output_too_large", "command": command})
        for outcome, key in ((done("", returncode=-1, timed_out=True), "selinux.timeout"),
                             (done("", returncode=-1, truncated=True), "selinux.output_too_large"),
                             (done("", returncode=126), "selinux.preflight.read_failed"),
                             (done("http_port_t tcp\n"), "selinux.preflight.read_failed")):
            result = se.list_policy_ports(binaries=CONTEXT_BINARIES, run=ScriptedRun(writes=[outcome]), **USER)
            with self.subTest(key=key):
                self.assertEqual(result, {"ok": False, "messageKey": key, "command": command})

    def test_listing_the_ports_of_the_policy_is_refused_for_root_and_without_the_programs(self):
        with self.assertRaises(se.SelinuxError) as raised:
            se.list_policy_ports(binaries=CONTEXT_BINARIES, run=no_run, euid=lambda: 0)
        self.assertEqual(str(raised.exception), "selinux.root_unsupported")
        for binaries in ({**CONTEXT_BINARIES, "pkexec": ""}, {**CONTEXT_BINARIES, "semanage": ""}):
            run = ScriptedRun()
            with self.assertRaises(se.SelinuxError) as raised:
                se.list_policy_ports(binaries=binaries, run=run, **USER)
            self.assertEqual(str(raised.exception), "selinux.privilege_unavailable")
            self.assertEqual(run.calls, [])


class ContextBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("swayshell_selinux_cli_context", ROOT / "shell/core/selinux_cli.py")
        cls.cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cli)

    # The same rules the interface would hand back after `list-local-ports`, as the JSON argument.
    RULES_JSON = json.dumps([{"type": kind, "protocol": protocol, "port": port}
                             for kind, protocol, port in LOCAL_PORTS])

    def call(self, arguments, run=None, **options):
        options.setdefault("euid", lambda: 1000)
        # The actions that read the system take their readers (lstat, mounts, rules files) from the test.
        if arguments and arguments[0].replace("preview-", "") in ("context", "set-context", "relabel",
                                                                  "remove-context", "list-file-rules"):
            options.setdefault("readers", readers())
        run = run or ScriptedRun()
        return self.cli.main(arguments, binaries=CONTEXT_BINARIES, run=run, **options), run

    def test_the_actions_and_their_argument_counts_are_exactly_these(self):
        self.assertEqual({name: entry[1:] for name, entry in self.cli.CONTEXT_ACTIONS.items()}, {
            "preview-context": (2, 3), "set-context": (2, 3), "preview-port": (3, 5), "set-port": (3, 5),
            "preview-relabel": (2, 2), "relabel": (2, 2), "preview-remove-context": (1, 1),
            "remove-context": (1, 1), "preview-remove-port": (2, 3), "remove-port": (2, 3),
            "preview-list-local-ports": (0, 0), "list-local-ports": (0, 0),
            "preview-list-policy-ports": (0, 0), "list-policy-ports": (0, 0),
            "preview-list-permissive": (0, 0), "list-permissive": (0, 0),
            "preview-list-local-booleans": (0, 0), "list-local-booleans": (0, 0),
            "list-file-rules": (0, 0), "check-label": (1, 1)})
        both = ("local_ports", "policy_ports")
        self.assertEqual(self.cli.PORT_LISTS_ACTIONS, {
            "preview-port": (3, both), "set-port": (3, both), "preview-remove-port": (2, ("local_ports",)),
            "remove-port": (2, ("local_ports",)), "preview-apply-alert-fix": (2, both),
            "apply-alert-fix": (2, both)})
        # Listing is a read through Polkit, not a change: the terminal helper never runs it.
        self.assertEqual(self.cli.TERMINAL_ACTIONS,
                         ("set-boolean", "set-context", "set-port", "relabel", "remove-context", "remove-port"))

    def test_previews_show_the_commands_and_run_nothing_privileged(self):
        for arguments, lines in (
                (["preview-context", PATTERN, HTTPD, BASE], 2), (["preview-context", PATTERN, HTTPD], 1),
                (["preview-relabel", BASE, "recursive"], 1),
                (["preview-port", "tcp", "8080", "http_port_t", self.RULES_JSON, "[]"], 1),
                (["preview-remove-context", "/srv/other(/.*)?"], 2),
                (["preview-remove-port", "tcp", "8888", self.RULES_JSON], 1),
                (["preview-list-local-ports"], 1), (["preview-list-policy-ports"], 1)):
            with self.subTest(arguments=arguments):
                result, run = self.call(arguments)
                self.assertTrue(result["ok"], result)
                self.assertEqual(len(result["command"].splitlines()), lines)
                self.assertEqual(run.privileged(), [])
                self.assertEqual(json.loads(json.dumps(result)), result)

    def test_changes_run_through_pkexec_and_answer_with_their_key(self):
        for arguments, key, privileged in (
                (["set-context", PATTERN, HTTPD, BASE], "selinux.context_relabeled", 2),
                (["set-context", PATTERN, HTTPD], "selinux.context_applied", 1),
                (["set-port", "udp", "5353", "dns_port_t", self.RULES_JSON, "[]"], "selinux.port_applied", 1),
                (["relabel", BASE, "single"], "selinux.relabel_applied", 1),
                (["remove-context", "/srv/other(/.*)?"], "selinux.context_removed_relabeled", 2),
                (["remove-port", "tcp", "22", self.RULES_JSON], "selinux.port_removed", 1)):
            with self.subTest(arguments=arguments):
                result, run = self.call(arguments)
                self.assertEqual((result["ok"], result["messageKey"]), (True, key))
                self.assertEqual(len(run.privileged()), privileged)
                self.assertTrue(all(call[0] == PKEXEC for call in run.privileged()))

    def test_listing_the_local_ports_is_one_privileged_read_and_hands_the_rules_back(self):
        run = ScriptedRun(writes=[done(PORT_LOCAL)])
        result, run = self.call(["list-local-ports"], run=run)
        self.assertEqual(run.calls, [[PKEXEC, SEMANAGE, "port", "-l", "-C"]])
        self.assertEqual((result["ok"], result["messageKey"]), (True, ""))
        self.assertEqual(result["command"], shlex.join([PKEXEC, SEMANAGE, "port", "-l", "-C"]))
        # What comes back is exactly what the port actions take as their last (JSON) argument.
        self.assertEqual(json.dumps(result["rules"]), self.RULES_JSON)
        self.assertEqual(json.loads(json.dumps(result)), result)
        result, run = self.call(["list-local-ports"], run=ScriptedRun(writes=[done("", returncode=1)]))
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.preflight.read_failed",
                                  "command": shlex.join([PKEXEC, SEMANAGE, "port", "-l", "-C"])})

    def test_listing_the_policy_ports_is_one_explicit_privileged_read_without_the_local_flag(self):
        run = ScriptedRun(writes=[done(PORT_LOCAL)])
        result, run = self.call(["list-policy-ports"], run=run)
        self.assertEqual(run.calls, [[PKEXEC, SEMANAGE, "port", "-l"]])
        self.assertEqual((result["ok"], result["messageKey"]), (True, ""))
        self.assertEqual(result["command"], shlex.join([PKEXEC, SEMANAGE, "port", "-l"]))
        self.assertEqual(json.dumps(result["rules"]), self.RULES_JSON)
        self.assertEqual(json.loads(json.dumps(result)), result)
        result, run = self.call(["list-policy-ports"], run=ScriptedRun(writes=[done("", returncode=1)]))
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.preflight.read_failed",
                                  "command": shlex.join([PKEXEC, SEMANAGE, "port", "-l"])})
        # Arguments are never accepted: the command is fixed.
        result, run = self.call(["list-policy-ports", "x"], run=no_run)
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.action_invalid"})

    def test_listing_the_file_rules_reads_the_file_as_the_user_and_runs_nothing(self):
        files = {**FILE_RULES, LOCAL_FILE: (
            "# local rules\n/srv/other(/.*)?\tsystem_u:object_r:samba_share_t:s0\n"
            "/srv/dir(/.*)?\t-d\tsystem_u:object_r:etc_t:s0\n")}
        result, run = self.call(["list-file-rules"], readers=readers(files=files))
        self.assertEqual(result, {"ok": True, "messageKey": "", "rules": LOCAL_FILE_RULES})
        self.assertEqual(run.calls, [])
        self.assertEqual(json.loads(json.dumps(result)), result)
        result, run = self.call(["list-file-rules", "x"], run=no_run)
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.action_invalid"})

    def label(self, arguments, run, **options):
        options.setdefault("readers", readers())  # a machine with no links: the real one is never read
        return self.cli.main(arguments, binaries=LABEL_BINARIES, run=run, euid=lambda: 1000, **options)

    def test_checking_the_label_of_a_path_with_a_link_answers_its_own_key_and_runs_nothing(self):
        run = LabelRun()
        result = self.label(["check-label", "/srv/www/site"], run, readers=readers(links={"/srv/www"}))
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.path_symlink"})
        self.assertEqual(run.calls, [])

    def test_checking_a_label_runs_matchpathcon_twice_as_the_user_and_answers_the_labels(self):
        run = label_answers(f"{BASE} has context {LABEL_ACTUAL}, should be {LABEL_EXPECTED}")
        result = self.label(["check-label", BASE], run)
        self.assertEqual(run.calls, [[MATCHPATHCON, "-N", "-n", BASE], [MATCHPATHCON, "-N", "-V", BASE]])
        self.assertEqual(result, {"ok": True, "messageKey": "", "path": BASE, "status": "mismatch",
                                  "current": LABEL_ACTUAL, "expected": LABEL_EXPECTED})
        self.assertEqual(json.loads(json.dumps(result)), result)
        run = label_answers(f"{BASE} verified.")
        self.assertEqual(self.label(["check-label", BASE], run)["status"], "match")

    def test_checking_a_label_refuses_a_bad_path_or_arguments_before_running(self):
        for arguments, key in ((["check-label", "/etc/passwd"], "selinux.path_invalid"),
                               (["check-label", "-n"], "selinux.path_invalid"),
                               (["check-label", "/srv/../etc"], "selinux.path_invalid"),
                               (["check-label", "/srv"], "selinux.path_invalid"),
                               (["check-label"], "selinux.action_invalid"),
                               (["check-label", BASE, "x"], "selinux.action_invalid")):
            with self.subTest(arguments=arguments):
                run = LabelRun()
                self.assertEqual(self.label(arguments, run), {"ok": False, "messageKey": key})
                self.assertEqual(run.calls, [])
        # Without the program (the closed list has no other) there is nothing to run.
        result, run = self.call(["check-label", BASE], run=no_run)
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.unavailable"})

    def test_the_new_reads_are_never_run_by_the_terminal_helper(self):
        self.assertTrue({"list-policy-ports", "preview-list-policy-ports", "list-permissive",
                         "preview-list-permissive", "list-local-booleans",
                         "preview-list-local-booleans", "list-file-rules", "check-label"}
                        .isdisjoint(self.cli.TERMINAL_ACTIONS))

    def test_the_rules_of_the_json_argument_reach_the_preflight(self):
        for arguments, key in ((["set-port", "tcp", "8888", "http_port_t", self.RULES_JSON, "[]"],
                                "selinux.preflight.conflict"),
                               (["preview-port", "udp", "5900-5910", "vnc_port_t", self.RULES_JSON, "[]"],
                                "selinux.preflight.conflict"),
                               (["set-port", "tcp", "80", "ssh_port_t", "[]",
                                 '[{"type":"http_port_t","protocol":"tcp","port":"80"}]'], "selinux.preflight.conflict"),
                               (["set-port", "tcp", "9999", "ssh_port_t"], "selinux.preflight.ports_not_loaded"),
                               (["set-port", "tcp", "9999", "ssh_port_t", self.RULES_JSON],
                                "selinux.preflight.ports_not_loaded"),
                               (["remove-port", "tcp", "22"], "selinux.preflight.ports_not_loaded"),
                               (["remove-port", "tcp", "9", self.RULES_JSON], "selinux.preflight.rule_missing"),
                               (["preview-remove-port", "tcp", "9", self.RULES_JSON], "selinux.preflight.rule_missing")):
            with self.subTest(arguments=arguments):
                result, run = self.call(arguments)
                self.assertEqual(result, {"ok": False, "messageKey": key})
                self.assertEqual(run.privileged(), [])

    def test_a_bad_json_argument_is_refused_before_anything_runs(self):
        for bad in ("", "x", "[", "{}", "[1]", "null", '"text"', "[[]]", '[{"type":"http_port_t"}]',
                    '[{"type":"http_port_t","protocol":"tcp","port":"80","extra":1}]',
                    '[{"type":"bad type","protocol":"tcp","port":"80"}]',
                    '[{"type":"http_port_t","protocol":"sctp","port":"80"}]',
                    '[{"type":"http_port_t","protocol":"tcp","port":"0"}]',
                    '[{"type":"http_port_t","protocol":"tcp","port":80}]',
                    "[" + ",".join(['{"type":"a","protocol":"tcp","port":"1"}'] * (se.MAX_LOCAL_PORTS + 1)) + "]",
                    "[" + " " * se.LOCAL_PORTS_ARGUMENT_LIMIT + "]"):
            for arguments in (["set-port", "tcp", "80", "http_port_t", bad], ["remove-port", "tcp", "80", bad],
                              ["preview-port", "tcp", "80", "http_port_t", bad],
                              ["preview-remove-port", "tcp", "80", bad],
                              ["set-port", "tcp", "80", "http_port_t", "[]", bad],
                              ["apply-alert-fix", "false", PORT_FIX, "[]", bad]):
                with self.subTest(arguments=arguments[:1], bad=bad[:30]):
                    result, _ = self.call(arguments, run=no_run)
                    self.assertEqual(result, {"ok": False, "messageKey": "selinux.action_invalid"})

    def test_a_refused_request_leaves_with_a_listed_key_and_runs_nothing(self):
        for arguments, key in ((["set-context", "/etc/x", HTTPD], "selinux.path_invalid"),
                               (["set-context", PATTERN, "bin_t"], "selinux.type_invalid"),
                               (["set-context", PATTERN, HTTPD, "/srv/other"], "selinux.path_invalid"),
                               (["set-port", "tcp", "0", "http_port_t"], "selinux.port_invalid"),
                               (["set-port", "tcp", "80", "bin_t"], "selinux.type_invalid"),
                               (["remove-port", "TCP", "80"], "selinux.port_invalid"),
                               (["relabel", BASE, "all"], "selinux.action_invalid"),
                               (["set-port", "tcp", "8888", "http_port_t", self.RULES_JSON, "[]"],
                                "selinux.preflight.conflict"),
                               (["remove-port", "tcp", "9", self.RULES_JSON], "selinux.preflight.rule_missing"),
                               (["remove-context", "/srv/web(/.*)?"], "selinux.preflight.rule_missing"),
                               (["set-port", "tcp", "80", "http_port_t", "x"], "selinux.action_invalid")):
            with self.subTest(arguments=arguments):
                result, run = self.call(arguments)
                self.assertEqual(result, {"ok": False, "messageKey": key})
                self.assertEqual(run.privileged(), [])
                self.assertIn(key, se.ERROR_KEYS)

    def test_only_the_exact_actions_and_argument_counts_are_accepted(self):
        for arguments in (["set-context"], ["set-context", PATTERN], ["set-context", PATTERN, HTTPD, BASE, "x"],
                          ["preview-context", PATTERN], ["set-port"], ["set-port", "tcp", "80"],
                          ["set-port", "tcp", "80", "http_port_t", "x"], ["preview-port", "tcp", "80"],
                          ["relabel", BASE], ["relabel", BASE, "recursive", "x"], ["preview-relabel", BASE],
                          ["remove-context"], ["remove-context", PATTERN, "x"], ["remove-port", "tcp"],
                          ["remove-port", "tcp", "80", "x"], ["Set-Context", PATTERN, HTTPD],
                          ["set_context", PATTERN, HTTPD], ["fcontext", "-a", "-t", HTTPD, PATTERN],
                          ["semanage", "fcontext", "-a"], ["restorecon", "-R", BASE], ["setenforce", "0"],
                          ["set-mode", "permissive"], ["relabel-all", BASE, "recursive"], ["--terminal"], [""]):
            with self.subTest(arguments=arguments):
                result, _ = self.call(arguments, run=no_run)
                self.assertEqual(result, {"ok": False, "messageKey": "selinux.action_invalid"})

    def test_root_is_refused_for_every_new_action(self):
        for name, (low, _) in ((name, entry[1:]) for name, entry in self.cli.CONTEXT_ACTIONS.items()):
            with self.subTest(action=name):
                result, _ = self.call([name, *["x"] * low], run=no_run, euid=lambda: 0)
                self.assertEqual(result, {"ok": False, "messageKey": "selinux.root_unsupported"})

    def test_the_failure_key_of_a_change_is_sanitised(self):
        for value in ("selinux.nonsense", "selinux.title", "selinux.context_applied", None, 7):
            with self.subTest(reported=value), patch.dict(
                    self.cli.CONTEXT_ACTIONS,
                    {"set-port": (lambda *args, value=value, **options: {"ok": False, "messageKey": value}, 3, 3)}):
                result, _ = self.call(["set-port", "tcp", "80", "http_port_t"], run=no_run)
                self.assertEqual(result, {"ok": False, "messageKey": "selinux.read_failed"})
        with patch.dict(self.cli.CONTEXT_ACTIONS, {"set-port": (lambda *args, **options: 1 / 0, 3, 3)}):
            result, _ = self.call(["set-port", "tcp", "80", "http_port_t"], run=no_run)
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.interrupted"})

    def terminal(self, arguments, main_result=None, tty=True, euid=1000):
        class Terminal:
            @staticmethod
            def isatty():
                return tty

        seen, output = [], io.StringIO()

        def fake_main(action, **options):
            seen.append((action, options))
            return main_result or {"ok": True, "messageKey": ""}

        with patch("sys.stdin", Terminal()), patch("os.geteuid", return_value=euid), \
                patch.object(self.cli, "main", fake_main), \
                patch.object(self.cli, "detect_binaries", return_value=CONTEXT_BINARIES), \
                contextlib.redirect_stdout(output):
            code = self.cli.terminal_main(arguments)
        return code, seen, output.getvalue()

    def test_terminal_mode_accepts_each_change_with_its_exact_arguments(self):
        for action in (["set-context", PATTERN, HTTPD], ["set-context", PATTERN, HTTPD, BASE],
                       ["set-port", "tcp", "8080", "http_port_t"], ["relabel", BASE, "recursive"],
                       ["remove-context", PATTERN], ["remove-port", "tcp", "8080"],
                       ["set-port", "tcp", "8080", "http_port_t", self.RULES_JSON],
                       ["set-port", "tcp", "8080", "http_port_t", self.RULES_JSON, "[]"],
                       ["remove-port", "tcp", "8080", self.RULES_JSON],
                       ["set-boolean", "virt_use_usb", "on", "session"]):
            with self.subTest(action=action):
                code, seen, _ = self.terminal(["en", *action])
                self.assertEqual(code, 0)
                # No systemd-run: the terminal stays available to the Polkit text agent.
                self.assertEqual(seen, [(action, {"binaries": {**CONTEXT_BINARIES, "systemd_run": ""}})])

    def test_terminal_mode_refuses_everything_else_before_running(self):
        for bad in ([], ["en"], ["en", "set-context"], ["en", "set-context", PATTERN],
                    ["en", "set-context", PATTERN, HTTPD, BASE, "x"], ["en", "set-port", "tcp", "80"],
                    ["en", "relabel", BASE], ["en", "remove-context"], ["en", "remove-port", "tcp"],
                    ["en", "preview-context", PATTERN, HTTPD], ["en", "preview-port", "tcp", "80", "http_port_t"],
                    ["en", "preview-relabel", BASE, "single"], ["en", "preview-remove-port", "tcp", "80"],
                    ["en", "list-local-ports"], ["en", "preview-list-local-ports"],
                    ["en", "list-policy-ports"], ["en", "preview-list-policy-ports"],
                    ["en", "list-permissive"], ["en", "preview-list-permissive"],
                    ["en", "list-local-booleans"], ["en", "preview-list-local-booleans"],
                    ["en", "list-file-rules"], ["en", "check-label", BASE],
                    ["en", "set-port", "tcp", "80", "http_port_t", self.RULES_JSON, "[]", "x"],
                    ["en", "summary"], ["en", "booleans"], ["en", "setenforce", "0"],
                    ["xx", "set-port", "tcp", "80", "http_port_t"], ["EN", "relabel", BASE, "single"],
                    ["", "remove-port", "tcp", "80"], ["../en", "remove-port", "tcp", "80"],
                    ["set-port", "tcp", "80", "http_port_t", "x"]):
            with self.subTest(arguments=bad):
                code, seen, _ = self.terminal(bad)
                self.assertEqual((code, seen), (2, []))
        action = ["en", "set-port", "tcp", "80", "http_port_t"]
        self.assertEqual(self.terminal(action, tty=False)[:2], (2, []))
        self.assertEqual(self.terminal(action, euid=0)[:2], (2, []))

    def test_terminal_mode_prints_every_command_and_the_translated_message(self):
        result = {"ok": True, "messageKey": "selinux.context_relabeled", "command": "first one\nsecond one"}
        for language, text in (("en", "The file context rule was added and the files were relabelled."),
                               ("es", "Se añadió la regla de contexto de archivos y se reetiquetaron los archivos.")):
            code, _, output = self.terminal([language, "set-context", PATTERN, HTTPD, BASE], result)
            with self.subTest(language=language):
                self.assertEqual(code, 0)
                self.assertEqual(output.splitlines(), ["first one", "second one", text])
        code, _, output = self.terminal(["en", "relabel", BASE, "recursive"],
                                        {"ok": False, "messageKey": "selinux.relabel_failed", "command": "x"})
        self.assertEqual(code, 1)
        self.assertTrue(output.splitlines()[1].startswith("The files were not relabelled"))


SEALERT = "/usr/bin/sealert"
SETENFORCE = "/usr/sbin/setenforce"
GETSEBOOL = BINARIES["getsebool"]
ALERT_BINARIES = {**CONTEXT_BINARIES, "sealert": SEALERT, "setsebool": SETSEBOOL, "setenforce": SETENFORCE}
ENFORCE = [PKEXEC, SETENFORCE, "1"]
BOOLEAN_FIX = "setsebool -P virt_use_usb 0"
RESTORECON_FIX = "restorecon -v '/srv/web'"
FCONTEXT_FIX = f"semanage fcontext -a -t {HTTPD} '{PATTERN}'"
PORT_FIX = "semanage port -a -t http_port_t -p tcp 8080"


def alert_output(*commands, newline="\n"):
    """Output shaped like `sealert -l '*'` with one alert whose solution is `commands`."""
    return newline.join((
        "SELinux is preventing /usr/sbin/httpd from write access on the directory /srv/web.", "",
        "*****  Plugin catchall_boolean (89.3 confidence) suggests   **********", "",
        "If you want to allow this", "Do", *commands, "", "Additional Information:",
        "Alert Count                   4", ""))


class AlertListTests(unittest.TestCase):
    def listed(self, output, booleans=GETSEBOOL_NORMAL):
        run = runner({SEALERT: output if isinstance(output, se.CommandResult) else done(output),
                      GETSEBOOL: done(booleans), BINARIES["getenforce"]: done("Enforcing\n")})
        return se.list_alerts(binaries=ALERT_BINARIES, run=run, **USER), run

    def test_without_sealert_it_names_the_package_and_runs_nothing(self):
        for binaries in (CONTEXT_BINARIES, {**ALERT_BINARIES, "sealert": ""},
                         {**ALERT_BINARIES, "sealert": "/tmp/sealert"}):  # noqa: S108 - rejected path
            with self.subTest(binaries=binaries.get("sealert")):
                self.assertEqual(se.list_alerts(binaries=binaries, run=no_run, **USER), {
                    "ok": False, "messageKey": "selinux.alerts_missing", "package": "setroubleshoot-server",
                    "installHint": "sudo dnf install setroubleshoot-server"})

    def test_reads_as_the_user_with_a_fixed_argv_and_classifies_each_suggestion(self):
        result, run = self.listed(alert_output(
            "# setsebool -P virt_use_usb 1", "# setsebool -P not_a_boolean 1",
            "# ausearch -c 'httpd' --raw | audit2allow -M my-httpd", "# setenforce 0"))
        self.assertEqual(run.calls, [[SEALERT, "-l", "*"], [GETSEBOOL, "-a"]])
        self.assertEqual(run.options[0], {"timeout": se.ALERTS_TIMEOUT_SECONDS, "limit": se.ALERTS_OUTPUT_LIMIT,
                                          "partial": True})
        self.assertEqual((result["ok"], result["status"], result["total"], result["truncated"]), (True, "ok", 1, False))
        (alert,) = result["alerts"]
        self.assertEqual((alert["source"], alert["count"], alert["labelRule"]), ("/usr/sbin/httpd", 4, False))
        self.assertEqual([entry["kind"] for entry in alert["suggestions"]], ["safe", "advanced", "advanced"])
        self.assertEqual(alert["suggestions"][0]["fields"],
                         {"operation": "boolean", "name": "virt_use_usb", "value": "on", "persistent": True})
        self.assertNotIn("setenforce", json.dumps(result))

    def test_the_output_limit_is_the_one_of_the_parser(self):
        from swayshell import selinux_alerts
        self.assertEqual(se.ALERTS_OUTPUT_LIMIT, selinux_alerts.MAX_INPUT_CHARS)

    def test_an_output_over_the_limit_keeps_the_complete_alerts_and_is_truncated(self):
        # Every alert in front of the one cut off at the limit survives; the cut one is dropped.
        whole = alert_output("# setsebool -P virt_use_usb 1") + "\n"
        cut = whole + whole + whole[:len(whole) // 2]
        result, run = self.listed(done(cut, returncode=-1, truncated=True))
        self.assertEqual((result["ok"], result["total"], result["truncated"], result["messageKey"]),
                         (True, 2, True, "selinux.alert.more_alerts"))
        self.assertEqual([alert["id"] for alert in result["alerts"]], [0, 1])
        self.assertEqual([entry["kind"] for entry in result["alerts"][1]["suggestions"]], ["safe"])
        self.assertEqual(run.calls, [[SEALERT, "-l", "*"], [GETSEBOOL, "-a"]])

    def test_an_output_over_the_limit_with_no_complete_alert_is_an_error(self):
        whole = alert_output("# setsebool -P virt_use_usb 1")
        for output in (whole[:len(whole) // 2], "x" * 100):
            with self.subTest(output=output[:10]), self.assertRaises(se.SelinuxError) as raised:
                self.listed(done(output, returncode=-1, truncated=True))
            self.assertEqual(str(raised.exception), "selinux.output_too_large")

    def test_a_real_output_over_the_limit_keeps_its_complete_alerts(self):
        whole = alert_output("# setsebool -P virt_use_usb 1") + "\n"
        # The limit falls inside the third alert, past its header: only that one is dropped.
        code = f"import sys; sys.stdout.write({whole!r} * 3)"
        run = runner({GETSEBOOL: done(GETSEBOOL_NORMAL), BINARIES["getenforce"]: done("Enforcing\n")})

        def routed(argv, **options):
            if argv[0] != SEALERT:
                return run(argv, **options)
            return se.run_argv([sys.executable, "-I", "-c", code], **{**options, "limit": len(whole) * 2 + len(whole) // 2})

        result = se.list_alerts(binaries=ALERT_BINARIES, run=routed, **USER)
        self.assertEqual((result["total"], result["truncated"]), (2, True))

    def test_no_alerts_reads_nothing_else(self):
        result, run = self.listed("")
        self.assertEqual((result["ok"], result["alerts"], result["total"]), (True, [], 0))
        self.assertEqual(run.calls, [[SEALERT, "-l", "*"]])

    def test_an_output_that_cannot_be_trusted_is_an_error(self):
        for output, key in ((done(returncode=1), "selinux.read_failed"),
                            (done(os_error=True), "selinux.read_failed"),
                            (done(timed_out=True), "selinux.timeout"),
                            (done("x", truncated=True), "selinux.output_too_large"),
                            (done("something else entirely\n"), "selinux.alerts_unreadable")):
            with self.subTest(key=key), self.assertRaises(se.SelinuxError) as raised:
                self.listed(output)
            self.assertEqual(str(raised.exception), key)

    def test_crlf_output_is_read_and_a_cr_never_cleans_a_command(self):
        result, _ = self.listed(alert_output("# setsebool -P virt_use_usb 1", newline="\r\n"))
        (alert,) = result["alerts"]
        self.assertEqual(alert["count"], 4)
        self.assertEqual([entry["kind"] for entry in alert["suggestions"]], ["advanced"])
        result, _ = self.listed(alert_output("# restorecon /srv/web\r# setsebool -P virt_use_usb 1"))
        self.assertEqual([entry["kind"] for entry in result["alerts"][0]["suggestions"]], ["advanced"])

    def test_without_the_list_of_booleans_no_boolean_is_applicable(self):
        run = runner({SEALERT: done(alert_output("# setsebool -P virt_use_usb 1")),
                      GETSEBOOL: done(returncode=1), BINARIES["getenforce"]: done("Enforcing\n")})
        result = se.list_alerts(binaries=ALERT_BINARIES, run=run, **USER)
        self.assertEqual((result["ok"], result["alerts"][0]["suggestions"][0]["kind"]), (True, "advanced"))

    def test_the_label_rule_of_an_alert_covers_every_suggestion_that_names_fcontext(self):
        result, _ = self.listed(alert_output("# " + FCONTEXT_FIX, "# " + RESTORECON_FIX))
        (alert,) = result["alerts"]
        self.assertTrue(alert["labelRule"])
        self.assertEqual([entry["kind"] for entry in alert["suggestions"]], ["safe", "advanced"])

    def test_root_is_refused_before_running(self):
        with self.assertRaises(se.SelinuxError) as raised:
            se.list_alerts(binaries=ALERT_BINARIES, run=no_run, euid=0)
        self.assertEqual(str(raised.exception), "selinux.root_unsupported")

    def test_more_than_200_alerts_are_cut_and_said_so(self):
        result, run = self.listed(alert_output("# setsebool -P virt_use_usb 1") * 201)
        self.assertEqual((result["ok"], result["messageKey"], result["total"], len(result["alerts"]),
                          result["truncated"]), (True, "selinux.alert.more_alerts", 200, 200, True))
        # The booleans are read once for all of them.
        self.assertEqual(run.calls, [[SEALERT, "-l", "*"], [GETSEBOOL, "-a"]])

    def test_the_alerts_come_newest_first_with_their_own_suggestions_and_a_renumbered_id(self):
        # sealert lists them oldest first; each one has its own boolean, so that a suggestion that
        # stayed with the wrong alert after the sort would show.
        def dated(name, boolean, seen):
            text = alert_output(f"# setsebool -P {boolean} 1").replace("httpd", name)
            return text + f"Last Seen                     {seen}\n\n"

        output = (dated("old", "abrt_anon_write", "2026-01-01 00:00:00 CET")
                  + dated("new", "virt_use_usb", "2026-12-21 08:15:00 CET")
                  + dated("mid", "ssh_sysadm_login", "2026-06-01 12:00:00 CEST"))
        result, run = self.listed(output)
        self.assertEqual((result["ok"], result["total"], result["truncated"]), (True, 3, False))
        self.assertEqual([alert["id"] for alert in result["alerts"]], [0, 1, 2])
        self.assertEqual([alert["source"] for alert in result["alerts"]],
                         ["/usr/sbin/new", "/usr/sbin/mid", "/usr/sbin/old"])
        self.assertEqual([alert["lastSeen"][:10] for alert in result["alerts"]],
                         ["2026-12-21", "2026-06-01", "2026-01-01"])
        self.assertEqual([alert["suggestions"][0]["fields"]["name"] for alert in result["alerts"]],
                         ["virt_use_usb", "ssh_sysadm_login", "abrt_anon_write"])
        self.assertEqual([alert["suggestions"][0]["kind"] for alert in result["alerts"]], ["safe"] * 3)
        self.assertEqual(run.calls, [[SEALERT, "-l", "*"], [GETSEBOOL, "-a"]])


class AlertFixTests(unittest.TestCase):
    def fix(self, function, suggestion, label_rule="false", run=None, **options):
        run = run or ScriptedRun()
        # Only a port suggestion takes the lists of the ports: any other one refuses them.
        lists = NO_PORTS if isinstance(suggestion, str) and "semanage port" in suggestion else {}
        return function(label_rule, suggestion, binaries=ALERT_BINARIES, run=run, readers=readers(),
                        **USER, **{**lists, **options}), run

    def test_a_port_fix_is_refused_without_the_lists_or_over_an_existing_rule(self):
        for function in (se.preview_alert_fix, se.apply_alert_fix):
            for options, key in (({"local_ports": None, "policy_ports": None}, "selinux.preflight.ports_not_loaded"),
                                 ({"policy_ports": None}, "selinux.preflight.ports_not_loaded"),
                                 ({"policy_ports": [("http_cache_port_t", "tcp", "8080")]},
                                  "selinux.preflight.conflict")):
                run = ScriptedRun()
                with self.subTest(function=function.__name__, key=key), \
                        self.assertRaises(se.SelinuxError) as raised:
                    self.fix(function, PORT_FIX, run=run, **options)
                self.assertEqual(str(raised.exception), key)
                self.assertEqual(run.privileged(), [])

    def boolean_run(self):
        return runner({GETSEBOOL: done(GETSEBOOL_NORMAL), PKEXEC: done("")})

    def test_a_boolean_is_rebuilt_from_its_fields(self):
        command = f"{PKEXEC} {SETSEBOOL} -P virt_use_usb off"
        result, run = self.fix(se.preview_alert_fix, "# " + BOOLEAN_FIX, run=self.boolean_run())
        self.assertEqual(result, {
            "ok": True, "messageKey": "", "operation": "boolean", "command": command, "commands": [command],
            "previousValue": "on",
            "revert": {"action": "set-boolean", "name": "virt_use_usb", "value": "on", "scope": "permanent"},
            "revertCommands": [f"{PKEXEC} {SETSEBOOL} -P virt_use_usb on"]})
        self.assertEqual(run.calls, [[GETSEBOOL, "-a"]])
        result, run = self.fix(se.apply_alert_fix, "# " + BOOLEAN_FIX, run=self.boolean_run())
        self.assertEqual((result["ok"], result["messageKey"], result["operation"], result["command"]),
                         (True, "selinux.boolean_applied", "boolean", command))
        self.assertEqual(run.calls[1:], [[PKEXEC, SETSEBOOL, "-P", "virt_use_usb", "off"]])

    def test_a_session_boolean_that_already_has_the_value_runs_nothing(self):
        for function in (se.preview_alert_fix, se.apply_alert_fix):
            result, run = self.fix(function, "setsebool virt_use_usb 1", run=self.boolean_run())
            self.assertEqual((result["ok"], result["messageKey"]), (False, "selinux.boolean_unchanged"))
            self.assertEqual(run.calls, [[GETSEBOOL, "-a"]])

    def test_a_boolean_the_system_does_not_have_runs_nothing_privileged(self):
        run = self.boolean_run()
        with self.assertRaises(se.SelinuxError) as raised:
            self.fix(se.apply_alert_fix, "setsebool -P not_a_boolean 1", run=run)
        self.assertEqual(str(raised.exception), "selinux.boolean_unknown")
        self.assertEqual(run.calls, [[GETSEBOOL, "-a"]])

    def test_each_operation_previews_and_applies_the_same_validated_commands(self):
        regex = se.fcontext_regex(PATTERN)
        for suggestion, operation, argvs, key in (
                (RESTORECON_FIX, "restorecon", [[PKEXEC, RESTORECON, BASE]], "selinux.relabel_applied"),
                (f"restorecon -R {BASE}", "restorecon", [[PKEXEC, RESTORECON, "-R", BASE]],
                 "selinux.relabel_applied"),
                # The relabel that goes with a label rule is our own, derived from the pattern.
                (FCONTEXT_FIX, "fcontext", [[PKEXEC, SEMANAGE, "fcontext", "-a", "-t", HTTPD, regex],
                                            [PKEXEC, RESTORECON, "-R", BASE]], "selinux.context_relabeled"),
                (PORT_FIX, "port", [[PKEXEC, SEMANAGE, "port", "-a", "-t", "http_port_t", "-p", "tcp", "8080"]],
                 "selinux.port_applied")):
            with self.subTest(suggestion=suggestion):
                commands = [shlex.join(argv) for argv in argvs]
                result, run = self.fix(se.preview_alert_fix, suggestion)
                self.assertEqual((result["ok"], result["operation"], result["commands"]), (True, operation, commands))
                self.assertEqual(run.privileged(), [])
                result, run = self.fix(se.apply_alert_fix, suggestion)
                self.assertEqual((result["ok"], result["messageKey"], result["operation"]), (True, key, operation))
                self.assertEqual(run.privileged(), argvs)

    def test_a_restorecon_that_goes_with_a_label_rule_is_never_applied(self):
        for function in (se.preview_alert_fix, se.apply_alert_fix):
            with self.assertRaises(se.SelinuxError) as raised:
                self.fix(function, RESTORECON_FIX, label_rule="true", run=no_run)
            self.assertEqual(str(raised.exception), "selinux.alert_not_applicable")

    def test_a_label_rule_that_would_open_a_hidden_home_folder_is_not_applied(self):
        suggestion = f"semanage fcontext -a -t {HTTPD} '/home/ana/.ssh(/.*)?'"
        for function in (se.preview_alert_fix, se.apply_alert_fix):
            with self.assertRaises(se.SelinuxError) as raised:
                self.fix(function, suggestion, run=no_run)
            self.assertEqual(str(raised.exception), "selinux.alert_not_applicable")

    def test_only_safe_suggestions_are_applied(self):
        for suggestion in ("setenforce 0", "# setenforce 1", "set''enforce 0", "semodule -i my.pp",
                           "ausearch -c 'x' --raw | audit2allow -M x", "setsebool -P virt_use_usb 1; reboot",
                           "setsebool -P virt_use_usb 1 && id", "/tmp/setsebool -P virt_use_usb 1",  # noqa: S108 - rejected suggestion
                           "setsebool -P virt_use_usb true", "restorecon /etc/passwd", "restorecon -v /srv/web\r",
                           "restorecon -v /srv/web\n" + BOOLEAN_FIX, "restorecon '$(id)'", "restorecon -F /srv/web",
                           "semanage port -a -t PORT_TYPE -p tcp 80", f"semanage fcontext -a -t bin_t {BASE}",
                           "semanage fcontext -d /srv/web", "bash -c id", "", "x" * 5000):
            with self.subTest(suggestion=suggestion[:60]), self.assertRaises(se.SelinuxError) as raised:
                self.fix(se.apply_alert_fix, suggestion, run=no_run)
            self.assertEqual(str(raised.exception), "selinux.alert_not_applicable")

    def test_the_arguments_have_one_shape(self):
        for label_rule, suggestion in (("", BOOLEAN_FIX), ("yes", BOOLEAN_FIX), ("True", BOOLEAN_FIX),
                                       (True, BOOLEAN_FIX), (None, BOOLEAN_FIX), ("false", None),
                                       ("false", [BOOLEAN_FIX])):
            with self.subTest(label_rule=label_rule), self.assertRaises(se.SelinuxError) as raised:
                self.fix(se.apply_alert_fix, suggestion, label_rule=label_rule, run=no_run)
            self.assertEqual(str(raised.exception), "selinux.action_invalid")

    def test_root_is_refused_before_anything_else(self):
        # With a suggestion that would be refused too, only the refusal of root comes first.
        for function in (se.preview_alert_fix, se.apply_alert_fix):
            for suggestion in (BOOLEAN_FIX, "setenforce 0"):
                for euid in (0, lambda: 0):
                    with self.subTest(function=function.__name__, suggestion=suggestion):
                        with self.assertRaises(se.SelinuxError) as raised:
                            function("false", suggestion, binaries=ALERT_BINARIES, run=no_run, readers=readers(),
                                     euid=euid)
                        self.assertEqual(str(raised.exception), "selinux.root_unsupported")

    def test_a_permanent_boolean_that_already_has_the_value_offers_no_revert(self):
        command = f"{PKEXEC} {SETSEBOOL} -P virt_use_usb on"
        result, _ = self.fix(se.preview_alert_fix, "setsebool -P virt_use_usb 1", run=self.boolean_run())
        self.assertEqual((result["ok"], result["previousValue"], result["commands"], result["revert"],
                          result["revertCommands"]), (True, "on", [command], None, []))
        # The running value says nothing about the persistent one: the change still runs.
        result, run = self.fix(se.apply_alert_fix, "setsebool -P virt_use_usb 1", run=self.boolean_run())
        self.assertEqual((result["ok"], run.calls[-1]), (True, [PKEXEC, SETSEBOOL, "-P", "virt_use_usb", "on"]))

    def test_a_session_boolean_that_changes_reverts_in_the_session_too(self):
        result, _ = self.fix(se.preview_alert_fix, "setsebool virt_use_usb 0", run=self.boolean_run())
        self.assertEqual(result["commands"], [f"{PKEXEC} {SETSEBOOL} virt_use_usb off"])
        self.assertEqual(result["revert"],
                         {"action": "set-boolean", "name": "virt_use_usb", "value": "on", "scope": "session"})
        self.assertEqual(result["revertCommands"], [f"{PKEXEC} {SETSEBOOL} virt_use_usb on"])
        result, run = self.fix(se.apply_alert_fix, "setsebool virt_use_usb 0", run=self.boolean_run())
        self.assertEqual((result["ok"], run.calls[-1]), (True, [PKEXEC, SETSEBOOL, "virt_use_usb", "off"]))

    def test_each_rule_fix_carries_its_way_back(self):
        regex = se.fcontext_regex(PATTERN)
        for suggestion, revert, revert_argvs in (
                (RESTORECON_FIX, None, []),
                (FCONTEXT_FIX, {"action": "remove-context", "pattern": PATTERN},
                 [[PKEXEC, SEMANAGE, "fcontext", "-d", regex], [PKEXEC, RESTORECON, "-R", BASE]]),
                (PORT_FIX, {"action": "remove-port", "protocol": "tcp", "port": "8080"},
                 [[PKEXEC, SEMANAGE, "port", "-d", "-p", "tcp", "8080"]])):
            for function in (se.preview_alert_fix, se.apply_alert_fix):
                with self.subTest(suggestion=suggestion, function=function.__name__):
                    result, _ = self.fix(function, suggestion)
                    self.assertEqual((result["revert"], result["revertCommands"]),
                                     (revert, [shlex.join(argv) for argv in revert_argvs]))

    def test_a_fix_that_fails_or_stops_half_way_says_what_is_left(self):
        rule = {"action": "set-context", "pattern": PATTERN, "type": HTTPD, "relabelPath": BASE}
        relabel = {"action": "relabel", "path": BASE, "scope": "recursive"}
        failed, late = done(returncode=1), done(timed_out=True)
        for suggestion, writes, key, partial, retry, relabel_retry in (
                (RESTORECON_FIX, [failed], "selinux.relabel_failed", None, None, None),
                (RESTORECON_FIX, [late], "selinux.timeout", None, None, None),
                (PORT_FIX, [failed], "selinux.port_failed", None, None, None),
                (PORT_FIX, [late], "selinux.timeout", None, None, None),
                (FCONTEXT_FIX, [failed], "selinux.context_failed", False, None, None),
                (FCONTEXT_FIX, [late], "selinux.timeout", True, rule, relabel),
                (FCONTEXT_FIX, [done(""), failed], "selinux.relabel_failed", True, relabel, None),
                (FCONTEXT_FIX, [done(""), late], "selinux.timeout", True, relabel, None)):
            with self.subTest(suggestion=suggestion, key=key, writes=len(writes)):
                result, run = self.fix(se.apply_alert_fix, suggestion, run=ScriptedRun(writes=writes))
                self.assertEqual((result["ok"], result["messageKey"], result.get("partial"), result.get("retry"),
                                  result.get("relabelRetry")), (False, key, partial, retry, relabel_retry))
                # Nothing runs after the step that failed.
                self.assertEqual(len(run.privileged()), len(writes))
        for write, key in ((done(returncode=126), "selinux.apply_failed"), (late, "selinux.timeout")):
            with self.subTest(suggestion=BOOLEAN_FIX, key=key):
                result, _ = self.fix(se.apply_alert_fix, BOOLEAN_FIX,
                                     run=runner({GETSEBOOL: done(GETSEBOOL_NORMAL), PKEXEC: write}))
                self.assertEqual((result["ok"], result["messageKey"], result["previousValue"]), (False, key, "on"))

    def test_each_fix_runs_in_a_transient_unit_with_the_session_it_was_given(self):
        session = {"XDG_RUNTIME_DIR": "/run/user/4242",
                   "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/4242/bus"}
        binaries = {**ALERT_BINARIES, "systemd_run": SYSTEMD_RUN}
        regex = se.fcontext_regex(PATTERN)
        for suggestion, argvs in (
                (BOOLEAN_FIX, [[PKEXEC, SETSEBOOL, "-P", "virt_use_usb", "off"]]),
                (RESTORECON_FIX, [[PKEXEC, RESTORECON, BASE]]),
                (FCONTEXT_FIX, [[PKEXEC, SEMANAGE, "fcontext", "-a", "-t", HTTPD, regex],
                                [PKEXEC, RESTORECON, "-R", BASE]]),
                (PORT_FIX, [[PKEXEC, SEMANAGE, "port", "-a", "-t", "http_port_t", "-p", "tcp", "8080"]])):
            run = (runner({GETSEBOOL: done(GETSEBOOL_NORMAL), SYSTEMD_RUN: done("")})
                   if suggestion == BOOLEAN_FIX else ScriptedRun())
            lists = NO_PORTS if suggestion == PORT_FIX else {}
            with self.subTest(suggestion=suggestion):
                result = se.apply_alert_fix("false", suggestion, binaries=binaries, run=run, readers=readers(),
                                            env=session, **lists, **USER)
                self.assertTrue(result["ok"])
                wrapped = [(call, options) for call, options in zip(run.calls, run.options)
                           if call[0] == SYSTEMD_RUN]
                self.assertEqual([call[call.index("--") + 1:] for call, _ in wrapped], argvs)
                for call, options in wrapped:
                    for name, value in session.items():
                        self.assertIn(f"--setenv={name}={value}", call)
                        self.assertEqual(options["env"][name], value)


class SetEnforcingTests(unittest.TestCase):
    def call(self, function, mode="Permissive\n", writes=(), binaries=ALERT_BINARIES):
        run = ScriptedRun(mode, writes)
        return function(binaries=binaries, run=run, **USER), run

    def test_the_argv_is_fixed(self):
        self.assertEqual(se.build_set_enforcing(ALERT_BINARIES), ENFORCE)
        self.assertEqual(se.build_set_enforcing({"pkexec": PKEXEC, "setenforce": "/usr/bin/setenforce"}),
                         [PKEXEC, "/usr/bin/setenforce", "1"])
        for binaries in ({}, None, {"pkexec": PKEXEC}, {"setenforce": SETENFORCE},
                         {"pkexec": PKEXEC, "setenforce": "/tmp/setenforce"},  # noqa: S108 - rejected path
                         {"pkexec": "/tmp/pkexec", "setenforce": SETENFORCE}):  # noqa: S108 - rejected path
            with self.subTest(binaries=binaries), self.assertRaises(se.SelinuxError) as raised:
                se.build_set_enforcing(binaries)
            self.assertEqual(str(raised.exception), "selinux.privilege_unavailable")

    def test_from_permissive_it_previews_and_then_runs_that_argv(self):
        result, run = self.call(se.preview_set_enforcing)
        self.assertEqual(result, {"ok": True, "messageKey": "", "command": shlex.join(ENFORCE)})
        self.assertEqual(run.calls, [[GETENFORCE]])
        result, run = self.call(se.set_enforcing)
        self.assertEqual(result, {"ok": True, "messageKey": "selinux.enforcing_applied",
                                  "command": shlex.join(ENFORCE)})
        self.assertEqual(run.calls, [[GETENFORCE], ENFORCE])
        self.assertEqual(run.options[1], {"timeout": se.SESSION_TIMEOUT_SECONDS})

    def test_any_other_state_runs_nothing_privileged(self):
        for mode, key in (("Enforcing\n", "selinux.enforcing_unchanged"),
                          ("Disabled\n", "selinux.preflight.disabled"),
                          ("nonsense\n", "selinux.preflight.read_failed"),
                          (done(returncode=1), "selinux.preflight.read_failed")):
            for function in (se.preview_set_enforcing, se.set_enforcing):
                run = ScriptedRun(mode)
                with self.subTest(mode=mode, function=function.__name__):
                    with self.assertRaises(se.SelinuxError) as raised:
                        function(binaries=ALERT_BINARIES, run=run, **USER)
                    self.assertEqual(str(raised.exception), key)
                    self.assertEqual(run.privileged(), [])

    def test_root_is_refused_before_the_mode_is_read(self):
        for function in (se.preview_set_enforcing, se.set_enforcing):
            for euid in (0, lambda: 0):
                with self.subTest(function=function.__name__), self.assertRaises(se.SelinuxError) as raised:
                    function(binaries=ALERT_BINARIES, run=no_run, euid=euid)
                self.assertEqual(str(raised.exception), "selinux.root_unsupported")

    def test_failures_and_the_transport_wrapper(self):
        for write, key in ((done(returncode=126), "selinux.mode_failed"), (done(os_error=True), "selinux.mode_failed"),
                           (done(timed_out=True), "selinux.timeout")):
            with self.subTest(key=key):
                result, _ = self.call(se.set_enforcing, writes=[write])
                self.assertEqual(result, {"ok": False, "messageKey": key, "command": shlex.join(ENFORCE)})
        result, run = self.call(se.set_enforcing, binaries={**ALERT_BINARIES, "systemd_run": SYSTEMD_RUN})
        self.assertEqual(run.calls[-1][0], SYSTEMD_RUN)
        self.assertEqual(run.calls[-1][-4:], ["--", *ENFORCE])
        self.assertEqual(result["command"], shlex.join(ENFORCE))


class DelicateBooleanTests(unittest.TestCase):
    """Booleans that need their own warning, and the ones that are never saved permanently (#291)."""

    SESSION_ONLY = ("secure_mode_policyload", "secure_mode_insmod")
    DELICATE = SESSION_ONLY + ("secure_mode", "deny_execmem", "domain_kernel_load_modules",
                               "selinuxuser_execheap", "selinuxuser_execmod", "selinuxuser_execstack",
                               "deny_ptrace", "mmap_low_allowed", "ssh_sysadm_login", "xdm_sysadm_login")
    # The warning each one carries: the closed list is exactly this.
    WARNINGS: ClassVar[dict[str, str]] = {
        "secure_mode_policyload": "selinux.warn.policyload", "secure_mode_insmod": "selinux.warn.insmod",
        "secure_mode": "selinux.warn.secure_mode", "deny_execmem": "selinux.warn.deny_execmem",
        "domain_kernel_load_modules": "selinux.warn.kernel_modules",
        "selinuxuser_execheap": "selinux.warn.exec_heap", "selinuxuser_execmod": "selinux.warn.exec_memory",
        "selinuxuser_execstack": "selinux.warn.exec_memory", "deny_ptrace": "selinux.warn.ptrace",
        "mmap_low_allowed": "selinux.warn.mmap_low", "ssh_sysadm_login": "selinux.warn.ssh_sysadm_login",
        "xdm_sysadm_login": "selinux.warn.xdm_sysadm_login"}

    def test_the_closed_list_is_exactly_the_documented_one(self):
        self.assertEqual({name: key for name, (key, _) in se.DELICATE_BOOLEANS.items()}, self.WARNINGS)
        self.assertEqual(set(self.DELICATE), set(self.WARNINGS))
        self.assertEqual(set(se.WARNING_KEYS), set(self.WARNINGS.values()))
        self.assertEqual({name for name, (_, saved) in se.DELICATE_BOOLEANS.items() if not saved},
                         set(self.SESSION_ONLY))
        # `allow_ptrace` does not exist in the policy: the boolean is `deny_ptrace`.
        self.assertNotIn("allow_ptrace", se.DELICATE_BOOLEANS)
        docs = (ROOT / "docs/SELINUX.md").read_text()
        for name in self.DELICATE:
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", docs)

    def outputs(self, value="off"):
        listed = "".join(f"{name} --> {value}\n" for name in (*self.DELICATE, "virt_use_usb"))
        return {GETSEBOOL: done(listed), PKEXEC: done("")}

    def call(self, function, name, value, scope, current="off"):
        run = counted(self.outputs(current))
        return function(name, value, scope, binaries=WRITE_BINARIES, run=run, **USER), run

    def test_turning_a_delicate_boolean_on_has_its_own_warning(self):
        for name in self.DELICATE:
            with self.subTest(name=name):
                result, _ = self.call(se.preview_boolean, name, "on", "session")
                self.assertTrue(result["ok"])
                self.assertEqual(result["warningKey"], self.WARNINGS[name])

    def test_turning_it_off_or_changing_another_boolean_has_no_warning(self):
        for name in self.DELICATE:
            with self.subTest(name=name):
                result, _ = self.call(se.preview_boolean, name, "off", "session", current="on")
                self.assertNotIn("warningKey", result)
        result, _ = self.call(se.preview_boolean, "virt_use_usb", "on", "permanent")
        self.assertNotIn("warningKey", result)

    def test_the_ones_that_lock_the_system_are_never_saved_permanently(self):
        for name in self.SESSION_ONLY:
            for function in (se.preview_boolean, se.set_boolean):
                with self.subTest(name=name, function=function.__name__):
                    run = counted(self.outputs())
                    with self.assertRaises(se.SelinuxError) as raised:
                        function(name, "on", "permanent", binaries=WRITE_BINARIES, run=run, **USER)
                    self.assertEqual(str(raised.exception), "selinux.boolean_session_only")
                    self.assertEqual(run.calls, [[GETSEBOOL, "-a"]])
            with self.subTest(name=name, scope="session"):
                result, run = self.call(se.set_boolean, name, "on", "session")
                self.assertEqual((result["ok"], run.calls[-1]), (True, [PKEXEC, SETSEBOOL, name, "on"]))
            with self.subTest(name=name, value="off"):
                result, run = self.call(se.set_boolean, name, "off", "permanent", current="on")
                self.assertEqual((result["ok"], run.calls[-1]), (True, [PKEXEC, SETSEBOOL, "-P", name, "off"]))
        # The other delicate ones can be saved, with their warning.
        result, _ = self.call(se.preview_boolean, "selinuxuser_execheap", "on", "permanent")
        self.assertTrue(result["ok"] and result["warningKey"])

    def test_an_alert_fix_cannot_save_it_permanently_and_offers_no_impossible_revert(self):
        run = counted(self.outputs())
        for function in (se.preview_alert_fix, se.apply_alert_fix):
            with self.subTest(function=function.__name__), self.assertRaises(se.SelinuxError) as raised:
                function("false", "setsebool -P secure_mode_policyload 1", binaries=ALERT_BINARIES, run=run,
                         readers=readers(), **USER)
            self.assertEqual(str(raised.exception), "selinux.alert_not_applicable")
        self.assertEqual(run.calls, [])
        result = se.preview_alert_fix("false", "setsebool -P secure_mode_policyload 0", binaries=ALERT_BINARIES,
                                      run=counted(self.outputs("on")), readers=readers(), **USER)
        self.assertEqual((result["ok"], result["revert"], result["revertCommands"]), (True, None, []))
        # Until restart, `policyload` on locks the booleans: going back would always fail.
        result = se.preview_alert_fix("false", "setsebool secure_mode_policyload 1", binaries=ALERT_BINARIES,
                                      run=counted(self.outputs()), readers=readers(), **USER)
        self.assertEqual((result["ok"], result["revert"], result["revertCommands"]), (True, None, []))
        self.assertIn(result["warningKey"], se.WARNING_KEYS)
        # `insmod` does not lock them: its session change can still be undone.
        result = se.preview_alert_fix("false", "setsebool secure_mode_insmod 1", binaries=ALERT_BINARIES,
                                      run=counted(self.outputs()), readers=readers(), **USER)
        self.assertEqual(result["revert"], {"action": "set-boolean", "name": "secure_mode_insmod",
                                            "value": "off", "scope": "session"})
        result = se.preview_alert_fix("false", "setsebool -P selinuxuser_execheap 1", binaries=ALERT_BINARIES,
                                      run=counted(self.outputs()), readers=readers(), **USER)
        self.assertIn(result["warningKey"], se.WARNING_KEYS)

    def test_a_change_that_cannot_be_undone_says_so_to_the_page(self):
        result, _ = self.call(se.set_boolean, "secure_mode_policyload", "on", "session")
        self.assertEqual((result["ok"], result["canRevert"]), (True, False))
        # Saved off while it was on: the way back would be a permanent `on`, which is refused.
        result, _ = self.call(se.set_boolean, "secure_mode_insmod", "off", "permanent", current="on")
        self.assertEqual((result["ok"], result["canRevert"]), (True, False))
        for name, value, scope, current in (("secure_mode_insmod", "on", "session", "off"),
                                            ("secure_mode_policyload", "off", "session", "on"),
                                            ("selinuxuser_execheap", "on", "permanent", "off"),
                                            ("virt_use_usb", "on", "permanent", "off")):
            with self.subTest(name=name):
                result, _ = self.call(se.set_boolean, name, value, scope, current=current)
                self.assertTrue(result["ok"])
                self.assertNotIn("canRevert", result)
        # The page only offers the way back when the bridge does not say otherwise.
        service = (ROOT / "shell/core/SelinuxService.qml").read_text()
        self.assertIn("parsed.canRevert !== false", service)
        # The bridge JSON documented for the page names both keys, and not that the way back is always offered.
        # The line breaks of the paragraphs are not part of what is compared.
        docs = " ".join((ROOT / "docs/SELINUX.md").read_text().split())
        self.assertIn("`warningKey` (solo en `preview-boolean` y `preview-apply-alert-fix`", docs)
        self.assertIn("`canRevert` aparece únicamente como `false` en `set-boolean` (y en `apply-alert-fix`,", docs)
        self.assertIn("La página de avisos no lee `canRevert`:", docs)
        self.assertIn("omite «Revertir» porque `preview-apply-alert-fix` ya devuelve `revert: null`", docs)
        self.assertIn("añade `warningKey`", docs)
        self.assertIn("puede devolver `canRevert: false`", docs)
        self.assertNotIn("se ofrece siempre", docs)

    def test_the_warnings_exist_in_both_catalogs(self):
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text())
            for key in se.WARNING_KEYS:
                with self.subTest(language=language, key=key):
                    self.assertTrue(catalog.get(key, "").strip())


class AlertBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("swayshell_selinux_cli_alerts", ROOT / "shell/core/selinux_cli.py")
        cls.cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cli)

    def call(self, arguments, run, **options):
        options.setdefault("binaries", ALERT_BINARIES)
        return self.cli.main(arguments, run=run, euid=lambda: 1000, **options)

    def test_alerts_answer_json_and_their_errors(self):
        run = runner({SEALERT: done(alert_output("# " + PORT_FIX)), GETSEBOOL: done(GETSEBOOL_NORMAL)})
        result = self.call(["alerts"], run)
        self.assertEqual((result["ok"], result["total"]), (True, 1))
        self.assertEqual(json.loads(json.dumps(result)), result)
        self.assertEqual(self.call(["alerts"], runner({SEALERT: done("nonsense")})),
                         {"ok": False, "messageKey": "selinux.alerts_unreadable"})
        self.assertEqual(self.call(["alerts"], no_run, binaries=CONTEXT_BINARIES)["installHint"],
                         "sudo dnf install setroubleshoot-server")

    def test_the_fix_and_the_return_to_enforcing(self):
        for action, privileged in (("preview-apply-alert-fix", 0), ("apply-alert-fix", 1)):
            run = ScriptedRun()
            result = self.call([action, "false", PORT_FIX, "[]", "[]"], run, readers=readers())
            self.assertEqual((result["ok"], result["operation"], len(run.privileged())), (True, "port", privileged))
            run = ScriptedRun()
            self.assertEqual(self.call([action, "false", PORT_FIX], run, readers=readers()),
                             {"ok": False, "messageKey": "selinux.preflight.ports_not_loaded"})
            self.assertEqual(run.privileged(), [])
        for action, privileged in (("preview-set-enforcing", []), ("set-enforcing", [ENFORCE])):
            run = ScriptedRun("Permissive\n")
            self.assertTrue(self.call([action], run)["ok"])
            self.assertEqual(run.privileged(), privileged)
        self.assertEqual(self.call(["set-enforcing"], ScriptedRun()),
                         {"ok": False, "messageKey": "selinux.enforcing_unchanged"})

    def test_the_port_lists_are_refused_for_a_fix_that_is_not_a_port(self):
        for action in ("preview-apply-alert-fix", "apply-alert-fix"):
            for suggestion in (BOOLEAN_FIX, RESTORECON_FIX, FCONTEXT_FIX):
                for lists in (["[]", "[]"], ['[{"type":"http_port_t","protocol":"tcp","port":"80"}]', "[]"]):
                    with self.subTest(action=action, suggestion=suggestion[:20], lists=len(lists[0])):
                        self.assertEqual(self.call([action, "false", suggestion, *lists], no_run),
                                         {"ok": False, "messageKey": "selinux.action_invalid"})

    def test_no_other_argument_shape_runs_anything(self):
        for arguments in (["alerts", "-a"], ["set-enforcing", "0"], ["set-enforcing", "1"],
                          ["preview-set-enforcing", "1"], ["apply-alert-fix"], ["apply-alert-fix", "false"],
                          ["apply-alert-fix", "false", PORT_FIX, "x"], ["preview-apply-alert-fix"],
                          ["preview-apply-alert-fix", "false"], ["preview-apply-alert-fix", "false", PORT_FIX, "x"],
                          ["set-permissive"]):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.call(arguments, no_run), {"ok": False, "messageKey": "selinux.action_invalid"})
        self.assertTrue({"alerts", "apply-alert-fix", "set-enforcing"}.isdisjoint(self.cli.TERMINAL_ACTIONS))


if __name__ == "__main__":
    unittest.main()
