"""A deadline on a privileged command must reach the transient unit, not only its client (#288).

Fake runners only: nothing is executed and no privilege is used.
"""

import io
import json
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))

import security  # noqa: E402
from swayshell import firewall as fw  # noqa: E402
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
    def run_action(self, action, args, outcome):
        calls = []

        def runner(argv, timeout=15):
            calls.append(list(argv))
            if argv[0] == SYSTEMD_RUN:
                return outcome
            if argv[-1] == "--state":
                return fw.CommandResult(0, "running\n")
            if argv[-1] in ("--get-default-zone", "--get-zones"):
                return fw.CommandResult(0, "public\n")
            return fw.CommandResult(0, "public\n  interfaces: \n  services: \n  ports: \n")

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

    def test_a_root_child_that_refuses_the_kill_is_a_timeout_not_a_failure(self):
        # Without systemd-run, subprocess.run's own kill of a setuid process raises EPERM (no filename).
        with patch.object(fw.subprocess, "run", side_effect=PermissionError(1, "Operation not permitted")):
            result = fw.run_argv([PKEXEC, "/usr/bin/ufw", "enable"], timeout=1)
        self.assertEqual((result.returncode, result.os_error), (-1, False))
        # A program that cannot be executed is still a failure.
        refused = PermissionError(13, "Permission denied", PKEXEC)
        with patch.object(fw.subprocess, "run", side_effect=refused):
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
        for outcome in (se.CommandResult(-1, timed_out=True), se.CommandResult(-1, truncated=True)):
            with self.subTest(timed_out=outcome.timed_out):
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
                for key in ("selinux.timeout", "firewall.timeout_uncertain", "security.uncertain"):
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

    def test_a_stop_that_fails_does_not_hide_the_uncertain_result(self):
        for error in (OSError("missing"), subprocess.TimeoutExpired("systemctl", 10)):
            def runner(args, **kwargs):
                if args[0] == SYSTEMD_RUN:
                    raise subprocess.TimeoutExpired(args, kwargs["timeout"])
                raise error

            with self.subTest(error=type(error).__name__), patch("sys.stderr", new_callable=io.StringIO) as log:
                self.assertEqual(security.change("disable", "", "", runner=runner, state=self.STATE),
                                 "security.uncertain")
                # The failed stop is not swallowed: it names the unit.
                self.assertRegex(log.getvalue(), r"swayshell-priv-[0-9a-f]{16}\.service: " + type(error).__name__)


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
