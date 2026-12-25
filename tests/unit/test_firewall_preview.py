"""The preview shows exactly what a confirmed action runs: same argv, same D-Bus call.

Nothing is executed, no privilege is used and nothing touches a live bus: a
capturing runner stands in for pkexec and gdbus.
"""

import json
import shlex
import sys
import unittest
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from tests.unit.firewall_cli_loader import load_firewall_cli

from swayshell import firewall as fw
from swayshell import firewalld_dbus as dbus

PKEXEC = "/usr/bin/pkexec"
UFW = "/usr/sbin/ufw"
CMD = "/usr/bin/firewall-cmd"
GDBUS = dbus.GDBUS_PATHS[0]
BINS = {"pkexec": PKEXEC, "ufw": UFW, "firewall_cmd": CMD, "systemctl": "/usr/bin/systemctl",
        "systemd_run": "", "foot": ""}
ENV_PREFIX = ["/usr/bin/env", "LC_ALL=C", "LANG=C", "LANGUAGE="]
WRAPPED = dict(BINS, systemd_run="/usr/bin/systemd-run")
BASE_STATE = {"ok": True, "active": True, "zone": "home", "rulesLoaded": True, "ruleZones": [],
              "rules": [], "permanentLoaded": False, "permanentRules": []}


def fake_status(**unused):
    return dict(BASE_STATE, rules=[], ruleZones=[], permanentRules=[])


class Capture:
    """Records every argv handed to the executor; answers like gdbus would."""

    def __init__(self, zones=None, default="public", active=("public",)):
        self.calls = []
        # The calls that came with the C language set by the wrapper (BINS has no systemd-run).
        self.language_fixed = []
        # What firewalld reports: zone -> (target, rich rules); a zone that is not here filters ("default").
        self.zones = zones or {}
        self.default = default
        self.active = list(active)

    def __call__(self, argv, timeout=15):
        argv = list(argv)
        if argv[:len(ENV_PREFIX)] == ENV_PREFIX:
            argv = argv[len(ENV_PREFIX):]
            self.language_fixed.append(argv)
        self.calls.append(argv)
        method = argv[argv.index("--method") + 1] if argv and argv[0] == GDBUS else ""
        if method.endswith(".StartUnit"):
            return fw.CommandResult(0, "(objectpath '/org/freedesktop/systemd1/job/1',)")
        if method.endswith(".NameHasOwner"):
            return fw.CommandResult(0, "(true,)")
        if method.endswith(".getZoneSettings2"):
            target, rules = self.zones.get(argv[-1].strip("'"), ("default", []))
            # firewalld leaves the empty lists out of the reply.
            rich = "" if not rules else ", 'rules_str': <" + repr(list(rules)) + ">"
            return fw.CommandResult(0, "({'target': <" + repr(target) + ">" + rich + "},)")
        if method.endswith(".getActiveZones"):
            return fw.CommandResult(0, "(" + repr({zone: {"interfaces": ["eth0"]} for zone in self.active}) + ",)")
        return fw.CommandResult(0, "(" + repr(self.default) + ",)")

    @property
    def privileged(self):
        return [call for call in self.calls if call and call[0] == PKEXEC]

    @property
    def writes(self):
        return [call for call in self.calls if call and call[0] == GDBUS and "--interactive" in call]


def execute(backend, action, args, default_zone=""):
    """Run perform_action against the capturing executor; return it."""
    capture = Capture()
    client = dbus.FirewalldClient(runner=capture, use_gio=False)
    with patch.object(fw, "detect_backend", return_value=backend), \
            patch.object(fw, "read_status", side_effect=fake_status), \
            patch.object(dbus.FirewalldClient, "has_owner", return_value=True), \
            patch.object(dbus.os.path, "isfile", return_value=True), \
            patch.object(dbus.os, "access", return_value=True), \
            patch.object(client, "get_default_zone", return_value=default_zone or "public"):
        fw.perform_action(action, list(args), binaries=BINS, runner=capture,
                          no_new_privs=False, dbus_client=client)
    return capture


