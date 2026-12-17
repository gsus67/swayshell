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
        with patch.object(vpn, "_run_nmcli", side_effect=["wireguard\n", None]) as command:
            vpn.set_connection("down", name)
        self.assertEqual(command.call_args.args, ("--wait", "15", "connection", "down", "id", name))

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

            def receive(*args, failure, descriptors):
                self.assertEqual(args[:-1], ("connection", "import", "type", "wireguard", "file"))
                self.assertEqual(failure, "vpn.import_failed")
                alias = Path(args[-1])
                aliases.append(alias)
                self.assertEqual(alias.name, source.name)
                self.assertEqual(stat.S_IMODE(alias.parent.stat().st_mode), 0o700)
                self.assertTrue(stat.S_ISFIFO(os.fstat(descriptors[0]).st_mode))
                # A writer growing the selected file cannot pass extra data to nmcli.
                with source.open("ab") as file:
                    file.write(b"larger")
                self.assertEqual(alias.read_bytes(), payload)

            with patch.object(vpn, "_run_nmcli", side_effect=receive):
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
