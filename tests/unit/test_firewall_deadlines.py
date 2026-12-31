"""The interface waits for the helper as long as its slowest path can take (#288).

After the interface's deadline it kills the helper with SIGKILL, which no handler can catch: a helper
that is still reaping a killed client or stopping a transient unit would never get to do it. So the
deadline of a privileged request has to cover everything the helper can do, one slow command after
another, and not only its own limit on the write.

The worst case is added up here from the constants and from the commands the code really runs. Nothing
is executed: every command goes to a recording runner, whose answers are the ones that keep the helper
busy the longest, and the D-Bus calls (which do not go through the runner) are a fake client whose cost
is added from the client's own limits.
"""

import re
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

from swayshell import firewall as fw
from swayshell import firewalld_dbus, privileged_unit

FIREWALL_CMD = "/usr/bin/firewall-cmd"
UFW = "/usr/sbin/ufw"
PKEXEC = "/usr/bin/pkexec"
SYSTEMCTL = "/usr/bin/systemctl"
SYSTEMD_RUN = "/usr/bin/systemd-run"
BINS = {"firewall_cmd": FIREWALL_CMD, "ufw": UFW, "pkexec": PKEXEC, "systemctl": SYSTEMCTL,
        "systemd_run": SYSTEMD_RUN, "foot": ""}

KILL = fw.KILL_WAIT_SECONDS
STOP = privileged_unit.STOP_CLIENT_SECONDS
# What the deadline keeps over the sum: the start of the helper and the jitter of the interface's timer.
MARGIN = 3
# A deadline may exceed the worst case by this much; more would only delay the report of a hang.
EXCESS = 5


def call(timeout):
    """One command that ignores its deadline: it is killed after `timeout` and reaped within KILL."""
    return timeout + KILL


def privileged(timeout):
    """A command in a transient unit that passes its deadline: killed client, then the stop command."""
    return call(timeout) + call(STOP)


DETECT = 3 * call(5)  # `--state`, then the units of firewalld and of ufw
# Every read of the status asks whether the engine's unit starts at boot (`systemctl is-enabled`, #293).
BOOT = call(3)
# The D-Bus calls of one read share a deadline; a gdbus client killed at its end is reaped within KILL.
DBUS_READ = fw.DBUS_READ_SECONDS + KILL
# The read that may ask for the password (#294) waits as long as the privileged command does.
DBUS_READ_PRIVILEGED = fw.DBUS_READ_PRIVILEGED_SECONDS + KILL
# A D-Bus call asks first whether firewalld is on the bus: a read of its own, one second longer through gdbus.
DBUS_OWNER = call(firewalld_dbus.READ_TIMEOUT_SECONDS + 1)
DBUS_WRITE = DBUS_OWNER + call(firewalld_dbus.WRITE_TIMEOUT_SECONDS + 1)
DBUS_DEFAULT_ZONE = 2 * DBUS_OWNER
# The target of a zone is read from firewalld before it is bound (#467): the owner, then the read, which may
# ask for the password.
DBUS_ZONE_READ = DBUS_OWNER + call(fw.READ_PRIVILEGED_TIMEOUT_SECONDS + 1)
# The commands of the firewalld CLI read, one by one (the state, its unit, the default zone, the zones...).
# The two listings may open the Polkit dialog themselves: each waits as long as it takes to type the password.
AUTHORIZED_READ = call(fw.READ_PRIVILEGED_TIMEOUT_SECONDS)
CLI_READ = 4 * call(3) + AUTHORIZED_READ + call(3) + AUTHORIZED_READ
CLI_READ_PRIVILEGED = CLI_READ + privileged(fw.READ_PRIVILEGED_TIMEOUT_SECONDS)
CLI_READ_UNPRIVILEGED = 5 * call(3)
PERMANENT_READ = AUTHORIZED_READ
UFW_READ_UNPRIVILEGED = call(8) + call(5)

