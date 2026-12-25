"""A deadline on a privileged command must reach the transient unit, not only its client (#288).

No privilege is used and no unit is started or stopped: privileged commands go to fake runners. The
only real processes are short unprivileged Python children that exercise `run_argv`. The journal is
replaced, so the tests leave nothing in it.
"""

import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

import security
from swayshell import firewall as fw
from swayshell import firewalld_dbus, privileged_unit
from swayshell import selinux as se

SYSTEMD_RUN = "/usr/bin/systemd-run"
SYSTEMCTL = "/usr/bin/systemctl"
PKEXEC = "/usr/bin/pkexec"
BINS = {"firewall_cmd": "/usr/bin/firewall-cmd", "ufw": "", "pkexec": PKEXEC, "systemctl": SYSTEMCTL,
        "systemd_run": SYSTEMD_RUN, "foot": ""}


def unit_of(call):
    head = call[:call.index("--")]
    names = [item[len("--unit="):] for item in head if item.startswith("--unit=")]
    if len(names) != 1:
        raise AssertionError(call)
    return names[0]


class UnitAssertions(unittest.TestCase):
    def setUp(self):
        # A failed stop writes to the journal: a test must never add lines to the real one.
        journal = patch.object(privileged_unit.syslog, "syslog")
        self.journal = journal.start()
        self.addCleanup(journal.stop)

    def assert_bounded_unit(self, call, timeout):
        head = call[:call.index("--")]
        self.assertRegex(unit_of(call), r"\Aswayshell-priv-[0-9a-f]{16}\.service\Z")
        self.assertIn("RuntimeMaxSec=" + str(timeout + 5), head)
        self.assertIn("TimeoutStopSec=5", head)

    def assert_stopped(self, calls, call):
        stop = [SYSTEMCTL, "--user", "stop", unit_of(call)]
        self.assertIn(stop, calls)
        self.assertGreater(calls.index(stop), calls.index(call))


