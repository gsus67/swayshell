"""Simulated system-bus replies: no live daemon, authentication or writes."""

import contextlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))
from swayshell import firewall as fw
from swayshell import firewalld_dbus as dbus

# getZoneSettings2 always carries these; firewalld leaves the empty lists out of the reply.
BASE_SETTINGS = {"target": "default", "masquerade": False, "forward": False,
                 "icmp_block_inversion": False}
BASE_REPLY = ("{'target': <'default'>, 'masquerade': <false>, 'forward': <false>, "
              "'icmp_block_inversion': <false>}")


def zone_settings(**values):
    return {**BASE_SETTINGS, **values}


class ReplyTests(unittest.TestCase):
    def test_real_gvariant_shapes(self):
        samples = {
            "('public',)": "public",
            "(true,)": True,
            "(@a{sa{sas}} {},)": {},
            "({'home': {'interfaces': ['eth0'], 'sources': @as []}},)":
                {"home": {"interfaces": ["eth0"], "sources": []}},
            "({'services': <['ssh']>, 'ports': <[('80', 'tcp')]>, 'forward': <true>, "
            "'rules_str': <@as []>, 'ingress_priority': <int32 -1>},)":
                {"services": ["ssh"], "ports": [["80", "tcp"]], "forward": True,
                 "rules_str": [], "ingress_priority": -1},
            r'''(['rule family="ipv4" source address="10.0.0.0/8" accept', "a'b"],)''':
                ['rule family="ipv4" source address="10.0.0.0/8" accept', "a'b"],
        }
        for reply, expected in samples.items():
            with self.subTest(reply=reply):
                self.assertEqual(dbus.parse_reply(reply), expected)

    def test_bytes_bytestrings_and_doubles(self):
        samples = {
            "({'a': <byte 0x1f>, 'b': <[byte 0x00, 0xff]>},)": {"a": 31, "b": [0, 255]},
            "({'c': <b'eth0'>, 'd': <b\"it's\\n\">},)":
                {"c": [101, 116, 104, 48, 0], "d": [105, 116, 39, 115, 10, 0]},
            "({'e': <1.5>, 'f': <-2.0>, 'g': <1e+20>, 'h': <inf>, 'i': <-inf>},)":
                {"e": 1.5, "f": -2.0, "g": 1e20, "h": float("inf"), "i": float("-inf")},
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


class OwnershipTests(unittest.TestCase):
    def client(self, transport, owner):
        client = dbus.FirewalldClient(use_gio=False)
        calls = []

        def reply(method):
            calls.append(method)
            if method == "NameHasOwner":
                return owner() if callable(owner) else owner
            return {"getDefaultZone": "public", "getActiveZones": {},
                    "getZones": ["public"], "getZoneSettings2": BASE_SETTINGS}.get(method)

        if transport == "gio":
            client.gio, client.glib = Mock(), Mock()
            client.gio.DBusCallFlags.NO_AUTO_START = 1
            client.gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION = 2
            connection = client.gio.bus_get_sync.return_value
            connection.call_sync.side_effect = lambda *args: SimpleNamespace(
                unpack=lambda: (reply(args[3]),))
        else:
            def run(argv, **unused):
                method = argv[argv.index("--method") + 1].rsplit(".", 1)[1]
                value = reply(method)
                if value is None:
                    return fw.CommandResult(0, "()")
                text = "true" if value is True else "false" if value is False else repr(value)
                if method == "getZoneSettings2":
                    text = BASE_REPLY
                return fw.CommandResult(0, "(" + text + ",)")
            client.runner = run
        return client, calls

    def setUp(self):
        for target, name in ((dbus.os.path, "isfile"), (dbus.os, "access")):
            patcher = patch.object(target, name, return_value=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_stopped_service_status_never_calls_firewalld(self):
        for transport in ("gio", "gdbus"):
            with self.subTest(transport=transport):
                client, calls = self.client(transport, False)
                runner = Mock(side_effect=AssertionError("No CLI query expected"))
                result = fw.read_status(binaries={"firewall_cmd": "/usr/bin/firewall-cmd"},
                                        dbus_client=client, runner=runner)
                self.assertTrue(result["ok"])
                self.assertFalse(result["active"])
                self.assertTrue(result["rulesLoaded"])
                self.assertEqual(result["rules"], [])
                self.assertEqual(calls, ["NameHasOwner"])
                runner.assert_not_called()

    def test_stopped_service_blocks_every_firewalld_method(self):
        for transport in ("gio", "gdbus"):
            for method, (_, signature) in dbus.METHODS.items():
                if method in {"NameHasOwner", "StartUnit"}:
                    continue
                with self.subTest(transport=transport, method=method):
                    client, calls = self.client(transport, False)
                    # Authorization must not inherit an expired read deadline.
                    if method in dbus.WRITE_METHODS:
                        client.deadline = 0
                    args = tuple(0 if item == "i" else "public" for item in signature[1:-1])
                    with self.assertRaises(dbus.FirewalldDBusError) as raised:
                        client._call(method, *args)
                    self.assertEqual(raised.exception.kind, "inactive")
                    self.assertEqual(calls, ["NameHasOwner"])

    def test_active_service_reads_normally_and_guards_writes(self):
        for transport in ("gio", "gdbus"):
            with self.subTest(transport=transport):
                client, calls = self.client(transport, True)
                result = fw.read_status(binaries={"firewall_cmd": "/usr/bin/firewall-cmd"},
                                        dbus_client=client, runner=permanent_read_unavailable)
                self.assertTrue(result["active"])
                self.assertFalse(result["rulesLoaded"])
                self.assertTrue(result["needsAuth"])
                self.assertNotIn("getZoneSettings2", calls)
                self.assertEqual(result["zone"], "public")
                self.assertIn("getDefaultZone", calls)
                client.deadline = 0
                client.add_port("public", "80", "tcp")
                self.assertEqual(calls[-2:], ["NameHasOwner", "addPort"])
                for index, method in enumerate(calls):
                    if method != "NameHasOwner":
                        self.assertEqual(calls[index - 1], "NameHasOwner")

    def test_systemd_start_is_allowed_without_firewalld_owner(self):
        for transport in ("gio", "gdbus"):
            client, calls = self.client(transport, False)
            client.set_enabled(True)
            self.assertEqual(calls, ["StartUnit"])

    def test_owner_disappears_during_status_read(self):
        for transport in ("gio", "gdbus"):
            owners = iter((True, True, False))
            client, calls = self.client(transport, lambda *, owners=owners: next(owners))
            runner = Mock(side_effect=AssertionError("No CLI fallback expected"))
            result = fw.read_status(binaries={"firewall_cmd": "/usr/bin/firewall-cmd"},
                                    dbus_client=client, runner=runner)
            self.assertTrue(result["ok"])
            self.assertFalse(result["active"])
            self.assertTrue(result["rulesLoaded"])
            self.assertEqual(result["rules"], [])
            self.assertEqual(calls, ["NameHasOwner", "NameHasOwner", "getDefaultZone", "NameHasOwner"])
            runner.assert_not_called()

    def test_owner_probe_uses_bus_daemon_without_authorization(self):
        for transport in ("gio", "gdbus"):
            client, calls = self.client(transport, False)
            if transport == "gdbus":
                client.runner = Mock(wraps=client.runner)
            self.assertFalse(client.has_owner())
            self.assertEqual(calls, ["NameHasOwner"])
            if transport == "gio":
                args = client.gio.bus_get_sync.return_value.call_sync.call_args.args
                self.assertEqual(args[:4], (dbus.DBUS_NAME, dbus.DBUS_PATH,
                                           dbus.DBUS_NAME, "NameHasOwner"))
                self.assertEqual(args[6], 1)
                client.glib.Variant.assert_called_once_with("(s)", (dbus.BUS_NAME,))
            else:
                argv = client.runner.call_args.args[0]
                self.assertEqual(argv[argv.index("--dest") + 1], dbus.DBUS_NAME)
                self.assertEqual(argv[argv.index("--object-path") + 1], dbus.DBUS_PATH)
                self.assertEqual(argv[argv.index("--method") + 1], dbus.DBUS_NAME + ".NameHasOwner")
                self.assertEqual(argv[-1], repr(dbus.BUS_NAME))
                self.assertNotIn("--interactive", argv)


class ClientTests(unittest.TestCase):
    def setUp(self):
        owner = patch.object(dbus.FirewalldClient, "has_owner", return_value=True)
        owner.start()
        self.addCleanup(owner.stop)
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
            (fw.CommandResult(-1, "", "timeout", timed_out=True), "timeout"),
            (fw.CommandResult(-1, "", "Hangup"), "failed"),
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
        with (patch.object(dbus.os.path, "isfile", return_value=False),
              self.assertRaises(dbus.FirewalldDBusError) as raised):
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
        with (patch.object(dbus.time, "monotonic", return_value=10),
              self.assertRaises(dbus.FirewalldDBusError) as raised):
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

    def test_the_read_that_may_ask_for_the_password_has_its_own_limit(self):
        # #294: firewalld authorizes the zone settings through Polkit, so the dialog can be open for longer
        # than a read takes. Only that read is widened, and only when the caller does it.
        self.assertEqual(self.client.authorization_timeout, dbus.READ_TIMEOUT_SECONDS)
        self.client.get_zone_settings("public")
        self.assertEqual(self.runner.call_args.args[0][self.runner.call_args.args[0].index("--timeout") + 1], "3")
        self.client.authorization_timeout = 45
        self.client.get_zone_settings("public")
        argv = self.runner.call_args.args[0]
        self.assertEqual(argv[argv.index("--timeout") + 1], "45")
        self.assertEqual(self.runner.call_args.kwargs, {"timeout": 46})
        self.assertNotIn("--interactive", argv)
        for read in (self.client.get_default_zone, self.client.get_active_zones, self.client.get_zones):
            read()
            argv = self.runner.call_args.args[0]
            self.assertEqual(argv[argv.index("--timeout") + 1], "3")
            self.assertEqual(self.runner.call_args.kwargs, {"timeout": 4})

    def test_gio_read_that_may_ask_for_the_password_waits_for_it(self):
        gio = Mock()
        connection = gio.bus_get_sync.return_value
        connection.call_sync.return_value.unpack.return_value = ({},)
        self.client.gio, self.client.glib = gio, Mock()
        self.client.authorization_timeout = 45
        with patch.object(dbus.threading, "Timer") as timer:
            self.client.get_zone_settings("public")
        self.assertEqual(timer.call_args.args[0], 45)
        self.assertGreater(connection.call_sync.call_args.args[7], 44000)
        self.assertLessEqual(connection.call_sync.call_args.args[7], 45000)

    def test_gio_bus_acquisition_and_call_share_the_budget_of_the_authorized_read(self):
        gio = Mock()
        gio.bus_get_sync.return_value.call_sync.return_value.unpack.return_value = ({},)
        self.client.gio, self.client.glib = gio, Mock()
        self.client.authorization_timeout = 45
        self.client.deadline = 10
        with patch.object(dbus.time, "monotonic", side_effect=[9.5, 9.5, 9.75]), \
                patch.object(dbus.threading, "Timer") as timer:
            self.client.get_zone_settings("public")
        self.assertEqual(timer.call_args.args[0], 0.5)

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


PERMANENT_READ = ["/usr/bin/firewall-cmd", "--permanent", "--list-all-zones"]
# Without systemd-run the privileged command still runs in the C language.
ENV_PREFIX = ["/usr/bin/env", "LC_ALL=C", "LANG=C", "LANGUAGE="]


def permanent_read_unavailable(argv, **unused):
    if argv == PERMANENT_READ:
        return fw.CommandResult(1)
    raise AssertionError("Only the read-only permanent query is expected")


class ControlTransportTests(unittest.TestCase):
    def setUp(self):
        owner = patch.object(dbus.FirewalldClient, "has_owner", return_value=True)
        owner.start()
        self.addCleanup(owner.stop)

    def test_gdbus_zone_and_systemd_use_fixed_targets_and_interactive_auth(self):
        runner = Mock(return_value=fw.CommandResult(0, "()"))
        client = dbus.FirewalldClient(runner=runner, use_gio=False)
        with patch.object(dbus.os.path, "isfile", return_value=True), patch.object(dbus.os, "access", return_value=True):
            self.assertIsNone(client.set_default_zone("home"))
            argv = runner.call_args.args[0]
            self.assertIn("--interactive", argv)
            self.assertEqual(argv[argv.index("--dest") + 1], dbus.BUS_NAME)
            self.assertEqual(argv[argv.index("--method") + 1], dbus.BUS_NAME + ".setDefaultZone")
            self.assertEqual(argv[-1], "'home'")
            runner.return_value = fw.CommandResult(0, "(objectpath '/org/freedesktop/systemd1/job/1',)")
            for enabled, method in ((True, "StartUnit"),):
                client.set_enabled(enabled)
                argv = runner.call_args.args[0]
                self.assertEqual(argv[argv.index("--dest") + 1], dbus.SYSTEMD_NAME)
                self.assertEqual(argv[argv.index("--object-path") + 1], dbus.SYSTEMD_PATH)
                self.assertEqual(argv[argv.index("--method") + 1], dbus.SYSTEMD_INTERFACE + "." + method)
                self.assertEqual(argv[-2:], ["'firewalld.service'", "'replace'"])
                self.assertIn("--interactive", argv)

    def test_gdbus_write_killed_by_signal_without_runner_is_uncertain(self):
        client = dbus.FirewalldClient(use_gio=False)
        killed = SimpleNamespace(returncode=-1, stdout="", stderr="Hangup")
        with patch.object(dbus.os.path, "isfile", return_value=True), \
                patch.object(dbus.os, "access", return_value=True), \
                patch.object(dbus.subprocess, "run", return_value=killed):
            with self.assertRaises(dbus.FirewalldDBusError) as raised:
                client.set_default_zone("home")
            self.assertEqual(raised.exception.kind, "timeout")
            with self.assertRaises(dbus.FirewalldDBusError) as raised:
                client.get_default_zone()
            self.assertEqual(raised.exception.kind, "failed")

    def test_gio_void_and_systemd_signature_and_authorization(self):
        client = dbus.FirewalldClient(use_gio=False)
        gio, glib = Mock(), Mock()
        gio.DBusCallFlags.NO_AUTO_START = 1
        gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION = 2
        connection = gio.bus_get_sync.return_value
        connection.call_sync.return_value.unpack.return_value = ()
        client.gio, client.glib = gio, glib
        self.assertIsNone(client.set_default_zone("home"))
        glib.Variant.assert_called_with("(s)", ("home",))
        self.assertEqual(connection.call_sync.call_args.args[:4],
                         (dbus.BUS_NAME, dbus.OBJECT_PATH, dbus.BUS_NAME, "setDefaultZone"))
        client.set_enabled(True)
        glib.Variant.assert_called_with("(ss)", ("firewalld.service", "replace"))
        self.assertEqual(connection.call_sync.call_args.args[:4],
                         (dbus.SYSTEMD_NAME, dbus.SYSTEMD_PATH, dbus.SYSTEMD_INTERFACE, "StartUnit"))
        self.assertEqual(connection.call_sync.call_args.args[6], 3)

    def test_invalid_arguments_never_reach_bus(self):
        runner = Mock()
        client = dbus.FirewalldClient(runner=runner, use_gio=False)
        for zone in ("bad zone", "--evil", "../home", "home;id", "", None, "trusted"):
            with self.subTest(zone=zone), self.assertRaises(fw.FirewallError):
                client.set_default_zone(zone)
        # The trusted zone accepts everything: no caller can bind it, whatever the layer (#467).
        for interface_zone in ("trusted", "bad zone", None):
            with self.subTest(interface_zone=interface_zone), self.assertRaises(fw.FirewallError):
                client.change_zone_of_interface(interface_zone, "eth0")
        for enabled in ("on", 1, None, False, 0):
            with self.subTest(enabled=enabled), self.assertRaises(fw.FirewallError):
                client.set_enabled(enabled)
        for unit in ("sshd.service", "firewalld.service"):
            with self.subTest(unit=unit), self.assertRaises(dbus.FirewalldDBusError):
                client._call("StopUnit", unit, "replace")
        runner.assert_not_called()

    def test_stop_unit_does_not_exist_in_any_method_table(self):
        # The firewall is never switched off: no stop method can be called.
        self.assertNotIn("StopUnit", dbus.METHODS)
        self.assertNotIn("StopUnit", dbus.WRITE_METHODS)
        self.assertEqual({name for name in dbus.METHODS if "Stop" in name or "stop" in name}, set())
        self.assertLessEqual(dbus.WRITE_METHODS, set(dbus.METHODS))
        systemd_methods = {name for name, (interface, _) in dbus.METHODS.items()
                           if interface == dbus.SYSTEMD_INTERFACE}
        self.assertEqual(systemd_methods, {"StartUnit"})

    def test_set_enabled_false_raises_and_never_reaches_the_bus(self):
        runner = Mock()
        client = dbus.FirewalldClient(runner=runner, use_gio=False)
        with self.assertRaises(fw.FirewallError):
            client.set_enabled(False)
        runner.assert_not_called()
        gio, glib = Mock(), Mock()
        gio_client = dbus.FirewalldClient(use_gio=False)
        gio_client.gio, gio_client.glib = gio, glib
        with self.assertRaises(fw.FirewallError):
            gio_client.set_enabled(False)
        gio.bus_get_sync.return_value.call_sync.assert_not_called()


class ControlActionTests(unittest.TestCase):
    def test_success_denied_cancelled_and_ambiguous_always_read_actual_state(self):
        bins = {"firewall_cmd": "/usr/bin/firewall-cmd", "pkexec": ""}
        for action, args, method in (("set-zone", ["home"], "set_default_zone"),
                                     ("set-enabled", ["on"], "set_enabled")):
            for error in (None, "denied", "cancelled", "timeout", "failed", "unavailable"):
                with self.subTest(action=action, args=args, error=error):
                    client, runner = Mock(), Mock()
                    client.get_zone_settings.return_value = zone_settings()
                    write = getattr(client, method)
                    if error:
                        write.side_effect = dbus.FirewalldDBusError(error)
                    applied = error in (None, "timeout", "failed")
                    snapshot = fw._base_payload("firewalld", bins)
                    snapshot.update(active=applied,
                                    zone="home" if applied else "public", rulesLoaded=True)
                    with patch.object(fw, "read_status", return_value=snapshot) as read:
                        result = fw.perform_action(action, args, binaries=bins, runner=runner, dbus_client=client)
                    write.assert_called_once_with(args[0] if action == "set-zone" else True)
                    read.assert_called_once()
                    self.assertEqual(read.call_args.kwargs["firewalld_cli"], action == "set-enabled")
                    self.assertEqual(result["ok"], error is None)
                    self.assertEqual(result["zone"], "home" if applied else "public")
                    if error in {"timeout", "failed"}:
                        self.assertEqual(result["messageKey"], "firewall.change_uncertain")
                    elif error in {"denied", "cancelled"}:
                        self.assertEqual(result["messageKey"], "firewall.auth_failed" if error == "denied" else "firewall.auth_cancelled")
                    runner.assert_not_called()

    def test_a_rejected_default_zone_is_invalid_not_uncertain(self):
        client = Mock()
        client.get_zone_settings.return_value = zone_settings()
        client.set_default_zone.side_effect = dbus.FirewalldDBusError("invalid_zone")
        with patch.object(fw, "read_status", return_value={"ok": True, "zone": "public"}):
            result = fw.perform_action("set-zone", ["home"], binaries={"firewall_cmd": "f"}, dbus_client=client)
        self.assertEqual((result["ok"], result["messageKey"]), (False, "firewall.zone_invalid"))

    def test_a_zone_that_accepts_everything_is_never_the_default_zone(self):
        # The "trusted" zone and a zone whose target is ACCEPT turn the incoming filtering off (#467).
        bins = {"firewall_cmd": "/usr/bin/firewall-cmd", "pkexec": ""}
        # The target is read from firewalld itself: /etc/firewalld is 0750 root, so a window that
        # reads the zone files never sees a custom zone's target.
        targets = {"lab": "ACCEPT", "home": "default", "drop": "DROP", "reject": "%%REJECT%%"}
        unreadable = {"mystery": dbus.FirewalldDBusError("failed"),
                      "gone": dbus.FirewalldDBusError("invalid_zone")}

        def settings_of(zone):
            if zone in unreadable:
                raise unreadable[zone]
            return zone_settings(target=targets.get(zone, "ACCEPT"))

        def client_for():
            client = Mock()
            client.get_zone_settings.side_effect = settings_of
            return client

        with tempfile.TemporaryDirectory() as config:
            Path(config, "lab.xml").write_text('<zone target="ACCEPT"/>', encoding="utf-8")
            Path(config).chmod(0)
            with contextlib.ExitStack() as stack:
                stack.callback(Path(config).chmod, 0o700)
                stack.enter_context(patch.object(fw, "FIREWALLD_CONFIG_DIR", Path(config)))
                refusals = (("trusted", "firewall.zone_open_refused"),
                            ("lab", "firewall.zone_open_refused"),
                            ("mystery", "firewall.zone_target_unknown"),
                            ("gone", "firewall.zone_invalid"))
                for zone, key in refusals:
                    with self.subTest(zone=zone):
                        client = client_for()
                        with patch.object(fw, "read_status", return_value={"ok": True, "zone": "public"}):
                            result = fw.perform_action("set-zone", [zone], binaries=bins, dbus_client=client)
                        client.set_default_zone.assert_not_called()
                        self.assertEqual((result["ok"], result["messageKey"]), (False, key))
                for zone in ("home", "drop", "reject"):
                    with self.subTest(zone=zone):
                        client = client_for()
                        state = {"ok": True, "rulesLoaded": True, "zone": zone, "active": True}
                        with patch.object(fw, "read_status", return_value=state):
                            result = fw.perform_action("set-zone", [zone], binaries=bins, dbus_client=client)
                        client.set_default_zone.assert_called_once_with(zone)
                        self.assertTrue(result["ok"])

    def test_the_running_configuration_is_never_saved_while_a_zone_in_use_accepts_everything(self):
        # "Guardar permanente" copies what runs now: a default zone or an active zone that accepts
        # everything would come back at the next start (#467). The targets are read from firewalld.
        bins = {"firewall_cmd": "/usr/bin/firewall-cmd", "pkexec": "/usr/bin/pkexec"}
        targets = {"public": "default", "work": "DROP", "lab": "ACCEPT", "nm-shared": "ACCEPT",
                   "family-only": "ACCEPT", "accept-first": "ACCEPT"}
        # nm-shared (like libvirt) is ACCEPT plus a last reject of the rest: it filters. The other two do not.
        rules = {"nm-shared": ['rule priority="32767" reject'],
                 "family-only": ['rule priority="32767" family="ipv4" reject'],
                 "accept-first": ['rule priority="-10" accept', 'rule priority="32767" reject']}
        cases = (
            ("public", {}, "", ""),
            ("public", {"work": {"interfaces": ["eth0"]}}, "", ""),
            ("public", {"nm-shared": {"interfaces": ["virbr0"]}}, "", ""),
            ("nm-shared", {}, "", ""),
            ("trusted", {}, "firewall.save_open_refused", "trusted"),
            ("lab", {}, "firewall.save_open_refused", "lab"),
            ("public", {"lab": {"interfaces": ["eth1"]}}, "firewall.save_open_refused", "lab"),
            ("public", {"lab": {"sources": ["10.0.0.0/24"]}}, "firewall.save_open_refused", "lab"),
            ("public", {"trusted": {"interfaces": ["eth1"]}}, "firewall.save_open_refused", "trusted"),
            ("public", {"family-only": {"interfaces": ["eth1"]}}, "firewall.save_open_refused", "family-only"),
            ("public", {"accept-first": {"interfaces": ["eth1"]}}, "firewall.save_open_refused", "accept-first"),
            ("mystery", {}, "firewall.save_unknown_refused", "mystery"),
            ("public", {"odd": {"interfaces": ["eth1"]}}, "firewall.save_unknown_refused", "odd"),
        )

        def settings_of(zone):
            if zone in targets:
                return zone_settings(target=targets[zone], rules_str=rules.get(zone, []))
            raise dbus.FirewalldDBusError("failed")

        for default, active, key, named in cases:
            with self.subTest(default=default, active=sorted(active)):
                client = Mock()
                client.get_default_zone.return_value = default
                client.get_active_zones.return_value = active
                client.get_zone_settings.side_effect = settings_of
                with patch.object(fw, "read_status", return_value={"ok": True}), \
                        patch.object(fw, "_run_privileged", return_value=fw.CommandResult(0)) as run:
                    result = fw.perform_action("save-permanent", [], binaries=bins, backend="firewalld",
                                               dbus_client=client)
                self.assertIsNone(client.deadline)
                if key:
                    run.assert_not_called()
                    self.assertEqual((result["ok"], result["messageKey"]), (False, key))
                    # The message names the zone that stops the saving.
                    self.assertEqual(result["messageZone"], named)
                else:
                    run.assert_called_once()
                    self.assertTrue(result["ok"])
        # Without firewalld on the bus there is nothing to read: firewall-cmd says it itself.
        client = Mock()
        client.get_default_zone.side_effect = dbus.FirewalldDBusError("inactive")
        with patch.object(fw, "read_status", return_value={"ok": True}), \
                patch.object(fw, "_run_privileged", return_value=fw.CommandResult(0)) as run:
            fw.perform_action("save-permanent", [], binaries=bins, backend="firewalld", dbus_client=client)
        run.assert_called_once()

    def test_the_running_configuration_is_not_saved_when_the_zones_cannot_be_read_at_all(self):
        # No python-gi and no gdbus, or a system bus nobody can reach, is "unavailable": nothing was checked, so
        # an open zone could be saved. It fails closed (#467).
        bins = {"firewall_cmd": "/usr/bin/firewall-cmd", "pkexec": "/usr/bin/pkexec"}

        def bus_unreachable(argv, **unused):
            return fw.CommandResult(1, "", "Error connecting: Could not connect: No such file or directory")

        for name, gdbus, runner in (("no Gio and no gdbus", "", None),
                                    ("no system bus", "/usr/bin/gdbus", bus_unreachable)):
            with self.subTest(case=name), patch.object(dbus, "gdbus_executable", return_value=gdbus):
                client = dbus.FirewalldClient(runner=runner, use_gio=False)
                with self.assertRaises(dbus.FirewalldDBusError) as raised:
                    client.get_default_zone()
                self.assertEqual(raised.exception.kind, "unavailable")
                with patch.object(fw, "read_status", return_value={"ok": True}), \
                        patch.object(fw, "_run_privileged", return_value=fw.CommandResult(0)) as run:
                    result = fw.perform_action("save-permanent", [], binaries=bins, backend="firewalld",
                                               dbus_client=client)
                run.assert_not_called()
                self.assertEqual((result["ok"], result["messageKey"]), (False, "firewall.zone_target_unknown"))
                self.assertEqual(result["messageZone"], "")
                self.assertIsNone(client.deadline)

    def test_accepted_job_or_zone_without_observed_change_is_uncertain(self):
        for action, args in (("set-zone", ["home"]), ("set-enabled", ["on"])):
            state = {"ok": True, "rulesLoaded": True, "zone": "public", "active": False}
            client = Mock()
            client.get_zone_settings.return_value = zone_settings()
            with patch.object(fw, "read_status", return_value=state):
                result = fw.perform_action(action, args, binaries={"firewall_cmd": "f"}, dbus_client=client)
            self.assertFalse(result["ok"])
            self.assertEqual(result["messageKey"], "firewall.change_uncertain")

    def test_invalid_control_action_only_reads(self):
        for action, args in (("set-zone", ["../home"]), ("set-zone", []),
                             ("set-enabled", ["restart"]), ("set-enabled", ["off", "extra"])):
            client = Mock()
            with patch.object(fw, "read_status", return_value={"ok": True}):
                result = fw.perform_action(action, args, binaries={"firewall_cmd": "f"}, dbus_client=client)
            self.assertFalse(result["ok"])
            client.set_default_zone.assert_not_called()
            client.set_enabled.assert_not_called()

    def test_failed_readback_never_reports_success(self):
        for action, args in (("set-zone", ["home"]), ("set-enabled", ["on"])):
            state = {"ok": False, "rulesLoaded": False, "zone": "home", "active": True}
            client = Mock()
            client.get_zone_settings.return_value = zone_settings()
            with patch.object(fw, "read_status", return_value=state):
                result = fw.perform_action(action, args, binaries={"firewall_cmd": "f"}, dbus_client=client)
            self.assertFalse(result["ok"])
            self.assertEqual(result["messageKey"], "firewall.change_uncertain")

    def test_set_enabled_off_is_rejected_and_never_stops_firewalld(self):
        for args in (["off"], ["stop"], ["disable"], ["on", "off"], []):
            with self.subTest(args=args):
                client = Mock()
                runner = Mock(return_value=fw.CommandResult(0, "running"))
                with patch.object(fw, "read_status", return_value={"ok": True, "active": True}):
                    result = fw.perform_action("set-enabled", args,
                                               binaries={"firewall_cmd": "/usr/bin/firewall-cmd", "pkexec": ""},
                                               runner=runner, dbus_client=client)
                self.assertFalse(result["ok"])
                self.assertEqual(result["messageKey"], "firewall.action_invalid")
                client.set_enabled.assert_not_called()
                runner.assert_not_called()

    def test_zone_change_reads_actual_new_zone_without_privileged_commands(self):
        client = Mock()
        zone = ["public"]
        client.set_default_zone.side_effect = lambda value: zone.__setitem__(0, value)
        client.get_default_zone.side_effect = lambda: zone[0]
        client.get_zones.return_value = ["public", "home"]
        client.get_active_zones.return_value = {}
        client.get_zone_settings.return_value = zone_settings()
        runner = Mock(side_effect=permanent_read_unavailable)
        result = fw.perform_action("set-zone", ["home"],
                                   binaries={"firewall_cmd": "/usr/bin/firewall-cmd", "pkexec": ""},
                                   runner=runner, dbus_client=client)
        self.assertTrue(result["ok"])
        self.assertEqual(result["zone"], "home")
        client.get_default_zone.assert_called_once()
        # The only zone read is the target of the zone about to become the default (#467).
        client.get_zone_settings.assert_called_once_with("home")


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.get_default_zone.return_value = "public"
        self.client.get_active_zones.return_value = {"home": {"interfaces": ["eth0"], "sources": []}}
        self.client.get_zones.return_value = ["home", "public", "unused"]
        self.settings = {
            "target": "default", "services": ["ssh", "https"], "ports": [["8080", "tcp"]],
            "source_ports": [["53", "udp"]], "protocols": ["gre"], "interfaces": ["eth0"],
            "sources": ["10.0.0.0/8"], "forward": True, "masquerade": True,
            "icmp_block_inversion": True, "icmp_blocks": ["echo-request"],
            "forward_ports": [["80", "tcp", "8080", "192.0.2.1"]],
            "rules_str": ['rule family="ipv4" source address="10.0.0.0/8" accept'],
        }
        self.client.get_zone_settings.return_value = self.settings
        self.runner = Mock(side_effect=permanent_read_unavailable)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        (Path(self.directory.name) / "public.xml").write_text('<zone><service name="ssh"/></zone>')

    def status(self, **kwargs):
        return fw.read_status(binaries={"firewall_cmd": "/usr/bin/firewall-cmd"},
                              runner=self.runner, dbus_client=self.client,
                              firewalld_vendor_dir=self.directory.name, **kwargs)

    def test_the_target_of_a_zone_is_the_one_firewalld_sends_not_the_one_of_a_file(self):
        # An administrator who changed a zone to ACCEPT is warned even where /etc/firewalld cannot be read.
        self.settings["target"] = "ACCEPT"
        with tempfile.TemporaryDirectory() as config:
            (Path(config) / "public.xml").write_text('<zone target="DROP"/>')
            result = self.status(privileged=True, firewalld_config_dir=config)
        self.assertEqual(result["zoneTargets"], {"public": "ACCEPT", "home": "ACCEPT", "unused": "ACCEPT"})
        self.assertEqual({rule["zone"] for rule in result["rules"] if rule["kind"] == "target"}, {"public", "home"})

    def test_an_authorized_read_states_the_target_of_a_zone_that_is_not_active(self):
        # The warning "the target could not be checked" tells the user to authorize the read: once it is
        # authorized, a zone that accepts everything is not left as unknown, and it carries no rule.
        by_zone = {"public": self.settings, "home": self.settings,
                   "unused": {**self.settings, "target": "ACCEPT"}}
        self.client.get_zone_settings.side_effect = lambda zone: by_zone[zone]
        result = self.status(privileged=True)
        self.assertEqual(result["zoneTargets"], {"public": "default", "home": "default", "unused": "ACCEPT"})
        self.assertEqual(result["ruleZones"], ["public", "home"])
        self.assertEqual({rule["zone"] for rule in result["rules"]}, {"public", "home"})

    def test_a_zone_that_is_not_active_is_not_read_without_the_authorization(self):
        self.status()
        self.client.get_zone_settings.assert_not_called()

    def read_with_error_on_the_first_zone_that_is_not_active(self, kind):
        # Three zones that are not active ("a", "b", "c"), the first one cannot be read: what happens to the
        # other two shows whether the read goes on, stops or fails.
        self.client.get_zones.return_value = ["home", "public", "a", "b", "c"]

        def settings(zone):
            if zone == "a":
                raise dbus.FirewalldDBusError(kind)
            return self.settings
        self.client.get_zone_settings.side_effect = settings
        self.client.get_zone_settings.reset_mock()
        self.runner.reset_mock()
        return self.status(privileged=True)

    def read_zones(self):
        return [call.args[0] for call in self.client.get_zone_settings.call_args_list]

    def test_a_zone_that_is_not_active_and_cannot_be_read_stays_unknown_without_a_second_dialog(self):
        # A read classifies this error as failed (never invalid_zone). Only the read of the saved
        # configuration may run: any other command would be a second dialog.
        result = self.read_with_error_on_the_first_zone_that_is_not_active("failed")
        self.assertEqual(self.read_zones(), ["public", "home", "a", "b", "c"])
        self.assertTrue(result["rulesLoaded"])
        self.assertEqual({rule["zone"] for rule in result["rules"]}, {"public", "home"})
        self.assertNotIn("a", result["zoneTargets"])
        self.assertEqual(result["zoneTargets"], {"public": "default", "home": "default",
                                                 "b": "default", "c": "default"})
        self.runner.assert_called_once_with(PERMANENT_READ, timeout=fw.READ_PRIVILEGED_TIMEOUT_SECONDS)

    def test_a_denied_authorization_while_the_targets_are_read_keeps_the_rules_read(self):
        # The authorization of the read of the rules was granted: asking the next zone would open another
        # dialog, and the user already refused one (a closed dialog arrives as denied in a read). The zones
        # left stay unknown, with no firewall-cmd, not even the read of the saved configuration.
        self.runner.side_effect = AssertionError("No second dialog through firewall-cmd")
        result = self.read_with_error_on_the_first_zone_that_is_not_active("denied")
        self.assertEqual(self.read_zones(), ["public", "home", "a"])
        self.assertTrue(result["active"])
        self.assertTrue(result["rulesLoaded"])
        self.assertFalse(result.get("needsAuth"))
        self.assertEqual({rule["zone"] for rule in result["rules"]}, {"public", "home"})
        self.assertEqual(result["zoneTargets"], {"public": "default", "home": "default"})
        self.runner.assert_not_called()

    def test_a_pending_authorization_while_the_targets_are_read_keeps_the_rules_read(self):
        # #294: the timeout of a zone that carries no rule does not throw away the rules already read, and
        # it neither asks for the other zones nor opens a second dialog through firewall-cmd.
        self.runner.side_effect = AssertionError("No second dialog through firewall-cmd")
        result = self.read_with_error_on_the_first_zone_that_is_not_active("timeout")
        self.assertEqual(self.read_zones(), ["public", "home", "a"])
        self.assertTrue(result["rulesLoaded"])
        self.assertFalse(result.get("needsAuth"))
        self.assertEqual({rule["zone"] for rule in result["rules"]}, {"public", "home"})
        self.assertEqual(result["zoneTargets"], {"public": "default", "home": "default"})
        self.runner.assert_not_called()

    def test_a_firewalld_that_stops_while_the_targets_are_read_is_not_shown_as_active(self):
        result = self.read_with_error_on_the_first_zone_that_is_not_active("inactive")
        self.assertEqual(self.read_zones(), ["public", "home", "a"])
        self.assertFalse(result["active"])
        self.assertTrue(result["rulesLoaded"])
        self.assertEqual(result["rules"], [])

    def test_a_firewalld_that_stops_answering_while_the_targets_are_read_falls_back(self):
        self.runner.side_effect = lambda argv, **_: fw.CommandResult(252, "not running")
        result = self.read_with_error_on_the_first_zone_that_is_not_active("unavailable")
        self.assertEqual(self.read_zones(), ["public", "home", "a"])
        self.assertFalse(result["active"])
        self.assertEqual(result["rules"], [])

    def test_only_the_target_of_a_zone_that_is_not_active_is_checked(self):
        # The rest of its settings carries no rule here, so its shape does not matter.
        by_zone = {"public": self.settings, "home": self.settings, "unused": {"target": "DROP", "services": "ssh"}}
        self.client.get_zone_settings.side_effect = lambda zone: by_zone[zone]
        result = self.status(privileged=True)
        self.assertEqual(result["zoneTargets"], {"public": "default", "home": "default", "unused": "DROP"})
        for bad in ({"services": []}, {"target": 3}, {"target": "AC\x1bCEPT"}, None):
            with self.subTest(settings=bad):
                by_zone["unused"] = bad
                result = self.status(privileged=True)
                self.assertTrue(result["rulesLoaded"])
                self.assertNotIn("unused", result["zoneTargets"])

    def test_without_the_detail_the_zones_whose_file_cannot_be_checked_have_no_target(self):
        with tempfile.TemporaryDirectory() as config:
            result = self.status(firewalld_config_dir=config)
            self.assertEqual(result["zoneTargets"], {"public": "default"})
            real_stat = fw.os.stat

            def stat(path, *args, **kwargs):
                if str(path).startswith(config):  # /etc/firewalld is 0750 root on Fedora
                    raise PermissionError(13, "Permission denied", str(path))
                return real_stat(path, *args, **kwargs)

            with patch.object(fw.os, "stat", side_effect=stat):
                result = self.status(firewalld_config_dir=config)
        self.assertEqual(result["zoneTargets"], {})

    def test_prefers_dbus_and_preserves_complete_cli_json(self):
        result = self.status(privileged=True)
        self.assertTrue(all(call.args[0] == PERMANENT_READ for call in self.runner.call_args_list))
        self.assertEqual(result["ruleZones"], ["public", "home"])
        self.assertEqual(result["zones"], ["home", "public", "unused"])
        self.assertEqual(self.client.get_zone_settings.call_args_list, [(("public",),), (("home",),), (("unused",),)])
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
                   "--list-all-zones": "public (default)" + zone_body + "home (active)" + zone_body
                                      + "unused\n  target: default\n"}
        self.client.get_default_zone.side_effect = dbus.FirewalldDBusError("unavailable")
        self.runner.side_effect = lambda argv, **_: (fw.CommandResult(1) if argv == PERMANENT_READ
                                         else fw.CommandResult(0, samples[argv[-1]]))
        self.assertEqual(result, self.status(privileged=True))

    def test_unprivileged_status_uses_only_public_dbus_methods(self):
        replies = {"NameHasOwner": "(true,)", "getDefaultZone": "('public',)",
                   "getActiveZones": "({},)", "getZones": "(['public'],)"}
        calls = []

        def runtime_only(argv, **unused):
            calls.append(argv)
            self.assertNotIn("pkexec", " ".join(argv))
            self.assertNotIn("--permanent", argv)
            self.assertNotIn("config", " ".join(argv))
            self.assertNotIn("--interactive", argv)
            method = argv[argv.index("--method") + 1]
            self.assertIn(method, [dbus.DBUS_NAME + ".NameHasOwner",
                                  dbus.BUS_NAME + ".getDefaultZone",
                                  *[dbus.ZONE_INTERFACE + "." + name for name in
                                    ("getActiveZones", "getZones")]])
            self.assertEqual(argv[argv.index("--object-path") + 1],
                             dbus.DBUS_PATH if method.endswith(".NameHasOwner") else dbus.OBJECT_PATH)
            return fw.CommandResult(0, replies[method.rsplit(".", 1)[-1]])

        self.client = dbus.FirewalldClient(runner=runtime_only, use_gio=False)
        self.runner.side_effect = runtime_only
        with patch.object(dbus.os.path, "isfile", return_value=True), \
                patch.object(dbus.os, "access", return_value=True):
            result = self.status(privileged=False)
        self.assertTrue(calls)
        self.assertFalse(result["rulesLoaded"])
        self.assertTrue(result["needsAuth"])
        self.assertEqual(result["zone"], "public")
        for key in ("rules", "permanentRules"):
            self.assertEqual(result[key], [])
        for key in ("incoming", "outgoing"):
            self.assertEqual(result[key], "")
        self.assertFalse(result["permanentLoaded"])
        self.assertEqual(result["permanentRules"], [])

    def test_unprivileged_denial_keeps_authorization_hint_without_elevation(self):
        self.client.get_zone_settings.side_effect = dbus.FirewalldDBusError("denied")
        responses = {"--state": fw.CommandResult(0, "running"),
                     "--get-default-zone": fw.CommandResult(0, "public"),
                     "--get-zones": fw.CommandResult(0, "public")}
        self.runner.side_effect = lambda argv, **_: responses.get(
            argv[-1], fw.CommandResult(1, "", "Not authorized"))
        result = self.status(privileged=False)
        self.assertTrue(result["needsAuth"])
        self.assertFalse(result["rulesLoaded"])
        for call in self.runner.call_args_list:
            argv = call.args[0]
            self.assertNotIn("pkexec", " ".join(argv))
            self.assertNotIn("--permanent", argv)
            self.assertNotIn("config", " ".join(argv))

    def test_authorized_status_reads_permanent_configuration(self):
        self.status(privileged=True)
        # It may open the Polkit dialog too (#294): it waits as long as a privileged read does.
        self.runner.assert_called_once_with(PERMANENT_READ, timeout=fw.READ_PRIVILEGED_TIMEOUT_SECONDS)

    def test_each_dbus_failure_falls_back_without_partial_payload(self):
        # A timeout of the zone settings is not here: it is a pending authorization (#294).
        for kind in ("unavailable", "denied", "failed"):
            self.client.get_zone_settings.side_effect = dbus.FirewalldDBusError(kind)
            self.runner.side_effect = lambda argv, **_: fw.CommandResult(252, "not running")
            result = self.status(privileged=True)
            self.assertFalse(result["active"])
            self.assertTrue(result["rulesLoaded"])
            self.assertEqual(result["rules"], [])
            self.assertEqual(result["detail"], "")

    def test_a_timeout_waiting_for_the_password_is_a_pending_authorization(self):
        # #294: the Polkit dialog was still open when the deadline passed. The read did not fail, and
        # asking firewall-cmd would open a second dialog for the same password.
        self.client.get_zone_settings.side_effect = dbus.FirewalldDBusError("timeout")
        self.runner.side_effect = AssertionError("No second dialog through firewall-cmd")
        result = self.status(privileged=True)
        self.assertTrue(result["needsAuth"])
        self.assertFalse(result["ok"])
        self.assertFalse(result["rulesLoaded"])
        self.assertEqual(result["messageKey"], "firewall.timeout")
        self.assertEqual(result["rules"], [])
        self.assertEqual(result["zone"], "public")
        self.runner.assert_not_called()

    def test_a_deadline_that_passes_around_the_zone_reads_is_a_pending_authorization(self):
        # #294: the deadline can pass at any of the three checks of the privileged read, not only inside
        # getZoneSettings2: just after it returns, before the next zone is read, or after the last zone
        # was parsed. Each one is the same pending authorization, and none may ask firewall-cmd.
        tick = fw.DBUS_READ_PRIVILEGED_SECONDS + 1
        real_rules = fw._firewalld_zone_rules

        def after_the_getter_returns(clock):
            def settings(zone):
                clock[0] += tick
                return self.settings
            self.client.get_zone_settings.side_effect = settings
            return real_rules

        def before_the_next_zone(clock):
            def rules(zone, lines, vendor_dir):
                if zone == "public":
                    clock[0] += tick
                return real_rules(zone, lines, vendor_dir)
            return rules

        def after_the_last_zone(clock):
            def rules(zone, lines, vendor_dir):
                if zone == "home":
                    clock[0] += tick
                return real_rules(zone, lines, vendor_dir)
            return rules

        cases = {"after the getter returns": (after_the_getter_returns, 1),
                 "before the next zone": (before_the_next_zone, 1),
                 "after the last zone": (after_the_last_zone, 2)}
        for name, (arrange, reads) in cases.items():
            with self.subTest(name):
                clock = [100.0]
                self.client.get_zone_settings.reset_mock()
                self.client.get_zone_settings.side_effect = None
                self.client.get_zone_settings.return_value = self.settings
                self.runner = Mock(side_effect=AssertionError("No second dialog through firewall-cmd"))
                rules = arrange(clock)
                with patch.object(fw.time, "monotonic", side_effect=lambda *, clock=clock: clock[0]), \
                        patch.object(fw, "_firewalld_zone_rules", rules):
                    result = self.status(privileged=True)
                self.assertEqual(self.client.get_zone_settings.call_count, reads)
                self.assertTrue(result["needsAuth"])
                self.assertFalse(result["ok"])
                self.assertFalse(result["rulesLoaded"])
                self.assertEqual(result["messageKey"], "firewall.timeout")
                self.assertEqual(result["rules"], [])
                self.assertEqual(result["zone"], "public")
                self.runner.assert_not_called()

    def test_the_dbus_read_that_may_ask_for_the_password_has_time_to_type_it(self):
        with patch.object(fw.time, "monotonic", return_value=100.0):
            self.status(privileged=True)
            self.assertEqual(self.client.deadline, 100.0 + fw.DBUS_READ_PRIVILEGED_SECONDS)
            self.assertEqual(self.client.authorization_timeout, fw.READ_PRIVILEGED_TIMEOUT_SECONDS)
            self.status(privileged=False)
            self.assertEqual(self.client.deadline, 100.0 + fw.DBUS_READ_SECONDS)
            self.assertEqual(self.client.authorization_timeout, self.client.timeout)
        self.assertGreater(fw.DBUS_READ_PRIVILEGED_SECONDS, fw.DBUS_READ_SECONDS)

    def cli_read(self, answers):
        """A privileged read through firewall-cmd (D-Bus is down); answers maps its last argument to a result."""
        self.client.get_default_zone.side_effect = dbus.FirewalldDBusError("unavailable")
        calls = []

        def run(argv, **kwargs):
            calls.append((argv[1:], kwargs["timeout"]))
            return answers[argv[-1]]

        self.runner = Mock(side_effect=run)
        return self.status(privileged=True), calls

    def test_the_firewall_cmd_listing_that_may_ask_for_the_password_has_time_to_type_it(self):
        timed_out = fw.CommandResult(-1, "", "timeout", timed_out=True)
        result, calls = self.cli_read({
            "--state": fw.CommandResult(0, "running"), "--get-default-zone": fw.CommandResult(0, "public"),
            "--get-zones": fw.CommandResult(0, "public"), "--list-all-zones": timed_out})
        self.assertIn((["--list-all-zones"], fw.READ_PRIVILEGED_TIMEOUT_SECONDS), calls)
        self.assertTrue(result["needsAuth"])
        self.assertFalse(result["ok"])
        self.assertFalse(result["rulesLoaded"])
        self.assertEqual(result["messageKey"], "firewall.timeout")
        # Neither a second dialog through pkexec nor a read of the default zone alone.
        self.assertEqual([argv[-1] for argv, _ in calls],
                         ["--state", "--get-default-zone", "--get-zones", "--list-all-zones"])

    def test_the_listing_of_the_default_zone_that_may_ask_for_the_password_has_time_to_type_it(self):
        timed_out = fw.CommandResult(-1, "", "timeout", timed_out=True)
        result, calls = self.cli_read({
            "--state": fw.CommandResult(0, "running"), "--get-default-zone": fw.CommandResult(0, "public"),
            "--get-zones": fw.CommandResult(0, "public"), "--list-all-zones": fw.CommandResult(1, "", "boom"),
            "--get-active-zones": fw.CommandResult(0, "public\n  interfaces: eth0\n"),
            "--list-all": timed_out})
        self.assertIn((["--zone=public", "--list-all"], fw.READ_PRIVILEGED_TIMEOUT_SECONDS), calls)
        self.assertTrue(result["needsAuth"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["messageKey"], "firewall.timeout")

    def test_the_permanent_read_that_may_ask_for_the_password_keeps_the_runtime_rules(self):
        # Runtime rules are read; the permanent configuration may be still waiting for the password.
        self.runner.side_effect = lambda argv, **kwargs: fw.CommandResult(-1, "", "timeout", timed_out=True)
        result = self.status(privileged=True)
        self.runner.assert_called_once_with(PERMANENT_READ, timeout=fw.READ_PRIVILEGED_TIMEOUT_SECONDS)
        self.assertTrue(result["rulesLoaded"])
        self.assertFalse(result["permanentLoaded"])
        self.assertEqual(result["permanentRules"], [])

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
        result = self.status(privileged=True)
        self.assertFalse(result["rulesLoaded"])
        self.assertIn("CLI runtime configuration error", result["detail"])
        self.assertIn("D-Bus", result["detail"])

    def test_whole_dbus_read_exhausts_budget_and_falls_back(self):
        # The privileged read has DBUS_READ_PRIVILEGED_SECONDS (#294) and the three getters that precede the
        # zone settings use it up: that is a failed read, which falls back to firewall-cmd. A budget that
        # runs out on the settings themselves is a pending authorization instead (see the test of #294).
        step = fw.DBUS_READ_PRIVILEGED_SECONDS // 3
        self.assertEqual(3 * step, fw.DBUS_READ_PRIVILEGED_SECONDS)
        now = 0
        calls = []
        replies = {"getDefaultZone": "('public',)",
                   "getActiveZones": "({'home': {}},)",
                   "getZones": "(['public', 'home'],)",
                   "getZoneSettings2": "(" + BASE_REPLY + ",)"}

        def slow_bus(argv, timeout):
            nonlocal now
            if argv[argv.index("--method") + 1] == dbus.DBUS_NAME + ".NameHasOwner":
                return fw.CommandResult(0, "(true,)")
            calls.append((argv, timeout))
            now += step
            return fw.CommandResult(0, replies[argv[argv.index("--method") + 1].split(".")[-1]])

        self.client = dbus.FirewalldClient(runner=slow_bus, use_gio=False)
        self.runner.side_effect = lambda argv, **_: fw.CommandResult(252, "not running")
        with patch.object(dbus.time, "monotonic", side_effect=lambda: now), \
                patch.object(dbus.os.path, "isfile", return_value=True), \
                patch.object(dbus.os, "access", return_value=True):
            result = self.status(privileged=True)
        self.assertEqual(now, fw.DBUS_READ_PRIVILEGED_SECONDS)
        self.assertEqual(len(calls), 3)  # the zone settings are never asked
        self.assertTrue(calls[-1][0][calls[-1][0].index("--method") + 1].endswith(".getZones"))
        self.assertEqual(calls[-1][1], dbus.READ_TIMEOUT_SECONDS + 1)
        self.runner.assert_called_once()
        self.assertFalse(result["active"])
        self.assertTrue(result["rulesLoaded"])
        self.assertEqual(result["rules"], [])

    def test_empty_active_zones_still_reads_default(self):
        self.client.get_active_zones.return_value = {}
        self.assertEqual(self.status()["ruleZones"], ["public"])

    def test_every_kind_is_read_from_the_keys_firewalld_sends(self):
        rules = {(rule["kind"], rule["target"]) for rule in self.status(privileged=True)["rules"]}
        self.assertLessEqual({
            ("icmp-block", "echo-request"), ("source-port", "53/udp"), ("icmp-block-inversion", ""),
            ("forward-port", "port=80:proto=tcp:toport=8080:toaddr=192.0.2.1"),
            ("rich", 'rule family="ipv4" source address="10.0.0.0/8" accept'),
        }, rules)

    def test_a_missing_mandatory_key_is_an_error_instead_of_a_default(self):
        for key in BASE_SETTINGS:
            settings = {name: value for name, value in self.settings.items() if name != key}
            with self.subTest(key=key), self.assertRaises(dbus.FirewalldDBusError):
                fw._dbus_zone_lines("public", settings)

    def test_empty_lists_left_out_by_firewalld_are_valid(self):
        self.client.get_zone_settings.return_value = zone_settings()
        result = self.status(privileged=True)
        self.assertTrue(result["rulesLoaded"])
        self.assertEqual({rule["kind"] for rule in result["rules"]}, {"target"})

    def public_rules(self):
        return [rule for rule in self.status(privileged=True)["rules"] if rule["zone"] == "public"]

    def test_unknown_dbus_keys_are_shown_and_never_removable(self):
        self.client.get_zone_settings.return_value = zone_settings(
            new_setting=True, new_number=0, new_list=["one", "two"], new_pairs=[["80", "tcp"]],
            new_map={"key": "value"}, new_text="a\n  rich rules:\n    rule accept", empty_list=[],
            empty_text="", empty_map={}, short="Public", description="For public areas.", version="1")
        rules = self.public_rules()
        unknown = [rule for rule in rules if rule.get("unrecognized")]
        self.assertEqual(sorted(rule["target"] for rule in unknown), [
            "new-list: one two", "new-map: key=value", "new-number: 0", "new-pairs: 80/tcp",
            "new-setting: yes", "new-text: a   rich rules:     rule accept",
        ])
        self.assertEqual({rule["removable"] for rule in unknown}, {False})
        self.assertEqual({rule["kind"] for rule in rules}, {"target", "rule"})

    def test_unknown_dbus_values_are_shown_without_escapes_or_hidden_characters(self):
        self.client.get_zone_settings.return_value = zone_settings(
            new_text="a\x1b[31mb\x1b]0;title\x07c\u202ed\u200be\u2028f\ue000g", new_list=["x\u2066", "\x1b[0my"])
        unknown = sorted(rule["target"] for rule in self.public_rules() if rule.get("unrecognized"))
        self.assertEqual(unknown, ["new-list: x y", "new-text: abcdefg"])

    def test_an_unterminated_escape_string_in_an_unknown_dbus_value_marks_it_as_cut(self):
        self.client.get_zone_settings.return_value = zone_settings(new_list=["a\x1b]x", "b", "c"], other="plain")
        unknown = {rule["target"]: rule.get("truncated") for rule in self.public_rules() if rule.get("unrecognized")}
        self.assertEqual(unknown, {"new-list: a": True, "other: plain": None})

    def test_an_unknown_dbus_key_never_passes_for_a_known_one(self):
        self.client.get_zone_settings.return_value = zone_settings(**{"icmp-blocks": ["echo-request"]})
        rules = self.public_rules()
        self.assertEqual([rule["kind"] for rule in rules], ["target", "rule"])
        self.assertTrue(rules[1]["unrecognized"])

    def test_an_unknown_dbus_key_with_leading_whitespace_never_passes_for_a_known_one(self):
        for key in ("  services", "\tservices", " \t ports", "  target", "\trule x",
                    "\vservices", "\xa0services", "\u2028services", "\v\xa0ports", "\u2028\xa0target",
                    "\xa0rule x", "\u2028icmp-blocks"):
            with self.subTest(key=key):
                self.client.get_zone_settings.return_value = zone_settings(**{key: "ssh"})
                rules = self.public_rules()
                self.assertEqual([rule["kind"] for rule in rules], ["target", "rule"])
                self.assertTrue(rules[1]["unrecognized"])
                self.assertFalse(rules[1]["removable"])

    def test_zone_priorities_are_read_from_dbus(self):
        self.client.get_zone_settings.return_value = zone_settings(ingress_priority=-10, egress_priority=5)
        rules = self.public_rules()
        self.assertEqual([(r["kind"], r["target"], r.get("unrecognized")) for r in rules[1:]],
                         [("ingress-priority", "-10", None), ("egress-priority", "5", None)])
        self.client.get_zone_settings.return_value = zone_settings(ingress_priority=0, egress_priority=0)
        self.assertEqual([r["kind"] for r in self.public_rules()], ["target"])
        for value in ("5", True, None):
            with self.subTest(value=value), self.assertRaises(dbus.FirewalldDBusError):
                fw._dbus_zone_lines("public", zone_settings(ingress_priority=value))

    def test_a_missing_mandatory_key_falls_back_to_firewall_cmd(self):
        responses = {"--state": fw.CommandResult(0, "running"),
                     "--get-default-zone": fw.CommandResult(0, "public"),
                     "--get-zones": fw.CommandResult(0, "public home"),
                     "--list-all-zones": fw.CommandResult(
                         0, "public (default, active)\n  target: default\n  ports: 9999/tcp\n")}

        def run(argv, **_):
            if "--permanent" in argv:
                return fw.CommandResult(1)
            return responses[argv[-1]]

        for key in BASE_SETTINGS:
            with self.subTest(key=key):
                self.client.get_zone_settings.return_value = {
                    name: value for name, value in self.settings.items() if name != key}
                self.runner = Mock(side_effect=run)
                result = self.status(privileged=True)
                self.assertTrue(result["rulesLoaded"])
                self.assertIn(("port", "9999/tcp"), {(r["kind"], r["target"]) for r in result["rules"]})
                self.assertNotIn("https", {r["target"] for r in result["rules"]})
                self.runner.assert_any_call(["/usr/bin/firewall-cmd", "--list-all-zones"],
                                            timeout=fw.READ_PRIVILEGED_TIMEOUT_SECONDS)

    def test_permanent_only_unrecognized_entries_are_not_dropped(self):
        self.client.get_zone_settings.return_value = zone_settings(new_setting="both")
        permanent = "public\n  target: default\n  new-setting: both\n  new-setting: saved\n"
        self.runner = Mock(return_value=fw.CommandResult(0, permanent + "home\n  target: default\n"))
        result = self.status(privileged=True)
        self.assertEqual([(r["target"], r["runtime"], r["permanent"]) for r in result["permanentRules"]],
                         [("new-setting: both", True, True), ("new-setting: saved", False, True)])
        runtime = next(r for r in result["rules"] if r.get("unrecognized"))
        self.assertEqual((runtime["runtime"], runtime["permanent"]), (True, True))

    def test_a_list_printed_over_several_lines_is_the_same_configuration(self):
        self.client.get_zone_settings.return_value = zone_settings(new_list=["one", "two"], other_list=["x", "y"])
        self.runner = Mock(return_value=fw.CommandResult(0,
            "public\n  target: default\n  new-list: \n\tone\n\ttwo\n  other-list: x y\n\n"
            "home\n  target: default\n"))
        result = self.status(privileged=True)

        def states(rules):
            return [(r["target"], r["runtime"], r["permanent"])
                    for r in rules if r.get("unrecognized") and r["zone"] == "public"]

        self.assertEqual(states(result["rules"]),
                         [("new-list: one two", True, True), ("other-list: x y", True, True)])
        self.assertEqual(states(result["permanentRules"]),
                         [("new-list: one", True, True), ("new-list: two", True, True),
                          ("other-list: x y", True, True)])

    def test_a_dbus_value_with_spaces_is_one_unrecognized_entry(self):
        self.client.get_zone_settings.return_value = zone_settings(
            services=["ssh", "http https"], ports=[["80 81", "tcp"]], protocols=["a b"], sources=[""])
        result = self.status(privileged=True)
        public = [r for r in result["rules"] if r["zone"] == "public"]
        self.assertEqual([r["target"] for r in public if r["kind"] == "service"], ["ssh"])
        self.assertFalse({"port", "protocol", "source"} & {r["kind"] for r in public})
        unknown = [r for r in public if r.get("unrecognized")]
        self.assertEqual(sorted(r["target"] for r in unknown),
                         ["ports: 80 81/tcp", "protocols: a b", "services: http https", "sources:"])
        self.assertFalse(any(r["removable"] for r in unknown))

    def test_an_empty_rich_rule_or_target_is_shown_as_unrecognized(self):
        for empty in ("", "   "):
            with self.subTest(empty=empty):
                self.client.get_zone_settings.return_value = zone_settings(target=empty, rules_str=[empty])
                public = [r for r in self.status(privileged=True)["rules"] if r["zone"] == "public"]
                self.assertFalse({"target", "rich"} & {r["kind"] for r in public})
                unknown = [r for r in public if r.get("unrecognized")]
                self.assertEqual(sorted(r["target"] for r in unknown), ["rich rules:", "target:"])
                self.assertFalse(any(r["removable"] for r in unknown))

    def test_malformed_dbus_settings_and_zone_names_fall_back(self):
        self.runner.side_effect = lambda argv, **_: fw.CommandResult(252, "not running")
        for settings in (None, zone_settings(services="ssh"), zone_settings(ports=[["80"]]),
                         zone_settings(services=["ssh\nhome"]), zone_settings(forward="false"),
                         zone_settings(forward_ports=["bad"]), zone_settings(source_ports=[["53"]]),
                         zone_settings(icmp_blocks="echo-request"), zone_settings(rules_str="rule")):
            self.client.get_zone_settings.return_value = settings
            self.assertFalse(self.status(privileged=True)["active"])
        self.client.get_default_zone.return_value = "../bad"
        self.assertFalse(self.status(privileged=True)["active"])


class RuntimeTransportTests(unittest.TestCase):
    def setUp(self):
        owner = patch.object(dbus.FirewalldClient, "has_owner", return_value=True)
        owner.start()
        self.addCleanup(owner.stop)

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
        self.settings = {"public": zone_settings(services=[], ports=[]),
                         "home": zone_settings(services=[], ports=[])}
        self.client.get_zone_settings.side_effect = lambda zone: self.settings[zone]
        self.runner = Mock(side_effect=permanent_read_unavailable)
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
                self.settings["home"] = zone_settings(ports=[["8080", "tcp"]], services=["ssh"])

                def write(*unused, action=action):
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
                self.assertTrue(all(call.args[0] == PERMANENT_READ for call in self.runner.call_args_list))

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
                self.settings["home"] = zone_settings(ports=[["8080", "tcp"]], services=["ssh"])
                # Matching rules in another zone cannot confirm the selected zone.
                self.settings["public"] = zone_settings(ports=[["443", "tcp"]], services=["https"])
                result = self.action(action, args)
                self.assertFalse(result["ok"])
                self.assertEqual(result["messageKey"], "firewall.runtime_uncertain")
                self.assertTrue(result["rulesLoaded"])
                self.assertTrue(any(rule["zone"] == "home" and rule["target"] == "8080/tcp"
                                    for rule in result["rules"]))
                self.assertTrue(all(call.args[0] == PERMANENT_READ for call in self.runner.call_args_list))

    def test_privileged_capabilities_require_pkexec(self):
        for helper in ("", "/usr/bin/pkexec"):
            with self.subTest(pkexec=bool(helper)):
                self.bins["pkexec"] = helper
                result = fw.read_status(binaries=self.bins, runner=self.runner, dbus_client=self.client)
                self.assertTrue(result["canMutate"])
                self.assertTrue(result["canSetZone"])
                self.assertTrue(result["canSetEnabled"])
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
                before = fw.read_status(privileged=True, firewalld_permanent=False, binaries=self.bins, runner=self.runner, dbus_client=self.client)
                self.client.reset_mock()
                self.client.add_service.side_effect = dbus.FirewalldDBusError(kind)
                result = self.action("add-service", ["ssh", "public"])
                self.assertFalse(result["ok"])
                self.assertEqual(result["messageKey"], "firewall." + key)
                self.assertEqual(result["rules"], before["rules"])
                self.client.add_service.assert_called_once_with("public", "ssh")
                # The zone of the rules is read first; the other zone is read only for its target.
                self.assertEqual(self.client.get_zone_settings.call_args_list, [(("public",),), (("home",),)])
                self.assertTrue(all(call.args[0] == PERMANENT_READ for call in self.runner.call_args_list))

    def test_ambiguous_failure_after_write_returns_changed_state_without_retry(self):
        for kind in ("timeout", "failed", "unavailable"):
            with self.subTest(kind=kind):
                self.client.reset_mock()

                def write(zone, service, *, kind=kind):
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
                self.assertTrue(all(call.args[0] == PERMANENT_READ for call in self.runner.call_args_list))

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


class PermanentActionTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.get_default_zone.return_value = "public"
        self.client.get_active_zones.return_value = {}
        self.client.get_zones.return_value = ["public", "home"]
        self.runtime = {"public": zone_settings(services=[], ports=[]),
                        "home": zone_settings(services=[], ports=[])}
        self.permanent = {"public": zone_settings(services=[], ports=[]),
                          "home": zone_settings(services=[], ports=[])}
        self.client.get_zone_settings.side_effect = lambda zone: self.runtime[zone]
        self.bins = {"firewall_cmd": "/usr/bin/firewall-cmd", "pkexec": "/usr/bin/pkexec"}
        self.calls = []
        self.denied = False
        self.read_failed = False
        for method in ("add_port", "remove_port", "add_service", "remove_service"):
            getattr(self.client, method).side_effect = self.writer(method)

    def writer(self, method):
        def write(zone, *target):
            field = "ports" if method.endswith("port") else "services"
            value = list(target) if field == "ports" else target[0]
            if method.startswith("add"):
                if value not in self.runtime[zone][field]:
                    self.runtime[zone][field].append(value)
            elif value in self.runtime[zone][field]:
                self.runtime[zone][field].remove(value)
            else:
                raise dbus.FirewalldDBusError("not_enabled")
        return write

    def runner(self, argv, **unused):
        self.calls.append(argv)
        if argv == PERMANENT_READ:
            if self.read_failed:
                return fw.CommandResult(1)
            text = ""
            for zone, settings in self.permanent.items():
                # firewall-cmd prints the target right after the zone name.
                text += zone + "\n  target: " + settings["target"]
                text += "\n  services: " + " ".join(settings["services"])
                text += "\n  ports: " + " ".join("/".join(port) for port in settings["ports"]) + "\n"
            return fw.CommandResult(0, text)
        self.assertEqual(argv[:len(ENV_PREFIX)], ENV_PREFIX)
        argv = argv[len(ENV_PREFIX):]
        self.assertEqual(argv[:3], ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--permanent"])
        self.assertEqual(len(argv), 5)
        if self.denied:
            return fw.CommandResult(126, "", "Not authorized")
        zone = argv[3].removeprefix("--zone=")
        action, value = argv[4].removeprefix("--").split("=", 1)
        field = "ports" if action.endswith("port") else "services"
        value = value.split("/") if field == "ports" else value
        if action.startswith("add"):
            if value not in self.permanent[zone][field]:
                self.permanent[zone][field].append(value)
        elif value in self.permanent[zone][field]:
            self.permanent[zone][field].remove(value)
        return fw.CommandResult(0)

    def action(self, action="add-service", args=None):
        return fw.perform_action(action, args if args is not None else ["https", "home", "--permanent"],
                                 binaries=self.bins, runner=self.runner, dbus_client=self.client,
                                 no_new_privs=False)

    def test_all_four_actions_change_only_selected_rule_and_read_both_states(self):
        cases = (("add-port", ["8080", "tcp", "home", "--permanent"]),
                 ("remove-port", ["8080/tcp", "home", "--permanent"]),
                 ("add-service", ["https", "home", "--permanent"]),
                 ("remove-service", ["https", "home", "--permanent"]))
        for action, args in cases:
            with self.subTest(action=action):
                self.setUp()
                for state in (self.runtime, self.permanent):
                    state["public"]["services"] = ["ssh"]
                    if action.startswith("remove"):
                        state["home"] = zone_settings(services=["https"], ports=[["8080", "tcp"]])
                result = self.action(action, args)
                self.assertTrue(result["ok"], result)
                self.assertTrue(result["permanentLoaded"])
                self.assertEqual(self.calls[-1], PERMANENT_READ)
                self.assertEqual(self.runtime["home"], self.permanent["home"])
                self.assertEqual(self.permanent["public"]["services"], ["ssh"])
                self.assertNotIn("--runtime-to-permanent", str(self.calls))
                self.assertNotIn("--reload", str(self.calls))

    def test_runtime_success_permanent_denial_is_partial_with_actual_state(self):
        self.denied = True
        result = self.action()
        self.assertFalse(result["ok"])
        self.assertEqual(result["messageKey"], "firewall.auth_cancelled")
        self.assertIn("firewall.auth_cancelled", result["detail"])
        rule = next(rule for rule in result["rules"] if rule["target"] == "https")
        self.assertTrue(rule["runtime"])
        self.assertFalse(rule["permanent"])
        self.assertEqual(result["permanentRules"], [])

    def test_permanent_failures_preserve_cause_even_when_read_is_unavailable(self):
        cases = (
            (fw.CommandResult(126), "firewall.auth_cancelled"),
            (fw.CommandResult(127, "", "Not authorized"), "firewall.auth_failed"),
            (fw.CommandResult(127, "", "No authentication agent found"), "firewall.polkit_agent_missing"),
            (fw.FirewallError("firewall.pkexec_missing"), "firewall.pkexec_missing"),
        )
        for failure, key in cases:
            for read_failed in (False, True):
                with self.subTest(key=key, read_failed=read_failed):
                    self.setUp()
                    self.read_failed = read_failed
                    runner = self.runner

                    def fail_write(argv, *, runner=runner, failure=failure, **kwargs):
                        if argv == PERMANENT_READ:
                            return runner(argv, **kwargs)
                        if isinstance(failure, Exception):
                            raise failure
                        return failure

                    if key == "firewall.pkexec_missing":
                        self.bins["pkexec"] = ""
                    with patch.object(self, "runner", side_effect=fail_write):
                        result = self.action()
                    self.assertFalse(result["ok"])
                    self.assertEqual(result["messageKey"], key)
                    self.assertIn(key, result["detail"])
                    if not isinstance(failure, Exception) and failure.stderr:
                        self.assertIn(failure.stderr, result["detail"])

    def test_verified_desired_state_succeeds_despite_permanent_exit_failure(self):
        for action, args, key in (
            ("remove-service", ["https", "home", "--permanent"], "firewall.rule_removed"),
            ("remove-port", ["8080/tcp", "home", "--permanent"], "firewall.rule_removed"),
            ("add-service", ["https", "home", "--permanent"], "firewall.rule_added"),
            ("add-port", ["8080", "tcp", "home", "--permanent"], "firewall.rule_added"),
        ):
            with self.subTest(action=action):
                self.setUp()
                if action.startswith("add"):
                    self.permanent["home"] = zone_settings(services=["https"], ports=[["8080", "tcp"]])
                self.denied = True
                result = self.action(action, args)
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["messageKey"], key)
                self.assertEqual(result["detail"], "")

    def test_a_rejected_zone_is_invalid_and_never_saved_permanently(self):
        cases = (("add-port", "add_port", ["8080", "tcp"]), ("remove-port", "remove_port", ["8080/tcp"]),
                 ("add-service", "add_service", ["https"]), ("remove-service", "remove_service", ["https"]))
        for action, method, target in cases:
            with self.subTest(action=action):
                self.setUp()
                getattr(self.client, method).side_effect = dbus.FirewalldDBusError("invalid_zone")
                result = self.action(action, target + ["home", "--permanent"])
                self.assertEqual((result["ok"], result["messageKey"]), (False, "firewall.zone_invalid"))
                self.assertEqual(self.calls, [PERMANENT_READ])

    def test_runtime_denied_does_not_attempt_permanent_write(self):
        self.client.add_service.side_effect = dbus.FirewalldDBusError("denied")
        result = self.action()
        self.assertFalse(result["ok"])
        self.assertEqual(result["messageKey"], "firewall.runtime_denied")
        self.assertEqual(self.calls, [PERMANENT_READ])
        self.assertFalse(any(rule["kind"] in {"port", "service"} for rule in result["rules"]))

    def test_runtime_timeout_after_apply_reports_partial_without_privileged_retry(self):
        def write(zone, service):
            self.runtime[zone]["services"].append(service)
            raise dbus.FirewalldDBusError("timeout")
        self.client.add_service.side_effect = write
        result = self.action()
        self.assertEqual(result["messageKey"], "firewall.rule_partial")
        self.assertEqual(self.calls, [PERMANENT_READ])

    def test_missing_permanent_read_reports_unknown_not_success_or_difference(self):
        self.read_failed = True
        result = self.action()
        self.assertFalse(result["ok"])
        self.assertFalse(result["permanentLoaded"])
        self.assertEqual(result["messageKey"], "firewall.rule_uncertain")
        self.assertNotIn("permanent", next(rule for rule in result["rules"] if rule["target"] == "https"))

    def test_remove_permanent_only_rule_and_compare_loaded_state(self):
        self.permanent["home"]["services"] = ["https"]
        before = fw.read_status(binaries=self.bins, runner=self.runner, dbus_client=self.client,
                                firewalld_zone="home", privileged=True)
        self.assertFalse(before["permanentRules"][0]["runtime"])
        result = self.action("remove-service", ["https", "home", "--permanent"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["permanentRules"], [])

    def test_permanent_action_loads_configuration_after_unprivileged_status(self):
        before = fw.read_status(binaries=self.bins, runner=self.runner,
                                dbus_client=self.client, firewalld_zone="home")
        self.assertFalse(before["permanentLoaded"])
        self.assertEqual(self.calls, [])

        result = self.action("add-service", ["https", "home", "--permanent"])

        self.assertTrue(result["ok"], result)
        self.assertTrue(result["permanentLoaded"])
        self.assertEqual(self.calls[-1], PERMANENT_READ)
        self.assertTrue(any(rule["target"] == "https" for rule in result["permanentRules"]))

    def test_default_runtime_mode_never_writes_permanent_configuration(self):
        result = self.action(args=["https", "home"])
        self.assertTrue(result["ok"])
        self.assertEqual(self.calls, [])
        self.assertFalse(result["permanentLoaded"])
        self.assertNotIn("permanent", next(rule for rule in result["rules"] if rule["target"] == "https"))

    def test_permanent_input_validation_precedes_all_writes(self):
        for action, args in (("add-port", ["80;id", "tcp", "home", "--permanent"]),
                             ("remove-service", ["https;id", "home", "--permanent"]),
                             ("add-service", ["https", "../bad", "--permanent"]),
                             ("add-service", ["https", "home", "--invalid"])):
            with self.subTest(args=args):
                self.calls = []
                result = self.action(action, args)
                self.assertFalse(result["ok"])
                self.assertEqual(self.calls, [])
                for method in ("add_port", "remove_port", "add_service", "remove_service"):
                    getattr(self.client, method).assert_not_called()


if __name__ == "__main__":
    unittest.main()