READ_FIREWALLD = DETECT + BOOT + DBUS_READ + CLI_READ_UNPRIVILEGED
READ_FIREWALLD_PRIVILEGED = DETECT + BOOT + DBUS_READ_PRIVILEGED + CLI_READ_PRIVILEGED
WRITE = privileged(fw.WRITE_TIMEOUT_SECONDS)

# Worst case of each request of the interface, in seconds.
PRIVILEGED = {
    "status-auth, ufw": DETECT + BOOT + WRITE,
    "status-auth, firewalld": READ_FIREWALLD_PRIVILEGED + PERMANENT_READ,
    "set-zone, set-enabled": DETECT + DBUS_ZONE_READ + DBUS_WRITE + READ_FIREWALLD,
    "a change of ufw": DETECT + WRITE + DETECT + BOOT + UFW_READ_UNPRIVILEGED,
    # The zones in use are read from firewalld first, all of them within the deadline of one read.
    "save-permanent": DETECT + DBUS_READ_PRIVILEGED + WRITE + READ_FIREWALLD,
    "set-interface, runtime": DETECT + DBUS_ZONE_READ + DBUS_WRITE + READ_FIREWALLD,
    "rule, runtime": DETECT + DBUS_DEFAULT_ZONE + DBUS_WRITE + READ_FIREWALLD_PRIVILEGED,
}
PERMANENT = {
    # The target is read twice: before the runtime change and again before the privileged write.
    "set-interface, permanent": DETECT + 2 * DBUS_ZONE_READ + DBUS_WRITE + WRITE + READ_FIREWALLD,
    "rule, permanent": (DETECT + DBUS_DEFAULT_ZONE + DBUS_WRITE + WRITE
                        + READ_FIREWALLD_PRIVILEGED + PERMANENT_READ),
}

TIMED_OUT = fw.CommandResult(-1, "", "timeout", timed_out=True)
AUTH = fw.CommandResult(1, "", "Authorization failed")


class Tape:
    """A runner that records every command and the time it can take, and answers from a script."""

    def __init__(self, *, ufw_active, auth_states):
        self.calls = []
        self.ufw_active = ufw_active
        self.auth_states = auth_states
        self.states = 0

    def __call__(self, argv, timeout=15):
        self.calls.append((list(argv), timeout))
        if argv[0] == SYSTEMD_RUN:
            return TIMED_OUT  # the deadline of a privileged command passes
        if argv[0] == SYSTEMCTL and argv[1:3] == ["--user", "stop"]:
            return fw.CommandResult(0)
        if argv[0] == SYSTEMCTL:
            if self.ufw_active and argv[-1] == "ufw.service":
                return fw.CommandResult(0, "active\n")
            return fw.CommandResult(3, "inactive\n")
        if argv[0] == FIREWALL_CMD and argv[1:] == ["--state"]:
            self.states += 1
            return AUTH if self.states <= self.auth_states else fw.CommandResult(0, "running\n")
        if argv[0] == FIREWALL_CMD and argv[1:] in (["--get-default-zone"], ["--get-zones"]):
            return fw.CommandResult(0, "public\n")
        if argv[0] == FIREWALL_CMD and argv[1:] == ["--list-all-zones"]:
            return AUTH
        return TIMED_OUT

    @property
    def seconds(self):
        return sum(call(timeout) for _, timeout in self.calls)


class FakeClient:
    """firewalld is not on the bus, so the CLI reads follow; its calls are priced by the test."""

    deadline = None
    timeout = authorization_timeout = firewalld_dbus.READ_TIMEOUT_SECONDS

    def has_owner(self, **_):
        raise firewalld_dbus.FirewalldDBusError("failed")

    def get_default_zone(self):
        return "public"

    def get_active_zones(self):
        return {}

    def get_zone_settings(self, zone):
        return {"target": "default"}

    def add_port(self, *_):
        return None

    add_service = add_port
    change_zone_of_interface = add_port
    set_default_zone = add_port
    set_enabled = add_port