def zone_client(zones=None, default="public", active=("public",)):
    """A client whose gdbus answers like firewalld: the owner is there and `zones` are the zones it reports."""
    return dbus.FirewalldClient(runner=Capture(zones, default, active), use_gio=False)


class UfwPreviewMatchesExecutionTests(unittest.TestCase):
    CASES = (
        ("add-port", ["8080", "tcp"], [PKEXEC, UFW, "allow", "8080/tcp"]),
        ("add-port", ["8000-8010", "udp"], [PKEXEC, UFW, "allow", "8000:8010/udp"]),
        ("remove-port", ["8080/tcp"], [PKEXEC, UFW, "--force", "delete", "allow", "8080/tcp"]),
        ("add-service", ["ssh"], [PKEXEC, UFW, "allow", "22/tcp"]),
        ("remove-rule", ["allow", "in", "22/tcp"], [PKEXEC, UFW, "--force", "delete", "allow", "22/tcp"]),
        ("remove-rule", ["deny", "out", "53"], [PKEXEC, UFW, "--force", "delete", "deny", "out", "53"]),
        ("set-policy", ["incoming", "deny"], [PKEXEC, UFW, "default", "deny", "incoming"]),
        ("set-enabled", ["on"], [PKEXEC, UFW, "--force", "enable"]),
    )

    def test_preview_command_equals_the_argv_the_executor_receives(self):
        for action, args, expected in self.CASES:
            with self.subTest(action=action, args=args):
                capture = execute("ufw", action, args)
                self.assertEqual(capture.privileged, [expected])
                self.assertEqual(capture.language_fixed, [expected])
                previewed = fw.preview_command(action, args, backend="ufw", binaries=BINS)
                self.assertEqual(previewed, capture.privileged[0])
                self.assertEqual(previewed, expected)

    def test_preview_has_one_argv_step_and_no_dbus_step(self):
        for action, args, expected in self.CASES:
            with self.subTest(action=action):
                result = fw.preview_action(action, args, backend="ufw", binaries=BINS)
                self.assertTrue(result["ok"])
                self.assertEqual([step["type"] for step in result["steps"]], ["argv"])
                step = result["steps"][0]
                self.assertEqual(step["argv"], expected)
                self.assertEqual(step["command"], " ".join(expected))
                self.assertTrue(step["copyable"])
                self.assertIsNone(fw.preview_dbus(action, args, backend="ufw"))

    def test_command_is_shell_quoted_so_a_copy_runs_the_same_argv(self):
        for action, args, expected in self.CASES:
            with self.subTest(action=action):
                step = fw.preview_action(action, args, backend="ufw", binaries=BINS)["steps"][0]
                self.assertEqual(shlex.split(step["command"]), expected)

    def test_invalid_input_is_rejected_like_the_real_action(self):
        for action, args in (("add-port", ["99999", "tcp"]), ("add-port", ["80", "icmp"]),
                             ("remove-rule", ["allow", "sideways", "22/tcp"]),
                             ("set-policy", ["incoming", "nuke"]), ("set-enabled", ["off"]),
                             ("add-service", ["--evil"]), ("bogus", [])):
            with self.subTest(action=action, args=args), self.assertRaises(fw.FirewallError):
                fw.preview_action(action, args, backend="ufw", binaries=BINS)
            self.assertEqual(execute("ufw", action, args).privileged, [])

    def test_missing_pkexec_is_reported_not_guessed(self):
        with self.assertRaises(fw.FirewallError):
            fw.preview_command("add-port", ["80", "tcp"], backend="ufw", binaries=dict(BINS, pkexec=""))


