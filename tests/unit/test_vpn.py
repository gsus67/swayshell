import errno
import json
import os
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from tests.unit.probe_process import run_in_group

from swayshell import vpn
from swayshell.config import load_json, validate_config
from swayshell.manifest import discover
from swayshell.resolve import resolve

UUID = "01234567-89ab-cdef-0123-456789abcdef"
OTHER_UUID = "fedcba98-7654-3210-fedc-ba9876543210"


def captured(outcomes):
    """Side effect for _nmcli or _run_nmcli: as with subprocess, there is no stdout unless it was asked for."""
    pending = iter(outcomes)

    def command(*_, capture=False, **__):
        outcome = next(pending)
        if isinstance(outcome, BaseException):
            raise outcome
        if isinstance(outcome, subprocess.CompletedProcess):
            return subprocess.CompletedProcess(outcome.args, outcome.returncode,
                                               outcome.stdout if capture else None)
        return outcome if capture else None

    return command


def add_counter(sys_net, device, value):
    statistics = sys_net / device / "statistics"
    statistics.mkdir(parents=True, exist_ok=True)
    (statistics / "rx_bytes").write_text(value, encoding="ascii")


class VpnTests(unittest.TestCase):
    def test_active_tunnel_is_connected_only_after_receiving_traffic(self):
        output = (
            "Up:wireguard:wg0\n"
            "Silent:wireguard:wg1\n"
            "Gone:wireguard:wg2\n"
            "Garbled:wireguard:wg3\n"
            "Off:wireguard:\n"
            "Dashes:wireguard:--\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            sys_net = Path(directory)
            add_counter(sys_net, "wg0", "92\n")
            add_counter(sys_net, "wg1", "0\n")
            add_counter(sys_net, "wg3", "not a number\n")
            # Counters of an unassigned profile must never make it look connected.
            add_counter(sys_net, "--", "92\n")
            with patch.object(vpn, "SYS_NET", sys_net):
                tunnels = vpn.parse_connections(output)
        self.assertEqual(
            [(tunnel["name"], tunnel["active"], tunnel["connected"]) for tunnel in tunnels],
            [("Up", True, True), ("Silent", True, False), ("Gone", True, False),
             ("Garbled", True, False), ("Off", False, False), ("Dashes", False, False)],
        )

    def test_malicious_device_names_are_never_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sys_net = root / "net"
            # Every rejected name below would reach a positive counter if it were used as a path.
            for target in ("wg0", "wg 0", "wg\t0", "wg0:1", "x" * 16, "é" * 8):
                add_counter(sys_net, target, "100\n")
            add_counter(sys_net, ".", "100\n")
            add_counter(root, ".", "100\n")
            add_counter(root, "evil", "100\n")
            names = (".", "..", "../evil", str(root / "evil"), "wg0/../../evil", "wg 0", "wg\t0",
                     "x" * 16, "é" * 8)
            with patch.object(vpn, "SYS_NET", sys_net):
                self.assertTrue(vpn.received_traffic("wg0"))
                for name in (*names, "", "wg0:1", "wg0\n", "wg0\x00", "wg0\udcff"):
                    with self.subTest(name=name):
                        self.assertFalse(vpn.received_traffic(name))
                for name in names:
                    with self.subTest(row=name):
                        tunnel, = vpn.parse_connections(f"Office:wireguard:{name}\n")
                        self.assertFalse(tunnel["connected"])

    def test_every_kernel_interface_name_is_read(self):
        names = ("wg@casa", "wg-casa#1", "wg(1)", "wg%d,v6", "...", "x" * 15, "é" * 7 + "x")
        with tempfile.TemporaryDirectory() as directory:
            sys_net = Path(directory)
            for name in names:
                add_counter(sys_net, name, "92\n")
            with patch.object(vpn, "SYS_NET", sys_net):
                for name in names:
                    with self.subTest(name=name):
                        tunnel, = vpn.parse_connections(f"Office:wireguard:{name}\n")
                        self.assertTrue(tunnel["connected"])

    def test_snapshot_separates_raised_profile_from_working_tunnel(self):
        for connected in (False, True):
            tunnels = [{"name": "Office", "active": True, "connected": connected, "actionable": True}]
            with self.subTest(connected=connected), \
                    patch.object(vpn, "executable", return_value=True), \
                    patch.object(vpn, "wireguard_supported", return_value=True), \
                    patch.object(vpn, "list_connections", return_value=tunnels):
                result = vpn.snapshot(["list"])
                self.assertIs(result["active"], True)
                self.assertIs(result["connected"], connected)

    def test_parse_wireguard_profiles_and_escaped_fields(self):
        output = (
            "Office\\: West\\\\East:wireguard:wg0\n"
            "Casa:wireguard:\n"
            "Lab:wireguard:--\n"
            "Lab:802-3-ethernet:eth0\n"
            "Classic VPN:vpn:tun0\n"
            "Broken:wireguard\n"
            "Malformed:wireguard:unexpected:field\n"
        )
        with tempfile.TemporaryDirectory() as directory, patch.object(vpn, "SYS_NET", Path(directory)):
            self.assertEqual(vpn.parse_connections(output), [
                {"name": r"Office: West\East", "kind": "wireguard", "active": True, "connected": False,
                 "actionable": True},
                {"name": "Casa", "kind": "wireguard", "active": False, "connected": False, "actionable": True},
                {"name": "Lab", "kind": "wireguard", "active": False, "connected": False, "actionable": False},
            ])

    def test_name_validation_and_argv(self):
        for name in ("", " ", "\nwg0", "wg0\r", "wg\x00", "wg\u2028more", "é" * 128, "x" * 256):
            with self.subTest(name=name), patch.object(vpn, "_run_nmcli") as command:
                with self.assertRaisesRegex(vpn.VpnError, "vpn.invalid_name"):
                    vpn.set_connection("up", name)
                command.assert_not_called()
        name = "--Office: túnel; $(true)"
        self.assertTrue(vpn.valid_name(name))
        self.assertTrue(vpn.valid_name("x" * 255))
        with patch.object(vpn, "_run_nmcli", side_effect=captured(["wireguard\n", None, None])) as command:
            vpn.set_connection("down", name)
        self.assertEqual(command.call_args_list[1].args,
                         ("--wait", "15", "connection", "down", "id", name))

    def test_user_choice_is_remembered_as_autoconnect(self):
        for action, autoconnect in (("up", "yes"), ("down", "no")):
            with self.subTest(action=action), \
                    patch.object(vpn, "_run_nmcli",
                                 side_effect=captured(["wireguard\n", None, None])) as command:
                vpn.set_connection(action, "Office")
            self.assertEqual([call.args for call in command.call_args_list[1:]], [
                ("--wait", "15", "connection", action, "id", "Office"),
                ("connection", "modify", "id", "Office", "connection.autoconnect", autoconnect),
            ])

    def test_failed_action_is_not_remembered(self):
        with (patch.object(vpn, "_run_nmcli",
                           side_effect=captured(["wireguard\n", vpn.VpnError("vpn.action_failed")])) as command,
              self.assertRaisesRegex(vpn.VpnError, "vpn.action_failed")):
            vpn.set_connection("up", "Office")
        self.assertEqual(command.call_count, 2)

    def test_turning_off_an_inactive_tunnel_is_remembered(self):
        off = [{"name": "Office", "active": False, "connected": False, "actionable": True}]
        on = [{"name": "Office", "active": True, "connected": True, "actionable": True}]
        modify = ("connection", "modify", "id", "Office", "connection.autoconnect", "no")
        for tunnels, fails in ((off, False), (on, True)):
            with self.subTest(fails=fails), \
                    patch.object(vpn, "list_connections", return_value=tunnels), \
                    patch.object(vpn, "_run_nmcli", side_effect=captured([
                        "wireguard\n", vpn.VpnError("vpn.action_failed"), None,
                    ])) as command:
                if fails:
                    with self.assertRaisesRegex(vpn.VpnError, "vpn.action_failed"):
                        vpn.set_connection("down", "Office")
                else:
                    vpn.set_connection("down", "Office")
                self.assertEqual(command.call_args_list[-1].args, modify)

    def test_failed_reread_keeps_the_error_of_a_failed_turn_off(self):
        with (patch.object(vpn, "list_connections", side_effect=vpn.VpnError("vpn.list_failed")),
              patch.object(vpn, "_run_nmcli", side_effect=captured([
                  "wireguard\n", vpn.VpnError("vpn.action_failed"), None,
              ])),
              self.assertRaisesRegex(vpn.VpnError, "vpn.action_failed")):
            vpn.set_connection("down", "Office")

    def test_failed_save_is_reported_as_such(self):
        # The last case: "down" fails and saving the choice fails too.
        for action, down_code in (("up", 0), ("down", 0), ("down", 1)):
            def nmcli(*arguments, capture=False, down_code=down_code, **_):
                code = 0
                if arguments[:2] == ("connection", "modify"):
                    code = 1
                elif arguments[2:4] == ("connection", "down"):
                    code = down_code
                return subprocess.CompletedProcess(arguments, code, "wireguard\n" if capture else None)

            with (self.subTest(action=action, down_code=down_code),
                  patch.object(vpn, "_nmcli", side_effect=nmcli),
                  self.assertRaisesRegex(vpn.VpnError, "vpn.remember_failed")):
                vpn.set_connection(action, "Office")

    def test_failed_reread_after_an_action_hides_the_stale_state(self):
        old = [{"name": "Office", "active": True, "connected": True, "actionable": True}]
        # The failure of the action, if there is one, matters more than the one of the reread.
        for arguments, action, failure, message in (
            (["down", "Office"], "set_connection", None, "vpn.list_failed"),
            (["down", "Office"], "set_connection", "vpn.action_failed", "vpn.action_failed"),
            (["down", "Office"], "set_connection", "vpn.remember_failed", "vpn.remember_failed"),
            (["import", "/nonexistent/wg0.conf"], "import_config", "vpn.import_failed", "vpn.import_failed"),
        ):
            with self.subTest(arguments=arguments, failure=failure), \
                    patch.object(vpn, "executable", return_value=True), \
                    patch.object(vpn, "wireguard_supported", return_value=True), \
                    patch.object(vpn, "list_connections", side_effect=[old, vpn.VpnError("vpn.list_failed")]), \
                    patch.object(vpn, action, side_effect=failure and vpn.VpnError(failure)):
                result = vpn.snapshot(arguments)
                self.assertEqual(result["message"], message)
                self.assertEqual(result["tunnels"], [])
                self.assertIsNone(result["active"])
                self.assertIsNone(result["connected"])

    def test_import_output_identifies_the_profile_to_keep_off(self):
        uuid = "0b9d6f0e-1c2a-4b3c-8d4e-5f6a7b8c9d0e"
        import_descriptor = vpn._import_descriptor
        # "missing" bytes: the file shrank after its size was checked.
        for modify_code, down_code, missing, message in (
            (0, 0, 0, ""), (1, 0, 0, "vpn.remember_failed"), (1, 4, 0, "vpn.remember_failed"),
            (0, 0, 1, "vpn.import_failed"), (1, 0, 1, "vpn.import_failed vpn.remember_failed"),
            (1, 4, 1, "vpn.import_failed vpn.remember_failed"),
        ):
            commands = []

            def nmcli(*arguments, capture=False, commands=commands, modify_code=modify_code,
                      down_code=down_code, **_):
                commands.append(arguments)
                output, code = "", 0
                if arguments[:2] == ("connection", "import"):
                    Path(arguments[-1]).read_bytes()
                    output = f"Connection 'wg0' ({uuid}) successfully added.\n"
                elif arguments[:2] == ("connection", "modify"):
                    code = modify_code
                elif arguments[2:4] == ("connection", "down"):
                    code = down_code
                elif arguments[-2:] == ("connection", "show"):
                    # NetworkManager activates an imported profile at once, until "down".
                    imported = any(command[:2] == ("connection", "import") for command in commands)
                    down = not down_code and any(command[2:4] == ("connection", "down") for command in commands)
                    output = f"wg0:wireguard:{'' if down else 'wg0'}\n" if imported else ""
                return subprocess.CompletedProcess(arguments, code, output if capture else None)

            def shrunk(descriptor, size, alias, *, missing=missing):
                return import_descriptor(descriptor, size + missing, alias)

            with self.subTest(modify_code=modify_code, down_code=down_code, missing=missing), \
                    tempfile.TemporaryDirectory() as directory, \
                    patch.object(vpn, "_import_descriptor", side_effect=shrunk), \
                    patch.object(vpn, "SYS_NET", Path(directory)), \
                    patch.object(vpn, "executable", return_value=True), \
                    patch.object(vpn, "wireguard_supported", return_value=True), \
                    patch.object(vpn, "_nmcli", side_effect=nmcli):
                source = Path(directory) / "wg0.conf"
                source.write_bytes(b"[Interface]\n")
                result = vpn.snapshot(["import", str(source)])
                self.assertIn(("connection", "modify", "uuid", uuid, "connection.autoconnect", "no"), commands)
                # A failed save must not leave the tunnel connected: "down" is still attempted.
                self.assertIn(("--wait", "15", "connection", "down", "uuid", uuid), commands)
                self.assertEqual(result["message"], message)
                active = bool(down_code)
                # The new interface has received nothing: raised at most, never connected.
                self.assertEqual(result["tunnels"],
                                 [{"name": "wg0", "kind": "wireguard", "active": active, "connected": False, "actionable": True}])
                self.assertIs(result["active"], active)
                self.assertIs(result["connected"], False)

    def test_imported_profile_left_connected_is_reported(self):
        uuid = "0b9d6f0e-1c2a-4b3c-8d4e-5f6a7b8c9d0e"
        read = ("-t", "-g", "UUID", "connection", "show", "--active")
        import_descriptor = vpn._import_descriptor
        # "down" fails: what counts is whether the new profile is still active.
        # "missing" bytes: the file shrank, and a profile left connected matters more than the failed import.
        both = "vpn.action_failed vpn.remember_failed"
        for active, read_code, missing, modify_code, message in (
            (True, 0, 0, 0, "vpn.action_failed"), (False, 0, 0, 0, ""),
            (False, 1, 0, 0, "vpn.action_failed"), (True, 0, 1, 0, "vpn.import_failed vpn.action_failed"),
            (False, 0, 1, 0, "vpn.import_failed"), (True, 0, 0, 1, both),
            (True, 0, 1, 1, f"vpn.import_failed {both}"),
        ):
            def nmcli(*arguments, capture=False, active=active, read_code=read_code,
                      modify_code=modify_code, **_):
                output, code = "", 0
                if arguments[:2] == ("connection", "import"):
                    Path(arguments[-1]).read_bytes()
                    output = f"Connection 'wg0' ({uuid}) successfully added.\n"
                elif arguments[:2] == ("connection", "modify"):
                    code = modify_code
                elif arguments[2:4] == ("connection", "down"):
                    code = 4
                elif arguments == read:
                    output, code = f"{uuid}\n" if active else "", read_code
                elif arguments[-2:] == ("connection", "show"):
                    output = f"wg0:wireguard:{'wg0' if active else ''}\n"
                return subprocess.CompletedProcess(arguments, code, output if capture else None)

            def shrunk(descriptor, size, alias, *, missing=missing):
                return import_descriptor(descriptor, size + missing, alias)

            with self.subTest(active=active, read_code=read_code, missing=missing, modify_code=modify_code), \
                    tempfile.TemporaryDirectory() as directory, \
                    patch.object(vpn, "_import_descriptor", side_effect=shrunk), \
                    patch.object(vpn, "SYS_NET", Path(directory)), \
                    patch.object(vpn, "executable", return_value=True), \
                    patch.object(vpn, "wireguard_supported", return_value=True), \
                    patch.object(vpn, "_nmcli", side_effect=nmcli):
                source = Path(directory) / "wg0.conf"
                source.write_bytes(b"[Interface]\n")
                result = vpn.snapshot(["import", str(source)])
                self.assertEqual(result["message"], message)
                self.assertIs(result["active"], active)

    def test_errors_after_an_action_show_the_real_state(self):
        old = [{"name": "Office", "active": True, "connected": True, "actionable": True}]
        new = [{"name": "Office", "active": False, "connected": False, "actionable": True}]
        for message in ("vpn.remember_failed", "vpn.action_failed"):
            with self.subTest(message=message), \
                    patch.object(vpn, "executable", return_value=True), \
                    patch.object(vpn, "wireguard_supported", return_value=True), \
                    patch.object(vpn, "list_connections", side_effect=[old, new]), \
                    patch.object(vpn, "set_connection", side_effect=vpn.VpnError(message)):
                result = vpn.snapshot(["down", "Office"])
                self.assertEqual(result["message"], message)
                self.assertEqual(result["tunnels"], new)
                self.assertIs(result["active"], False)
                self.assertIs(result["connected"], False)

    def test_imported_profile_stays_off_until_the_user_turns_it_on(self):
        uuid = "0b9d6f0e-1c2a-4b3c-8d4e-5f6a7b8c9d0e"
        added = f"Connection 'wg0' ({uuid}) successfully added.\n"
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "wg0.conf"
            source.write_bytes(b"[Interface]\n")
            # "down" fails when NetworkManager has not activated the new profile.
            for down in (None, vpn.VpnError("vpn.action_failed")):
                with self.subTest(down=down), \
                        patch.object(vpn, "_import_descriptor", return_value=added), \
                        patch.object(vpn, "_run_nmcli", side_effect=captured([None, down, ""])) as command:
                    vpn.import_config(str(source))
                    self.assertEqual([call.args for call in command.call_args_list], [
                        ("connection", "modify", "uuid", uuid, "connection.autoconnect", "no"),
                        ("--wait", "15", "connection", "down", "uuid", uuid),
                        *([("-t", "-g", "UUID", "connection", "show", "--active")] if down else []),
                    ])
            # A UUID alone does not prove the import: only nmcli's success line does.
            for output in ("unexpected\n", f"Error: {uuid} unknown\n", f"Error: connection ({uuid}) unknown.\n"):
                with self.subTest(output=output), \
                        patch.object(vpn, "_import_descriptor", return_value=output), \
                        patch.object(vpn, "_run_nmcli") as command:
                    with self.assertRaisesRegex(vpn.VpnError, "vpn.remember_failed"):
                        vpn.import_config(str(source))
                    command.assert_not_called()

    def test_action_rechecks_connection_type(self):
        # Exactly the type, once: not one that merely contains it.
        for kind in ("802-3-ethernet\n", "x-wireguard\n", "wireguard-x\n", "wireguard\nwireguard\n", ""):
            with self.subTest(kind=kind), \
                    patch.object(vpn, "_run_nmcli", side_effect=captured([kind, None, None])) as command:
                with self.assertRaisesRegex(vpn.VpnError, "vpn.action_failed"):
                    vpn.set_connection("up", "Office")
                self.assertEqual(command.call_count, 1)

    def test_unknown_action_runs_nothing(self):
        for action in ("reload", "clone", "modify", "", "DELETE"):
            with self.subTest(action=action), patch.object(vpn, "_run_nmcli") as command:
                with self.assertRaisesRegex(vpn.VpnError, "vpn.invalid_name"):
                    vpn.set_connection(action, "Office")
                command.assert_not_called()

    def test_nmcli_output_is_read_only_when_captured(self):
        def run(argv, stdout, timeout=None, **_):
            self.assertEqual(timeout, 18)
            return subprocess.CompletedProcess(argv, 0, "text\n" if stdout == subprocess.PIPE else None)

        with patch.object(vpn.subprocess, "run", side_effect=run):
            self.assertEqual(vpn._run_nmcli("general", failure="vpn.list_failed", capture=True), "text\n")
            self.assertIsNone(vpn._run_nmcli("general", failure="vpn.list_failed"))

    def test_delete_runs_exact_commands(self):
        name = "--Office: túnel; $(true)"
        with patch.object(vpn, "_run_nmcli",
                          side_effect=captured([f"{UUID}\n", "wireguard\n", None])) as command:
            vpn.set_connection("delete", name)
        self.assertEqual(
            [call.args for call in command.call_args_list],
            [("-t", "-g", "connection.uuid", "connection", "show", "id", name),
             ("-t", "-g", "connection.type", "connection", "show", "uuid", UUID),
             ("--wait", "15", "connection", "delete", "uuid", UUID)],
        )
        self.assertEqual({call.kwargs["failure"] for call in command.call_args_list}, {"vpn.delete_failed"})

    def test_delete_rejects_invalid_name_ambiguous_profile_and_other_types(self):
        for name in ("", " ", "wg0\n", "wg\x00", "x" * 256):
            with self.subTest(name=name), patch.object(vpn, "_run_nmcli") as command:
                with self.assertRaisesRegex(vpn.VpnError, "vpn.invalid_name"):
                    vpn.set_connection("delete", name)
                command.assert_not_called()
        groups = (8, 4, 4, 4, 12)
        # Each group has its exact length: one digit less or more is not a UUID.
        misshapen = [
            ["-".join("0" * (size + (change if index == group else 0)) for index, size in enumerate(groups)) + "\n"]
            for group in range(len(groups)) for change in (-1, 1)
        ]
        for outputs in (
            *misshapen, [f"{UUID.upper()}\n"],
            [""], ["--help\n"], [f"{UUID}\n{OTHER_UUID}\n"],
            # The whole line must be the UUID, and the type exactly "wireguard".
            [f"{UUID} extra\n"], [f"extra {UUID}\n"],
            # 36 characters of the right alphabet are not enough: the groups are 8-4-4-4-12.
            ["-" * 36 + "\n"], ["0" * 36 + "\n"], ["0123456-789ab-cdef-0123-456789abcdef\n"],
            [f"{UUID}\n", "802-3-ethernet\n"], [f"{UUID}\n", "x-wireguard\n"],
            [f"{UUID}\n", "wireguard-x\n"], [f"{UUID}\n", "wireguard\nwireguard\n"],
        ):
            with self.subTest(outputs=outputs), \
                    patch.object(vpn, "_run_nmcli", side_effect=captured(outputs)) as command:
                with self.assertRaisesRegex(vpn.VpnError, "vpn.delete_failed"):
                    vpn.set_connection("delete", "Office")
                self.assertEqual(command.call_count, len(outputs))

    def test_delete_reports_nmcli_errors_while_the_profile_remains(self):
        shown = [subprocess.CompletedProcess([], 0, f"{UUID}\n"),
                 subprocess.CompletedProcess([], 0, "wireguard\n")]
        remaining = subprocess.CompletedProcess([], 0, f"{OTHER_UUID}\n{UUID}\n")
        for outcome, message in (
            (subprocess.CompletedProcess([], 1), "vpn.delete_failed"),
            (subprocess.CompletedProcess([], 8), "vpn.daemon_unavailable"),
            (subprocess.TimeoutExpired("nmcli", 18), "vpn.delete_failed"),
            (FileNotFoundError(), "vpn.nmcli_missing"),
        ):
            # An unreadable list proves nothing: the failure of the deletion stands.
            for reread in (remaining, subprocess.CompletedProcess([], 8, "")):
                with (self.subTest(message=message, reread=reread.returncode),
                      patch.object(vpn, "_nmcli", side_effect=captured([*shown, outcome, reread])),
                      self.assertRaisesRegex(vpn.VpnError, message)):
                    vpn.set_connection("delete", "Office")

    def test_delete_succeeds_when_the_profile_is_gone_despite_the_failure(self):
        for outcome in (subprocess.CompletedProcess([], 1), subprocess.TimeoutExpired("nmcli", 18)):
            for left in ("", f"{OTHER_UUID}\n"):
                outputs = [subprocess.CompletedProcess([], 0, f"{UUID}\n"),
                           subprocess.CompletedProcess([], 0, "wireguard\n"),
                           outcome, subprocess.CompletedProcess([], 0, left)]
                with self.subTest(outcome=outcome, left=left), \
                        patch.object(vpn, "_nmcli", side_effect=captured(outputs)) as command:
                    vpn.set_connection("delete", "Office")
                    self.assertEqual(command.call_args.args, ("-t", "-g", "UUID", "connection", "show"))

    def test_snapshot_deletes_only_inactive_unambiguous_tunnels(self):
        def tunnel(active=False, actionable=True):
            return {"name": "Office", "active": active, "connected": False, "actionable": actionable}

        with patch.object(vpn, "executable", return_value=True), \
                patch.object(vpn, "wireguard_supported", return_value=True):
            with patch.object(vpn, "list_connections", side_effect=[[tunnel()], []]), \
                    patch.object(vpn, "set_connection") as delete:
                result = vpn.snapshot(["delete", "Office"])
            delete.assert_called_once_with("delete", "Office")
            self.assertEqual((result["tunnels"], result["message"]), ([], ""))
            for listed, name, message in (
                (tunnel(active=True), "Office", "vpn.delete_active"),
                (tunnel(actionable=False), "Office", "vpn.invalid_name"),
                (tunnel(), "Missing", "vpn.invalid_name"),
            ):
                with self.subTest(message=message, name=name), \
                        patch.object(vpn, "list_connections", return_value=[listed]), \
                        patch.object(vpn, "set_connection") as delete:
                    result = vpn.snapshot(["delete", name])
                    delete.assert_not_called()
                    self.assertEqual((result["tunnels"], result["message"]), ([listed], message))

    def test_import_rejects_invalid_file_types_and_size(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            regular = root / "wg0.conf"
            regular.write_bytes(b"[Interface]\n")
            (root / "link.conf").symlink_to(regular)
            (root / "parent").symlink_to(root, target_is_directory=True)
            (root / "dir.conf").mkdir()
            os.mkfifo(root / "fifo.conf")
            (root / "big.conf").write_bytes(b"x" * vpn.MAX_CONFIG_SIZE)
            (root / "wg0.txt").write_bytes(b"[Interface]\n")
            (root / "wg 0.conf").write_bytes(b"[Interface]\n")
            (root / "sub").mkdir()
            sources = (
                root / "link.conf", root / "parent/wg0.conf", root / "dir.conf",
                root / "fifo.conf", root / "big.conf", root / "missing.conf", root / "../wg0.conf",
                Path("wg0.conf"),
                # These exist: only the file name and the ".." checks reject them.
                root / "wg0.txt", root / "wg 0.conf", root / "sub/../wg0.conf",
            )
            for source in sources:
                with self.subTest(source=source), patch.object(vpn, "_run_nmcli") as command:
                    with self.assertRaisesRegex(vpn.VpnError, "vpn.invalid_file"):
                        vpn.import_config(str(source))
                    command.assert_not_called()

    def test_import_passes_only_bounded_descriptor_and_interface_filename(self):
        payload = b"x" * (vpn.MAX_CONFIG_SIZE - 1)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "wg0.conf"
            source.write_bytes(payload)
            aliases = []

            def receive(*args, failure, capture, descriptors=()):
                # The profiles that existed before the import are read first.
                if args[-2:] == ("connection", "show"):
                    return ""
                self.assertEqual(args[:-1], ("connection", "import", "type", "wireguard", "file"))
                self.assertEqual(failure, "vpn.import_failed")
                self.assertTrue(capture)
                alias = Path(args[-1])
                aliases.append(alias)
                self.assertEqual(alias.name, source.name)
                self.assertEqual(stat.S_IMODE(alias.parent.stat().st_mode), 0o700)
                self.assertTrue(stat.S_ISFIFO(os.fstat(descriptors[0]).st_mode))
                # A writer growing the selected file cannot pass extra data to nmcli.
                with source.open("ab") as file:
                    file.write(b"larger")
                self.assertEqual(alias.read_bytes(), payload)

            with patch.object(vpn, "_run_nmcli", side_effect=receive), \
                    patch.object(vpn, "_keep_off"):
                vpn.import_config(str(source))
            self.assertEqual(len(aliases), 1)
            self.assertFalse(aliases[0].parent.exists())

    def test_a_failed_import_turns_off_the_wireguard_profile_it_left(self):
        new = "0b9d6f0e-1c2a-4b3c-8d4e-5f6a7b8c9d0e"
        modify = ("connection", "modify", "uuid", new, "connection.autoconnect", "no")
        down = ("--wait", "15", "connection", "down", "uuid", new)
        # The import times out or fails after NetworkManager has added and activated the profile.
        for outcome, modify_code, message in (
            (subprocess.TimeoutExpired("nmcli", 18), 0, "vpn.import_failed"),
            (subprocess.CompletedProcess([], 3), 0, "vpn.import_failed"),
            (subprocess.TimeoutExpired("nmcli", 18), 1, "vpn.import_failed vpn.remember_failed"),
        ):
            commands = []

            def nmcli(*arguments, capture=False, commands=commands, outcome=outcome,
                      modify_code=modify_code, **_):
                commands.append(arguments)
                output, code = f"{UUID}:wireguard\n", 0
                if arguments[:2] == ("connection", "import"):
                    if isinstance(outcome, BaseException):
                        raise outcome
                    return outcome
                if arguments == modify:
                    code = modify_code
                elif any(command[:2] == ("connection", "import") for command in commands):
                    output += f"{new}:wireguard:wg0\n{OTHER_UUID}:802-3-ethernet:wg0\n"
                return subprocess.CompletedProcess(arguments, code, output if capture else None)

            with self.subTest(outcome=outcome, modify_code=modify_code), \
                    tempfile.TemporaryDirectory() as directory, \
                    patch.object(vpn, "_nmcli", side_effect=nmcli):
                source = Path(directory) / "wg0.conf"
                source.write_bytes(b"[Interface]\n")
                with self.assertRaisesRegex(vpn.VpnError, message):
                    vpn.import_config(str(source))
                # Only the new WireGuard profile is touched.
                self.assertEqual([command for command in commands
                                  if "modify" in command or "down" in command], [modify, down])

    def test_a_failed_import_leaves_the_profiles_of_other_programs_alone(self):
        new = "0b9d6f0e-1c2a-4b3c-8d4e-5f6a7b8c9d0e"
        # Another program adds WireGuard profiles while this import fails.
        for added, touched, message in (
            (((new, "wg0"), (OTHER_UUID, "Office")), [new, new], "vpn.import_failed"),
            (((OTHER_UUID, "Office"),), [], "vpn.import_failed"),
            # Two new ones with the imported name: neither can be told to be this import's.
            (((new, "wg0"), (OTHER_UUID, "wg0")), [], "vpn.import_failed vpn.action_failed"),
        ):
            commands = []

            def nmcli(*arguments, capture=False, commands=commands, added=added, **_):
                commands.append(arguments)
                output = ""
                if arguments[:2] == ("connection", "import"):
                    raise subprocess.TimeoutExpired("nmcli", 18)
                if arguments[-2:] == ("connection", "show") \
                        and any(command[:2] == ("connection", "import") for command in commands):
                    output = "".join(f"{uuid}:wireguard:{name}\n" for uuid, name in added)
                return subprocess.CompletedProcess(arguments, 0, output if capture else None)

            with self.subTest(added=added), \
                    tempfile.TemporaryDirectory() as directory, \
                    patch.object(vpn, "_nmcli", side_effect=nmcli):
                source = Path(directory) / "wg0.conf"
                source.write_bytes(b"[Interface]\n")
                with self.assertRaises(vpn.VpnError) as raised:
                    vpn.import_config(str(source))
                self.assertEqual(str(raised.exception), message)
                # The "modify" and the "down" of each profile touched.
                self.assertEqual([command[command.index("uuid") + 1] for command in commands
                                  if "modify" in command or "down" in command], touched)

    def test_a_failed_import_reports_a_profile_it_could_not_disconnect(self):
        new = "0b9d6f0e-1c2a-4b3c-8d4e-5f6a7b8c9d0e"
        # The import times out, "down" fails and the profile may or may not remain active.
        for modify_code, active, message in (
            (0, True, "vpn.import_failed vpn.action_failed"),
            (1, True, "vpn.import_failed vpn.action_failed vpn.remember_failed"),
            (0, False, "vpn.import_failed"), (1, False, "vpn.import_failed vpn.remember_failed"),
        ):
            commands = []

            def nmcli(*arguments, capture=False, commands=commands, modify_code=modify_code,
                      active=active, **_):
                commands.append(arguments)
                output, code = "", 0
                if arguments[:2] == ("connection", "import"):
                    raise subprocess.TimeoutExpired("nmcli", 18)
                if arguments[:2] == ("connection", "modify"):
                    code = modify_code
                elif arguments[2:4] == ("connection", "down"):
                    code = 4
                elif arguments[-1] == "--active":
                    output = f"{new}\n" if active else ""
                elif any(command[:2] == ("connection", "import") for command in commands):
                    output = f"{new}:wireguard:wg0\n"
                return subprocess.CompletedProcess(arguments, code, output if capture else None)

            with self.subTest(modify_code=modify_code, active=active), \
                    tempfile.TemporaryDirectory() as directory, \
                    patch.object(vpn, "_nmcli", side_effect=nmcli):
                source = Path(directory) / "wg0.conf"
                source.write_bytes(b"[Interface]\n")
                with self.assertRaises(vpn.VpnError) as raised:
                    vpn.import_config(str(source))
                self.assertEqual(str(raised.exception), message)

    def test_a_failed_import_reports_that_the_profiles_could_not_be_read(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(vpn, "_wireguard_uuids",
                             side_effect=[set(), vpn.VpnError("vpn.import_failed")]), \
                patch.object(vpn, "_nmcli", side_effect=subprocess.TimeoutExpired("nmcli", 18)):
            source = Path(directory) / "wg0.conf"
            source.write_bytes(b"[Interface]\n")
            with self.assertRaises(vpn.VpnError) as raised:
                vpn.import_config(str(source))
        self.assertEqual(str(raised.exception), "vpn.import_failed vpn.action_failed")

    def test_a_failed_import_keeps_its_cause_when_the_profiles_cannot_be_read(self):
        for failure, message in (
            (subprocess.CompletedProcess([], 8), "vpn.daemon_unavailable vpn.action_failed"),
            (FileNotFoundError(), "vpn.nmcli_missing vpn.action_failed"),
        ):
            # The list is read before the import; the import and the next read fail in the same way.
            answers = [subprocess.CompletedProcess([], 0, ""), failure, failure]
            with self.subTest(message=message), \
                    tempfile.TemporaryDirectory() as directory, \
                    patch.object(vpn, "_nmcli", side_effect=answers):
                source = Path(directory) / "wg0.conf"
                source.write_bytes(b"[Interface]\n")
                with self.assertRaises(vpn.VpnError) as raised:
                    vpn.import_config(str(source))
                self.assertEqual(str(raised.exception), message)

    def test_nmcli_dies_with_the_helper(self):
        with patch.object(vpn.subprocess, "run") as run:
            vpn._nmcli("general")
        self.assertTrue(callable(run.call_args.kwargs.get("preexec_fn")))

    def test_the_module_loads_as_the_script_the_panel_runs(self):
        code = "import runpy, sys; runpy.run_path(sys.argv[1], run_name='loaded')"
        result = subprocess.run([sys.executable, "-I", "-B", "-c", code,  # noqa: S603 - fixed argv, repository code
                                 str(ROOT / "lib/swayshell/vpn.py")],
                                check=False, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_vpn_files_pass_ruff(self):
        result = subprocess.run([shutil.which("ruff"), "check", "--no-cache",  # noqa: S603 - fixed argv
                                 "lib/swayshell/vpn.py", "tests/unit/test_vpn.py"],
                                check=False, capture_output=True, text=True, timeout=30, cwd=ROOT)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_import_copies_through_memory_where_the_file_cannot_be_spliced(self):
        payload = b"x" * (vpn.MAX_CONFIG_SIZE - 1)
        for number in (errno.EINVAL, errno.ENOSYS):
            with self.subTest(number=number), tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "wg0.conf"
                source.write_bytes(payload)
                received = []

                def receive(*args, received=received, source=source, **_):
                    if args[-2:] == ("connection", "show"):
                        return ""
                    with source.open("ab") as file:
                        file.write(b"larger")
                    received.append(Path(args[-1]).read_bytes())
                    return ""

                with patch.object(vpn, "_run_nmcli", side_effect=receive), \
                        patch.object(vpn.os, "splice", side_effect=OSError(number, "no splice")), \
                        patch.object(vpn, "_keep_off"):
                    vpn.import_config(str(source))
                self.assertEqual(received, [payload])

    def test_status_after_user_action_and_missing_dependencies(self):
        old = [{"name": "Office", "active": False, "connected": False, "actionable": True}]
        new = [{"name": "Office", "active": True, "connected": True, "actionable": True}]
        with patch.object(vpn, "executable", return_value=True), \
                patch.object(vpn, "wireguard_supported", return_value=True), \
                patch.object(vpn, "list_connections", side_effect=[old, old, new]), \
                patch.object(vpn, "set_connection") as toggle:
            self.assertIs(vpn.snapshot(["list"])["active"], False)
            toggle.assert_not_called()
            self.assertIs(vpn.snapshot(["up", "Office"])["active"], True)
            toggle.assert_called_once_with("up", "Office")
        with patch.object(vpn, "executable", side_effect=lambda path: path == vpn.FOOT), \
                patch.object(vpn, "list_connections") as listing:
            result = vpn.snapshot(["list"])
            self.assertIsNone(result["active"])
            self.assertIsNone(result["connected"])
            self.assertTrue(result["installable"])
            self.assertEqual(result["dependency"], "vpn.nmcli_missing")
            listing.assert_not_called()
        with patch.object(vpn, "executable", side_effect=lambda path: path != vpn.WG), \
                patch.object(vpn, "wireguard_supported", return_value=True), \
                patch.object(vpn, "list_connections", return_value=old):
            result = vpn.snapshot(["list"])
            self.assertEqual(result["tunnels"], old)
            self.assertEqual(result["dependency"], "vpn.tools_missing")

    def test_manifest_lists_vpn_disabled_and_can_activate_it(self):
        modules, errors = discover(ROOT / "shell/modules", official_roots=(ROOT / "shell/modules",))
        self.assertNotIn("vpn", errors)
        self.assertFalse(modules["vpn"]["defaultEnabled"])
        self.assertTrue(modules["vpn"]["network"])
        config = validate_config(load_json(ROOT / "config/config.default.json"))
        self.assertEqual(config["modules"]["vpn"], {"enabled": False})
        runtime, report = resolve(config, modules, errors, {})
        self.assertNotIn("vpn", runtime["modules"])
        self.assertEqual(next(entry["status"] for entry in report if entry["id"] == "vpn"), "disabled")
        config["modules"]["vpn"]["enabled"] = True
        runtime, _ = resolve(config, modules, errors, {})
        self.assertEqual(runtime["modules"]["vpn"]["section"], "right")

    def test_install_requires_floating_terminal_and_confirmation(self):
        entrypoint = runpy.run_path(str(ROOT / "shell/modules/startmenu/maintenance.py"))["main"]
        context = ("/usr/bin/dnf5", ("fedora", "updates"))
        command = ["/usr/bin/sudo", "--", context[0], "install", "--", "wireguard-tools", "NetworkManager"]
        protected = [*command[:2], "/usr/bin/env", "--ignore-signal=HUP,INT,TERM,PIPE", *command[2:]]
        args = ["en", "install-component", "wireguard"]
        with (
            patch.dict(entrypoint.__globals__, {
                "has_foot_parent": lambda: True,
                "package_context": lambda _: context,
                "available": lambda path: path == "/usr/bin/sudo",
            }),
            patch.object(vpn, "wireguard_supported", return_value=False),
            patch.dict(entrypoint.__globals__, {"package_command": unittest.mock.Mock(return_value=command)}),
            patch("os.geteuid", return_value=1000),
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.print") as output,
            patch("subprocess.run", return_value=subprocess.CompletedProcess(command, 0)) as launch,
        ):
            self.assertEqual(entrypoint(["run", *args]), 2)
            self.assertEqual(entrypoint(["run", "en", "install-component", "windows-vm"]), 2)
            with patch("builtins.input", return_value="n"):
                self.assertEqual(entrypoint(["run-floating", *args]), 0)
            self.assertIn(" ".join(command), " ".join(str(call) for call in output.call_args_list))
            launch.assert_not_called()
            with patch("builtins.input", side_effect=["yes", ""]):
                self.assertEqual(entrypoint(["run-floating", *args]), 0)
            launch.assert_called_once_with(protected, check=False)
            entrypoint.__globals__["package_command"].assert_called_with(
                context, True, ("wireguard-tools", "NetworkManager"),
                ("wireguard-tools", "NetworkManager"), assume_yes=True,
            )

    def test_file_picker_filters_conf_and_yields_the_overlay(self):
        panel = (ROOT / "shell/modules/vpn/Panel.qml").read_text(encoding="utf-8")
        host = (ROOT / "shell/core/PanelHost.qml").read_text(encoding="utf-8")
        for fragment in (
            'I18n.t("vpn.choose_file")',
            '+ " (*.conf)"]',
            "visible: panel.fileDialogOpen",
            "onAccepted: panel.finishFilePicker(selectedFile)",
            "onRejected: panel.finishFilePicker()",
            "onClosing: panel.finishFilePicker()",
        ):
            self.assertIn(fragment, panel)
        # The whole line: "OpenFiles" would let several files be chosen.
        self.assertRegex(panel, r"(?m)^\s*fileMode: FileDialog\.OpenFile$")
        self.assertIn("panelItem?.fileDialogOpen === true", host)

    def test_wireguard_icon_is_a_self_contained_packaged_svg_in_the_icon_system(self):
        svg = ROOT / "shell/icons/vpn/wireguard.svg"
        self.assertTrue(svg.is_file())
        text = svg.read_text(encoding="utf-8")
        root = ElementTree.fromstring(text)  # noqa: S314 - file of this repository
        self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
        # Only simple drawn shapes: no scripts, images, styles or references to anything else.
        tags = {element.tag.rsplit("}", 1)[-1] for element in root.iter()}
        self.assertEqual(tags, {"svg", "path"})
        self.assertNotRegex(text, r"(?i)href|<!|<\?|url\(|@import")
        self.assertEqual(text.count("http"), 1)
        self.assertLess(len(text.encode("utf-8")), 1024)
        icons = (ROOT / "shell/core/Icons.qml").read_text(encoding="utf-8")
        self.assertRegex(icons, r'readonly property url wireguardSource: Qt\.resolvedUrl\("\.\./icons/vpn/wireguard\.svg"\)')
        self.assertIn("wireguard.svg", (ROOT / "shell/icons/CREDITS").read_text(encoding="utf-8"))
        bar_module = (ROOT / "shell/core/BarModule.qml").read_text(encoding="utf-8")
        for fragment in ("property url iconSource", "iconSource: module.iconSource", "iconTone: module.iconTone"):
            self.assertIn(fragment, bar_module)
        panel = (ROOT / "shell/modules/vpn/Panel.qml").read_text(encoding="utf-8")
        self.assertIn("iconSource: Icons.wireguardSource", panel)
        # The announcement itself cannot be observed from QML.
        self.assertIn("notice.Accessible.announce(notice.text)", panel)

    def test_every_listed_tunnel_declares_its_kind(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(vpn, "SYS_NET", Path(directory)):
            tunnels = vpn.parse_connections("Office:wireguard:wg0\nCasa:wireguard:\nVPN:vpn:tun0\n")
        self.assertEqual([tunnel["kind"] for tunnel in tunnels], ["wireguard", "wireguard"])


# QML helpers: the first item under `item` that matches, and the button with a translated label.
QML_FIND = """
    function find(item: Item, matches: var): Item {
        if (matches(item))
            return item;
        for (const child of item.children) {
            const found = find(child, matches);
            if (found)
                return found;
        }
        return null;
    }

    function labelled(item: Item, key: string): Item {
        return find(item, child => child.label === I18n.t(key));
    }
"""


@unittest.skipUnless(QS, "quickshell required to check VPN icon bindings")
class VpnQmlTests(unittest.TestCase):
    def run_shell(self, fixture, helper_source, core_stubs=None):
        """Run a fixture shell with a fake helper; return its RESULT payload and the helper's call log.

        core_stubs maps file names in shell/core to the source that replaces them.
        """
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            for name in ("icons", "ui", "modules") if core_stubs else ("core", "icons", "ui", "modules"):
                (shell / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            if core_stubs:
                (shell / "core").mkdir()
                for entry in (ROOT / "shell/core").iterdir():
                    if entry.name not in core_stubs:
                        (shell / "core" / entry.name).symlink_to(entry, target_is_directory=entry.is_dir())
                for name, source in core_stubs.items():
                    (shell / "core" / name).write_text(source, encoding="utf-8")
            for name in ("i18n", "themes"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            helper = root / "lib/swayshell/vpn.py"
            helper.parent.mkdir(parents=True)
            helper.write_text(helper_source, encoding="utf-8")
            (shell / "shell.qml").write_text(fixture, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            process = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env,
                timeout=45,
            )
            log = helper.with_name("calls")
            calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        output = process.stdout + process.stderr
        self.assertEqual(process.returncode, 0, output)
        self.assertNotRegex(output, r"ReferenceError|TypeError|Binding loop")
        payload = next((line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line), "[]")
        return payload, calls

    def test_unanswered_tunnel_recheck_series_is_bounded_and_survives_closing_the_panel(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property int step: 0
    property int quiet: 0
    property bool open: false
    property int closedAt: -1
    property var services: ({vpn: service.item})
    Loader {
        id: service
        source: "core/VpnService.qml"
        onLoaded: {
            item.fastInterval = 20;
            item.slowInterval = 20;
        }
    }
    Loader {
        active: root.open
        sourceComponent: Vpn.Panel { settings: ({}); screen: null; services: root.services }
    }
    ScriptProcess { id: marker; script: "../lib/swayshell/vpn.py" }

    function mark(name: string): void {
        marker.arguments = ["mark", name];
        marker.running = true;
        step += 1;
        quiet = 0;
    }

    // True after one second in which the condition held, far longer than the 20 ms rechecks.
    function settled(condition: bool): bool {
        quiet = condition ? quiet + 1 : 0;
        if (quiet < 40)
            return false;
        quiet = 0;
        return true;
    }

    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const vpn = service.item;
            if (!vpn || vpn.busy || marker.running)
                return;
            const spent = vpn.checks === vpn.maxChecks;
            if (root.step === 0 && root.settled(true)) {
                root.mark("startup");
            } else if (root.step === 1) {
                root.open = true;
                root.step = 2;
            } else if (root.step === 2 && root.settled(spent)) {
                root.mark("capped");
            } else if (root.step === 3) {
                vpn.run("list");
                root.step = 4;
            } else if (root.step === 4 && root.settled(spent)) {
                root.mark("refreshed");
            } else if (root.step === 5) {
                root.open = false;
                root.step = 6;
            } else if (root.step === 6) {
                vpn.fastInterval = 300;
                root.open = true;
                root.step = 7;
            } else if (root.step === 7 && vpn.checks >= 1) {
                root.closedAt = vpn.checks;
                root.open = false;
                vpn.fastInterval = 20;
                root.step = 8;
            } else if (root.step === 8 && root.settled(spent)) {
                root.mark("closed");
            } else if (root.step === 9 && root.settled(true)) {
                root.mark("idle");
            } else if (root.step === 10) {
                vpn.run("up", "Office");
                root.step = 11;
            } else if (root.step === 11 && root.settled(spent)) {
                root.mark("action");
            } else if (root.step === 12) {
                console.log("RESULT " + JSON.stringify([vpn.maxChecks, root.closedAt]));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 30000; onTriggered: Qt.quit() }
}
'''
        # The tunnel is up and never answers, so only the bounds can stop the rechecks.
        helper = (
            'import json, pathlib, sys\n'
            'with pathlib.Path(__file__).with_name("calls").open("a", encoding="utf-8") as log:\n'
            '    print(*sys.argv[1:], file=log)\n'
            'tunnel = {"name": "Office", "active": True, "connected": False, "actionable": True}\n'
            'print(json.dumps({"active": True, "connected": False, "tunnels": [tunnel]}))\n'
        )
        payload, calls = self.run_shell(fixture, helper)
        max_checks, closed_at = json.loads(payload)
        self.assertEqual(max_checks, 8)
        phases, current = {}, []
        for call in calls:
            if call.startswith("mark "):
                phases[call.split()[1]], current = current, []
            else:
                current.append(call)
        self.assertEqual(list(phases), ["startup", "capped", "refreshed", "closed", "idle", "action"], calls)
        self.assertEqual(phases["startup"], [])
        # One query on opening or refreshing plus the bounded rechecks, then silence.
        self.assertEqual(phases["capped"], ["list"] * (1 + max_checks))
        self.assertEqual(phases["refreshed"], ["list"] * (1 + max_checks))
        # The panel closes in the middle of the series, which still runs to its limit and stops.
        self.assertTrue(1 <= closed_at < max_checks, closed_at)
        self.assertEqual(phases["closed"], ["list"] * (1 + max_checks))
        self.assertEqual(phases["idle"], [])
        # A user action gets the same bounded series with the panel closed.
        self.assertEqual(phases["action"], ["up Office"] + ["list"] * max_checks)

    def test_recheck_cadence_is_five_quick_and_three_spaced_checks_by_default(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    Loader { id: service; source: "core/VpnService.qml" }
    Timer {
        running: true
        interval: 25
        onTriggered: {
            const vpn = service.item;
            const timers = Array.from(vpn.resources).filter(object => object.interval !== undefined);
            const intervals = [];
            for (let checks = 0; checks < vpn.maxChecks; ++checks) {
                vpn.checks = checks;
                intervals.push(timers[0].interval);
            }
            console.log("RESULT " + JSON.stringify([timers.length, intervals]));
            Qt.quit();
        }
    }
}
'''
        payload, calls = self.run_shell(fixture, "")
        timers, intervals = json.loads(payload)
        self.assertEqual(timers, 1)
        self.assertEqual(intervals, [2000] * 5 + [15000] * 3)
        self.assertEqual(calls, [])

    def test_panel_rows_label_unanswered_and_duplicate_profiles(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property var services: ({vpn: service.item})
    Loader { id: service; source: "core/VpnService.qml" }
    FloatingWindow {
        implicitWidth: 360
        implicitHeight: 600
        Loader {
            id: panel
            // Wait for the object the panel is given, not for the service itself: the panel lists the
            // tunnels only when it is created, so it must not be built before `services` updates.
            active: !!root.services.vpn
            sourceComponent: Vpn.Panel { settings: ({}); screen: null; services: root.services }
        }
    }

    Component.onCompleted: I18n.language = "LANGUAGE"

    // The second line of a row, to tell whether its text is cut off.
    function contextText(row: Item): Item {
        return Array.from(row.children).find(child => child.truncated !== undefined && child.text === row.contextLabel);
    }

FIND
    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            if (!panel.item || service.item.busy || !service.item.snapshot.tunnels.length)
                return;
            const view = root.find(panel.item, item => item.itemAtIndex !== undefined);
            // Rows below the list's height are only cached, and the cache fills asynchronously:
            // scroll to each row so it exists, and read it before moving on.
            const rows = service.item.snapshot.tunnels.map((tunnel, index) => {
                view.forceLayout();
                view.positionViewAtIndex(index, ListView.Contain);
                // The delegate holds the tunnel's row and, beside it, its delete button.
                const entry = view.itemAtIndex(index);
                if (!entry)
                    return null;
                const [row, remove] = [entry.children[0], entry.children[1]];
                // The row takes the whole width unless the button is beside it.
                const beside = remove.visible ? remove.width + entry.spacing : 0;
                return [row.contextLabel, row.height === Theme.menuDetailHeight,
                    row.contextLabel !== "" && root.contextText(row).truncated,
                    remove.visible, row.width === entry.width - beside, remove.Accessible.name,
                    row.height === Theme.rowHeight];
            });
            if (rows.some(row => !row))
                return;
            console.log("RESULT " + JSON.stringify(rows[0].map((_, field) => rows.map(row => row[field]))));
            Qt.quit();
        }
    }
    Timer {
        running: true
        interval: 8000
        onTriggered: {
            const view = panel.item ? root.find(panel.item, item => item.itemAtIndex !== undefined) : null;
            console.error("No rows read:", !!panel.item, service.item?.busy,
                JSON.stringify(service.item?.snapshot), view?.count, view?.height, view?.contentHeight);
            Qt.exit(1);
        }
    }
}
'''
        states = [("Silent", True, False, True), ("Twin", True, False, False), ("Working", True, True, True),
                  ("Spare", False, False, False), ("Off", False, False, True)]
        tunnels = [dict(zip(("name", "active", "connected", "actionable"), state)) for state in states]
        snapshot = json.dumps({"active": True, "connected": True, "tunnels": tunnels})
        for language in ("es", "en"):
            with self.subTest(language=language):
                messages = load_json(ROOT / "i18n" / f"{language}.json")
                connecting = messages["vpn.state_connecting"]
                duplicate = messages["vpn.duplicate_name"]
                both = messages["vpn.duplicate_unanswered"]
                payload, _ = self.run_shell(
                    fixture.replace("FIND", QML_FIND).replace("LANGUAGE", language), f"print({snapshot!r})\n")
                labels, two_lines, truncated, deletable, fitted, names, one_line = json.loads(payload)
                self.assertEqual(labels, [connecting, both, "", duplicate, ""])
                # Only a row with a second line takes the taller height that fits it.
                self.assertEqual(two_lines, [True, True, False, True, False])
                # A single line keeps the standard height, taller than the row's own implicit one.
                self.assertEqual(one_line, [False, False, True, False, True])
                # Every second line is read whole, also the one that states two things.
                self.assertEqual(truncated, [False] * len(tunnels))
                # Neither an active profile nor an inactive duplicate ("Spare") offers deletion.
                self.assertEqual(deletable, [False, False, False, False, True])
                self.assertEqual(fitted, [True] * len(tunnels))
                self.assertEqual(names[-1], messages["vpn.delete"] + ": Off")

    def test_recheck_keeps_the_message_of_a_failed_action(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property bool started: false
    Loader {
        id: service
        source: "core/VpnService.qml"
        onLoaded: {
            item.fastInterval = 20;
            item.slowInterval = 20;
        }
    }
    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const vpn = service.item;
            if (!vpn || vpn.busy)
                return;
            if (!root.started) {
                root.started = true;
                vpn.run("up", "Office");
            } else if (vpn.checks > 0 && !vpn.snapshot.tunnels.length) {
                // Only the recheck's answer has no tunnels: it has been applied.
                console.log("RESULT " + JSON.stringify(vpn.snapshot.message));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.exit(1) }
}
'''
        cases = (("vpn.remember_failed", "vpn.remember_failed"), ("vpn.action_failed", "vpn.action_failed"),
                 ("", "vpn.list_failed"))
        recheck = json.dumps({"active": None, "connected": None, "tunnels": [], "message": "vpn.list_failed"})
        tunnel = {"name": "Office", "active": True, "connected": False, "actionable": True}
        for message, expected in cases:
            with self.subTest(message=message):
                up = json.dumps({"active": True, "connected": False, "tunnels": [tunnel], "message": message})
                helper = f'import sys\nprint({up!r} if sys.argv[1] == "up" else {recheck!r})\n'
                payload, _ = self.run_shell(fixture, helper)
                self.assertEqual(json.loads(payload), expected)

    def test_recheck_answering_after_a_later_action_is_discarded(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property int step: 0
    property int staleCode: -1
    Loader {
        id: service
        source: "core/VpnService.qml"
        onLoaded: {
            item.fastInterval = 20;
            item.slowInterval = 20;
        }
    }
    ScriptProcess { id: marker; script: "../lib/swayshell/vpn.py" }
    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const vpn = service.item;
            if (!vpn || vpn.busy || marker.running)
                return;
            if (root.step === 0) {
                vpn.run("list");
                root.step = 1;
            } else if (root.step === 1 && vpn.checks === 1) {
                // The reader is idle, so the running helper is the recheck.
                const watcher = Array.from(vpn.children).find(child => child.running === true
                    && child.script === "../lib/swayshell/vpn.py");
                // Its code is read on a later tick, once the service has handled the same exit.
                watcher.exited.connect(code => root.staleCode = code);
                vpn.run("down", "Office");
                root.step = 2;
            } else if (root.step === 2) {
                marker.arguments = ["release"];
                marker.running = true;
                root.step = 3;
            } else if (root.step === 3 && root.staleCode !== -1) {
                console.log("RESULT " + JSON.stringify([root.staleCode, vpn.snapshot.active,
                    vpn.snapshot.tunnels[0].active]));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 15000; onTriggered: Qt.exit(1) }
}
'''
        # The first "list" answers at once; the recheck answers with the tunnel still up, but only after
        # the user has turned it off.
        helper = (
            'import json, pathlib, sys, time\n'
            'here = pathlib.Path(__file__)\n'
            'with here.with_name("calls").open("a", encoding="utf-8") as log:\n'
            '    print(*sys.argv[1:], file=log)\n'
            'if sys.argv[1] == "release":\n'
            '    here.with_name("release").touch()\n'
            '    sys.exit()\n'
            'active = sys.argv[1] == "list"\n'
            'if active and here.with_name("listed").exists():\n'
            '    deadline = time.monotonic() + 10\n'
            '    while not here.with_name("release").exists() and time.monotonic() < deadline:\n'
            '        time.sleep(0.02)\n'
            'here.with_name("listed").touch()\n'
            'tunnel = {"name": "Office", "active": active, "connected": False, "actionable": True}\n'
            'print(json.dumps({"active": active, "connected": False, "tunnels": [tunnel], "message": ""}))\n'
        )
        payload, calls = self.run_shell(fixture, helper)
        self.assertEqual(json.loads(payload), [0, False, False])
        self.assertEqual(sorted(calls), ["down Office", "list", "list", "release"])

    def test_rechecks_wait_for_actions_and_each_other_and_keep_an_unchanged_state(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property int step: 0
    property int ticks: 0
    property int changes: 0
    property var results: []
    Loader {
        id: service
        source: "core/VpnService.qml"
        onLoaded: {
            item.fastInterval = 500;
            item.slowInterval = 500;
        }
    }
    // Counts the states applied once the rechecks are the only thing left running.
    Connections {
        target: service.item
        enabled: root.step >= 4
        function onSnapshotChanged(): void {
            root.changes += 1;
        }
    }
    ScriptProcess { id: marker; script: "../lib/swayshell/vpn.py" }

    function release(gate: string): void {
        marker.arguments = ["release", gate];
        marker.running = true;
        ticks = 0;
        step += 1;
    }

    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const vpn = service.item;
            if (!vpn || marker.running)
                return;
            if (root.step === 0) {
                vpn.run("list");
                root.step = 1;
            } else if (root.step === 1 && !vpn.busy && vpn.pending) {
                vpn.run("up", "Office");
                root.step = 2;
            } else if (root.step === 2 && ++root.ticks === 60) {
                // Three intervals into an unanswered action, no recheck has started.
                root.results.push([vpn.busy, vpn.checks]);
                root.release("up");
            } else if (root.step === 3 && !vpn.busy && vpn.checks === 1) {
                root.step = 4;
            } else if (root.step === 4 && ++root.ticks === 60) {
                // Three intervals into an unanswered recheck, no other one has been spent.
                root.results.push(vpn.checks);
                vpn.fastInterval = 20;
                vpn.slowInterval = 20;
                root.release("check");
            } else if (root.step === 5 && vpn.checks === vpn.maxChecks && ++root.ticks === 40) {
                root.results.push(root.changes);
                console.log("RESULT " + JSON.stringify(root.results));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 30000; onTriggered: Qt.exit(1) }
}
'''
        # The first "list" answers at once; "up" and the rechecks answer when released.
        helper = (
            'import json, pathlib, sys, time\n'
            'here = pathlib.Path(__file__)\n'
            'with here.with_name("calls").open("a", encoding="utf-8") as log:\n'
            '    print(*sys.argv[1:], file=log)\n'
            'if sys.argv[1] == "release":\n'
            '    here.with_name("release-" + sys.argv[2]).touch()\n'
            '    sys.exit()\n'
            'gate = "up" if sys.argv[1] == "up" else "check" if here.with_name("listed").exists() else ""\n'
            'here.with_name("listed").touch()\n'
            'deadline = time.monotonic() + 10\n'
            'while gate and not here.with_name("release-" + gate).exists() and time.monotonic() < deadline:\n'
            '    time.sleep(0.02)\n'
            'tunnel = {"name": "Office", "active": True, "connected": False, "actionable": True}\n'
            'print(json.dumps({"active": True, "connected": False, "tunnels": [tunnel], "message": ""}))\n'
        )
        payload, calls = self.run_shell(fixture, helper)
        # The same answer eight times over never replaces the state.
        self.assertEqual(json.loads(payload), [[True, 0], 1, 0])
        self.assertEqual(calls.count("list"), 1 + 8)

    def test_panel_status_line_shows_translated_notices(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property var services: ({vpn: fake})
    property Item status: null
    property var results: []
    property var alerts: []
    QtObject {
        id: fake
        property var snapshot: ({active: false, tunnels: [], message: "vpn.delete_failed"})
        property string launchError: ""
        property bool busy: true
        property int requests: 0
        function run(action: string, value = ""): void {}
    }
    FloatingWindow {
        implicitWidth: 360
        implicitHeight: 600
        Loader {
            id: view
            active: !!root.services?.vpn
            sourceComponent: Vpn.Panel { settings: ({}); screen: null; services: root.services }
        }
    }

    Component.onCompleted: I18n.language = "LANGUAGE"
FIND
    function read(): void {
        results.push([status.text, status.visible, Qt.colorEqual(status.color, Theme.warning),
            Qt.colorEqual(status.color, Theme.muted)]);
        alerts.push([status.Accessible.role === Accessible.AlertMessage, status.Accessible.name === status.text]);
    }

    function show(active: var, tunnels: var, message: string): void {
        fake.snapshot = {active: active, tunnels: tunnels, message: message};
        read();
    }

    Timer {
        id: poll
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const panel = view.item;
            if (!panel)
                return;
            // The line is found once, while loading; every later state is read from that same item.
            root.status = root.find(panel, item => item.textFormat !== undefined
                && item.text === I18n.t("vpn.loading"));
            if (!root.status)
                return;
            poll.running = false;
            // Busy outranks the notice, also in its colour.
            root.read();
            fake.busy = false;
            fake.snapshot = {active: false, tunnels: [], message: ""};
            panel.openFilePicker();
            panel.finishFilePicker("https://example.invalid/wg0.conf");
            root.read();
            panel.fileError = "";
            root.show(false, [], "vpn.delete_failed");
            root.show(false, [], "vpn.delete_active");
            root.show(false, [], "vpn.action_failed vpn.remember_failed");
            root.show(false, [], "");
            // Nothing to say: with a tunnel listed, or without knowing that none is active.
            root.show(false, [{name: "Office", active: false, connected: false, actionable: true}], "");
            root.show(null, [], "");
            root.show(true, [], "");
            console.log("RESULT " + JSON.stringify([root.results, root.alerts]));
            Qt.quit();
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.exit(1) }
}
'''
        for language in ("es", "en"):
            with self.subTest(language=language):
                messages = load_json(ROOT / "i18n" / f"{language}.json")
                payload, _ = self.run_shell(
                    fixture.replace("FIND", QML_FIND).replace("LANGUAGE", language), "")
                results, alerts = json.loads(payload)
                # Only a notice is an alert; loading and "no tunnels" are plain text.
                self.assertEqual(alerts, [[False, True]] + [[True, True]] * 4 + [[False, True]] * 4)
                warnings = [[messages[key], True, True, False]
                            for key in ("vpn.invalid_file", "vpn.delete_failed", "vpn.delete_active")]
                both = f'{messages["vpn.action_failed"]} {messages["vpn.remember_failed"]}'
                self.assertEqual(results[:6], [[messages["vpn.loading"], True, False, True], *warnings,
                                               [both, True, True, False],
                                               [messages["vpn.empty"], True, False, True]])
                self.assertEqual([row[:2] for row in results[6:]], [["", False]] * 3)

    def test_chosen_file_is_imported_and_cancel_or_remote_url_import_nothing(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    // "#" and "?" stay encoded in a URL: the path must get them back.
    property url chosen: "file:///tmp/Mi%20VPN%20100%25%20%231%3F/wg0.conf"
    property var services: ({vpn: service.item})
    property var results: []
    Loader { id: service; source: "core/VpnService.qml" }
    Loader {
        id: view
        // Not service.item: the panel must be born with the service already in root.services.
        active: !!root.services.vpn
        sourceComponent: Vpn.Panel { settings: ({}); screen: null; services: root.services }
    }

    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const panel = view.item;
            if (!panel || service.item.busy)
                return;
            if (root.results.length) {
                console.log("RESULT " + JSON.stringify(root.results));
                Qt.quit();
                return;
            }
            panel.openFilePicker();
            const opened = panel.fileDialogOpen;
            panel.finishFilePicker();
            panel.importFile();
            const cancelled = [opened, panel.fileDialogOpen, service.item.busy];
            panel.openFilePicker();
            panel.finishFilePicker("https://example.invalid/wg0.conf");
            panel.importFile();
            // A background recheck replaces the state without being a new action.
            service.item.snapshot = Object.assign({}, service.item.snapshot);
            const remote = [panel.feedback, service.item.busy];
            const path = root.find(panel, item => item.placeholderText !== undefined);
            panel.importing = true;
            path.text = "/tmp/typed.conf";
            // Invalid encoding and a path the field would cut are rejected; the limit itself is not.
            // A URL with a host, or without the three slashes, is not taken as a local file either.
            const rejected = ["file://host/wg0.conf", "file:/tmp/wg0.conf",
                "file:///tmp/%FF.conf", "file:///" + "a".repeat(4096),
                "file:///" + "a".repeat(4095)].map(url => {
                panel.openFilePicker();
                panel.finishFilePicker(url);
                return [panel.feedback, path.text === "/tmp/typed.conf"];
            });
            // Picking a file fills the path; it does not open the import field by itself.
            panel.importing = false;
            panel.openFilePicker();
            panel.finishFilePicker("file:///nonexistent/other.conf");
            const filled = [panel.importing, path.visible, path.text];
            panel.importing = true;
            panel.openFilePicker();
            panel.finishFilePicker(root.chosen);
            const accepted = [panel.feedback, panel.fileDialogOpen, panel.importing, path.visible];
            panel.importFile();
            root.results = [cancelled, remote, rejected, filled, accepted];
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.quit() }
FIND}
'''
        helper = (
            'import json, pathlib, sys\n'
            'with pathlib.Path(__file__).with_name("calls").open("a", encoding="utf-8") as log:\n'
            '    print(*sys.argv[1:], file=log)\n'
            'print(json.dumps({"active": False, "connected": False, "tunnels": []}))\n'
        )
        payload, calls = self.run_shell(fixture.replace("FIND", QML_FIND), helper)
        cancelled, remote, rejected, filled, accepted = json.loads(payload)
        self.assertEqual(cancelled, [True, False, False])
        self.assertEqual(remote, ["vpn.invalid_file", False])
        # A rejected file leaves what was typed; only an accepted one replaces it.
        self.assertEqual(rejected, [["vpn.invalid_file", True]] * 4 + [["", False]])
        self.assertEqual(filled, [False, False, "/nonexistent/other.conf"])
        # Choosing a file only fills the field, which stays open until the import is asked for.
        self.assertEqual(accepted, ["", False, True, True])
        self.assertEqual(calls, ["list", "import /tmp/Mi VPN 100% #1?/wg0.conf"])

    def test_a_picker_notice_lasts_until_the_next_action(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property var services: ({vpn: fake})
    // A stand-in service: installing for real would open a terminal.
    QtObject {
        id: fake
        property var snapshot: ({active: false, dependency: "vpn.tools_missing", installable: true,
            tunnels: [{name: "Office", active: false, connected: false, actionable: true}]})
        property string launchError: ""
        property bool busy: false
        property int requests: 0
        function run(action: string, value = ""): void {}
        function install(): void {
            launchError = "startmenu.terminal_failed";
        }
    }
    FloatingWindow {
        implicitWidth: 360
        implicitHeight: 600
        Loader {
            id: view
            active: !!root.services?.vpn
            sourceComponent: Vpn.Panel { settings: ({}); screen: null; services: root.services }
        }
    }
FIND
    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const panel = view.item;
            if (!panel)
                return;
            const list = root.find(panel, item => item.itemAtIndex !== undefined);
            list.forceLayout();
            const row = list.itemAtIndex(0);
            if (!row)
                return;
            const prompt = root.find(panel, item => item.canConfirm !== undefined);
            const results = [];
            const after = action => {
                panel.openFilePicker();
                panel.finishFilePicker("https://example.invalid/wg0.conf");
                const before = panel.feedback;
                action();
                results.push([before, panel.feedback]);
            };
            after(() => root.labelled(row, "vpn.delete").clicked());
            after(() => prompt.children[0].clicked());
            after(() => root.labelled(panel, "vpn.import").clicked());
            after(() => root.labelled(panel, "vpn.install").clicked());
            // The launch error outranks the state's message, and the picker notice outranks both.
            fake.snapshot = Object.assign({}, fake.snapshot, {message: "vpn.action_failed"});
            const priority = [panel.feedback];
            panel.fileError = "vpn.invalid_file";
            priority.push(panel.feedback);
            fake.launchError = "";
            priority.push(panel.feedback);
            panel.fileError = "";
            priority.push(panel.feedback);
            console.log("RESULT " + JSON.stringify([results, priority]));
            Qt.quit();
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.exit(1) }
}
'''
        payload, _ = self.run_shell(fixture.replace("FIND", QML_FIND), "")
        results, priority = json.loads(payload)
        self.assertEqual(results, [
            ["vpn.invalid_file", ""], ["vpn.invalid_file", ""], ["vpn.invalid_file", ""],
            ["vpn.invalid_file", "startmenu.terminal_failed"],
        ])
        self.assertEqual(priority, ["startmenu.terminal_failed", "vpn.invalid_file", "vpn.invalid_file",
                                    "vpn.action_failed"])

    def test_a_picker_notice_is_cleared_by_a_service_action(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property var services: ({vpn: service.item})
    Loader { id: service; source: "core/VpnService.qml" }
    Loader {
        id: view
        active: !!root.services.vpn
        sourceComponent: Vpn.Panel { settings: ({}); screen: null; services: root.services }
    }
FIND
    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const panel = view.item;
            if (!panel || service.item.busy)
                return;
            panel.openFilePicker();
            panel.finishFilePicker("https://example.invalid/wg0.conf");
            const before = panel.feedback;
            service.item.launchError = "startmenu.terminal_failed";
            // Refresh, without reopening the picker (which clears the notice by itself).
            root.labelled(panel, "vpn.refresh").clicked();
            console.log("RESULT " + JSON.stringify([before, panel.feedback, service.item.launchError]));
            Qt.quit();
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.exit(1) }
}
'''
        helper = 'import json\nprint(json.dumps({"active": False, "connected": False, "tunnels": []}))\n'
        payload, _ = self.run_shell(fixture.replace("FIND", QML_FIND), helper)
        self.assertEqual(json.loads(payload), ["vpn.invalid_file", "", ""])

    def test_delete_question_wraps_third_party_names_as_plain_text(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property var services: ({vpn: fake})
    property var results: []
    property var names: ["<b>Office</b><img src='x'>", "Long name ".repeat(20)]
    QtObject {
        id: fake
        property var snapshot: ({active: false, tunnels: []})
        property string launchError: ""
        property bool busy: false
        property int requests: 0
        function run(action: string, value = ""): void {}
    }
    FloatingWindow {
        implicitWidth: 360
        implicitHeight: 600
        Loader {
            id: view
            active: !!root.services?.vpn
            sourceComponent: Vpn.Panel { settings: ({}); screen: null; services: root.services }
        }
        // What a text gets when the panel sets no font.
        Text { id: unset; visible: false }
    }
FIND
    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const panel = view.item;
            if (!panel)
                return;
            const question = root.find(panel, item => String(item.text ?? "").startsWith("¿"));
            const prompt = root.find(panel, item => item.canConfirm !== undefined);
            // Each name is measured a tick after asking, once the column has laid it out.
            if (panel.deleting !== "") {
                const column = question.parent;
                root.results.push({
                    text: question.text,
                    plain: question.textFormat === Text.PlainText,
                    width: [question.width, column.width, panel.width - 2 * Theme.spacing],
                    contentWidth: question.contentWidth,
                    lineCount: question.lineCount,
                    color: [Qt.colorEqual(question.color, Theme.warning), Qt.colorEqual(Theme.warning, Theme.muted)],
                    font: [question.font.family === Theme.fontFamily, question.font.pixelSize === Theme.bodyFontSize,
                        unset.font.family !== Theme.fontFamily, unset.font.pixelSize !== Theme.bodyFontSize],
                    buttons: [prompt.x, prompt.x + prompt.width, column.width],
                });
                panel.deleting = "";
            }
            if (root.results.length < root.names.length) {
                panel.deleting = root.names[root.results.length];
                return;
            }
            console.log("RESULT " + JSON.stringify(root.results));
            Qt.quit();
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.exit(1) }
}
'''
        payload, _ = self.run_shell(fixture.replace("FIND", QML_FIND), "")
        html, long = json.loads(payload)
        question = load_json(ROOT / "i18n/es.json")["vpn.delete_confirm"]
        # A profile name is third-party text: its tags are shown, never interpreted.
        self.assertEqual(html["text"], question.replace("{name}", "<b>Office</b><img src='x'>"))
        for shown in (html, long):
            self.assertTrue(shown["plain"])
            width, column, expected = shown["width"]
            self.assertEqual([width, column], [expected, expected])
            self.assertLessEqual(shown["contentWidth"], width)
            self.assertEqual(shown["color"], [True, False])
            self.assertEqual(shown["font"], [True] * 4)
            left, right, available = shown["buttons"]
            self.assertGreater(left, 0)
            self.assertAlmostEqual(right, available)
        self.assertGreater(long["lineCount"], 1)

    def test_deleting_a_tunnel_requires_confirmation(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property var services: ({vpn: service.item})
    property var results: []
    Loader { id: service; source: "core/VpnService.qml" }
    FloatingWindow {
        implicitWidth: 360
        implicitHeight: 600
        Loader {
            id: view
            active: !!root.services.vpn
            sourceComponent: Vpn.Panel { settings: ({}); screen: null; services: root.services }
        }
    }
FIND
    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const panel = view.item;
            if (!panel || service.item.busy || !service.item.snapshot.tunnels.length)
                return;
            const list = root.find(panel, item => item.itemAtIndex !== undefined);
            list.forceLayout();
            const rows = [0, 1, 2].map(index => list.itemAtIndex(index));
            if (rows.some(row => !row))
                return;
            const buttons = rows.map(row => root.labelled(row, "vpn.delete"));
            const prompt = root.find(panel, item => item.canConfirm !== undefined);
            const [cancel, confirm] = [prompt.children[0], prompt.children[1]];
            if (root.results.length === 0) {
                // The question exists all along, shown only while a deletion is pending.
                const question = root.find(panel, item => String(item.text ?? "").startsWith("¿"));
                const offered = [...buttons.map(button => button.visible), prompt.active, question.visible];
                // A long name is cut in the question.
                panel.deleting = "ab".repeat(100);
                const long = question.text;
                panel.deleting = "";
                buttons[1].clicked();
                const asked = [panel.deleting, prompt.active, service.item.busy,
                    question.visible ? question.text : "", long];
                cancel.clicked();
                const cancelled = [panel.deleting, prompt.active, service.item.busy];
                buttons[1].clicked();
                // A newer state drops the pending confirmation.
                service.item.snapshot = Object.assign({}, service.item.snapshot);
                root.results = [offered, asked, cancelled, [panel.deleting, prompt.active]];
            } else if (root.results.length === 4) {
                // A later tick: the list has rebuilt its rows for the new state.
                buttons[2].clicked();
                confirm.clicked();
                root.results = root.results.concat([[panel.deleting, service.item.busy]]);
            } else {
                console.log("RESULT " + JSON.stringify(root.results));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.exit(1) }
}
'''
        tunnels = [{"name": "Up", "active": True, "connected": True, "actionable": True},
                   {"name": "Office", "active": False, "connected": False, "actionable": True},
                   {"name": "n" * 200, "active": False, "connected": False, "actionable": True}]
        snapshot = json.dumps({"active": True, "connected": True, "tunnels": tunnels})
        helper = (
            'import pathlib, sys\n'
            'with pathlib.Path(__file__).with_name("calls").open("a", encoding="utf-8") as log:\n'
            '    print(*sys.argv[1:], file=log)\n'
            f'print({snapshot!r})\n'
        )
        payload, calls = self.run_shell(fixture.replace("FIND", QML_FIND), helper)
        offered, asked, cancelled, outdated, confirmed = json.loads(payload)
        # Only the inactive tunnels offer deletion.
        self.assertEqual(offered, [False, True, True, False, False])
        messages = json.loads((ROOT / "i18n/es.json").read_text(encoding="utf-8"))
        question = messages["vpn.delete_confirm"]
        self.assertEqual(asked, ["Office", True, False, question.replace("{name}", "Office"),
                                 question.replace("{name}", "ab" * 60)])
        self.assertEqual(cancelled, ["", False, False])
        self.assertEqual(outdated, ["", False])
        self.assertEqual(confirmed, ["", True])
        # The whole name is deleted, also one longer than what the panel shows.
        self.assertEqual(calls, ["list", "delete " + "n" * 200])

    def test_choose_file_button_opens_the_picker_and_closing_it_returns_to_the_path(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtCore
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property var services: ({vpn: service.item})
    property var results: []
    property int step: 0
    property int ticks: 0
    Loader { id: service; source: "core/VpnService.qml" }
    FloatingWindow {
        implicitWidth: 360
        implicitHeight: 600
        Loader {
            id: view
            active: !!root.services.vpn
            sourceComponent: Vpn.Panel { settings: ({}); screen: null; services: root.services }
        }
    }
    // Another window that takes the activation while the picker is open.
    FloatingWindow {
        implicitWidth: 200
        implicitHeight: 200
        Item { id: elsewhere }
    }
FIND
    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const panel = view.item;
            // Window activation and focus settle between one step and the next.
            if (!panel || service.item.busy || ++root.ticks < 8)
                return;
            root.ticks = 0;
            const picker = Array.from(panel.data).find(object => object.contentItem !== undefined);
            const dialog = Array.from(picker.data).find(object => object.fileMode !== undefined);
            const path = root.find(panel, item => item.placeholderText !== undefined);
            const choose = root.labelled(panel, "vpn.choose_file");
            if (root.step === 0) {
                const before = [choose.visible, path.focus];
                root.labelled(panel, "vpn.import").clicked();
                root.results.push([before[0], choose.visible, before[1], path.focus]);
                root.step = 1;
            } else if (root.step === 1) {
                const home = String(StandardPaths.writableLocation(StandardPaths.HomeLocation));
                dialog.currentFolder = "file:///tmp";
                choose.clicked();
                root.results.push([panel.fileDialogOpen, picker.visible, dialog.visible,
                    String(dialog.currentFolder) === home]);
                // A normal dialog window of its own, and the dialog modal to it.
                root.results.push([picker.transientParent === null,
                    (picker.flags & Qt.Dialog) === Qt.Dialog, (picker.flags & Qt.WindowStaysOnTopHint) !== 0,
                    dialog.parentWindow === picker, dialog.modality === Qt.WindowModal,
                    picker.title, dialog.title, Array.from(dialog.nameFilters), [picker.width, picker.height]]);
                root.step = 2;
            } else if (root.step === 2) {
                // It stays open, and asking again while it is open starts nothing over.
                panel.fileError = "kept";
                panel.openFilePicker();
                root.results.push([picker.visible, dialog.visible, panel.fileError]);
                panel.fileError = "";
                root.labelled(panel, "vpn.refresh").forceActiveFocus();
                elsewhere.Window.window.requestActivate();
                root.step = 3;
            } else if (root.step === 3) {
                root.results.push([elsewhere.Window.active, panel.Window.active, path.activeFocus]);
                dialog.rejected();
                root.step = 4;
            } else if (root.step === 4) {
                root.results.push([panel.fileDialogOpen, dialog.visible, panel.Window.active, path.activeFocus]);
                // A late signal, with the picker already closed, changes nothing.
                root.labelled(panel, "vpn.refresh").forceActiveFocus();
                panel.finishFilePicker("file:///tmp/late.conf");
                root.results.push([path.activeFocus, path.text]);
                path.text = "/tmp/wg0.conf";
                path.accepted();
                root.results.push([choose.visible]);
                root.step = 5;
            } else {
                console.log("RESULT " + JSON.stringify(root.results));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.exit(1) }
}
'''
        helper = (
            'import json, pathlib, sys\n'
            'with pathlib.Path(__file__).with_name("calls").open("a", encoding="utf-8") as log:\n'
            '    print(*sys.argv[1:], file=log)\n'
            'print(json.dumps({"active": False, "connected": False, "tunnels": []}))\n'
        )
        payload, calls = self.run_shell(fixture.replace("FIND", QML_FIND), helper)
        shown, opened, window, reopened, away, returned, late, imported = json.loads(payload)
        # The picker is offered only while importing, and the path field takes the focus.
        self.assertEqual(shown, [False, True, False, True])
        # The button shows the dialog, starting in the home folder.
        self.assertEqual(opened, [True, True, True, True])
        messages = load_json(ROOT / "i18n/es.json")
        title = messages["vpn.import"]
        self.assertEqual(window, [True, True, True, True, True, title, title,
                                  [messages["vpn.config_files"] + " (*.conf)"], [680, 480]])
        self.assertEqual(reopened, [True, True, "kept"])
        self.assertEqual(away, [True, False, False])
        # Closing it brings the activation and the focus back to the path field.
        self.assertEqual(returned, [False, False, True, True])
        self.assertEqual(late, [False, ""])
        self.assertEqual(imported, [False])
        self.assertEqual(calls, ["list", "import /tmp/wg0.conf"])

    def test_panel_actions_are_refused_while_the_service_is_busy(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property var services: ({vpn: fake})
    // A stand-in service that stays busy on demand and records what the panel asks of it.
    QtObject {
        id: fake
        property var snapshot: ({active: false,
            tunnels: [{name: "Office", active: false, connected: false, actionable: true}]})
        property string launchError: ""
        property bool busy: true
        property int requests: 0
        property var calls: []
        function run(action: string, value = ""): void {
            calls = calls.concat([[action, value]]);
        }
    }
    FloatingWindow {
        implicitWidth: 360
        implicitHeight: 600
        Loader {
            id: view
            active: !!root.services?.vpn
            sourceComponent: Vpn.Panel { settings: ({}); screen: null; services: root.services }
        }
    }
FIND
    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const panel = view.item;
            if (!panel)
                return;
            const list = root.find(panel, item => item.itemAtIndex !== undefined);
            list.forceLayout();
            const row = list.itemAtIndex(0);
            if (!row)
                return;
            const remove = root.labelled(row, "vpn.delete");
            const choose = root.labelled(panel, "vpn.choose_file");
            const path = root.find(panel, item => item.placeholderText !== undefined);
            const prompt = root.find(panel, item => item.canConfirm !== undefined);
            const confirm = prompt.children[1];
            const importer = root.labelled(panel, "vpn.import");
            const controls = () => [remove.enabled, choose.enabled, prompt.canConfirm, confirm.interactive,
                importer.enabled];
            // Drop the list request made when the panel was created.
            fake.calls = [];
            panel.importing = true;
            panel.deleting = "Office";
            path.text = "/nonexistent/wg0.conf";
            const blocked = controls();
            panel.deleteTunnel();
            panel.importFile();
            panel.openFilePicker();
            const refused = [panel.deleting, path.text, panel.importing, panel.fileDialogOpen, fake.calls];
            fake.busy = false;
            const allowed = controls();
            // Nothing pending and no path: there is nothing to ask for.
            panel.deleting = "";
            path.clear();
            panel.deleteTunnel();
            panel.importFile();
            const empty = fake.calls;
            // Import needs a path only once the field is open, and never works while busy.
            const offered = [importer.enabled];
            panel.importing = false;
            offered.push(importer.enabled);
            fake.busy = true;
            offered.push(importer.enabled);
            fake.busy = false;
            panel.importing = true;
            panel.deleting = "Office";
            panel.deleteTunnel();
            path.text = "/nonexistent/wg0.conf";
            panel.importFile();
            console.log("RESULT " + JSON.stringify([blocked, refused, allowed, empty, fake.calls,
                [path.text, panel.importing], offered]));
            Qt.quit();
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.exit(1) }
}
'''
        payload, _ = self.run_shell(fixture.replace("FIND", QML_FIND), "")
        blocked, refused, allowed, empty, asked, imported, offered = json.loads(payload)
        self.assertEqual(blocked, [False] * 5)
        self.assertEqual(offered, [False, True, False])
        self.assertEqual(refused, ["Office", "/nonexistent/wg0.conf", True, False, []])
        self.assertEqual(allowed, [True] * 5)
        self.assertEqual(empty, [])
        self.assertEqual(asked, [["delete", "Office"], ["import", "/nonexistent/wg0.conf"]])
        # A requested import empties and closes the field.
        self.assertEqual(imported, ["", False])

    def test_panel_rows_reflect_and_switch_each_tunnel(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property var services: ({vpn: fake})
    property var entry: null
    property var results: []
    // A stand-in service that records what the panel asks of it.
    QtObject {
        id: fake
        property var snapshot: ({active: true, tunnels: [
            {name: "Up", active: true, connected: true, actionable: true},
            {name: "Off", active: false, connected: false, actionable: true},
            {name: "Twin", active: false, connected: false, actionable: false},
            {name: "n".repeat(200), active: false, connected: false, actionable: true},
            {name: "Silent", active: true, connected: false, actionable: true}]})
        property string launchError: ""
        property bool busy: false
        property int requests: 0
        property var calls: []
        function run(action: string, value = ""): void {
            calls = calls.concat([[action, value]]);
        }
    }
    FloatingWindow {
        implicitWidth: 360
        implicitHeight: 600
        Loader {
            id: view
            active: !!root.services?.vpn
            sourceComponent: Vpn.Panel { settings: ({}); screen: null; services: root.services }
        }
    }
FIND
    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const panel = view.item;
            if (!panel)
                return;
            const list = root.find(panel, item => item.itemAtIndex !== undefined);
            if (root.entry) {
                // A later tick: the delete button follows the height of its row.
                const [row, remove] = [root.entry.children[0], root.entry.children[1]];
                root.results.push([root.entry.height, remove.y + remove.height / 2]);
                // The row leaves room for the scroll bar, and a gap before the delete button.
                root.results.push([list.width - root.entry.width, remove.x - row.x - row.width,
                    root.entry.width - remove.x - remove.width, Theme.spacing]);
                console.log("RESULT " + JSON.stringify(root.results));
                Qt.quit();
                return;
            }
            const entries = fake.snapshot.tunnels.map((tunnel, index) => {
                list.forceLayout();
                list.positionViewAtIndex(index, ListView.Contain);
                return list.itemAtIndex(index);
            });
            if (entries.some(entry => !entry))
                return;
            list.positionViewAtBeginning();
            const rows = entries.map(entry => entry.children[0]);
            const state = () => rows.map(row => [row.label, row.switchVisible, row.switchChecked,
                row.switchInteractive]);
            const free = state();
            fake.busy = true;
            const busy = state();
            fake.busy = false;
            fake.calls = [];
            rows[0].switchRequested();
            rows[1].switchRequested();
            rows[4].switchRequested();
            const remove = root.labelled(entries[1], "vpn.delete");
            root.results = [free, busy, fake.calls,
                [Qt.colorEqual(remove.contentColor, Theme.muted), Qt.colorEqual(Theme.muted, Theme.text)]];
            root.entry = entries[1];
            rows[1].height = 3 * Theme.rowHeight;
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.exit(1) }
}
'''
        payload, _ = self.run_shell(fixture.replace("FIND", QML_FIND), "")
        free, busy, asked, color, centered, (margin, gap, rest, spacing) = json.loads(payload)
        long = "n" * 120
        # Every row keeps its switch, also the one that cannot be used.
        self.assertEqual(free, [["Up", True, True, True], ["Off", True, False, True],
                                ["Twin", True, False, False], [long, True, False, True],
                                ["Silent", True, True, True]])
        self.assertEqual(busy, [["Up", True, True, False], ["Off", True, False, False],
                                ["Twin", True, False, False], [long, True, False, False],
                                ["Silent", True, True, False]])
        self.assertEqual(asked, [["down", "Up"], ["up", "Off"], ["down", "Silent"]])
        self.assertEqual(color, [True, False])
        height, middle = centered
        self.assertEqual(height, 3 * 28)
        self.assertAlmostEqual(middle, height / 2, delta=1)
        self.assertGreater(spacing, 0)
        self.assertEqual([margin, gap, rest], [spacing, spacing, 0])

    def test_service_is_busy_while_the_installer_launches(self):
        # A stand-in: the real one would open a terminal.
        maintenance = '''
import QtQuick

QtObject {
    property bool probeOnStart: true
    property var data: ({})
    property bool launching: false
    property var calls: []
    signal launchFinished(bool success, bool files)
    function run(action: string, value: string): void {
        calls = calls.concat([[action, value]]);
        launching = true;
    }
}
'''
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    Loader { id: service; source: "core/VpnService.qml" }

    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const vpn = service.item;
            if (!vpn)
                return;
            const maintenance = Array.from(vpn.data).find(object => object.launching !== undefined);
            // Nothing is probed at startup, and the installer is given what the state declares.
            const probe = maintenance.probeOnStart;
            const declared = [false, true].map(installable => {
                vpn.snapshot = {tunnels: [], active: null, connected: null, installable: installable};
                return maintenance.data.foot;
            });
            vpn.launchError = "startmenu.terminal_failed";
            vpn.snapshot = {tunnels: [], active: null, connected: null, installable: false};
            vpn.install();
            const unavailable = [maintenance.calls.length, vpn.launchError, vpn.busy];
            vpn.snapshot = {tunnels: [], active: null, connected: null, installable: true};
            vpn.install();
            const launching = vpn.busy;
            const stale = vpn.launchError;
            vpn.run("list");
            vpn.install();
            const refused = [vpn.requests, maintenance.calls];
            maintenance.launching = false;
            const finished = [true, false].map(success => {
                maintenance.launchFinished(success, false);
                return vpn.launchError;
            });
            console.log("RESULT " + JSON.stringify([launching, stale, refused, vpn.busy, unavailable,
                probe, declared, finished]));
            Qt.quit();
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.exit(1) }
}
'''
        payload, calls = self.run_shell(fixture, "", core_stubs={"MaintenanceService.qml": maintenance})
        self.assertEqual(json.loads(payload), [True, "", [0, [["install-component", "wireguard"]]], False,
                                               [0, "startmenu.terminal_failed", False],
                                               False, [False, True], ["", "startmenu.terminal_failed"]])
        self.assertEqual(calls, [])

    def test_service_is_free_again_when_the_helper_cannot_start(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property int step: 0
    Loader { id: service; source: "core/VpnService.qml" }

    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const vpn = service.item;
            if (!vpn || vpn.busy)
                return;
            if (root.step === 0) {
                // Longer than the kernel accepts for one argument: the process never starts, so it never exits.
                vpn.run("up", "x".repeat(200000));
                root.step = 1;
            } else if (root.step === 1) {
                vpn.run("list");
                root.step = 2;
            } else {
                console.log("RESULT " + JSON.stringify([vpn.requests, vpn.snapshot.active]));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.exit(1) }
}
'''
        helper = (
            'import json, pathlib, sys\n'
            'with pathlib.Path(__file__).with_name("calls").open("a", encoding="utf-8") as log:\n'
            '    print(sys.argv[1], file=log)\n'
            'print(json.dumps({"active": False, "connected": False, "tunnels": []}))\n'
        )
        payload, calls = self.run_shell(fixture, helper)
        self.assertEqual(json.loads(payload), [2, False])
        self.assertEqual(calls, ["list"])

    def test_service_stays_busy_until_the_helper_process_ends(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property int step: 0
    property int ticks: 0
    property var results: []
    Loader { id: service; source: "core/VpnService.qml" }
    ScriptProcess { id: release; script: "../lib/swayshell/vpn.py" }

    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const vpn = service.item;
            if (!vpn)
                return;
            if (root.step === 0) {
                vpn.run("list");
                root.step = 1;
            } else if (root.step === 1 && ++root.ticks === 40) {
                // One second on, the process has started and is still waiting to answer.
                root.results.push(vpn.busy);
                vpn.run("up", "Office");
                root.results.push(vpn.requests);
                release.arguments = ["release"];
                release.running = true;
                root.step = 2;
            } else if (root.step === 2 && !vpn.busy && !release.running) {
                root.results.push(vpn.snapshot.active);
                console.log("RESULT " + JSON.stringify(root.results));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 15000; onTriggered: Qt.exit(1) }
}
'''
        helper = (
            'import json, pathlib, sys, time\n'
            'here = pathlib.Path(__file__)\n'
            'with here.with_name("calls").open("a", encoding="utf-8") as log:\n'
            '    print(*sys.argv[1:], file=log)\n'
            'if sys.argv[1] == "release":\n'
            '    here.with_name("release").touch()\n'
            '    sys.exit()\n'
            'deadline = time.monotonic() + 10\n'
            'while not here.with_name("release").exists() and time.monotonic() < deadline:\n'
            '    time.sleep(0.02)\n'
            'print(json.dumps({"active": False, "connected": False, "tunnels": []}))\n'
        )
        payload, calls = self.run_shell(fixture, helper)
        # Busy while the process runs, so a second action is not accepted; free once it ends.
        self.assertEqual(json.loads(payload), [True, 1, False])
        self.assertEqual(calls, ["list", "release"])

    def test_service_reports_a_failed_or_unreadable_answer_as_a_failed_list(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property var actions: ["ok", "fails", "ok", "garbage"]
    property var results: []
    property int step: 0
    Loader { id: service; source: "core/VpnService.qml" }

    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const vpn = service.item;
            if (!vpn || vpn.busy)
                return;
            if (root.step > 0)
                root.results.push(vpn.snapshot);
            if (root.step < root.actions.length) {
                vpn.run("up", root.actions[root.step]);
                root.step += 1;
            } else {
                console.log("RESULT " + JSON.stringify(root.results));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.exit(1) }
}
'''
        read = {"active": False, "connected": False, "tunnels": []}
        # "fails" answers with a readable state but a failure status, which does not count.
        helper = (
            'import sys\n'
            f'print("not json" if sys.argv[2] == "garbage" else {json.dumps(read)!r})\n'
            'sys.exit(sys.argv[2] == "fails")\n'
        )
        payload, _ = self.run_shell(fixture, helper)
        failed = {"tunnels": [], "active": None, "connected": None, "message": "vpn.list_failed"}
        self.assertEqual(json.loads(payload), [read, failed, read, failed])

    def test_failed_recheck_keeps_the_last_state(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property bool started: false
    property int quiet: 0
    Loader {
        id: service
        source: "core/VpnService.qml"
        onLoaded: {
            item.fastInterval = 20;
            item.slowInterval = 20;
        }
    }
    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const vpn = service.item;
            if (!vpn || vpn.busy)
                return;
            if (!root.started) {
                root.started = true;
                vpn.run("list");
            } else if (vpn.checks === vpn.maxChecks && ++root.quiet === 40) {
                // One second after the last recheck was asked for, its answer has arrived.
                console.log("RESULT " + JSON.stringify(vpn.snapshot));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 15000; onTriggered: Qt.exit(1) }
}
'''
        tunnel = {"name": "Office", "active": True, "connected": False, "actionable": True}
        first = {"active": True, "connected": False, "tunnels": [tunnel]}
        later = {"active": False, "connected": False, "tunnels": []}
        # The first query succeeds; every recheck answers with another state and a failure status.
        helper = (
            'import pathlib, sys\n'
            'asked = pathlib.Path(__file__).with_name("asked")\n'
            'if asked.exists():\n'
            f'    print({json.dumps(later)!r})\n'
            '    sys.exit(1)\n'
            'asked.touch()\n'
            f'print({json.dumps(first)!r})\n'
        )
        payload, _ = self.run_shell(fixture, helper)
        self.assertEqual(json.loads(payload), first)

    def test_panel_notices_and_controls_follow_the_state(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property var services: ({vpn: fake})
    // A stand-in service that records what the panel asks of it.
    QtObject {
        id: fake
        property var snapshot: ({active: false, tunnels: [], dependency: "vpn.tools_missing",
            installable: false, message: "vpn.delete_failed"})
        property string launchError: ""
        property bool busy: false
        property int requests: 0
        property var calls: []
        function run(action: string, value = ""): void {
            calls = calls.concat([[action, value]]);
        }
    }
    FloatingWindow {
        implicitWidth: 360
        implicitHeight: 600
        Loader {
            id: view
            active: !!root.services?.vpn
            sourceComponent: Vpn.Panel { settings: ({}); screen: null; services: root.services }
        }
        // What a text gets when the panel sets no font and no wrapping.
        Text { id: unset; visible: false }
    }
FIND
    function line(panel: Item, key: string): Item {
        return find(panel, item => item.textFormat !== undefined && item.text === I18n.t(key));
    }

    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const panel = view.item;
            if (!panel)
                return;
            const styles = ["vpn.delete_failed", "vpn.tools_missing", "vpn.terminal_required"].map(key => {
                const text = root.line(panel, key);
                return [text.visible, text.textFormat === Text.PlainText, text.font.family === Theme.fontFamily,
                    text.font.pixelSize === Theme.bodyFontSize, text.wrapMode === Text.Wrap,
                    text.width === text.parent.width, Qt.colorEqual(text.color, Theme.warning),
                    Qt.colorEqual(text.color, Theme.muted)];
            });
            const defaults = [unset.font.family !== Theme.fontFamily,
                unset.font.pixelSize !== Theme.bodyFontSize, unset.wrapMode !== Text.Wrap,
                !Qt.colorEqual(Theme.warning, Theme.muted)];
            const install = root.labelled(panel, "vpn.install");
            const terminal = root.line(panel, "vpn.terminal_required");
            const refresh = root.labelled(panel, "vpn.refresh");
            const importer = root.labelled(panel, "vpn.import");
            const path = root.find(panel, item => item.placeholderText !== undefined);
            const installing = [];
            const show = (state, busy = false) => {
                fake.snapshot = Object.assign({active: false, tunnels: []}, state);
                fake.busy = busy;
                installing.push([install.visible, install.enabled, terminal.visible, refresh.enabled]);
            };
            const missing = {dependency: "vpn.tools_missing"};
            show(Object.assign({installable: false}, missing));
            show(Object.assign({installable: true}, missing));
            show(Object.assign({installable: true}, missing), true);
            show(Object.assign({installable: true}, missing));
            // A state that does not say whether it can be installed cannot.
            show(missing);
            show({installable: true});
            show({installable: false});
            const offered = [null, false, true].map(active => {
                fake.snapshot = {active: active, tunnels: []};
                return importer.visible;
            });
            const hidden = path.visible;
            importer.clicked();
            const shown = [path.visible, path.enabled, path.Accessible.name === I18n.t("vpn.path"),
                path.placeholderText === I18n.t("vpn.path")];
            fake.busy = true;
            const blocked = path.enabled;
            fake.busy = false;
            fake.calls = [];
            refresh.clicked();
            console.log("RESULT " + JSON.stringify([styles, defaults, installing, offered, hidden, shown,
                blocked, fake.calls]));
            Qt.quit();
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.exit(1) }
}
'''
        payload, _ = self.run_shell(fixture.replace("FIND", QML_FIND), "")
        styles, defaults, installing, offered, hidden, shown, blocked, asked = json.loads(payload)
        # Status, missing dependency and terminal hint: plain, themed text wrapped to the panel's width.
        self.assertEqual(styles, [[True] * 6 + [True, False], [True] * 6 + [True, False],
                                  [True] * 6 + [False, True]])
        self.assertEqual(defaults, [True] * 4)
        # Install button shown and usable, terminal hint shown, refresh usable.
        self.assertEqual(installing, [
            [True, False, True, True], [True, True, False, True], [True, False, False, False],
            [True, True, False, True], [True, False, True, True],
            [False, True, False, True], [False, False, False, True],
        ])
        # Importing is offered once the state is known.
        self.assertEqual(offered, [False, True, True])
        self.assertFalse(hidden)
        self.assertEqual(shown, [True] * 4)
        self.assertFalse(blocked)
        self.assertEqual(asked, [["list", ""]])

    def test_panel_requests_state_and_widget_changes_icon_without_text(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property string inactiveIcon: ""
    property string pendingIcon: ""
    property color pendingColor
    property int step: 0
    property var services: ({vpn: service.item})
    Loader { id: service; source: "core/VpnService.qml" }
    Loader {
        active: root.step > 0
        sourceComponent: Vpn.Panel { settings: ({}); screen: null; services: root.services }
    }
    Vpn.Widget { id: widget; settings: ({}); screen: null; services: root.services }

    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const monitor = service.item;
            if (!monitor || monitor.busy)
                return;
            if (root.step === 0 && widget.stateName === "unknown" && !widget.showText) {
                root.step = 1;
            } else if (root.step === 1 && widget.stateName === "inactive") {
                root.inactiveIcon = widget.icon;
                root.step = 2;
                monitor.run("up", "Office");
            } else if (root.step === 2 && widget.stateName === "connecting") {
                root.pendingIcon = widget.icon;
                root.pendingColor = widget.contentColor;
                root.step = 3;
            } else if (root.step === 3 && widget.stateName === "active") {
                console.log("RESULT " + JSON.stringify([widget.showText, root.inactiveIcon, root.pendingIcon,
                    widget.icon, Qt.colorEqual(root.pendingColor, widget.contentColor)]));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.quit() }
}
'''
        # "up" raises the profile without an answer; the service's own recheck then sees traffic.
        helper = (
            'import json, pathlib, sys\n'
            'raised = pathlib.Path(__file__).with_name("raised")\n'
            'if sys.argv[1] == "up":\n'
            '    raised.touch()\n'
            'active = raised.exists()\n'
            'connected = active and sys.argv[1] == "list"\n'
            'tunnel = {"name": "Office", "active": active, "connected": connected, "actionable": True}\n'
            'print(json.dumps({"active": active, "connected": connected, "tunnels": [tunnel]}))\n'
        )
        payload, _ = self.run_shell(fixture, helper)
        show_text, inactive_icon, pending_icon, active_icon, same_color = json.loads(payload)
        self.assertFalse(show_text)
        self.assertTrue(inactive_icon and pending_icon and active_icon)
        self.assertEqual(len({inactive_icon, pending_icon, active_icon}), 3)
        self.assertFalse(same_color)

    def test_widget_shows_the_wireguard_icon_only_while_a_wireguard_tunnel_is_active(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import qs.ui
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property var seen: ({})
    property int step: 0
    property var services: ({vpn: service.item})
    Loader { id: service; source: "core/VpnService.qml" }
    Vpn.Widget { id: widget; settings: ({}); screen: null; services: root.services }

    function find(item: Item, matches: var): Item {
        if (matches(item))
            return item;
        for (const child of item.children) {
            const found = find(child, matches);
            if (found)
                return found;
        }
        return null;
    }

    function snap(name: string): void {
        const button = find(widget, child => child.hasImage !== undefined);
        const next = Object.assign({}, seen);
        next[name] = [String(widget.iconSource), widget.iconTone, widget.tooltip, button ? button.hasImage : null,
            service.item.requests];
        seen = next;
    }

    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            const monitor = service.item;
            if (!monitor || monitor.busy)
                return;
            if (root.step === 0 && widget.stateName === "unknown") {
                root.snap("unknown");
                root.step = 1;
                monitor.run("list");
            } else if (root.step === 1 && widget.stateName === "inactive") {
                root.snap("inactive");
                root.step = 2;
                monitor.run("up", "Office");
            } else if (root.step === 2 && widget.stateName === "connecting") {
                root.snap("connecting");
                root.step = 3;
            } else if (root.step === 3 && widget.stateName === "active") {
                root.snap("active");
                console.log("RESULT " + JSON.stringify(root.seen));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.quit() }
}
'''
        helper = (
            'import json, pathlib, sys\n'
            'raised = pathlib.Path(__file__).with_name("raised")\n'
            'if sys.argv[1] == "up":\n'
            '    raised.touch()\n'
            'active = raised.exists()\n'
            'connected = active and sys.argv[1] == "list"\n'
            'tunnel = {"name": "Office", "kind": "wireguard", "active": active, "connected": connected,\n'
            '          "actionable": True}\n'
            'print(json.dumps({"active": active, "connected": connected, "tunnels": [tunnel]}))\n'
        )
        payload, _ = self.run_shell(fixture, helper)
        seen = json.loads(payload)
        # Nothing is read at startup: the first state has no icon and no request was made for it.
        self.assertEqual(seen["unknown"][0], "")
        self.assertEqual(seen["unknown"][1], "")
        self.assertEqual(seen["unknown"][4], 0)
        self.assertEqual(seen["inactive"][0], "")
        self.assertFalse(seen["inactive"][3])
        for state in ("connecting", "active"):
            with self.subTest(state=state):
                source, tone, tooltip, loaded, _ = seen[state]
                self.assertTrue(source.endswith("/icons/vpn/wireguard.svg"), source)
                self.assertEqual(tone, "dark")
                self.assertTrue(tooltip.endswith(" · WireGuard"), tooltip)
                self.assertTrue(loaded)

    def test_widget_has_no_wireguard_icon_for_a_tunnel_that_is_not_declared_wireguard(self):
        fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "modules/vpn" as Vpn

ShellRoot {
    id: root
    property var services: ({vpn: service.item})
    Loader {
        id: service
        source: "core/VpnService.qml"
        onLoaded: item.run("list")
    }
    Vpn.Widget { id: widget; settings: ({}); screen: null; services: root.services }
    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            if (service.item && !service.item.busy && widget.stateName === "active") {
                console.log("RESULT " + JSON.stringify([String(widget.iconSource), widget.tooltip]));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 8000; onTriggered: Qt.quit() }
}
'''
        helper = (
            'import json\n'
            'tunnel = {"name": "Office", "kind": "other", "active": True, "connected": True, "actionable": True}\n'
            'print(json.dumps({"active": True, "connected": True, "tunnels": [tunnel]}))\n'
        )
        payload, _ = self.run_shell(fixture, helper)
        source, tooltip = json.loads(payload)
        self.assertEqual(source, "")
        self.assertNotIn("WireGuard", tooltip)
