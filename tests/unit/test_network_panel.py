import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
QS = shutil.which("quickshell") or shutil.which("qs")
UUID = "aabbccdd-1111-2222-3333-444444444444"


@unittest.skipUnless(NODE, "node requerido para probar NetworkModel.js")
class NetworkPanelModelTests(unittest.TestCase):
    """Pure validation and argv builders from NetworkModel.js. nmcli is never executed here."""

    def call(self, function, *args):
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local model, data on stdin
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const context = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
                const input = JSON.parse(fs.readFileSync(0, 'utf8'));
                console.log(JSON.stringify(context[input.function](...input.args)));
            """, str(ROOT / "shell/core/NetworkModel.js")],
            input=json.dumps({"function": function, "args": list(args)}),
            text=True, capture_output=True, check=True, timeout=5,
        )
        return json.loads(result.stdout)

    def test_ipv4_accepts_only_plain_dotted_quads(self):
        # Dato de prueba positivo: 0.0.0.0 es una IPv4 válida, no un bind de red.
        for good in ["0.0.0.0", "192.168.1.20", "255.255.255.255", "10.0.0.1"]:  # noqa: S104
            with self.subTest(good=good):
                self.assertTrue(self.call("validIpv4", good))
        for bad in ["01.2.3.4", "256.1.1.1", "1.2.3", "1.2.3.4.5", "1.2.3.4 ", "1.2.3.4;id",
                    "1.2.3.-4", "+1.2.3.4", "", None, 7]:
            with self.subTest(bad=bad):
                self.assertFalse(self.call("validIpv4", bad))

    def test_address_needs_valid_ip_and_prefix_1_to_32(self):
        self.assertTrue(self.call("validAddress", "192.168.1.20/24"))
        self.assertTrue(self.call("validAddress", "10.0.0.1/32"))
        for bad in ["192.168.1.20", "/24", "192.168.1.20/0", "192.168.1.20/33", "192.168.1.20/24x",
                    "192.168.1.300/24", "192.168.1.20/-1", None]:
            with self.subTest(bad=bad):
                self.assertFalse(self.call("validAddress", bad))

    def test_gateway_may_be_empty_otherwise_must_be_ipv4(self):
        self.assertTrue(self.call("validGateway", ""))
        self.assertTrue(self.call("validGateway", "192.168.1.1"))
        self.assertFalse(self.call("validGateway", "gateway.local"))
        self.assertFalse(self.call("validGateway", "192.168.1.1/24"))

    def test_dns_list_splits_and_rejects_bad_or_too_many_entries(self):
        self.assertEqual(self.call("dnsList", "1.1.1.1, 1.0.0.1;9.9.9.9 4.4.4.4"),
                         ["1.1.1.1", "1.0.0.1", "9.9.9.9", "4.4.4.4"])
        for bad in ["", "   ", "1.1.1.1 example.com", "1.1.1.1 1.0.0.1 9.9.9.9 4.4.4.4 8.8.8.8", None]:
            with self.subTest(bad=bad):
                self.assertIsNone(self.call("dnsList", bad))

    def test_dns_presets_and_modes(self):
        self.assertEqual(self.call("dnsServers", "cloudflare", ""), ["1.1.1.1", "1.0.0.1"])
        self.assertEqual(self.call("dnsServers", "google", ""), ["8.8.8.8", "8.8.4.4"])
        self.assertEqual(self.call("dnsServers", "dhcp", "1.1.1.1"), [])
        self.assertEqual(self.call("dnsServers", "custom", "9.9.9.9"), ["9.9.9.9"])
        self.assertIsNone(self.call("dnsServers", "custom", "bad"))
        self.assertIsNone(self.call("dnsServers", "toString", ""))

    def test_ipv4_plan_updates_only_edited_groups(self):
        untouched = {"method": "auto", "address": "", "gateway": "", "dnsMode": "dhcp", "dns": ""}
        self.assertEqual(self.call("ipv4Plan", UUID, untouched), [])
        self.assertEqual(self.call("ipv4Plan", UUID, {**untouched, "dnsEdited": True, "dnsMode": "google"}),
                         ["connection", "modify", "uuid", UUID, "ipv4.dns", "8.8.8.8,8.8.4.4",
                          "ipv4.ignore-auto-dns", "yes"])
        manual = {**untouched, "addressEdited": True, "method": "manual",
                  "address": "192.168.1.20/24", "gateway": "192.168.1.1"}
        self.assertEqual(self.call("ipv4Plan", UUID, manual)[4:],
                         ["ipv4.method", "manual", "ipv4.addresses", "192.168.1.20/24",
                          "ipv4.gateway", "192.168.1.1"])
        self.assertEqual(self.call("ipv4Reactivate", UUID, "aaaaaaaa-1111-2222-3333-444444444444\n"), [])
        self.assertEqual(self.call("ipv4Reactivate", UUID, UUID + "\n"),
                         ["connection", "up", "uuid", UUID])

    def test_ipv4_plan_refuses_any_invalid_part(self):
        good = {"method": "manual", "address": "192.168.1.20/24", "gateway": "192.168.1.1",
                "dnsMode": "dhcp", "dns": "", "addressEdited": True, "dnsEdited": True}
        cases = [
            (UUID, {**good, "method": "shell"}),
            (UUID, {**good, "address": "192.168.1.20"}),
            (UUID, {**good, "gateway": "not-an-ip"}),
            (UUID, {**good, "dnsMode": "custom", "dns": "1.1.1.1; reboot"}),
            ("--ask", good),
            ("x;touch /tmp/x", good),
            (UUID, None),
        ]
        for uuid, cfg in cases:
            with self.subTest(uuid=uuid, cfg=cfg):
                self.assertEqual(self.call("ipv4Plan", uuid, cfg), [])

    def test_global_dns_plan_modes_and_active_reactivation(self):
        wifi_uuid = UUID
        wired_uuid = "11111111-1111-2222-3333-444444444444"
        saved = [
            {"name": "cafe", "uuid": wifi_uuid, "type": "802-11-wireless"},
            {"name": "Wired connection 1", "uuid": wired_uuid, "type": "802-3-ethernet"},
        ]
        self.assertEqual(self.call("globalDnsPlan", saved, "dhcp", "", wifi_uuid + "\n"), [
            ["connection", "modify", "uuid", wifi_uuid, "ipv4.dns", "", "ipv4.ignore-auto-dns", "no"],
            ["connection", "modify", "uuid", wired_uuid, "ipv4.dns", "", "ipv4.ignore-auto-dns", "no"],
            ["connection", "up", "uuid", wifi_uuid],
        ])
        self.assertEqual(self.call("globalDnsPlan", saved, "cloudflare", "", wired_uuid + "\n"), [
            ["connection", "modify", "uuid", wifi_uuid, "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "modify", "uuid", wired_uuid, "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "up", "uuid", wired_uuid],
        ])
        self.assertEqual(self.call("globalDnsPlan", saved, "google", "", ""), [
            ["connection", "modify", "uuid", wifi_uuid, "ipv4.dns", "8.8.8.8,8.8.4.4", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "modify", "uuid", wired_uuid, "ipv4.dns", "8.8.8.8,8.8.4.4", "ipv4.ignore-auto-dns", "yes"],
        ])
        self.assertEqual(self.call("globalDnsPlan", saved, "custom", "9.9.9.9, 149.112.112.112", [wifi_uuid, wired_uuid]), [
            ["connection", "modify", "uuid", wifi_uuid, "ipv4.dns", "9.9.9.9,149.112.112.112", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "modify", "uuid", wired_uuid, "ipv4.dns", "9.9.9.9,149.112.112.112", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "up", "uuid", wifi_uuid],
            ["connection", "up", "uuid", wired_uuid],
        ])

    def test_global_dns_plan_rejects_invalid_mode_or_custom_dns(self):
        saved = [{"name": "cafe", "uuid": UUID}]
        cases = [
            ("custom", ""),
            ("custom", "   "),
            ("custom", "999.1.1.1"),
            ("custom", "1.1.1.1; reboot"),
            ("custom", "1.1.1.1 1.0.0.1 8.8.8.8 8.8.4.4 9.9.9.9"),
            ("custom", None),
            ("unknown", ""),
            ("toString", ""),
            ("", ""),
            (None, ""),
        ]
        for mode, custom in cases:
            with self.subTest(mode=mode, custom=custom):
                self.assertEqual(self.call("globalDnsPlan", saved, mode, custom, UUID + "\n"), [])
        self.assertEqual(self.call("globalDnsPlan", [], "cloudflare", "", UUID + "\n"), [])
        self.assertEqual(self.call("globalDnsPlan", None, "cloudflare", "", UUID + "\n"), [])

    def test_global_dns_plan_excludes_swayshell_hotspot(self):
        hotspot_uuid = "bbbbbbbb-1111-2222-3333-444444444444"
        wired_uuid = "eeeeeeee-1111-2222-3333-444444444444"
        active = "\n".join([UUID, hotspot_uuid]) + "\n"
        mixed = [
            {"name": "swayshell-hotspot", "uuid": hotspot_uuid},
            {"name": "bad", "uuid": "--ask"},
            {"name": "cafe", "uuid": UUID},
            {"name": "cafe-dup", "uuid": UUID},
            {"name": "eth", "uuid": wired_uuid},
        ]
        self.assertEqual(self.call("globalDnsPlan", mixed, "cloudflare", "", active), [
            ["connection", "modify", "uuid", UUID, "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "modify", "uuid", wired_uuid, "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "up", "uuid", UUID],
        ])
        only_hotspot = [
            {"name": "swayshell-hotspot", "uuid": hotspot_uuid},
        ]
        self.assertEqual(self.call("globalDnsPlan", only_hotspot, "dhcp", "", active), [])

    def test_hotspot_plan_and_qr_and_copy_keep_password_out_of_arguments(self):
        sample = " fake: \\ wifi= "
        plan = self.call("hotspotPlan", "wlan0", "SwayShell", sample)
        self.assertIn("save", plan[0])
        self.assertEqual(plan[0][plan[0].index("save") + 1], "no")
        self.assertEqual(plan[0][plan[0].index("802-11-wireless-security.psk-flags") + 1], "2")
        activate = self.call("hotspotActivateArgs", UUID)
        self.assertEqual(activate[-2:], ["passwd-file", "/dev/stdin"])
        qr = self.call("qrArgs", "SwayShell", sample)
        copy = self.call("copyArgs", sample)
        self.assertEqual(qr, ["/usr/bin/qrencode", "-t", "SVG", "-o", "-"])
        self.assertEqual(copy, ["/usr/bin/wl-copy", "--sensitive"])
        for args in plan + [activate, qr, copy]:
            self.assertFalse(any(sample in arg or arg.startswith("WIFI:") for arg in args))
        encoded = self.call("hotspotStdin", sample)
        self.assertEqual(encoded, r"802-11-wireless-security.psk:\040fake:\040\\\040wifi=\040" + "\n")
        self.assertEqual(self.call("hotspotStopArgs", UUID), ["connection", "delete", "uuid", UUID])

    def test_share_credentials_requires_the_same_active_connection(self):
        credentials = {"uuid": UUID, "path": "/org/freedesktop/NetworkManager/ActiveConnection/42"}
        self.assertTrue(self.call("hotspotShareable", credentials, credentials))
        self.assertFalse(self.call("hotspotShareable", credentials, {**credentials, "path": credentials["path"] + "1"}))
        self.assertFalse(self.call("hotspotShareable", None, credentials))

    def test_hotspot_validation_rules(self):
        cases = [
            ("wlan0", "net", "1234567"),                 # password 7 chars
            ("wlan0", "net", "x" * 64),                  # password 64 chars
            ("wlan0", "net", "pass\nword12"),            # control character
            ("wlan0", "net", "pässwörd"),                # non-ASCII passphrase
            ("wlan0", "", "12345678"),                   # empty SSID
            ("wlan0", "x" * 33, "12345678"),             # SSID over 32 bytes
            ("wlan0", "ñ" * 17, "12345678"),             # 34 UTF-8 bytes
            ("wlan0", "bad\tname", "12345678"),          # control character in SSID
            ("wlan0", "bad\ud800name", "12345678"),      # unpaired UTF-16 surrogate
            ("wlan0;x", "net", "12345678"),              # interface not plain
            ("-wlan", "net", "12345678"),
            ("", "net", "12345678"),
        ]
        for ifname, ssid, password in cases:
            with self.subTest(ifname=ifname, ssid=ssid, password=password):
                self.assertEqual(self.call("hotspotPlan", ifname, ssid, password), [])
        # 16 x 'ñ' is exactly 32 UTF-8 bytes and 63 characters is the longest passphrase.
        plan = self.call("hotspotPlan", "wlan0", "ñ" * 16, "x" * 63)
        self.assertIn("ñ" * 16, plan[0])
        self.assertNotIn("x" * 63, plan[0])

    def test_wifi_payload_escapes_special_characters(self):
        self.assertEqual(self.call("wifiPayload", "casa;1,b:c\"d\\e", "pa;ss,w:rd"),
                         'WIFI:T:WPA;S:casa\\;1\\,b\\:c\\"d\\\\e;P:pa\\;ss\\,w\\:rd;;')
        self.assertEqual(self.call("wifiPayload", "SwayShell", "correct horse"),
                         "WIFI:T:WPA;S:SwayShell;P:correct horse;;")

    def test_qr_and_copy_argv_only_for_valid_input(self):
        self.assertEqual(self.call("qrArgs", "SwayShell", "short"), [])
        self.assertEqual(self.call("copyArgs", "short"), [])

    def test_wired_uuid_matches_cable_device_to_its_profile(self):
        profiles = [{"name": "Wired connection 1", "uuid": UUID}, {"name": "other", "uuid": "x"}]
        cable = {"name": "eth0", "type": "ethernet", "state": "connected", "connection": "Wired connection 1"}
        self.assertEqual(self.call("wiredUuid", profiles, [cable]), UUID)
        unplugged = {**cable, "connection": "--"}
        self.assertEqual(self.call("wiredUuid", profiles, [unplugged]), "")
        self.assertEqual(self.call("wiredUuid", profiles, []), "")

    def test_hotspot_detection_and_hidden_client_profile(self):
        wifi = {"name": "wlan0", "type": "wifi", "state": "connected", "connection": "swayshell-hotspot"}
        path = "/org/freedesktop/NetworkManager/ActiveConnection/3"
        active = f"swayshell-hotspot:{UUID}:802-11-wireless:activated:{path}"
        self.assertEqual(self.call("activeHotspot", active), {"uuid": UUID, "path": path})
        self.assertIsNone(self.call("activeHotspot", active.replace("activated", "activating")))
        self.assertIsNone(self.call("activeHotspot", active.replace("swayshell-hotspot", "cafe")))
        self.assertEqual(self.call("wifiDevice", [wifi]), "wlan0")
        self.assertEqual(self.call("wifiDevice", []), "")
        text = (f"swayshell-hotspot:{UUID}:802-11-wireless\ncafe:{UUID}:802-11-wireless\n"
                f"wired:{UUID}:802-3-ethernet")
        self.assertEqual(self.call("profiles", text), [{"name": "cafe", "uuid": UUID}])
        self.assertEqual(self.call("profiles", text, "802-3-ethernet"), [{"name": "wired", "uuid": UUID}])


@unittest.skipUnless(QS, "Quickshell requerido para probar la orquestación de red")
class NetworkServiceTests(unittest.TestCase):
    def test_processes_receive_credentials_on_stdin_and_apply_only_edited_ipv4(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            source = (ROOT / "shell/core/NetworkService.qml").read_text()
            model = (ROOT / "shell/core/NetworkModel.js").read_text()
            for name in ("nmcli", "qrencode", "wl-copy"):
                executable = root / name
                executable.write_text("#!/usr/bin/python3\n" + NETWORK_PROCESS)
                executable.chmod(0o700)
                source = source.replace(f'"/usr/bin/{name}"', json.dumps(str(executable)))
                model = model.replace(f'"/usr/bin/{name}"', json.dumps(str(executable)))
            (root / "NetworkModel.js").write_text(model)
            (root / "TestNetwork.qml").write_text("import qs.core\n" + source)
            (root / "shell.qml").write_text(NETWORK_PROBE.replace("CLIENT_UUID", json.dumps(UUID)))
            environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                           "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_CACHE_HOME": directory}
            environment.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved Quickshell and fixed local fixture
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=environment,
                capture_output=True, text=True, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)
            self.assertNotIn("sample input", output)
            self.assertEqual((root / "calls").read_text().splitlines(),
                             ["modify", "client-up", "modify", "client-up", "add", "activate",
                              "qr-failure", "qr", "copy", "delete"])


NETWORK_PROCESS = r"""
from pathlib import Path
import sys