class FirewalldPreviewMatchesExecutionTests(unittest.TestCase):
    def test_permanent_argv_equals_the_executor_argv_for_every_rule_action(self):
        cases = (
            ("add-port", ["8080", "tcp", "work", "--permanent"], "work",
             [PKEXEC, CMD, "--permanent", "--zone=work", "--add-port=8080/tcp"]),
            ("add-port", ["8000-8010", "udp", "--permanent"], "public",
             [PKEXEC, CMD, "--permanent", "--zone=public", "--add-port=8000-8010/udp"]),
            ("remove-port", ["8080/tcp", "work", "--permanent"], "work",
             [PKEXEC, CMD, "--permanent", "--zone=work", "--remove-port=8080/tcp"]),
            ("add-service", ["ssh", "home", "--permanent"], "home",
             [PKEXEC, CMD, "--permanent", "--zone=home", "--add-service=ssh"]),
            ("remove-service", ["cockpit", "--permanent"], "public",
             [PKEXEC, CMD, "--permanent", "--zone=public", "--remove-service=cockpit"]),
        )
        for action, args, zone, expected in cases:
            with self.subTest(action=action, args=args):
                capture = execute("firewalld", action, args)
                self.assertEqual(capture.privileged, [expected])
                self.assertEqual(
                    fw.preview_command(action, args, backend="firewalld", binaries=BINS, default_zone="public"),
                    capture.privileged[0])
                self.assertEqual(
                    fw.preview_command(action, args, backend="firewalld", binaries=BINS, default_zone="public"),
                    expected)
                self.assertEqual(zone, expected[3].split("=", 1)[1])

    def test_runtime_only_rule_changes_run_no_argv(self):
        for action, args in (("add-port", ["8080", "tcp", "work"]), ("remove-service", ["ssh"]),
                             ("add-service", ["http", "--runtime"]), ("remove-port", ["80/tcp", "work", "--runtime"])):
            with self.subTest(action=action):
                self.assertEqual(execute("firewalld", action, args).privileged, [])
                self.assertEqual(fw.preview_command(action, args, backend="firewalld", binaries=BINS), [])

    def test_save_permanent_argv(self):
        expected = [PKEXEC, CMD, "--runtime-to-permanent"]
        self.assertEqual(execute("firewalld", "save-permanent", []).privileged, [expected])
        self.assertEqual(fw.preview_command("save-permanent", [], backend="firewalld", binaries=BINS), expected)
        # The preview reads the zones in use from firewalld, like the action, before it shows the step.
        self.assertEqual(
            fw.preview_action("save-permanent", [], backend="firewalld", binaries=BINS,
                              dbus_client=zone_client())["steps"][0]["argv"], expected)

    def test_an_empty_zone_is_shown_resolved_to_the_default_zone(self):
        capture = execute("firewalld", "add-service", ["ssh", "", "--permanent"], default_zone="home")
        self.assertEqual(capture.privileged[0][3], "--zone=home")
        self.assertEqual(
            fw.preview_command("add-service", ["ssh", "", "--permanent"], backend="firewalld",
                               binaries=BINS, default_zone="home"),
            capture.privileged[0])

    def test_wrapper_shown_in_details_matches_the_real_wrapper_with_secrets_masked(self):
        env = {"DISPLAY": ":0", "XDG_RUNTIME_DIR": "/run/user/1000"}
        argv = [PKEXEC, CMD, "--runtime-to-permanent"]
        real = fw.wrap_privileged_argv(argv, WRAPPED, env=env)
        step = fw.preview_action("save-permanent", [], backend="firewalld", binaries=WRAPPED, env=env,
                                 dbus_client=zone_client())["steps"][0]
        self.assertEqual(step["argv"], argv)
        self.assertEqual(step["command"], " ".join(argv))
        shown = shlex.split(step["details"])
        self.assertIn("--setenv=DISPLAY=…", shown)
        self.assertIn("--setenv=XDG_RUNTIME_DIR=…", shown)
        self.assertIn("--setenv=LC_ALL=C", shown)
        self.assertIn("--setenv=LANG=C", shown)
        self.assertIn("--setenv=LANGUAGE=", shown)
        self.assertNotIn("/run/user/1000", step["details"])
        self.assertNotIn("DISPLAY=:0", step["details"])
        self.assertEqual(shown[shown.index("--") + 1:], argv)
        self.assertEqual(len(shown), len(real))
        self.assertIn("--setenv=DISPLAY=:0", real)
        # The unit gets a new random name on every launch, so the shown one is masked.
        self.assertEqual([item for item in shown if item.startswith("--unit=")],
                         ["--unit=swayshell-priv-….service"])
        # The card is told the values were hidden on purpose (and says so to the person).
        self.assertTrue(step["detailsMasked"])

    def test_details_are_marked_masked_only_when_something_was_hidden(self):
        plain = fw.preview_action("save-permanent", [], backend="firewalld", binaries=BINS,
                                  dbus_client=zone_client())["steps"][0]
        self.assertFalse(plain["detailsMasked"])
        self.assertNotIn("…", plain["details"])
        wrapped = fw.preview_action("save-permanent", [], backend="firewalld", binaries=WRAPPED, env={},
                                    dbus_client=zone_client())["steps"][0]
        # Without session variables the unit name is still hidden, and the card says so.
        self.assertIn("--unit=swayshell-priv-….service", shlex.split(wrapped["details"]))
        self.assertNotRegex(wrapped["details"], r"swayshell-priv-[0-9a-f]")
        self.assertTrue(wrapped["detailsMasked"])

    def test_preview_never_probes_or_runs_anything(self):
        with patch.object(fw, "detect_backend", side_effect=AssertionError("probe")), \
                patch.object(fw, "read_status", side_effect=AssertionError("probe")), \
                patch.object(fw, "FirewalldClient", side_effect=AssertionError("client")), \
                patch.object(dbus.subprocess, "run", side_effect=AssertionError("run")), \
                patch.object(fw.subprocess, "Popen", side_effect=AssertionError("run")):
            fw.preview_action("add-port", ["80", "tcp", "work", "--permanent"], backend="firewalld",
                              binaries=BINS, default_zone="public")
            fw.preview_action("set-enabled", ["on"], backend="firewalld", binaries=BINS)