class FirewallTimeoutTests(UnitAssertions):
    # A zone of the listing starts with its target: without it the line is not a header.
    EMPTY = "public\n  target: default\n  interfaces: \n  services: \n  ports: \n"

    def run_action(self, action, args, outcome, running=EMPTY, permanent=EMPTY):
        calls = []

        def runner(argv, timeout=15):
            calls.append(list(argv))
            if argv[0] == SYSTEMD_RUN:
                return outcome
            if argv[-1] == "--state":
                return fw.CommandResult(0, "running\n")
            if argv[-1] in ("--get-default-zone", "--get-zones"):
                return fw.CommandResult(0, "public\n")
            return fw.CommandResult(0, permanent if "--permanent" in argv else running)

        client = Mock()
        client.get_default_zone.return_value = "public"
        reads = []

        def active_zones():
            # The zones in use are read once before a save; the read-back afterwards finds the bus gone.
            if action == "save-permanent" and not reads:
                reads.append(1)
                return {}
            raise fw.FirewalldDBusError("unavailable")

        client.get_active_zones.side_effect = active_zones
        client.get_zone_settings.return_value = {"target": "default"}
        # Some read-back paths build their own client: it must never reach the real system bus.
        with patch.object(fw, "FirewalldClient", return_value=client):
            state = fw.perform_action(action, args, binaries=BINS, runner=runner, dbus_client=client)
        return state, calls

    def test_each_write_that_times_out_stops_its_unit_reads_again_and_is_uncertain(self):
        for action, args in (("save-permanent", []),
                             ("add-port", ["80", "tcp", "public", "--permanent"]),
                             ("set-interface", ["eth0", "public", "--permanent"])):
            with self.subTest(action=action):
                state, calls = self.run_action(action, args, fw.CommandResult(-1, "", "timeout", timed_out=True))
                write = next(call for call in calls if call[0] == SYSTEMD_RUN)
                self.assert_bounded_unit(write, 60)
                self.assert_stopped(calls, write)
                # The state is read again after the unit was stopped.
                stopped_at = calls.index([SYSTEMCTL, "--user", "stop", unit_of(write)])
                self.assertGreater(len(calls), stopped_at + 1)
                self.assertFalse(state["ok"])
                self.assertEqual(state["messageKey"], "firewall.timeout_uncertain")

    def test_a_write_that_finishes_stops_nothing(self):
        for outcome in (fw.CommandResult(0), fw.CommandResult(1), fw.CommandResult(-2, "", "x", os_error=True)):
            with self.subTest(returncode=outcome.returncode):
                _, calls = self.run_action("save-permanent", [], outcome)
                self.assertFalse([call for call in calls if call[:3] == [SYSTEMCTL, "--user", "stop"]])

    def test_a_privileged_read_that_times_out_stops_its_unit_but_changes_nothing(self):
        calls = []

        def runner(argv, timeout=15):
            calls.append(list(argv))
            if argv[:3] == [SYSTEMCTL, "--user", "stop"]:
                return fw.CommandResult(0)
            return fw.CommandResult(-1, "", "timeout", timed_out=True)

        status = fw.read_status(privileged=True, binaries={**BINS, "firewall_cmd": "", "ufw": "/usr/bin/ufw"},
                                runner=runner)
        read = next(call for call in calls if call[0] == SYSTEMD_RUN)
        self.assert_bounded_unit(read, 60)
        self.assert_stopped(calls, read)
        self.assertEqual(status["messageKey"], "firewall.timeout")
        self.journal.assert_not_called()

    def test_two_launches_never_share_a_unit_name(self):
        argv = [PKEXEC, "/usr/bin/firewall-cmd", "--runtime-to-permanent"]
        names = {unit_of(fw.wrap_privileged_argv(argv, BINS, env={})) for _ in range(5)}
        self.assertEqual(len(names), 5)

    def test_a_timed_out_permanent_rule_that_the_reread_confirms_is_reported_as_done(self):
        # The documented exception: both copies show the change, so nothing uncertain is left.
        listed = "public\n  target: default\n  interfaces: \n  services: \n  ports: 80/tcp\n"
        timeout = fw.CommandResult(-1, "", "timeout", timed_out=True)
        for action, args, copy, key in (
                ("add-port", ["80", "tcp", "public", "--permanent"], listed, "firewall.rule_added"),
                ("remove-port", ["80/tcp", "public", "--permanent"], self.EMPTY, "firewall.rule_removed")):
            with self.subTest(action=action):
                state, calls = self.run_action(action, args, timeout, running=copy, permanent=copy)
                self.assert_stopped(calls, next(call for call in calls if call[0] == SYSTEMD_RUN))
                self.assertEqual((state["ok"], state["messageKey"]), (True, key))
        # Confirmed in the running configuration only: still uncertain.
        state, _ = self.run_action("add-port", ["80", "tcp", "public", "--permanent"], timeout, running=listed)
        self.assertEqual((state["ok"], state["messageKey"]), (False, "firewall.timeout_uncertain"))
        for name in ("docs/FIREWALL.md", "CHANGELOG.md"):
            with self.subTest(document=name):
                self.assertIn("salvo que la relectura confirme la regla",
                              " ".join((ROOT / name).read_text(encoding="utf-8").split()))

    def test_a_command_ended_by_a_signal_is_uncertain_never_a_plain_failure(self):
        # The signal numbers 1 and 2 must not pass for the codes of "time-out" and "could not run".
        for name in ("SIGHUP", "SIGINT", "SIGKILL"):
            with self.subTest(signal=name):
                result = fw.run_argv([sys.executable, "-I", "-c",
                                      ("import os, signal; signal.signal(signal.SIGINT, signal.SIG_DFL); "
                                       f"os.kill(os.getpid(), signal.{name})")])
                self.assertEqual((result.returncode, result.interrupted, result.os_error), (-1, True, False))
        cut = fw.CommandResult(-1, interrupted=True)
        self.assertEqual(fw._classify_write_failure(cut), "firewall.change_uncertain")
        # A read changed nothing and did not time out: a plain failure.
        self.assertEqual(fw._classify_privileged_failure(cut), "firewall.action_failed")
        for action, args in (("save-permanent", []),
                             ("add-port", ["80", "tcp", "public", "--permanent"]),
                             ("set-interface", ["eth0", "public", "--permanent"])):
            with self.subTest(action=action):
                state, calls = self.run_action(action, args, cut)
                self.assert_stopped(calls, next(call for call in calls if call[0] == SYSTEMD_RUN))
                self.assertEqual((state["ok"], state["messageKey"]), (False, "firewall.change_uncertain"))

    def test_a_command_whose_output_cannot_be_read_is_cut_off_not_timed_out(self):
        child = [sys.executable, "-I", "-c", "pass"]
        with patch.object(fw.subprocess.Popen, "communicate", side_effect=OSError(5, "Input/output error")):
            result = fw.run_argv(child, timeout=5)
        self.assertEqual((result.returncode, result.interrupted, result.os_error, result.stderr), (-1, True, False, ""))
        self.assertEqual(fw._classify_write_failure(result), "firewall.change_uncertain")

    def test_a_bus_client_ended_by_a_signal_fails_a_read_and_leaves_a_write_unknown(self):
        def runner(argv, timeout=15):
            if any("NameHasOwner" in part for part in argv):
                return fw.CommandResult(0, "(true,)\n")
            return fw.CommandResult(-1, interrupted=True)

        client = firewalld_dbus.FirewalldClient(runner=runner, use_gio=False)
        with patch.object(firewalld_dbus, "gdbus_executable", return_value="/usr/bin/gdbus"):
            for call, kind in ((client.get_default_zone, "failed"),
                               (lambda: client.set_default_zone("public"), "timeout")):
                with self.subTest(kind=kind), self.assertRaises(firewalld_dbus.FirewalldDBusError) as raised:
                    call()
                self.assertEqual(raised.exception.kind, kind)

    def test_a_root_child_that_refuses_the_kill_is_not_waited_for(self):
        # Without systemd-run the kill of a setuid process is refused: the deadline must still hold.
        started = []

        class Refuses(subprocess.Popen):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                started.append(self)

            def kill(self):
                raise PermissionError(1, "Operation not permitted")

        child = [sys.executable, "-I", "-c", "import time; time.sleep(20)"]
        try:
            with patch.object(fw.subprocess, "Popen", Refuses):
                began = time.monotonic()
                result = fw.run_argv(child, timeout=0.5)
                elapsed = time.monotonic() - began
        finally:
            for process in started:
                subprocess.Popen.kill(process)
                process.wait(timeout=10)
        self.assertEqual((result.returncode, result.os_error), (-1, False))
        self.assertLess(elapsed, 10)

    def test_run_argv_returns_what_the_command_did_and_reaps_it_on_a_deadline(self):
        done = fw.run_argv([sys.executable, "-I", "-c",
                            "import os, sys; print(os.environ['LC_ALL']); print('bad', file=sys.stderr); sys.exit(3)"])
        self.assertEqual((done.returncode, done.stdout, done.stderr, done.os_error), (3, "C\n", "bad\n", False))
        slow = fw.run_argv([sys.executable, "-I", "-c", "import time; time.sleep(20)"], timeout=0.2)
        self.assertEqual((slow.returncode, slow.stderr, slow.os_error), (-1, "timeout", False))

    def test_run_argv_empties_language_which_gettext_reads_before_lc_all(self):
        # ufw is Python: gettext.find looks at LANGUAGE before LC_ALL, so LANGUAGE=es keeps it in Spanish (#409).
        script = "import os; print(repr(os.environ.get('LANGUAGE'))); print(os.environ['LC_ALL'], os.environ['LANG'])"
        with patch.dict(os.environ, {"LANGUAGE": "es", "LC_ALL": "es_ES.UTF-8", "LANG": "es_ES.UTF-8"}):
            result = fw.run_argv([sys.executable, "-I", "-c", script])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["''", "C C"])

    def test_run_argv_failure_modes_are_not_a_deadline(self):
        # A program that cannot be executed is a failure, not a deadline.
        refused = PermissionError(13, "Permission denied", PKEXEC)
        with patch.object(fw.subprocess, "Popen", side_effect=refused):
            result = fw.run_argv([PKEXEC], timeout=1)
        self.assertEqual((result.returncode, result.os_error), (-2, True))