root = Path(sys.argv[0]).parent
name = Path(sys.argv[0]).name
args = sys.argv[1:]
path = "/org/freedesktop/NetworkManager/ActiveConnection/3"
hotspot_id = "bbbbbbbb-1111-2222-3333-444444444444"
client_id = "aabbccdd-1111-2222-3333-444444444444"
active = root / "active"
client = root / "client"
sample = "sample input"
assert not any(sample in argument or argument.startswith("WIFI:") for argument in args)

def called(action):
    with (root / "calls").open("a") as log:
        print(action, file=log)

if name == "qrencode":
    assert args == ["-t", "SVG", "-o", "-"]
    assert sys.stdin.read() == "WIFI:T:WPA;S:Example AP;P:" + sample + ";;"
    marker = root / "qr-attempt"
    if not marker.exists():
        marker.touch()
        called("qr-failure")
        sys.exit(1)
    called("qr")
    print('<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2"></svg>')
elif name == "wl-copy":
    assert args == ["--sensitive"] and sys.stdin.read() == sample
    called("copy")
else:
    args = args[7:]
    if args == ["--fields", "STATE", "general", "status"]:
        print("connected")
    elif args == ["radio", "wifi"]:
        print("enabled")
    elif args[-2:] == ["device", "status"]:
        connection = "swayshell-hotspot" if active.exists() else "client" if client.exists() else "--"
        print("wlan0:wifi:" + ("disconnected:" if connection == "--" else "connected:") + connection)
    elif args == ["--fields", "GENERAL.DEVICE,IP4,IP6", "device", "show"]:
        print("GENERAL.DEVICE:wlan0\nIP4.ADDRESS[1]:192.168.1.20/24\nIP4.GATEWAY:192.168.1.1"
              "\nIP4.DNS[1]:192.168.1.1\nIP6.ADDRESS[1]:fe80\\:01\\:\\:20/64")
    elif args == ["--fields", "NAME,UUID,TYPE", "connection", "show"]:
        print(f"client:{client_id}:802-11-wireless")
    elif args[-3:] == ["connection", "show", "--active"]:
        if args[1] == "UUID" and client.exists():
            print(client_id)
        elif args[1] != "UUID" and active.exists():
            print(f"swayshell-hotspot:{hotspot_id}:802-11-wireless:activated:{path}")
    elif args[:2] == ["connection", "modify"]:
        assert args == ["connection", "modify", "uuid", client_id,
                        "ipv4.dns", "8.8.8.8,8.8.4.4", "ipv4.ignore-auto-dns", "yes"]
        called("modify")
    elif args[:2] == ["connection", "add"]:
        assert args[2:4] == ["save", "no"] and "Example AP" in args and args[-1] == "2"
        called("add")
        print(f"Connection 'swayshell-hotspot' ({hotspot_id}) successfully added.")
    elif args == ["connection", "up", "uuid", client_id]:
        client.touch()
        called("client-up")
    elif args[:2] == ["connection", "up"]:
        assert args == ["connection", "up", "uuid", hotspot_id, "passwd-file", "/dev/stdin"]
        with Path(args[-1]).open() as stream:
            assert stream.read() == r"802-11-wireless-security.psk:sample\040input" + "\n"
        client.unlink()
        active.touch()
        called("activate")
        print(f"Connection successfully activated (D-Bus active path: {path})")
    elif args[:2] == ["connection", "delete"]:
        assert args == ["connection", "delete", "uuid", hotspot_id]
        active.unlink()
        called("delete")
    else:
        assert args[2:5] == ["device", "wifi", "list"]
