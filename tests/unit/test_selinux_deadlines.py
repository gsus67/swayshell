"""The SELinux interface waits for the helper as long as its slowest path can take (#288).

After the interface's deadline it kills the helper with SIGKILL, so a helper that is still reaping a
killed client or stopping a transient unit would never get to do it. The deadline of every request has
to cover what the helper does, one command after another: the reads of the mode that precede each plan,
the privileged steps (each with its own limit) and, after the last one that hangs, the reaping of its
client and the stop of its unit.

The worst case is added up here from the commands the code really runs. Nothing is executed: every
command goes to a recording runner. The commands that end do so at their limit; the one that hangs is
killed at its limit and reaped within `KILL_WAIT_SECONDS`, and the stop that follows hangs too. The
deadlines are those of the interface: the seconds of `SelinuxContexts.js` and `SelinuxAlerts.js` are
evaluated with `node`, and the margins are read from the QML files.
"""

import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

# isort: split
from tests.unit import fake_accounts
from tests.unit.test_selinux import (
    ALERT_BINARIES,
    BASE,
    FILE_RULES,
    GETENFORCE,
    GETSEBOOL,
    HTTPD,
    PATTERN,
    POLICY_FILES,
    SYSTEMD_RUN,
    USER,
    done,
    readers,
)

from swayshell import privileged_unit
from swayshell import selinux as se

_accounts_patch = None


def setUpModule():
    # The rules are judged over a made-up machine without accounts, never over the real one.
    global _accounts_patch
    _accounts_patch = fake_accounts.use()


def tearDownModule():
    _accounts_patch.stop()