class SelinuxTimeoutTests(UnitAssertions):
    BINARIES: ClassVar[dict[str, str]] = {
        "pkexec": PKEXEC, "setenforce": "/usr/sbin/setenforce", "systemd_run": SYSTEMD_RUN,
    }
    BUS: ClassVar[dict[str, str]] = {
        "XDG_RUNTIME_DIR": "/run/user/1000", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
    }

    def run_launch(self, outcome, binaries=None):
        calls, options = [], []

        def run(argv, **kwargs):
            calls.append(list(argv))
            options.append(kwargs)
            return outcome if len(calls) == 1 else se.CommandResult(0)

        result = se._launch([PKEXEC, "/usr/sbin/setenforce", "1"], 75, binaries or self.BINARIES, self.BUS, run)
        self.assertIs(result, outcome)
        return calls, options

    def test_a_launch_that_times_out_or_overflows_stops_its_unit(self):
        for flag in ("timed_out", "truncated", "interrupted"):
            outcome = se.CommandResult(-1, **{flag: True})
            with self.subTest(flag=flag):
                calls, options = self.run_launch(outcome)
                self.assertEqual(len(calls), 2)
                self.assert_bounded_unit(calls[0], 75)
                self.assert_stopped(calls, calls[0])
                # systemctl --user needs the bus variables the client had.
                self.assertEqual(options[1]["env"], options[0]["env"])
                self.assertEqual(options[1]["timeout"], 10)

    def test_a_launch_that_finishes_or_is_not_wrapped_stops_nothing(self):
        calls, _ = self.run_launch(se.CommandResult(1))
        self.assertEqual(len(calls), 1)
        calls, _ = self.run_launch(se.CommandResult(-1, timed_out=True), {**self.BINARIES, "systemd_run": ""})
        self.assertEqual(calls, [[PKEXEC, "/usr/sbin/setenforce", "1"]])

    def test_the_timeout_texts_say_the_result_is_uncertain(self):
        for language, words in (("es", "Resultado incierto"), ("en", "Uncertain result")):
            catalog = json.loads((ROOT / "i18n" / (language + ".json")).read_text(encoding="utf-8"))
            with self.subTest(language=language):
                for key in ("selinux.timeout", "selinux.interrupted", "firewall.timeout_uncertain",
                            "security.uncertain"):
                    self.assertIn(words, catalog[key])


