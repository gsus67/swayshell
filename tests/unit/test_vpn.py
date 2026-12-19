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


class VpnTests(unittest.TestCase):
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
        self.assertEqual(vpn.parse_connections(output), [
            {"name": r"Office: West\East", "active": True, "actionable": True},
            {"name": "Casa", "active": False, "actionable": True},
            {"name": "Lab", "active": False, "actionable": False},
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
        off = [{"name": "Office", "active": False, "actionable": True}]
        on = [{"name": "Office", "active": True, "actionable": True}]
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
        old = [{"name": "Office", "active": True, "actionable": True}]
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
                self.assertEqual(result["tunnels"], [{"name": "wg0", "active": active, "actionable": True}])
                self.assertIs(result["active"], active)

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
                    patch.object(vpn, "executable", return_value=True), \
                    patch.object(vpn, "wireguard_supported", return_value=True), \
                    patch.object(vpn, "_nmcli", side_effect=nmcli):
                source = Path(directory) / "wg0.conf"
                source.write_bytes(b"[Interface]\n")
                result = vpn.snapshot(["import", str(source)])
                self.assertEqual(result["message"], message)
                self.assertIs(result["active"], active)

    def test_errors_after_an_action_show_the_real_state(self):
        old = [{"name": "Office", "active": True, "actionable": True}]
        new = [{"name": "Office", "active": False, "actionable": True}]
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
        old = [{"name": "Office", "active": False, "actionable": True}]
        new = [{"name": "Office", "active": True, "actionable": True}]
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
            } else if (root.step === 2 && widget.stateName === "active") {
                console.log("RESULT " + JSON.stringify([widget.showText, root.inactiveIcon, widget.icon]));
                Qt.quit();
            }
        }
    }
    Timer { running: true; interval: 5000; onTriggered: Qt.quit() }
}
'''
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
            helper.write_text(
                'import json, sys\nprint(json.dumps({"active": sys.argv[1] == "up", "tunnels": []}))\n',
                encoding="utf-8",
            )
            (shell / "shell.qml").write_text(fixture, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            process = subprocess.run(  # noqa: S603 - resolved quickshell, local test fixture
                [QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env,
                text=True, capture_output=True, timeout=10,
            )
        output = process.stdout + process.stderr
        self.assertEqual(process.returncode, 0, output)
        self.assertNotRegex(output, r"ReferenceError|TypeError|Binding loop")
        payload = next((line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line), "[]")
        show_text, inactive_icon, active_icon = json.loads(payload)
        self.assertFalse(show_text)
        self.assertTrue(inactive_icon and active_icon)
        self.assertNotEqual(inactive_icon, active_icon)