BINARIES = {**ALERT_BINARIES, "systemd_run": SYSTEMD_RUN}
BUS = {"XDG_RUNTIME_DIR": "/run/user/1000", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus"}
OPTIONS = dict(binaries=BINARIES, env=BUS, **USER)
KILL = se.KILL_WAIT_SECONDS
# What a deadline may exceed the worst case by: more would only delay the report of a hang.
EXCESS = 10

NODE_SCRIPT = r'''
const fs = require("fs");
const vm = require("vm");
const [contextsPath, alertsPath, payload] = process.argv.slice(1);
const source = path => fs.readFileSync(path, "utf8").replace(/^\.pragma library$/m, "").replace(/^\.import .*$/m, "");
const load = (path, names, globals) => {
    const sandbox = Object.assign({}, globals);
    vm.createContext(sandbox);
    vm.runInContext(source(path) + "\nthis.api = {" + names.join(",") + "};", sandbox);
    return sandbox.api;
};
const Contexts = load(contextsPath, ["seconds", "ruleSeconds", "relabelSeconds", "loadSeconds", "readSeconds"], {});
const Alerts = load(alertsPath, ["deadlineSeconds"], {Contexts});
const wanted = JSON.parse(payload);
console.log(JSON.stringify({
    requests: wanted.requests.map(([request, steps]) => Contexts.seconds(request, steps)),
    alerts: wanted.alerts.map(fields => Alerts.deadlineSeconds(fields)),
}));
'''


class Tape:
    """A runner that records the time every command can take; the privileged command number `hang_at` hangs."""

    def __init__(self, hang_at, mode="Enforcing\n"):
        self.hang_at = hang_at
        self.mode = mode
        self.privileged = 0
        self.seconds = 0

    def __call__(self, argv, timeout=se.TIMEOUT_SECONDS, **_):
        if argv[0] == SYSTEMD_RUN:
            hangs = self.privileged == self.hang_at
            self.privileged += 1
            self.seconds += timeout + (KILL if hangs else 0)
            return se.CommandResult(-1, timed_out=True) if hangs else se.CommandResult(0)
        if "stop" in argv:  # the stop of the unit of the command that hung: it hangs too
            self.seconds += timeout + KILL
            return se.CommandResult(-1, timed_out=True)
        # A read that ends, but only at its limit.
        self.seconds += timeout
        if argv[0] == GETENFORCE:
            return done(self.mode)
        if argv[0] == GETSEBOOL:
            return done("virt_use_usb --> off\n")
        raise AssertionError(f"an unexpected command: {argv}")


def worst_case(action, steps, **tape_options):
    """The most seconds `action(run)` may take: the last privileged command hangs, or an earlier one."""
    worst = 0
    for hang_at in range(steps):
        tape = Tape(hang_at, **tape_options)
        action(tape)
        worst = max(worst, tape.seconds)
        # The path that reaches its last step is the one that adds up every command of the request.
        if hang_at == steps - 1 and tape.privileged != steps:
            raise AssertionError((tape.privileged, steps))
    return worst


class DeadlineTests(unittest.TestCase):
    def setUp(self):
        journal = patch.object(privileged_unit.syslog, "syslog")
        self.addCleanup(journal.stop)
        journal.start()

    def read(self, name):
        return (ROOT / "shell/core" / name).read_text(encoding="utf-8")

    def margin(self, name, prop):
        found = re.search(r"property int " + prop + r": (\d+)", self.read(name))
        self.assertIsNotNone(found, prop)
        return int(found.group(1))

    def evaluate(self, requests, alerts):
        payload = json.dumps({"requests": requests, "alerts": alerts})
        result = subprocess.run(  # noqa: S603 - fixed argv; the paths are those of this repository
            [shutil.which("node"), "-e", NODE_SCRIPT, str(ROOT / "shell/core/SelinuxContexts.js"),
             str(ROOT / "shell/core/SelinuxAlerts.js"), payload],
            capture_output=True, text=True, timeout=60, check=True)
        return json.loads(result.stdout)

    def check(self, name, worst, deadline_ms):
        with self.subTest(request=name):
            self.assertGreaterEqual(deadline_ms, worst * 1000, "the interface would kill the helper while it works")
            self.assertLessEqual(deadline_ms, (worst + EXCESS) * 1000, "the interface would wait longer than needed")

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_the_interface_waits_for_the_slowest_path_of_the_contexts_and_ports_page(self):
        rules = FILE_RULES[POLICY_FILES + "file_contexts.local"]
        removable = {**FILE_RULES, POLICY_FILES + "file_contexts.local":
                     rules + f"{PATTERN}\tsystem_u:object_r:{HTTPD}:s0\n"}
        cases = (
            ("set-context", {"action": "set-context"}, 1,
             lambda run: se.set_context(PATTERN, HTTPD, run=run, readers=readers(), **OPTIONS)),
            ("set-context, relabel", {"action": "set-context", "relabelPath": BASE}, 2,
             lambda run: se.set_context(PATTERN, HTTPD, BASE, run=run, readers=readers(), **OPTIONS)),
            # The folder of the rule is gone: nothing to relabel, but its preflight read the mode.
            ("remove-context", {"action": "remove-context"}, 1,
             lambda run: se.remove_context(PATTERN, run=run, readers=readers(missing=(BASE,), files=removable),
                                           **OPTIONS)),
            ("remove-context, relabel", {"action": "remove-context"}, 2,
             lambda run: se.remove_context(PATTERN, run=run, readers=readers(files=removable), **OPTIONS)),
            ("relabel", {"action": "relabel"}, 1,
             lambda run: se.relabel(BASE, "recursive", run=run, readers=readers(), **OPTIONS)),
            # The interface hands back the rules it loaded: the preflight refuses a port change without them.
            ("set-port", {"action": "set-port"}, 1,
             lambda run: se.set_port("tcp", "8080", "http_port_t", run=run, local_ports=[], policy_ports=[],
                                     **OPTIONS)),
            ("remove-port", {"action": "remove-port"}, 1,
             lambda run: se.remove_port("tcp", "8080", run=run, local_ports=[("http_port_t", "tcp", "8080")],
                                        **OPTIONS)),
            ("list-local-ports", {"action": "list-local-ports"}, 1,
             lambda run: se.list_local_ports(run=run, **OPTIONS)),
            ("list-policy-ports", {"action": "list-policy-ports"}, 1,
             lambda run: se.list_policy_ports(run=run, **OPTIONS)),
        )
        seconds = self.evaluate([[request, steps] for _, request, steps, _ in cases], [])["requests"]
        margin = self.margin("SelinuxContextsService.qml", "marginMs")
        for (name, _, steps, action), allowed in zip(cases, seconds):
            self.check(name, worst_case(action, steps), allowed * 1000 + margin)

    @unittest.skipUnless(shutil.which("node"), "node required")
    def test_the_interface_waits_for_the_slowest_path_of_a_fix_of_an_alert(self):
        cases = (
            ("boolean, until restart", {"operation": "boolean", "persistent": False}, 1,
             lambda run: se.set_boolean("virt_use_usb", "on", "session", run=run, **OPTIONS), {}),
            ("boolean, permanent", {"operation": "boolean", "persistent": True}, 1,
             lambda run: se.set_boolean("virt_use_usb", "on", "permanent", run=run, **OPTIONS), {}),
            ("restorecon", {"operation": "restorecon"}, 1,
             lambda run: se.relabel(BASE, "recursive", run=run, readers=readers(), **OPTIONS), {}),
            ("fcontext", {"operation": "fcontext"}, 2,
             lambda run: se.set_context(PATTERN, HTTPD, BASE, run=run, readers=readers(), **OPTIONS), {}),
            ("port", {"operation": "port"}, 1,
             lambda run: se.set_port("tcp", "8080", "http_port_t", run=run, local_ports=[], policy_ports=[],
                                     **OPTIONS), {}),
            ("enforcing", {"operation": "enforcing"}, 1,
             lambda run: se.set_enforcing(run=run, **OPTIONS), {"mode": "Permissive\n"}),
        )
        seconds = self.evaluate([], [fields for _, fields, _, _, _ in cases])["alerts"]
        margin = self.margin("SelinuxService.qml", "actionMarginMs")
        for (name, _, steps, action, options), allowed in zip(cases, seconds):
            self.check("alert: " + name, worst_case(action, steps, **options), allowed * 1000 + margin)

    def test_the_interface_waits_for_the_read_of_the_permissive_domains(self):
        worst = worst_case(lambda run: se.list_permissive(run=run, **OPTIONS), 1)
        self.check("list-permissive", worst, self.margin("SelinuxService.qml", "permissiveTimeoutMs"))

    def test_the_interface_waits_for_the_read_of_the_booleans_with_a_saved_change(self):
        worst = worst_case(lambda run: se.list_local_booleans(run=run, **OPTIONS), 1)
        self.check("list-local-booleans", worst,
                   self.margin("SelinuxService.qml", "localBooleansTimeoutMs"))

    def test_the_interface_waits_for_a_boolean_of_its_own_page(self):
        for name, scope, prop in (("until restart", "session", "applySessionTimeoutMs"),
                                  ("permanent", "permanent", "applyPermanentTimeoutMs")):
            worst = worst_case(
                lambda run, *, scope=scope: se.set_boolean("virt_use_usb", "on", scope, run=run, **OPTIONS), 1)
            self.check("boolean, " + name, worst, self.margin("SelinuxService.qml", prop))


if __name__ == "__main__":
    unittest.main()