class AutologinTimeoutTests(UnitAssertions):
    STATE: ClassVar[dict[str, object]] = {"user": "alice", "sessions": ["sway.desktop"], "canEnable": True}

    def test_a_timeout_stops_the_unit_and_reports_an_uncertain_result(self):
        calls = []

        def runner(args, **kwargs):
            calls.append(list(args))
            if args[0] == SYSTEMD_RUN:
                raise subprocess.TimeoutExpired(args, kwargs["timeout"])
            return SimpleNamespace(returncode=0)

        answer = security.change("enable", "alice", "sway.desktop", runner=runner, state=self.STATE)
        self.assertEqual(answer, "security.uncertain")
        self.assert_bounded_unit(calls[0], 120)
        self.assert_stopped(calls, calls[0])

    def test_a_client_ended_by_a_signal_stops_the_unit_and_is_uncertain(self):
        calls = []

        def runner(args, **kwargs):
            calls.append(list(args))
            return SimpleNamespace(returncode=-9 if args[0] == SYSTEMD_RUN else 0)

        answer = security.change("disable", "", "", runner=runner, state=self.STATE)
        self.assertEqual(answer, "security.uncertain")
        self.assert_stopped(calls, calls[0])

    def test_a_stop_that_fails_does_not_hide_the_uncertain_result(self):
        for error in (OSError("missing"), subprocess.TimeoutExpired("systemctl", 10)):
            def runner(args, *, error=error, **kwargs):
                if args[0] == SYSTEMD_RUN:
                    raise subprocess.TimeoutExpired(args, kwargs["timeout"])
                raise error

            with self.subTest(error=type(error).__name__), patch("sys.stderr", new_callable=io.StringIO) as log:
                self.assertEqual(security.change("disable", "", "", runner=runner, state=self.STATE),
                                 "security.uncertain")
                # The failed stop is not swallowed: it names the unit.
                self.assertRegex(log.getvalue(), r"swayshell-priv-[0-9a-f]{16}\.service: " + type(error).__name__)

    def client(self, calls, killed):
        class Client:
            """A client that starts but whose end cannot be waited for; the stop works."""

            def __init__(self, args, **options):
                self.args, self.returncode = list(args), 0
                calls.append(self.args)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def communicate(self, input=None, timeout=None):
                if self.args[0] == SYSTEMD_RUN:
                    raise OSError(5, "Input/output error")
                return None, None

            def poll(self):
                return self.returncode

            def kill(self):
                killed.append(self.args)

        return Client

    def test_a_client_that_cannot_be_waited_for_is_stopped_and_uncertain(self):
        calls, killed = [], []
        with patch.object(security.subprocess, "Popen", self.client(calls, killed)):
            answer = security.change("disable", "", "", state=self.STATE)
        self.assertEqual(answer, "security.uncertain")
        self.assert_stopped(calls, calls[0])
        self.assertEqual(killed, [calls[0]])
        self.journal.assert_not_called()

    def test_a_client_that_cannot_start_is_a_plain_failure(self):
        with patch.object(security.subprocess, "Popen", side_effect=FileNotFoundError(2, "missing")) as popen:
            answer = security.change("disable", "", "", state=self.STATE)
        self.assertEqual(answer, "security.failed")
        self.assertEqual(popen.call_count, 1)