class DbusPreviewMatchesExecutionTests(unittest.TestCase):
    def test_dbus_steps_equal_the_gdbus_call_the_executor_receives(self):
        cases = (
            ("add-port", ["8080", "tcp", "work"], "addPort", ("work", "8080", "tcp", 0)),
            ("add-port", ["8000-8010", "udp"], "addPort", ("public", "8000-8010", "udp", 0)),
            ("remove-port", ["8080/tcp", "work"], "removePort", ("work", "8080", "tcp")),
            ("add-service", ["ssh", "home"], "addService", ("home", "ssh", 0)),
            ("remove-service", ["cockpit"], "removeService", ("public", "cockpit")),
            ("set-zone", ["home"], "setDefaultZone", ("home",)),
            ("set-enabled", ["on"], "StartUnit", ("firewalld.service", "replace")),
            ("add-port", ["8080", "tcp", "work", "--permanent"], "addPort", ("work", "8080", "tcp", 0)),
        )
        for action, args, method, values in cases:
            with self.subTest(action=action, args=args):
                capture = execute("firewalld", action, args)
                if method == "StartUnit":
                    sent = [call for call in capture.calls if call and call[0] == GDBUS
                            and call[call.index("--method") + 1].endswith(".StartUnit")]
                else:
                    sent = capture.writes
                self.assertEqual(len(sent), 1)
                # execute() ran with a present gdbus; the preview sees the same one.
                with patch.object(dbus.os.path, "isfile", return_value=True), \
                        patch.object(dbus.os, "access", return_value=True):
                    call = fw.preview_dbus(action, args, backend="firewalld", default_zone="public",
                                           dbus_client=dbus.FirewalldClient(runner=Capture(), use_gio=False))
                self.assertEqual(call["method"], method)
                self.assertEqual(call["fallback"], sent[0])
                self.assertEqual(shlex.split(call["fallbackCommand"]), sent[0])
                self.assertEqual(call["arguments"], [repr(value) for value in values])
                self.assertEqual(sent[0][-len(values):], call["arguments"])
                self.assertEqual(call["interface"] + "." + method, sent[0][sent[0].index("--method") + 1])
                self.assertEqual(call["destination"], sent[0][sent[0].index("--dest") + 1])
                self.assertEqual(call["path"], sent[0][sent[0].index("--object-path") + 1])
                self.assertIn("--interactive", sent[0])
                self.assertTrue(call["interactive"])
                self.assertFalse(call["copyable"])
                self.assertEqual(call["bus"], "system")

    def test_parameters_use_the_gvariant_tuple_notation(self):
        self.assertEqual(dbus.preview_call("setDefaultZone", "home")["parameters"], "('home',)")
        self.assertEqual(dbus.preview_call("removePort", "work", "80", "tcp")["parameters"],
                         "('work', '80', 'tcp')")
        self.assertEqual(dbus.preview_call("addPort", "work", "80", "tcp", 0)["parameters"],
                         "('work', '80', 'tcp', 0)")
        self.assertEqual(dbus.preview_call("StartUnit", "firewalld.service", "replace")["parameters"],
                         "('firewalld.service', 'replace')")

    def test_signatures_and_targets_are_the_fixed_ones(self):
        zone = dbus.preview_call("addService", "home", "ssh", 0)
        self.assertEqual((zone["destination"], zone["path"], zone["interface"], zone["signature"]),
                         (dbus.BUS_NAME, dbus.OBJECT_PATH, dbus.METHODS["addService"][0], "(ssi)"))
        unit = dbus.preview_call("StartUnit", "firewalld.service", "replace")
        self.assertEqual((unit["destination"], unit["path"], unit["interface"], unit["signature"]),
                         (dbus.SYSTEMD_NAME, dbus.SYSTEMD_PATH, dbus.SYSTEMD_INTERFACE, "(ss)"))

    def test_only_write_methods_with_valid_arguments_are_previewed(self):
        for method, args in (("getDefaultZone", ()), ("NameHasOwner", ("x",)), ("StopUnit", ("firewalld.service", "replace")),
                             ("nope", ()), ("StartUnit", ("sshd.service", "replace")),
                             ("StartUnit", ("firewalld.service", "fail")), ("setDefaultZone", (1,)),
                             ("setDefaultZone", ("a" * 129,)), ("setDefaultZone", ("a\x00b",))):
            with self.subTest(method=method, args=args), self.assertRaises(dbus.FirewalldDBusError):
                dbus.preview_call(method, *args)

    def test_preview_sends_nothing(self):
        with patch.object(dbus.subprocess, "run", side_effect=AssertionError("run")), \
                patch.object(dbus.FirewalldClient, "_call", side_effect=AssertionError("bus")):
            dbus.preview_call("setDefaultZone", "home")


