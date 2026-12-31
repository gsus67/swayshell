import ast
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import ClassVar
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT / "lib"))

from tests.unit.firewall_cli_loader import load_firewall_cli
from tests.unit.probe_process import run_in_group
from tests.unit.ufw_guard import forbid_host_ufw_reads

from swayshell import firewall as fw
from swayshell.i18n import t, using_language


def setUpModule():
    forbid_host_ufw_reads(fw)
    # These legacy tests exercise CLI fallback, even on hosts with PyGObject.
    # D-Bus transports and preference are simulated in test_firewalld_dbus.py.
    fallback = patch.object(fw, "FirewalldClient")
    fallback.start().return_value.get_default_zone.side_effect = fw.FirewalldDBusError("unavailable")
    unittest.addModuleCleanup(fallback.stop)



def runtime_client(zone="public"):
    client = Mock()
    client.get_default_zone.return_value = zone
    client.get_active_zones.side_effect = fw.FirewalldDBusError("unavailable")
    return client


def saving_client(zone="public"):
    """A client whose default zone and zones in use can be read and filter: save-permanent may go ahead."""
    client = Mock()
    client.get_default_zone.return_value = zone
    client.get_active_zones.return_value = {zone: {"interfaces": ["eth0"]}}
    client.get_zone_settings.return_value = {"target": "default", "rules_str": []}
    return client


class UnprivilegedFirewallTests(unittest.TestCase):
    def test_status_allows_only_public_bus_methods(self):
        from swayshell.firewalld_dbus import FirewalldClient

        calls = []

        class PublicClient(FirewalldClient):
            def has_owner(self, **unused):
                return True  # Bus daemon ownership is separate from firewalld API.

            def _call(self, method, *args, **unused):
                if method not in {"getDefaultZone", "getZones", "getActiveZones", "Get"}:
                    raise AssertionError("Unexpected protected method: " + method)
                calls.append(method)
                return {"getDefaultZone": "public", "getZones": ["public", "home"],
                        "getActiveZones": {"home": {}}}[method]

        runner = Mock(side_effect=AssertionError("Unexpected CLI detail query"))
        for cli in (False, True):
            with self.subTest(cli=cli):
                if cli:
                    replies = {"--state": "running", "--get-default-zone": "public",
                               "--get-zones": "public home", "--get-active-zones": "home\n  interfaces: eth0"}
                    runner.side_effect = lambda argv, *, replies=replies, **unused: fw.CommandResult(0, replies[argv[-1]])
                result = fw.read_status(privileged=False,
                                        binaries={"firewall_cmd": "/usr/bin/firewall-cmd"},
                                        runner=runner, dbus_client=PublicClient(use_gio=False),
                                        firewalld_cli=cli)
                self.assertTrue(result["active"])
                self.assertTrue(result["needsAuth"])
                self.assertFalse(result["rulesLoaded"])
                self.assertEqual(result["zone"], "public")
                self.assertEqual(result["ruleZones"], ["public", "home"])
                self.assertEqual(result["rules"], [])
                self.assertEqual(result["permanentRules"], [])
                self.assertEqual(result["incoming"], "")
                self.assertEqual(result["outgoing"], "")
        self.assertEqual(calls, ["getDefaultZone", "getActiveZones", "getZones"])

    def test_activity_never_constructs_a_firewalld_client(self):
        with patch.object(fw, "FirewalldClient", side_effect=AssertionError("Unexpected bus access")):
            for kind in ("logs", "connections"):
                result = fw.read_activity(kind, exists=lambda _path: True,
                                          runner=lambda *args, **kwargs: fw.CommandResult(0, ""))
                self.assertTrue(result["ok"])


# What the wrapper puts in front of a privileged command when there is no systemd-run to set the language.
ENV_PREFIX = ["/usr/bin/env", "LC_ALL=C", "LANG=C", "LANGUAGE="]


def unwrapped(argv):
    """The command without the language prefix, as the fake runners of the tests without systemd-run read it."""
    argv = list(argv)
    return argv[len(ENV_PREFIX):] if argv[:len(ENV_PREFIX)] == ENV_PREFIX else argv


FIREWALLD_LIST_ALL_SAMPLE = """\
FedoraWorkstation (default, active)
  target: default
  ingress-priority: 0
  egress-priority: 0
  icmp-block-inversion: no
  interfaces: wlp0s20f3 enp1s0
  sources: 192.168.10.0/24
  services: cockpit dhcpv6-client mdns ssh --evil;id
  ports: 8080/tcp 6000-6010/udp 99999/tcp bad;port/tcp
  protocols: gre
  forward: yes
  masquerade: no
  forward-ports:
  source-ports:
  icmp-blocks:
  rich rules:
\trule family="ipv4" source address="10.0.0.0/8" accept
"""

UFW_VERBOSE_SAMPLE = """\
Status: active
Logging: on (low)
Default: deny (incoming), allow (outgoing), disabled (routed)
New profiles: skip

To                         Action      From
--                         ------      ----
22/tcp                     ALLOW IN    Anywhere
80/tcp                     ALLOW IN    Anywhere
8000:8010/udp              ALLOW IN    Anywhere
53                         ALLOW IN    Anywhere
443/tcp                    ALLOW IN    192.168.1.0/24
25/tcp                     DENY OUT    Anywhere
Apache Full                ALLOW IN    Anywhere
22/tcp (v6)                ALLOW IN    Anywhere (v6)
8000:8010/udp (v6)         ALLOW IN    Anywhere (v6)
53 (v6)                    ALLOW IN    Anywhere (v6)
9090/tcp (v6)              ALLOW IN    Anywhere (v6)
"""

UFW_NUMBERED_SAMPLE = """\
Status: active

     To                         Action      From
     --                         ------      ----
[ 1] 22/tcp                     ALLOW IN    Anywhere
[ 2] 80/tcp                     ALLOW IN    10.0.0.0/8
[ 3] 22/tcp (v6)                ALLOW IN    Anywhere (v6)
"""

UFW_SPANISH_SAMPLE = """\
Estado: activo
Registro: on (low)
Predeterminado: deny (incoming), allow (outgoing), disabled (routed)

Hasta                      Acción      Desde
--                         ------      ----
22/tcp                     ALLOW IN    Anywhere
"""

FIREWALLD_ACTIVE_ZONES_SAMPLE = """\
home (active)
  target: default
  interfaces: enp1s0
  sources: 10.10.0.0/16
  services: ssh https
  ports: 4321/sctp
  rich rules:
    rule family="ipv4" source address="10.0.0.0/8" accept
public (default)
  target: default
  services: ssh dhcpv6-client mdns
  ports: 8080/tcp
unused
  target: default
  services: ftp
"""


class FirewallBridgeTests(unittest.TestCase):
    def test_privileged_bridge_does_not_dispatch(self):
        cli = load_firewall_cli()
        with patch.object(cli.os, "geteuid", return_value=0), patch.object(cli, "perform_action") as action, patch.object(cli, "read_status") as status:
            self.assertEqual(cli.main(["set-enabled", "on"]), {
                "ok": False, "messageKey": "firewall.root_unsupported",
            })
            self.assertFalse(cli.main(["status"])["ok"])
            action.assert_not_called()
            status.assert_not_called()

    def test_the_terminal_listing_says_that_the_list_is_incomplete(self):
        cli = load_firewall_cli()
        result = {"ok": True, "rulesLoaded": True, "rules": [
            {"kind": "rule", "target": "something else", "removable": False, "unrecognized": True},
        ], "permanentRules": [
            {"kind": "service", "target": "in-both", "runtime": True},
            {"kind": "service", "target": "saved-only", "runtime": False},
        ]}
        for language in ("es", "en"):
            with self.subTest(language=language):
                texts = json.loads((ROOT / f"i18n/{language}.json").read_text())
                output = io.StringIO()
                with patch.object(cli.os, "geteuid", return_value=1000), patch.object(cli.sys, "stdin"), \
                        patch.object(cli, "detect_binaries", return_value={}), \
                        patch.object(cli, "main", return_value=result), contextlib.redirect_stdout(output):
                    self.assertEqual(cli.terminal_main([language, "status-auth"]), 0)
                self.assertIn("something else · " + texts["firewall.unrecognized"], output.getvalue())
                self.assertIn(texts["firewall.rules_incomplete_terminal"], output.getvalue())
                # The terminal has no such section; only the panel does.
                self.assertNotIn(texts["firewall.advanced_rules"], output.getvalue())
                self.assertIn("saved-only · " + texts["firewall.permanent_only"], output.getvalue())
                self.assertNotIn("in-both", output.getvalue())

    def test_the_terminal_listing_marks_cut_entries(self):
        cli = load_firewall_cli()
        result = {"ok": True, "rulesLoaded": True, "rules": [
            {"kind": "source", "target": "aaa\u2026", "removable": False, "truncated": True},
        ]}
        texts = json.loads((ROOT / "i18n/en.json").read_text())
        output = io.StringIO()
        with patch.object(cli.os, "geteuid", return_value=1000), patch.object(cli.sys, "stdin"), \
                patch.object(cli, "detect_binaries", return_value={}), \
                patch.object(cli, "main", return_value=result), contextlib.redirect_stdout(output):
            self.assertEqual(cli.terminal_main(["en", "status-auth"]), 0)
        self.assertIn("aaa\u2026 · " + texts["firewall.truncated"], output.getvalue())
        self.assertIn(texts["firewall.rules_incomplete_terminal"], output.getvalue())

    def test_the_terminal_listing_shows_the_comment_without_hidden_characters(self):
        cli = load_firewall_cli()
        hidden = "\u202e\u2028\u200b\u2066\ufeff\x1b"
        result = {"ok": True, "rulesLoaded": True, "rules": [
            {"kind": "port", "target": "22" + hidden + "/tcp", "action": "allow", "direction": "in",
             "from": "Any" + hidden + "where", "comment": "my " + hidden + "note", "truncated": True,
             "removable": False},
        ]}
        output = io.StringIO()
        with patch.object(cli.os, "geteuid", return_value=1000), patch.object(cli.sys, "stdin"), \
                patch.object(cli, "detect_binaries", return_value={}), \
                patch.object(cli, "main", return_value=result), contextlib.redirect_stdout(output):
            self.assertEqual(cli.terminal_main(["en", "status-auth"]), 0)
        self.assertIn("22/tcp · allow · in · Anywhere · my note · ", output.getvalue())
        for char in hidden:
            self.assertNotIn(char, output.getvalue())
        # The same characters the panel removes.
        theme = (ROOT / "shell/core/Theme.qml").read_text()
        self.assertIn("/" + cli.HIDDEN_CHARS_RE.pattern + "/g", theme)

    def test_firewall_view_translations_exist_in_both_languages(self):
        import re
        keys = set(re.findall(r'I18n.t\("(firewall\.[a-z_-]+)"\s*[,)]',
                              (ROOT / "shell/core/FirewallView.qml").read_text()))
        keys.update("firewall.tab_" + name for name in ("rules", "zones", "connections", "logs"))
        keys.update("firewall.summary_" + name for name in ("incoming", "outgoing"))
        keys.update("firewall.kind_" + name for name in (
            "service", "port", "rich", "rule", "policy", "target", "interface",
            "source", "protocol", "forward-port", "source-port", "icmp-block",
            "forward", "masquerade", "icmp-block-inversion", "ingress-priority", "egress-priority",
        ))
        for language in ("es", "en"):
            data = json.loads((ROOT / "i18n" / (language + ".json")).read_text())
            self.assertFalse(keys - data.keys(), (language, keys - data.keys()))


class FirewallTerminalCliTests(unittest.TestCase):
    """The terminal helper validates what it is given and shows why a change failed (#295)."""

    @classmethod
    def setUpClass(cls):
        cls.cli = load_firewall_cli("firewall_terminal_cli")

    def run_terminal(self, arguments, result=None, *, tty=True, euid=1000, backend="none"):
        """Return (exit code, printed lines, the mocked `main`)."""
        printed = []
        result = {"ok": True, "messageKey": "firewall.rule_added"} if result is None else result
        with patch.object(self.cli.os, "geteuid", return_value=euid), \
                patch.object(self.cli.sys, "stdin", Mock(isatty=lambda: tty)), \
                patch.object(self.cli, "detect_binaries", return_value={"systemd_run": "/usr/bin/systemd-run"}), \
                patch.object(self.cli, "detect_backend", return_value=backend) as self.detect, \
                patch.object(self.cli, "main", return_value=result) as main, \
                patch("builtins.print", side_effect=lambda *values: printed.append(" ".join(map(str, values)))):
            code = self.cli.terminal_main(arguments)
        return code, printed, main

    def test_every_change_the_window_sends_is_accepted(self):
        for action in (
            ["status-auth"], ["set-enabled", "on"], ["set-zone", "home"], ["save-permanent"],
            ["set-interface", "eth0", "home", "--permanent"], ["set-interface", "eth0", "home"],
            ["set-policy", "incoming", "deny"],
            ["add-port", "80", "tcp"], ["add-port", "80", "tcp", "home", "--runtime"],
            ["remove-port", "80/tcp", "home", "--permanent"], ["add-service", "ssh", "home", "--runtime"],
            ["remove-service", "ssh", "home"], ["remove-rule", "allow", "in", "22/tcp"],
        ):
            with self.subTest(action=action):
                code, printed, main = self.run_terminal(
                    ["en", *action], {"ok": True, "messageKey": "firewall.rule_added", "rulesLoaded": True})
                self.assertEqual(code, 0)
                if action == ["status-auth"]:
                    main.assert_called_once_with(action, binaries={"systemd_run": ""})
                else:
                    main.assert_called_once_with(action, binaries={"systemd_run": ""}, backend="none")
                with using_language("en"):
                    self.assertEqual(printed, [t("firewall.rule_added")])

    def test_bad_arguments_are_rejected_before_anything_runs(self):
        for action in (
            ["unknown"], ["status"], ["connections"], ["logs"], ["preview", "ufw", "", "set-enabled", "on"],
            ["status-auth", "extra"], ["set-enabled"], ["set-enabled", "off"], ["set-zone"],
            ["set-zone", "home", "extra"], ["save-permanent", "extra"], ["set-interface", "eth0"],
            ["set-interface", "eth0", "home", "extra"], ["set-policy", "incoming"],
            ["add-port", "80"], ["add-port", "80", "tcp", "home", "extra"],
            ["add-port", "80", "tcp", "home", "--permanent", "--permanent"], ["remove-port"],
            ["remove-port", "80/tcp", "home", "extra"], ["add-service"], ["remove-service", "ssh", "home", "extra"],
            ["remove-rule", "allow", "in"], ["set-zone", "--permanent"],
            # The window always sends the zone of the rule it removes.
            ["remove-port", "80/tcp"], ["remove-service", "ssh"], ["remove-port", "80/tcp", "--permanent"],
            ["remove-service", "ssh", "--runtime"],
            # An option is only accepted as the last argument of an action that has a scope.
            ["add-port", "80", "--permanent", "tcp"], ["add-service", "--runtime", "ssh"],
            ["remove-port", "80/tcp", "--permanent", "home"], ["set-interface", "eth0", "--permanent", "home"],
            ["set-zone", "home", "--permanent"], ["set-zone", "home", "--runtime"],
            ["set-enabled", "on", "--permanent"], ["save-permanent", "--permanent"],
            ["set-policy", "incoming", "deny", "--runtime"], ["remove-rule", "allow", "in", "22/tcp", "--permanent"],
        ):
            with self.subTest(action=action):
                code, printed, main = self.run_terminal(["en", *action])
                self.assertEqual(code, 2)
                main.assert_not_called()
                self.assertEqual(printed, ["The requested action is not valid."])

    def test_each_backend_accepts_only_what_the_window_sends_to_it(self):
        firewalld = (
            ["set-enabled", "on"], ["set-zone", "home"], ["set-interface", "eth0", "home", "--permanent"],
            ["add-port", "80", "tcp", "--permanent"], ["add-port", "80", "tcp", "home", "--runtime"],
            ["add-service", "ssh", "home", "--permanent"], ["remove-port", "80/tcp", "home", "--permanent"],
            ["remove-service", "ssh", "home", "--runtime"], ["save-permanent"],
            # The zone is left out when there is none, but the scope flag is always there.
            ["add-service", "ssh", "--runtime"],
        )
        # Without the final scope flag the window never sends these to firewalld.
        unscoped = (
            ["add-port", "80", "tcp"], ["add-port", "80", "tcp", "home"], ["add-service", "ssh"],
            ["add-service", "ssh", "home"], ["remove-port", "80/tcp", "home"], ["remove-service", "ssh", "home"],
            ["set-interface", "eth0", "home"],
        )
        ufw = (
            ["set-enabled", "on"], ["set-policy", "incoming", "deny"], ["add-port", "80", "tcp"],
            ["add-service", "ssh"], ["remove-rule", "allow", "in", "22/tcp"],
        )
        every = [list(action) for action in (*firewalld, *ufw, *unscoped)]
        for backend, accepted in (("firewalld", firewalld), ("ufw", ufw)):
            for action in every:
                with self.subTest(backend=backend, action=action):
                    code, printed, main = self.run_terminal(["en", *action], backend=backend)
                    if action in accepted:
                        self.assertEqual(code, 0)
                        # The backend that validated the change is handed on: it is not detected again.
                        main.assert_called_once_with(action, binaries={"systemd_run": ""}, backend=backend)
                        self.detect.assert_called_once()
                    else:
                        self.assertEqual(code, 2)
                        main.assert_not_called()
                        self.assertEqual(printed, ["The requested action is not valid."])

    def test_the_backend_is_not_asked_for_the_reading_and_none_leaves_the_message_to_the_backend(self):
        code, _printed, main = self.run_terminal(
            ["en", "status-auth"], {"ok": True, "messageKey": "", "rulesLoaded": True}, backend="ufw")
        self.assertEqual(code, 0)
        main.assert_called_once()
        self.detect.assert_not_called()
        code, _printed, main = self.run_terminal(["en", "add-port", "80", "tcp", "home", "--permanent"], backend="none")
        self.assertEqual(code, 0)
        main.assert_called_once()

    def test_the_detected_backend_reaches_the_change_and_never_the_reading(self):
        with patch.object(self.cli.os, "geteuid", return_value=1000), \
                patch.object(self.cli, "perform_action", return_value={"ok": True}) as perform, \
                patch.object(self.cli, "read_status", return_value={"ok": True}) as read:
            self.cli._main(["add-port", "80", "tcp"], binaries={}, backend="ufw")
            perform.assert_called_once_with("add-port", ["80", "tcp"], backend="ufw", binaries={})
            self.cli._main(["status-auth"], binaries={}, backend="ufw")
            read.assert_called_once_with(privileged=True, binaries={})

    def test_a_change_given_its_backend_does_not_detect_it_again(self):
        with patch.object(fw, "detect_backend", side_effect=AssertionError("detected twice")):
            result = fw.perform_action("add-port", ["80", "tcp"], binaries={}, backend="none")
        self.assertEqual(result["messageKey"], "firewall.backend_unsupported")

    def test_a_backend_that_was_not_detected_never_takes_the_ufw_path(self):
        with patch.object(fw, "run_argv", side_effect=AssertionError("ran a command")):
            result = fw.perform_action("add-port", ["80", "tcp"], binaries={}, backend="bogus")
        self.assertFalse(result["ok"])
        self.assertEqual(result["messageKey"], "firewall.action_invalid")

    def test_unknown_language_is_rejected(self):
        code, printed, main = self.run_terminal(["fr", "set-zone", "home"])
        self.assertEqual(code, 2)
        main.assert_not_called()
        # An unknown language prints the message in the default language, never a raw key.
        with using_language("fr"):
            expected = t("firewall.action_invalid")
        self.assertNotEqual(expected, "firewall.action_invalid")
        self.assertEqual(printed, [expected])

    def test_terminal_actions_match_the_argument_builders_of_the_window(self):
        qml = (ROOT / "shell/core/FirewallService.qml").read_text(encoding="utf-8")
        literals = re.findall(r'\["([a-z]+(?:-[a-z]+)+)"((?:, [^\]]*)?)\]', qml)
        remove = re.findall(r'\["remove-" \+ rule\.kind((?:, [^\]]*)?)\]', qml)
        self.assertEqual(len(remove), 1)
        self.assertIn('["service", "port"].includes(rule.kind)', qml)
        literals += [("remove-" + kind, remove[0]) for kind in ("service", "port")]
        self.assertEqual({name for name, _rest in literals}, set(self.cli.TERMINAL_ACTIONS))
        for name, rest in literals:
            with self.subTest(action=name):
                items = [item.strip() for item in rest.split(",") if item.strip()]
                fixed = [item for item in items if not item.startswith("...")]
                zone = sum(item.startswith("...zoneArgs") for item in items)
                fewest, most = self.cli.TERMINAL_ACTIONS[name]
                # The counts are exactly what the window sends, no looser.
                self.assertEqual((fewest, most), (len(fixed), len(fixed) + zone))
                # The scope flag is accepted exactly where the window ends the arguments with it.
                scoped = any(item.startswith("...scopeArgs") for item in items)
                self.assertEqual(name in self.cli.SCOPED_ACTIONS, scoped)
        self.assertEqual(
            {name for name, rest in literals if "...scopeArgs" in rest}, set(self.cli.SCOPED_ACTIONS),
        )

    def test_needs_a_language_an_action_a_terminal_and_a_normal_user(self):
        for arguments, options in (
            ([], {}), (["en"], {}), (["en", "save-permanent"], {"tty": False}),
            (["en", "save-permanent"], {"euid": 0}),
        ):
            with self.subTest(arguments=arguments, options=options):
                code, printed, main = self.run_terminal(arguments, **options)
                self.assertEqual((code, printed), (2, []))
                main.assert_not_called()

    def test_a_failed_change_shows_the_message_and_what_the_command_said(self):
        result = {"ok": False, "messageKey": "firewall.action_failed", "detail": "ERROR: Bad port"}
        code, printed, _main = self.run_terminal(["en", "add-port", "80", "tcp"], result)
        self.assertEqual(code, 1)
        self.assertEqual(printed, ["Could not complete the firewall operation.", "ERROR: Bad port"])

    def test_a_cause_inside_the_detail_is_translated_and_not_repeated(self):
        cases = (
            ("firewall.interface_partial", "firewall.auth_failed: Not authorized",
             ["firewall.interface_partial", "firewall.auth_failed"], ["Not authorized"]),
            ("firewall.polkit_agent_missing", "firewall.polkit_agent_missing: No session",
             ["firewall.polkit_agent_missing"], ["No session"]),
            ("firewall.auth_cancelled", "firewall.auth_cancelled", ["firewall.auth_cancelled"], []),
            ("firewall.rule_partial", "firewall.timeout", ["firewall.rule_partial", "firewall.timeout"], []),
        )
        for key, detail, keys, plain in cases:
            with self.subTest(detail=detail):
                code, printed, _main = self.run_terminal(
                    ["es", "set-interface", "eth0", "home", "--permanent"],
                    {"ok": False, "messageKey": key, "detail": detail})
                with using_language("es"):
                    expected = [t(item) for item in keys] + plain
                self.assertEqual((code, printed), (1, expected))

    def test_the_window_gets_the_cause_apart_and_no_fixed_english_text(self):
        dbus = next(iter(self.cli.ERROR_MESSAGES.values()))
        cases = (
            # (messageKey, detail the backend built, causeKey and detail the window must get)
            ("firewall.interface_partial", "firewall.auth_failed: Not authorized",
             "firewall.auth_failed", "Not authorized"),
            ("firewall.rule_partial", "firewall.timeout", "firewall.timeout", ""),
            ("firewall.auth_cancelled", "firewall.auth_cancelled", "", ""),
            ("firewall.runtime_denied", dbus, "", ""),
            ("firewall.runtime_uncertain", dbus + "; ERROR: Bad port", "", "ERROR: Bad port"),
            ("firewall.action_failed", "firewall.no_such_key: boom", "", "firewall.no_such_key: boom"),
            ("firewall.action_failed", "ERROR: Bad port", "", "ERROR: Bad port"),
        )
        for key, detail, cause, said in cases:
            with self.subTest(detail=detail):
                result = self.cli.window_result({"ok": False, "messageKey": key, "detail": detail})
                self.assertEqual((result["causeKey"], result["detail"]), (cause, said))
                self.assertEqual(result["messageKey"], key)
                # The terminal prints the same two parts.
                _code, printed, _main = self.run_terminal(
                    ["en", "set-zone", "home"], {"ok": False, "messageKey": key, "detail": detail})
                with using_language("en"):
                    self.assertEqual(printed[1:], ([t(cause)] if cause else []) + ([said] if said else []))

    def test_the_window_result_leaves_successes_and_results_without_detail_alone(self):
        for result in ({"ok": True, "messageKey": "firewall.rule_added", "detail": "x"},
                       {"ok": False, "messageKey": "firewall.action_failed"}):
            with self.subTest(result=result):
                self.assertEqual(self.cli.window_result(result), result)

    def test_a_detail_that_only_looks_like_a_key_is_what_the_command_said(self):
        for detail in ("firewall.no_such_key: boom", "firewall.: boom", "firewall.no such key: boom", "firewall.no_such_key"):
            with self.subTest(detail=detail):
                code, printed, _main = self.run_terminal(
                    ["en", "set-zone", "home"],
                    {"ok": False, "messageKey": "firewall.action_failed", "detail": detail})
                with using_language("en"):
                    self.assertEqual((code, printed), (1, [t("firewall.action_failed"), detail]))

    def test_rules_that_could_not_be_read_are_not_a_silent_success(self):
        for extra, key in (
            ({"backend": "ufw"}, "firewall.rules_unavailable"),
            ({"backend": "none"}, "firewall.backend_unsupported"),
        ):
            with self.subTest(extra=extra):
                code, printed, _main = self.run_terminal(
                    ["en", "status-auth"], {"ok": True, "messageKey": "", "rulesLoaded": False, **extra})
                with using_language("en"):
                    self.assertEqual((code, printed), (1, [t(key)]))

    def test_failed_commands_report_what_they_said_on_one_line(self):
        bins = {"ufw": "/usr/sbin/ufw", "pkexec": "/usr/bin/pkexec"}

        def runner(argv, *, timeout):
            if "/usr/bin/pkexec" in argv:
                return fw.CommandResult(1, "", "ERROR: first line\nsecond\tline\x1b\n")
            return fw.CommandResult(1, "", "ERROR: You need to be root")

        missing = Path("/nonexistent")
        for result in (
            fw.read_status(privileged=True, binaries=bins, runner=runner, no_new_privs=False,
                           ufw_conf_path=missing, ufw_default_path=missing),
            fw.perform_action("set-enabled", ["on"], binaries=bins, runner=runner, no_new_privs=False,
                              ufw_conf_path=missing, ufw_default_path=missing),
        ):
            self.assertFalse(result["ok"])
            self.assertEqual(result["detail"], "ERROR: first line second line")

    def test_command_output_loses_format_characters_and_colour_leftovers(self):
        said = "ERROR: \u202egnorw\u200b \x1b[31mred\x1b[0m \ufeffend"
        self.assertEqual(fw._failure_detail(fw.CommandResult(1, "", said)), "ERROR: gnorw red end")
        # Removing a format character between two spaces must not leave a double space.
        self.assertEqual(fw._failure_detail(fw.CommandResult(1, "", "a \u200b b \u202e c")), "a b c")
        # A window-title sequence (BEL or ST terminated, or cut off) leaves nothing behind.
        for title, expected in (("\x1b]0;title\x07x", "ERROR: x"), ("\x1b]2;title\x1b\\x", "ERROR: x"),
                                ("\x1b]0;title", "ERROR:"), ("\x1b]0;t\x1b=ok", "ERROR: ok"),
                                ("\x1b]0;t\x1bXok", "ERROR:"),
                                ("\x1b]0;t\x1b[31mok", "ERROR: ok"), ("\x1b]0;t\x1b", "ERROR:"),
                                ("\x9d0;title\x07x", "ERROR: x"), ("\x9d0;title\x9cx", "ERROR: x"),
                                ("\x90q\x9cx", "ERROR: x")):
            with self.subTest(title=title):
                self.assertEqual(fw._failure_detail(fw.CommandResult(1, "", "ERROR: " + title)), expected)
        # A string command aborted by another ESC (even one that starts no sequence), DEL, U+009C or a newline
        # never leaves its content visible, and the text after the abort survives.
        for title, expected in (("\x1b]0;secret\x1b\x1b\nok", "ERROR: ok"), ("\x1b]0;secret\x1b\x7fok", "ERROR: ok"),
                                ("\x1b]0;secret\x1b\x9cok", "ERROR: ok"), ("\x1b]0;secret\x1b\nok", "ERROR: ok"),
                                ("\x1b]0;secret\x1b\x1b]0;more\x07ok", "ERROR: ok"),
                                ("\x1b]0;a\x1b]0;title\x07ok", "ERROR: ok"),
                                ("\x1b]0;a\x1bPsecret\x1b\\ok", "ERROR: ok"),
                                ("\x1b]0;a\x1b_secret\x07ok", "ERROR: ok"),
                                ("\x1b]0;secret\n", "ERROR:"), ("\x1bPsecret\x1b\x1b", "ERROR:")):
            with self.subTest(title=title):
                self.assertEqual(fw._failure_detail(fw.CommandResult(1, "", "ERROR: " + title)), expected)
        # CAN, SUB and the other 8-bit controls abort a string command; the text that follows is not swallowed.
        for abort in ("\x18", "\x1a", "\x85", "\x80", "\x9a"):
            with self.subTest(abort=abort):
                self.assertEqual(fw.sanitize_activity_text("a\x1b]0;secret" + abort + "bc"), "abc")
                self.assertEqual(fw.sanitize_activity_text("a\x9d0;secret" + abort + "bc"), "abc")
        # An aborting 8-bit control that opens another sequence starts it: a CSI is removed, a string swallows.
        self.assertEqual(fw.sanitize_activity_text("a\x1b]0;secret\x9b31mbc"), "abc")
        self.assertEqual(fw.sanitize_activity_text("a\x1b]0;secret\x9d0;more\x07bc"), "abc")
        # Escapes are removed before whitespace is collapsed: "ESC, newline, text" is not "ESC space text".
        for spoken, expected in (("a\x1b\nb c", "a b c"), ("a\x1b \n b", "a b"), ("a\x1b\t\x1b\nbc", "a bc"),
                                 ("a\x1b]0;t\x1b\n b", "a b")):
            with self.subTest(said=spoken):
                self.assertEqual(fw._failure_detail(fw.CommandResult(1, "", spoken)), expected)
        # 8-bit CSI (U+009B) is a colour sequence too, not a visible "31m".
        self.assertEqual(fw.sanitize_activity_text("a\x9b31mred\x9b0m b"), "ared b")
        self.assertEqual(len(fw._failure_detail(fw.CommandResult(1, said * 20, ""))), 140)
        # A stderr with only whitespace must not hide the real error printed on stdout.
        self.assertEqual(
            fw._failure_detail(fw.CommandResult(1, "ERROR: real cause", "\n")), "ERROR: real cause")
        self.assertEqual(
            fw._failure_detail(fw.CommandResult(1, "ignored", "stderr cause\n")), "stderr cause")
        # A stderr with only escapes, controls or invisible characters says nothing either: stdout gives the cause.
        for empty in ("\x1b[0m", "\x1b[31m\x1b[0m\n", "\x1b]0;title\x07", "\x1b[31", "\x07\x08",
                      "\u200b\u202e", "\x9b31m"):
            with self.subTest(stderr=empty):
                self.assertEqual(
                    fw._failure_detail(fw.CommandResult(1, "ERROR: real cause", empty)), "ERROR: real cause")
                self.assertEqual(fw._failure_detail(fw.CommandResult(1, "", empty)), "")
        # A colour sequence that never gets its final byte leaves no digits visible.
        for cut, expected in (("a\x1b[31", "a"), ("a\x1b[", "a"), ("a\x1b[31\x1b[0mb", "ab"), ("a\x9b31", "a"),
                              ("a\x1b[1;3", "a"), ("a\x1b[31\x07b", "ab")):
            with self.subTest(cut=cut):
                self.assertEqual(fw.sanitize_activity_text(cut), expected)
                self.assertEqual(fw._failure_detail(fw.CommandResult(1, "", cut)), expected)

    def test_run_argv_marks_an_expired_timeout_and_only_that(self):
        # run_argv starts the child with Popen and returns at the deadline: a real child is the honest probe.
        result = fw.run_argv([sys.executable, "-I", "-c", "import time; time.sleep(20)"], timeout=0.2)
        self.assertTrue(result.timed_out)
        self.assertFalse(result.os_error)
        self.assertEqual(fw._failure_detail(result), "")
        self.assertEqual(fw._classify_privileged_failure(result), "firewall.timeout")
        # A command killed by a signal has the same return code but is not a timeout.
        hangup = ("import os, signal, sys; sys.stderr.write('Hangup'); sys.stderr.flush(); "
                  "os.kill(os.getpid(), signal.SIGHUP)")
        result = fw.run_argv([sys.executable, "-I", "-c", hangup], timeout=10)
        self.assertFalse(result.timed_out)
        self.assertTrue(result.interrupted)
        self.assertEqual(fw._failure_detail(result), "Hangup")

    def test_our_own_markers_and_dbus_texts_are_not_shown_as_command_output(self):
        self.assertEqual(fw._failure_detail(fw.CommandResult(-1, "", "timeout", timed_out=True)), "")
        # A process killed by SIGHUP also gives -1, but what it said is its own output.
        self.assertEqual(fw._failure_detail(fw.CommandResult(-1, "", "said")), "said")
        # A command that could not start has only Python's English OSError text, with a path.
        self.assertEqual(fw._failure_detail(fw.CommandResult(
            -2, "", "[Errno 2] No such file or directory: '/usr/bin/pkexec'", os_error=True)), "")
        dbus_text = str(fw.FirewalldDBusError("denied"))
        for detail, plain in (
            (dbus_text, []),
            ("command said no; " + dbus_text, ["command said no"]),
            ("firewall.auth_failed: " + dbus_text, []),
        ):
            with self.subTest(detail=detail):
                code, printed, _main = self.run_terminal(
                    ["en", "set-zone", "home"],
                    {"ok": False, "messageKey": "firewall.auth_failed", "detail": detail})
                with using_language("en"):
                    self.assertEqual((code, printed), (1, [t("firewall.auth_failed"), *plain]))