class BrokenHelperTests(unittest.TestCase):
    """The helpers' last-resort answer: a change that broke halfway may have been made."""

    @staticmethod
    def load(name):
        spec = importlib.util.spec_from_file_location("privileged_timeout_" + name,
                                                      ROOT / "shell/core" / (name + ".py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_a_firewall_change_that_breaks_is_uncertain_and_a_read_fails(self):
        cli = self.load("firewall_cli")
        broken = Mock(side_effect=RuntimeError("boom"))
        with patch.object(cli, "perform_action", broken), patch.object(cli, "read_status", broken), \
                patch.object(cli, "read_activity", broken), patch.object(cli, "preview_action", broken):
            for arguments, key in ((["add-port", "80", "tcp", "public", "--runtime"], "firewall.change_uncertain"),
                                   (["set-enabled", "off"], "firewall.change_uncertain"),
                                   (["save-permanent"], "firewall.change_uncertain"),
                                   ([], "firewall.action_failed"), (["status"], "firewall.action_failed"),
                                   (["status-auth"], "firewall.action_failed"),
                                   (["logs"], "firewall.action_failed"),
                                   (["preview", "firewalld", "public", "save-permanent"], "firewall.action_failed")):
                with self.subTest(arguments=arguments):
                    result = cli.main(arguments)
                    self.assertEqual((result["ok"], result["messageKey"]), (False, key))

    def test_a_selinux_change_that_breaks_is_uncertain_and_a_read_fails(self):
        cli = self.load("selinux_cli")
        broken = Mock(side_effect=RuntimeError("boom"))
        changes = (["set-boolean", "httpd_can_network_connect", "on", "session"], ["set-enforcing"],
                   ["apply-alert-fix", "false", "x"], ["set-context", "/srv/web(/.*)?", "httpd_sys_content_t"],
                   ["set-port", "tcp", "2222", "ssh_port_t"], ["relabel", "/srv/web", "recursive"],
                   ["remove-context", "/srv/web(/.*)?"], ["remove-port", "tcp", "2222"])
        reads = (["summary"], ["preview-set-enforcing"], ["list-file-rules"])
        with patch.dict(cli.READERS, {"summary": broken}), \
                patch.dict(cli.BOOLEAN_ACTIONS, {"set-boolean": broken}), \
                patch.dict(cli.ALERT_ACTIONS, {name: (broken, count) for name, (_, count) in cli.ALERT_ACTIONS.items()}), \
                patch.dict(cli.CONTEXT_ACTIONS, {name: (broken, low, high)
                                                 for name, (_, low, high) in cli.CONTEXT_ACTIONS.items()}):
            for arguments, key in [(item, "selinux.interrupted") for item in changes] \
                    + [(item, "selinux.read_failed") for item in reads]:
                with self.subTest(arguments=arguments):
                    result = cli.main(arguments, euid=lambda: 1000)
                    self.assertEqual((result["ok"], result["messageKey"]), (False, key))


class StopFailureTests(unittest.TestCase):
    """A unit that could not be stopped may still be running: that must leave a trace (#288)."""

    UNIT = r"swayshell-priv-[0-9a-f]{16}\.service"

    def traced(self, launch):
        """Run ``launch`` and return the lines it left on stderr, checking the journal got the same."""
        with patch("sys.stderr", new_callable=io.StringIO) as stderr, \
                patch.object(privileged_unit.syslog, "syslog") as journal:
            launch()
        lines = stderr.getvalue().splitlines()
        self.assertEqual([call.args for call in journal.call_args_list],
                         [(privileged_unit.syslog.LOG_WARNING, line) for line in lines])
        return lines

    def assert_trace(self, lines, reason):
        if reason is None:
            self.assertEqual(lines, [])
            return
        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], r"\ACould not stop " + self.UNIT + ": " + reason + r"\Z")

    def test_the_firewall_names_the_unit_and_the_reason(self):
        # 5 is "unit not loaded": it had already ended and been collected, so nothing is left behind.
        for stopped, reason in (
                (fw.CommandResult(0), None),
                (fw.CommandResult(5), None),
                (fw.CommandResult(1), "exit status 1"),
                (fw.CommandResult(-1, "", "timeout", timed_out=True), "timed out"),
                (fw.CommandResult(-1, "", "Hangup"), "exit status -1"),
                (fw.CommandResult(-1, interrupted=True), "interrupted"),
                (fw.CommandResult(-2, "", "missing", os_error=True), "could not run")):
            def runner(argv, timeout=15, *, stopped=stopped):
                return (fw.CommandResult(-1, "", "timeout", timed_out=True) if argv[0] == SYSTEMD_RUN
                        else stopped)

            with self.subTest(reason=reason):
                lines = self.traced(lambda: fw._run_privileged(
                    runner, [PKEXEC, "/usr/bin/ufw", "enable"], BINS, no_new_privs=False))
                self.assert_trace(lines, reason)

    def test_selinux_names_the_unit_and_the_reason(self):
        binaries, bus = SelinuxTimeoutTests.BINARIES, SelinuxTimeoutTests.BUS
        for stopped, reason in (
                (se.CommandResult(0), None),
                (se.CommandResult(5), None),
                (se.CommandResult(1), "exit status 1"),
                (se.CommandResult(-1, timed_out=True), "timed out"),
                (se.CommandResult(-1, interrupted=True), "interrupted"),
                (se.CommandResult(-2, os_error=True), "could not run"),
                # It ran and wrote too much: it did not fail to start.
                (se.CommandResult(-1, truncated=True), "output truncated")):
            def run(argv, *, stopped=stopped, **kwargs):
                return se.CommandResult(-1, timed_out=True) if argv[0] == SYSTEMD_RUN else stopped

            with self.subTest(reason=reason):
                lines = self.traced(lambda: se._launch(
                    [PKEXEC, "/usr/sbin/setenforce", "1"], 75, binaries, bus, run))
                self.assert_trace(lines, reason)

    def test_autologin_names_the_unit_and_the_reason(self):
        for returncode, reason in ((0, None), (5, None), (1, "exit status 1")):
            def runner(args, *, returncode=returncode, **kwargs):
                if args[0] == SYSTEMD_RUN:
                    raise subprocess.TimeoutExpired(args, kwargs["timeout"])
                return SimpleNamespace(returncode=returncode)

            with self.subTest(reason=reason):
                lines = self.traced(lambda: security.change(
                    "disable", "", "", runner=runner, state=AutologinTimeoutTests.STATE))
                self.assert_trace(lines, reason)


