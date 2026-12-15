"""Simulated system-bus replies: no live daemon, authentication or writes."""

from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
from swayshell import firewall as fw
from swayshell import firewalld_dbus as dbus


class ReplyTests(unittest.TestCase):
    def test_real_gvariant_shapes(self):
        samples = {
            "('public',)": "public",
            "(true,)": True,
            "(@a{sa{sas}} {},)": {},
            "({'home': {'interfaces': ['eth0'], 'sources': @as []}},)":
                {"home": {"interfaces": ["eth0"], "sources": []}},
            "({'services': <['ssh']>, 'ports': <[('80', 'tcp')]>, 'forward': <true>, "
            "'rich_rules': <@as []>, 'ingress-priority': <int32 -1>},)":
                {"services": ["ssh"], "ports": [["80", "tcp"]], "forward": True,
                 "rich_rules": [], "ingress-priority": -1},
            r'''(['rule family="ipv4" source address="10.0.0.0/8" accept', "a'b"],)''':
                ['rule family="ipv4" source address="10.0.0.0/8" accept', "a'b"],
        }
        for reply, expected in samples.items():
            with self.subTest(reply=reply):
                self.assertEqual(dbus.parse_reply(reply), expected)

    def test_rejects_malformed_oversized_and_executable_text(self):
        for text in ("__import__('os').system('id')", "('public',) junk", "(<>,)",
                     "({'x' 'y'},)", "(['x' 'y'],)", "(", "(1, 2)",
                     "(" * 40 + "1" + ")" * 40, " " * 1048577):
            with self.subTest(text=text[:40]), self.assertRaises(ValueError):
                dbus.parse_reply(text)


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.runner = Mock(return_value=fw.CommandResult(0, "('public',)"))
        self.client = dbus.FirewalldClient(runner=self.runner, use_gio=False)
        self.path = patch.object(dbus.os.path, "isfile", return_value=True)
        self.access = patch.object(dbus.os, "access", return_value=True)
        self.path.start()
        self.access.start()
        self.addCleanup(self.path.stop)
        self.addCleanup(self.access.stop)

    def test_fixed_read_only_methods_and_typed_arguments(self):
        for method, args, name in (
            (self.client.get_default_zone, (), "getDefaultZone"),
            (self.client.get_active_zones, (), "getActiveZones"),
            (self.client.get_zones, (), "getZones"),
            (self.client.get_zone_settings, ("public",), "getZoneSettings2"),
            (self.client.get_services, ("public",), "getServices"),
            (self.client.query_port, ("public", "80", "tcp"), "queryPort"),
        ):
            method(*args)
            argv = self.runner.call_args.args[0]
            interface = dbus.BUS_NAME if name == "getDefaultZone" else dbus.ZONE_INTERFACE
            self.assertEqual(argv, ["/usr/bin/gdbus", "call", "--system", "--dest", dbus.BUS_NAME,
                                   "--object-path", dbus.OBJECT_PATH, "--method", interface + "." + name,
                                   "--timeout", "3", *[repr(arg) for arg in args]])
            self.assertEqual(self.runner.call_args.kwargs, {"timeout": 4})
        self.assertEqual(self.client.get_default_zone(), "public")

    def test_arguments_remain_literal_and_no_shell_is_used(self):
        zone = "'; $(id) --method evil"
        with patch.object(dbus.subprocess, "run", return_value=SimpleNamespace(
                returncode=0, stdout="([],)", stderr="")) as run:
            dbus.FirewalldClient(use_gio=False).get_services(zone)
        self.assertEqual(run.call_args.args[0][-1], repr(zone))
        self.assertNotIn("shell", run.call_args.kwargs)
        self.assertEqual(run.call_args.kwargs["timeout"], 4)

    def test_clear_error_categories(self):
        for result, kind in (
            (fw.CommandResult(1, "", "org.freedesktop.DBus.Error.ServiceUnknown"), "unavailable"),
            (fw.CommandResult(1, "", "org.freedesktop.DBus.Error.AccessDenied"), "denied"),
            (fw.CommandResult(1, "", "org.fedoraproject.FirewallD1.NotAuthorizedException"), "denied"),
            (fw.CommandResult(-1), "timeout"),
            (fw.CommandResult(1, "", "org.freedesktop.DBus.Error.NoReply"), "timeout"),
            (fw.CommandResult(0, "invalid"), "failed"),
            (fw.CommandResult(0, r"('\xzz',)"), "failed"),
        ):
            self.runner.return_value = result
            with self.subTest(kind=kind), self.assertRaises(dbus.FirewalldDBusError) as raised:
                self.client.get_active_zones()
            self.assertEqual(raised.exception.kind, kind)
        self.runner.side_effect = subprocess.TimeoutExpired("gdbus", 4)
        with self.assertRaises(dbus.FirewalldDBusError) as raised:
            self.client.get_default_zone()
        self.assertEqual(raised.exception.kind, "timeout")

    def test_missing_gdbus(self):
        with patch.object(dbus.os.path, "isfile", return_value=False):
            with self.assertRaises(dbus.FirewalldDBusError) as raised:
                self.client.get_default_zone()
        self.assertEqual(raised.exception.kind, "unavailable")
        self.runner.assert_not_called()

    def test_missing_pygobject_selects_gdbus_without_dependencies(self):
        with patch.dict(sys.modules, {"gi": None, "gi.repository": None}), \
                patch.dict(dbus.os.environ, {"PATH": ""}):
            client = dbus.FirewalldClient(runner=self.runner)
            self.assertIsNone(client.gio)
            self.assertEqual(client.get_default_zone(), "public")
            self.runner.assert_called_once()

    def test_gdbus_process_timeout_is_capped_by_remaining_read_budget(self):
        self.client.deadline = 10
        with patch.object(dbus.time, "monotonic", return_value=9.75):
            self.assertEqual(self.client.get_default_zone(), "public")
        self.assertEqual(self.runner.call_args.kwargs["timeout"], 0.25)
        self.assertEqual(self.runner.call_args.args[0][-1], "1")

    def test_expired_read_budget_does_not_start_another_call(self):
        self.client.deadline = 10
        with patch.object(dbus.time, "monotonic", return_value=10):
            with self.assertRaises(dbus.FirewalldDBusError) as raised:
                self.client.get_default_zone()
        self.assertEqual(raised.exception.kind, "timeout")
        self.runner.assert_not_called()

    def test_gio_bus_acquisition_and_call_share_remaining_read_budget(self):
        gio = Mock()
        gio.bus_get_sync.return_value.call_sync.return_value.unpack.return_value = ("public",)
        self.client.gio, self.client.glib = gio, Mock()
        self.client.deadline = 10
        with patch.object(dbus.time, "monotonic", side_effect=[9.5, 9.5, 9.75]), \
                patch.object(dbus.threading, "Timer") as timer:
            self.assertEqual(self.client.get_default_zone(), "public")
        self.assertEqual(timer.call_args.args[0], 0.5)
        self.assertEqual(gio.bus_get_sync.return_value.call_sync.call_args.args[7], 250)
        timer.return_value.cancel.assert_called_once()

    def test_gio_uses_system_bus_signatures_deadlines_and_no_autostart(self):
        gio = Mock()
        gio.BusType.SYSTEM = 1
        gio.DBusCallFlags.NO_AUTO_START = 2
        connection = gio.bus_get_sync.return_value
        connection.call_sync.return_value.unpack.return_value = (True,)
        glib = Mock()
        self.client.gio, self.client.glib = gio, glib
        self.assertTrue(self.client.query_port("public", "80", "tcp"))
        glib.Variant.assert_called_once_with("(sss)", ("public", "80", "tcp"))
        args = connection.call_sync.call_args.args
        self.assertEqual(args[:4], (dbus.BUS_NAME, dbus.OBJECT_PATH, dbus.ZONE_INTERFACE, "queryPort"))
        self.assertEqual(args[6], 2)
        self.assertGreater(args[7], 0)
        self.assertLessEqual(args[7], 3000)
        self.runner.assert_not_called()
        connection.call_sync.side_effect = RuntimeError("Operation was cancelled")
        with self.assertRaises(dbus.FirewalldDBusError) as raised:
            self.client.get_default_zone()
        self.assertEqual(raised.exception.kind, "timeout")


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.get_default_zone.return_value = "public"
        self.client.get_active_zones.return_value = {"home": {"interfaces": ["eth0"], "sources": []}}
        self.client.get_zones.return_value = ["home", "public", "unused"]
        self.settings = {
            "target": "default", "services": ["ssh", "https"], "ports": [["8080", "tcp"]],
            "source-ports": [["53", "udp"]], "protocols": ["gre"], "interfaces": ["eth0"],
            "sources": ["10.0.0.0/8"], "forward": True, "masquerade": True,
            "icmp-block-inversion": True, "icmp-blocks": ["echo-request"],
            "forward-ports": [["80", "tcp", "8080", "192.0.2.1"]],
            "rich_rules": ['rule family="ipv4" source address="10.0.0.0/8" accept'],
        }
        self.client.get_zone_settings.return_value = self.settings
        self.runner = Mock(side_effect=AssertionError("CLI must not run"))
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        (Path(self.directory.name) / "public.xml").write_text('<zone><service name="ssh"/></zone>')

    def status(self, **kwargs):
        return fw.read_status(binaries={"firewall_cmd": "/usr/bin/firewall-cmd"},
                              runner=self.runner, dbus_client=self.client,
                              firewalld_vendor_dir=self.directory.name, **kwargs)

    def test_prefers_dbus_and_preserves_complete_cli_json(self):
        result = self.status(privileged=True)
        self.runner.assert_not_called()
        self.assertEqual(result["ruleZones"], ["public", "home"])
        self.assertEqual(result["zones"], ["home", "public", "unused"])
        self.assertEqual(self.client.get_zone_settings.call_args_list, [(("public",),), (("home",),)])
        # An independent CLI sample verifies the full JSON including rule ids and metadata.
        zone_body = '''
  target: default
  icmp-block-inversion: yes
  interfaces: eth0
  sources: 10.0.0.0/8
  services: ssh https
  ports: 8080/tcp
  protocols: gre
  forward: yes
  masquerade: yes
  forward-ports:
    port=80:proto=tcp:toport=8080:toaddr=192.0.2.1
  source-ports: 53/udp
  icmp-blocks: echo-request
  rich rules:
    rule family="ipv4" source address="10.0.0.0/8" accept
'''
        samples = {"--state": "running", "--get-default-zone": "public",
                   "--get-zones": "home public unused",
                   "--list-all-zones": "public (default)" + zone_body + "home (active)" + zone_body}
        self.client.get_default_zone.side_effect = dbus.FirewalldDBusError("unavailable")
        self.runner.side_effect = lambda argv, **_: fw.CommandResult(0, samples[argv[-1]])
        self.assertEqual(result, self.status())

    def test_each_dbus_failure_falls_back_without_partial_payload(self):
        for kind in ("unavailable", "denied", "timeout", "failed"):
            self.client.get_zone_settings.side_effect = dbus.FirewalldDBusError(kind)
            self.runner.side_effect = lambda argv, **_: fw.CommandResult(252, "not running")
            result = self.status()
            self.assertFalse(result["active"])
            self.assertTrue(result["rulesLoaded"])
            self.assertEqual(result["rules"], [])
            self.assertEqual(result["detail"], "")

    def test_error_details_when_both_transports_fail(self):
        self.runner.side_effect = lambda argv, **_: fw.CommandResult(1, "", "Permission denied")
        for kind in ("unavailable", "denied", "timeout"):
            error = dbus.FirewalldDBusError(kind)
            self.client.get_default_zone.side_effect = error
            result = self.status()
            self.assertFalse(result["ok"])
            self.assertFalse(result["rulesLoaded"])
            self.assertIn(str(error), result["detail"])
            self.assertIn("Permission denied", result["detail"])
            self.assertEqual(result["messageKey"], "firewall." + kind)

    def test_cli_rule_error_is_preserved_with_dbus_failure(self):
        self.client.get_default_zone.side_effect = dbus.FirewalldDBusError("unavailable")
        responses = {"--state": fw.CommandResult(0, "running"),
                     "--get-default-zone": fw.CommandResult(0, "public"),
                     "--get-zones": fw.CommandResult(0, "public")}
        self.runner.side_effect = lambda argv, **_: responses.get(
            argv[-1], fw.CommandResult(1, "", "CLI runtime configuration error"))
        result = self.status()
        self.assertFalse(result["rulesLoaded"])
        self.assertIn("CLI runtime configuration error", result["detail"])
        self.assertIn("D-Bus", result["detail"])

    def test_whole_dbus_read_exhausts_budget_and_falls_back(self):
        now = 0
        calls = []
        replies = {"getDefaultZone": "('public',)",
                   "getActiveZones": "({'home': {}},)",
                   "getZones": "(['public', 'home'],)",
                   "getZoneSettings2": "({},)"}

        def slow_bus(argv, timeout):
            nonlocal now
            calls.append((argv, timeout))
            now += 2
            return fw.CommandResult(0, replies[argv[argv.index("--method") + 1].split(".")[-1]])

        self.client = dbus.FirewalldClient(runner=slow_bus, use_gio=False)
        self.runner.side_effect = lambda argv, **_: fw.CommandResult(252, "not running")
        with patch.object(dbus.time, "monotonic", side_effect=lambda: now), \
                patch.object(dbus.os.path, "isfile", return_value=True), \
                patch.object(dbus.os, "access", return_value=True):
            result = self.status()
        self.assertEqual(now, 8)
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[-1][1], 2)
        self.assertEqual(calls[-1][0][-1], repr("public"))
        self.runner.assert_called_once()
        self.assertFalse(result["active"])
        self.assertTrue(result["rulesLoaded"])
        self.assertEqual(result["rules"], [])

    def test_empty_active_zones_still_reads_default(self):
        self.client.get_active_zones.return_value = {}
        self.assertEqual(self.status()["ruleZones"], ["public"])

    def test_malformed_dbus_settings_and_zone_names_fall_back(self):
        self.runner.side_effect = lambda argv, **_: fw.CommandResult(252, "not running")
        for settings in (None, {"services": "ssh"}, {"ports": [["80"]]},
                         {"services": ["ssh\nhome"]}, {"forward": "false"},
                         {"forward-ports": ["bad"]}):
            self.client.get_zone_settings.return_value = settings
            self.assertFalse(self.status()["active"])
        self.client.get_default_zone.return_value = "../bad"
        self.assertFalse(self.status()["active"])


