import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT / "lib"))

from swayshell import vpn
from swayshell.config import load_json, validate_config
from swayshell.manifest import discover
from swayshell.resolve import resolve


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
                {"name": r"Office: West\East", "active": True, "connected": False, "actionable": True},
                {"name": "Casa", "active": False, "connected": False, "actionable": True},
                {"name": "Lab", "active": False, "connected": False, "actionable": False},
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
        with patch.object(vpn, "_run_nmcli", side_effect=["wireguard\n", None, None]) as command:
            vpn.set_connection("down", name)
        self.assertEqual(command.call_args_list[1].args,
                         ("--wait", "15", "connection", "down", "id", name))

    def test_user_choice_is_remembered_as_autoconnect(self):
        for action, autoconnect in (("up", "yes"), ("down", "no")):
            with self.subTest(action=action), \
                    patch.object(vpn, "_run_nmcli", side_effect=["wireguard\n", None, None]) as command:
                vpn.set_connection(action, "Office")
            self.assertEqual([call.args for call in command.call_args_list[1:]], [
                ("--wait", "15", "connection", action, "id", "Office"),
                ("connection", "modify", "id", "Office", "connection.autoconnect", autoconnect),
            ])

    def test_failed_action_is_not_remembered(self):
        with patch.object(vpn, "_run_nmcli",
                          side_effect=["wireguard\n", vpn.VpnError("vpn.action_failed")]) as command:
            with self.assertRaisesRegex(vpn.VpnError, "vpn.action_failed"):
                vpn.set_connection("up", "Office")
        self.assertEqual(command.call_count, 2)

    def test_turning_off_an_inactive_tunnel_is_remembered(self):
        off = [{"name": "Office", "active": False, "connected": False, "actionable": True}]
        on = [{"name": "Office", "active": True, "connected": True, "actionable": True}]
        modify = ("connection", "modify", "id", "Office", "connection.autoconnect", "no")
        for tunnels, fails in ((off, False), (on, True)):
            with self.subTest(fails=fails), \
                    patch.object(vpn, "list_connections", return_value=tunnels), \
                    patch.object(vpn, "_run_nmcli", side_effect=[
                        "wireguard\n", vpn.VpnError("vpn.action_failed"), None,
                    ]) as command:
                if fails:
                    with self.assertRaisesRegex(vpn.VpnError, "vpn.action_failed"):
                        vpn.set_connection("down", "Office")
                else:
                    vpn.set_connection("down", "Office")
                self.assertEqual(command.call_args_list[-1].args, modify)

    def test_failed_reread_keeps_the_error_of_a_failed_turn_off(self):
        with patch.object(vpn, "list_connections", side_effect=vpn.VpnError("vpn.list_failed")), \
                patch.object(vpn, "_run_nmcli", side_effect=[
                    "wireguard\n", vpn.VpnError("vpn.action_failed"), None,
                ]):
            with self.assertRaisesRegex(vpn.VpnError, "vpn.action_failed"):
                vpn.set_connection("down", "Office")

    def test_failed_save_is_reported_as_such(self):
        # The last case: "down" fails and saving the choice fails too.
        for action, down_code in (("up", 0), ("down", 0), ("down", 1)):
            def nmcli(*arguments, **_):
                code = 0
                if arguments[:2] == ("connection", "modify"):
                    code = 1
                elif arguments[2:4] == ("connection", "down"):
                    code = down_code
                return subprocess.CompletedProcess(arguments, code, "wireguard\n")

            with self.subTest(action=action, down_code=down_code), \
                    patch.object(vpn, "_nmcli", side_effect=nmcli):
                with self.assertRaisesRegex(vpn.VpnError, "vpn.remember_failed"):
                    vpn.set_connection(action, "Office")

    def test_failed_reread_after_an_action_hides_the_stale_state(self):
        old = [{"name": "Office", "active": True, "connected": True, "actionable": True}]
        # The failure of the action, if there is one, matters more than the one of the reread.
        for arguments, action, failure, message in (
            (["down", "Office"], "set_connection", None, "vpn.list_failed"),
            (["down", "Office"], "set_connection", "vpn.action_failed", "vpn.action_failed"),
            (["down", "Office"], "set_connection", "vpn.remember_failed", "vpn.remember_failed"),
            (["import", "/tmp/wg0.conf"], "import_config", "vpn.import_failed", "vpn.import_failed"),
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
            (0, 0, 1, "vpn.import_failed"), (1, 0, 1, "vpn.remember_failed"),
            (1, 4, 1, "vpn.remember_failed"),
        ):
            commands = []

            def nmcli(*arguments, **_):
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
                return subprocess.CompletedProcess(arguments, code, output)

            def shrunk(descriptor, size, alias):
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
                                 [{"name": "wg0", "active": active, "connected": False, "actionable": True}])
                self.assertIs(result["active"], active)
                self.assertIs(result["connected"], False)

    def test_imported_profile_left_connected_is_reported(self):
        uuid = "0b9d6f0e-1c2a-4b3c-8d4e-5f6a7b8c9d0e"
        read = ("-t", "-g", "UUID", "connection", "show", "--active")
        import_descriptor = vpn._import_descriptor
        # "down" fails: what counts is whether the new profile is still active.
        for active, read_code, missing, message in (
            (True, 0, 0, "vpn.action_failed"), (False, 0, 0, ""),
            (False, 1, 0, "vpn.action_failed"), (True, 0, 1, "vpn.import_failed"),
        ):
            def nmcli(*arguments, **_):
                output, code = "", 0
                if arguments[:2] == ("connection", "import"):
                    Path(arguments[-1]).read_bytes()
                    output = f"Connection 'wg0' ({uuid}) successfully added.\n"
                elif arguments[2:4] == ("connection", "down"):
                    code = 4
                elif arguments == read:
                    output, code = f"{uuid}\n" if active else "", read_code
                elif arguments[-2:] == ("connection", "show"):
                    output = f"wg0:wireguard:{'wg0' if active else ''}\n"
                return subprocess.CompletedProcess(arguments, code, output)

            def shrunk(descriptor, size, alias):
                return import_descriptor(descriptor, size + missing, alias)

            with self.subTest(active=active, read_code=read_code, missing=missing), \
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
                        patch.object(vpn, "_run_nmcli", side_effect=[None, down, ""]) as command:
                    vpn.import_config(str(source))
                    self.assertEqual([call.args for call in command.call_args_list], [
                        ("connection", "modify", "uuid", uuid, "connection.autoconnect", "no"),
                        ("--wait", "15", "connection", "down", "uuid", uuid),
                        *([("-t", "-g", "UUID", "connection", "show", "--active")] if down else []),
                    ])
            with patch.object(vpn, "_import_descriptor", return_value="unexpected\n"), \
                    patch.object(vpn, "_run_nmcli") as command:
                with self.assertRaisesRegex(vpn.VpnError, "vpn.remember_failed"):
                    vpn.import_config(str(source))
                command.assert_not_called()

    def test_action_rechecks_connection_type(self):
        with patch.object(vpn, "_run_nmcli", return_value="802-3-ethernet\n") as command:
            with self.assertRaisesRegex(vpn.VpnError, "vpn.action_failed"):
                vpn.set_connection("up", "Office")
        self.assertEqual(command.call_count, 1)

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
            sources = (
                root / "link.conf", root / "parent/wg0.conf", root / "dir.conf",
                root / "fifo.conf", root / "big.conf", root / "missing.conf", root / "../wg0.conf",
                Path("wg0.conf"),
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

            def receive(*args, failure, capture, descriptors):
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
            launch.assert_called_once_with(command, check=False)
            entrypoint.__globals__["package_command"].assert_called_with(
                context, True, ("wireguard-tools", "NetworkManager"),
                ("wireguard-tools", "NetworkManager"), assume_yes=True,
            )


@unittest.skipUnless(QS, "quickshell required to check VPN icon bindings")
class VpnQmlTests(unittest.TestCase):
    def run_shell(self, fixture, helper_source):
        """Run a fixture shell with a fake helper; return its RESULT payload and the helper's call log."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            for name in ("core", "ui", "modules"):
                (shell / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("i18n", "themes"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            helper = root / "lib/swayshell/vpn.py"
            helper.parent.mkdir(parents=True)
            helper.write_text(helper_source, encoding="utf-8")
            (shell / "shell.qml").write_text(fixture, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            process = subprocess.run(  # noqa: S603 - resolved quickshell, local test fixture
                [QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env,
                text=True, capture_output=True, timeout=45,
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

    function listView(item: Item): Item {
        if (item.itemAtIndex !== undefined)
            return item;
        for (const child of item.children) {
            const found = listView(child);
            if (found)
                return found;
        }
        return null;
    }

    Timer {
        running: true
        repeat: true
        interval: 25
        onTriggered: {
            if (!panel.item || service.item.busy || !service.item.snapshot.tunnels.length)
                return;
            const view = root.listView(panel.item);
            // Rows below the list's height are only cached, and the cache fills asynchronously:
            // scroll to each row so it exists, and read it before moving on.
            const rows = service.item.snapshot.tunnels.map((tunnel, index) => {
                view.forceLayout();
                view.positionViewAtIndex(index, ListView.Contain);
                const row = view.itemAtIndex(index);
                return row ? [row.contextLabel, row.height === Theme.menuDetailHeight,
                    row.contextLabel !== "" && root.contextText(row).truncated] : null;
            });
            if (rows.some(row => !row))
                return;
            console.log("RESULT " + JSON.stringify([rows.map(row => row[0]), rows.map(row => row[1]),
                rows.map(row => row[2])]));
            Qt.quit();
        }
    }
    Timer {
        running: true
        interval: 8000
        onTriggered: {
            const view = panel.item ? root.listView(panel.item) : null;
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
                payload, _ = self.run_shell(fixture.replace("LANGUAGE", language), f"print({snapshot!r})\n")
                labels, two_lines, truncated = json.loads(payload)
                self.assertEqual(labels, [connecting, both, "", duplicate, ""])
                # Only a row with a second line takes the taller height that fits it.
                self.assertEqual(two_lines, [True, True, False, True, False])
                # Every second line is read whole, also the one that states two things.
                self.assertEqual(truncated, [False] * len(tunnels))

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