class GdbusExecutableTests(unittest.TestCase):
    """The preview shows the very gdbus the client runs; none means no invented path."""

    FIRST = "/missing/bin/gdbus"
    SECOND = "/opt/real/bin/gdbus"

    def patched(self, present):
        return (patch.object(dbus, "GDBUS_PATHS", (self.FIRST, self.SECOND)),
                patch.object(dbus.os.path, "isfile", side_effect=lambda path: path in present),
                patch.object(dbus.os, "access", side_effect=lambda path, mode: path in present))

    def run_client(self):
        capture = Capture()
        client = dbus.FirewalldClient(runner=capture, use_gio=False)
        with patch.object(dbus.FirewalldClient, "has_owner", return_value=True):
            client._call("setDefaultZone", "home")
        return capture.calls

    def test_preview_uses_the_executable_the_client_actually_runs(self):
        first, isfile, access = self.patched({self.SECOND})
        with first, isfile, access:
            call = dbus.preview_call("setDefaultZone", "home")
            sent = self.run_client()
        self.assertEqual(call["fallback"][0], self.SECOND)
        self.assertEqual(sent[0][0], self.SECOND)
        self.assertEqual(call["fallback"][0], sent[0][0])
        self.assertTrue(call["fallbackAvailable"])
        self.assertNotIn(self.FIRST, call["fallbackCommand"])

    def test_the_first_existing_executable_wins_for_both(self):
        first, isfile, access = self.patched({self.FIRST, self.SECOND})
        with first, isfile, access:
            self.assertEqual(dbus.gdbus_executable(), self.FIRST)
            self.assertEqual(dbus.preview_call("setDefaultZone", "home")["fallback"][0], self.FIRST)
            self.assertEqual(self.run_client()[0][0], self.FIRST)

    def test_without_any_gdbus_the_preview_says_so_and_invents_no_path(self):
        first, isfile, access = self.patched(set())
        with first, isfile, access:
            self.assertEqual(dbus.gdbus_executable(), "")
            call = dbus.preview_call("setDefaultZone", "home")
            with self.assertRaises(dbus.FirewalldDBusError):
                self.run_client()
        self.assertEqual(call["fallback"], [])
        self.assertEqual(call["fallbackCommand"], "")
        self.assertFalse(call["fallbackAvailable"])
        self.assertNotIn("gdbus", json.dumps(call["fallback"]))
        # The rest of the call is still the real one.
        self.assertEqual(call["parameters"], "('home',)")
        self.assertEqual(call["method"], "setDefaultZone")


