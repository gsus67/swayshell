"""A deadline on a privileged command must reach the transient unit, not only its client (#288).

Fake runners only: nothing is executed and no privilege is used.
"""

import io
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))

import security  # noqa: E402
from swayshell import firewall as fw  # noqa: E402
from swayshell import firewalld_dbus  # noqa: E402
from swayshell import privileged_unit  # noqa: E402
from swayshell import selinux as se  # noqa: E402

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
    EMPTY = "public\n  interfaces: \n  services: \n  ports: \n"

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
        client.get_active_zones.side_effect = fw.FirewalldDBusError("unavailable")
        # Some read-back paths build their own client: it must never reach the real system bus.
        with patch.object(fw, "FirewalldClient", return_value=client):
            state = fw.perform_action(action, args, binaries=BINS, runner=runner, dbus_client=client)
        return state, calls

    def test_each_write_that_times_out_stops_its_unit_reads_again_and_is_uncertain(self):
        for action, args in (("save-permanent", []),
                             ("add-port", ["80", "tcp", "public", "--permanent"]),
                             ("set-interface", ["eth0", "public", "--permanent"])):
            with self.subTest(action=action):
                state, calls = self.run_action(action, args, fw.CommandResult(-1, "", "timeout"))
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
            return fw.CommandResult(-1, "", "timeout")

        status = fw.read_status(privileged=True, binaries={**BINS, "firewall_cmd": "", "ufw": "/usr/bin/ufw"},
                                runner=runner)
        read = next(call for call in calls if call[0] == SYSTEMD_RUN)
        self.assert_bounded_unit(read, 60)
        self.assert_stopped(calls, read)
        self.assertEqual(status["messageKey"], "firewall.timeout")

    def test_two_launches_never_share_a_unit_name(self):
        argv = [PKEXEC, "/usr/bin/firewall-cmd", "--runtime-to-permanent"]
        names = {unit_of(fw.wrap_privileged_argv(argv, BINS, env={})) for _ in range(5)}
        self.assertEqual(len(names), 5)

    def test_a_timed_out_permanent_rule_that_the_reread_confirms_is_reported_as_done(self):
        # The documented exception: both copies show the change, so nothing uncertain is left.
        listed = "public\n  interfaces: \n  services: \n  ports: 80/tcp\n"
        timeout = fw.CommandResult(-1, "", "timeout")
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
                                      "import os, signal; signal.signal(signal.SIGINT, signal.SIG_DFL); "
                                      f"os.kill(os.getpid(), signal.{name})"])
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
        # A program that cannot be executed is a failure, not a deadline.
        refused = PermissionError(13, "Permission denied", PKEXEC)
        with patch.object(fw.subprocess, "Popen", side_effect=refused):
            result = fw.run_argv([PKEXEC], timeout=1)
        self.assertEqual((result.returncode, result.os_error), (-2, True))


class SelinuxTimeoutTests(UnitAssertions):
    BINARIES = {"pkexec": PKEXEC, "setenforce": "/usr/sbin/setenforce", "systemd_run": SYSTEMD_RUN}
    BUS = {"XDG_RUNTIME_DIR": "/run/user/1000", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}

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
    STATE = {"user": "alice", "sessions": ["sway.desktop"], "canEnable": True}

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
            def runner(args, **kwargs):
                if args[0] == SYSTEMD_RUN:
                    raise subprocess.TimeoutExpired(args, kwargs["timeout"])
                raise error

            with self.subTest(error=type(error).__name__), patch("sys.stderr", new_callable=io.StringIO) as log, \
                    patch.object(privileged_unit.syslog, "syslog"):
                self.assertEqual(security.change("disable", "", "", runner=runner, state=self.STATE),
                                 "security.uncertain")
                # The failed stop is not swallowed: it names the unit.
                self.assertRegex(log.getvalue(), r"swayshell-priv-[0-9a-f]{16}\.service: " + type(error).__name__)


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
        for stopped, reason in (
                (fw.CommandResult(0), None),
                (fw.CommandResult(5), "exit status 5"),
                (fw.CommandResult(-1, "", "timeout"), "timed out"),
                (fw.CommandResult(-1, interrupted=True), "interrupted"),
                (fw.CommandResult(-2, "", "missing", os_error=True), "could not run")):
            def runner(argv, timeout=15):
                return fw.CommandResult(-1, "", "timeout") if argv[0] == SYSTEMD_RUN else stopped

            with self.subTest(reason=reason):
                lines = self.traced(lambda: fw._run_privileged(
                    runner, [PKEXEC, "/usr/bin/ufw", "enable"], BINS, no_new_privs=False))
                self.assert_trace(lines, reason)

    def test_selinux_names_the_unit_and_the_reason(self):
        binaries, bus = SelinuxTimeoutTests.BINARIES, SelinuxTimeoutTests.BUS
        for stopped, reason in (
                (se.CommandResult(0), None),
                (se.CommandResult(5), "exit status 5"),
                (se.CommandResult(-1, timed_out=True), "timed out"),
                (se.CommandResult(-1, interrupted=True), "interrupted"),
                (se.CommandResult(-2, os_error=True), "could not run")):
            def run(argv, **kwargs):
                return se.CommandResult(-1, timed_out=True) if argv[0] == SYSTEMD_RUN else stopped

            with self.subTest(reason=reason):
                lines = self.traced(lambda: se._launch(
                    [PKEXEC, "/usr/sbin/setenforce", "1"], 75, binaries, bus, run))
                self.assert_trace(lines, reason)

    def test_autologin_names_the_unit_and_the_reason(self):
        for returncode, reason in ((0, None), (5, "exit status 5")):
            def runner(args, **kwargs):
                if args[0] == SYSTEMD_RUN:
                    raise subprocess.TimeoutExpired(args, kwargs["timeout"])
                return SimpleNamespace(returncode=returncode)

            with self.subTest(reason=reason):
                lines = self.traced(lambda: security.change(
                    "disable", "", "", runner=runner, state=AutologinTimeoutTests.STATE))
                self.assert_trace(lines, reason)


class UiDeadlineTests(unittest.TestCase):
    """The interface waits for the helper, which after its own limit may still be stopping the unit."""

    STOP_MS = privileged_unit.STOP_CLIENT_SECONDS * 1000

    def read(self, name):
        return (ROOT / "shell/core" / name).read_text(encoding="utf-8")

    def test_firewall_deadlines_include_the_stop(self):
        found = re.search(r'deadline\.interval = args\.includes\("--permanent"\) \? (\d+) : privileged \? (\d+) : ',
                          self.read("FirewallService.qml"))
        self.assertIsNotNone(found)
        self.assertEqual((int(found.group(1)), int(found.group(2))),
                         (160000 + self.STOP_MS, 75000 + self.STOP_MS))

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
                self.assertEqual(int(found.group(1)), base + self.STOP_MS)


if __name__ == "__main__":
    unittest.main()