class FirewallActivityTests(unittest.TestCase):
    SOCKETS = (
        'tcp LISTEN 0 128 127.0.0.1:22 0.0.0.0:* users:(("<b>ssh</b>",pid=1,fd=3))\n'
        'tcp ESTAB 0 0 [::1]:443 [::1]:50000\n'
        'udp UNCONN 0 0 0.0.0.0:5353 0.0.0.0:*\n'
        'udp ESTAB 0 0 [fe80::1%eth0]:53 [fe80::2%eth0]:60000\n'
    )

    def test_parse_sockets_ipv4_ipv6_and_missing_process(self):
        rows = fw.parse_connections(self.SOCKETS)["connections"]
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["state"], "ESTAB")
        self.assertEqual(rows[0]["peer"], "[::1]:50000")
        self.assertEqual(rows[0]["process"], "")
        self.assertEqual(rows[2]["local"], "127.0.0.1:22")
        self.assertIn('<b>ssh</b>', rows[2]["process"])
        self.assertEqual(rows[3]["state"], "UNCONN")

    def test_scoped_wildcard_and_address_endpoints(self):
        for endpoint in ("*%eth0:53", "192.0.2.1%eth0:53", "[fe80::1%eth0]:53", "[::]%eth0:53"):
            with self.subTest(endpoint=endpoint):
                rows = fw.parse_connections(f"udp UNCONN 0 0 {endpoint} *:*")["connections"]
                self.assertEqual(rows[0]["local"], endpoint)

    def test_truncation_and_established_priority(self):
        listen = "tcp LISTEN 0 0 *:22 *:*\n"
        established = "tcp ESTAB 0 0 127.0.0.1:22 127.0.0.1:60000\n"
        self.assertFalse(fw.parse_connections(listen * 100)["connectionsTruncated"])
        result = fw.parse_connections(listen * 100 + established)
        self.assertTrue(result["connectionsTruncated"])
        self.assertEqual(len(result["connections"]), 100)
        self.assertEqual(result["connections"][0]["state"], "ESTAB")
        payload = fw.read_activity("connections", exists=lambda _path: True,
                                   runner=lambda *args, **kwargs: fw.CommandResult(0, listen * 101, ""))
        self.assertTrue(payload["connectionsTruncated"])

    def test_malformed_sockets_are_ignored_and_rows_bounded(self):
        garbage = (
            'garbage\n'
            'tcp ESTAB\n'
            'unix LISTEN 0 0 127.0.0.1:1 *:*\n'
            'tcp SYN-SENT 0 0 127.0.0.1:1 *:*\n'
            'tcp UNCONN 0 0 127.0.0.1:1 *:*\n'
            'tcp LISTEN nope 0 127.0.0.1:1 *:*\n'
            'tcp LISTEN 0 0 not-an-ip:1 *:*\n'
            'tcp LISTEN 0 0 127.0.0.1:99999 *:*\n'
            'tcp LISTEN 0 0 127.0.0.1:２２ *:*\n'
            'tcp LISTEN 0 0 127.0.0.1:22\x00 *:*\n'
        )
        self.assertEqual(fw.parse_connections(garbage)["connections"], [])
        self.assertEqual(len(fw.parse_connections(garbage + self.SOCKETS * 100)["connections"]), fw.ACTIVITY_LIMIT)
        self.assertEqual(fw.parse_connections(None)["connections"], [])
        self.assertEqual(fw.parse_connections("x" * (fw.ACTIVITY_OUTPUT_LIMIT + 1) + "\n" + self.SOCKETS)["connections"], [])

    def test_display_text_keeps_markup_removes_escapes_and_controls_and_limits_length(self):
        value = '\x1b[31m<b>name</b>\x00\x7f\u202e$(id); `whoami`'
        self.assertEqual(fw.sanitize_activity_text(value), '<b>name</b>$(id); `whoami`')
        self.assertEqual(fw.sanitize_activity_text("a\x1b]0;title\x07b\x1b]2;t\x1b\\c\x1b]0;cut"), "abc")
        # Charset selection (tput sgr0), string commands other than OSC and two-character escapes leave no residue.
        for raw, clean in (
            ("\x1b(B\x1b[mError: x", "Error: x"), ("\x1bPdata\x1b\\ok", "ok"), ("\x1b_app\x07ok", "ok"),
            ("\x1b^pm\x1b\\ok", "ok"), ("\x1bXsos\x1b\\ok", "ok"), ("a\x1b=b\x1b7c\x1bMd", "abcd"),
            ("a\x1b)0b\x1b#8c", "abc"), ("tail\x1b", "tail"), ("cut\x1bPunterminated", "cut"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(fw.sanitize_activity_text(raw), clean)
        # An unterminated string command cut by an ESC that opens another one: the second is swallowed too (not left
        # visible), while an ESC that starts a short sequence is still consumed with it and the text survives.
        for raw, clean in (
            ("\x1b]0;a\x1b]0;title\x07text", "text"), ("\x1b]0;a\x1bPsecret\x1b\\text", "text"),
            ("\x1b]0;a\x1bXsos\x1b\\text", "text"), ("\x1b]0;a\x1b^pm\x1b\\text", "text"),
            ("\x1b]0;a\x1b]0;b\x1b]0;c\x07text", "text"), ("\x1bPa\x1b]0;b\x07text", "text"),
            ("\x1b]0;a\x1b(Btext", "text"), ("\x1b]0;a\x1b=text", "text"), ("\x1b]0;a\x1b[31mtext", "text"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(fw.sanitize_activity_text(raw), clean)
        self.assertEqual(len(fw.sanitize_activity_text("x" * 5000)), 512)
        self.assertEqual(fw.sanitize_activity_text(None), "")
        rows = fw.parse_connections('tcp LISTEN 0 0 *:22 *:* ' + value + 'x' * 5000)["connections"]
        self.assertLessEqual(len(rows[0]["process"]), 512)

    def test_logs_keep_latest_lines_and_bound_untrusted_text(self):
        lines = ["entry " + str(index) for index in range(150)]
        rows = fw.parse_firewall_logs("\n".join(lines))
        self.assertEqual(rows, lines[-100:])
        self.assertEqual(fw.parse_firewall_logs('-- No entries --\n\x00\n<b>hello</b>\x1b[0m'), ["<b>hello</b>"])
        self.assertEqual(len(fw.parse_firewall_logs("x" * 5000)[0]), 1024)
        self.assertEqual(fw.parse_firewall_logs(None), [])

    def test_fixed_absolute_commands_and_timeouts(self):
        for kind, paths, arguments, output in (
            ("connections", ("/usr/bin/ss", "/usr/sbin/ss"), ["-H", "-tunap"], self.SOCKETS),
            ("logs", ("/usr/bin/journalctl",), ["-u", "firewalld", "-n", "100", "--no-pager", "-o", "short"], "entry"),
        ):
            self.assertEqual(paths, fw.SS_PATHS if kind == "connections" else fw.JOURNALCTL_PATHS)
            for present in paths:
                with self.subTest(kind=kind, present=present):
                    calls = []

                    def runner(argv, timeout, *, calls=calls, output=output):
                        calls.append((argv, timeout))
                        return fw.CommandResult(0, output, "")

                    result = fw.read_activity(kind, runner=runner,
                                              exists=lambda path, *, present=present: path == present)
                    self.assertEqual(calls, [([present, *arguments], 8)])
                    self.assertTrue(result[kind])
                    self.assertEqual(result[kind + "MessageKey"], "")

    def test_activity_never_searches_path(self):
        with tempfile.TemporaryDirectory() as directory:
            for name in ("ss", "journalctl"):
                fake = Path(directory) / name
                fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                fake.chmod(0o700)
            for kind in ("connections", "logs"):
                with self.subTest(kind=kind), patch.dict(os.environ, {"PATH": directory}), \
                        patch.object(shutil, "which", side_effect=AssertionError("PATH searched")), \
                        patch.object(fw, "run_argv") as runner:
                    # Nothing exists at the fixed paths, but the fakes in the PATH directory do exist:
                    # a lookup through PATH would find and run one, so it must not stand in for the fixed path.
                    result = fw.read_activity(kind, exists=lambda path: Path(path).parent == Path(directory))
                    self.assertEqual(result[kind], [])
                    self.assertEqual(result[kind + "MessageKey"], "firewall." + kind + "_missing")
                    runner.assert_not_called()

    def test_missing_executables_never_run(self):
        for kind in ("connections", "logs"):
            with self.subTest(kind=kind), patch.object(fw, "run_argv") as runner:
                result = fw.read_activity(kind, exists=lambda _path: False)
                self.assertEqual(result[kind], [])
                self.assertEqual(result[kind + "MessageKey"], "firewall." + kind + "_missing")
                runner.assert_not_called()

    def test_permission_failures_partial_journal_and_other_errors(self):
        cases = (
            (1, "", "Permission denied", "logs_denied", []),
            (1, "", "No journal files were opened due to insufficient permissions.", "logs_denied", []),
            (0, "entry", "Hint: You are currently not seeing messages from other users and the system.", "logs_denied", ["entry"]),
            (1, "stale entry", "broken journal", "logs_failed", []),
            (-1, "", "timeout", "timeout", [], True),
            (-1, "", "Hangup", "logs_failed", []),
            (-2, "", "missing", "logs_failed", []),
            (0, "-- No entries --", "", "", []),
            (0, "firewalld: Permission denied opening configuration", "", "", ["firewalld: Permission denied opening configuration"]),
        )
        for code, stdout, stderr, key, rows, *expired in cases:
            with self.subTest(code=code, stderr=stderr):
                result = fw.read_activity("logs", exists=lambda _path: True,
                                          runner=lambda argv, timeout, code=code, stdout=stdout, stderr=stderr,
                                          expired=expired: fw.CommandResult(
                                              code, stdout, stderr, timed_out=bool(expired)))
                self.assertEqual(result["logs"], rows)
                self.assertEqual(result["logsMessageKey"], "firewall." + key if key else "")
        result = fw.read_activity("connections", exists=lambda _path: True,
                                  runner=lambda argv, timeout: fw.CommandResult(1, "", "Access denied"))
        self.assertEqual(result["connectionsMessageKey"], "firewall.connections_denied")

    def test_cli_read_commands_do_not_dispatch_actions_or_status(self):
        cli = load_firewall_cli("firewall_activity_cli")
        with patch.object(cli.os, "geteuid", return_value=1000), patch.object(cli, "read_activity", return_value={"ok": True}) as read, patch.object(cli, "perform_action") as action, patch.object(cli, "read_status") as status:
            for kind in ("connections", "logs"):
                self.assertEqual(cli.main([kind]), {"ok": True})
                read.assert_called_with(kind)
                self.assertFalse(cli.main([kind, ";id"])["ok"])
            action.assert_not_called()
            status.assert_not_called()
        with patch.object(cli.os, "geteuid", return_value=0), patch.object(cli, "read_activity") as read:
            self.assertFalse(cli.main(["connections"])["ok"])
            self.assertFalse(cli.main(["logs"])["ok"])
            read.assert_not_called()

    def test_cli_activity_errors_replace_snapshot(self):
        cli = load_firewall_cli("firewall_activity_cli_errors")
        for kind in ("connections", "logs"):
            for error in (fw.FirewallError("firewall.read_failed"), RuntimeError("broken")):
                with self.subTest(kind=kind, error=type(error).__name__), patch.object(cli.os, "geteuid", return_value=1000), patch.object(cli, "read_activity", side_effect=error):
                    result = cli.main([kind])
                    self.assertFalse(result["ok"])
                    self.assertEqual(result[kind], [])
                    self.assertEqual(result[kind + "MessageKey"], result["messageKey"])
            with patch.object(cli.os, "geteuid", return_value=0):
                self.assertEqual(cli.main([kind])[kind], [])

    def test_activity_i18n_keys_exist(self):
        keys = ["activity_hint", "timeout", "connections_truncated"]
        keys += [kind + "_" + state for kind in ("connections", "logs")
                 for state in ("empty", "missing", "denied", "failed")]
        for language in ("es", "en"):
            data = json.loads((ROOT / "i18n" / (language + ".json")).read_text())
            for key in keys:
                self.assertIn("firewall." + key, data)


class FirewallValidationTests(unittest.TestCase):
    def test_valid_ports_and_ranges(self):
        self.assertEqual(fw.validate_port_input("22"), (22, None))
        self.assertEqual(fw.validate_port_input("1"), (1, None))
        self.assertEqual(fw.validate_port_input("65535"), (65535, None))
        self.assertEqual(fw.validate_port_input("8000-8010"), (8000, 8010))
        self.assertEqual(fw.validate_port_input("8000:8010"), (8000, 8010))
        self.assertEqual(fw.format_port_spec("firewalld", "8080", "tcp"), "8080/tcp")
        self.assertEqual(fw.format_port_spec("firewalld", "8000:8010", "udp"), "8000-8010/udp")
        self.assertEqual(fw.format_port_spec("ufw", "8000-8010", "tcp"), "8000:8010/tcp")
        self.assertEqual(fw.format_port_spec("ufw", "443", "TCP"), "443/tcp")

    def test_invalid_ports_and_injection_payloads_are_rejected(self):
        bad_ports = (
            "", " ", "0", "00", "080", "65536", "999999", "-1", "-80", "+80",
            "80-80", "90-80", "80-65536", "0-80", "80-", "-80", "80:80", "80:70",
            "80/tcp", "80;id", "80 && whoami", "80 | cat /etc/passwd", "$(id)",
            "`id`", "80\n443", "80\x00", " 80", "80 ", "--add-port=80",
            "\u0668\u0660",  # Arabic-Indic digits must not pass ASCII port regex.
            None, 80,
        )
        for bad in bad_ports:
            with self.subTest(port=bad), self.assertRaises(fw.FirewallError):
                fw.validate_port_input(bad)

    def test_protocol_service_zone_policy_and_rule_validation_rejects_injection(self):
        for bad_proto in ("", "icmp", "tcp;id", "tcp\n", " tcp", "tcp/udp", None):
            with self.subTest(proto=bad_proto), self.assertRaises(fw.FirewallError):
                fw.validate_protocol(bad_proto)

        for bad_service in ("", "ssh;id", "$(id)", "http\n", "--reload", "unknown-custom", "SSH", None):
            with self.subTest(service=bad_service), self.assertRaises(fw.FirewallError):
                fw.validate_common_service(bad_service)

        for bad_fwd_svc in ("", "-ssh", "ssh;id", "ssh$(id)", "ssh\n", "SSH", "a" * 65, None):
            with self.subTest(fwd_service=bad_fwd_svc), self.assertRaises(fw.FirewallError):
                fw.validate_firewalld_service(bad_fwd_svc)
        self.assertEqual(fw.validate_firewalld_service("dhcpv6-client"), "dhcpv6-client")

        for bad_zone in ("", "-public", "--reload", "public;id", "public\n", "../etc", "a..b", "pub lic", None):
            with self.subTest(zone=bad_zone), self.assertRaises(fw.FirewallError):
                fw.validate_zone(bad_zone)
        self.assertEqual(fw.validate_zone("FedoraWorkstation"), "FedoraWorkstation")
        self.assertEqual(fw.validate_zone("nm-shared"), "nm-shared")

        for direction, policy in (("routed", "deny"), ("incoming", "drop"), ("incoming;id", "deny"), ("incoming", "allow\n")):
            with self.subTest(direction=direction, policy=policy), self.assertRaises(fw.FirewallError):
                fw.validate_ufw_policy(direction, policy)

        # An incoming policy of "allow" would leave the computer without incoming filtering (#467).
        with self.assertRaises(fw.FirewallError) as refused:
            fw.validate_ufw_policy("incoming", "allow")
        self.assertEqual(str(refused.exception), "firewall.policy_open_refused")
        for direction, policy in (("incoming", "deny"), ("incoming", "reject"), ("outgoing", "allow"),
                                  ("outgoing", "deny"), ("outgoing", "reject")):
            self.assertEqual(fw.validate_ufw_policy(direction, policy), (direction, policy))

        # UFW port ranges require explicit protocol; injection targets must be rejected.
        for bad_target in ("8000:8010", "8000-8010/tcp", "22/tcp;id", "22/tcp\n", "0/tcp", "80,443/tcp", "OpenSSH"):
            with self.subTest(ufw_target=bad_target), self.assertRaises(fw.FirewallError):
                fw.validate_ufw_target(bad_target)
        for ok_target in ("22/tcp", "53", "8000:8010/udp"):
            self.assertEqual(fw.validate_ufw_target(ok_target), ok_target)


class FirewallArgvTests(unittest.TestCase):
    bins: ClassVar[dict[str, str]] = {
        "firewall_cmd": "/usr/bin/firewall-cmd",
        "ufw": "/usr/bin/ufw",
        "pkexec": "/usr/bin/pkexec",
        "systemctl": "/usr/bin/systemctl",
        "systemd_run": "/usr/bin/systemd-run",
        "foot": "/usr/bin/foot",
    }

    def test_firewalld_argv_construction(self):
        self.assertEqual(
            fw.argv_add_port("firewalld", "8000:8010", "udp", zone="public", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--zone=public", "--add-port=8000-8010/udp"],
        )
        self.assertEqual(
            fw.argv_remove_port("firewalld", "8080/tcp", zone="public", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--zone=public", "--remove-port=8080/tcp"],
        )
        self.assertEqual(
            fw.argv_add_service("firewalld", "https", zone="public", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--zone=public", "--add-service=https"],
        )
        self.assertEqual(
            fw.argv_remove_service("cockpit", zone="public", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--zone=public", "--remove-service=cockpit"],
        )
        self.assertEqual(
            fw.argv_firewalld_runtime_to_permanent(binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--runtime-to-permanent"],
        )

    def test_ufw_argv_construction(self):
        self.assertEqual(
            fw.argv_set_enabled("ufw", True, binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/ufw", "--force", "enable"],
        )
        self.assertEqual(
            fw.argv_set_policy("incoming", "deny", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/ufw", "default", "deny", "incoming"],
        )
        self.assertEqual(
            fw.argv_add_port("ufw", "8000-8010", "tcp", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/ufw", "allow", "8000:8010/tcp"],
        )
        self.assertEqual(
            fw.argv_add_service("ufw", "ssh", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/ufw", "allow", "22/tcp"],
        )
        self.assertEqual(
            fw.argv_add_service("ufw", "dns", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/ufw", "allow", "53"],
        )
        self.assertEqual(
            fw.argv_remove_ufw_rule("allow", "in", "22/tcp", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/ufw", "--force", "delete", "allow", "22/tcp"],
        )
        self.assertEqual(
            fw.argv_remove_ufw_rule("deny", "out", "25/tcp", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/ufw", "--force", "delete", "deny", "out", "25/tcp"],
        )
        self.assertEqual(
            fw.argv_privileged_status("ufw", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/ufw", "status", "verbose"],
        )

    def test_no_argv_can_switch_the_firewall_off(self):
        # The firewall is never switched off: no value but True builds an argv.
        for backend in ("ufw", "firewalld", "none"):
            for value in (False, None, 0, 1, "on", "off", ""):
                with self.subTest(backend=backend, value=value), self.assertRaises(fw.FirewallError):
                    fw.argv_set_enabled(backend, value, binaries=self.bins)
        # Activation is the only argv that exists, and it carries no stop verb.
        argv = fw.argv_set_enabled("ufw", True, binaries=self.bins)
        self.assertEqual(argv, ["/usr/bin/pkexec", "/usr/bin/ufw", "--force", "enable"])
        self.assertFalse({"disable", "stop"} & set(argv))
        with self.assertRaises(fw.FirewallError):
            fw.argv_set_enabled("firewalld", True, binaries=self.bins)
        for name in dir(fw):
            if name.startswith("argv_"):
                self.assertNotIn("disable", name)

    def test_set_enabled_off_is_rejected_by_both_backends(self):
        # Only one engine is installed in each case so the backend is unambiguous.
        engines = {
            "ufw": {**self.bins, "firewall_cmd": ""},
            "firewalld": {**self.bins, "ufw": ""},
        }
        for backend, bins in engines.items():
            for args in (["off"], ["on", "off"], ["disable"], ["stop"], []):
                with self.subTest(backend=backend, args=args):
                    calls = []

                    def runner(argv, timeout=None, *, calls=calls):
                        calls.append(list(argv))
                        return fw.CommandResult(1, "")

                    client = Mock()
                    with patch.object(fw, "read_status", return_value={"ok": True}):
                        result = fw.perform_action(
                            "set-enabled", args, binaries=bins, runner=runner,
                            no_new_privs=False, dbus_client=client,
                        )
                    self.assertFalse(result["ok"])
                    self.assertEqual(result["messageKey"], "firewall.action_invalid")
                    client.set_enabled.assert_not_called()
                    for argv in calls:
                        self.assertFalse({"disable", "stop"} & set(argv))
                        self.assertNotEqual(argv[:1], [bins["pkexec"]])

    def test_missing_pkexec_raises_clear_error(self):
        no_pkexec = {**self.bins, "pkexec": ""}
        with self.assertRaisesRegex(fw.FirewallError, "firewall.pkexec_missing"):
            fw.argv_set_enabled("ufw", True, binaries=no_pkexec)

    def test_no_new_privs_wraps_pkexec_with_systemd_run(self):
        cmd = ["/usr/bin/pkexec", "/usr/bin/ufw", "allow", "80/tcp"]
        no_systemd_run = {**self.bins, "systemd_run": ""}
        # Without systemd-run nothing else sets the language: ufw would answer in the one of the session, and
        # its status is read only in the C one (#409).
        # ufw (Python) reads LANGUAGE before LC_ALL, and pkexec keeps it: it is emptied too.
        for env in ({}, {"LC_ALL": "es_ES.UTF-8", "LANG": "es_ES.UTF-8"},
                    {"LANGUAGE": "es", "LC_ALL": "es_ES.UTF-8", "LANG": "es_ES.UTF-8"}):
            with self.subTest(env=env):
                self.assertEqual(fw.wrap_privileged_argv(cmd, no_systemd_run, env=env),
                                 ["/usr/bin/env", "LC_ALL=C", "LANG=C", "LANGUAGE=", *cmd])
        # The polkit action is still the one of pkexec: env goes before it, never after.
        self.assertEqual(fw.wrap_privileged_argv(cmd, no_systemd_run, env={}).index("/usr/bin/pkexec"), 4)
        for nnp in (None, False, True):
            with self.subTest(no_new_privs=nnp):
                wrapped = fw.wrap_privileged_argv(
                    cmd, self.bins,
                    env={"WAYLAND_DISPLAY": "wayland-1", "XDG_RUNTIME_DIR": "/run/user/1000"},
                    no_new_privs=nnp,
                )
                self.assertEqual(
                    wrapped[:6],
                    ["/usr/bin/systemd-run", "--user", "--pipe", "--quiet", "--collect", "--wait"],
                )
                self.assertIn("--expand-environment=no", wrapped)
                self.assertIn("--setenv=WAYLAND_DISPLAY=wayland-1", wrapped)
                self.assertIn("--setenv=LC_ALL=C", wrapped)
                self.assertIn("--setenv=LANG=C", wrapped)
                self.assertIn("--setenv=LANGUAGE=", wrapped)
                self.assertEqual(wrapped[wrapped.index("--") + 1:], cmd)
        # The language of the session never reaches the unit, LANGUAGE included, even when it is a session variable.
        wrapped = fw.wrap_privileged_argv(cmd, self.bins, env={"LANGUAGE": "es", "LC_ALL": "es_ES.UTF-8"})
        self.assertNotIn("--setenv=LANGUAGE=es", wrapped)
        self.assertIn("--setenv=LANGUAGE=", wrapped)

    def test_firewall_python_files_have_no_fstrings_and_no_shell_true(self):
        for rel in ("lib/swayshell/firewall.py", "shell/core/firewall_cli.py"):
            source = (ROOT / rel).read_text(encoding="utf-8")
            tree = ast.parse(source)
            for node in ast.walk(tree):
                self.assertNotIsInstance(node, ast.JoinedStr, f"f-string found in {rel}")
                if isinstance(node, ast.Call):
                    for kw in node.keywords:
                        if kw.arg == "shell":
                            self.assertFalse(
                                isinstance(kw.value, ast.Constant) and kw.value.value is True,
                                f"shell=True found in {rel}",
                            )


class CommonServicePortsTests(unittest.TestCase):
    """The ports the window shows are the ones the backend opens (#409)."""

    bins: ClassVar[dict[str, str]] = {
        "firewall_cmd": "/usr/bin/firewall-cmd", "ufw": "/usr/bin/ufw", "pkexec": "/usr/bin/pkexec",
    }
    SERVICES_DIR = Path("/usr/lib/firewalld/services")

    @staticmethod
    def shown(backend):
        return {item["id"]: item["port"] for item in fw.public_common_services(backend)}

    def test_firewalld_shows_every_port_of_the_service(self):
        shown = self.shown("firewalld")
        self.assertEqual(shown["samba"], "137/udp, 138/udp, 139/tcp, 445/tcp")
        self.assertEqual(shown["vnc-server"], "5900-5903/tcp")
        self.assertEqual(shown["syncthing"], "22000/tcp, 22000/udp, 21027/udp")
        self.assertEqual(shown["dns"], "53/tcp, 53/udp")
        # mDNS opens its port only towards the multicast addresses, and the window says so.
        self.assertEqual(shown["mdns"], "5353/udp → 224.0.0.251, ff02::fb")
        self.assertEqual(shown["ssh"], "22/tcp")

    def test_ufw_offers_only_the_services_one_rule_opens_exactly(self):
        shown = self.shown("ufw")
        for service in ("samba", "syncthing", "mdns"):
            with self.subTest(service=service):
                self.assertNotIn(service, shown)
                with self.assertRaisesRegex(fw.FirewallError, "firewall.service_invalid"):
                    fw.argv_add_service("ufw", service, binaries=self.bins)
                # firewalld still opens the whole service.
                self.assertEqual(fw.argv_add_service("firewalld", service, binaries=self.bins)[-1],
                                 "--add-service=" + service)
        self.assertEqual(shown["vnc-server"], "5900:5903/tcp")
        self.assertEqual(fw.argv_add_service("ufw", "vnc-server", binaries=self.bins)[-2:],
                         ["allow", "5900:5903/tcp"])

    def test_what_ufw_shows_is_what_its_rule_opens(self):
        for item in fw.public_common_services("ufw"):
            with self.subTest(service=item["id"]):
                rule = fw.argv_add_service("ufw", item["id"], binaries=self.bins)[-1]
                opened = {rule} if "/" in rule else {rule + "/tcp", rule + "/udp"}
                self.assertEqual(opened, set(item["port"].split(", ")))
                self.assertEqual(item["match"], [rule])

    def test_a_service_with_several_ports_or_a_destination_matches_no_plain_port_rule(self):
        by_id = {item["id"]: item for item in fw.public_common_services("firewalld")}
        for service in ("samba", "syncthing", "dns", "mdns"):
            with self.subTest(service=service):
                self.assertEqual(by_id[service]["match"], [])
        self.assertEqual(by_id["ssh"]["match"], ["22/tcp"])
        self.assertEqual(by_id["vnc-server"]["match"], ["5900-5903/tcp"])

    def test_the_ports_are_the_ones_of_the_firewalld_service_files(self):
        # Without firewalld there are no service files to compare with, so a machine that does not have it skips
        # the check. CI (GitHub Actions sets GITHUB_ACTIONS=true) installs firewalld in
        # .github/workflows/unit.yml: there a missing directory is a failure, never a reason to leave the ports
        # unchecked.
        if not self.SERVICES_DIR.is_dir() and os.environ.get("GITHUB_ACTIONS") != "true":
            self.skipTest("firewalld is not installed (" + str(self.SERVICES_DIR) + "); CI checks the ports")
        self.assertTrue(self.SERVICES_DIR.is_dir(), "firewalld is not installed: " + str(self.SERVICES_DIR))
        for entry in fw.COMMON_SERVICES:
            with self.subTest(service=entry["id"]):
                roots = self.service_roots(entry["firewalld"])
                ports = {port.get("port") + "/" + port.get("protocol") for root in roots for port in root.iter("port")}
                self.assertEqual(ports, set(entry["ports"]))
                self.assertEqual(self.destinations(roots), set(entry.get("destination", ())))

    def destinations(self, roots):
        """The <destination> of the service itself: firewalld applies one only to its own ports.

        An included service keeps its destination for its own ports, so one that declares it
        would make the window show the wrong addresses for the whole service: a failure.
        """
        for root in roots[1:]:
            self.assertEqual(list(root.iter("destination")), [],
                             "an included firewalld service declares a <destination>: it only "
                             "applies to its own ports, not to the including service")
        return {value for destination in roots[0].iter("destination")
                for value in (destination.get("ipv4"), destination.get("ipv6")) if value}

    def test_a_destination_is_read_only_from_the_service_itself(self):
        main = ('<service><destination ipv4="224.0.0.251"/><port protocol="udp" port="1"/>'
                '<include service="inc"/></service>')
        inc = '<service><port protocol="tcp" port="2"/>%s</service>'
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "main.xml").write_text(main)
            (folder / "inc.xml").write_text(inc % "")
            with patch.object(self, "SERVICES_DIR", folder):
                self.assertEqual(self.destinations(self.service_roots("main")), {"224.0.0.251"})
                (folder / "inc.xml").write_text(inc % '<destination ipv6="ff02::fb"/>')
                with self.assertRaisesRegex(AssertionError, "included firewalld service declares"):
                    self.destinations(self.service_roots("main"))

    def service_roots(self, name, seen=None):
        """The service file and, as firewalld applies them, those of its <include service="..."/> (no cycles)."""
        seen = set() if seen is None else seen
        if name in seen:
            return []
        seen.add(name)
        path = self.SERVICES_DIR / (name + ".xml")
        self.assertTrue(path.is_file(), "missing firewalld service file " + str(path))
        root = ET.parse(path).getroot()  # noqa: S314 - the package files of firewalld, never user-supplied XML
        roots = [root]
        for include in root.iter("include"):
            roots.extend(self.service_roots(include.get("service"), seen))
        return roots


class FirewalldZoneTargetTests(unittest.TestCase):
    """The target of each zone is the one firewalld reports, or the one of its file when the user can read it.

    On Fedora /etc/firewalld is 0750 root: a directory the user cannot read leaves the target unknown (the window
    warns); it never becomes the target of the package, which the administrator may have changed.
    """

    def targets(self, vendor, config, zones, known=None):
        return fw._firewalld_zone_targets(zones, vendor, config, known=known)

    @contextlib.contextmanager
    def denied(self, directory):
        """Everything under `directory` is refused to the user, also when the tests run as root."""
        real = os.stat
        prefix = str(directory) + os.sep

        def stat(path, *args, **kwargs):
            if str(path).startswith(prefix):
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *args, **kwargs)

        with patch.object(fw.os, "stat", side_effect=stat):
            yield

    def test_a_directory_the_user_cannot_read_leaves_the_target_unknown_not_the_one_of_the_package(self):
        with tempfile.TemporaryDirectory() as vendor, tempfile.TemporaryDirectory() as config:
            (Path(vendor) / "lab.xml").write_text('<zone target="default"/>', encoding="utf-8")
            (Path(vendor) / "public.xml").write_text('<zone/>', encoding="utf-8")
            (Path(config) / "lab.xml").write_text('<zone target="ACCEPT"/>', encoding="utf-8")
            with self.denied(config):
                result = self.targets(vendor, config, ["lab", "public"])
        self.assertEqual(result, {})

    @unittest.skipIf(os.geteuid() == 0, "root reads any directory: the mocked refusal above covers it")
    def test_a_directory_in_mode_000_leaves_the_target_unknown(self):
        with tempfile.TemporaryDirectory() as vendor, tempfile.TemporaryDirectory() as config:
            (Path(vendor) / "lab.xml").write_text('<zone target="default"/>', encoding="utf-8")
            (Path(config) / "lab.xml").write_text('<zone target="ACCEPT"/>', encoding="utf-8")
            os.chmod(config, 0)
            try:
                result = self.targets(vendor, config, ["lab"])
                self.assertEqual(result, {})
                os.chmod(config, 0o700)
                self.assertEqual(self.targets(vendor, config, ["lab"]), {"lab": "ACCEPT"})
            finally:
                os.chmod(config, 0o700)

    def test_a_zone_file_that_exists_but_cannot_be_used_does_not_fall_back_to_the_package(self):
        with tempfile.TemporaryDirectory() as vendor, tempfile.TemporaryDirectory() as config:
            (Path(vendor) / "broken.xml").write_text('<zone target="default"/>', encoding="utf-8")
            (Path(config) / "broken.xml").write_text("<zone", encoding="utf-8")
            (Path(vendor) / "dir.xml").write_text('<zone target="default"/>', encoding="utf-8")
            (Path(config) / "dir.xml").mkdir()
            (Path(vendor) / "gone.xml").write_text('<zone target="DROP"/>', encoding="utf-8")
            self.assertEqual(self.targets(vendor, config, ["broken", "dir", "gone"]), {"gone": "DROP"})

    def test_an_unreadable_package_file_leaves_the_target_unknown(self):
        with tempfile.TemporaryDirectory() as vendor, tempfile.TemporaryDirectory() as config:
            (Path(vendor) / "lab.xml").write_text('<zone target="ACCEPT"/>', encoding="utf-8")
            with self.denied(vendor):
                self.assertEqual(self.targets(vendor, config, ["lab"]), {})

    def test_the_target_firewalld_reports_wins_over_every_file_and_over_a_denied_directory(self):
        with tempfile.TemporaryDirectory() as vendor, tempfile.TemporaryDirectory() as config:
            (Path(vendor) / "lab.xml").write_text('<zone target="default"/>', encoding="utf-8")
            (Path(config) / "lab.xml").write_text('<zone target="DROP"/>', encoding="utf-8")
            (Path(config) / "other.xml").write_text('<zone target="ACCEPT"/>', encoding="utf-8")
            known = {"lab": "ACCEPT", "bad": "", "worse": 3}
            self.assertEqual(self.targets(vendor, config, ["lab", "other", "bad"], known),
                             {"lab": "ACCEPT", "other": "ACCEPT"})
            with self.denied(config):
                self.assertEqual(self.targets(vendor, config, ["lab", "other"], known), {"lab": "ACCEPT"})

    def test_the_target_comes_from_the_zone_file_and_the_administrator_wins(self):
        with tempfile.TemporaryDirectory() as vendor, tempfile.TemporaryDirectory() as config:
            (Path(vendor) / "public.xml").write_text('<zone><short>x</short></zone>', encoding="utf-8")
            (Path(vendor) / "drop.xml").write_text('<zone target="DROP"/>', encoding="utf-8")
            (Path(vendor) / "block.xml").write_text('<zone target="%%REJECT%%"/>', encoding="utf-8")
            (Path(vendor) / "lab.xml").write_text('<zone target="default"/>', encoding="utf-8")
            (Path(config) / "lab.xml").write_text('<zone target="ACCEPT"/>', encoding="utf-8")
            result = self.targets(vendor, config, ["public", "drop", "block", "lab", "ghost", "bad zone"])
        self.assertEqual(result, {"public": "default", "drop": "DROP", "block": "%%REJECT%%", "lab": "ACCEPT"})

    def test_a_file_that_cannot_be_read_leaves_the_target_unknown(self):
        with tempfile.TemporaryDirectory() as vendor, tempfile.TemporaryDirectory() as config:
            (Path(config) / "broken.xml").write_text("<zone", encoding="utf-8")
            (Path(vendor) / "real.xml").write_text('<zone target="ACCEPT"/>', encoding="utf-8")
            (Path(config) / "linked.xml").symlink_to(Path(vendor) / "real.xml")
            result = self.targets(vendor, config, ["broken", "linked"])
        self.assertEqual(result, {"linked": "ACCEPT"})

    def test_read_status_reports_the_targets_of_the_zones_it_lists(self):
        cmd = "/usr/bin/firewall-cmd"

        def runner(argv, timeout=15):
            samples = {
                (cmd, "--state"): "running\n",
                (cmd, "--get-default-zone"): "public\n",
                (cmd, "--get-zones"): "lab public\n",
                (cmd, "--list-all-zones"): FIREWALLD_ACTIVE_ZONES_SAMPLE,
            }
            if tuple(argv) in samples:
                return fw.CommandResult(0, samples[tuple(argv)])
            return fw.CommandResult(1, "", "unexpected")

        with tempfile.TemporaryDirectory() as vendor, tempfile.TemporaryDirectory() as config:
            (Path(vendor) / "public.xml").write_text("<zone/>", encoding="utf-8")
            (Path(config) / "lab.xml").write_text('<zone target="ACCEPT"/>', encoding="utf-8")
            status = fw.read_status(privileged=True, binaries={"firewall_cmd": cmd}, runner=runner,
                                    firewalld_vendor_dir=vendor, firewalld_config_dir=config)
        # The zones of the listing state their own target; the one that is not listed (lab) comes from its file.
        self.assertEqual(status["zoneTargets"], {"home": "default", "public": "default", "unused": "default",
                                                 "lab": "ACCEPT"})
        self.assertEqual(fw._base_payload("ufw", {})["zoneTargets"], {})

    def test_the_listing_of_firewalld_wins_and_a_denied_directory_leaves_the_other_zones_unknown(self):
        cmd = "/usr/bin/firewall-cmd"
        listing = FIREWALLD_ACTIVE_ZONES_SAMPLE.replace("home (active)\n  target: default",
                                                        "home (active)\n  target: ACCEPT")

        def runner(argv, timeout=15):
            samples = {
                (cmd, "--state"): "running\n",
                (cmd, "--get-default-zone"): "public\n",
                (cmd, "--get-zones"): "lab public home unused\n",
                (cmd, "--list-all-zones"): listing,
                (cmd, "--get-active-zones"): "home\n  interfaces: enp1s0\n",
            }
            if tuple(argv) in samples:
                return fw.CommandResult(0, samples[tuple(argv)])
            return fw.CommandResult(1, "", "unexpected")

        real_stat = os.stat

        with tempfile.TemporaryDirectory() as vendor, tempfile.TemporaryDirectory() as config:
            (Path(vendor) / "home.xml").write_text('<zone target="DROP"/>', encoding="utf-8")
            (Path(vendor) / "lab.xml").write_text('<zone target="default"/>', encoding="utf-8")
            (Path(config) / "lab.xml").write_text('<zone target="ACCEPT"/>', encoding="utf-8")

            def stat(path, *args, **kwargs):
                if str(path).startswith(config):  # /etc/firewalld is 0750 root on Fedora
                    raise PermissionError(13, "Permission denied", str(path))
                return real_stat(path, *args, **kwargs)

            with patch.object(fw.os, "stat", side_effect=stat):
                privileged = fw.read_status(privileged=True, binaries={"firewall_cmd": cmd}, runner=runner,
                                            firewalld_vendor_dir=vendor, firewalld_config_dir=config)
                unprivileged = fw.read_status(privileged=False, binaries={"firewall_cmd": cmd}, runner=runner,
                                              firewalld_vendor_dir=vendor, firewalld_config_dir=config)
        # lab is not in the listing and its file cannot be checked: unknown, never the "default" of the package.
        self.assertEqual(privileged["zoneTargets"], {"home": "ACCEPT", "public": "default", "unused": "default"})
        # Without the detail firewalld reports nothing, and nothing can be read: every zone is unknown.
        self.assertEqual(unprivileged["zoneTargets"], {})


class FirewalldDefaultZoneWriteTests(unittest.TestCase):
    """Without a zone the change goes to the default zone read when it is applied; a given zone wins (#409)."""

    bins: ClassVar[dict[str, str]] = {
        "firewall_cmd": "/usr/bin/firewall-cmd", "ufw": "", "pkexec": "/usr/bin/pkexec",
        "systemctl": "/usr/bin/systemctl", "systemd_run": "/usr/bin/systemd-run", "foot": "",
    }

    @staticmethod
    def read_back(**kwargs):
        """The read after the write: the service is there, in the zone that was asked for."""
        zone = kwargs["firewalld_zone"]
        return {"ok": True, "rulesLoaded": True, "ruleZones": [zone],
                "rules": [{"zone": zone, "kind": "service", "target": "ssh"}]}

    def apply(self, client, arguments=("ssh",), **extra):
        with patch.object(fw, "read_status", side_effect=self.read_back):
            return fw.perform_action("add-service", list(arguments), binaries=self.bins,
                                     runner=lambda argv, timeout=15: fw.CommandResult(1, "", "unexpected"),
                                     no_new_privs=False, dbus_client=client, backend="firewalld", **extra)

    def test_without_a_zone_the_default_one_is_written(self):
        client = runtime_client("home")
        self.assertTrue(self.apply(client)["ok"])
        client.add_service.assert_called_once_with("home", "ssh")

    def test_a_zone_given_explicitly_is_the_one_written(self):
        client = runtime_client("home")
        result = self.apply(client, ("ssh", "work"))
        self.assertTrue(result["ok"])
        client.add_service.assert_called_once_with("work", "ssh")


class FirewallOptionalZoneTests(unittest.TestCase):
    bins: ClassVar[dict[str, str]] = {
        "firewall_cmd": "/usr/bin/firewall-cmd",
        "ufw": "/usr/bin/ufw",
        "pkexec": "/usr/bin/pkexec",
        "systemctl": "/usr/bin/systemctl",
        "systemd_run": "/usr/bin/systemd-run",
        "foot": "/usr/bin/foot",
    }

    def test_firewalld_argv_omits_zone_flag_when_zone_is_empty(self):
        self.assertEqual(
            fw.argv_add_port("firewalld", "8080", "tcp", zone="", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--add-port=8080/tcp"],
        )
        self.assertEqual(
            fw.argv_remove_port("firewalld", "8080/tcp", zone="", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--remove-port=8080/tcp"],
        )
        self.assertEqual(
            fw.argv_add_service("firewalld", "ssh", zone="", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--add-service=ssh"],
        )
        self.assertEqual(
            fw.argv_remove_service("ssh", zone="", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--remove-service=ssh"],
        )
        # The default parameter must behave the same way.
        for argv in (
            fw.argv_add_port("firewalld", "8080", "tcp", binaries=self.bins),
            fw.argv_remove_port("firewalld", "8080/tcp", binaries=self.bins),
            fw.argv_add_service("firewalld", "ssh", binaries=self.bins),
            fw.argv_remove_service("ssh", binaries=self.bins),
        ):
            self.assertFalse(any(arg.startswith("--zone=") for arg in argv), argv)

    def test_invalid_zone_is_rejected_for_every_firewalld_action(self):
        checks = (
            lambda z: fw.argv_add_port("firewalld", "8080", "tcp", zone=z, binaries=self.bins),
            lambda z: fw.argv_remove_port("firewalld", "8080/tcp", zone=z, binaries=self.bins),
            lambda z: fw.argv_add_service("firewalld", "ssh", zone=z, binaries=self.bins),
            lambda z: fw.argv_remove_service("ssh", zone=z, binaries=self.bins),
        )
        for bad_zone in ("bad zone", "a;id", "--evil", "up/../down", "x" * 65, None, 7):
            for check in checks:
                with self.assertRaises(fw.FirewallError) as caught:
                    check(bad_zone)
                self.assertEqual(str(caught.exception), "firewall.zone_invalid")

    def test_valid_zone_keeps_the_zone_flag(self):
        self.assertEqual(
            fw.argv_add_port("firewalld", "8080", "tcp", zone="work", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--zone=work", "--add-port=8080/tcp"],
        )
        self.assertEqual(
            fw.argv_remove_port("firewalld", "8080/tcp", zone="work", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--zone=work", "--remove-port=8080/tcp"],
        )
        self.assertEqual(
            fw.argv_add_service("firewalld", "ssh", zone="work", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--zone=work", "--add-service=ssh"],
        )
        self.assertEqual(
            fw.argv_remove_service("ssh", zone="work", binaries=self.bins),
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--zone=work", "--remove-service=ssh"],
        )

    def _runner_with_calls(self, calls):
        list_all_zones = (
            "work (default, active)\n"
            "  target: default\n"
            "  services: ssh\n"
            "  ports: 8080/tcp\n"
            "\n"
            "public\n"
            "  target: default\n"
            "  services: ssh\n"
        )

        def runner(argv, timeout=15):
            argv = unwrapped(argv)  # without systemd-run the wrapper puts the C language before pkexec
            calls.append(argv)
            if argv == ["/usr/bin/firewall-cmd", "--state"]:
                return fw.CommandResult(0, "running\n")
            if argv == ["/usr/bin/firewall-cmd", "--get-default-zone"]:
                return fw.CommandResult(0, "work\n")
            if argv == ["/usr/bin/firewall-cmd", "--get-zones"]:
                return fw.CommandResult(0, "work public\n")
            if argv == ["/usr/bin/firewall-cmd", "--list-all-zones"]:
                return fw.CommandResult(0, list_all_zones)
            if argv[0] == "/usr/bin/pkexec":
                return fw.CommandResult(0, "success\n")
            return fw.CommandResult(1, "", "unexpected")

        return runner

    def test_perform_action_accepts_firewalld_actions_without_zone(self):
        bins = {
            "firewall_cmd": "/usr/bin/firewall-cmd", "ufw": "", "pkexec": "/usr/bin/pkexec",
            "systemctl": "/usr/bin/systemctl", "systemd_run": "", "foot": "/usr/bin/foot",
        }
        calls = []
        runner = self._runner_with_calls(calls)

        client = runtime_client()
        res = fw.perform_action(
            "add-service", ["ssh"], binaries=bins, runner=runner, no_new_privs=False,
            dbus_client=client,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["messageKey"], "firewall.rule_added")
        client.add_service.assert_called_once_with("public", "ssh")
        self.assertFalse(any(argv[0] == "/usr/bin/pkexec" for argv in calls))

    def test_every_firewalld_mutation_reads_back_actual_rules(self):
        bins = {
            "firewall_cmd": "/usr/bin/firewall-cmd", "ufw": "", "pkexec": "/usr/bin/pkexec",
            "systemctl": "/usr/bin/systemctl", "systemd_run": "", "foot": "",
        }
        actions = (
            ("add-port", ["443", "tcp", "work"]),
            ("remove-port", ["8080/tcp", "work"]),
            ("add-service", ["wireguard", "work"]),
            ("remove-service", ["ssh", "work"]),
            ("save-permanent", []),
        )
        for action, arguments in actions:
            with self.subTest(action=action):
                calls = []
                base_runner = self._runner_with_calls(calls)

                def runner(argv, timeout=15, *, base_runner=base_runner, action=action):
                    result = base_runner(argv, timeout)
                    if "--list-all-zones" in argv:
                        text = result.stdout
                        if action == "add-port":
                            text = text.replace("ports: 8080/tcp", "ports: 8080/tcp 443/tcp")
                        elif action == "remove-port":
                            text = text.replace("ports: 8080/tcp", "ports:")
                        elif action == "add-service":
                            text = text.replace("services: ssh", "services: ssh wireguard", 1)
                        elif action == "remove-service":
                            text = text.replace("services: ssh", "services:", 1)
                        return fw.CommandResult(0, text)
                    return result

                result = fw.perform_action(action, arguments, binaries=bins, runner=runner,
                                           no_new_privs=False,
                                           dbus_client=saving_client("work") if action == "save-permanent"
                                           else runtime_client("work"))
                self.assertTrue(result["ok"])
                if action == "save-permanent":
                    # Readback after save-permanent is unprivileged: no --list-all-zones
                    # (avoids a second Polkit prompt), so rules are not loaded.
                    mutation = next(i for i, argv in enumerate(calls) if argv[0] == bins["pkexec"])
                    read_calls = calls[mutation + 1:]
                    self.assertNotIn([bins["firewall_cmd"], "--list-all-zones"], read_calls)
                    self.assertFalse(result["rulesLoaded"])
                    self.assertFalse(any("--reload" in argv for argv in calls))
                    self.assertFalse(any(rule["target"] == "8080/tcp" for rule in result["rules"]))
                    continue
                self.assertFalse(any(argv[0] == bins["pkexec"] for argv in calls))
                read_calls = calls
                self.assertIn([bins["firewall_cmd"], "--list-all-zones"], read_calls)
                self.assertTrue(result["rulesLoaded"])
                self.assertFalse(any("--reload" in argv for argv in calls))
                self.assertEqual(any(rule["target"] == "8080/tcp" for rule in result["rules"]),
                                 action != "remove-port")

    def test_perform_action_still_rejects_invalid_zone(self):
        bins = {
            "firewall_cmd": "/usr/bin/firewall-cmd", "ufw": "", "pkexec": "/usr/bin/pkexec",
            "systemctl": "/usr/bin/systemctl", "systemd_run": "", "foot": "/usr/bin/foot",
        }
        calls = []
        runner = self._runner_with_calls(calls)

        res = fw.perform_action(
            "add-port", ["8080", "tcp", "bad zone"], binaries=bins, runner=runner, no_new_privs=False,
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["messageKey"], "firewall.zone_invalid")
        self.assertFalse(any(argv[0] == "/usr/bin/pkexec" for argv in calls))


class FirewallParsingTests(unittest.TestCase):
    def test_parse_firewalld_list_all_filters_malformed_tokens_and_extracts_rules(self):
        parsed = fw.parse_firewalld_list_all(FIREWALLD_LIST_ALL_SAMPLE)
        self.assertEqual(parsed["zone"], "FedoraWorkstation")
        self.assertEqual(parsed["target"], "default")
        self.assertEqual(parsed["interfaces"], ["wlp0s20f3", "enp1s0"])
        self.assertEqual(parsed["services"], ["cockpit", "dhcpv6-client", "mdns", "ssh", "--evil;id"])
        self.assertEqual(parsed["ports"], ["8080/tcp", "6000-6010/udp", "99999/tcp", "bad;port/tcp"])
        kinds = [(r["kind"], r["target"], r["removable"]) for r in parsed["rules"]]
        self.assertIn(("service", "ssh", True), kinds)
        self.assertIn(("port", "8080/tcp", True), kinds)
        self.assertIn(("port", "6000-6010/udp", True), kinds)
        self.assertIn(("rich", 'rule family="ipv4" source address="10.0.0.0/8" accept', False), kinds)
        # What the write validators refuse is still shown, and can never be removed.
        unrecognized = [(r["kind"], r["target"], r["removable"]) for r in parsed["rules"]
                        if r.get("unrecognized")]
        self.assertEqual(unrecognized, [("service", "--evil;id", False), ("port", "99999/tcp", False),
                                        ("port", "bad;port/tcp", False)])

    def test_services_outside_the_write_validator_are_read_but_never_written(self):
        parsed = fw.parse_firewalld_list_all(
            "public\n  services: RH-Satellite-6 custom.app ssh RH-Satellite-6\n  ports: 9-9/tcp\n")
        rules = {r["target"]: r for r in parsed["rules"]}
        self.assertEqual(sorted(rules), ["9-9/tcp", "RH-Satellite-6", "custom.app", "ssh"])
        for name in ("RH-Satellite-6", "custom.app", "9-9/tcp"):
            self.assertFalse(rules[name]["removable"], name)
            self.assertTrue(rules[name]["unrecognized"], name)
        self.assertTrue(rules["ssh"]["removable"])
        self.assertNotIn("unrecognized", rules["ssh"])
        for name in ("RH-Satellite-6", "custom.app"):
            with self.assertRaises(fw.FirewallError):
                fw.validate_firewalld_service(name)

    def test_long_unrecognized_entries_are_not_cut_into_each_other(self):
        names = ["a" * 200 + suffix for suffix in ("-one", "-two")]
        parsed = fw.parse_firewalld_list_all("public\n  services: " + " ".join(names) + "\n")
        self.assertEqual([(r["target"], r["removable"]) for r in parsed["rules"]],
                         [(name, False) for name in names])

    def test_unknown_firewall_cmd_lines_are_shown_and_never_removable(self):
        parsed = fw.parse_firewalld_list_all(
            "public (default, active)\n"
            "  target: default\n"
            "  new-setting: yes\n"
            "  masquerade: maybe\n"
            "  new-list: \n"
            "\tports: 1/tcp\n"
            "\tsecond item\n"
            "  empty-list: \n"
            "  forward-ports: \n"
            "\tsomething odd\n"
            "  a line without colon\n"
            "  rich rules: \n"
            "\tnot a rule\n"
            "Warning: something happened\n"
        )
        unknown = [rule for rule in parsed["rules"] if rule.get("unrecognized")]
        self.assertEqual([rule["target"] for rule in unknown], [
            "new-setting: yes", "masquerade: maybe", "new-list: ports: 1/tcp", "new-list: second item",
            "forward-ports: something odd", "a line without colon", "rich rules: not a rule",
            "Warning: something happened",
        ])
        for rule in unknown:
            self.assertEqual((rule["kind"], rule["removable"], rule["action"]), ("rule", False, ""))
        self.assertEqual(len({rule["id"] for rule in parsed["rules"]}), len(parsed["rules"]))
        self.assertEqual((parsed["zone"], parsed["ports"]), ("public", []))

    def test_an_unknown_line_inside_a_zone_listing_stays_with_its_zone(self):
        sections = fw._firewalld_zone_sections(
            "public (default, active)\n  target: default\nstray text here\n  services: ssh\n\n"
            "home\n  target: default\n", stray := [])
        self.assertEqual((sorted(sections), stray), (["home", "public"], ["stray text here"]))
        rules = fw._firewalld_zone_rules("public", sections["public"], "/nonexistent")
        self.assertIn(("service", "ssh"), {(r["kind"], r["target"]) for r in rules})

    def _sections(self, text, **options):
        stray = []
        return fw._firewalld_zone_sections(text, stray, **options), stray

    def test_an_unindented_word_inside_a_zone_never_becomes_a_zone(self):
        for line in ("Warning:", "warning", "Note (something)", "Note (active)", "a/b"):
            with self.subTest(line=line):
                sections, stray = self._sections(
                    "public (default, active)\n  target: default\n" + line
                    + "\n  services: ssh\n  ports: 80/tcp\n")
                self.assertEqual(list(sections), ["public"])
                self.assertEqual(stray, [line])
                rules = fw._firewalld_zone_rules("public", sections["public"], "/nonexistent")
                self.assertLessEqual({("service", "ssh"), ("port", "80/tcp")},
                                     {(r["kind"], r["target"]) for r in rules})

    def test_what_belongs_to_no_zone_is_kept_apart(self):
        sections, stray = self._sections(
            "  services: orphan\nWarning\npublic\n  target: default\n\n"
            "a/b (active)\n  target: default\n  services: ftp\n\n"
            "Note (something)\n  target: default\n  ports: 1/tcp\n\n"
            "work\n  target: default\n  services: ssh\nlonely\n")
        self.assertEqual(sorted(sections), ["public", "work"])
        self.assertEqual([line for line in sections["public"] if line], ["public", "  target: default"])
        self.assertEqual([line for line in sections["work"] if line],
                         ["work", "  target: default", "  services: ssh"])
        self.assertEqual(stray, [
            "services: orphan", "Warning",
            "a/b (active)", "a/b: target: default", "a/b: services: ftp",
            "Note (something)", "Note: target: default", "Note: ports: 1/tcp",
            "lonely",
        ])

    def test_active_zone_listings_accept_only_zone_headers_too(self):
        sections, stray = self._sections(
            "public (default)\n  interfaces: eth0\nwarning\nwork\n  sources: 10.0.0.0/8\n"
            "a/b\n  interfaces: eth1 eth2\n", first_keys=fw.FIREWALLD_BINDING_KEYS)
        self.assertEqual(sorted(sections), ["public", "work"])
        self.assertEqual(fw._cli_bindings(sections, stray), {"eth0": "public", "eth1": "", "eth2": ""})

    def test_a_default_zone_without_bindings_never_takes_those_of_the_next_one(self):
        default = "public (default)\n"
        other = "libvirt\n  interfaces: virbr0\n"
        for listing in (default + other, other + default):
            replies = {"--state": "running", "--get-default-zone": "public", "--get-zones": "libvirt public",
                       "--get-active-zones": listing}
            client = Mock()
            client.has_owner.side_effect = fw.FirewalldDBusError("unavailable")
            with self.subTest(listing=listing), tempfile.TemporaryDirectory() as directory, \
                    patch.object(fw, "SYS_CLASS_NET_DIR", Path(directory)):
                result = fw.read_status(
                    binaries={"firewall_cmd": "/usr/bin/firewall-cmd"}, dbus_client=client,
                    firewalld_vendor_dir="/nonexistent", firewalld_permanent=False,
                    runner=lambda argv, *, replies=replies, **_: fw.CommandResult(0, replies.get(argv[-1], "")))
                self.assertEqual(result["interfaces"],
                                 [{"name": "virbr0", "zone": "libvirt", "assigned": True}])
                self.assertEqual(result["ruleZones"], ["public", "libvirt"])

    def test_every_stray_firewalld_line_reaches_the_rules(self):
        listing = ("Warning:\nblock\n  target: default\n\n"
                   "public (default, active)\n  target: default\nwarning\n  services: ssh\n\n"
                   "a/b\n  target: default\n  services: ftp\n")
        replies = {"--state": "running", "--get-default-zone": "public", "--get-zones": "block public",
                   "--get-active-zones": "public (default)\n  interfaces: eth0\nwarning\n",
                   "--list-all-zones": listing}
        client = Mock()
        client.has_owner.side_effect = fw.FirewalldDBusError("unavailable")
        for privileged in (False, True):
            with self.subTest(privileged=privileged):
                result = fw.read_status(
                    privileged=privileged, binaries={"firewall_cmd": "/usr/bin/firewall-cmd"},
                    dbus_client=client, firewalld_vendor_dir="/nonexistent", firewalld_permanent=False,
                    runner=lambda argv, **_: fw.CommandResult(0, replies.get(argv[-1], "")))
                self.assertEqual(result["ruleZones"], ["public"])
                self.assertNotIn("warning", result["zones"])
                if not privileged:
                    continue
                unknown = [r for r in result["rules"] if r.get("unrecognized")]
                self.assertEqual([r["target"] for r in unknown],
                                 ["Warning:", "warning", "a/b", "a/b: target: default", "a/b: services: ftp"])
                self.assertEqual(len({r["id"] for r in result["rules"]}), len(result["rules"]))
                self.assertIn(("public", "ssh"), {(r.get("zone"), r["target"]) for r in result["rules"]})

    def test_ufw_status_and_default_lines_that_are_not_understood_are_shown(self):
        for line in ("Status: weird", "Estado: raro", "Default: odd", "Predeterminado: raro",
                     "Default: deny (incoming), odd (outgoing)", "Default: deny (incoming),"):
            with self.subTest(line=line):
                status = fw.parse_ufw_status("Status: active\n" + line + "\n")
                self.assertEqual([(r["target"], r["removable"], r.get("unrecognized"))
                                  for r in status["rules"]], [(line, False, True)])
        partial = fw.parse_ufw_status("Default: deny (incoming), odd (outgoing)\n")
        self.assertEqual(partial["incoming"], "deny")

    def test_an_unknown_ufw_state_does_not_report_the_firewall_as_inactive(self):
        with tempfile.TemporaryDirectory() as directory:
            conf = Path(directory) / "ufw.conf"
            conf.write_text("ENABLED=yes\n")
            for output, active in (("Status: weird\n", True), ("Status: inactive\n", False)):
                with self.subTest(output=output):
                    result = fw.read_status(
                        binaries={"ufw": "/usr/sbin/ufw"}, ufw_conf_path=conf,
                        ufw_default_path=Path(directory) / "missing",
                        runner=lambda argv, *, output=output, **_: fw.CommandResult(0, output))
                    self.assertEqual(result["active"], active)

    def test_an_unknown_dbus_setting_with_hidden_characters_is_the_same_as_the_permanent_one(self):
        for value in ("a\u200bb", "a\u202eb", "a\x1b]0;lost", "a\x1b[31mb"):
            with self.subTest(value=value):
                settings = {"target": "default", "masquerade": False, "forward": False,
                            "icmp_block_inversion": False, "services": ["ssh"], "new_key": value}
                payload = {"active": True, "rulesLoaded": True, "ruleZones": ["public"], "rules":
                           fw._firewalld_zone_rules("public", fw._dbus_zone_lines("public", settings), "/nonexistent")}
                # firewall-cmd prints a setting it does not know indented, inside the zone (an unindented line would
                # belong to no zone and could never be the same entry as one of the zone "public").
                permanent = "public\n  target: default\n  services: ssh\n  new-key: " + value + "\n"
                fw._read_permanent(payload, {"firewall_cmd": "/usr/bin/firewall-cmd"},
                                   lambda argv, permanent=permanent, **_: fw.CommandResult(0, permanent),
                                   "/nonexistent")
                unknown = [r for r in payload["rules"] if r.get("unrecognized")]
                self.assertEqual(len(unknown), 1)
                self.assertTrue(unknown[0]["permanent"])
                self.assertEqual([r for r in payload["permanentRules"] if not r["runtime"]], [])

    def test_entries_that_differ_past_the_cut_are_still_different(self):
        long = "a" * 3000
        runtime = f"public (default)\n  target: default\n  services: {long}b {long}c\n  new-key: {long}b\n"
        permanent = f"public\n  target: default\n  services: {long}b {long}d\n  new-key: {long}d\n"
        payload = {"active": True, "rulesLoaded": True, "ruleZones": ["public"], "rules":
                   fw._firewalld_zone_rules("public", runtime.splitlines(), "/nonexistent")}
        fw._read_permanent(payload, {"firewall_cmd": "/usr/bin/firewall-cmd"},
                           lambda argv, **_: fw.CommandResult(0, permanent), "/nonexistent")
        compared = [r for r in payload["rules"] if r["kind"] != "target"]
        self.assertEqual([(r["kind"], r["permanent"]) for r in compared],
                         [("service", True), ("service", False), ("rule", False)])
        saved = payload["permanentRules"]
        self.assertEqual([(r["kind"], r["runtime"]) for r in saved],
                         [("service", True), ("service", False), ("rule", False)])
        ids = [r["id"] for r in payload["rules"] + [r for r in saved if not r["runtime"]]]
        self.assertEqual(len(set(ids)), len(ids))
        self.assertEqual({len(r["target"]) for r in compared}, {2048})

    def compared_listings(self, runtime, permanent):
        """Unrecognized entries of both configurations after comparing two privileged listings."""
        stray = []
        rules = fw._firewalld_zone_rules(
            "public", fw._firewalld_zone_sections(runtime, stray)["public"], "/nonexistent")
        rules += [fw._unrecognized_entry(line, "unrecognized:" + str(index))
                  for index, line in enumerate(stray)]
        payload = {"active": True, "rulesLoaded": True, "ruleZones": ["public"], "rules": rules}
        fw._read_permanent(payload, {"firewall_cmd": "/usr/bin/firewall-cmd"},
                           lambda argv, **_: fw.CommandResult(0, permanent), "/nonexistent")
        return [[r for r in payload[key] if r.get("unrecognized")] for key in ("rules", "permanentRules")]

    def test_a_refused_zone_header_is_the_same_with_or_without_its_annotation(self):
        listing = "public\n  target: default\n\na/b{}\n  target: default\n  services: ftp\n"
        for annotation in (" (active)", " (default)", " (default, active)"):
            for runtime, permanent in ((annotation, ""), ("", annotation), (annotation, annotation)):
                with self.subTest(runtime=runtime, permanent=permanent):
                    current, saved = self.compared_listings(listing.format(runtime), listing.format(permanent))
                    self.assertEqual(current[0]["target"], "a/b" + runtime)
                    self.assertEqual([r["permanent"] for r in current], [True] * 3)
                    self.assertEqual([r["runtime"] for r in saved], [True] * 3)

    def test_a_refused_zone_compares_each_of_its_keys_on_its_own(self):
        public = "public\n  target: default\n\n"
        current, saved = self.compared_listings(
            public + "a/b\n  target: default\n  services: http ftp\n",
            public + "a/b\n  target: default\n  services: http\n  protocols: ftp\n")
        self.assertEqual([(r["target"], r["permanent"]) for r in current],
                         [("a/b", True), ("a/b: target: default", True), ("a/b: services: http ftp", False)])
        self.assertEqual([(r["target"], r["runtime"]) for r in saved],
                         [("a/b", True), ("a/b: target: default", True), ("a/b: services: http", True),
                          ("a/b: protocols: ftp", False)])

    def test_a_refused_zone_never_builds_a_rich_rule_from_the_words_of_others(self):
        listing = "public\n  target: default\n\na/b\n  target: default\n  rich rules: \n\t{}\n"
        current, saved = self.compared_listings(
            listing.format('rule port port="80" drop'),
            listing.format('rule port port="80" accept\n\trule port port="22" drop'))
        self.assertEqual([r["permanent"] for r in current if "rule port" in r["target"]], [False])
        self.assertEqual([r["runtime"] for r in saved if "rule port" in r["target"]], [False, False])

    def test_a_unicode_line_separator_never_starts_a_new_listing_line(self):
        sections = fw._firewalld_zone_sections(
            'public\n  target: default\n  rich rules: \n\trule log prefix="a\u2028  services: evil" accept\n')
        rules = fw._firewalld_zone_rules("public", sections["public"], "/nonexistent")
        self.assertEqual([r["kind"] for r in rules], ["target", "rich"])
        status = fw.parse_ufw_status(
            "Status: active\n--  ------  ----\n22/tcp  ALLOW IN  Anywhere # a\u202823/tcp  ALLOW IN  Anywhere\n")
        self.assertEqual([r["target"] for r in status["rules"]], ["22/tcp"])

    def test_zone_priorities_are_shown_only_when_they_are_not_the_default(self):
        parsed = fw.parse_firewalld_list_all("public\n  ingress-priority: -10\n  egress-priority: 5\n")
        self.assertEqual([(r["kind"], r["target"], r["removable"], r.get("unrecognized"))
                          for r in parsed["rules"]],
                         [("ingress-priority", "-10", False, None), ("egress-priority", "5", False, None)])
        parsed = fw.parse_firewalld_list_all("public\n  ingress-priority: 0\n  egress-priority: high\n")
        self.assertEqual([(r["target"], r.get("unrecognized")) for r in parsed["rules"]],
                         [("egress-priority: high", True)])

    def test_zone_descriptions_are_not_rules(self):
        parsed = fw.parse_firewalld_list_all(
            "public\n  summary: Public\n  description: For use in public areas.\n  version: 1\n  short: Public\n")
        self.assertEqual(parsed["rules"], [])

    def test_long_firewalld_values_are_shown_whole_or_marked_as_cut(self):
        for length, cut in ((500, False), (3000, True)):
            value = "a" * length
            text = ("public\n  target: " + value + "\n  interfaces: " + value + "\n  sources: " + value
                    + "\n  protocols: " + value + "\n  services: " + value + "\n  ports: " + value
                    + "\n  new-key: " + value + "\n  rich rules: \n\trule " + value + "\n")
            parsed = fw.parse_firewalld_list_all(text)
            shown = [parsed["target"], *parsed["interfaces"], *parsed["sources"]]
            self.assertEqual(len(parsed["rules"]), 7)
            for rule in parsed["rules"]:
                with self.subTest(length=length, kind=rule["kind"]):
                    self.assertEqual(rule.get("truncated", False), cut)
                    self.assertEqual(rule["target"].endswith("\u2026"), cut)
                    self.assertFalse(rule["removable"])
                    if cut:
                        self.assertEqual(len(rule["target"]), 2048)
                    else:
                        self.assertIn(value, rule["target"])
            self.assertEqual([len(item) for item in shown], [2048 if cut else length] * 3)

    def test_a_long_zone_target_stays_marked_in_the_zone_rules(self):
        rules = fw._firewalld_zone_rules("public", ["public", "  target: " + "a" * 3000], "/nonexistent")
        self.assertEqual([(r["kind"], r.get("truncated")) for r in rules], [("target", True)])

    def test_long_ufw_fields_are_shown_whole_or_marked_as_cut(self):
        for length, cut in ((500, False), (3000, True)):
            for line in ("a" * length + "  ALLOW IN  Anywhere", "22/tcp  ALLOW IN  " + "a" * length,
                         "22/tcp  ALLOW IN  Anywhere # " + "a" * length, "a" * length):
                with self.subTest(length=length, line=line[:30]):
                    rule, = fw.parse_ufw_status("Status: active\n--  ------  ----\n" + line + "\n")["rules"]
                    self.assertEqual(rule.get("truncated", False), cut)
                    fields = (rule["target"], rule["from"], rule.get("comment", ""))
                    longest = max(fields, key=len)
                    self.assertEqual(len(longest), 2048 if cut else length)
                    self.assertEqual(longest.endswith("\u2026"), cut)
                    if cut:
                        self.assertFalse(rule["removable"])

    def test_unrecognized_ufw_lines_are_shown_and_never_removable(self):
        status = fw.parse_ufw_status(UFW_VERBOSE_SAMPLE + (
            "22/tcp                     PERMIT IN   Anywhere\n"
            "(v6)                       ALLOW IN    Anywhere\n"
            "something\x1b[31m else\n"
        ))
        unknown = [r for r in status["rules"] if r.get("unrecognized")]
        self.assertEqual([r["target"] for r in unknown], [
            "22/tcp                     PERMIT IN   Anywhere",
            "(v6)                       ALLOW IN    Anywhere",
            "something else",
        ])
        self.assertEqual(len({r["id"] for r in status["rules"]}), len(status["rules"]))
        for rule in unknown:
            self.assertEqual((rule["kind"], rule["removable"], rule["action"]), ("rule", False, ""))

    def test_sanitize_text_drops_escape_sequences_with_their_payload(self):
        # Removing only the ESC byte would leave "[31m" or the title of an OSC string on screen.
        for raw, expected in (
                ("\x1b[31mred\x1b[0m", "red"), ("a\x9b31mb", "ab"), ("\x1b(Bok", "ok"),
                ("a\x1b]0;title\x07b", "ab"), ("a\x1b]2;t\x1b\\b", "ab"), ("a\x9d0;t\x9cb", "ab"),
                ("a\x1bPdata\x1b\\b", "ab"), ("a\x1b_app\x07b", "ab"), ("cut\x1b]0;unterminated", "cut"),
                ("a\x1b[31", "a"), ("tail\x1b", "tail")):
            with self.subTest(raw=raw):
                self.assertEqual(fw.sanitize_text(raw), expected)
                self.assertEqual(fw.sanitize_text(raw, None), expected)

    def test_sanitize_text_drops_bidirectional_zero_width_and_separator_characters(self):
        for char in ("\u202e", "\u202a", "\u202c", "\u2066", "\u2069", "\u200e", "\u200f", "\u061c", "\u200b",
                     "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad", "\u2028", "\u2029", "\U000e0041"):
            with self.subTest(char=hex(ord(char))):
                self.assertEqual(fw.sanitize_text("ab" + char + "cd"), "abcd")
        self.assertEqual(fw.sanitize_text("\u202e\u200b  22/tcp\ufeff \x1b[31m#\x1b[0m evil\u2028\n"), "22/tcp # evil")
        self.assertEqual(fw.sanitize_text("\u202e\u200b\x1b[0m"), "")

    def test_sanitize_text_keeps_visible_text_and_applies_its_limit(self):
        self.assertEqual(fw.sanitize_text("  Puerto \u00e1\u00f1 \u4e2d 22/tcp  "), "Puerto \u00e1\u00f1 \u4e2d 22/tcp")
        self.assertEqual(fw.sanitize_text("x" * 500), "x" * 120)
        self.assertEqual(fw.sanitize_text("\u200b" * 200 + "y" * 130), "y" * 120)
        self.assertEqual(fw.sanitize_text("x" * 5000, None), "x" * 5000)
        self.assertEqual(fw.sanitize_text(None), "")
        self.assertEqual(fw.sanitize_text(b"x"), "")

    def test_sanitize_text_does_not_lose_text_past_the_escape_scan_length(self):
        # With no limit the caller reports the cut, so nothing may be cut unseen before it.
        text = "\u200b" * 5000 + "tail"
        self.assertEqual(fw.sanitize_text(text, None), "tail")
        self.assertEqual(fw.sanitize_text("\x1b[31m" + "z" * 4200 + "\x1b[0m", None), "z" * 4200)

    def test_a_ufw_comment_and_unknown_line_are_shown_without_hidden_characters(self):
        status = fw.parse_ufw_status(UFW_VERBOSE_SAMPLE + (
            "22/tcp                     ALLOW IN    Anywhere                   # my\u202e \x1b[31mnote\x1b[0m\u200b\n"
            "some\u202e\u200b \x1b]0;title\x07thing\u2066 else\n"
        ))
        shown = [r["comment"] for r in status["rules"] if r.get("comment")]
        self.assertIn("my note", shown)
        self.assertTrue(all(not re.search(r"[\u202a-\u202e\u2066-\u2069\u200b-\u200f\ufeff\x1b\x07]", text)
                            for text in shown))
        unknown = [r["target"] for r in status["rules"] if r.get("unrecognized")]
        self.assertEqual(unknown, ["some thing else"])

    def test_a_ufw_comment_that_shows_empty_still_counts_as_a_comment(self):
        # A comment made only of invisible characters or an unterminated escape shows as "", but it exists: its
        # rule is not removable and it is not the same rule as the one without a comment.
        for comment in ("\u200b\u202e", "\x1b]0;text", "\ufeff", "\U000e0041"):
            with self.subTest(comment=comment):
                status = fw.parse_ufw_status(UFW_VERBOSE_SAMPLE + (
                    "22/tcp                     ALLOW IN    Anywhere                   # " + comment + "\n"))
                rules = [r for r in status["rules"] if r["target"] == "22/tcp" and r["from"] == "Anywhere"
                         and r["direction"] == "in" and r["families"] != "IPv6"]
                self.assertEqual(len(rules), 2)
                plain, hidden = rules
                # Deleting the one without a comment would reach the commented one too.
                self.assertEqual((plain["comment"], plain["removable"]), ("", False))
                self.assertEqual((hidden["comment"], hidden["removable"]), ("", False))
                self.assertNotEqual(plain["id"], hidden["id"])
                self.assertEqual(len({r["id"] for r in status["rules"]}), len(status["rules"]))
                self.assertFalse(re.search(r"[\u200b-\u200f\u202a-\u202e\ufeff\x1b\x07]", hidden["id"]))

    def test_ufw_comments_that_differ_only_in_hidden_characters_stay_two_rules(self):
        status = fw.parse_ufw_status(
            "Status: active\n\nTo                         Action      From\n"
            "--                         ------      ----\n"
            "22/tcp                     ALLOW IN    Anywhere                   # ab\n"
            "22/tcp                     ALLOW IN    Anywhere                   # a\u200bb\n"
            "22/tcp (v6)                ALLOW IN    Anywhere (v6)              # ab\n")
        rules = status["rules"]
        self.assertEqual([(r["comment"], r["families"], r["removable"]) for r in rules],
                         [("ab", "IPv4/IPv6", False), ("ab", "IPv4", False)])
        self.assertEqual(len({r["id"] for r in rules}), 2)

    def test_a_ufw_rule_is_not_removable_when_deleting_it_would_reach_a_protected_one(self):
        header = "Status: active\n\nTo                         Action      From\n--                         ------      ----\n"
        for commented, plain in (("22/tcp                     ALLOW IN    Anywhere                   # keep\n",
                                  "22/tcp (v6)                ALLOW IN    Anywhere (v6)\n"),
                                 ("22/tcp (v6)                ALLOW IN    Anywhere (v6)              # keep\n",
                                  "22/tcp                     ALLOW IN    Anywhere\n")):
            with self.subTest(commented=commented):
                status = fw.parse_ufw_status(header + commented + plain
                                             + "80/tcp                     ALLOW IN    Anywhere\n")
                self.assertEqual([(r["target"], r["removable"]) for r in status["rules"]],
                                 [("22/tcp", False), ("22/tcp", False), ("80/tcp", True)])

    def test_ufw_comments_that_differ_only_in_a_leading_control_stay_two_rules(self):
        for hidden in ("\x1fx", "\x85x", "\u200b", "\t\u200b", "\u2028x"):
            plain = "# x" if hidden.endswith("x") else ""
            with self.subTest(hidden=hidden):
                status = fw.parse_ufw_status(
                    "Status: active\n\nTo                         Action      From\n"
                    "--                         ------      ----\n"
                    "22/tcp                     ALLOW IN    Anywhere                   " + plain + "\n"
                    "22/tcp                     ALLOW IN    Anywhere                   # " + hidden + "\n")
                rules = status["rules"]
                self.assertEqual(len(rules), 2)
                self.assertEqual(len({r["id"] for r in rules}), 2)
                self.assertFalse(rules[1]["removable"])

    def test_a_literal_digest_comment_never_shares_the_id_of_a_hidden_one(self):
        digest = fw._id_part("\u200b")
        self.assertTrue(digest.startswith("~"))
        status = fw.parse_ufw_status(
            "Status: active\n\nTo                         Action      From\n"
            "--                         ------      ----\n"
            "22/tcp                     ALLOW IN    Anywhere                   # \u200b\n"
            "22/tcp                     ALLOW IN    Anywhere                   # " + digest + "\n")
        ids = [r["id"] for r in status["rules"]]
        self.assertEqual(len(ids), 2)
        self.assertEqual(len(set(ids)), 2)

    def test_ids_do_not_collide_when_target_and_source_join_with_a_colon(self):
        # "2001:db8::1" + "2" and "2001:db8::1:2" + "" would both read "2001:db8::1:2" once joined with ":".
        status = fw.parse_ufw_status(
            "Status: active\n\nTo                         Action      From\n"
            "--                         ------      ----\n"
            "2001:db8::1                ALLOW IN    2\n"
            "2001:db8::1:2              ALLOW IN    Anywhere\n")
        ids = [r["id"] for r in status["rules"]]
        self.assertEqual(len(ids), 2)
        self.assertEqual(len(set(ids)), 2)

    def test_a_port_range_target_is_digested_in_the_id_and_does_not_collide(self):
        # A range ("1000:2000/tcp") holds a ":" too, so it is digested like an IPv6 address. Before, the range
        # rule joined to "ufw:allow:in:1000:2000/tcp:Anywhere", the very id of the rule "1000" from "2000/tcp"
        # with the comment "Anywhere" (target ":" source ":" comment); now they are two distinct ids.
        status = fw.parse_ufw_status(
            "Status: active\n\nTo                         Action      From\n"
            "--                         ------      ----\n"
            "1000:2000/tcp              ALLOW IN    Anywhere\n"
            "1000                       ALLOW IN    2000/tcp                   # Anywhere\n"
            "22/tcp                     ALLOW IN    Anywhere\n")
        ids = {r["target"]: r["id"] for r in status["rules"]}
        self.assertEqual(len(status["rules"]), 3)
        self.assertEqual(len(set(ids.values())), 3)
        self.assertTrue(ids["1000:2000/tcp"].startswith("ufw:allow:in:~"))
        self.assertEqual(ids["22/tcp"], "ufw:allow:in:22/tcp:Anywhere")

    def test_ids_carry_no_invisible_characters_from_target_or_source(self):
        status = fw.parse_ufw_status(
            "Status: active\n\nTo                         Action      From\n"
            "--                         ------      ----\n"
            "22/tcp                     ALLOW IN    \u200b10.0.0.1\n"
            "22/tcp                     ALLOW IN    10.0.0.1\n"
            "\u202e22/tcp                 ALLOW IN    Anywhere\n")
        ids = [r["id"] for r in status["rules"]]
        self.assertEqual(len(set(ids)), len(ids))
        for rule_id in ids:
            self.assertEqual(rule_id, fw.sanitize_text(rule_id, None))

    def test_an_unterminated_escape_string_marks_the_field_as_cut(self):
        status = fw.parse_ufw_status(UFW_VERBOSE_SAMPLE + (
            "22/tcp                     ALLOW IN    Anywhere                   # seen \x1b]0;lost\n"))
        rule = next(r for r in status["rules"] if r.get("comment") == "seen")
        self.assertTrue(rule["truncated"])
        self.assertFalse(rule["removable"])
        for raw in ("a\x1b]0;x", "a\x1bPdata", "a\x1b_app", "a\x1bXs", "a\x1b^p", "a\x90d", "a\x9d0;t"):
            with self.subTest(raw=raw):
                self.assertEqual(fw._read_text(raw), ("a", True))
        for raw in ("a\x1b]0;x\x07b", "a\x1b]0;x\x1b\\b", "a\x1b[31", "a\x1b]0;x\x18b", "plain"):
            with self.subTest(raw=raw):
                self.assertFalse(fw._read_text(raw)[1])

    def test_private_use_unassigned_and_surrogate_characters_are_removed(self):
        for char in ("\ue000", "\U000f0000", "\U0010ffff", "\u0378", "\ud800", "\u2028", "\u2029"):
            with self.subTest(char=hex(ord(char))):
                self.assertEqual(fw.sanitize_text("ab" + char + "cd"), "abcd")
                self.assertEqual(fw.sanitize_activity_text("ab" + char + "cd"), "abcd")

    def test_a_firewalld_target_and_rich_rule_are_shown_without_hidden_characters(self):
        parsed = fw.parse_firewalld_list_all(
            "public (active)\n  target: default\n  services: ssh\n"
            "  rich rules: \n\trule family=\"ipv4\" source address=\"10.0.0.1\" "
            "log prefix=\"a\u202eb\u200b\x1b[31mc\" accept\n")
        rich = [r["target"] for r in parsed["rules"] if r["kind"] == "rich"]
        self.assertEqual(rich, ['rule family="ipv4" source address="10.0.0.1" log prefix="abc" accept'])

    def test_an_unknown_line_before_the_ufw_table_is_not_lost(self):
        status = fw.parse_ufw_status("Status: active\n22/tcp  ALLOW IN  Anywhere\n")
        self.assertEqual([(r["target"], r["removable"], r.get("unrecognized")) for r in status["rules"]],
                         [("22/tcp  ALLOW IN  Anywhere", False, True)])

    def test_known_ufw_output_has_nothing_unrecognized(self):
        for sample in (UFW_VERBOSE_SAMPLE, UFW_NUMBERED_SAMPLE, UFW_SPANISH_SAMPLE,
                       "Status: inactive\n", "Status: active\nLogging: off\nNew profiles: skip\n"):
            with self.subTest(sample=sample[:40]):
                rules = fw.parse_ufw_status(sample)["rules"]
                self.assertFalse([r for r in rules if r.get("unrecognized")])

    def test_parse_firewalld_zones(self):
        zones = fw.parse_firewalld_zones("FedoraWorkstation public --evil ../bad nm-shared public\n")
        self.assertEqual(zones, ["FedoraWorkstation", "public", "nm-shared"])

    def test_parse_ufw_status_verbose_deduplicates_v6_and_marks_safety(self):
        parsed = fw.parse_ufw_status(UFW_VERBOSE_SAMPLE)
        self.assertTrue(parsed["active"])
        self.assertEqual(parsed["incoming"], "deny")
        self.assertEqual(parsed["outgoing"], "allow")
        by_target = {(r["target"], r["from"]): r for r in parsed["rules"]}
        self.assertEqual(by_target[("22/tcp", "Anywhere")]["families"], "IPv4/IPv6")
        self.assertTrue(by_target[("22/tcp", "Anywhere")]["removable"])
        self.assertEqual(by_target[("8000:8010/udp", "Anywhere")]["families"], "IPv4/IPv6")
        self.assertTrue(by_target[("8000:8010/udp", "Anywhere")]["removable"])
        self.assertEqual(by_target[("53", "Anywhere")]["families"], "IPv4/IPv6")
        self.assertTrue(by_target[("53", "Anywhere")]["removable"])
        self.assertEqual(by_target[("9090/tcp", "Anywhere")]["families"], "IPv6")
        self.assertTrue(by_target[("9090/tcp", "Anywhere")]["removable"])
        # Custom source subnet and app profile stay visible but non-removable.
        self.assertFalse(by_target[("443/tcp", "192.168.1.0/24")]["removable"])
        self.assertFalse(by_target[("Apache Full", "Anywhere")]["removable"])
        # Outgoing deny rule is parsed with action & direction.
        out_rule = by_target[("25/tcp", "Anywhere")]
        self.assertEqual((out_rule["action"], out_rule["direction"], out_rule["removable"]), ("deny", "out", True))

    def test_parse_ufw_status_inactive_numbered_and_spanish(self):
        inactive = fw.parse_ufw_status("Status: inactive\n")
        self.assertFalse(inactive["active"])
        self.assertEqual(inactive["rules"], [])

        numbered = fw.parse_ufw_status(UFW_NUMBERED_SAMPLE)
        self.assertTrue(numbered["active"])
        self.assertEqual(len(numbered["rules"]), 2)
        self.assertEqual(numbered["rules"][0]["target"], "22/tcp")
        self.assertEqual(numbered["rules"][0]["families"], "IPv4/IPv6")
        self.assertFalse(numbered["rules"][1]["removable"])

        spanish = fw.parse_ufw_status(UFW_SPANISH_SAMPLE)
        self.assertTrue(spanish["active"])
        self.assertEqual(spanish["incoming"], "deny")
        self.assertEqual(spanish["outgoing"], "allow")
        self.assertEqual(len(spanish["rules"]), 1)

    def test_ufw_verbose_preserves_long_targets_comments_and_routed_rules(self):
        status = fw.parse_ufw_status(UFW_VERBOSE_SAMPLE + (
            "2001:db8:1:2:3:4:5:6789 8443/tcp ALLOW FWD   2001:db8::/64 on eth0 # example\n"
            "22/tcp                     ALLOW IN    Anywhere                   # maintenance\n"
        ))
        routed = next((rule for rule in status["rules"] if rule["direction"] == "fwd"), {})
        self.assertEqual(routed.get("target"), "2001:db8:1:2:3:4:5:6789 8443/tcp")
        self.assertEqual(routed.get("families"), "IPv6")
        self.assertEqual(routed.get("comment"), "example")
        self.assertTrue(any(rule.get("comment") == "maintenance" for rule in status["rules"]))

    def test_parse_ufw_config_files(self):
        conf = fw.parse_ufw_config_files(
            "# comment\nENABLED=yes\nLOGLEVEL=low\n",
            'DEFAULT_INPUT_POLICY="DROP"\nDEFAULT_OUTPUT_POLICY="ACCEPT"\n',
        )
        self.assertEqual(conf, {"active": True, "incoming": "deny", "outgoing": "allow"})
        conf_off = fw.parse_ufw_config_files("ENABLED=no\n", 'DEFAULT_INPUT_POLICY="REJECT"\n')
        self.assertEqual(conf_off, {"active": False, "incoming": "reject", "outgoing": ""})


# ufw's stock files, as its source ships them.
STOCK_UFW_CONF = """# /etc/ufw/ufw.conf
#

# Set to yes to start on boot. If setting this remotely, be sure to add a rule
# to allow your remote connection before starting ufw. Eg: 'ufw allow 22/tcp'
ENABLED=no

# Please use the 'ufw logging' command to set the loglevel. Eg: 'ufw logging
# medium'. See 'man ufw' for more details.
LOGLEVEL=low
"""
STOCK_UFW_DEFAULT = """# /etc/default/ufw
#

# Set to yes to apply rules to support IPv6 (no means only IPv6 on loopback
# accepted). You will need to 'disable' and then 'enable' the firewall for
# the changes to take affect.
IPV6=yes

DEFAULT_INPUT_POLICY="DROP"
DEFAULT_OUTPUT_POLICY="ACCEPT"
DEFAULT_FORWARD_POLICY="DROP"
DEFAULT_APPLICATION_POLICY="SKIP"

# By default, ufw only touches its own chains. Set this to 'yes' to have ufw
# manage the built-in chains too. Warning: setting this to 'yes' will break
# non-ufw managed firewall rules
MANAGE_BUILTINS=no

#
# IPT backend
#
# only enable if using iptables backend
IPT_SYSCTL=/etc/ufw/sysctl.conf

#IPT_MODULES="nf_conntrack_ftp nf_nat_ftp nf_conntrack_netbios_ns"
IPT_MODULES=""
IPT_MODULES_EXTRA="nf_conntrack_ftp nf_nat_ftp"
"""


class FirewallBootStateTests(unittest.TestCase):
    """Activating only starts the service: the status must say whether it starts at boot."""

    SYSTEMCTL = "/usr/bin/systemctl"

    def runner(self, answer, returncode=0, calls=None):
        def run(argv, timeout=15):
            if calls is not None:
                calls.append(argv)
            if argv[:2] == [self.SYSTEMCTL, "is-enabled"]:
                return fw.CommandResult(returncode, answer)
            return fw.CommandResult(1, "", "unexpected")
        return run

    def status(self, backend, answer, returncode=0, calls=None, ufw_conf="ENABLED=yes\n",
               ufw_default=STOCK_UFW_DEFAULT, pkexec=False):
        """read_status with private ufw files; None leaves that file unreadable."""
        binary = "firewall_cmd" if backend == "firewalld" else "ufw"
        binaries = {binary: "/usr/bin/x", "systemctl": self.SYSTEMCTL}
        if pkexec:
            binaries["pkexec"] = "/usr/bin/pkexec"
        with tempfile.TemporaryDirectory() as directory:
            conf = Path(directory) / "ufw.conf"
            default = Path(directory) / "ufw"
            for path, text in ((conf, ufw_conf), (default, ufw_default)):
                if text is not None:
                    path.write_bytes(text.encode("utf-8"))
            return fw.read_status(binaries=binaries, runner=self.runner(answer, returncode, calls),
                                  ufw_conf_path=conf, ufw_default_path=default)

    def test_an_enabled_ufw_unit_is_not_enough_without_enabled_yes(self):
        cases = (("ENABLED=yes\n", "enabled"), ("ENABLED=no\n", "conf_disabled"),
                 ("# ENABLED=yes\n", "conf_disabled"), ("", "conf_disabled"), (None, "unknown"),
                 ('ENABLED="yes"\n', "enabled"), ("ENABLED='YES'\n", "enabled"),
                 ("ENABLED=Yes\n", "conf_disabled"), ("ENABLED=yes\nENABLED=no\n", "conf_disabled"))
        for conf, expected in cases:
            with self.subTest(conf=conf):
                self.assertEqual(self.status("ufw", "enabled\n", ufw_conf=conf)["bootState"], expected)
        # The unit comes first: with it disabled, the advice is still to enable it.
        self.assertEqual(self.status("ufw", "disabled\n", 1, ufw_conf="ENABLED=no\n")["bootState"], "disabled")
        # ufw's file says nothing about firewalld.
        self.assertEqual(self.status("firewalld", "enabled\n", ufw_conf="ENABLED=no\n")["bootState"], "enabled")

    def shell_loads(self, conf, default):
        """Whether /bin/sh under "set -e", as ufw-init runs, ends up enabled with these files."""
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "conf").write_bytes(conf.encode("utf-8"))
            (Path(directory) / "default").write_bytes(default.encode("utf-8"))
            done = subprocess.run(
                ["/bin/sh", "-c", 'set -e; . ./default; . ./conf; printf %s "$ENABLED"'],
                capture_output=True, env={}, cwd=directory, timeout=10, check=False)
        return done.returncode == 0 and done.stdout in (b"yes", b"YES")

    def assert_ufw_state(self, conf, default, expected, active=None):
        """expected is True, False or None (not told); a told state must match the shell.

        active is the live state; it follows expected unless the boot state is untold, where
        it is ufw's own reading of the files (test_the_live_state_survives_an_untold_boot_state)."""
        result = self.status("ufw", "enabled\n", ufw_conf=conf, ufw_default=default)
        state = {True: "enabled", False: "conf_disabled", None: "unknown"}[expected]
        self.assertEqual((result["bootState"], result["bootConfOff"]), (state, expected is False))
        if expected is not None:
            self.assertIs(result["active"], expected)
        elif active is not None:
            self.assertIs(result["active"], active)
        if expected is not None:
            self.assertIs(self.shell_loads(conf, default), expected)

    def test_stock_ufw_files_are_understood(self):
        self.assert_ufw_state(STOCK_UFW_CONF, STOCK_UFW_DEFAULT, False)
        enabled = STOCK_UFW_CONF.replace("ENABLED=no", "ENABLED=yes")
        self.assert_ufw_state(enabled, STOCK_UFW_DEFAULT, True)
        parsed = fw.parse_ufw_config_files(enabled, STOCK_UFW_DEFAULT, include_routed=True)
        self.assertEqual((parsed["incoming"], parsed["outgoing"], parsed["routed"]), ("deny", "allow", "deny"))

    def test_a_line_that_would_abort_ufw_init_is_never_enabled(self):
        for line in ("ENABLED = no", "\r", "\f", "\v", "\u00a0", "UID=5", "EUID=5", "PPID=5",
                     "BASHOPTS=x", "SHELLOPTS=x", "BASH_VERSINFO=x", "PATH=/nonexistent", "IFS=a", "DATA_DIR=/x",
                     "false", "X=a b", "ENABLED=yes # x", "ENABLED=yes#x", "  ENABLED=yes",
                     "ENABLED=yes ", "export ENABLED=yes", 'X="a', "X=$Y", 'X="$(false)"', "X=a\\",
                     'ENABLED=ye"s"', "X=~", "\u00d1=1", "X=\u00f1"):
            with self.subTest(line=line):
                self.assert_ufw_state("ENABLED=yes\n" + line + "\n", STOCK_UFW_DEFAULT, None)
                self.assert_ufw_state("ENABLED=yes\n", STOCK_UFW_DEFAULT + line + "\n", None)

    def test_a_nul_or_cr_byte_leaves_the_state_unknown(self):
        for conf in ("ENABLED=yes\x00\n", "ENABLED=y\x00es\n", "# x\x00\nENABLED=yes\n",
                     "ENABLED=yes\r\n", "ENABLED=yes\r", "# c\r\n\r\nENABLED=yes\r\n"):
            with self.subTest(conf=conf):
                self.assert_ufw_state(conf, STOCK_UFW_DEFAULT, None)

    def test_the_live_state_survives_an_untold_boot_state(self):
        beyond = 'IPT_MODULES="a" # x\n'
        cases = (("ENABLED=yes\n", beyond, True),
                 ("ENABLED=yes\r\n", STOCK_UFW_DEFAULT, True), ("ENABLED=yes\nunset ENABLED\n", STOCK_UFW_DEFAULT, True),
                 ("LOGLEVEL=low\n", beyond + "ENABLED=yes\n", True), ("ENABLED=no\n", beyond, False),
                 ("ENABLED=yes\nENABLED=no;\n", STOCK_UFW_DEFAULT, False), ("ENABLED=$X\n", STOCK_UFW_DEFAULT, False),
                 (None, STOCK_UFW_DEFAULT, False))
        for conf, default, active in cases:
            with self.subTest(conf=conf, default=default):
                self.assert_ufw_state(conf, default, None, active=active)

    def test_default_ufw_is_sourced_before_ufw_conf(self):
        crlf = STOCK_UFW_DEFAULT.replace("\n", "\r\n")
        for default in (crlf, "\r\n"):
            with self.subTest(default=default):
                self.assert_ufw_state("ENABLED=yes\n", default, None)
        unreadable = self.status("ufw", "enabled\n", ufw_default=None)
        self.assertEqual((unreadable["bootState"], unreadable["bootConfOff"]), ("unknown", False))
        only_default = STOCK_UFW_DEFAULT + "ENABLED=yes\n"
        self.assert_ufw_state("LOGLEVEL=low\n", only_default, True)
        self.assert_ufw_state("ENABLED=no\n", only_default, False)
        self.assert_ufw_state("ENABLED=yes\n", STOCK_UFW_DEFAULT + "ENABLED=no\n", True)

    def test_an_empty_ufw_conf_loads_nothing_whatever_the_default_says(self):
        result = self.status("ufw", "enabled\n", ufw_conf="", ufw_default=STOCK_UFW_DEFAULT + "ENABLED=yes\n")
        # ufw itself reads the yes of the other file: it is on now, but a restart loads nothing.
        self.assertEqual((result["bootState"], result["active"]), ("conf_disabled", True))

    def test_an_empty_default_ufw_loads_nothing_whatever_ufw_conf_says(self):
        # ufw-init aborts on it: not told as unknown, but off at boot, and writing the line fixes nothing.
        for conf, active in (("ENABLED=yes\n", True), ("ENABLED=no\n", False)):
            with self.subTest(conf=conf):
                result = self.status("ufw", "enabled\n", ufw_conf=conf, ufw_default="")
                self.assertEqual((result["bootState"], result["bootConfOff"], result["bootConfFixable"],
                                  result["active"]), ("conf_disabled", True, False, active))

    def test_ufw_is_active_as_ufw_reads_it_whatever_ufw_init_loads(self):
        # The strict reading is the boot state only: ufw reads Yes, and skips a quoted 'no'.
        for conf, default in (("ENABLED=Yes\n", STOCK_UFW_DEFAULT),
                              ("ENABLED='no'\n", STOCK_UFW_DEFAULT + "ENABLED=Yes\n"),
                              ("LOGLEVEL=low\n", STOCK_UFW_DEFAULT + "ENABLED=Yes\n")):
            with self.subTest(conf=conf, default=default):
                result = self.status("ufw", "enabled\n", ufw_conf=conf, ufw_default=default)
                self.assertEqual((result["active"], result["bootState"], result["bootConfOff"]),
                                 (True, "conf_disabled", True))
                self.assertIs(fw.parse_ufw_config_files(conf, default)["active"], True)
        self.assertIs(fw.parse_ufw_config_files(None, STOCK_UFW_DEFAULT + "ENABLED=yes\n")["active"], False)

    def test_a_masked_firewalld_cannot_be_activated(self):
        masked = self.status("firewalld", "masked\n")
        self.assertEqual((masked["bootState"], masked["canSetEnabled"]), ("masked", False))
        for answer in ("enabled\n", "disabled\n"):
            self.assertTrue(self.status("firewalld", answer)["canSetEnabled"])

    def test_a_firewalld_masked_until_the_next_boot_cannot_be_activated_either(self):
        # systemd refuses to start a unit with a mask in /run too: offering to activate it fails.
        masked = self.status("firewalld", "masked-runtime\n")
        self.assertEqual((masked["bootState"], masked["canSetEnabled"]), ("masked_runtime", False))
        # ufw is turned on without its unit: the offer stays.
        # (ufw is turned on through pkexec, firewalld without it.)
        ufw = self.status("ufw", "masked-runtime\n", pkexec=True)
        self.assertEqual((ufw["bootState"], ufw["canSetEnabled"]), ("unknown", True))

    def test_ufw_enable_rewrites_the_line_only_when_ufw_reads_it_as_not_yes(self):
        # ufw reads /etc/default/ufw and then ufw.conf for lines NAME=value or NAME="value" (not
        # NAME='value'), the value in lower case; the shell does not: 'Yes' and 'no' differ for it.
        stock = STOCK_UFW_DEFAULT
        cases = (("ENABLED=no\n", stock, True), ("ENABLED='no'\n", stock, True), (STOCK_UFW_CONF, stock, True),
                 ("ENABLED=\n", stock, True), ("ENABLED=Yes\n", stock, False), ("ENABLED='Yes'\n", stock, True),
                 ("LOGLEVEL=low\n", stock, True), ("", stock, True), ("# ENABLED=yes\n", stock, True),
                 ("ENABLED=yes\n", stock, False), ("ENABLED=no;\n", stock, False), (None, stock, False),
                 # ufw does not read ENABLED='no' of ufw.conf, so it sees the yes of the other file.
                 ("ENABLED='no'\n", stock + "ENABLED=yes\n", False), ("ENABLED=no\n", stock + "ENABLED=yes\n", True),
                 ("ENABLED=\"no\"\n", stock + "ENABLED=yes\n", True))
        for conf, default, expected in cases:
            with self.subTest(conf=conf, default=default):
                self.assertIs(self.status("ufw", "enabled\n", ufw_conf=conf, ufw_default=default)["bootConfFixable"],
                              expected)
        self.assertIs(self.status("firewalld", "enabled\n", ufw_conf="ENABLED=no\n")["bootConfFixable"], False)

    def test_enabling_does_not_fix_a_conf_whose_last_line_has_no_line_break(self):
        # With no ENABLED= line ufw appends ENABLED=yes to the file as it is: after a last line
        # without a line break it is glued to that line, so the conf stays broken and the
        # confirmation must keep the warning.
        stock = STOCK_UFW_DEFAULT
        cases = (("LOGLEVEL=low", False), ("# comment", False), ("LOGLEVEL=low\n", True),
                 ("ENABLED=no", True), ("LOGLEVEL=low\nENABLED=no", True), ("ENABLED=no\nLOGLEVEL=low", True),
                 ("ENABLED=", True), ("ENABLED='Yes'", True), ("# ENABLED=no", False), (" ENABLED=no", None))
        for conf, expected in cases:
            with self.subTest(conf=conf):
                result = self.status("ufw", "enabled\n", ufw_conf=conf, ufw_default=stock)
                if expected is None:  # leading blank not understood: nothing is told
                    self.assertEqual((result["bootState"], result["bootConfFixable"]), ("unknown", False))
                else:
                    self.assertEqual((result["bootConfOff"], result["bootConfFixable"]), (True, expected))
                    self.assertIs(fw.ufw_enable_repairs_conf(conf), expected)

    def test_only_the_names_ufw_defines_are_read_from_its_files(self):
        # The shell treats many other names as special (EXECIGNORE and FUNCNEST make ufw-init
        # fail whatever the file says), so anything outside the closed list leaves the state untold.
        for name in ("EXECIGNORE", "FUNCNEST", "GLOBIGNORE", "BASH_ENV", "LD_PRELOAD", "UID", "PATH", "IFS",
                     "DATA_DIR", "HOME", "enabled", "Enabled", "FOO", "ENABLED2", "IPT_MODULES_OTHER"):
            with self.subTest(name=name):
                self.assert_ufw_state("ENABLED=yes\n", STOCK_UFW_DEFAULT + name + "=1\n", None)
                self.assert_ufw_state("ENABLED=yes\n" + name + "=1\n", STOCK_UFW_DEFAULT, None)
                self.assertIsNone(fw.ufw_files_enabled("ENABLED=yes\n", name + "=1\n" + STOCK_UFW_DEFAULT))
        for name in sorted(fw.UFW_FILE_NAMES):
            with self.subTest(name=name):
                self.assert_ufw_state("ENABLED=yes\n", STOCK_UFW_DEFAULT + name + "=x\n", True)
                self.assertIs(fw.ufw_files_enabled(name + "=x\nENABLED=yes\n", STOCK_UFW_DEFAULT), True)
        # Every name of the stock files is in the list.
        self.assertTrue({"ENABLED", "LOGLEVEL", "IPV6", "IPT_MODULES_EXTRA"} <= fw.UFW_FILE_NAMES)

    def test_ufw_strips_both_kinds_of_quote_around_the_value_it_reads(self):
        # ufw takes the value of a line NAME=value or NAME="value" and strips " and ' from its
        # ends: ENABLED=yes' and ENABLED="yes' are yes for ufw, though not for the strict reading.
        stock = STOCK_UFW_DEFAULT
        cases = (("ENABLED=yes'\n", stock, True), ("ENABLED=\"yes'\n", stock, True),
                 ("ENABLED=yes\"\n", stock, True), ("ENABLED=no'\n", stock, False),
                 ("ENABLED=\"no'\n", stock, False), ("ENABLED=Yes'\n", stock, True),
                 ("ENABLED=no\n", stock + "ENABLED=yes'\n", False), ("ENABLED=yes'\n", stock + "ENABLED=no\n", True),
                 ("ENABLED=yes'\nENABLED=no'\n", stock, False))
        for conf, default, active in cases:
            with self.subTest(conf=conf, default=default):
                self.assert_ufw_state(conf, default, None, active=active)
                self.assertIs(fw.ufw_enable_rewrites(conf, default), not active)
        self.assertEqual(self.select_backend("ENABLED=yes'\n", stock), "ufw")
        self.assertEqual(self.select_backend("ENABLED=\"yes'\n", stock), "ufw")
        self.assertEqual(self.select_backend("ENABLED=no'\n", stock), "firewalld")

    def test_ufw_ends_a_line_at_a_lone_cr_and_at_nothing_else_beyond_lf_and_crlf(self):
        # ufw opens the files as text with universal newlines: LF, CRLF and a lone CR end a line.
        # Form feed, vertical tab, NEL and the Unicode separators do not.
        stock = STOCK_UFW_DEFAULT
        cases = (("ENABLED=no\rENABLED=yes\n", stock, True), ("ENABLED=yes\rENABLED=no\n", stock, False),
                 ("ENABLED=no\r\nENABLED=yes\r\n", stock, True), ("ENABLED=yes\r\nENABLED=no\r\n", stock, False),
                 ("LOGLEVEL=low\n", stock + "ENABLED=no\rENABLED=yes\n", True),
                 ("ENABLED=no\n", stock + "ENABLED=yes\rLOGLEVEL=low\n", False),
                 ("ENABLED=yes\n", stock + "ENABLED=no\r", True), ("ENABLED=yes\n", "ENABLED=no\rENABLED=yes\r", True),
                 ("ENABLED=no\fENABLED=yes\n", stock, False), ("ENABLED=no\vENABLED=yes\n", stock, False),
                 ("ENABLED=no\x85ENABLED=yes\n", stock, False), ("ENABLED=no\u2028ENABLED=yes\n", stock, False),
                 ("ENABLED=no\x1cENABLED=yes\n", stock, False))
        for conf, default, active in cases:
            with self.subTest(conf=conf, default=default):
                self.assert_ufw_state(conf, default, None, active=active)
        self.assertEqual(self.select_backend("ENABLED=no\rENABLED=yes\n", stock), "ufw")
        self.assertEqual(self.select_backend("ENABLED=yes\rENABLED=no\n", stock), "firewalld")
        self.assertEqual(self.select_backend("ENABLED=no\fENABLED=yes\n", stock), "firewalld")

    def select_backend(self, conf_text, default_text):
        def run(argv, timeout=15):
            return fw.CommandResult(3, "inactive\n")

        with tempfile.TemporaryDirectory() as directory:
            conf = Path(directory) / "ufw.conf"
            default = Path(directory) / "ufw"
            conf.write_bytes(conf_text.encode("utf-8"))
            default.write_bytes(default_text.encode("utf-8"))
            return fw.detect_backend({"firewall_cmd": "/usr/bin/x", "ufw": "/usr/sbin/ufw",
                                      "systemctl": self.SYSTEMCTL}, runner=run,
                                     ufw_conf_path=conf, ufw_default_path=default)

    def test_an_enabled_ufw_selects_ufw_even_when_its_boot_state_is_untold(self):
        self.assertEqual(self.select_backend("ENABLED=yes\n", STOCK_UFW_DEFAULT), "ufw")
        self.assertEqual(self.select_backend("LOGLEVEL=low\n", "ENABLED=yes\n"), "ufw")
        self.assertEqual(self.select_backend("ENABLED=yes\r\n", STOCK_UFW_DEFAULT), "ufw")
        self.assertEqual(self.select_backend("ENABLED=yes\n", ""), "ufw")
        self.assertEqual(self.select_backend("ENABLED=yes\n", 'IPT_MODULES="a" # x\n'), "ufw")
        self.assertEqual(self.select_backend("ENABLED=no\n", 'IPT_MODULES="a" # x\n'), "firewalld")
        self.assertEqual(self.select_backend("ENABLED=yes\nENABLED=no;\n", STOCK_UFW_DEFAULT), "firewalld")

    def test_default_policies_are_not_reported_from_a_file_beyond_the_grammar(self):
        for default in ('DEFAULT_INPUT_POLICY="DROP"\r\nDEFAULT_OUTPUT_POLICY=ACCEPT\r\n',
                        'DEFAULT_INPUT_POLICY="DROP" # x\nDEFAULT_OUTPUT_POLICY=ACCEPT\n',
                        'DEFAULT_INPUT_POLICY="DROP"\nDEFAULT_OUTPUT_POLICY=ACCEPT\nunset X\n'):
            with self.subTest(default=default):
                parsed = fw.parse_ufw_config_files("ENABLED=yes\n", default)
                # Only the policies wait for a readable file; ufw.conf still says it is on.
                self.assertEqual((parsed["active"], parsed["incoming"], parsed["outgoing"]), (True, "", ""))

    def test_a_ufw_conf_beyond_plain_assignments_is_unknown(self):
        cases = ("ENABLED=yes;\n", "export ENABLED=yes\n", "ENABLED=yes\nunset ENABLED\n",
                 "ENABLED=yes\nENABLED=no;\n", 'X="\nENABLED=yes\n"\n', "if false; then\nENABLED=yes\nfi\n",
                 "X=yes\nENABLED=$X\n", "ENABLED=yes\\\n", "ENABLED=yes\nENABLED = no; ENABLED=no\n",
                 "ENABLED=yes\n. ./other\n", "ENABLED=yes ENABLED=no\n")
        for conf in cases:
            with self.subTest(conf=conf):
                result = self.status("ufw", "enabled\n", ufw_conf=conf)
                # Not told either way: neither "starts at boot" nor "lacks ENABLED=yes".
                self.assertEqual((result["bootState"], result["bootConfOff"]), ("unknown", False))
                # The rules cannot be told from the files; the live state is the one of the other test.
                self.assertEqual((result["needsAuth"], result["rulesLoaded"]), (True, False))

    def test_a_disabled_or_masked_ufw_unit_also_reports_the_missing_enabled_yes(self):
        for answer in ("disabled\n", "masked\n", "not-found\n", "enabled\n"):
            for conf, expected in (("ENABLED=no\n", True), ("", True), ("ENABLED=yes\n", False), (None, False)):
                with self.subTest(answer=answer, conf=conf):
                    self.assertIs(self.status("ufw", answer, ufw_conf=conf)["bootConfOff"], expected)
        self.assertIs(self.status("firewalld", "disabled\n", ufw_conf="ENABLED=no\n")["bootConfOff"], False)

    def test_an_empty_readable_ufw_conf_is_not_an_active_firewall(self):
        def run(argv, timeout=15):
            if argv[:2] == [self.SYSTEMCTL, "is-active"]:
                return fw.CommandResult(0, "active\n")
            return fw.CommandResult(1, "", "ERROR: You need to be root\n")

        with tempfile.TemporaryDirectory() as directory:
            conf = Path(directory) / "ufw.conf"
            conf.write_text("", encoding="utf-8")
            result = fw.read_status(binaries={"ufw": "/usr/sbin/ufw", "systemctl": self.SYSTEMCTL},
                                    runner=run, ufw_conf_path=conf, ufw_default_path=os.devnull)
        self.assertEqual((result["active"], result["rulesLoaded"], result["needsAuth"]), (False, True, False))

    def active_unit_status(self, ufw_conf, ufw_default=STOCK_UFW_DEFAULT):
        """read_status as a user without root: "ufw status" fails and ufw.service is active.

        The unit stays active (RemainAfterExit) with ENABLED=no, so it says nothing about it."""
        def run(argv, timeout=15):
            if argv[:2] == [self.SYSTEMCTL, "is-active"]:
                return fw.CommandResult(0, "active\n")
            if argv[:2] == [self.SYSTEMCTL, "is-enabled"]:
                return fw.CommandResult(0, "enabled\n")
            return fw.CommandResult(1, "", "ERROR: You need to be root\n")

        with tempfile.TemporaryDirectory() as directory:
            conf = Path(directory) / "ufw.conf"
            default = Path(directory) / "ufw"
            for path, text in ((conf, ufw_conf), (default, ufw_default)):
                if text is not None:
                    path.write_bytes(text.encode("utf-8"))
            return fw.read_status(binaries={"ufw": "/usr/sbin/ufw", "systemctl": self.SYSTEMCTL},
                                  runner=run, ufw_conf_path=conf, ufw_default_path=default)

    def test_an_active_unit_does_not_override_a_readable_ufw_conf(self):
        # ufw reads these as off; only the strict reading of the boot state does not tell.
        for conf, default in (("ENABLED=no \n", STOCK_UFW_DEFAULT), ("ENABLED=no # x\n", STOCK_UFW_DEFAULT),
                              ("ENABLED=no\r\n", STOCK_UFW_DEFAULT), ("ENABLED=no\n", "unset X\n"),
                              ("ENABLED=no\n", STOCK_UFW_DEFAULT + "ENABLED=no \n")):
            with self.subTest(conf=conf, default=default):
                result = self.active_unit_status(conf, default)
                self.assertEqual((result["active"], result["bootState"]), (False, "unknown"))
                self.assertTrue(result["needsAuth"])
        # An unreadable ufw.conf says nothing: the unit is then the only evidence.
        self.assertIs(self.active_unit_status(None)["active"], True)

    def test_the_conf_disabled_notice_names_both_files_and_no_impossible_cause(self):
        # An empty /etc/default/ufw also leaves no ENABLED=yes, and a CR never reads as "no":
        # it leaves the state untold, so no notice of this kind can blame CRLF.
        for language in ("en", "es"):
            text = json.loads((ROOT / "i18n" / (language + ".json")).read_text(encoding="utf-8"))[
                "firewall.boot_conf_disabled"]
            with self.subTest(language=language):
                for fragment in ("/etc/ufw/ufw.conf", "/etc/default/ufw", "sudoedit /etc/ufw/ufw.conf", "ENABLED=yes"):
                    self.assertIn(fragment, text)
                self.assertNotIn("CRLF", text)

    def test_status_reports_whether_the_engine_starts_at_boot(self):
        cases = (("enabled\n", 0, "enabled"), ("disabled\n", 1, "disabled"),
                 ("enabled-runtime\n", 0, "disabled"), ("linked\n", 1, "disabled"),
                 ("linked-runtime\n", 1, "disabled"), ("masked\n", 1, "masked"),
                 ("not-found\n", 4, "unknown"), ("static\n", 0, "unknown"), ("", 1, "unknown"))
        # A mask in /run keeps systemd from starting firewalld until the next boot. ufw is not
        # activated through its unit, and that boot lifts the mask: nothing is told of it.
        runtime = {"firewalld": "masked_runtime", "ufw": "unknown"}
        for backend in ("firewalld", "ufw"):
            for answer, code, expected in cases + (("masked-runtime\n", 1, runtime[backend]),):
                with self.subTest(backend=backend, answer=answer):
                    calls = []
                    self.assertEqual(self.status(backend, answer, code, calls)["bootState"], expected)
                    self.assertIn([self.SYSTEMCTL, "is-enabled", backend + ".service"], calls)

    def test_without_systemctl_the_boot_state_is_unknown(self):
        result = fw.read_status(binaries={"ufw": "/usr/bin/ufw"}, runner=self.runner("enabled"),
                                ufw_conf_path=os.devnull, ufw_default_path=os.devnull)
        self.assertEqual(result["bootState"], "unknown")

    def test_without_an_engine_nothing_is_queried(self):
        calls = []
        result = fw.read_status(binaries={"systemctl": self.SYSTEMCTL}, exists=lambda path: False,
                                runner=self.runner("enabled", calls=calls))
        self.assertEqual(result["bootState"], "")
        self.assertEqual(calls, [])

    def test_activation_reports_the_boot_state_without_enabling_the_unit(self):
        calls = []

        def runner(argv, timeout=15):
            calls.append(argv)
            if argv[:2] == [self.SYSTEMCTL, "is-enabled"]:
                return fw.CommandResult(1, "disabled\n")
            if argv[-1] == "--state":
                return fw.CommandResult(0, "running\n")
            return fw.CommandResult(1, "", "unexpected")

        result = fw.perform_action(
            "set-enabled", ["on"], runner=runner, dbus_client=Mock(),
            binaries={"firewall_cmd": "/usr/bin/firewall-cmd", "systemctl": self.SYSTEMCTL},
        )
        self.assertEqual((result["ok"], result["messageKey"], result["bootState"]),
                         (True, "firewall.enabled_saved", "disabled"))
        self.assertFalse([argv for argv in calls if "enable" in argv])

    def test_each_ufw_file_is_read_once_per_query(self):
        # One read of each: a change between two reads must not mix two versions of the files.
        def run(argv, timeout=15):
            if argv[:2] == [self.SYSTEMCTL, "is-enabled"]:
                return fw.CommandResult(0, "enabled\n")
            return fw.CommandResult(3, "inactive\n")

        for binaries in ({"firewall_cmd": "/usr/bin/x", "ufw": "/usr/sbin/ufw"}, {"ufw": "/usr/sbin/ufw"}):
            with self.subTest(binaries=sorted(binaries)), tempfile.TemporaryDirectory() as directory:
                conf = Path(directory) / "ufw.conf"
                default = Path(directory) / "ufw"
                conf.write_text("ENABLED=yes\n", encoding="utf-8")
                default.write_text(STOCK_UFW_DEFAULT, encoding="utf-8")
                reads = []
                real_read = fw._read_text_file

                def counting(path, *args, reads=reads, real_read=real_read, **kwargs):
                    reads.append(Path(path))
                    return real_read(path, *args, **kwargs)

                with patch.object(fw, "_read_text_file", counting):
                    result = fw.read_status(binaries={**binaries, "systemctl": self.SYSTEMCTL}, runner=run,
                                            ufw_conf_path=conf, ufw_default_path=default)
                self.assertEqual(result["backend"], "ufw")
                self.assertEqual(sorted(reads), sorted([conf, default]))

    def terminal_lines(self, answer):
        """What the terminal activation prints, in Spanish, for a backend answer.

        The backend is the one the answer names, detected once here as in the real run.
        """
        cli = load_firewall_cli()
        detected = answer.get("backend", "none")
        with patch.object(cli.sys.stdin, "isatty", return_value=True), \
                patch.object(cli.os, "geteuid", return_value=1000), \
                patch.object(cli, "detect_binaries", return_value={}), \
                patch.object(cli, "detect_backend", return_value=detected) as detect, \
                patch.object(cli, "main", return_value=answer) as run, \
                patch("builtins.print") as printed:
            # A failed change exits with 1, a successful one with 0.
            self.assertEqual(cli.terminal_main(["es", "set-enabled", "on"]), 0 if answer.get("ok") else 1)
        detect.assert_called_once()
        self.assertEqual(run.call_args.kwargs["backend"], detected)
        return [call.args[0] for call in printed.call_args_list]

    def test_terminal_refuses_what_the_detected_backend_does_not_take(self):
        # The check uses the detected backend: ufw has no zones, so a zone action is refused.
        cli = load_firewall_cli()
        for backend, action, code in (("ufw", ["set-zone", "public"], 2), ("firewalld", ["set-enabled", "on"], 0)):
            with self.subTest(backend=backend, action=action), \
                    patch.object(cli.sys.stdin, "isatty", return_value=True), \
                    patch.object(cli.os, "geteuid", return_value=1000), \
                    patch.object(cli, "detect_binaries", return_value={}), \
                    patch.object(cli, "detect_backend", return_value=backend) as detect, \
                    patch.object(cli, "main", return_value={"ok": True, "backend": backend}) as run, \
                    patch("builtins.print") as printed:
                self.assertEqual(cli.terminal_main(["es", *action]), code)
                detect.assert_called_once()
                self.assertEqual(run.called, code == 0)
                if code:
                    self.assertEqual(printed.call_args.args[0], "La acción solicitada no es válida.")

    def test_terminal_failed_activation_prints_the_errors_and_the_boot_warning(self):
        lines = self.terminal_lines({"ok": False, "messageKey": "firewall.change_uncertain", "backend": "ufw",
                                     "detail": "ufw: not enabled", "bootState": "disabled", "bootConfOff": True})
        self.assertEqual(len(lines), 4)
        self.assertIn("No se pudo confirmar el cambio", lines[0])
        self.assertEqual(lines[1], "ufw: not enabled")
        self.assertIn("sudo systemctl enable ufw", lines[2])
        self.assertIn("ENABLED=yes", lines[3])

    def test_terminal_activation_prints_both_ufw_problems(self):
        lines = self.terminal_lines({"ok": True, "messageKey": "firewall.enabled_saved", "backend": "ufw",
                                     "bootState": "disabled", "bootConfOff": True})
        self.assertEqual(len(lines), 3)
        self.assertIn("sudo systemctl enable ufw", lines[1])
        self.assertIn("ENABLED=yes", lines[2])
        self.assertIn("sudoedit /etc/ufw/ufw.conf", lines[2])

    def test_terminal_does_not_call_an_active_masked_firewalld_impossible_to_activate(self):
        lines = self.terminal_lines({"ok": True, "messageKey": "firewall.enabled_saved", "backend": "firewalld",
                                     "bootState": "masked", "active": True})
        self.assertEqual(len(lines), 2)
        self.assertIn("systemctl unmask firewalld", lines[1])
        self.assertNotIn("no se puede activar", lines[1])

    def test_terminal_says_a_runtime_masked_firewalld_cannot_be_activated(self):
        lines = self.terminal_lines({"ok": True, "messageKey": "firewall.enabled_saved", "backend": "firewalld",
                                     "bootState": "masked_runtime", "active": False})
        self.assertEqual(len(lines), 2)
        self.assertIn("no se puede activar", lines[1])
        self.assertIn("systemctl unmask --runtime firewalld", lines[1])
        self.assertNotIn("{unit}", lines[1])
        # Already running, nothing is left to activate: the boot cannot be told.
        running = self.terminal_lines({"ok": True, "messageKey": "firewall.enabled_saved", "backend": "firewalld",
                                       "bootState": "masked_runtime", "active": True})
        self.assertNotIn("no se puede activar", running[1])

    def test_the_masked_notices_say_it_will_not_start_and_only_firewalld_cannot_be_activated(self):
        for language in ("en", "es"):
            catalog = json.loads((ROOT / "i18n" / (language + ".json")).read_text(encoding="utf-8"))
            with self.subTest(language=language):
                for key in ("firewall.boot_masked", "firewall.boot_masked_firewalld"):
                    # A masked unit never starts: neither "may" nor "puede" is true of it.
                    self.assertNotRegex(catalog[key], r"\bmay\b|puede quedar")
                    self.assertIn("{unit}", catalog[key])
                self.assertRegex(catalog["firewall.boot_masked"], r"will not start|no se iniciará")
                self.assertRegex(catalog["firewall.boot_masked_firewalld"], r"cannot be activated|no se puede activar")
                self.assertNotRegex(catalog["firewall.boot_masked"], r"cannot be activated|no se puede activar")
                runtime = catalog["firewall.boot_masked_runtime_firewalld"]
                self.assertIn("unmask --runtime {unit}", runtime)
                self.assertRegex(runtime, r"cannot be activated now|no se puede activar ahora")

    def test_terminal_activation_prints_the_boot_warning(self):
        for state, unit in (("disabled", "firewalld"), ("masked", "ufw"), ("masked", "firewalld"),
                            ("conf_disabled", "ufw"), ("unknown", "firewalld"), ("enabled", "firewalld")):
            with self.subTest(state=state, unit=unit):
                answer = {"ok": True, "messageKey": "firewall.enabled_saved",
                          "bootState": state, "backend": unit}
                lines = self.terminal_lines(answer)
                if state == "enabled":
                    self.assertEqual(len(lines), 1)
                    continue
                self.assertEqual(len(lines), 2)
                self.assertIn("reiniciar", lines[1])
                self.assertNotIn("{unit}", lines[1])
                if state in {"disabled", "masked"}:
                    self.assertIn("systemctl enable " + unit, lines[1])
                if state == "conf_disabled":
                    # ufw may believe it is enabled and leave the file alone: ask for an edit.
                    self.assertIn("sudoedit /etc/ufw/ufw.conf", lines[1])
                    self.assertNotIn("ufw enable", lines[1])
                    self.assertIn("ENABLED=yes", lines[1])
                    self.assertNotIn("systemctl", lines[1])
                # A masked firewalld cannot be started; ufw --force enable does not go through its unit.
                self.assertEqual("no se puede activar" in lines[1], (state, unit) == ("masked", "firewalld"))


class FirewallWorkflowTests(unittest.TestCase):
    def test_authorized_firewalld_lists_active_and_default_zone_rules(self):
        cmd = "/usr/bin/firewall-cmd"
        calls = []

        def runner(argv, timeout=15):
            calls.append(argv)
            samples = {
                (cmd, "--state"): "running\n",
                (cmd, "--get-default-zone"): "public\n",
                (cmd, "--get-zones"): "home public unused\n",
                (cmd, "--list-all-zones"): FIREWALLD_ACTIVE_ZONES_SAMPLE,
            }
            if tuple(argv) in samples:
                return fw.CommandResult(0, samples[tuple(argv)])
            return fw.CommandResult(1, "", "unexpected")

        with tempfile.TemporaryDirectory() as directory:
            for zone, services in (("public", ("ssh", "dhcpv6-client", "mdns")), ("home", ("ssh",))):
                content = "".join('<service name="' + name + '"/>' for name in services)
                (Path(directory) / (zone + ".xml")).write_text("<zone>" + content + "</zone>", encoding="utf-8")
            status = fw.read_status(
                privileged=True, binaries={"firewall_cmd": cmd}, runner=runner, firewalld_vendor_dir=directory,
            )
        self.assertTrue(status["rulesLoaded"])
        self.assertEqual(status["zone"], "public")
        self.assertEqual(status["ruleZones"], ["public", "home"])
        by_target = {(rule["zone"], rule["target"]): rule for rule in status["rules"]}
        for service in ("ssh", "dhcpv6-client", "mdns"):
            self.assertTrue(by_target[("public", service)]["system"])
            self.assertFalse(by_target[("public", service)]["removable"])
        self.assertTrue(by_target[("home", "https")]["removable"])
        self.assertIn(("home", "4321/sctp"), by_target)
        self.assertIn(("home", "enp1s0"), by_target)
        self.assertIn(("home", "10.10.0.0/16"), by_target)
        self.assertNotIn(("unused", "ftp"), by_target)
        self.assertTrue(all(argv[0] == cmd for argv in calls))

    def test_firewalld_authorization_failure_does_not_look_inactive(self):
        cmd = "/usr/bin/firewall-cmd"
        systemctl = "/usr/bin/systemctl"

        def runner(argv, timeout=15):
            if argv == [systemctl, "is-active", "firewalld.service"]:
                return fw.CommandResult(0, "active\n")
            return fw.CommandResult(1, "", "org.freedesktop.DBus.Error.AccessDenied")

        status = fw.read_status(
            binaries={"firewall_cmd": cmd, "systemctl": systemctl, "pkexec": "/usr/bin/pkexec"},
            runner=runner,
        )
        self.assertTrue(status["active"])
        self.assertTrue(status["needsAuth"])
        self.assertFalse(status["rulesLoaded"])

    def test_ufw_status_exposes_all_three_default_policies(self):
        def runner(argv, timeout=15):
            if argv[-2:] == ["status", "verbose"]:
                return fw.CommandResult(0, UFW_VERBOSE_SAMPLE)
            return fw.CommandResult(1, "", "unexpected")

        status = fw.read_status(binaries={"ufw": "/usr/bin/ufw"}, runner=runner,
                                ufw_conf_path=os.devnull, ufw_default_path=os.devnull)
        policies = {rule["direction"]: rule for rule in status["rules"] if rule["kind"] == "policy"}
        self.assertEqual({direction: rule["action"] for direction, rule in policies.items()},
                         {"in": "deny", "out": "allow", "fwd": "disabled"})
        self.assertTrue(all(rule["system"] and not rule["removable"] for rule in policies.values()))

    def test_backend_detection_and_missing_backend_hint(self):
        only_fwd = {"firewall_cmd": "/usr/bin/firewall-cmd", "ufw": "", "systemctl": "/usr/bin/systemctl"}
        only_ufw = {"firewall_cmd": "", "ufw": "/usr/bin/ufw", "systemctl": "/usr/bin/systemctl"}
        both = {"firewall_cmd": "/usr/bin/firewall-cmd", "ufw": "/usr/bin/ufw", "systemctl": "/usr/bin/systemctl"}
        none = {"firewall_cmd": "", "ufw": "", "systemctl": "/usr/bin/systemctl"}

        self.assertEqual(fw.detect_backend(only_fwd), "firewalld")
        self.assertEqual(fw.detect_backend(only_ufw), "ufw")
        self.assertEqual(fw.detect_backend(none), "none")

        # When both binaries exist, prefer whichever is active.
        def fwd_running(argv, timeout=5):
            if argv == ["/usr/bin/firewall-cmd", "--state"]:
                return fw.CommandResult(0, "running\n")
            return fw.CommandResult(3, "inactive\n")

        def ufw_active(argv, timeout=5):
            if argv == ["/usr/bin/firewall-cmd", "--state"]:
                return fw.CommandResult(252, "not running\n")
            if argv == ["/usr/bin/systemctl", "is-active", "ufw.service"]:
                return fw.CommandResult(0, "active\n")
            return fw.CommandResult(1, "")

        self.assertEqual(fw.detect_backend(both, runner=fwd_running), "firewalld")
        self.assertEqual(fw.detect_backend(both, runner=ufw_active), "ufw")

        # Missing backend never executes installs; only returns suggested command.
        self.assertEqual("sudo dnf install firewalld && sudo systemctl enable --now firewalld",
                         fw.suggest_install_command())

        status = fw.read_status(binaries=none, exists=lambda p: p == "/usr/bin/dnf5")
        self.assertEqual(status["backend"], "none")
        self.assertFalse(status["available"])
        self.assertIn("dnf install firewalld", status["installHint"])

    def test_ufw_rootless_read_fallback_and_polkit_cancellation(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            ufw_conf = base / "ufw.conf"
            ufw_default = base / "ufw"
            ufw_conf.write_text("ENABLED=yes\n", encoding="utf-8")
            ufw_default.write_text('DEFAULT_INPUT_POLICY="DROP"\nDEFAULT_OUTPUT_POLICY="ACCEPT"\n', encoding="utf-8")
            bins = {
                "firewall_cmd": "", "ufw": "/usr/bin/ufw", "pkexec": "/usr/bin/pkexec",
                "systemctl": "/usr/bin/systemctl", "systemd_run": "", "foot": "/usr/bin/foot",
            }
            calls = []

            def runner(argv, timeout=15):
                argv = unwrapped(argv)
                calls.append(argv)
                if argv == ["/usr/bin/ufw", "status", "verbose"]:
                    return fw.CommandResult(1, "", "ERROR: You need to be root to run this script\n")
                if argv == ["/usr/bin/pkexec", "/usr/bin/ufw", "status", "verbose"]:
                    return fw.CommandResult(0, UFW_VERBOSE_SAMPLE, "")
                if argv[0] == "/usr/bin/pkexec" and "allow" in argv:
                    return fw.CommandResult(126, "", "Error executing command as another user: Request dismissed\n")
                return fw.CommandResult(0, "")

            # Non-root status succeeds using readable config files without calling pkexec.
            status = fw.read_status(
                privileged=False, binaries=bins, runner=runner,
                ufw_conf_path=ufw_conf, ufw_default_path=ufw_default, no_new_privs=False,
            )
            self.assertTrue(status["ok"])
            self.assertEqual(status["backend"], "ufw")
            self.assertTrue(status["active"])
            self.assertEqual(status["incoming"], "deny")
            self.assertEqual(status["outgoing"], "allow")
            self.assertTrue(status["needsAuth"])
            self.assertFalse(status["rulesLoaded"])
            self.assertFalse(any(c[0] == "/usr/bin/pkexec" for c in calls))

            # Explicit privileged read loads rules via pkexec.
            authed = fw.read_status(
                privileged=True, binaries=bins, runner=runner,
                ufw_conf_path=ufw_conf, ufw_default_path=ufw_default, no_new_privs=False,
            )
            self.assertTrue(authed["ok"])
            self.assertTrue(authed["rulesLoaded"])
            self.assertGreaterEqual(len(authed["rules"]), 5)

            # Cancelled polkit prompt (126) surfaces firewall.auth_cancelled.
            cancelled = fw.perform_action(
                "add-port", ["8080", "tcp"], binaries=bins, runner=runner,
                ufw_conf_path=ufw_conf, ufw_default_path=ufw_default, no_new_privs=False,
            )
            self.assertFalse(cancelled["ok"])
            self.assertEqual(cancelled["messageKey"], "firewall.auth_cancelled")

            # Injection attempt never invokes pkexec.
            before = len(calls)
            rejected = fw.perform_action(
                "add-port", ["80;id", "tcp"], binaries=bins, runner=runner,
                ufw_conf_path=ufw_conf, ufw_default_path=ufw_default, no_new_privs=False,
            )
            self.assertFalse(rejected["ok"])
            self.assertEqual(rejected["messageKey"], "firewall.port_invalid")
            self.assertFalse(any(c[0] == "/usr/bin/pkexec" for c in calls[before:]))

    def _ufw_set_enabled_on(self, conf_text, default_text='DEFAULT_INPUT_POLICY="DROP"\n'):
        """Run ufw set-enabled on; the readback reads ufw.conf and /etc/default/ufw with these texts."""
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            ufw_conf = base / "ufw.conf"
            ufw_default = base / "ufw"
            ufw_conf.write_text(conf_text, encoding="utf-8")
            ufw_default.write_text(default_text, encoding="utf-8")
            bins = {
                "firewall_cmd": "", "ufw": "/usr/bin/ufw", "pkexec": "/usr/bin/pkexec",
                "systemctl": "/usr/bin/systemctl", "systemd_run": "", "foot": "/usr/bin/foot",
            }
            calls = []

            def runner(argv, timeout=15):
                argv = unwrapped(argv)
                calls.append(argv)
                if argv[0] == "/usr/bin/ufw":
                    return fw.CommandResult(1, "", "ERROR: You need to be root\n")
                return fw.CommandResult(0, "")

            result = fw.perform_action(
                "set-enabled", ["on"], binaries=bins, runner=runner,
                ufw_conf_path=ufw_conf, ufw_default_path=ufw_default, no_new_privs=False,
            )
            self.assertIn(["/usr/bin/pkexec", "/usr/bin/ufw", "--force", "enable"], calls)
            return result

    def test_ufw_set_enabled_on_succeeds_when_readback_is_active(self):
        result = self._ufw_set_enabled_on("ENABLED=yes\n")
        self.assertTrue(result["active"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["messageKey"], "firewall.enabled_saved")

    def test_ufw_set_enabled_on_succeeds_when_boot_files_are_beyond_the_strict_reading(self):
        # Whether ufw starts at boot is untold here; that it is on now is not.
        for default in ('IPT_MODULES="a" # x\n', "", 'DEFAULT_INPUT_POLICY="DROP"\r\n', "unset X\n"):
            with self.subTest(default=default):
                result = self._ufw_set_enabled_on("ENABLED=yes\n", default)
                self.assertEqual((result["ok"], result["active"], result["messageKey"]),
                                 (True, True, "firewall.enabled_saved"))
        # Nothing is told on now when ufw.conf does not say it either.
        result = self._ufw_set_enabled_on("ENABLED=no\n", 'IPT_MODULES="a" # x\n')
        self.assertEqual((result["ok"], result["active"], result["messageKey"]),
                         (False, False, "firewall.change_uncertain"))

    def test_ufw_set_enabled_on_is_uncertain_when_state_unchanged(self):
        result = self._ufw_set_enabled_on("ENABLED=no\n")
        self.assertFalse(result["active"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["messageKey"], "firewall.change_uncertain")

    def test_firewalld_read_and_action_flow(self):
        bins = {
            "firewall_cmd": "/usr/bin/firewall-cmd", "ufw": "", "pkexec": "/usr/bin/pkexec",
            "systemctl": "/usr/bin/systemctl", "systemd_run": "", "foot": "/usr/bin/foot",
        }
        calls = []

        def runner(argv, timeout=15):
            argv = unwrapped(argv)
            calls.append(argv)
            if argv == ["/usr/bin/firewall-cmd", "--state"]:
                return fw.CommandResult(0, "running\n")
            if argv == ["/usr/bin/firewall-cmd", "--get-default-zone"]:
                return fw.CommandResult(0, "FedoraWorkstation\n")
            if argv == ["/usr/bin/firewall-cmd", "--get-zones"]:
                return fw.CommandResult(0, "FedoraWorkstation public home\n")
            if argv == ["/usr/bin/firewall-cmd", "--zone=FedoraWorkstation", "--list-all"]:
                return fw.CommandResult(0, FIREWALLD_LIST_ALL_SAMPLE)
            if argv == ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--zone=FedoraWorkstation", "--add-port=8080/tcp"]:
                return fw.CommandResult(0, "success\n")
            return fw.CommandResult(1, "", "unexpected")

        client = runtime_client("FedoraWorkstation")
        res = fw.perform_action("add-port", ["8080", "tcp", "FedoraWorkstation"],
                                binaries=bins, runner=runner, no_new_privs=False, dbus_client=client)
        self.assertTrue(res["ok"])
        self.assertEqual(res["messageKey"], "firewall.rule_added")
        self.assertEqual(res["zone"], "FedoraWorkstation")
        client.add_port.assert_called_once_with("FedoraWorkstation", "8080", "tcp")
        self.assertFalse(any(argv[0] == bins["pkexec"] for argv in calls))

    def test_classify_privileged_failure_distinguishes_os_error_from_auth_failed(self):
        missing = fw.run_argv(["/nonexistent-swayshell-firewall-binary"])
        self.assertTrue(missing.os_error)
        self.assertNotEqual(missing.returncode, 127)
        self.assertEqual(fw._classify_privileged_failure(missing), "firewall.action_failed")
        self.assertEqual(
            fw._classify_privileged_failure(fw.CommandResult(127, "", "Not authorized")),
            "firewall.auth_failed",
        )
        self.assertEqual(
            fw._classify_privileged_failure(fw.CommandResult(126, "", "Request dismissed")),
            "firewall.auth_cancelled",
        )
        self.assertEqual(
            fw._classify_privileged_failure(fw.CommandResult(-1, "", "timeout", timed_out=True)),
            "firewall.timeout",
        )
        # A process killed by a signal also gives -1: that is not a timeout.
        self.assertEqual(
            fw._classify_privileged_failure(fw.CommandResult(-1, "", "Hangup")),
            "firewall.action_failed",
        )

        bins = {
            "firewall_cmd": "/usr/bin/firewall-cmd", "ufw": "", "pkexec": "/usr/bin/pkexec",
            "systemctl": "/usr/bin/systemctl", "systemd_run": "", "foot": "/usr/bin/foot",
        }

        def missing_pkexec_runner(argv, timeout=15):
            argv = unwrapped(argv)
            if argv[0] == "/usr/bin/pkexec":
                return missing
            if argv == ["/usr/bin/firewall-cmd", "--state"]:
                return fw.CommandResult(0, "running\n")
            if argv == ["/usr/bin/firewall-cmd", "--get-default-zone"]:
                return fw.CommandResult(0, "public\n")
            if argv == ["/usr/bin/firewall-cmd", "--get-zones"]:
                return fw.CommandResult(0, "public\n")
            return fw.CommandResult(0, FIREWALLD_LIST_ALL_SAMPLE)

        res = fw.perform_action("save-permanent", [],
                                binaries=bins, runner=missing_pkexec_runner, no_new_privs=False,
                                dbus_client=saving_client())
        self.assertFalse(res["ok"])
        self.assertEqual(res["messageKey"], "firewall.action_failed")

    def test_privileged_commands_run_through_systemd_run_and_detect_missing_polkit_agent(self):
        bins = {
            "firewall_cmd": "/usr/bin/firewall-cmd", "ufw": "", "pkexec": "/usr/bin/pkexec",
            "systemctl": "/usr/bin/systemctl", "systemd_run": "/usr/bin/systemd-run", "foot": "/usr/bin/foot",
        }
        calls = []

        def no_agent_runner(argv, timeout=15):
            calls.append(argv)
            if argv[0] == "/usr/bin/systemd-run":
                return fw.CommandResult(
                    127,
                    "",
                    "Error executing command as another user: No authentication agent found.\n",
                )
            if argv == ["/usr/bin/firewall-cmd", "--state"]:
                return fw.CommandResult(0, "running\n")
            if argv == ["/usr/bin/firewall-cmd", "--get-default-zone"]:
                return fw.CommandResult(0, "public\n")
            if argv == ["/usr/bin/firewall-cmd", "--get-zones"]:
                return fw.CommandResult(0, "public\n")
            return fw.CommandResult(0, FIREWALLD_LIST_ALL_SAMPLE)

        res = fw.perform_action("save-permanent", [], binaries=bins, runner=no_agent_runner,
                                dbus_client=saving_client())
        self.assertFalse(res["ok"])
        self.assertEqual(res["messageKey"], "firewall.polkit_agent_missing")
        # Selected by pkexec, not by the wrapper, so an unwrapped privileged command is caught too.
        privileged_calls = [c for c in calls if "/usr/bin/pkexec" in c]
        self.assertEqual(len(privileged_calls), 1)
        # The boot query only reads: no systemd-run, no pkexec.
        self.assertEqual(
            [c for c in calls if "is-enabled" in c],
            [["/usr/bin/systemctl", "is-enabled", "firewalld.service"]],
        )
        self.assertEqual(
            privileged_calls[0][:6],
            ["/usr/bin/systemd-run", "--user", "--pipe", "--quiet", "--collect", "--wait"],
        )
        self.assertEqual(
            privileged_calls[0][privileged_calls[0].index("--") + 1:],
            ["/usr/bin/pkexec", "/usr/bin/firewall-cmd", "--runtime-to-permanent"],
        )

        # TTY/polkit agent failures with different exit codes also map to firewall.polkit_agent_missing.
        for sample in (
            fw.CommandResult(127, "", "Error opening current controlling terminal for the process (1234): No such device or address\n"),
            fw.CommandResult(1, "", "Error starting text authentication agent: no controlling tty\n"),
            fw.CommandResult(127, "", "No polkit authentication agent found\n"),
        ):
            with self.subTest(stderr=sample.stderr):
                self.assertEqual(fw._classify_privileged_failure(sample), "firewall.polkit_agent_missing")

        # Privileged status reads also wrap pkexec via systemd-run and report missing polkit agent.
        status_calls = []
        ufw_bins = {**bins, "firewall_cmd": "", "ufw": "/usr/bin/ufw"}

        def ufw_no_agent(argv, timeout=15):
            status_calls.append(argv)
            return fw.CommandResult(127, "", "Error opening current controlling terminal for the process: No such device\n")

        status = fw.read_status(privileged=True, binaries=ufw_bins, runner=ufw_no_agent,
                                ufw_conf_path=os.devnull, ufw_default_path=os.devnull)
        self.assertFalse(status["ok"])
        self.assertEqual(status["messageKey"], "firewall.polkit_agent_missing")
        boot_query = ["/usr/bin/systemctl", "is-enabled", "ufw.service"]
        self.assertEqual(status_calls.count(boot_query), 1)
        # Everything besides the unprivileged boot query is the single wrapped command.
        status_calls = [argv for argv in status_calls if argv != boot_query]
        self.assertEqual(len(status_calls), 1)
        self.assertEqual(
            status_calls[0][:6],
            ["/usr/bin/systemd-run", "--user", "--pipe", "--quiet", "--collect", "--wait"],
        )
        self.assertEqual(
            status_calls[0][status_calls[0].index("--") + 1:],
            ["/usr/bin/pkexec", "/usr/bin/ufw", "status", "verbose"],
        )

    def test_firewall_window_keyboard_focus_and_service_deadline(self):
        window_qml = (ROOT / "shell/core/SecurityWindow.qml").read_text(encoding="utf-8")
        self.assertIn("WlrKeyboardFocus.OnDemand", window_qml)
        self.assertNotIn("WlrKeyboardFocus.Exclusive", window_qml)

        service_qml = (ROOT / "shell/core/FirewallService.qml").read_text(encoding="utf-8")
        self.assertIn('args.includes("--permanent") ? 477000 : privileged ? 356000 : 30000', service_qml)
        # The old 15000 deadline is gone. It is matched as a whole number so that a longer value which
        # merely ends in those digits (for example 315000) would not count as the old one.
        self.assertIsNone(re.search(r"(?<!\d)15000(?!\d)", service_qml))

    def test_firewall_window_hides_while_sudo_terminal_runs(self):
        service_qml = (ROOT / "shell/core/FirewallService.qml").read_text(encoding="utf-8")
        self.assertIn("readonly property bool terminalRunning: terminal.running", service_qml)

        window_qml = (ROOT / "shell/core/SecurityWindow.qml").read_text(encoding="utf-8")
        # La superficie se oculta mientras la terminal pide la clave, sin cerrar el estado:
        # visible depende de terminalRunning pero open sigue siendo true.
        # En cualquier página: la capa Overlay nunca debe tapar la terminal de la clave.
        self.assertRegex(
            window_qml,
            r"surfaceVisible: open && !Boolean\(firewall && firewall\.terminalRunning\)",
        )
        self.assertIn("visible: overlay.surfaceVisible", window_qml)
        self.assertNotIn("open = false;", window_qml.split("function close")[0])
        # Ningún clic fuera del marco cierra la ventana: no hay área de pulsación que la cierre.
        body_qml = (ROOT / "shell/core/SecurityWindowBody.qml").read_text(encoding="utf-8")
        self.assertNotRegex(body_qml, r"MouseArea \{[^}]*controller\.close\(\)")

    def test_no_shutdown_action_remains_in_sources(self):
        view = (ROOT / "shell/core/FirewallView.qml").read_text(encoding="utf-8")
        service = (ROOT / "shell/core/FirewallService.qml").read_text(encoding="utf-8")
        bridge = (ROOT / "shell/core/firewall_cli.py").read_text(encoding="utf-8")
        python = {
            "firewall.py": (ROOT / "lib/swayshell/firewall.py").read_text(encoding="utf-8"),
            "firewalld_dbus.py": (ROOT / "lib/swayshell/firewalld_dbus.py").read_text(encoding="utf-8"),
        }
        self.assertNotRegex(view, r'kind\s*:\s*"disable"')
        self.assertNotRegex(view, r'kind\s*===\s*"disable"')
        self.assertNotIn("setEnabled(", view)
        self.assertNotIn("confirm_disable", view)
        # The state row is a read-only indicator, never a switch.
        self.assertNotIn("firewallStatusToggle", view)
        self.assertNotIn("switchRequested", view.split('objectName: "firewallStatusRow"')[1].split("}")[0])
        self.assertNotIn("setEnabled", service)
        self.assertNotIn('"off"', service)
        self.assertIn('run(["set-enabled", "on"], true)', service)
        self.assertNotRegex(bridge, r'"off"|"disable"|StopUnit')
        for name, text in python.items():
            with self.subTest(file=name):
                self.assertNotIn("StopUnit", text)
                self.assertNotIn("disabled_saved", text)
                self.assertNotRegex(text, r'"disable"')
                self.assertNotRegex(text, r'\{\s*"on"\s*,\s*"off"\s*\}')

    def test_firewall_i18n_keys_exist_in_spanish_and_english(self):
        es = json.loads((ROOT / "i18n/es.json").read_text(encoding="utf-8"))
        en = json.loads((ROOT / "i18n/en.json").read_text(encoding="utf-8"))
        es_fw = {k for k in es if k.startswith("firewall.") or k == "startmenu.firewall"}
        en_fw = {k for k in en if k.startswith("firewall.") or k == "startmenu.firewall"}
        self.assertEqual(es_fw, en_fw)
        self.assertGreaterEqual(len(es_fw), 40)
        # The shutdown action no longer exists, so neither do its strings.
        for key in ("firewall.confirm_disable", "firewall.disabled_saved"):
            self.assertNotIn(key, es)
            self.assertNotIn(key, en)
        for key in (
            "firewall.confirm_policy",
            "firewall.confirm_remove",
            "firewall.confirm_save_permanent",
            "firewall.polkit_agent_missing",
        ):
            self.assertIn(key, es_fw)
        self.assertIn("polkit", es["firewall.polkit_agent_missing"].lower())
        self.assertIn("polkit", en["firewall.polkit_agent_missing"].lower())

    def test_save_permanent_warning_explains_global_scope(self):
        for language, scope in (("es", "toda la configuración activa"),
                                ("en", "all active configuration")):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text())
            with self.subTest(language=language):
                self.assertIn(scope, messages["firewall.confirm_save_permanent"])

    @unittest.skipUnless(QS, "quickshell requerido para probar FirewallView")
    def test_firewall_view_qml_renders_and_validates_port_input(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (base / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (base / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    FirewallService { id: svc }
    FirewallService {
        id: switchSvc
        property var calls: []
        function run(args, privileged) { calls = calls.concat([args]); return true; }
        // The real helper is not started: the preview answers at once with the
        // arguments the service built, so the confirmation can complete.
        property var previewRuns: []
        function previewStart() {
            previewRuns = previewRuns.concat([previewArgs]);
            previewStarting = false;
            previewLoading = false;
            previewResult = {ok: true, steps: [{type: "argv", command: "pkexec " + previewArgs.join(" "),
                details: "", copyable: true}]};
        }
    }
    QtObject {
        id: mockSvc
        property string backend: "ufw"
        property bool available: true
        property bool active: true
        property string zone: ""
        property var zones: []
        // The target in execution of each zone (#467): a zone without a readable target is not armed.
        property var zoneTargets: ({home: "default", public: "default"})
        property var connections: []
        property var logs: []
        property bool connectionsTruncated: false
        property string connectionsMessageKey: ""
        property string logsMessageKey: ""
        property string incoming: "deny"
        property string outgoing: "allow"
        property var rules: [{
            id: "ufw:allow:in:22/tcp:Anywhere", kind: "port", target: "22/tcp",
            protocol: "tcp", action: "allow", direction: "in", from: "Anywhere",
            families: "IPv4/IPv6", removable: true
        }]
        property bool rulesLoaded: true
        property bool needsAuth: false
        property bool canMutate: true
        property var commonServices: [{id: "ssh", label: "SSH", port: "22/tcp"}]
        // The real service derives these rows from commonServices; the mock has none unless a check
        // sets them, so the service rows of the view are only instantiated when a check needs them.
        property var serviceRules: []
        property string installHint: ""
        property bool canOpenTerminal: false
        property bool loading: false
        property bool busy: false
        // The real service is settled when it is idle and has no pending re-read.
        readonly property bool settled: !busy
        property string messageKey: ""
        property bool messageIsError: false
        property string causeKey: ""
        property string detail: ""
        property var calls: []
        property var previews: []
        property var previewSteps: []
        property var previewArgs: []
        property string previewBackend: ""
        property string previewZone: ""
        property bool previewLoading: false
        property bool previewFailed: false

        // The arguments the service would run for an action (here simply its kind).
        function actionArgs(action) { return action ? [action.kind] : null; }
        function requestPreview(action) {
            previews.push(action.kind);
            previewArgs = actionArgs(action);
            previewBackend = backend;
            previewZone = zone;
            previewSteps = action.kind === "activate"
                ? [{type: "dbus", bus: "system", destination: "org.freedesktop.systemd1",
                    path: "/org/freedesktop/systemd1", interface: "org.freedesktop.systemd1.Manager",
                    method: "StartUnit", signature: "(ss)", parameters: "('firewalld.service', 'replace')",
                    interactive: true, fallbackCommand: "gdbus", copyable: false}]
                : [{type: "argv", command: "pkexec /usr/bin/ufw " + action.kind, details: "wrapped", copyable: true}];
        }
        function clearPreview() { previewSteps = []; previewArgs = []; previewBackend = ""; previewZone = ""; }
        function validPortInput(value) { return svc.validPortInput(value); }
        function activate() { calls.push(["activate"]); active = true; }
        function setPolicy(direction, policy) {
            calls.push(["setPolicy", direction, policy]);
            if (direction === "incoming") incoming = policy;
            else if (direction === "outgoing") outgoing = policy;
        }
        function removeRule(rule) { calls.push(["removeRule", rule.id]); return true; }
        function setZone(newZone) { zone = newZone; }
        function addPort(port, proto) { calls.push(["addPort", port, proto]); return true; }
        function addService(serviceId) { calls.push(["addService", serviceId]); return true; }
        function savePermanent() {}
        function refresh() {}
        function refreshActivity(tab) { calls.push(["refreshActivity", tab]); }
        property int privilegedLoads: 0
        function refreshPrivileged() { privilegedLoads += 1; }
        function openTerminal() {}
    }

    function findBy(item, predicate) {
        if (!item) return null;
        if (predicate(item)) return item;
        const list = item.children || [];
        for (let i = 0; i < list.length; i++) {
            const found = findBy(list[i], predicate);
            if (found) return found;
        }
        return null;
    }

    Window {
        visible: true
        width: 760
        height: 600
        FirewallView {
            id: view
            width: 720
            firewall: svc
        }
        FirewallView {
            id: confirmView
            width: 720
            firewall: mockSvc
        }
        FirewallView {
            id: saveView
            width: 720
            firewall: switchSvc
        }
    }

    Timer {
        interval: 20
        running: true
        repeat: false
        onTriggered: {
            svc.backend = "ufw";
            svc.available = true;
            svc.active = true;
            svc.incoming = "deny";
            svc.outgoing = "allow";
            svc.canMutate = true;
            svc.rulesLoaded = true;
            svc.rules = [{id: "ufw:allow:in:22/tcp:Anywhere", kind: "port", target: "22/tcp",
                protocol: "tcp", action: "allow", direction: "in", from: "Anywhere", families: "IPv4/IPv6", removable: true}];
            svc.commonServices = [{id: "ssh", label: "SSH", port: "22/tcp"}];

            const statusRow = root.findBy(confirmView, item => item.objectName === "firewallStatusRow");
            const legacyToggle = root.findBy(confirmView, item => item.objectName === "firewallStatusToggle");
            const confirmCard = root.findBy(confirmView, item => item.objectName === "firewallConfirmation");
            const confirmText = root.findBy(confirmView, item => item.objectName === "firewallConfirmationText");
            const confirmButtons = root.findBy(confirmView, item => item.objectName === "firewallConfirmationButtons");
            const cancelBtn = root.findBy(confirmButtons, item => item.label === I18n.t("common.cancel"));
            const confirmBtn = root.findBy(confirmButtons, item => item.label === I18n.t("common.confirm"));
            const allowInBtn = root.findBy(confirmView, item => item.objectName === "firewallPolicy_incoming_allow");
            const denyOutBtn = root.findBy(confirmView, item => item.objectName === "firewallPolicy_outgoing_deny");
            const removeBtn = root.findBy(confirmView, item => item.objectName === "firewallRemoveRule");

            confirmView.editorOpen = true;
            confirmView.advancedOpen = true;
            // The firewall can never be switched off: the active state is a plain
            // read-only row (no switch) and nothing in the view can arm a shutdown.
            const noDisableSwitch = Boolean(statusRow) && !legacyToggle && !statusRow.switchVisible
                && !statusRow.switchInteractive;
            statusRow.switchRequested();
            const noDisableArmed = !confirmView.confirming && mockSvc.active && mockSvc.calls.length === 0;
            confirmView.armConfirmation({kind: "disable"});
            const disableKindRejected = !confirmView.canConfirmPending;
            confirmView.pendingConfirmation = null;
            const noDisableAction = mockSvc.setEnabled === undefined && mockSvc.calls.length === 0;

            // Changing default policy requires confirmation.
            const callsBeforePolicy = mockSvc.calls.length;
            // Allowing all incoming traffic is not offered (it is hidden) and cannot be armed (#467).
            const previewsBeforePolicy = mockSvc.previews.length;
            allowInBtn.clicked();
            const allowIncomingRefused = !allowInBtn.visible && !confirmView.confirming
                && mockSvc.calls.length === callsBeforePolicy && mockSvc.incoming === "deny";
            confirmView.armConfirmation({kind: "policy", direction: "incoming", policy: "allow"});
            const allowIncomingNotArmed = !confirmView.confirming && mockSvc.previews.length === previewsBeforePolicy;
            denyOutBtn.clicked();
            const policyArmed = confirmView.confirming && mockSvc.calls.length === callsBeforePolicy
                && confirmText.text.includes(I18n.t("firewall.policy_outgoing"))
                && confirmText.text.includes(I18n.t("firewall.policy_deny"));
            // The exact command is shown before confirming, with Copy for a terminal command.
            const previewShown = root.findBy(confirmView, item => item.objectName === "commandPreviewText").text
                    === "pkexec /usr/bin/ufw policy"
                && root.findBy(confirmView, item => item.objectName === "commandCopy").visible
                && root.findBy(confirmView, item => item.objectName === "firewallConfirmation").copyText
                    === "pkexec /usr/bin/ufw policy"
                && mockSvc.previews[mockSvc.previews.length - 1] === "policy";
            cancelBtn.clicked();
            const previewCleared = mockSvc.previewSteps.length === 0;
            const policyCanceled =!confirmView.confirming && mockSvc.calls.length === callsBeforePolicy;
            denyOutBtn.clicked();
            // Blocking every outgoing connection names the danger and needs an explicit
            // acknowledgement: Confirm alone changes nothing.
            const riskAck = root.findBy(confirmView, item => item.objectName === "firewallRiskAcknowledge");
            const callsBeforeAck = mockSvc.calls.length;
            const riskWarned = confirmText.text.includes(I18n.t("firewall.warn_block_outgoing"))
                && Boolean(riskAck) && riskAck.visible && !riskAck.checked && !confirmView.canConfirmPending;
            confirmBtn.clicked();
            const riskBlocksConfirm = confirmView.confirming && mockSvc.calls.length === callsBeforeAck
                && mockSvc.outgoing === "allow";
            riskAck.clicked();
            const riskAcknowledgedEnablesConfirm = riskAck.checked && confirmView.canConfirmPending;
            riskAck.clicked();
            const riskCanBeUndone = !riskAck.checked && !confirmView.canConfirmPending;
            cancelBtn.clicked();
            denyOutBtn.clicked();
            const riskAskedAgain = confirmView.confirming && !riskAck.checked && !confirmView.canConfirmPending;
            riskAck.clicked();
            confirmBtn.clicked();
            const policyConfirmed = !confirmView.confirming
                && JSON.stringify(mockSvc.calls[mockSvc.calls.length - 1]) === JSON.stringify(["setPolicy", "outgoing", "deny"]);

            // Removing a rule requires confirmation.
            const callsBeforeRemove = mockSvc.calls.length;
            removeBtn.clicked();
            const removeArmed = confirmView.confirming && mockSvc.calls.length === callsBeforeRemove
                && confirmText.text.includes("22/tcp");
            cancelBtn.clicked();
            const removeCanceled = !confirmView.confirming && mockSvc.calls.length === callsBeforeRemove;
            removeBtn.clicked();
            // The rule is the one that lets ssh in: the danger is named and Confirm alone removes nothing.
            const sshWarned = confirmText.text.includes(I18n.t("firewall.warn_remove_ssh"))
                && riskAck.visible && !riskAck.checked && !confirmView.canConfirmPending;
            confirmBtn.clicked();
            const sshBlocked = confirmView.confirming && mockSvc.calls.length === callsBeforeRemove;
            riskAck.clicked();
            confirmBtn.clicked();
            const removeConfirmed = sshWarned && sshBlocked && !confirmView.confirming
                && JSON.stringify(mockSvc.calls[mockSvc.calls.length - 1])
                    === JSON.stringify(["removeRule", "ufw:allow:in:22/tcp:Anywhere"]);

            const portField = root.findBy(confirmView, item => item.objectName === "firewallPortField");
            const addPort = root.findBy(confirmView, item => item.objectName === "firewallAddPort");
            portField.edited("8000:8010");
            addPort.clicked();
            const portArmed = confirmView.confirming;
            confirmBtn.clicked();
            const portAdded = portArmed && addPort.visible
                && JSON.stringify(mockSvc.calls[mockSvc.calls.length - 1]) === '["addPort","8000:8010","tcp"]';
            const portKeptUntilSuccess = confirmView.portText === "8000:8010";
            confirmView.addMode = 1;
            const addService = root.findBy(confirmView, item => item.objectName === "firewallAddService");
            addService.clicked();
            const serviceArmed = confirmView.confirming;
            confirmBtn.clicked();
            const serviceAdded = serviceArmed && addService.visible
                && JSON.stringify(mockSvc.calls[mockSvc.calls.length - 1]) === '["addService","ssh"]';
            mockSvc.active = false;
            const activate = root.findBy(confirmView, item => item.objectName === "firewallActivate");
            const inactiveOffersActivation = Boolean(activate && activate.visible && !addService.visible);
            const callsBeforeInactive = mockSvc.calls.length;
            addService.clicked();
            const inactiveBlocksWrite = mockSvc.calls.length === callsBeforeInactive;
            activate.clicked();
            // Activation asks first and shows the D-Bus StartUnit call: no command box, no Copy.
            const activateAsksFirst = confirmView.confirming && mockSvc.calls.length === callsBeforeInactive
                && confirmView.pendingConfirmation.kind === "activate"
                && confirmText.text === I18n.t("firewall.confirm_activate");
            const activateStartUnit = root.findBy(confirmView, item => item.objectName === "dbusMethod").text
                    === "org.freedesktop.systemd1.Manager.StartUnit"
                && root.findBy(confirmView, item => item.objectName === "dbusParameters").text
                    === "('firewalld.service', 'replace')"
                && !root.findBy(confirmView, item => item.objectName === "commandPreviewText").visible
                && root.findBy(confirmView, item => item.objectName === "dbusPreview").visible
                && !root.findBy(confirmView, item => item.objectName === "commandCopy").visible;
            cancelBtn.clicked();
            const activateCanceled = !confirmView.confirming && mockSvc.calls.length === callsBeforeInactive;
            activate.clicked();
            confirmBtn.clicked();
            const activateDispatches = JSON.stringify(mockSvc.calls[mockSvc.calls.length - 1]) === '["activate"]'
                && mockSvc.calls.length === callsBeforeInactive + 1;
            const activateHiddenWhenActive = mockSvc.active && !activate.visible;

            // A failed action shows what the command said, one line under the message.
            const failureDetail = root.findBy(confirmView, item => item.objectName === "firewallFailureDetail");
            const detailHiddenWithoutFailure = Boolean(failureDetail) && !failureDetail.visible;
            mockSvc.messageIsError = true;
            mockSvc.detail = "ERROR: <b>said</b>";
            const detailShownOnFailure = failureDetail.visible && failureDetail.text === "ERROR: <b>said</b>"
                && failureDetail.textFormat === Text.PlainText;
            // The cause arrives apart as a catalog key and is translated here, before what the command said.
            mockSvc.causeKey = "firewall.auth_failed";
            mockSvc.detail = "Not authorized";
            const causeTranslatedBeforeDetail = failureDetail.visible
                && failureDetail.text === I18n.t("firewall.auth_failed") + "\nNot authorized";
            mockSvc.detail = "";
            const causeShownAlone = failureDetail.visible && failureDetail.text === I18n.t("firewall.auth_failed");
            mockSvc.causeKey = "";
            mockSvc.detail = "ERROR: <b>said</b>";
            mockSvc.busy = true;
            const detailHiddenWhileBusy = !failureDetail.visible;
            mockSvc.busy = false;
            mockSvc.detail = "";
            const detailHiddenWhenEmpty = !failureDetail.visible;
            mockSvc.messageIsError = false;

            svc.pendingRequest = ["add-port", "8080", "tcp"];
            svc.applyResponse({ok: false, messageKey: "firewall.rule_partial",
                               causeKey: "firewall.timeout", detail: "said"});
            const serviceKeepsCauseApart = svc.causeKey === "firewall.timeout" && svc.detail === "said";
            svc.applyResponse({ok: false, messageKey: "firewall.rule_partial", causeKey: 7, detail: 7});
            const serviceIgnoresNonTextCause = svc.causeKey === "" && svc.detail === "";
            // A port rejected locally must not show the cause and detail of an earlier failure under "invalid port".
            svc.applyResponse({ok: false, messageKey: "firewall.rule_partial",
                               causeKey: "firewall.timeout", detail: "said"});
            const serviceDetail = root.findBy(view, item => item.objectName === "firewallFailureDetail");
            const failureDetailBeforeInvalid = Boolean(serviceDetail) && serviceDetail.visible
                && svc.causeKey === "firewall.timeout";
            const invalidPortRejected = svc.addPort("99999", "tcp", false) === false
                && svc.messageKey === "firewall.port_invalid" && svc.messageIsError;
            const invalidPortClearsCause = svc.causeKey === "" && svc.detail === "" && !serviceDetail.visible;
            // Failures without a response (timeout, helper not started) never keep an older cause either.
            svc.causeKey = "firewall.auth_failed";
            svc.detail = "older";
            svc.failRequest("firewall.timeout");
            const failRequestClearsCause = svc.causeKey === "" && svc.detail === "" && svc.messageKey === "firewall.timeout";
            svc.applyResponse({ok: false, messageKey: "firewall.polkit_agent_missing"});
            const authRetryOffersOriginalRequest = svc.authRetry.join(" ") === "add-port 8080 tcp";
            view.portText = "8080";
            svc.applyResponse({ok: true, messageKey: "firewall.rule_added"});
            const successfulPortClearsField = view.portText === "";

            switchSvc.backend = "firewalld";
            switchSvc.available = true;
            switchSvc.active = true;
            switchSvc.canMutate = true;
            // With readable targets, so the restriction checked below is canSetZone and not an unknown target.
            switchSvc.applyResponse({ok: true, canSetZone: true, canSavePermanent: true,
                zoneTargets: {public: "default", home: "default"}});
            switchSvc.rulesLoaded = true;
            switchSvc.zone = "public";
            switchSvc.zones = ["public", "home"];
            switchSvc.ruleZones = ["public", "home"];
            switchSvc.ruleZone = "public";
            switchSvc.commonServices = [{id: "ssh", label: "SSH", port: "22/tcp"}];
            switchSvc.rules = [{kind: "service", target: "ssh", zone: "home", removable: true}];
            const scoped = !switchSvc.serviceRules[0].allowed;
            switchSvc.toggleService("ssh", true, false);
            const opened = JSON.stringify(switchSvc.calls[0]) === '["add-service","ssh","public","--runtime"]';
            const noOptimisticState = !switchSvc.serviceRules[0].allowed;
            switchSvc.rules = [{kind: "port", target: "22/tcp", zone: "public", removable: true}];
            const staleOpen = switchSvc.toggleService("ssh", true, false) && switchSvc.calls.length === 1;
            switchSvc.toggleService("ssh", false, false);
            const removed = JSON.stringify(switchSvc.calls[1]) === '["remove-port","22/tcp","public","--runtime"]';
            switchSvc.rules = [{kind: "service", target: "ssh", zone: "public", removable: false, system: true}];
            const protectedRule = !switchSvc.toggleService("ssh", false, false) && switchSvc.calls.length === 2;
            switchSvc.rules = [];
            const staleClose = switchSvc.toggleService("ssh", false, false) && switchSvc.calls.length === 2;
            switchSvc.rulesLoaded = false;
            const unloaded = !switchSvc.toggleService("ssh", true, false);
            switchSvc.setZone("public;id");
            const invalidZone = switchSvc.calls.length === 2;
            // Exercise the real service with its process runner intercepted.
            const saveBtn = root.findBy(saveView, item => item.label === I18n.t("firewall.save_permanent"));
            const saveButtons = root.findBy(saveView, item => item.objectName === "firewallConfirmationButtons");
            const saveConfirm = root.findBy(saveButtons, item => item.label === I18n.t("common.confirm"));
            const saveCancel = root.findBy(saveButtons, item => item.label === I18n.t("common.cancel"));
            const callsBeforeSave = switchSvc.calls.length;
            const saveVisibleWithoutAdvanced = !saveView.advancedOpen && saveBtn.visible;
            saveBtn.clicked();
            const saveArmed = saveView.confirming && saveView.canConfirmPending
                && saveView.confirmationText === I18n.t("firewall.confirm_save_permanent")
                && switchSvc.calls.length === callsBeforeSave;
            saveCancel.clicked();
            const saveCanceled = !saveView.confirming && switchSvc.calls.length === callsBeforeSave;
            saveConfirm.clicked();
            const saveCanceledCannotRun = switchSvc.calls.length === callsBeforeSave;
            saveBtn.clicked();
            saveConfirm.clicked();
            saveConfirm.clicked();
            const saveConfirmedOnce = !saveView.confirming && switchSvc.calls.length === callsBeforeSave + 1
                && JSON.stringify(switchSvc.calls[callsBeforeSave]) === '["save-permanent"]';
            let saveBlocked = true;
            for (const state of ["busy", "inactive", "unavailable", "readonly", "backend", "no-pkexec"]) {
                saveBtn.clicked();
                if (state === "busy") switchSvc.busy = true;
                if (state === "inactive") switchSvc.active = false;
                if (state === "unavailable") switchSvc.available = false;
                if (state === "readonly") switchSvc.canMutate = false;
                if (state === "backend") switchSvc.backend = "ufw";
                if (state === "no-pkexec") switchSvc.applyResponse({ok: true, canSavePermanent: false});
                saveBlocked = saveBlocked && !saveView.canConfirmPending;
                saveConfirm.clicked();
                saveBlocked = saveBlocked && switchSvc.calls.length === callsBeforeSave + 1;
                saveCancel.clicked();
                switchSvc.busy = false;
                switchSvc.active = true;
                switchSvc.available = true;
                switchSvc.canMutate = true;
                switchSvc.backend = "firewalld";
                switchSvc.applyResponse({ok: true, canSavePermanent: true});
            }
            switchSvc.applyResponse({ok: true, canSetZone: false, canSavePermanent: false});
            const beforeRestricted = switchSvc.calls.length;
            switchSvc.setZone("home");
            switchSvc.savePermanent();
            saveView.armConfirmation({kind: "zone", zone: "home"});
            const zoneRestricted = !saveView.canConfirmPending;
            saveView.cancelConfirmation();
            const helperRestricted = zoneRestricted && switchSvc.calls.length === beforeRestricted
                && switchSvc.canMutate;
            // With the rules unreadable (needsAuth) the Incoming/Outgoing boxes ask to press
            // "Load rules": the button sits right under them, above the tabs, not at the end of
            // the rules card. It stays hidden without needsAuth and without permission to change.
            const loadRules = root.findBy(confirmView, item => item.objectName === "firewallLoadRules");
            const authPrompt = root.findBy(confirmView, item => item.objectName === "firewallAuthPrompt");
            const policyBox = root.findBy(confirmView, item => item.objectName === "firewallPolicy_outgoing");
            const tabsRow = root.findBy(confirmView, item => item.objectName === "firewallTabs");
            const rulesCount = root.findBy(confirmView, item => item.objectName === "firewallRulesCount");
            const rulesHeading = root.findBy(confirmView, item => item.text === I18n.t("firewall.rules_title"));
            const authHint = authPrompt
                ? root.findBy(authPrompt, item => item.text === I18n.t("firewall.rules_auth_hint")) : null;
            // A missing object fails this check (and the QML check list) instead of throwing.
            let loadRulesBehaviour = Boolean(loadRules && authPrompt && authPrompt.parent && authHint
                && policyBox && policyBox.parent && policyBox.parent.parent && tabsRow && rulesCount && rulesCount.parent && rulesCount.parent.parent
                && rulesHeading);
            if (loadRulesBehaviour) {
                const loadRulesHiddenWithoutAuth = !loadRules.visible && !authPrompt.visible;
                const policyRows = [
                    {id: "ufw:policy:in", kind: "policy", target: "incoming", action: "deny", direction: "in", removable: false},
                    {id: "ufw:policy:fwd", kind: "policy", target: "forward", action: "deny", direction: "fwd", removable: false}
                ];
                const savedRules = mockSvc.rules;
                mockSvc.active = true;
                mockSvc.rulesLoaded = false;
                mockSvc.needsAuth = true;
                mockSvc.rules = [];
                confirmView.currentTab = 0;
                confirmView.advancedOpen = false;
                // The positioner holding the prompt card re-lays out its children lazily: force it
                // so the positions below are read after the card appears and the tabs move down.
                if (typeof authPrompt.parent.forceLayout === "function") authPrompt.parent.forceLayout();
                // The Outgoing box is the Card holding the Column that holds the text.
                const policyCard = policyBox.parent.parent;
                const boxBottom = policyCard.mapToItem(confirmView, 0, policyCard.height).y;
                const promptTop = authPrompt.mapToItem(confirmView, 0, 0).y;
                const loadTop = loadRules.mapToItem(confirmView, 0, 0).y;
                const loadBottom = loadRules.mapToItem(confirmView, 0, loadRules.height).y;
                const tabsTop = tabsRow.mapToItem(confirmView, 0, 0).y;
                const loadRulesBesideBoxes = loadRules.visible && policyBox.text === I18n.t("firewall.authorization_required")
                    && promptTop >= boxBottom && loadTop >= promptTop && loadBottom <= tabsTop;
                const loadRulesShowsHint = authHint.visible && authHint.textFormat === Text.PlainText;
                const loadRulesOutsideRulesCard = !root.findBy(
                    rulesCount.parent.parent, item => item.objectName === "firewallLoadRules");
                // The rules card does not open just for needsAuth: with nothing to list it stays
                // closed, with the policy rows UFW still returns it shows them, and the advanced
                // button still opens it either way.
                const rulesCardClosedWithoutRows = !rulesHeading.visible;
                mockSvc.rules = policyRows;
                const rulesCardShowsPolicyRows = rulesHeading.visible;
                mockSvc.rules = [];
                confirmView.advancedOpen = true;
                const rulesCardFollowsAdvanced = rulesHeading.visible;
                confirmView.advancedOpen = false;
                const showingCardAsksNothing = mockSvc.privilegedLoads === 0;
                const loadsBefore = mockSvc.privilegedLoads;
                loadRules.clicked();
                const loadRulesAsksPrivileged = mockSvc.privilegedLoads === loadsBefore + 1;
                const loadRulesOnEveryTab = [0, 1, 2, 3].every(tab => {
                    confirmView.currentTab = tab;
                    return loadRules.visible && authPrompt.visible;
                });
                confirmView.currentTab = 0;
                mockSvc.canMutate = false;
                const loadRulesNeedsPermission = !loadRules.visible;
                // #457: without permission to change there is no "Load rules" button, so neither the
                // Incoming/Outgoing boxes nor the prompt card may ask to press it.
                const incomingBox = root.findBy(confirmView, item => item.objectName === "firewallPolicy_incoming");
                const loadLabel = I18n.t("firewall.load_rules");
                const unavailableHint = root.findBy(authPrompt, item => item.text === I18n.t("firewall.rules_auth_hint_unavailable"));
                // The mock has no service rows of its own: give it one so the view instantiates a real
                // "firewallService_ssh" row, and read its detail (the unreadable-rules text) from it.
                mockSvc.serviceRules = [{id: "ssh", label: "SSH", port: "22/tcp", allowed: false, editable: true}];
                const serviceRow = root.findBy(confirmView, item => item.objectName === "firewallService_ssh");
                const noButtonNothingToPress = Boolean(incomingBox && unavailableHint && serviceRow)
                    && serviceRow.detail === I18n.t("firewall.authorization_unavailable")
                    && !serviceRow.detail.includes(loadLabel)
                    && authPrompt.visible && unavailableHint.visible
                    && policyBox.text === I18n.t("firewall.authorization_unavailable")
                    && incomingBox.text === policyBox.text
                    && !policyBox.text.includes(loadLabel) && !unavailableHint.text.includes(loadLabel)
                    && !root.findBy(authPrompt, item => item.text === I18n.t("firewall.rules_auth_hint"));
                mockSvc.canMutate = true;
                const pressTextBack = Boolean(serviceRow)
                    && policyBox.text === I18n.t("firewall.authorization_required")
                    && policyBox.text.includes(loadLabel)
                    && serviceRow.detail === I18n.t("firewall.authorization_required");
                mockSvc.serviceRules = [];
                confirmView.armConfirmation({kind: "zone", zone: "home"});
                const loadsWhileConfirming = mockSvc.privilegedLoads;
                loadRules.clicked();
                const loadRulesBlockedWhileConfirming = !loadRules.interactive
                    && mockSvc.privilegedLoads === loadsWhileConfirming;
                confirmView.cancelConfirmation();
                mockSvc.rules = policyRows;
                mockSvc.needsAuth = false;
                mockSvc.rulesLoaded = true;
                const loadRulesGoneWhenLoaded = !loadRules.visible && !authPrompt.visible;
                const rulesCardClosedWhenLoaded = !rulesHeading.visible;
                mockSvc.rules = savedRules;
                loadRulesBehaviour = loadRulesHiddenWithoutAuth && loadRulesBesideBoxes && loadRulesShowsHint
                    && loadRulesOutsideRulesCard && rulesCardClosedWithoutRows && rulesCardShowsPolicyRows
                    && rulesCardFollowsAdvanced && showingCardAsksNothing && loadRulesAsksPrivileged && loadRulesOnEveryTab
                    && loadRulesNeedsPermission && noButtonNothingToPress && pressTextBack
                    && loadRulesBlockedWhileConfirming && loadRulesGoneWhenLoaded
                    && rulesCardClosedWhenLoaded;
            }
            mockSvc.needsAuth = false;
            mockSvc.rulesLoaded = true;
            confirmView.advancedOpen = true;
            mockSvc.active = true;
            confirmView.currentTab = 1;
            confirmView.armConfirmation({kind: "zone", zone: "home"});
            const zoneArmed = confirmView.confirming && mockSvc.zone !== "home";
            confirmBtn.clicked();
            const zoneConfirmed = mockSvc.zone === "home";
            // #467: "trusted", a zone with the ACCEPT target and a zone whose target could not be read
            // are never armed, as a zone or as the zone of an interface; the last one is told apart.
            const savedZones = mockSvc.zones;
            mockSvc.zoneTargets = {home: "default", open: "ACCEPT", closed: "DROP"};
            mockSvc.zones = ["home", "trusted", "open", "closed", "mystery"];
            const zoneActions = [
                {kind: "zone", zone: "trusted"}, {kind: "zone", zone: "open"}, {kind: "zone", zone: "mystery"},
                {kind: "interface", name: "eth0", zone: "trusted"}, {kind: "interface", name: "eth0", zone: "open"},
                {kind: "interface", name: "eth0", zone: "mystery"}
            ];
            const zonesRefused = zoneActions.every(action => {
                confirmView.armConfirmation(action);
                const armed = confirmView.confirming;
                confirmView.cancelConfirmation();
                return !armed;
            });
            confirmView.armConfirmation({kind: "zone", zone: "closed"});
            const closedZoneStillArmed = confirmView.confirming && confirmView.riskKey === "zone:closed:closed";
            confirmView.cancelConfirmation();
            const unknownZoneTold = confirmView.unknownTargetZones.length === 1
                && confirmView.unknownTargetZones[0] === "mystery"
                && confirmView.unknownTargetNotice.includes("mystery");
            mockSvc.zones = savedZones;
            mockSvc.zoneTargets = {home: "default", public: "default"};
            const tabsExist = ["rules", "zones", "connections", "logs"].every(name =>
                root.findBy(confirmView, item => item.objectName === "firewallTab_" + name));
            switchSvc.applyResponse({ok: true, connections: [{protocol: "tcp", state: "LISTEN",
                local: "127.0.0.1:22", peer: "*:*", process: "<b>literal</b>"}], connectionsMessageKey: ""});
            switchSvc.applyResponse({ok: true, logs: ["<img src='https://invalid.example/image'>"], logsMessageKey: ""});
            mockSvc.connections = switchSvc.connections;
            mockSvc.logs = switchSvc.logs;
            confirmView.currentTab = 2;
            const connectionText = root.findBy(confirmView, item => item.text && item.text.includes("127.0.0.1:22"));
            const connectionIsPlain = connectionText && connectionText.textFormat === Text.PlainText;
            const callsBeforeLogs = mockSvc.calls.length;
            confirmView.currentTab = 3;
            const logText = root.findBy(confirmView, item => item.text && item.text.includes("invalid.example"));
            const logIsPlain = logText && logText.textFormat === Text.PlainText;
            const activityRequested = mockSvc.calls.slice(callsBeforeLogs)
                .some(call => call[0] === "refreshActivity" && call[1] === 3);
            switchSvc.applyResponse({ok: true, logs: [], logsMessageKey: "firewall.logs_denied"});
            const staleLogsCleared = switchSvc.logs.length === 0 && switchSvc.logsMessageKey === "firewall.logs_denied";

            const activityList = root.findBy(confirmView, item => item.objectName === "firewallActivityList");
            mockSvc.logs = Array.from({length: 100}, (_, i) => "entry " + i);
            root.findBy(confirmView, item => item.objectName === "firewallActivityRows").forceLayout();
            const boundedActivity = activityList && activityList.clip && activityList.height <= 320
                && activityList.contentHeight > activityList.height;
            confirmView.activityMaxHeight = 150;
            const shortScreenActivity = activityList.height <= 150 && activityList.contentHeight > activityList.height;
            activityList.contentY = 60;
            mockSvc.logs = mockSvc.logs.concat(["entry 100"]);
            root.findBy(confirmView, item => item.objectName === "firewallActivityRows").forceLayout();
            const activityKeepsScroll = activityList.contentY === 60;
            confirmView.activityMaxHeight = 320;
            mockSvc.connectionsTruncated = true;
            confirmView.currentTab = 2;
            const truncationNotice = root.findBy(confirmView, item => item.objectName === "firewallConnectionsTruncated");
            const truncationVisible = truncationNotice && truncationNotice.visible;
            let failuresClearActivity = true;
            for (const kind of ["connections", "logs"]) {
                switchSvc.pendingRequest = [kind];
                switchSvc[kind] = ["stale"];
                switchSvc[kind + "MessageKey"] = "firewall.logs_denied";
                switchSvc.resetActivity("");
                failuresClearActivity = failuresClearActivity && switchSvc[kind].length === 0
                    && switchSvc[kind + "MessageKey"] === "";
                switchSvc[kind] = ["stale"];
                switchSvc.applyResponse({ok: false, messageKey: "firewall.read_failed"});
                failuresClearActivity = failuresClearActivity && switchSvc[kind].length === 0
                    && switchSvc[kind + "MessageKey"] === "firewall.read_failed" && switchSvc.messageIsError;
                for (const key of ["firewall.timeout", "firewall.action_failed"]) {
                    switchSvc[kind] = ["stale"];
                    switchSvc.failRequest(key);
                    failuresClearActivity = failuresClearActivity && switchSvc[kind].length === 0
                        && switchSvc[kind + "MessageKey"] === key;
                }
                for (const result of [[0, 0, "invalid JSON"], [0, 0, "[]"], [0, 0, "{}"],
                        [0, 0, "null"], [1, 0, '{"ok":true}'], [0, 1, '{"ok":true}'],
                        [0, 0, '{"ok":false,"messageKey":"firewall.read_failed"}']]) {
                    switchSvc.pendingRequest = [kind];
                    switchSvc[kind] = ["stale"];
                    switchSvc.connectionsTruncated = true;
                    switchSvc.completeRequest(...result);
                    failuresClearActivity = failuresClearActivity && switchSvc[kind].length === 0
                        && switchSvc[kind + "MessageKey"] !== "" && switchSvc.messageIsError
                        && (kind !== "connections" || !switchSvc.connectionsTruncated);
                }

            }

            switchSvc.active = true;
            switchSvc.available = true;
            switchSvc.canMutate = true;
            switchSvc.rulesLoaded = true;
            switchSvc.rules = [];
            switchSvc.commonServices = [{id: "https", label: "HTTPS", port: "443/tcp"}];
            saveView.armConfirmation({kind: "service", service: "https", label: "HTTPS"});
            const runtimeDefault = saveView.pendingConfirmation.permanent === false;
            const permanentChoice = root.findBy(saveView, item => item.label === I18n.t("firewall.per_rule_permanent"));
            const unknownPermanentDefaultsRuntime = !switchSvc.permanentLoaded
                && runtimeDefault && !permanentChoice.highlighted && !saveBtn.highlighted
                && root.findBy(saveView, item => item.label === I18n.t("firewall.until_restart")).highlighted;
            const beforeBlockedPermanent = switchSvc.calls.length;
            const permanentDisabled = !permanentChoice.interactive;
            permanentChoice.clicked();
            const permanentSelectionBlocked = !saveView.pendingConfirmation.permanent;
            saveView.pendingConfirmation = Object.assign({}, saveView.pendingConfirmation, {permanent: true});
            saveView.confirmPending();
            const permanentConfirmationBlocked = !saveView.canConfirmPending
                && switchSvc.calls.length === beforeBlockedPermanent;
            const runtimeChoice = root.findBy(saveView, item => item.label === I18n.t("firewall.until_restart"));
            runtimeChoice.clicked();
            const runtimeStillAvailable = saveView.canConfirmPending && !saveView.pendingConfirmation.permanent;
            switchSvc.applyResponse({ok: true, canSavePermanent: true});
            permanentChoice.clicked();
            switchSvc.applyResponse({ok: true, canSavePermanent: false});
            const permanentRevoked = !saveView.canConfirmPending && !permanentChoice.interactive;
            switchSvc.applyResponse({ok: true, canSavePermanent: true});
            const beforePermanent = switchSvc.calls.length;
            saveView.confirmPending();
            const permanentSent = JSON.stringify(switchSvc.calls[beforePermanent]) === '["add-service","https","public","--permanent"]';
            saveView.armConfirmation({kind: "remove", rule: {kind: "service", target: "https", zone: "public", removable: true}});
            const removeDefaultsRuntime = saveView.pendingConfirmation.permanent === false;
            permanentChoice.clicked();
            // The preview is requested with the very arguments that then run.
            const removePreviewArgs = JSON.stringify(switchSvc.previewArgs);
            saveView.confirmPending();
            const permanentRemoved = JSON.stringify(switchSvc.calls[beforePermanent + 1]) === '["remove-service","https","public","--permanent"]';
            const previewArgsMatchRun = removePreviewArgs === JSON.stringify(switchSvc.calls[beforePermanent + 1]);
            // Nothing runs while the exact preview is loading or failed.
            saveView.armConfirmation({kind: "service", service: "https", label: "HTTPS"});
            const beforeLoading = switchSvc.calls.length;
            const loadedFirst = saveView.previewReady;
            switchSvc.previewLoading = true;
            saveView.confirmPending();
            const loadingBlocked = !saveView.previewReady && saveView.confirming && switchSvc.calls.length === beforeLoading;
            switchSvc.previewLoading = false;
            switchSvc.previewFailed = true;
            saveView.confirmPending();
            const failedBlocked = !saveView.previewReady && saveView.confirming && switchSvc.calls.length === beforeLoading;
            saveView.cancelConfirmation();
            const previewBlocksConfirmUntilLoaded = loadedFirst && loadingBlocked && failedBlocked;
            // What runs is exactly what was previewed: a preview of other arguments never
            // confirms; nothing runs, the preview is requested again and only then it runs.
            saveView.armConfirmation({kind: "service", service: "https", label: "HTTPS"});
            const beforeStale = switchSvc.calls.length;
            const runsBeforeStale = switchSvc.previewRuns.length;
            const expectedArgs = JSON.stringify(switchSvc.actionArgs(saveView.pendingConfirmation));
            switchSvc.previewArgs = ["add-service", "ssh", "public"];
            saveView.confirmPending();
            const staleBlocked = saveView.confirming && switchSvc.calls.length === beforeStale
                && switchSvc.previewRuns.length === runsBeforeStale + 1
                && JSON.stringify(switchSvc.previewArgs) === expectedArgs;
            saveView.confirmPending();
            const previewedIsWhatRuns = !saveView.confirming && switchSvc.calls.length === beforeStale + 1
                && JSON.stringify(switchSvc.calls[beforeStale]) === expectedArgs;
            // A preview built for another backend or zone never confirms either, even with equal arguments.
            saveView.armConfirmation({kind: "service", service: "https", label: "HTTPS"});
            const beforeOther = switchSvc.calls.length;
            const runsBeforeOther = switchSvc.previewRuns.length;
            switchSvc.previewZone = "work";
            saveView.confirmPending();
            const zoneBlocked = saveView.confirming && switchSvc.calls.length === beforeOther
                && switchSvc.previewRuns.length === runsBeforeOther + 1
                && switchSvc.previewZone === switchSvc.zone;
            switchSvc.previewBackend = "ufw";
            saveView.confirmPending();
            const backendBlocked = saveView.confirming && switchSvc.calls.length === beforeOther
                && switchSvc.previewRuns.length === runsBeforeOther + 2
                && switchSvc.previewBackend === switchSvc.backend;
            saveView.confirmPending();
            const otherPreviewedRuns = !saveView.confirming && switchSvc.calls.length === beforeOther + 1;
            const previewMatchGuard = staleBlocked && previewedIsWhatRuns && zoneBlocked
                && backendBlocked && otherPreviewedRuns;
            switchSvc.applyResponse({ok: true, rules: [{kind: "service", target: "https", zone: "public", runtime: true, permanent: false, removable: true}],
                permanentRules: [{kind: "service", target: "http", zone: "public", runtime: false, permanent: true}], permanentLoaded: true});
            saveView.advancedOpen = true;
            const diffVisible = switchSvc.displayRules.length === 2
                && Boolean(root.findBy(saveView, item => item.text && item.text.includes(I18n.t("firewall.runtime_only"))))
                && Boolean(root.findBy(saveView, item => item.text && item.text.includes(I18n.t("firewall.permanent_only"))));
            switchSvc.applyResponse({ok: true, needsAuth: true, rulesLoaded: false,
                permanentLoaded: false, incoming: "", outgoing: ""});
            const serviceRow = root.findBy(saveView, item => item.objectName === "firewallService_https");
            const incomingPolicy = root.findBy(saveView, item => item.objectName === "firewallPolicy_incoming");
            const outgoingPolicy = root.findBy(saveView, item => item.objectName === "firewallPolicy_outgoing");
            const authRequired = serviceRow.detail === I18n.t("firewall.authorization_required")
                && incomingPolicy.text === serviceRow.detail && outgoingPolicy.text === serviceRow.detail;
            switchSvc.loading = true;
            const checking = serviceRow.detail === I18n.t("firewall.loading")
                && incomingPolicy.text === serviceRow.detail && outgoingPolicy.text === serviceRow.detail;
            switchSvc.loading = false;
            switchSvc.needsAuth = false;
            const readUnavailable = serviceRow.detail === I18n.t("firewall.rules_unavailable")
                && incomingPolicy.text === serviceRow.detail && outgoingPolicy.text === serviceRow.detail;
            switchSvc.applyResponse({ok: true, rulesLoaded: true, needsAuth: false,
                incoming: "deny", outgoing: "allow"});
            const loadedPolicies = incomingPolicy.text === I18n.t("firewall.policy_deny")
                && outgoingPolicy.text === I18n.t("firewall.policy_allow")
                && serviceRow.detail === I18n.t("firewall.allowed");
            // One authorization prompt at a time: while the read of the permissive domains of SELinux waits for
            // its authorization (the window sets the flag) nothing of the firewall can be changed, and a change
            // that was waiting for confirmation is dropped.
            confirmView.pendingConfirmation = null;
            const permissiveFreeBefore = confirmView.canMutateNow && confirmView.readyToMutate;
            confirmView.armConfirmation({kind: "port", port: "8080", protocol: "tcp"});
            const permissiveWasArmed = confirmView.confirming;
            confirmView.permissiveBusy = true;
            const permissiveDropped = !confirmView.confirming && !confirmView.canMutateNow
                && !confirmView.readyToMutate && !confirmView.rulesEditable;
            confirmView.armConfirmation({kind: "port", port: "8080", protocol: "tcp"});
            const permissiveNoArm = !confirmView.confirming;
            confirmView.permissiveBusy = false;
            const permissiveFreeAfter = confirmView.canMutateNow && confirmView.readyToMutate;
            confirmView.pendingConfirmation = null;
            // The same while another service of the window holds a prompt (the SELinux service, the contexts,
            // the terminal that installs a package: the window sets `windowWorking`), and the terminal that
            // installs firewalld (it asks for the sudo password) waits for both.
            confirmView.armConfirmation({kind: "port", port: "8080", protocol: "tcp"});
            const windowWasArmed = confirmView.confirming;
            const terminalFree = !confirmView.terminalBlocked;
            confirmView.windowWorking = true;
            const windowDropped = !confirmView.confirming && !confirmView.canMutateNow
                && !confirmView.readyToMutate && !confirmView.rulesEditable && confirmView.terminalBlocked;
            confirmView.armConfirmation({kind: "port", port: "8080", protocol: "tcp"});
            const windowNoArm = !confirmView.confirming;
            confirmView.windowWorking = false;
            confirmView.permissiveBusy = true;
            const readBlocksTerminal = confirmView.terminalBlocked;
            confirmView.permissiveBusy = false;
            const windowFreeAfter = confirmView.canMutateNow && confirmView.readyToMutate
                && !confirmView.terminalBlocked;
            confirmView.pendingConfirmation = null;
            const permissiveHolds = permissiveFreeBefore && permissiveWasArmed && permissiveDropped
                && permissiveNoArm && permissiveFreeAfter && windowWasArmed && terminalFree && windowDropped
                && windowNoArm && readBlocksTerminal && windowFreeAfter;
            // Without an engine, the card of the missing package and the page wait for the same prompt: the
            // person reads the reason once (the card's button still waits).
            function waitNotices(item) {
                let count = item.visible && item.text === I18n.t("security.authorization_wait") ? 1 : 0;
                for (let i = 0; i < (item.children || []).length; i++) count += waitNotices(item.children[i]);
                return count;
            }
            mockSvc.backend = "none";
            mockSvc.canOpenTerminal = true;
            const noticeIdle = waitNotices(confirmView) === 0;
            confirmView.windowWorking = true;
            const noticeWindow = waitNotices(confirmView) === 1 && confirmView.terminalBlocked;
            confirmView.windowWorking = false;
            confirmView.permissiveBusy = true;
            const noticeRead = waitNotices(confirmView) === 1 && confirmView.terminalBlocked;
            confirmView.permissiveBusy = false;
            const noticeAfter = waitNotices(confirmView) === 0;
            mockSvc.canOpenTerminal = false;
            mockSvc.backend = "ufw";
            const waitNoticeOnce = noticeIdle && noticeWindow && noticeRead && noticeAfter;
            const checks = [
                permissiveHolds, waitNoticeOnce, authRequired, checking, readUnavailable, loadedPolicies,
                unknownPermanentDefaultsRuntime, saveVisibleWithoutAdvanced, permanentDisabled, permanentSelectionBlocked,
                permanentConfirmationBlocked, runtimeStillAvailable, permanentRevoked,
                runtimeDefault, permanentSent, removeDefaultsRuntime, permanentRemoved, diffVisible,
                helperRestricted, saveArmed, saveCanceled, saveCanceledCannotRun, saveConfirmedOnce, saveBlocked,
                boundedActivity, shortScreenActivity, activityKeepsScroll, truncationVisible, failuresClearActivity,
                scoped, opened, noOptimisticState, removed, staleOpen, staleClose, protectedRule, unloaded, invalidZone,
                zoneArmed, zoneConfirmed, zonesRefused, closedZoneStillArmed, unknownZoneTold, tabsExist, connectionIsPlain, logIsPlain, activityRequested, staleLogsCleared,
                svc.validPortInput("8080"),
                svc.validPortInput("8000-8010"),
                svc.validPortInput("8000:8010"),
                !svc.validPortInput("0"),
                !svc.validPortInput("65536"),
                !svc.validPortInput("90-80"),
                !svc.validPortInput("80;id"),
                view.implicitHeight > 0,
                view.subtitleText === I18n.t("firewall.rule_added"),
                Boolean(statusRow && confirmCard && confirmText && confirmButtons
                    && cancelBtn && confirmBtn && allowInBtn && denyOutBtn && removeBtn),
                allowIncomingRefused,
                allowIncomingNotArmed,
                noDisableSwitch,
                noDisableArmed,
                disableKindRejected,
                noDisableAction,
                policyArmed,
                policyCanceled,
                riskWarned,
                riskBlocksConfirm,
                riskAcknowledgedEnablesConfirm,
                riskCanBeUndone,
                riskAskedAgain,
                policyConfirmed,
                removeArmed,
                removeCanceled,
                removeConfirmed,
                portAdded,
                portKeptUntilSuccess,
                serviceAdded,
                inactiveOffersActivation,
                inactiveBlocksWrite,
                activateAsksFirst,
                activateStartUnit,
                activateCanceled,
                activateDispatches,
                activateHiddenWhenActive,
                detailHiddenWithoutFailure,
                detailShownOnFailure,
                causeTranslatedBeforeDetail,
                causeShownAlone,
                detailHiddenWhileBusy,
                detailHiddenWhenEmpty,
                previewShown,
                previewCleared,
                previewBlocksConfirmUntilLoaded,
                previewArgsMatchRun,
                previewMatchGuard,
                serviceKeepsCauseApart,
                serviceIgnoresNonTextCause,
                failureDetailBeforeInvalid,
                invalidPortRejected,
                invalidPortClearsCause,
                failRequestClearsCause,
                authRetryOffersOriginalRequest,
                successfulPortClearsField,
                loadRulesBehaviour
            ];
            if (!checks.every(Boolean)) {
                console.error("FIREWALL_QML_FAILED", JSON.stringify(checks));
                Qt.exit(1);
                return;
            }
            console.log("FIREWALL_QML_OK");
            Qt.quit();
        }
    }
}
""", encoding="utf-8")
            env = {
                **os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory,
            }
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("FIREWALL_QML_OK", output)
            for err in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(err, output)


class FirewallScrollTests(unittest.TestCase):
    def test_firewall_window_keeps_scroll_and_bounds_activity_on_short_screens(self):
        # PanelWindow no arranca sin Wayland: solo se comprueba el cableado; el
        # comportamiento se prueba con StableFlickable y FirewallView en quickshell.
        window_qml = (ROOT / "shell/core/SecurityWindowBody.qml").read_text(encoding="utf-8")
        self.assertRegex(window_qml, r"StableFlickable \{\s*id: scroller")
        bound = re.search(r"activityMaxHeight:([^\n]*)", window_qml)
        self.assertIsNotNone(bound)
        # Ligar el máximo a scroller/frame crearía un ciclo con firewallView.implicitHeight.
        self.assertNotRegex(bound.group(1), r"\b(?:scroller|frame|firewallView)\.")

    @unittest.skipUnless(QS, "quickshell requerido para probar StableFlickable")
    def test_stable_flickable_restores_position_after_content_shrinks(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (base / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (base / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.ui

ShellRoot {
    id: root
    property real tall: 2000
    StableFlickable {
        id: flick
        width: 200; height: 300
        contentWidth: width
        contentHeight: root.tall
    }
    Timer {
        interval: 20
        running: true
        repeat: false
        onTriggered: root.check()
    }
    function check(): void {
        flick.contentY = 900;
        const scrolled = flick.contentY === 900;
        root.tall = 400;
        const clamped = flick.contentY === 100;
        root.tall = 2000;
        const restored = flick.contentY === 900;
        root.tall = 1000;
        root.tall = 2000;
        const kept = flick.contentY === 900;
        flick.contentY = 50;
        root.tall = 300;
        root.tall = 2000;
        const userChoice = flick.contentY === 50;
        const checks = [scrolled, clamped, restored, kept, userChoice];
        if (!checks.every(Boolean)) {
            console.error("STABLE_FLICKABLE_FAILED", JSON.stringify(checks));
            Qt.exit(1);
            return;
        }
        console.log("STABLE_FLICKABLE_OK");
        Qt.quit();
    }
}
""", encoding="utf-8")
            env = {
                **os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory,
            }
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("STABLE_FLICKABLE_OK", output)
            for err in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(err, output)