class UiDeadlineTests(unittest.TestCase):
    """The SELinux interface waits for the helper, which after its own limit may still be stopping the unit.

    The deadlines of the firewall interface are added up in test_firewall_deadlines.py."""

    # After the deadline the helper reaps the killed client, runs the (bounded) stop and reaps that
    # command: it waits its own KILL_WAIT_SECONDS for both reaps.
    SELINUX_STOP_MS = (2 * se.KILL_WAIT_SECONDS + privileged_unit.STOP_CLIENT_SECONDS) * 1000

    def read(self, name):
        return (ROOT / "shell/core" / name).read_text(encoding="utf-8")

    def test_selinux_deadlines_include_the_stop(self):
        # Each base is the helper's limit plus the margin for its own reads, or that margin alone.
        for name, prop, base in (
                ("SelinuxService.qml", "applySessionTimeoutMs", (se.SESSION_TIMEOUT_SECONDS + 15) * 1000),
                ("SelinuxService.qml", "applyPermanentTimeoutMs", (se.PERMANENT_TIMEOUT_SECONDS + 15) * 1000),
                ("SelinuxService.qml", "actionMarginMs", 15000),
                ("SelinuxContextsService.qml", "marginMs", 10000)):
            with self.subTest(property=prop):
                found = re.search(r"property int " + prop + r": (\d+)", self.read(name))
                self.assertIsNotNone(found)
                self.assertEqual(int(found.group(1)), base + self.SELINUX_STOP_MS)

    def test_the_documented_margin_is_the_real_one(self):
        # The docs must not promise less than the helper may take after its deadline.
        selinux = (ROOT / "docs/SELINUX.md").read_text(encoding="utf-8")
        self.assertIn(f"incluidos los {self.SELINUX_STOP_MS // 1000} s que puede tardar", selinux)