class FirewalldActivationPreviewTests(unittest.TestCase):
    def test_activation_is_one_startunit_call_with_no_command(self):
        result = fw.preview_action("set-enabled", ["on"], backend="firewalld", binaries=BINS)
        self.assertEqual([step["type"] for step in result["steps"]], ["dbus"])
        step = result["steps"][0]
        self.assertEqual(step["method"], "StartUnit")
        self.assertEqual(step["parameters"], "('firewalld.service', 'replace')")
        self.assertEqual(step["signature"], "(ss)")
        self.assertEqual(step["destination"], "org.freedesktop.systemd1")
        self.assertFalse(step["copyable"])
        self.assertNotIn("argv", step)
        self.assertNotIn("command", step)
        self.assertEqual(fw.preview_command("set-enabled", ["on"], backend="firewalld", binaries=BINS), [])
        self.assertNotIn("StopUnit", json.dumps(result))

    def test_activation_can_never_preview_a_shutdown(self):
        for args in (["off"], [], ["on", "off"]):
            with self.subTest(args=args), self.assertRaises(fw.FirewallError):
                fw.preview_action("set-enabled", args, backend="firewalld", binaries=BINS)

    def test_default_zone_change_is_a_dbus_call_only(self):
        client = dbus.FirewalldClient(runner=Capture(), use_gio=False)
        result = fw.preview_action("set-zone", ["work"], backend="firewalld", binaries=BINS, dbus_client=client)
        self.assertEqual([step["type"] for step in result["steps"]], ["dbus"])
        self.assertEqual(result["steps"][0]["parameters"], "('work',)")
        with self.assertRaises(fw.FirewallError):
            fw.preview_action("set-zone", ["../bad"], backend="firewalld", binaries=BINS, dbus_client=client)

    def test_permanent_rule_shows_the_dbus_call_then_the_command_in_run_order(self):
        result = fw.preview_action("add-port", ["8080", "tcp", "work", "--permanent"],
                                   backend="firewalld", binaries=BINS, default_zone="public")
        self.assertEqual([step["type"] for step in result["steps"]], ["dbus", "argv"])
        self.assertEqual(result["steps"][0]["method"], "addPort")
        self.assertEqual(result["steps"][1]["command"],
                         PKEXEC + " " + CMD + " --permanent --zone=work --add-port=8080/tcp")
        capture = execute("firewalld", "add-port", ["8080", "tcp", "work", "--permanent"])
        order = ["dbus" if call[0] == GDBUS else "argv"
                 for call in capture.calls if call in capture.writes or call in capture.privileged]
        self.assertEqual(order, ["dbus", "argv"])

    def test_runtime_rule_has_only_the_dbus_step(self):
        result = fw.preview_action("remove-service", ["ssh", "work"], backend="firewalld", binaries=BINS)
        self.assertEqual([step["type"] for step in result["steps"]], ["dbus"])

    def test_actions_with_nothing_to_run_are_invalid(self):
        for backend, action, args in (("firewalld", "set-policy", ["incoming", "deny"]),
                                      ("firewalld", "remove-rule", ["allow", "in", "22/tcp"]),
                                      ("ufw", "save-permanent", []), ("ufw", "remove-service", ["ssh"]),
                                      ("none", "add-port", ["80", "tcp"])):
            with self.subTest(backend=backend, action=action), self.assertRaises(fw.FirewallError):
                fw.preview_action(action, args, backend=backend, binaries=BINS)


