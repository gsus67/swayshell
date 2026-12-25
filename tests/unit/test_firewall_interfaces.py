"""Interface-to-zone assignment with firewalld: reading, validation, preview and apply.

Everything is simulated: no live bus, no pkexec, no real network interfaces.
"""

import contextlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from tests.unit.ufw_guard import forbid_host_ufw_reads

from swayshell import firewall as fw
from swayshell import firewalld_dbus as dbus

PKEXEC = "/usr/bin/pkexec"
CMD = "/usr/bin/firewall-cmd"
GDBUS = dbus.GDBUS_PATHS[0]
ENV_PREFIX = ["/usr/bin/env", "LC_ALL=C", "LANG=C", "LANGUAGE="]
BINS = {"pkexec": PKEXEC, "ufw": "", "firewall_cmd": CMD, "systemctl": "", "systemd_run": "", "foot": ""}
BAD_NAMES = ("", "lo", "-eth0", "..", "a..b", "eth0;id", "eth 0", "eth0/1", "eth+", "eth0:1",
             "a" * 16, "eth0\n", "é0", None, 3)


def setUpModule():
    forbid_host_ufw_reads(fw)


class FakeFirewalld:
    """A runner that keeps the interface bindings, as firewalld and pkexec would answer."""

    def __init__(self, bound=None, *, write_error="", permanent_code=0, apply=True, targets=None, unreadable=(),
                 rules=None):
        self.bound = dict({"enp1s0": "public"} if bound is None else bound)
        self.zones = ["home", "public", "work"]
        # The target firewalld reports for a zone in execution (a zone not listed has "default"), its rich rules
        # (none when not listed), and the zones whose settings cannot be read.
        self.targets = dict(targets or {})
        self.rules = dict(rules or {})
        self.unreadable = tuple(unreadable)
        self.write_error = write_error
        self.permanent_code = permanent_code
        self.apply = apply
        self.calls = []
        # The privileged commands that came with the C language set by the wrapper (there is no systemd-run).
        self.language_fixed = []

    def active(self):
        zones = {}
        for name, zone in self.bound.items():
            zones.setdefault(zone, {"interfaces": []})["interfaces"].append(name)
        return zones

    def __call__(self, argv, timeout=15):
        argv = list(argv)
        if argv[:len(ENV_PREFIX)] == ENV_PREFIX:
            argv = argv[len(ENV_PREFIX):]
            self.language_fixed.append(argv)
        self.calls.append(argv)
        if argv[0] == PKEXEC:
            return fw.CommandResult(self.permanent_code, "", "Error: simulated" if self.permanent_code else "")
        method = argv[argv.index("--method") + 1].rsplit(".", 1)[1]
        if method == "changeZoneOfInterface":
            if self.write_error:
                return fw.CommandResult(1, "", self.write_error)
            zone, name = (item.strip("'") for item in argv[-2:])
            if self.apply:
                self.bound[name] = zone
            return fw.CommandResult(0, "(" + repr(zone) + ",)")
        if method == "getZoneSettings2":
            zone = argv[-1].strip("'")
            if zone in self.unreadable:
                return fw.CommandResult(1, "", "Error: simulated")
            rich = ", 'rules_str': <" + repr(list(self.rules[zone])) + ">" if self.rules.get(zone) else ""
            return fw.CommandResult(0, "({'target': <" + repr(self.targets.get(zone, "default")) + ">" + rich + "},)")
        value ={"NameHasOwner": "true", "getDefaultZone": "'public'", "getZones": repr(self.zones),
                 "getActiveZones": repr(self.active())}[method]
        return fw.CommandResult(0, "(" + value + ",)")

    @property
    def privileged(self):
        return [call for call in self.calls if call[0] == PKEXEC]

    @property
    def writes(self):
        return [call for call in self.calls if call[0] == GDBUS and "--interactive" in call]

    @property
    def methods(self):
        return [call[call.index("--method") + 1].rsplit(".", 1)[1] for call in self.calls if call[0] == GDBUS]


class InterfaceCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.net = Path(directory.name)
        for name in ("lo", "enp1s0", "wlp2s0"):
            (self.net / name).mkdir()
        (self.net / "bonding_masters").write_text("", encoding="utf-8")
        for target, name, value in (
                (fw, "SYS_CLASS_NET_DIR", self.net),
                (dbus.os.path, "isfile", lambda path: True),
                (dbus.os, "access", lambda *args: True)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def client(self, fake):
        return dbus.FirewalldClient(runner=fake, use_gio=False)

    def status(self, fake):
        with patch.object(fw, "detect_backend", return_value="firewalld"):
            return fw.read_status(binaries=BINS, runner=fake, dbus_client=self.client(fake))

    def apply(self, fake, args):
        with patch.object(fw, "detect_backend", return_value="firewalld"):
            return fw.perform_action("set-interface", list(args), binaries=BINS, runner=fake,
                                     no_new_privs=False, dbus_client=self.client(fake))


class ReadInterfacesTests(InterfaceCase):
    def test_unprivileged_status_lists_every_interface_with_its_zone(self):
        fake = FakeFirewalld({"enp1s0": "home", "tun0": "work"})
        state = self.status(fake)
        self.assertEqual(state["interfaces"], [
            {"name": "enp1s0", "zone": "home", "assigned": True},
            {"name": "tun0", "zone": "work", "assigned": True},
            {"name": "wlp2s0", "zone": "public", "assigned": False},
        ])
        self.assertEqual(fake.privileged, [])
        self.assertEqual(fake.writes, [])
        self.assertNotIn("getZoneSettings2", fake.methods)

    def test_names_that_cannot_be_assigned_are_not_offered(self):
        state = self.status(FakeFirewalld({"eth+": "home"}))
        self.assertEqual([item["name"] for item in state["interfaces"]], ["enp1s0", "wlp2s0"])

    def zones_by_name(self, bound):
        (self.net / "eth0").mkdir(exist_ok=True)
        return {item["name"]: (item["zone"], item["assigned"])
                for item in self.status(FakeFirewalld(bound))["interfaces"]}

    def test_a_wildcard_binding_gives_its_zone_to_the_interfaces_it_matches(self):
        self.assertEqual(self.zones_by_name({"eth+": "home"}), {
            "enp1s0": ("public", False), "eth0": ("home", True), "wlp2s0": ("public", False)})

    def test_an_exact_binding_against_a_wildcard_of_another_zone_is_unknown(self):
        # firewalld applies the first matching rule by priority and zone name, not the exact binding.
        for bound in ({"eth+": "dmz", "eth0": "work"}, {"eth+": "work", "eth0": "dmz"}):
            with self.subTest(bound=bound):
                self.assertEqual(self.zones_by_name(bound)["eth0"], ("", True))

    def test_an_exact_binding_and_a_wildcard_of_its_zone_keep_it(self):
        self.assertEqual(self.zones_by_name({"eth+": "work", "eth0": "work"})["eth0"], ("work", True))

    def test_wildcards_of_different_zones_leave_the_zone_unknown(self):
        zones = self.zones_by_name({"eth+": "home", "e+": "work"})
        self.assertEqual(zones["eth0"], ("", True))
        self.assertEqual(zones["enp1s0"], ("work", True))
        self.assertEqual(zones["wlp2s0"], ("public", False))

    def test_wildcards_of_one_zone_agree(self):
        self.assertEqual(self.zones_by_name({"eth+": "home", "e+": "home"})["eth0"], ("home", True))

    def test_malformed_active_zones_are_not_taken_for_unassigned_interfaces(self):
        for reply in ({"home": []}, {"home": {"interfaces": "eth0"}}, {"home": {"interfaces": [3]}}):
            with self.subTest(reply=reply):
                fake = FakeFirewalld()
                fake.active = lambda reply=reply: reply
                payload = fw._base_payload("firewalld", BINS)
                with self.assertRaises(dbus.FirewalldDBusError):
                    fw._read_firewalld_dbus(payload, self.client(fake), self.net)

    def test_a_missing_sysfs_directory_keeps_the_bound_interfaces(self):
        with patch.object(fw, "SYS_CLASS_NET_DIR", self.net / "absent"):
            state = self.status(FakeFirewalld({"enp1s0": "home"}))
        self.assertEqual(state["interfaces"], [{"name": "enp1s0", "zone": "home", "assigned": True}])

    def cli_runner(self, *, active_code=0, all_code=0):
        answers = {
            "--state": "running", "--get-default-zone": "public", "--get-zones": "home public work",
            "--get-active-zones": "home\n  interfaces: enp1s0\n  sources: 10.0.0.0/8\n",
            "--list-all-zones": "home (active)\n  target: default\n  interfaces: enp1s0\n"
                                "public (default)\n  target: default\n  interfaces: \n",
            "--list-all": "public (default)\n  target: default\n  interfaces: \n",
        }

        def run(argv, timeout=15):
            option = argv[-1]
            code = active_code if option == "--get-active-zones" else all_code if option == "--list-all-zones" else 0
            return fw.CommandResult(code, "" if code else answers[option])
        return run

    def read_cli(self, runner, privileged=False):
        return fw._read_firewalld_cmd(fw._base_payload("firewalld", BINS), BINS, runner, privileged,
                                      False, self.net)["interfaces"]

    def test_the_cli_fallback_gives_the_same_list(self):
        expected = [{"name": "enp1s0", "zone": "home", "assigned": True},
                    {"name": "wlp2s0", "zone": "public", "assigned": False}]
        for privileged, codes in ((False, {}), (True, {}), (True, {"all_code": 1})):
            with self.subTest(privileged=privileged, codes=codes):
                self.assertEqual(self.read_cli(self.cli_runner(**codes), privileged), expected)

    def test_unreadable_bindings_are_unknown_not_default(self):
        self.assertEqual(self.read_cli(self.cli_runner(active_code=1)), [])
        self.assertEqual(self.read_cli(self.cli_runner(active_code=1, all_code=1), True), [])

    def test_a_stopped_or_absent_firewalld_has_no_list(self):
        self.assertEqual(fw._base_payload("ufw", BINS)["interfaces"], [])


class ValidationTests(InterfaceCase):
    def test_valid_names(self):
        for name in ("enp1s0", "wlp2s0", "eth0.100", "br-1a2b3c", "virbr0", "a" * 15):
            self.assertEqual(fw.validate_interface(name), name)

    def test_invalid_names_never_reach_any_transport(self):
        for name in BAD_NAMES:
            with self.subTest(name=name):
                with self.assertRaises(fw.FirewallError):
                    fw.validate_interface(name)
                for args in ([name, "home", "--permanent"], [name, "home"]):
                    fake = FakeFirewalld()
                    state = self.apply(fake, args)
                    self.assertEqual((state["ok"], state["messageKey"]), (False, "firewall.interface_invalid"))
                    self.assertEqual((fake.writes, fake.privileged), ([], []))

    def test_invalid_zone_or_argument_count(self):
        for args, key in ((["enp1s0", "../etc"], "firewall.zone_invalid"),
                          (["enp1s0", ""], "firewall.zone_invalid"),
                          (["enp1s0", "-x"], "firewall.zone_invalid"),
                          (["enp1s0"], "firewall.action_invalid"),
                          (["enp1s0", "home", "extra"], "firewall.action_invalid")):
            with self.subTest(args=args):
                fake = FakeFirewalld()
                state = self.apply(fake, args)
                self.assertEqual((state["ok"], state["messageKey"]), (False, key))
                self.assertEqual((fake.writes, fake.privileged), ([], []))

    def test_the_privileged_builder_validates_again(self):
        self.assertEqual(fw.argv_firewalld_interface_permanent("home", "enp1s0", binaries=BINS, target="default"),
                         [PKEXEC, CMD, "--permanent", "--zone=home", "--change-interface=enp1s0"])
        for zone, name in (("home", "lo"), ("a b", "enp1s0")):
            with self.assertRaises(fw.FirewallError):
                fw.argv_firewalld_interface_permanent(zone, name, binaries=BINS, target="default")

    def test_the_privileged_builder_never_persists_a_zone_that_accepts_everything(self):
        # Called directly, the pkexec step is the last place that can refuse it (#467): "trusted", a target
        # ACCEPT and a target that is not known (not given, empty or something else) all fail closed.
        for zone, target, key in (("trusted", "default", "firewall.zone_open_refused"),
                                  ("trusted", None, "firewall.zone_open_refused"),
                                  ("lab", "ACCEPT", "firewall.zone_open_refused"),
                                  ("lab", "accept", "firewall.zone_open_refused"),
                                  ("lab", None, "firewall.zone_target_unknown"),
                                  ("lab", "", "firewall.zone_target_unknown"),
                                  ("lab", "CONTINUE", "firewall.zone_target_unknown")):
            with self.subTest(zone=zone, target=target):
                with self.assertRaises(fw.FirewallError) as refused:
                    fw.argv_firewalld_interface_permanent(zone, "enp1s0", binaries=BINS, target=target)
                self.assertEqual(str(refused.exception), key)
        with self.assertRaises(fw.FirewallError):
            fw.argv_firewalld_interface_permanent("home", "enp1s0", binaries=BINS)

    def test_the_privileged_builder_takes_accept_only_with_a_verified_final_reject(self):
        self.assertEqual(
            fw.argv_firewalld_interface_permanent("nm-shared", "virbr0", binaries=BINS, target="ACCEPT",
                                                  rejects_rest=True),
            [PKEXEC, CMD, "--permanent", "--zone=nm-shared", "--change-interface=virbr0"])
        # Only the verified True counts: anything else is the open zone it was before.
        for rejects_rest in (False, None, "yes", 1):
            with self.subTest(rejects_rest=rejects_rest), self.assertRaises(fw.FirewallError) as refused:
                fw.argv_firewalld_interface_permanent("nm-shared", "virbr0", binaries=BINS, target="ACCEPT",
                                                      rejects_rest=rejects_rest)
            self.assertEqual(str(refused.exception), "firewall.zone_open_refused")
        # The final reject does not make the "trusted" zone or an unknown target acceptable.
        for zone, target in (("trusted", "ACCEPT"), ("lab", "CONTINUE"), ("lab", None)):
            with self.subTest(zone=zone, target=target), self.assertRaises(fw.FirewallError):
                fw.argv_firewalld_interface_permanent(zone, "virbr0", binaries=BINS, target=target,
                                                      rejects_rest=True)

    def test_the_client_method_validates_and_uses_a_fixed_write_method(self):
        self.assertEqual(dbus.METHODS["changeZoneOfInterface"], (dbus.ZONE_INTERFACE, "(ss)"))
        self.assertIn("changeZoneOfInterface", dbus.WRITE_METHODS)
        for zone, name in (("home", "eth0;id"), ("..", "eth0")):
            fake = FakeFirewalld()
            with self.assertRaises(fw.FirewallError):
                self.client(fake).change_zone_of_interface(zone, name)
            self.assertEqual(fake.calls, [])

    def test_the_client_method_never_binds_the_trusted_zone(self):
        fake = FakeFirewalld()
        with self.assertRaises(fw.FirewallError) as refused:
            self.client(fake).change_zone_of_interface("trusted", "enp1s0")
        self.assertEqual(str(refused.exception), "firewall.zone_open_refused")
        self.assertEqual(fake.calls, [])


class ApplyTests(InterfaceCase):
    def test_runtime_change_is_one_dbus_write_and_a_readback_without_privileges(self):
        for args in (["enp1s0", "home"], ["enp1s0", "home", "--runtime"]):
            with self.subTest(args=args):
                fake = FakeFirewalld()
                state = self.apply(fake, args)
                self.assertEqual((state["ok"], state["messageKey"]), (True, "firewall.interface_saved"))
                self.assertEqual([call[-2:] for call in fake.writes], [["'home'", "'enp1s0'"]])
                self.assertEqual(fake.privileged, [])
                # The only read of settings is the target of the zone to choose, before the write.
                self.assertEqual(fake.methods.count("getZoneSettings2"), 1)
                self.assertLess(fake.methods.index("getZoneSettings2"), fake.methods.index("changeZoneOfInterface"))
                self.assertIn({"name": "enp1s0", "zone": "home", "assigned": True}, state["interfaces"])

    def test_permanent_change_adds_only_the_exact_pkexec_command(self):
        fake = FakeFirewalld()
        state = self.apply(fake, ["wlp2s0", "work", "--permanent"])
        self.assertTrue(state["ok"])
        self.assertEqual(fake.privileged,
                         [[PKEXEC, CMD, "--permanent", "--zone=work", "--change-interface=wlp2s0"]])
        # Without systemd-run the command still runs in the C language: the answer is read in it.
        self.assertEqual(fake.language_fixed, fake.privileged)

    def test_a_zone_with_accept_and_a_final_reject_is_bound_and_persisted_but_one_without_it_is_not(self):
        # nm-shared and libvirt are ACCEPT plus a last reject of the rest: they filter (#467).
        fake = FakeFirewalld(targets={"nm-shared": "ACCEPT", "lab": "ACCEPT"},
                             rules={"nm-shared": ['rule priority="32767" reject'],
                                    "lab": ['rule priority="32767" family="ipv6" reject']})
        state = self.apply(fake, ["wlp2s0", "nm-shared", "--permanent"])
        self.assertTrue(state["ok"])
        self.assertEqual(fake.bound["wlp2s0"], "nm-shared")
        self.assertEqual(fake.privileged,
                         [[PKEXEC, CMD, "--permanent", "--zone=nm-shared", "--change-interface=wlp2s0"]])
        refused = self.apply(fake, ["enp1s0", "lab", "--permanent"])
        self.assertEqual((refused["ok"], refused["messageKey"]), (False, "firewall.zone_open_refused"))
        self.assertEqual(fake.bound["enp1s0"], "public")
        self.assertEqual(len(fake.privileged), 1)

    def test_already_in_that_zone_still_saves_it_permanently(self):
        fake = FakeFirewalld({"enp1s0": "home"},
                             write_error="org.fedoraproject.FirewallD1.Exception: ZONE_ALREADY_SET: home")
        state = self.apply(fake, ["enp1s0", "home", "--permanent"])
        self.assertEqual((state["ok"], state["messageKey"]), (True, "firewall.interface_saved"))
        self.assertEqual(len(fake.privileged), 1)

    def test_a_failed_runtime_write_never_reaches_pkexec(self):
        for error, key in (("NotAuthorized", "firewall.runtime_denied"),
                           ("Request dismissed", "firewall.runtime_cancelled"),
                           ("NoReply", "firewall.runtime_uncertain"),
                           # firewalld checks the zone before unbinding: a definite rejection.
                           ("org.fedoraproject.FirewallD1.Exception: INVALID_ZONE: home", "firewall.zone_invalid"),
                           ("ServiceUnknown", "firewall.unavailable")):
            with self.subTest(error=error):
                fake = FakeFirewalld(write_error=error)
                state = self.apply(fake, ["enp1s0", "home", "--permanent"])
                self.assertEqual((state["ok"], state["messageKey"]), (False, key))
                self.assertEqual(len(fake.writes), 1)
                self.assertEqual(fake.privileged, [])

    def test_a_failed_permanent_step_is_reported_as_partial(self):
        state = self.apply(FakeFirewalld(permanent_code=1), ["enp1s0", "home", "--permanent"])
        self.assertEqual((state["ok"], state["messageKey"]), (False, "firewall.interface_partial"))
        self.assertIn("firewall.action_failed", state["detail"])

    def test_a_missing_polkit_agent_keeps_its_key_so_the_terminal_is_offered(self):
        fake = FakeFirewalld(permanent_code=127)
        with patch.object(fw, "_missing_polkit_agent_error", return_value=True):
            state = self.apply(fake, ["enp1s0", "home", "--permanent"])
        self.assertEqual((state["ok"], state["messageKey"]), (False, "firewall.polkit_agent_missing"))

    def test_an_accepted_write_that_is_not_read_back_is_uncertain(self):
        state = self.apply(FakeFirewalld(apply=False), ["enp1s0", "home"])
        self.assertEqual((state["ok"], state["messageKey"]), (False, "firewall.change_uncertain"))

    def test_a_zone_that_a_wildcard_contradicts_is_not_reported_as_in_use(self):
        for scope, privileged in (("--runtime", 0), ("--permanent", 1)):
            with self.subTest(scope=scope):
                fake = FakeFirewalld({"enp+": "home"})
                state = self.apply(fake, ["enp1s0", "work", scope])
                self.assertEqual((state["ok"], state["messageKey"]), (False, "firewall.change_uncertain"))
                self.assertEqual(len(fake.privileged), privileged)
                self.assertIn({"name": "enp1s0", "zone": "", "assigned": True}, state["interfaces"])

    def test_an_interface_never_goes_to_a_zone_that_accepts_everything(self):
        # The "trusted" zone and a zone whose target is ACCEPT leave the interface unfiltered (#467).
        # The administrator's directory is not readable by the user (/etc/firewalld is 0750 root on Fedora): the
        # target is the one firewalld reports in execution, never the one of a file (#467).
        with tempfile.TemporaryDirectory() as vendor, tempfile.TemporaryDirectory() as config, \
                contextlib.ExitStack() as restore:
            Path(config, "lab.xml").write_text('<zone target="ACCEPT"/>', encoding="utf-8")
            restore.callback(Path(config).chmod, 0o700)
            Path(config).chmod(0)
            with patch.object(fw, "FIREWALLD_VENDOR_DIR", Path(vendor)), \
                    patch.object(fw, "FIREWALLD_CONFIG_DIR", Path(config)):
                for zone, key in (("trusted", "firewall.zone_open_refused"), ("lab", "firewall.zone_open_refused"),
                                  ("mystery", "firewall.zone_target_unknown"),
                                  ("blank", "firewall.zone_target_unknown")):
                    for scope in (["--runtime"], ["--permanent"]):
                        with self.subTest(zone=zone, scope=scope):
                            fake = FakeFirewalld(targets={"lab": "ACCEPT", "blank": ""}, unreadable=("mystery",))
                            state = self.apply(fake, ["enp1s0", zone, *scope])
                            self.assertEqual((state["ok"], state["messageKey"]), (False, key))
                            self.assertEqual(fake.bound, {"enp1s0": "public"})
                            self.assertEqual(fake.privileged, [])
                            self.assertEqual(fake.writes, [])
                            with self.assertRaises(fw.FirewallError) as refused:
                                fw.preview_action("set-interface", ["enp1s0", zone, *scope],
                                                  backend="firewalld", binaries=BINS, env={},
                                                  dbus_client=self.client(fake))
                            self.assertEqual(str(refused.exception), key)

    def test_the_permanent_step_reads_the_target_again(self):
        # The zone changed to ACCEPT between the runtime step and the privileged one: nothing is persisted.
        fake = FakeFirewalld()
        reads = []
        original = fake.__call__

        def runner(argv, timeout=15):
            if "getZoneSettings2" in " ".join(argv):
                reads.append(argv[-1])
                if len(reads) > 1:
                    fake.targets["work"] = "ACCEPT"
            return original(argv, timeout)

        with patch.object(fw, "detect_backend", return_value="firewalld"):
            state = fw.perform_action("set-interface", ["wlp2s0", "work", "--permanent"], binaries=BINS,
                                      runner=runner, no_new_privs=False, dbus_client=self.client(runner))
        self.assertEqual(reads, ["'work'", "'work'"])
        self.assertEqual(fake.privileged, [])
        self.assertFalse(state["ok"])
        self.assertEqual(state["messageKey"], "firewall.interface_partial")
        self.assertIn("firewall.zone_open_refused", state["detail"])

    def test_ufw_has_no_interface_zones(self):
        fake = FakeFirewalld()
        with patch.object(fw, "detect_backend", return_value="ufw"):
            state = fw.perform_action("set-interface", ["enp1s0", "home"],
                                      binaries=dict(BINS, ufw="/usr/sbin/ufw"), runner=lambda *a, **k:
                                      fw.CommandResult(1), no_new_privs=False,
                                      ufw_conf_path=os.devnull, ufw_default_path=os.devnull)
        self.assertEqual((state["ok"], state["messageKey"]), (False, "firewall.action_invalid"))
        self.assertEqual(fake.calls, [])


class PreviewTests(InterfaceCase):
    def preview(self, args, **options):
        options.setdefault("dbus_client", self.client(FakeFirewalld()))
        return fw.preview_action("set-interface", args, backend="firewalld", binaries=BINS, env={},
                                 **options)["steps"]

    def test_preview_shows_exactly_what_runs(self):
        for scope, kinds in ((["--runtime"], ["dbus"]), (["--permanent"], ["dbus", "argv"])):
            with self.subTest(scope=scope):
                args = ["enp1s0", "home", *scope]
                steps = self.preview(args)
                fake = FakeFirewalld()
                self.apply(fake, args)
                self.assertEqual([step["type"] for step in steps], kinds)
                self.assertEqual(steps[0]["method"], "changeZoneOfInterface")
                self.assertEqual(steps[0]["arguments"], fake.writes[0][-2:])
                self.assertEqual([step["argv"] for step in steps[1:]], fake.privileged)

    def test_preview_rejects_what_the_action_rejects(self):
        for args in (["lo", "home"], ["enp1s0", ".."], ["enp1s0"]):
            with self.subTest(args=args), self.assertRaises(fw.FirewallError):
                self.preview(args)

    def test_texts_exist_in_both_languages(self):
        keys = ("interfaces", "interface_hint", "interface_assigned", "interface_default", "interface_zone",
                "interface_assign", "confirm_interface", "interface_duration", "interface_saved",
                "interface_partial", "interface_invalid", "confirm_interface_same", "duration",
                "interface_unknown")
        for language in ("es", "en"):
            table = json.loads((ROOT / "i18n" / (language + ".json")).read_text(encoding="utf-8"))
            for key in keys:
                self.assertTrue(table.get("firewall." + key, "").strip(), (language, key))


if __name__ == "__main__":
    unittest.main()