STUB_HELPER = '''import json, os, sys
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "calls.log"), "a") as log:
    log.write(sys.argv[1] + "\\n")
if sys.argv[1] == "add-port":
    ANSWER
print(json.dumps({"ok": True}))
'''

# The change ends without an answer, or with the answer of a helper that read the state itself.
NO_ANSWER = 'sys.stdout.write("not json")\n    sys.exit(1)'
STATE_ANSWER = ('print(json.dumps({"ok": False, "messageKey": "KEY", "backend": "firewalld", '
                '"available": True, "active": True}))\n    sys.exit(0)')

HARNESS = '''import QtQuick
import Quickshell
import qs.core
ShellRoot {
    FirewallService { id: service }
    FirewallView { id: view; firewall: service; width: 500; height: 400 }
    Timer {
        id: driver
        property int ticks: 0
        property bool started: false
        interval: 30; repeat: true; running: true
        onTriggered: {
            ticks++;
            try {
                if (!started) {
                    started = true;
                    // The person opens the activity tab while the change is being resolved.
                    if (!service.run(["add-port", "80", "tcp"], true)) throw new Error("run");
                    view.currentTab = 2;
                    return;
                }
                if (ticks > 300) throw new Error("timeout");
                if (!service.settled || view.activityPending) return;
                if (service.uncertainKey !== "KEY" || !service.messageIsError
                        || service.messageKey !== "KEY")
                    throw new Error("the warning was lost: " + service.messageKey + " / " + service.uncertainKey);
                console.log("FIREWALL_REREAD_OK");
            } catch (error) { console.log("FIREWALL_TEST_FAILED", error); }
            Qt.quit();
        }
    }
}
'''