class WorstCaseTests(unittest.TestCase):
    def setUp(self):
        journal = patch.object(privileged_unit.syslog, "syslog")
        self.addCleanup(journal.stop)
        journal.start()
        missing = Path("/nonexistent/swayshell-test")
        self.options = {"binaries": BINS, "ufw_conf_path": missing, "ufw_default_path": missing,
                        "no_new_privs": False}

    def qml_deadlines(self):
        text = (ROOT / "shell/core/FirewallService.qml").read_text(encoding="utf-8")
        found = re.search(r'deadline\.interval = args\.includes\("--permanent"\) \? (\d+) : privileged \? (\d+) : (\d+);',
                          text)
        self.assertIsNotNone(found)
        return [int(value) for value in found.groups()]

    def test_the_commands_of_the_helper_add_up_as_calculated(self):
        # A change of ufw and the privileged read of ufw have no D-Bus part: the sum is exact.
        tape = Tape(ufw_active=True, auth_states=1)
        fw.read_status(privileged=True, runner=tape, **self.options)
        self.assertEqual(tape.seconds, PRIVILEGED["status-auth, ufw"])
        tape = Tape(ufw_active=True, auth_states=2)
        fw.perform_action("set-enabled", ["on"], runner=tape, **self.options)
        self.assertEqual(tape.seconds, PRIVILEGED["a change of ufw"])

    def test_no_path_of_firewalld_takes_longer_than_calculated(self):
        tape = Tape(ufw_active=False, auth_states=1)
        fw.read_status(privileged=True, runner=tape, dbus_client=FakeClient(), **self.options)
        self.assertLessEqual(tape.seconds + DBUS_READ_PRIVILEGED, PRIVILEGED["status-auth, firewalld"])

        # Every other path of firewalld that the interface waits for, run through the real code: what the
        # commands take is measured on the tape and the D-Bus calls (a fake client) are priced from the
        # client's own limits. Each of them has to fit in the entry that the deadline was calculated from.
        write_and_read = DBUS_WRITE + DBUS_READ
        zone_write = DBUS_ZONE_READ + write_and_read  # the target of the zone is read first
        both_reads = 2 * DBUS_ZONE_READ + write_and_read  # and again at the privileged write
        rule = DBUS_DEFAULT_ZONE + DBUS_WRITE + DBUS_READ_PRIVILEGED  # the read after a rule is privileged
        paths = (
            (PRIVILEGED, "set-zone, set-enabled", "set-zone", ["public"], 0, zone_write),
            (PRIVILEGED, "set-zone, set-enabled", "set-enabled", ["on"], 0, write_and_read),
            (PRIVILEGED, "set-interface, runtime", "set-interface", ["eth0", "public"], 0, zone_write),
            (PERMANENT, "set-interface, permanent", "set-interface", ["eth0", "public", "--permanent"], 0,
             both_reads),
            (PRIVILEGED, "rule, runtime", "add-port", ["8080", "tcp"], 2, rule),
            (PRIVILEGED, "rule, runtime", "remove-port", ["8080", "tcp"], 2, rule),
            (PRIVILEGED, "rule, runtime", "add-service", ["ssh"], 2, rule),
            (PERMANENT, "rule, permanent", "add-port", ["8080", "tcp", "--permanent"], 2, rule),
            (PERMANENT, "rule, permanent", "add-service", ["ssh", "--permanent"], 2, rule),
        )
        for table, name, action, args, auth_states, priced in paths:
            with self.subTest(path=name, action=action, args=args):
                tape = Tape(ufw_active=False, auth_states=auth_states)
                fw.perform_action(action, args, runner=tape, dbus_client=FakeClient(), **self.options)
                self.assertGreater(len(tape.calls), 3)  # the helper did run its commands
                self.assertLessEqual(tape.seconds + priced, table[name])
                if table is PERMANENT:  # the write that persists it is the privileged command
                    self.assertTrue(any(argv[0] == SYSTEMD_RUN for argv, _ in tape.calls))

        # The runtime save reads the zones in use from the bus first (one shared deadline), and its read of
        # the state afterwards goes through the bus too.
        tape = Tape(ufw_active=False, auth_states=0)
        with patch.object(fw, "FirewalldClient", lambda **_: FakeClient()):
            fw.perform_action("save-permanent", [], runner=tape, **self.options)
        self.assertTrue(any(argv[0] == SYSTEMD_RUN for argv, _ in tape.calls))
        self.assertLessEqual(tape.seconds + DBUS_READ_PRIVILEGED + DBUS_READ, PRIVILEGED["save-permanent"])

    def test_the_reads_of_a_zone_before_a_change_wait_for_the_password(self):
        # They may open the Polkit dialog: the limit of a plain read would cut it while the password is typed.
        seen = []

        class Recording(FakeClient):
            def get_zone_settings(self, zone):
                left = None if self.deadline is None else self.deadline - time.monotonic()
                seen.append((self.authorization_timeout, left))
                return {"target": "default"}

        for action, args in (("set-zone", ["public"]), ("set-interface", ["eth0", "public", "--permanent"]),
                             ("save-permanent", [])):
            with self.subTest(action=action):
                seen.clear()
                fw.perform_action(action, args, runner=Tape(ufw_active=False, auth_states=0),
                                  dbus_client=Recording(), **self.options)
                self.assertTrue(seen)
                for limit, left in seen:
                    self.assertEqual(limit, fw.READ_PRIVILEGED_TIMEOUT_SECONDS)
                    if left is not None:
                        self.assertGreater(left, fw.READ_PRIVILEGED_TIMEOUT_SECONDS - 5)

    def test_the_interface_waits_for_the_slowest_path(self):
        permanent, privileged_ms, other = self.qml_deadlines()
        self.assertEqual(other, 30000)  # reads change nothing: killing one loses nothing
        for deadline_ms, worst in ((permanent, PERMANENT), (privileged_ms, PRIVILEGED)):
            slowest = max(worst.values())
            with self.subTest(slowest=max(worst, key=worst.get)):
                self.assertGreaterEqual(deadline_ms, (slowest + MARGIN) * 1000)
                self.assertLessEqual(deadline_ms, (slowest + MARGIN + EXCESS) * 1000)
        # Every path counted as permanent needs more than any other change, or the tiers are not tiers.
        self.assertGreater(permanent, privileged_ms)

    def test_the_read_that_asks_for_authorization_waits_like_a_change(self):
        # status-auth runs a privileged command (its sums are in PRIVILEGED): a 30 s deadline would cut it.
        text = (ROOT / "shell/core/FirewallService.qml").read_text(encoding="utf-8")
        self.assertIn('run(["status-auth"], true)', text)
        self.assertGreater(self.qml_deadlines()[1], PRIVILEGED["status-auth, ufw"] * 1000)

    def test_the_documentation_gives_the_deadlines_of_the_interface(self):
        permanent, privileged_ms, other = self.qml_deadlines()
        text = " ".join((ROOT / "docs/FIREWALL.md").read_text(encoding="utf-8").split())
        phrases = (
            f"Cada escritura tiene un plazo de {fw.WRITE_TIMEOUT_SECONDS} segundos",
            f"hasta {DETECT} s: tres órdenes de 5 s y {KILL} s para recoger cada una",
            (f"tarda {2 * KILL + STOP} s más ({KILL} s para recoger al cliente cortado, hasta {STOP} s para parar"
             f" la unidad y {KILL} s para recoger esa orden)"),
            f"hasta {BOOT} s con los {KILL} s para recoger la orden",
            f"{max(PRIVILEGED.values())} s para un cambio con privilegios que no es permanente",
            (f"{max(PERMANENT.values())} s para uno permanente, más {MARGIN} s para arrancar el auxiliar:"
             f" {privileged_ms // 1000} y {permanent // 1000} segundos en la interfaz"),
            f"conserva {other // 1000} s",
        )
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)


if __name__ == "__main__":
    unittest.main()