class AcceptZoneThatRejectsTheRestTests(unittest.TestCase):
    """nm-shared and libvirt are ACCEPT plus a last reject of the rest: they filter and are not refused (#467)."""

    NM_SHARED = ("ACCEPT", ['rule priority="32767" reject'])
    # Zones with the ACCEPT target whose rules do not (or cannot be shown to) end in a reject of everything.
    OPEN: ClassVar[dict[str, tuple[str, list[str]]]] = {
        "bare": ("ACCEPT", []),
        "family-only": ("ACCEPT", ['rule priority="32767" family="ipv4" reject']),
        "service-only": ("ACCEPT", ['rule priority="32767" service name="ssh" reject']),
        "accept-first": ("ACCEPT", ['rule priority="-10" accept', 'rule priority="32767" reject']),
        "unreadable": ("ACCEPT", ["rule priority=32767 reject", "not a rule"]),
    }

    def test_the_shared_connection_zone_is_previewed_for_the_default_zone_and_for_an_interface(self):
        client = zone_client({"nm-shared": self.NM_SHARED})
        result = fw.preview_action("set-zone", ["nm-shared"], backend="firewalld", binaries=BINS,
                                   dbus_client=client)
        self.assertEqual(result["steps"][0]["parameters"], "('nm-shared',)")
        result = fw.preview_action("set-interface", ["virbr0", "nm-shared", "--permanent"], backend="firewalld",
                                   binaries=BINS, dbus_client=client)
        self.assertEqual([step["type"] for step in result["steps"]], ["dbus", "argv"])
        self.assertIn("--zone=nm-shared", result["steps"][1]["argv"])

    def test_a_zone_with_accept_and_no_verified_final_reject_is_refused(self):
        for name, (target, rules) in self.OPEN.items():
            client = zone_client({name: (target, rules)})
            for action, args in (("set-zone", [name]), ("set-interface", ["eth1", name]),
                                 ("set-interface", ["eth1", name, "--permanent"])):
                with self.subTest(zone=name, action=action, args=args), self.assertRaises(fw.FirewallError) as refused:
                    fw.preview_action(action, args, backend="firewalld", binaries=BINS, dbus_client=client)
                self.assertEqual(str(refused.exception), "firewall.zone_open_refused")

    def test_saving_is_allowed_with_the_shared_zone_in_use_and_refused_with_the_others(self):
        shared = zone_client({"nm-shared": self.NM_SHARED}, active=("public", "nm-shared"))
        step = fw.preview_action("save-permanent", [], backend="firewalld", binaries=BINS,
                                 dbus_client=shared)["steps"][0]
        self.assertEqual(step["argv"], [PKEXEC, CMD, "--runtime-to-permanent"])
        for name, state in self.OPEN.items():
            with self.subTest(zone=name), self.assertRaises(fw.FirewallError) as refused:
                fw.preview_action("save-permanent", [], backend="firewalld", binaries=BINS,
                                  dbus_client=zone_client({name: state}, active=("public", name)))
            self.assertEqual(str(refused.exception), "firewall.save_open_refused")

    def test_the_unprivileged_preview_reads_the_zone_with_the_runner_it_is_given(self):
        # Without a client of its own the preview builds one on the given runner: no live bus is touched
        # (the factory only leaves the Gio bus out, which a test must not use).
        def client_on(runner=None):
            return dbus.FirewalldClient(runner=runner, use_gio=False)

        with patch.object(fw, "FirewalldClient", side_effect=client_on), \
                patch.object(dbus.subprocess, "run", side_effect=AssertionError("run")):
            result = fw.preview_action("set-zone", ["nm-shared"], backend="firewalld", binaries=BINS,
                                       runner=Capture({"nm-shared": self.NM_SHARED}))
        self.assertEqual(result["steps"][0]["parameters"], "('nm-shared',)")


class PreviewCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = load_firewall_cli("firewall_cli_preview")

    def run_cli(self, arguments):
        with patch.object(self.cli.os, "geteuid", return_value=1000), \
                patch.object(self.cli, "perform_action", side_effect=AssertionError("write")), \
                patch.object(self.cli, "read_status", side_effect=AssertionError("probe")):
            return self.cli.main(arguments, binaries=BINS, env={})

    def test_preview_prints_the_exact_steps_and_executes_nothing(self):
        result = self.run_cli(["preview", "ufw", "", "add-port", "8080", "tcp"])
        self.assertEqual(result["steps"][0]["argv"], [PKEXEC, UFW, "allow", "8080/tcp"])
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_preview_uses_the_default_zone_given_by_the_caller(self):
        result = self.run_cli(["preview", "firewalld", "home", "add-service", "ssh", "--permanent"])
        self.assertEqual(result["steps"][1]["argv"][3], "--zone=home")

    def test_the_cli_preview_refuses_a_zone_whose_target_firewalld_reports_open(self):
        # The target comes from firewalld, not from the zone files a window cannot read (#467).
        def answer(target, rules=()):
            # Every zone is reported with this target; the owner of the name is on the bus.
            return Capture({zone: (target, rules) for zone in ("lab", "work", "trusted")})

        for zone, target, key in (("lab", "ACCEPT", "firewall.zone_open_refused"),
                                  ("trusted", "default", "firewall.zone_open_refused"),
                                  ("lab", "CONTINUE", "firewall.zone_target_unknown")):
            with self.subTest(zone=zone, target=target):
                client = dbus.FirewalldClient(runner=answer(target), use_gio=False)
                with patch.object(self.cli.os, "geteuid", return_value=1000), \
                        patch.object(self.cli, "perform_action", side_effect=AssertionError("write")), \
                        patch.object(self.cli, "read_status", side_effect=AssertionError("probe")):
                    result = self.cli.main(["preview", "firewalld", "public", "set-zone", zone],
                                           binaries=BINS, env={}, dbus_client=client)
                self.assertEqual((result["ok"], result["messageKey"]), (False, key))
                self.assertNotIn("steps", result)
        client = dbus.FirewalldClient(runner=answer("default"), use_gio=False)
        with patch.object(self.cli.os, "geteuid", return_value=1000), \
                patch.object(self.cli, "perform_action", side_effect=AssertionError("write")):
            result = self.cli.main(["preview", "firewalld", "public", "set-zone", "work"],
                                   binaries=BINS, env={}, dbus_client=client)
        self.assertEqual(result["steps"][0]["parameters"], "('work',)")

    def test_activation_through_the_cli_is_startunit_only(self):
        result = self.run_cli(["preview", "firewalld", "public", "set-enabled", "on"])
        self.assertEqual([step["method"] for step in result["steps"]], ["StartUnit"])

    def test_invalid_requests_fail_closed(self):
        for arguments in (["preview"], ["preview", "ufw"], ["preview", "ufw", ""],
                          ["preview", "bogus", "", "add-port", "80", "tcp"],
                          ["preview", "ufw", "", "add-port", "99999", "tcp"],
                          ["preview", "ufw", "", "set-enabled", "off"],
                          ["preview", "firewalld", "../bad", "add-port", "80", "tcp", "--permanent"]):
            with self.subTest(arguments=arguments):
                result = self.run_cli(arguments)
                self.assertFalse(result["ok"])
                self.assertTrue(result["messageKey"].startswith("firewall."))
                self.assertNotIn("steps", result)

    def test_root_never_previews(self):
        with patch.object(self.cli.os, "geteuid", return_value=0):
            self.assertEqual(self.cli.main(["preview", "ufw", "", "add-port", "80", "tcp"], binaries=BINS),
                             {"ok": False, "messageKey": "firewall.root_unsupported"})


if __name__ == "__main__":
    unittest.main()