class RuntimeTransportTests(unittest.TestCase):
    def test_runtime_methods_use_fixed_signatures_and_interactive_auth(self):
        cases = (
            ("add_port", ("public", "8000-8010", "udp"), "addPort", "(sssi)", ("public", "8000-8010", "udp", 0)),
            ("remove_port", ("public", "80", "tcp"), "removePort", "(sss)", ("public", "80", "tcp")),
            ("add_service", ("home", "ssh"), "addService", "(ssi)", ("home", "ssh", 0)),
            ("remove_service", ("home", "https"), "removeService", "(ss)", ("home", "https")),
        )
        for name, args, method, signature, values in cases:
            for transport in ("gio", "gdbus"):
                with self.subTest(method=method, transport=transport):
                    runner = Mock(return_value=fw.CommandResult(0, "('public',)"))
                    client = dbus.FirewalldClient(runner=runner, use_gio=False)
                    client.deadline = 0  # A prior read must not restrict authorization.
                    if transport == "gio":
                        client.gio, client.glib = Mock(), Mock()
                        client.gio.DBusCallFlags.NO_AUTO_START = 2
                        client.gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION = 1
                        client.gio.bus_get_sync.return_value.call_sync.return_value.unpack.return_value = ("public",)
                    with patch.object(dbus.os.path, "isfile", return_value=True), \
                            patch.object(dbus.os, "access", return_value=True):
                        getattr(client, name)(*args)
                    if transport == "gio":
                        client.glib.Variant.assert_called_once_with(signature, values)
                        call = client.gio.bus_get_sync.return_value.call_sync.call_args.args
                        self.assertEqual(call[2:4], (dbus.ZONE_INTERFACE, method))
                        self.assertEqual(call[6], 3)
                        self.assertGreater(call[7], 50000)
                        runner.assert_not_called()
                    else:
                        argv = runner.call_args.args[0]
                        self.assertIn("--interactive", argv)
                        self.assertEqual(argv[argv.index("--method") + 1], dbus.ZONE_INTERFACE + "." + method)
                        self.assertEqual(argv[-len(values):], [repr(v) for v in values])
                        self.assertEqual(runner.call_args.kwargs["timeout"], 61)

    def test_invalid_runtime_arguments_never_reach_the_bus(self):
        client = dbus.FirewalldClient(use_gio=False)
        cases = (
            ("add_port", ("", "80", "tcp")),
            ("remove_port", ("../bad", "80", "tcp")),
            ("add_port", ("public", "65536", "tcp")),
            ("add_port", ("public", "90-80", "udp")),
            ("add_port", ("public", "80;id", "tcp")),
            ("remove_port", ("public", "80", "sctp")),
            ("remove_port", ("public", None, "tcp")),
            ("add_service", ("public", "--evil")),
            ("remove_service", ("public", "ssh;id")),
        )
        with patch.object(client, "_call") as call:
            for name, args in cases:
                with self.subTest(name=name, args=args), self.assertRaises(fw.FirewallError):
                    getattr(client, name)(*args)
            call.assert_not_called()

    def test_write_errors_are_sanitized_and_not_retried(self):
        for text, kind in (
            ("org.fedoraproject.FirewallD1.NotAuthorizedException", "denied"),
            ("Authorization cancelled", "cancelled"),
            ("ALREADY_ENABLED: ssh", "already_enabled"),
            ("NOT_ENABLED: ssh", "not_enabled"),
            ("org.freedesktop.DBus.Error.NoReply", "timeout"),
            ("sensitive remote failure", "failed"),
        ):
            with self.subTest(kind=kind):
                runner = Mock(return_value=fw.CommandResult(1, "", text))
                client = dbus.FirewalldClient(runner=runner, use_gio=False)
                with patch.object(dbus.os.path, "isfile", return_value=True), \
                        patch.object(dbus.os, "access", return_value=True), \
                        self.assertRaises(dbus.FirewalldDBusError) as raised:
                    client.add_service("public", "ssh")
                self.assertEqual(raised.exception.kind, kind)
                self.assertNotIn("sensitive", str(raised.exception))
                runner.assert_called_once()


class RuntimeActionTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.get_default_zone.return_value = "public"
        self.client.get_active_zones.return_value = {}
        self.client.get_zones.return_value = ["public", "home"]
        self.settings = {"public": {"services": [], "ports": []},
                         "home": {"services": [], "ports": []}}
        self.client.get_zone_settings.side_effect = lambda zone: self.settings[zone]
        self.runner = Mock(side_effect=AssertionError("No CLI or privilege helper expected"))
        self.bins = {"firewall_cmd": "/usr/bin/firewall-cmd", "pkexec": ""}

    def action(self, action, args):
        return fw.perform_action(action, args, binaries=self.bins, runner=self.runner,
                                 dbus_client=self.client)

    def test_four_writes_read_back_actual_state_in_selected_inactive_zone(self):
        cases = (
            ("add-port", ["8000:8010", "UDP", "home"], "add_port", ("home", "8000-8010", "udp")),
            ("remove-port", ["8080/tcp", "home"], "remove_port", ("home", "8080", "tcp")),
            ("add-service", ["https", "home"], "add_service", ("home", "https")),
            ("remove-service", ["ssh", "home"], "remove_service", ("home", "ssh")),
        )
        for action, args, method, expected in cases:
            with self.subTest(action=action):
                self.client.reset_mock()
                self.settings["home"] = {"ports": [["8080", "tcp"]], "services": ["ssh"]}

                def write(*unused):
                    if action == "add-port":
                        self.settings["home"]["ports"].append(["8000-8010", "udp"])
                    elif action == "remove-port":
                        self.settings["home"]["ports"] = []
                    elif action == "add-service":
                        self.settings["home"]["services"].append("https")
                    else:
                        self.settings["home"]["services"] = []

                getattr(self.client, method).side_effect = write
                result = self.action(action, args)
                self.assertTrue(result["ok"])
                self.assertTrue(result["canMutate"])  # No pkexec installed.
                getattr(self.client, method).assert_called_once_with(*expected)
                calls = self.client.method_calls
                index = next(i for i, call in enumerate(calls) if call[0] == method)
                self.assertIn(("get_zone_settings", ("home",), {}), calls[index + 1:])
                self.assertIn("home", result["ruleZones"])
                self.assertEqual(any(rule["target"] == "8080/tcp" for rule in result["rules"]),
                                 action != "remove-port")
                self.runner.assert_not_called()

    def test_missing_zone_resolves_and_validates_default_before_writing(self):
        self.settings["public"]["services"] = ["ssh"]
        result = self.action("add-service", ["ssh"])
        self.assertTrue(result["ok"])
        self.client.add_service.assert_called_once_with("public", "ssh")
        self.client.reset_mock()
        self.client.get_default_zone.side_effect = ["../bad", "public"]
        result = self.action("add-service", ["ssh"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["messageKey"], "firewall.zone_invalid")
        self.client.add_service.assert_not_called()

    def test_success_without_expected_rule_state_is_uncertain(self):
        for action, args in (
            ("add-port", ["443", "tcp", "home"]),
            ("remove-port", ["8080/tcp", "home"]),
            ("add-service", ["https", "home"]),
            ("remove-service", ["ssh", "home"]),
        ):
            with self.subTest(action=action):
                self.settings["home"] = {"ports": [["8080", "tcp"]], "services": ["ssh"]}
                # Matching rules in another zone cannot confirm the selected zone.
                self.settings["public"] = {"ports": [["443", "tcp"]], "services": ["https"]}
                result = self.action(action, args)
                self.assertFalse(result["ok"])
                self.assertEqual(result["messageKey"], "firewall.runtime_uncertain")
                self.assertTrue(result["rulesLoaded"])
                self.assertTrue(any(rule["zone"] == "home" and rule["target"] == "8080/tcp"
                                    for rule in result["rules"]))
                self.runner.assert_not_called()

    def test_privileged_capabilities_require_pkexec(self):
        for helper in ("", "/usr/bin/pkexec"):
            with self.subTest(pkexec=bool(helper)):
                self.bins["pkexec"] = helper
                result = fw.read_status(binaries=self.bins, runner=self.runner, dbus_client=self.client)
                self.assertTrue(result["canMutate"])
                self.assertEqual(result["canSetZone"], bool(helper))
                self.assertEqual(result["canSavePermanent"], bool(helper))

    def test_invalid_user_input_never_writes(self):
        for action, args, key in (
            ("add-port", ["80;id", "tcp"], "port_invalid"),
            ("add-port", ["80", "tcp", "bad zone"], "zone_invalid"),
            ("add-port", ["80", "sctp"], "protocol_invalid"),
            ("remove-port", ["99999/tcp"], "port_invalid"),
            ("add-service", ["bogus"], "service_invalid"),
            ("remove-service", ["ssh;id"], "service_invalid"),
            ("add-port", [], "action_invalid"),
        ):
            with self.subTest(action=action, args=args):
                self.client.reset_mock()
                result = self.action(action, args)
                self.assertEqual(result["messageKey"], "firewall." + key)
                self.assertFalse(any(call[0] in ("add_port", "remove_port", "add_service", "remove_service")
                                     for call in self.client.method_calls))
                # The sole default-zone lookup belongs to the subsequent read.
                self.client.get_default_zone.assert_called_once()

    def test_denial_cancellation_and_existing_rule_return_unchanged_observed_state(self):
        for kind, key in (("denied", "runtime_denied"), ("cancelled", "runtime_cancelled"),
                          ("already_enabled", "runtime_already_exists"), ("not_enabled", "runtime_not_enabled")):
            with self.subTest(kind=kind):
                before = fw.read_status(binaries=self.bins, runner=self.runner, dbus_client=self.client)
                self.client.reset_mock()
                self.client.add_service.side_effect = dbus.FirewalldDBusError(kind)
                result = self.action("add-service", ["ssh", "public"])
                self.assertFalse(result["ok"])
                self.assertEqual(result["messageKey"], "firewall." + key)
                self.assertEqual(result["rules"], before["rules"])
                self.client.add_service.assert_called_once_with("public", "ssh")
                self.client.get_zone_settings.assert_called_once_with("public")
                self.runner.assert_not_called()

    def test_ambiguous_failure_after_write_returns_changed_state_without_retry(self):
        for kind in ("timeout", "failed", "unavailable"):
            with self.subTest(kind=kind):
                self.client.reset_mock()

                def write(zone, service):
                    self.settings[zone]["services"] = [service]
                    raise dbus.FirewalldDBusError(kind)

                self.client.add_service.side_effect = write
                result = self.action("add-service", ["https", "home"])
                self.assertFalse(result["ok"])
                self.assertEqual(result["messageKey"], "firewall.unavailable" if kind == "unavailable"
                                 else "firewall.runtime_uncertain")
                self.assertTrue(any(rule["target"] == "https" and rule["zone"] == "home"
                                    for rule in result["rules"]))
                self.client.add_service.assert_called_once()
                self.runner.assert_not_called()

    def test_failed_read_after_success_never_reports_success_or_elevates(self):
        self.client.get_zone_settings.side_effect = dbus.FirewalldDBusError("timeout")
        self.runner.side_effect = None
        self.runner.return_value = fw.CommandResult(1, "", "Permission denied")
        result = self.action("remove-service", ["ssh", "home"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["messageKey"], "firewall.runtime_uncertain")
        self.client.remove_service.assert_called_once_with("home", "ssh")
        for call in self.runner.call_args_list:
            self.assertEqual(call.args[0][0], "/usr/bin/firewall-cmd")
            self.assertFalse(any(arg.startswith(("--add-", "--remove-")) for arg in call.args[0]))


if __name__ == "__main__":
    unittest.main()