class UncertainChangeWithActivityTabTests(unittest.TestCase):
    """A change that nobody confirmed keeps its warning, whatever tab is open."""

    def run_harness(self, answer, key):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell"
            core = shell / "core"
            core.mkdir(parents=True)
            for name in ("i18n", "themes"):
                (base / name).symlink_to(ROOT / name)
            for name in ("ui", "icons"):
                (shell / name).symlink_to(ROOT / "shell" / name)
            for entry in (ROOT / "shell/core").iterdir():
                if entry.name != "firewall_cli.py":
                    (core / entry.name).symlink_to(entry)
            (core / "firewall_cli.py").write_text(STUB_HELPER.replace("ANSWER", answer.replace("KEY", key)),
                                                  encoding="utf-8")
            (shell / "shell.qml").write_text(HARNESS.replace("KEY", key), encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "HOME": directory, "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory,
                   "XDG_DATA_HOME": directory}
            result = run_in_group([shutil.which("quickshell"), "-p", str(shell), "--no-color"],
                                  env=env, timeout=30)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("FIREWALL_REREAD_OK", output)
            self.assertNotIn("FIREWALL_TEST_FAILED", output)
            return (core / "calls.log").read_text(encoding="utf-8").split()

    @unittest.skipUnless(shutil.which("quickshell"), "Quickshell required")
    def test_opening_the_activity_tab_during_a_change_does_not_take_the_reread_away(self):
        # The change, the re-read of its state and only then the activity the person asked for.
        self.assertEqual(self.run_harness(NO_ANSWER, "firewall.change_uncertain"),
                         ["add-port", "status", "connections"])

    @unittest.skipUnless(shutil.which("quickshell"), "Quickshell required")
    def test_an_uncertain_answer_that_carries_the_state_keeps_its_warning_too(self):
        # The helper read the state itself (the deadline of its command, or a write nobody confirmed):
        # the interface asks nothing more, and the activity tab does not clear the warning either.
        for key in ("firewall.timeout_uncertain", "firewall.change_uncertain"):
            with self.subTest(key=key):
                self.assertEqual(self.run_harness(STATE_ANSWER, key), ["add-port", "connections"])


class StopArgvTests(unittest.TestCase):
    UNIT = "--unit=swayshell-priv-0123456789abcdef.service"

    def test_only_a_systemd_run_call_of_ours_is_stopped(self):
        stop = [SYSTEMCTL, "--user", "stop", "swayshell-priv-0123456789abcdef.service"]
        self.assertEqual(privileged_unit.stop_argv([SYSTEMD_RUN, "--user", self.UNIT, "--", PKEXEC]), stop)
        for wrapped in ([], [PKEXEC, self.UNIT, "--", "x"], ["/opt/evil/systemd-run", self.UNIT, "--", "x"],
                        [SYSTEMD_RUN, "--user", "--", PKEXEC], [SYSTEMD_RUN, "--", self.UNIT],
                        [SYSTEMD_RUN, "--user", "--unit=other.service", "--", PKEXEC]):
            with self.subTest(wrapped=wrapped):
                self.assertEqual(privileged_unit.stop_argv(wrapped), [])


if __name__ == "__main__":
    unittest.main()