"""

NETWORK_PROBE = """
import QtQuick
import QtTest
import Quickshell
import qs.ui

ShellRoot {
    TestNetwork { id: network; moduleEnabled: true }
    FloatingWindow {
        implicitWidth: 260
        implicitHeight: 40
        TestEvent { id: events }
        ThemedField {
            id: field
            text: "sample input"
            password: true
            anchors.fill: parent
        }
    }
    Timer {
        running: true
        repeat: true
        interval: 40
        property int step: 0
        property int waitTicks: 0

        onTriggered: {
            if (++waitTicks > 125) {
                console.error("Network test timed out at step", step, network.task, network.errorKey);
                Qt.exit(1);
                return;
            }
            if (network.busy || !network.available) return;
            switch (step) {
            case 0:
                if (field.children[0].echoMode !== TextInput.Password) {
                    Qt.exit(1);
                    return;
                }
                field.children[1].clicked();
                const input = field.children[0];
                input.forceActiveFocus();
                input.selectAll();
                events.keyClick(Qt.Key_X, Qt.ControlModifier, 0);
                if (input.echoMode !== TextInput.Normal || input.text !== field.text || input.selectByMouse) {
                    Qt.exit(1);
                    return;
                }
                field.text = "";
                if (field.children[0].echoMode !== TextInput.Password || network.applyIpv4(CLIENT_UUID, {}) ||
                    !network.applyIpv4(CLIENT_UUID, {dnsEdited: true, dnsMode: "google"})) {
                    Qt.exit(1);
                    return;
                }
                break;
            case 1:
                network.connectProfile(CLIENT_UUID);
                break;
            case 2:
                if (!network.applyIpv4(CLIENT_UUID, {dnsEdited: true, dnsMode: "google"})) {
                    Qt.exit(1);
                    return;
                }
                break;
            case 3:
                if (!network.startHotspot("Example AP", "sample input")) {
                    Qt.exit(1);
                    return;
                }
                break;
            case 4:
                if (!network.hotspotShareable) return;
                network.showQr();
                break;
            case 5:
                if (!network.qrMissing) return;
                network.showQr();
                break;
            case 6:
                if (network.qrMissing || !network.qrSvg.startsWith("<svg")) return;
                network.copyPassword();
                break;
            case 7:
                network.stopHotspot();
                break;
            case 8:
                if (network.hotspotActive || network.hotspotShareable || network.qrSvg) {
                    Qt.exit(1);
                    return;
                }
                Qt.quit();
                break;
            }
            step++;
        }
    }
}
"""

if __name__ == "__main__":
    unittest.main()
