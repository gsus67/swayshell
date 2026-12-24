import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

NODE = shutil.which("node")
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT / "lib"))

from tests.unit.probe_process import run_in_group
from tests.unit.qml_source import deferred_handler

from swayshell.config import validate_config
from swayshell.manifest import discover
from swayshell.resolve import resolve


@unittest.skipUnless(NODE, "node requerido para probar los modelos JavaScript usados por QML")
class ModelTests(unittest.TestCase):
    def call(self, model, function, *args):
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local script, data on stdin
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const context = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
                const input = JSON.parse(fs.readFileSync(0, 'utf8'));
                console.log(JSON.stringify(context[input.function](...input.args)));
            """, str(ROOT / "shell/core" / model)],
            input=json.dumps({"function": function, "args": args}),
            text=True, capture_output=True, check=True, timeout=5,
        )
        return json.loads(result.stdout)

    def network(self, function, *args):
        return self.call("NetworkModel.js", function, *args)

    def audio(self, function, *args):
        return self.call("AudioLevels.js", function, *args)

    def test_audio_volume_is_clamped_and_rounded(self):
        for value, expected in [(-2, 0), (0, 0), (0.254, 25), (0.255, 26),
                                (1, 100), (2, 100), (None, 0), ("1", 0)]:
            with self.subTest(value=value):
                self.assertEqual(self.audio("percent", value), expected)
        for value, expected in [(-0.2, 0), (0.5, 50), (1, 100), (1.25, 125), (1.5, 150), (2.2, 150)]:
            with self.subTest(stream_value=value):
                self.assertEqual(self.audio("percent", value, 1.5), expected)

    def test_audio_wheel_steps_and_boundaries(self):
        for value, direction, expected in [(0, 1, .05), (.45, 1, .5), (.45, -1, .4),
                                            (.98, 1, 1), (1, 1, 1), (.02, -1, 0),
                                            (0, -1, 0), (1.5, -1, .95)]:
            with self.subTest(value=value, direction=direction):
                self.assertEqual(self.audio("step", value, direction), expected)

    def test_audio_icon_levels_and_mute(self):
        self.assertEqual([self.audio("icon", value, False) for value in [0, .01, .33, .34, .66, .67, 1, 1.5]],
                         ["audio-muted", "audio-low", "audio-low", "audio-medium", "audio-medium",
                          "audio-high", "audio-high", "audio-high"])
        self.assertEqual(self.audio("icon", 1, True), "audio-muted")

    def test_audio_labels_and_stream_icon_validation(self):
        self.assertEqual(self.audio("deviceLabel", {"description": "USB DAC", "nickname": "DAC", "name": "alsa"}), "USB DAC")
        self.assertEqual(self.audio("deviceLabel", {"description": "", "nickname": "Auriculares", "name": "bt"}), "Auriculares")
        self.assertEqual(self.audio("deviceLabel", {"name": "auto_null"}), "auto_null")
        self.assertEqual(self.audio("deviceLabel", None), "")
        self.assertEqual(
            self.audio("streamLabel", {"properties": {"application.name": "Firefox", "media.name": "Music"}, "name": "fx"}),
            "Firefox",
        )
        self.assertEqual(
            self.audio("streamLabel", {"properties": {"media.name": "Playback", "application.process.binary": "mpv"}, "name": "n"}),
            "Playback",
        )
        self.assertEqual(
            self.audio("streamLabel", {"properties": {"application.process.binary": "spotify"}, "name": "n"}),
            "spotify",
        )
        self.assertEqual(
            self.audio("streamIconName", {"properties": {"application.icon-name": "org.mozilla.firefox"}}),
            "org.mozilla.firefox",
        )
        self.assertEqual(
            self.audio("streamIconName", {"properties": {"application.icon-name": "../bad", "application.process.binary": "mpv"}}),
            "mpv",
        )
        for bad in ("/usr/share/icons/x.png", "https://example.invalid/x.svg", "a..b", "bad name", "x\x00y", ""):
            with self.subTest(bad=bad):
                self.assertEqual(
                    self.audio("streamIconName", {"properties": {"application.icon-name": bad}}),
                    "",
                )

    def test_wifi_presence_includes_disabled_and_disconnected_devices(self):
        for devices, expected in [([], False), ([{"type": "ethernet"}], False),
                                  ([{"type": "wifi", "state": "unavailable"}], True),
                                  ([{"type": "wifi", "state": "disconnected"}], True)]:
            self.assertEqual(self.network("hasWifi", devices), expected)

    def test_offline_icon_for_wired_only_and_wifi_states(self):
        cable = {"type": "ethernet", "state": "unavailable"}
        wifi = {"type": "wifi", "state": "disconnected"}
        for devices, enabled, expected in [
            ([], False, "network-offline"),                      # nothing known yet
            ([cable], False, "network-offline"),                 # unplugged Ethernet-only machine
            ([cable], True, "network-offline"),
            ([{"type": "loopback"}], True, "wifi-unavailable"),  # no radio, no cable port
            ([wifi], True, "network-offline"),
            ([wifi, cable], False, "wifi-off"),
        ]:
            with self.subTest(devices=devices, enabled=enabled):
                self.assertEqual(self.network("offlineIcon", devices, enabled), expected)

    def test_nmcli_escaped_colons_and_backslashes(self):
        self.assertEqual(self.network("fields", r"yes:cafe\:floor\\west:82:WPA2"),
                         ["yes", "cafe:floor\\west", "82", "WPA2"])
        self.assertEqual(self.network("fields", r"a\\:b\::"), ["a\\", "b:", ""])
        self.assertEqual(self.network("fields", ":::"), ["", "", "", ""])

    def test_nmcli_rejects_malformed_rows(self):
        for row in ["a\\", r"a\q:b", "a:b:c", "a:b:c:d:e", "no:x\x00:50:WPA2", "no:x:101:WPA2"]:
            with self.subTest(row=row):
                self.assertEqual(self.network("networks", row), [])

    def test_join_covers_open_and_wpa_personal_only(self):
        for security, expected in [("", "open"), ("WPA2", "wpa-psk"), ("WPA1", "wpa-psk"),
                                   ("WPA1 WPA2", "wpa-psk"), ("WPA2 WPA3", "wpa-psk"), ("WPA3", "sae"),
                                   ("802.1X", ""), ("WPA2 802.1X", ""), ("WPA3 802.1X", ""), ("WEP", ""),
                                   ("OWE", ""), ("OWE-TM", ""), (None, "")]:
            with self.subTest(security=security):
                self.assertEqual(self.network("joinKind", security), expected)

    def test_join_passwords_are_checked_per_security_type(self):
        for kind, value, expected in [
                ("open", "", True), ("open", "x", False),
                ("wpa-psk", "", False), ("wpa-psk", "1234567", False), ("wpa-psk", "12345678", True),
                ("wpa-psk", "a" * 63, True), ("wpa-psk", "g" * 64, False), ("wpa-psk", "0aF1" * 16, True),
                ("wpa-psk", "a" * 65, False), ("wpa-psk", "ñ" * 4, True), ("wpa-psk", "ñ" * 32, False),
                ("wpa-psk", "12345678\n", False), ("wpa-psk", "12345678\x00", False),
                ("sae", "", False), ("sae", "x", True), ("sae", "a" * 128, True), ("sae", "a" * 129, False),
                ("sae", "a\nb", False), ("", "", False), ("", "12345678", False)]:
            with self.subTest(kind=kind, value=value):
                self.assertEqual(self.network("validJoinSecret", kind, value), expected)

    def test_join_plan_keeps_the_password_out_of_the_arguments(self):
        secret = "sample pass\\word"  # noqa: S105 - made-up fixture that only feeds the escaping rules
        line = "802-11-wireless-security.psk:sample\\040pass\\\\word\n"
        name = "swayshell-join-0123456789abcdef"
        # "save no": the profile stays in memory until the modify that follows a good activation.
        base = ["connection", "add", "save", "no", "type", "wifi", "ifname", "*", "con-name", name, "ssid", "Cafe",
                "autoconnect", "no"]
        uuid = "aabbccdd-1111-2222-3333-444444444444"
        up = ["connection", "up", "uuid", uuid]
        for security, kind in [("WPA2", "wpa-psk"), ("WPA3", "sae")]:
            with self.subTest(security=security):
                self.assertEqual(self.network("joinPlan", "Cafe", security, secret, name),
                                 base + ["802-11-wireless-security.key-mgmt", kind])
                self.assertEqual(self.network("joinStdin", kind, secret), line)
                self.assertEqual(self.network("joinActivateArgs", uuid, kind), up + ["passwd-file", "/dev/stdin"])
        self.assertEqual(self.network("joinPlan", "Cafe", "", "", name), base)
        self.assertEqual(self.network("joinStdin", "open", ""), "")
        self.assertEqual(self.network("joinActivateArgs", uuid, "open"), up)
        self.assertEqual(self.network("joinAutoconnectArgs", uuid, "Cafe"),
                         ["connection", "modify", "uuid", uuid, "connection.id", "Cafe",
                          "connection.autoconnect", "yes"])
        self.assertEqual(self.network("deleteJoinArgs", name), ["connection", "delete", "id", name])
        # Only a temporary name may be deleted by name: never a network's or another profile's.
        for function, args in [("joinActivateArgs", ["x", "open"]), ("joinActivateArgs", ["--ask", "sae"]),
                               ("joinAutoconnectArgs", ["x", "Cafe"]), ("joinAutoconnectArgs", [uuid, "--ask"]),
                               ("joinPlan", ["Cafe", "", "", "Cafe"]), ("deleteJoinArgs", ["Cafe"]),
                               ("deleteJoinArgs", ["swayshell-join-x"]), ("deleteJoinArgs", ["--ask"]),
                               ("deleteArgs", ["--ask"])]:
            with self.subTest(function=function, args=args):
                self.assertEqual(self.network(function, *args), [])

    def test_join_temporary_names_are_unique_and_deletable(self):
        names = [self.network("joinName") for _ in range(2)]
        self.assertNotEqual(*names)
        for name in names:
            self.assertRegex(name, r"^swayshell-join-[0-9a-f]{16}$")

    def test_stale_temporary_profiles_are_told_apart_by_the_time_in_their_name(self):
        now = 0x66000000 * 1000
        old = self.network("joinName", now - 181_000)
        recent = self.network("joinName", now - 180_000)
        self.assertEqual(old[:23], "swayshell-join-65ffff4b")
        uuids = [f"{number:08d}-1111-2222-3333-444444444444" for number in range(1, 6)]
        saved = [{"name": old, "uuid": uuids[0]}, {"name": recent, "uuid": uuids[1]},
                 {"name": old, "uuid": uuids[2]}, {"name": "Cafe", "uuid": uuids[3]},
                 # A clock set back leaves a time in the future: that profile is stale as well.
                 {"name": self.network("joinName", now + 181_000), "uuid": uuids[4]}]
        active = f"{old}:{uuids[2]}:802-11-wireless:activating:/org/freedesktop/NetworkManager/ActiveConnection/1\n"
        stale = self.network("staleJoinUuids", saved, active, now)
        self.assertEqual(stale, [uuids[0], uuids[4]])
        self.assertEqual(self.network("deleteProfilesArgs", stale),
                         ["connection", "delete", "uuid", uuids[0], "uuid", uuids[4]])
        for refused in [[], ["--ask"], [uuids[0], "Cafe"]]:
            with self.subTest(refused=refused):
                self.assertEqual(self.network("deleteProfilesArgs", refused), [])
                self.assertEqual(self.network("profileSsidArgs", refused), [])

    def test_saved_profile_ssids_are_read_as_data(self):
        first, second = (f"{number:08d}-1111-2222-3333-444444444444" for number in (1, 2))
        self.assertEqual(self.network("profileSsidArgs", [first, second]),
                         ["--fields", "connection.uuid,802-11-wireless.ssid", "connection", "show",
                          "uuid", first, "uuid", second])
        text = (f"connection.uuid:{first}\n802-11-wireless.ssid:a:b\\c\n\n"
                f"connection.uuid:{second}\n802-11-wireless.ssid:Cafe ñ\n"
                "connection.uuid:--ask\n802-11-wireless.ssid:ignored\n")
        self.assertEqual(self.network("profileSsids", text), {first: "a:b\\c", second: "Cafe ñ"})

    def test_join_treats_the_network_name_as_hostile_text(self):
        for ssid in ["help", "a:b\\c", "$(reboot)", "<b>x</b>", "x') (", "ssid --ask", "ñandú ☕", "a" * 32]:
            with self.subTest(ssid=ssid):
                name = "swayshell-join-0123456789abcdef"
                plan = self.network("joinPlan", ssid, "", "", name)
                self.assertEqual(plan[8:12], ["con-name", name, "ssid", ssid])
        # nmcli can take a value that starts with "-" as one of its options.
        for ssid in ["", "-", "-a", "--ask", "--show-secrets", "a" * 33, "ñ" * 17, "a\nb", "a\x00",
                     "swayshell-hotspot"]:
            with self.subTest(refused=ssid):
                self.assertFalse(self.network("canJoin", ssid, ""))
                self.assertEqual(self.network("joinPlan", ssid, "", "", "swayshell-join-0123456789abcdef"), [])

    def test_join_reads_the_uuid_of_the_added_profile(self):
        uuid = "aabbccdd-1111-2222-3333-444444444444"
        other = "11111111-1111-2222-3333-444444444444"
        for name in ["Cafe", "x' (" + other + ") successfully added."]:
            with self.subTest(name=name):
                self.assertEqual(self.network(
                    "addedUuid", f"Connection '{name}' ({uuid}) successfully added.\n"), uuid)
        for text in ["", "Connection 'x' successfully added.", "Connection 'x' (bad) successfully added."]:
            with self.subTest(text=text):
                self.assertEqual(self.network("addedUuid", text), "")

    def test_networks_deduplicate_sort_and_keep_external_text_as_data(self):
        text = "no:dup:20:WPA2\nno:dup:90:WPA2\nyes:cafe\\:west:65:WPA3\nno:<b>$(bad)</b>:40:--\n"
        self.assertEqual(self.network("networks", text), [
            {"active": True, "ssid": "cafe:west", "signal": 65, "security": "WPA3", "secured": True},
            {"active": False, "ssid": "dup", "signal": 90, "security": "WPA2", "secured": True},
            {"active": False, "ssid": "<b>$(bad)</b>", "signal": 40, "security": "", "secured": False},
        ])

    def test_networks_ignore_hidden_empty_ssids_and_invalid_signals(self):
        self.assertEqual(self.network("networks", "no::50:WPA2\nno:x:NaN:--\nno:x:-2:--\nno:x:20x:--"), [])
        self.assertEqual(self.network("networks", "no:open:0:\n")[0]["secured"], False)

    def test_network_list_is_bounded(self):
        result = self.network("networks", "\n".join(f"no:ssid{i}:50:WPA2" for i in range(100)))
        self.assertEqual(len(result), 64)

    def test_the_saved_list_is_complete_and_only_what_is_shown_is_bounded(self):
        lines = "".join(f"n{i}:{i:08d}-1111-2222-3333-444444444444:802-11-wireless\n" for i in range(100))
        self.assertEqual(len(self.network("profiles", lines)), 100)
        script = """
            const vm = require('vm');
            const model = vm.createContext({});
            vm.runInContext(require('fs').readFileSync(process.argv[1], 'utf8'), model);
            const list = Array.from({length: 100}, (_, i) => i);
            const short = list.slice(0, 64);
            const never = () => { throw new Error('nothing to choose from a short list'); };
            console.log(JSON.stringify({
                short: model.boundedProfiles(short, never) === short,
                long: model.boundedProfiles(list, i => i === 3 || i >= 98),
                preferred: model.boundedProfiles(list, i => i > 0).length,
            }));
        """
        output = subprocess.run(  # noqa: S603 - resolved node and the fixed local model
            [NODE, "-e", script, str(ROOT / "shell/core/NetworkModel.js")],
            capture_output=True, text=True, check=True, timeout=5).stdout
        self.assertEqual(json.loads(output), {"short": True, "long": list(range(62)) + [98, 99], "preferred": 64})

    def test_saved_profiles_validate_uuid_and_type(self):
        uuid = "aabbccdd-1111-2222-3333-444444444444"
        self.assertEqual(self.network("profiles", f"cafe\\:west:{uuid}:802-11-wireless\n"
                                     f"wired:{uuid}:802-3-ethernet\nbad:--ask:802-11-wireless"),
                         [{"name": "cafe:west", "uuid": uuid}])
        self.assertEqual(self.network("connectionArgs", uuid), ["connection", "up", "uuid", uuid])
        for bad in ["--ask", "x;touch /tmp/x", "$(bad)", uuid + "\n", "", None]:
            with self.subTest(bad=bad):
                self.assertEqual(self.network("connectionArgs", bad), [])

    def test_device_names_and_profile_names_are_parsed_without_losing_escapes(self):
        self.assertEqual(self.network("devices", r"wl\:1:wifi:connected:office\\lab"),
                         [{"name": "wl:1", "type": "wifi", "state": "connected", "connection": "office\\lab"}])

    def test_widget_icons_cover_ethernet_wifi_and_disconnected(self):
        ethernet = {"type": "ethernet", "state": "connected"}
        wifi = {"type": "wifi", "state": "connected"}
        self.assertEqual(self.network("icon", [], []), "network-offline")
        self.assertEqual(self.network("icon", [ethernet, wifi], []), "ethernet")
        for signal, expected in [(0, "wifi-low"), (33, "wifi-low"), (34, "wifi-medium"), (66, "wifi-medium"), (67, "wifi-high"), (100, "wifi-high")]:
            self.assertEqual(self.network("icon", [wifi], [{"active": True, "signal": signal}]), expected)

    def test_global_dns_plan_uses_profiles_output_and_excludes_swayshell_hotspot(self):
        wifi_uuid = "aabbccdd-1111-2222-3333-444444444444"
        wired_uuid = "11111111-1111-2222-3333-444444444444"
        hotspot_uuid = "bbbbbbbb-1111-2222-3333-444444444444"
        vpn_uuid = "cccccccc-1111-2222-3333-444444444444"
        raw = (
            f"cafe\\:west:{wifi_uuid}:802-11-wireless\n"
            f"swayshell-hotspot:{hotspot_uuid}:802-11-wireless\n"
            f"wired:{wired_uuid}:802-3-ethernet\n"
            f"corp-vpn:{vpn_uuid}:vpn\n"
        )
        wifi_profiles = self.network("profiles", raw)
        wired_profiles = self.network("profiles", raw, "802-3-ethernet")
        self.assertEqual(wifi_profiles, [{"name": "cafe:west", "uuid": wifi_uuid}])
        self.assertEqual(wired_profiles, [{"name": "wired", "uuid": wired_uuid}])
        plan = self.network(
            "globalDnsPlan",
            wifi_profiles + wired_profiles + [{"name": "swayshell-hotspot", "uuid": hotspot_uuid}],
            "public_1",
            "",
            f"{wifi_uuid}\n{hotspot_uuid}\n",
        )
        self.assertEqual(plan, [
            ["connection", "modify", "uuid", wifi_uuid, "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "modify", "uuid", wired_uuid, "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "up", "uuid", wifi_uuid],
        ])


@unittest.skipUnless(NODE, "node requerido para ejercitar expresiones de audio sin Quickshell")
class AudioBindingTests(unittest.TestCase):
    def scenario(self, script):
        result = subprocess.run(  # noqa: S603 - resolved node, local QML expressions, data on stdin
            [NODE, "-e", r"""
                const fs = require('fs');
                const vm = require('vm');
                const path = require('path');
                const root = process.argv[1];
                const messages = JSON.parse(fs.readFileSync(path.join(root, '../i18n/es.json'), 'utf8'));
                const I18n = {t: key => messages[key]};
                const levels = vm.createContext({});
                vm.runInContext(fs.readFileSync(path.join(root, 'core/AudioLevels.js'), 'utf8'), levels);
                const pipewire = {ready: false, defaultAudioSink: null, defaultAudioSource: null,
                                  preferredDefaultAudioSink: null, preferredDefaultAudioSource: null,
                                  nodes: {values: []}};
                const deferred = [];
                const nodeTypes = {Audio: 1, Video: 2, Sink: 4, Source: 8, Stream: 16,
                                   AudioSink: 5, AudioSource: 9, AudioOutStream: 21, AudioInStream: 25};
                const iconQuickshell = {iconPath: name => name ? 'image://icon/' + name : ''};
                const iconsContext = vm.createContext({});
                vm.runInContext(fs.readFileSync(path.join(root, 'core/SystemIcons.js'), 'utf8').replace('.pragma library', ''), iconsContext);
                const PackagedIcons = {resolve: (names, options = {}) => iconsContext.resolve(names, {
                    base: 'file:///icons/system/', theme: name => iconQuickshell.iconPath(name),
                    themeFirst: options.themeFirst === true, generic: options.generic ?? ''})};
                const service = {Pipewire: pipewire, PwNodeType: nodeTypes, Levels: levels,
                                 Icons: {glyph: name => name}, PackagedIcons,
                                 Quickshell: iconQuickshell, deferred,
                                 portsLater: {start: () => deferred.push(service.nextPorts)},
                                 portReader: {running: false, arguments: [], text: ''},
                                 awaitTimer: {running: false, restart() { this.running = true; },
                                              stop() { this.running = false; }}};
                service.audio = service;
                const context = vm.createContext(service);
                // Evaluate the production binding expressions with controlled PipeWire snapshots.
                // This exercises decisions, not QML notification delivery or layout.
                function bind(file, target, scope) {
                    const source = fs.readFileSync(path.join(root, file), 'utf8');
                    for (const match of source.matchAll(/^    (?:readonly )?property \w+ (\w+): (.*(?:\n {8,}.*)*)/gm)) {
                        // Once a method assigns a property, its binding no longer applies, as in QML.
                        let assigned = false, value;
                        Object.defineProperty(target, match[1], {
                            get: () => assigned ? value : vm.runInContext(match[2], scope),
                            set: next => { assigned = true; value = next; }, configurable: true});
                    }
                    return source;
                }
                const serviceSource = bind('core/AudioService.qml', service, context);
                const methods = [...serviceSource.matchAll(/^    function (\w+)\((.*?)\): \w+ \{([\s\S]*?)^    \}/gm)]
                    .map(match => 'function ' + match[1] + '(' + match[2].replace(/:\s*\w+/g, '') + ') {' + match[3] + '}').join('\n');
                vm.runInContext(methods, context);
                const exited = serviceSource.match(/^        onExited: code => \{([\s\S]*?)^        \}/m)[1];
                vm.runInContext('function onExited(code) {' + exited + '}', context);
                // The two events that end a wait: PipeWire's device lists, each with its own
                // handler, and the one-shot limit.
                for (const name of ['outputs', 'inputs']) {
                    const signal = 'on' + name[0].toUpperCase() + name.slice(1) + 'Changed';
                    const handler = serviceSource.match(new RegExp('^    ' + signal + ': (.*)$', 'm'))[1];
                    vm.runInContext('function ' + name + 'Changed() {' + handler + '}', context);
                }
                vm.runInContext('function nodesChanged() { outputsChanged(); inputsChanged(); }', context);
                const expired = serviceSource.match(/id: awaitTimer[\s\S]*?onTriggered: (.*)$/m)?.[1] ?? '';
                vm.runInContext('function timedOut() { awaitTimer.running = false;' + expired + '}', context);
                const trackerExpression = serviceSource.match(/^        objects: (.*)$/m)[1];
                Object.defineProperty(service, 'tracked', {get: () => vm.runInContext(trackerExpression, context)});
                const widget = {services: {audio: service}, I18n, text: ''};
                const widgetScope = vm.createContext(widget);
                const source = bind('modules/audio/Widget.qml', widget, widgetScope);
                for (const name of ['available', 'icon', 'tooltip', 'text', 'showText']) {
                    const binding = source.match(new RegExp('^    ' + name + ': (.*)$', 'm'));
                    if (binding || (name !== 'text' && name !== 'showText')) {
                        Object.defineProperty(widget, name, {get: () => vm.runInContext(binding[1], widgetScope)});
                    }
                }
                const panel = {audio: service, input: true, Levels: levels, I18n, Icons: {glyph: name => name}};
                const panelScope = vm.createContext(panel);
                const panelSource = fs.readFileSync(path.join(root, 'modules/audio/Panel.qml'), 'utf8');
                const deviceSection = panelSource.slice(
                    panelSource.indexOf('component DeviceSection:'),
                    panelSource.indexOf('component StreamRow:')
                );
                for (const match of deviceSection.matchAll(/^        readonly property \w+ (\w+): (.*(?:\n {12,}.*)*)/gm)) {
                    Object.defineProperty(panel, match[1], {get: () => vm.runInContext(match[2], panelScope)});
                }
                panel.control = panel;
                Object.defineProperty(panel, 'detail', {get: () => vm.runInContext(
                    deviceSection.match(/^            detail: (.*)$/m)[1], panelScope)});
                const scenario = vm.createContext({pipewire, nodeTypes, service, widget, panel, result: null});
                vm.runInContext(fs.readFileSync(0, 'utf8'), scenario, {timeout: 1000});
                console.log(JSON.stringify(scenario.result));
            """, str(ROOT / "shell")],
            input=script, text=True, capture_output=True, check=True, timeout=5,
        )
        return json.loads(result.stdout)

    def test_the_timer_faked_by_the_scenarios_is_the_one_that_reads_the_next_ports(self):
        service = (ROOT / "shell/core/AudioService.qml").read_text()
        self.assertEqual(deferred_handler(service, "portsLater"), "audio.nextPorts()")

    def test_widget_stays_available_before_sync_and_without_default_nodes(self):
        self.assertEqual(self.scenario("""
            const before = widget.available;
            pipewire.ready = true;
            result = {before, after: widget.available, icon: widget.icon, text: widget.text, showText: widget.showText};
        """), {"before": True, "after": True, "icon": "audio-unavailable", "text": "", "showText": False})

    def test_dummy_output_arrives_becomes_ready_and_is_removed(self):
        self.assertEqual(self.scenario("""
            pipewire.ready = true;
            const sink = {ready: false, audio: null, type: nodeTypes.AudioSink, isSink: true, isStream: false,
                          name: 'auto_null', description: 'Dummy Output'};
            pipewire.defaultAudioSink = sink;
            pipewire.nodes.values = [sink];
            const pending = widget.text;
            sink.audio = {volume: 1, muted: false}; sink.ready = true;
            panel.input = false;
            // The dummy output is no output: the icon, the tooltip, the percentage and the panel say so.
            const ready = {text: widget.text, icon: widget.icon, outputs: service.outputs.length,
                           panelDetail: panel.detail, sinkReady: service.sinkReady, percentage: service.percentage,
                           noDevice: widget.tooltip === widget.I18n.t('audio.no_device')};
            sink.audio.muted = true;
            const muted = widget.icon;
            pipewire.defaultAudioSink = null; pipewire.nodes.values = [];
            result = {pending, ready, muted, removed: widget.text, available: widget.available};
        """), {"pending": "", "ready": {"text": "", "icon": "audio-unavailable", "outputs": 0, "panelDetail": "",
                                        "sinkReady": False, "percentage": 0, "noDevice": True},
               "muted": "audio-unavailable", "removed": "", "available": True})

    def test_a_real_output_is_ready_and_the_dummy_microphone_is_not(self):
        self.assertEqual(self.scenario("""
            pipewire.ready = true;
            const sink = {ready: true, audio: {volume: 1, muted: false}, type: nodeTypes.AudioSink, isSink: true,
                          isStream: false, name: 'alsa_output.pci', description: 'Altavoces'};
            const dummy = {ready: true, audio: {volume: 0.5, muted: false}, type: nodeTypes.AudioSource,
                           isSink: false, isStream: false, name: 'auto_null', description: 'Dummy Output'};
            pipewire.defaultAudioSink = sink; pipewire.defaultAudioSource = dummy;
            pipewire.nodes.values = [sink, dummy];
            panel.input = true;
            result = {sinkReady: service.sinkReady, icon: service.icon, sourceReady: service.sourceReady,
                      inputIcon: service.inputIcon, inputPercentage: service.inputPercentage,
                      panelDetail: panel.detail};
        """), {"sinkReady": True, "icon": "audio-high", "sourceReady": False, "inputIcon": "microphone-muted",
               "inputPercentage": 0, "panelDetail": ""})

    def test_the_dummy_devices_are_no_choice_and_no_gesture_acts_on_them(self):
        self.assertEqual(self.scenario("""
            pipewire.ready = true;
            const node = (name, type, isSink, volume) => ({name, type, isSink, isStream: false, ready: true,
                                                            audio: {volume, muted: false}});
            const real = node('alsa_output.pci', nodeTypes.AudioSink, true, 0.5);
            const dummy = node('auto_null', nodeTypes.AudioSink, true, 0.5);
            const dummyInput = node('auto_null', nodeTypes.AudioSource, false, 0.5);
            const mic = node('alsa_input.pci', nodeTypes.AudioSource, false, 0.5);
            pipewire.nodes.values = [real, dummy, dummyInput, mic];
            pipewire.defaultAudioSink = dummy; pipewire.defaultAudioSource = dummyInput;
            panel.input = false;
            const outputs = panel.choices.map(n => n.name);
            panel.input = true;
            const inputs = panel.choices.map(n => n.name);
            // The middle click and the wheel of the loose module and of the single button.
            service.toggleMute(service.sink);
            service.adjust(120);
            service.adjust(-120);
            service.setVolume(dummy, 1);
            service.toggleMute(dummyInput);
            service.select(dummy, false);
            service.select(dummyInput, true);
            const untouched = {muted: dummy.audio.muted, volume: dummy.audio.volume,
                               inputMuted: dummyInput.audio.muted, inputVolume: dummyInput.audio.volume,
                               preferred: pipewire.preferredDefaultAudioSink,
                               preferredInput: pipewire.preferredDefaultAudioSource,
                               tracked: service.tracked.map(n => n.name)};
            // A real output keeps answering to them.
            pipewire.defaultAudioSink = real;
            service.toggleMute(service.sink);
            service.adjust(120);
            result = {outputs, inputs, untouched, realMuted: real.audio.muted, realVolume: real.audio.volume};
        """), {"outputs": ["alsa_output.pci"], "inputs": ["alsa_input.pci"],
               "untouched": {"muted": False, "volume": 0.5, "inputMuted": False, "inputVolume": 0.5,
                             "preferred": None, "preferredInput": None,
                             "tracked": ["alsa_output.pci", "auto_null", "auto_null", "alsa_input.pci"]},
               "realMuted": True, "realVolume": 0.55})

    def test_no_sources_omits_the_input_volume_label(self):
        self.assertEqual(self.scenario("""
            pipewire.ready = true;
            result = {ready: panel.ready, choices: panel.choices, detail: panel.detail};
        """), {"ready": False, "choices": [], "detail": ""})

    def test_non_default_unbound_audio_nodes_and_playback_streams_are_tracked(self):
        self.assertEqual(self.scenario("""
            const node = (name, type, isSink, isStream = false, properties = {}) =>
                ({name, type, isSink, isStream, audio: null, ready: false, properties});
            const speaker = node('speaker', nodeTypes.AudioSink, true);
            const headset = node('headset', nodeTypes.AudioSink, true);
            const mic = node('mic', nodeTypes.AudioSource, false);
            const video = node('video', nodeTypes.Video, false);
            const playback = node('firefox', nodeTypes.AudioOutStream, false, true,
                {'application.name': 'Firefox', 'application.icon-name': 'firefox'});
            const capture = node('obs-rec', nodeTypes.AudioInStream, true, true);
            pipewire.nodes.values = [speaker, headset, mic, video, playback, capture];
            service.select(headset, false);
            service.select(mic, true);
            result = {
                outputs: service.outputs.map(n => n.name),
                inputs: service.inputs.map(n => n.name),
                streams: service.streams.map(n => n.name),
                tracked: service.tracked.map(n => n.name),
                preferredSink: pipewire.preferredDefaultAudioSink?.name,
                preferredSource: pipewire.preferredDefaultAudioSource?.name,
                streamIcon: service.streamIcon(playback),
            };
        """), {"outputs": ["speaker", "headset"], "inputs": ["mic"], "streams": ["firefox"],
               "tracked": ["speaker", "headset", "mic", "firefox"],
               "preferredSink": "headset", "preferredSource": "mic",
               "streamIcon": "image://icon/firefox"})

    def test_ports_are_grouped_by_device_and_switched_on_request(self):
        self.assertEqual(self.scenario("""
            const sink = {name: 'card', type: nodeTypes.AudioSink, isSink: true, isStream: false};
            pipewire.nodes.values = [sink];
            const entry = (node, profile, port) => ({node, profile, card: profile ? 'alsa_card.x' : '', port});
            const speaker = entry('card', '', 'speaker');
            const hdmi = entry('', 'output:hdmi-stereo', 'hdmi');
            Object.defineProperty(service, 'ports', {writable: true, value:
                {outputs: [speaker, entry('card', '', 'headphones'), hdmi], inputs: [entry('mic', '', 'mic')]}});
            service.portReader = {running: false};
            const listed = service.portsFor(sink, false).map(item => item.port);
            const single = service.portsFor({name: 'mic'}, true).length;
            const others = service.otherPorts(false).map(item => item.port);
            service.selectPort(speaker, false);
            const port = service.portReader.arguments;
            service.portReader.running = false;
            service.selectPort(hdmi, false);
            result = {listed, single, others, port, profile: service.portReader.arguments,
                      preferred: pipewire.preferredDefaultAudioSink?.name};
        """), {"listed": ["speaker", "headphones"], "single": 0, "others": ["hdmi"],
               "port": ["port", "output", "card", "speaker"],
               "profile": ["profile", "output", "alsa_card.x", "hdmi"],
               "preferred": "card"})

    def test_each_direction_and_device_offers_only_its_own_ports(self):
        self.assertEqual(self.scenario("""
            const entry = (node, profile, port) => ({node, profile, card: profile ? 'alsa_card.x' : '', port});
            Object.defineProperty(service, 'ports', {writable: true, value: {
                outputs: [entry('sink', '', 'speaker'), entry('sink', '', 'headphones'),
                          entry('usb-sink', '', 'line-out'), entry('usb-sink', '', 'digital-out'),
                          entry('', 'output:hdmi-stereo', 'hdmi')],
                inputs: [entry('mic', '', 'internal'), entry('mic', '', 'headset'),
                         entry('usb-mic', '', 'line-in'), entry('usb-mic', '', 'front'),
                         entry('', 'input:iec958-stereo', 'digital-in')]}});
            const of = (name, input) => service.portsFor({name}, input).map(item => item.port);
            const others = input => service.otherPorts(input).map(item => item.port);
            result = {sink: of('sink', false), usbSink: of('usb-sink', false), mic: of('mic', true),
                      usbMic: of('usb-mic', true), none: service.portsFor(null, false),
                      otherOutputs: others(false), otherInputs: others(true)};
        """), {"sink": ["speaker", "headphones"], "usbSink": ["line-out", "digital-out"],
               "mic": ["internal", "headset"], "usbMic": ["line-in", "front"], "none": [],
               "otherOutputs": ["hdmi"], "otherInputs": ["digital-in"]})

    def test_requests_made_while_pactl_runs_are_queued_and_the_last_click_wins(self):
        self.assertEqual(self.scenario("""
            const sink = name => ({name, type: nodeTypes.AudioSink, isSink: true, isStream: false});
            const mic = {name: 'mic', type: nodeTypes.AudioSource, isSink: false, isStream: false};
            pipewire.nodes.values = [sink('first'), sink('second'), mic];
            const entry = (node, port) => ({node, profile: '', card: '', port});
            const sent = () => service.portReader.arguments;
            const finish = () => { service.portReader.running = false; service.nextPorts(); };
            service.refreshPorts();
            const started = sent();
            service.refreshPorts();
            service.refreshPorts();
            const listings = service.portQueue.length;
            service.selectPort(entry('first', 'speaker'), false);
            service.selectPort(entry('second', 'headphones'), false);
            service.selectPort(entry('mic', 'mic'), true);
            service.refreshPorts();
            const queued = service.portQueue;
            const waiting = pipewire.preferredDefaultAudioSink;
            finish();
            const output = sent();
            const preferred = pipewire.preferredDefaultAudioSink.name;
            finish();
            const input = sent();
            finish();
            service.selectPort(null, false);
            result = {started, listings, queued, waiting, output, preferred, input,
                      running: service.portReader.running, left: service.portQueue};
        """), {"started": ["list"], "listings": 1,
               "queued": [["port", "output", "second", "headphones"], ["port", "input", "mic", "mic"]],
               "waiting": None, "output": ["port", "output", "second", "headphones"], "preferred": "second",
               "input": ["port", "input", "mic", "mic"], "running": False, "left": []})

    def test_a_device_chosen_during_a_profile_switch_is_applied_again_after_it(self):
        self.assertEqual(self.scenario("""
            const sink = name => ({name, type: nodeTypes.AudioSink, isSink: true, isStream: false});
            const chosen = sink('chosen'), hdmiSink = sink('hdmi-sink');
            const source = name => ({name, type: nodeTypes.AudioSource, isSink: false, isStream: false});
            const mic = source('mic'), webcam = source('webcam');
            pipewire.nodes.values = [chosen, hdmiSink, mic, webcam];
            const hdmi = {node: '', profile: 'output:hdmi', card: 'alsa_card.x', port: 'hdmi'};
            service.selectPort(hdmi, false);
            service.select(chosen, false);
            const immediate = pipewire.preferredDefaultAudioSink.name;
            const queued = service.portQueue;
            service.select(mic, true);
            const afterInput = service.portQueue.map(command => command.join(' '));
            // The new devices of both directions become the default when the profile switch ends.
            pipewire.preferredDefaultAudioSink = hdmiSink;
            pipewire.preferredDefaultAudioSource = webcam;
            service.portReader.running = false;
            service.nextPorts();
            result = {immediate, queued, afterInput, preferred: pipewire.preferredDefaultAudioSink.name,
                      source: pipewire.preferredDefaultAudioSource.name, error: service.portError,
                      running: service.portReader.running, left: service.portQueue};
        """), {"immediate": "chosen", "queued": [["select", "output", "chosen"]],
               "afterInput": ["select output chosen", "select input mic"],
               "preferred": "chosen", "source": "mic", "error": "", "running": False, "left": []})

    def test_a_device_click_wins_over_a_port_of_its_direction_that_still_waits(self):
        self.assertEqual(self.scenario("""
            const node = (name, isSink) => ({name, isSink, isStream: false,
                type: isSink ? nodeTypes.AudioSink : nodeTypes.AudioSource});
            const first = node('first', true), second = node('second', true);
            const mic = node('mic', false), webcam = node('webcam', false);
            pipewire.nodes.values = [first, second, mic, webcam];
            const entry = (name, port) => ({node: name, profile: '', card: '', port});
            const hdmi = {node: '', profile: 'output:hdmi', card: 'alsa_card.x', port: 'hdmi'};
            const waiting = () => service.portQueue.map(command => command.join(' '));
            const finish = () => { service.portReader.running = false; service.nextPorts(); };
            const names = () => [pipewire.preferredDefaultAudioSink.name, pipewire.preferredDefaultAudioSource.name];
            // Both directions: a port waits behind a listing and a device is clicked afterwards.
            service.refreshPorts();
            service.selectPort(entry('first', 'speaker'), false);
            service.selectPort(entry('mic', 'internal'), true);
            service.select(second, false);
            const afterOutput = waiting();
            service.select(webcam, true);
            const afterInput = waiting();
            finish();
            const plain = names();
            // A profile switch that still waits is dropped as well.
            service.refreshPorts();
            service.selectPort(hdmi, false);
            service.select(first, false);
            const profile = waiting();
            finish();
            // A port that waits behind a running profile switch loses against a later device.
            service.selectPort(hdmi, false);
            service.selectPort(entry('second', 'headphones'), false);
            service.select(first, false);
            const behind = waiting();
            pipewire.preferredDefaultAudioSink = second;
            finish();
            result = {afterOutput, afterInput, plain, profile, behind, final: names(),
                      running: service.portReader.running, left: service.portQueue};
        """), {"afterOutput": ["port input mic internal"], "afterInput": [], "plain": ["second", "webcam"],
               "profile": [], "behind": ["select output first"], "final": ["first", "webcam"],
               "running": False, "left": []})

    def test_a_port_sends_its_card_and_a_later_device_choice_survives_its_profile_switch(self):
        self.assertEqual(self.scenario("""
            const node = (name, isSink) => ({name, isSink, isStream: false,
                type: isSink ? nodeTypes.AudioSink : nodeTypes.AudioSource});
            const analog = node('analog', true), other = node('other', true), mic = node('mic', false);
            pipewire.nodes.values = [analog, other, mic];
            const hdmi = {node: '', profile: 'output:hdmi', card: 'alsa_card.x', port: 'hdmi'};
            const finish = () => { service.portReader.running = false; service.nextPorts(); };
            service.selectPort(hdmi, false);
            service.selectPort({node: 'analog', profile: '', card: 'alsa_card.x', port: 'speaker'}, false);
            // The switch removes the device of the waiting port: the helper needs its card.
            pipewire.nodes.values = [other, mic];
            finish();
            const sent = service.portReader.arguments;
            // It may switch the profile again, so a later device choice is applied after it.
            service.select(other, false);
            const queued = service.portQueue;
            pipewire.preferredDefaultAudioSink = analog;
            finish();
            const preferred = pipewire.preferredDefaultAudioSink.name;
            // The same while it still waits, whatever its direction.
            service.refreshPorts();
            service.selectPort({node: 'mic', profile: '', card: 'alsa_card.x', port: 'internal'}, true);
            service.select(other, false);
            result = {sent, queued, preferred, error: service.portError,
                      waiting: service.portQueue.map(command => command.join(' '))};
        """), {"sent": ["default-port", "output", "analog", "speaker", "alsa_card.x"],
               "queued": [["select", "output", "other"]], "preferred": "other", "error": "",
               "waiting": ["port input mic internal alsa_card.x", "select output other"]})

    def test_a_chosen_device_that_a_profile_switch_removes_is_announced(self):
        self.assertEqual(self.scenario("""
            const node = (name, isSink) => ({name, isSink, isStream: false,
                type: isSink ? nodeTypes.AudioSink : nodeTypes.AudioSource});
            const chosen = node('chosen', true), other = node('other', true), mic = node('mic', false);
            const hdmi = {node: '', profile: 'output:hdmi', card: 'alsa_card.x', port: 'hdmi'};
            const run = (choice, input, gone) => {
                pipewire.nodes.values = [chosen, other, mic];
                service.selectPort(hdmi, false);
                service.select(choice, input);
                const early = service.portError;
                // The switch removes the node before the helper ends.
                pipewire.nodes.values = [chosen, other, mic].filter(item => item !== gone);
                service.portReader.running = false;
                service.nextPorts();
                service.timedOut();
                return [early, service.portError];
            };
            const same = run(chosen, false, chosen);
            // Any later request takes the warning away, a plain device click included.
            service.select(other, false);
            const cleared = service.portError;
            const opposite = run(mic, true, mic);
            service.refreshPorts();
            const refreshed = service.portError;
            service.portReader.running = false;
            const kept = run(chosen, false, mic);
            // The choice is checked after every switch, those asked later included.
            pipewire.nodes.values = [chosen, other, mic];
            service.selectPort(hdmi, false);
            service.select(mic, true);
            service.selectPort(hdmi, false);
            const order = service.portQueue.map(command => command[0]);
            result = {same, cleared, opposite, refreshed, kept, order};
        """), {
            "same": ["", "audio.device_gone"], "cleared": "", "opposite": ["", "audio.device_gone"],
            "refreshed": "", "kept": ["", ""], "order": ["profile", "select"]})

    def test_a_port_whose_node_qml_does_not_know_yet_asks_the_helper_for_the_default(self):
        self.assertEqual(self.scenario("""
            const sink = name => ({name, type: nodeTypes.AudioSink, isSink: true, isStream: false});
            const late = sink('late'), other = sink('other');
            pipewire.nodes.values = [other];
            service.selectPort({node: 'late', profile: '', card: '', port: 'speaker'}, false);
            const unknown = service.portReader.arguments;
            // The helper sets the default itself, so a later device choice is applied after it.
            service.select(other, false);
            const queued = service.portQueue.map(command => command.join(' '));
            pipewire.preferredDefaultAudioSink = late;
            service.portReader.running = false;
            service.nextPorts();
            const after = pipewire.preferredDefaultAudioSink.name;
            pipewire.nodes.values = [late, other];
            service.selectPort({node: 'late', profile: '', card: '', port: 'speaker'}, false);
            result = {unknown, queued, after, known: service.portReader.arguments};
        """), {"unknown": ["default-port", "output", "late", "speaker"], "queued": ["select output other"],
               "after": "other", "known": ["port", "output", "late", "speaker"]})

    def test_a_chosen_device_that_returns_late_is_applied_without_a_warning(self):
        self.assertEqual(self.scenario("""
            const node = (name, isSink) => ({name, isSink, isStream: false,
                type: isSink ? nodeTypes.AudioSink : nodeTypes.AudioSource});
            const other = node('other', true), mic = node('mic', false);
            pipewire.nodes.values = [other, mic];
            service.selectPort({node: '', profile: 'output:hdmi', card: 'alsa_card.x', port: 'hdmi'}, false);
            service.select(mic, true);
            // The helper has ended, but PipeWire has not announced the new source here yet.
            pipewire.nodes.values = [other];
            pipewire.preferredDefaultAudioSource = null;
            service.portReader.running = false;
            service.nextPorts();
            const early = [service.portError, service.awaitTimer.running];
            service.nodesChanged();
            const still = service.portError;
            pipewire.nodes.values = [other, mic];
            service.nodesChanged();
            const applied = pipewire.preferredDefaultAudioSource?.name ?? null;
            const running = service.awaitTimer.running;
            service.timedOut();
            result = {early, still, applied, running, error: service.portError};
        """), {"early": ["", True], "still": "", "applied": "mic", "running": False, "error": ""})

    def test_an_awaited_device_is_not_given_up_during_a_switch_and_a_new_click_replaces_it(self):
        self.assertEqual(self.scenario("""
            const node = (name, isSink) => ({name, isSink, isStream: false,
                type: isSink ? nodeTypes.AudioSink : nodeTypes.AudioSource});
            const other = node('other', true), mic = node('mic', false), webcam = node('webcam', false);
            const hdmi = {node: '', profile: 'output:hdmi', card: 'alsa_card.x', port: 'hdmi'};
            const lose = () => {
                pipewire.nodes.values = [other, mic, webcam];
                service.selectPort(hdmi, false);
                service.select(mic, true);
                pipewire.nodes.values = [other, webcam];
                service.portReader.running = false;
                service.nextPorts();
            };
            lose();
            service.selectPort(hdmi, false);
            service.timedOut();
            const switching = [service.portError, service.awaitTimer.running];
            service.portReader.running = false;
            service.timedOut();
            const given = service.portError;
            // A device or a port of its direction, clicked later, ends the wait.
            lose();
            service.select(webcam, true);
            pipewire.nodes.values = [other, mic, webcam];
            service.nodesChanged();
            service.timedOut();
            const device = [pipewire.preferredDefaultAudioSource.name, service.portError];
            lose();
            service.selectPort({node: 'webcam', profile: '', card: '', port: 'front'}, true);
            pipewire.nodes.values = [other, mic, webcam];
            service.nodesChanged();
            service.timedOut();
            result = {switching, given, device,
                      port: [pipewire.preferredDefaultAudioSource.name, service.portError]};
        """), {"switching": ["", True], "given": "audio.device_gone", "device": ["webcam", ""],
               "port": ["webcam", ""]})

    def test_each_device_list_applies_the_awaited_device_of_its_own_direction(self):
        self.assertEqual(self.scenario("""
            const node = (name, isSink) => ({name, isSink, isStream: false,
                type: isSink ? nodeTypes.AudioSink : nodeTypes.AudioSource});
            const speaker = node('speaker', true), mic = node('mic', false);
            const run = (chosen, input, own, opposite) => {
                pipewire.nodes.values = [speaker, mic];
                service.selectPort({node: '', profile: 'output:hdmi', card: 'alsa_card.x', port: 'hdmi'}, false);
                service.select(chosen, input);
                pipewire.nodes.values = [speaker, mic].filter(item => item !== chosen);
                pipewire.preferredDefaultAudioSink = pipewire.preferredDefaultAudioSource = null;
                service.portReader.running = false;
                service.nextPorts();
                pipewire.nodes.values = [speaker, mic];
                service[opposite]();
                const other = service.awaitTimer.running;
                service[own]();
                const preferred = input ? pipewire.preferredDefaultAudioSource : pipewire.preferredDefaultAudioSink;
                const applied = [preferred?.name ?? null, service.awaitTimer.running];
                service.timedOut();
                return [other, applied, service.portError];
            };
            result = {output: run(speaker, false, 'outputsChanged', 'inputsChanged'),
                      input: run(mic, true, 'inputsChanged', 'outputsChanged')};
        """), {"output": [True, ["speaker", False], ""], "input": [True, ["mic", False], ""]})

    def test_when_only_one_of_two_awaited_devices_returns_the_other_is_announced(self):
        self.assertEqual(self.scenario("""
            const node = (name, isSink) => ({name, isSink, isStream: false,
                type: isSink ? nodeTypes.AudioSink : nodeTypes.AudioSource});
            const speaker = node('speaker', true), mic = node('mic', false);
            const run = (back, changed) => {
                pipewire.nodes.values = [speaker, mic];
                service.selectPort({node: '', profile: 'output:hdmi', card: 'alsa_card.x', port: 'hdmi'}, false);
                service.select(speaker, false);
                service.select(mic, true);
                pipewire.nodes.values = [];
                service.portReader.running = false;
                service.nextPorts();
                pipewire.nodes.values = [back];
                service[changed]();
                const waiting = service.awaitTimer.running;
                // A stopped timer never fires.
                if (waiting)
                    service.timedOut();
                return [waiting, service.portError];
            };
            result = {output: run(speaker, 'outputsChanged'), input: run(mic, 'inputsChanged')};
        """), {"output": [True, "audio.device_gone"], "input": [True, "audio.device_gone"]})

    def test_a_partial_first_listing_is_shown_as_outdated(self):
        self.assertEqual(self.scenario("""
            const before = [service.otherPorts(false), service.otherPorts(true)];
            service.portReader.arguments = ['list'];
            service.portReader.text = JSON.stringify({ok: true, partial: true, inputs: [],
                                                      outputs: [{profile: '', port: 'speaker'}]});
            service.onExited(0);
            result = {before, error: service.portError, listed: service.ports.outputs.map(entry => entry.port)};
        """), {"before": [[], []], "error": "audio.ports_stale", "listed": ["speaker"]})

    def test_the_helper_result_updates_ports_only_on_success_and_resumes_the_queue(self):
        self.assertEqual(self.scenario("""
            const answer = (code, text) => { service.portReader.text = text; service.onExited(code); };
            const listing = name => JSON.stringify({outputs: [{port: name}], inputs: []});
            const deferred = service.deferred;
            pipewire.nodes.values = [{name: 'card', type: nodeTypes.AudioSink, isSink: true, isStream: false}];
            service.refreshPorts();
            service.selectPort({node: 'card', profile: '', port: 'speaker'}, false);
            service.portReader.running = false;
            answer(0, listing('kept'));
            answer(1, listing('failed'));
            answer(0, 'not json');
            answer(0, 'null');
            answer(0, '{"outputs": 1, "inputs": []}');
            answer(0, '{"outputs": []}');
            const ports = service.ports;
            const idle = service.portReader.arguments;
            deferred[0]();
            result = {ports, idle, resumed: service.portReader.arguments, deferred: deferred.length,
                      next: deferred.every(call => call === service.nextPorts)};
        """), {"ports": {"outputs": [{"port": "kept"}], "inputs": []}, "idle": ["list"],
               "resumed": ["port", "output", "card", "speaker"], "deferred": 6, "next": True})

    def test_every_helper_failure_is_published_until_the_next_request(self):
        self.assertEqual(self.scenario("""
            const answer = (code, text) => {
                service.refreshPorts();
                const cleared = service.portError;
                service.portReader.running = false;
                service.portReader.text = text;
                service.onExited(code);
                return [cleared, service.portError];
            };
            const listing = ok => JSON.stringify({ok, outputs: [{port: 'x'}], inputs: []});
            const good = answer(0, listing(true));
            const refused = answer(0, listing(false));
            const listed = service.ports.outputs.length;
            result = {good, refused, listed, crashed: answer(1, listing(true)), garbled: answer(0, 'not json'),
                      empty: answer(0, 'null'), shape: answer(0, '{"ok": true}'),
                      recovered: answer(0, listing(true))};
        """), {
            "good": ["", ""], "refused": ["", "audio.ports_failed"], "listed": 1,
            "crashed": ["", "audio.ports_failed"], "garbled": ["", "audio.ports_failed"],
            "empty": ["", "audio.ports_failed"], "shape": ["", "audio.ports_failed"],
            "recovered": ["", ""]})

    def test_an_unread_listing_keeps_the_known_ports_and_says_so(self):
        self.assertEqual(self.scenario("""
            const end = (command, answer) => {
                service.portReader.running = false;
                service.portError = '';
                service.portReader.arguments = command;
                service.portReader.text = JSON.stringify(answer);
                service.onExited(0);
                return [service.ports.outputs.map(entry => entry.port), service.portError];
            };
            end(['list'], {ok: true, outputs: [{port: 'known'}], inputs: []});
            const unread = ok => ({ok, listed: false, outputs: [], inputs: []});
            const change = ['port', 'output', 'card', 'known'];
            const changed = end(change, unread(true));
            const failed = end(change, unread(false));
            const listing = end(['list'], unread(false));
            // The waiting request reads the listing again: nothing to say yet.
            service.portQueue = [['port', 'input', 'mic', 'mic']];
            const replaced = end(change, unread(true));
            service.portQueue = [['select', 'input', 'mic']];
            const choiceWaits = end(change, unread(true));
            // A failure already announced is not softened by a later stale list.
            service.portQueue = [];
            service.portError = 'audio.ports_failed';
            service.portReader.text = JSON.stringify(unread(true));
            service.onExited(0);
            result = {changed, failed, listing, replaced, choiceWaits, after: service.portError};
        """), {"changed": [["known"], "audio.ports_stale"], "failed": [["known"], "audio.ports_failed"],
               "listing": [["known"], "audio.ports_failed"], "replaced": [["known"], ""],
               "choiceWaits": [["known"], "audio.ports_stale"], "after": "audio.ports_failed"})

    def test_a_listing_without_cards_keeps_the_known_ports_of_other_profiles(self):
        self.assertEqual(self.scenario("""
            const entry = (node, profile, card, port) => ({node, profile, card, port});
            const end = answer => {
                service.portReader.running = false;
                service.portError = '';
                service.portReader.arguments = ['list'];
                service.portReader.text = JSON.stringify(answer);
                service.onExited(0);
                const listed = key => service.ports[key].map(item => [item.node, item.card, item.port].join(' '));
                return [listed('outputs'), listed('inputs'), service.portError];
            };
            end({ok: true,
                 outputs: [entry('old', '', 'a', 'speaker'), entry('', 'p', 'a', 'hdmi'),
                           entry('', 'p', 'b', 'hdmi'), entry('', 'p', 'a', 'other')],
                 inputs: [entry('', 'p', 'a', 'mic')]});
            const partial = end({ok: true, partial: true, inputs: [],
                                 outputs: [entry('new', '', 'a', 'hdmi')]});
            const whole = end({ok: true, outputs: [], inputs: []});
            result = {partial, whole};
        """), {"partial": [["new a hdmi", " b hdmi", " a other"], [" a mic"], "audio.ports_stale"],
               "whole": [[], [], ""]})

    def test_a_second_profile_port_of_the_same_card_is_sent_even_if_the_first_exposes_it(self):
        self.assertEqual(self.scenario("""
            const entry = (profile, port) => ({node: '', profile, card: 'alsa_card.x', port});
            service.selectPort(entry('output:hdmi-stereo', 'hdmi-1'), false);
            service.selectPort(entry('output:hdmi-stereo-extra1', 'hdmi-2'), false);
            const first = service.portReader.arguments;
            // The first switch leaves the second port on a device: the waiting request still runs.
            service.portReader.running = false;
            service.portReader.text = JSON.stringify({ok: true, inputs: [],
                outputs: [{node: 'hdmi-sink', profile: '', card: '', port: 'hdmi-2'}]});
            service.onExited(0);
            service.deferred[0]();
            result = {first, second: service.portReader.arguments, left: service.portQueue,
                      error: service.portError};
        """), {"first": ["profile", "output", "alsa_card.x", "hdmi-1"],
               "second": ["profile", "output", "alsa_card.x", "hdmi-2"], "left": [], "error": ""})

    def test_the_failure_of_a_replaced_request_is_not_announced(self):
        self.assertEqual(self.scenario("""
            const sink = {name: 'chosen', type: nodeTypes.AudioSink, isSink: true, isStream: false};
            pipewire.nodes.values = [sink];
            const entry = port => ({node: '', profile: 'p', card: 'alsa_card.x', port});
            const end = ok => {
                service.portReader.running = false;
                service.portReader.text = JSON.stringify({ok, outputs: [], inputs: []});
                service.onExited(ok ? 0 : 1);
                const error = service.portError;
                service.nextPorts();
                return error;
            };
            // Replaced by a port of its direction, which then works.
            service.selectPort(entry('hdmi-1'), false);
            service.selectPort(entry('hdmi-2'), false);
            const replaced = [end(false), end(true)];
            // The waiting request reports its own failure.
            service.selectPort(entry('hdmi-1'), false);
            service.selectPort(entry('hdmi-2'), false);
            const both = [end(false), end(false)];
            // A device click replaces it as well.
            service.selectPort(entry('hdmi-1'), false);
            service.select(sink, false);
            const device = end(false);
            // A listing is replaced by the change that waits, which ends with its own.
            service.refreshPorts();
            service.selectPort(entry('hdmi-1'), false);
            const listing = [end(false), end(true)];
            // The other direction, or a listing, replaces nothing.
            service.selectPort(entry('hdmi-1'), false);
            service.selectPort(entry('mic'), true);
            const opposite = [end(false), end(true)];
            service.selectPort(entry('hdmi-1'), false);
            service.refreshPorts();
            const refresh = end(false);
            result = {replaced, both, device, listing, opposite, refresh};
        """), {"replaced": ["", ""], "both": ["", "audio.ports_failed"], "device": "", "listing": ["", ""],
               "opposite": ["audio.ports_failed", "audio.ports_failed"], "refresh": "audio.ports_failed"})

    def test_a_waiting_device_choice_does_not_stand_in_for_a_listing(self):
        self.assertEqual(self.scenario("""
            const sink = {name: 'sink', type: nodeTypes.AudioSink, isSink: true, isStream: false};
            const mic = {name: 'mic', type: nodeTypes.AudioSource, isSink: false, isStream: false};
            pipewire.nodes.values = [sink, mic];
            // Only the reapplication of a device choice is left behind the running listing.
            const onlyChoiceWaits = () => {
                service.portReader.running = false;
                service.portQueue = [];
                service.refreshPorts();
                service.selectPort({node: '', profile: 'p', card: 'alsa_card.x', port: 'hdmi'}, false);
                service.select(mic, true);
                service.select(sink, false);
            };
            const waiting = () => service.portQueue.map(command => command.join(' '));
            onlyChoiceWaits();
            const queued = waiting();
            service.portReader.text = '';
            service.onExited(1);
            const failed = service.portError;
            onlyChoiceWaits();
            service.refreshPorts();
            const listed = waiting();
            result = {queued, failed, listed};
        """), {"queued": ["select input mic"], "failed": "audio.ports_failed",
               "listed": ["list", "select input mic"]})

    def test_stream_volume_allows_150_percent_while_devices_clamp_to_100(self):
        self.assertEqual(self.scenario("""
            const sink = {ready: true, isStream: false, audio: {volume: 0.5, muted: false}};
            const app = {ready: true, isStream: true, audio: {volume: 0.5, muted: false}};
            service.setVolume(sink, 1.5);
            service.setVolume(app, 1.5);
            const atLimit = app.audio.volume;
            service.setVolume(app, 2.0);
            service.toggleMute(app);
            result = {sinkVolume: sink.audio.volume, atLimit, clampedStream: app.audio.volume, muted: app.audio.muted};
        """), {"sinkVolume": 1, "atLimit": 1.5, "clampedStream": 1.5, "muted": True})

    def test_panel_volume_label_clamps_amplified_volume(self):
        self.assertEqual(self.scenario("""
            pipewire.defaultAudioSource = {ready: true, audio: {volume: 1.5}};
            result = panel.detail;
        """), "100%")


@unittest.skipUnless(QS, "quickshell requerido para probar el panel de audio")
class AudioPanelQmlTests(unittest.TestCase):
    def test_three_section_panel_and_icon_only_bar_widget(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "audio-panel"
            root.mkdir()
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            shell = root / "shell.qml"
            shell.write_text(
                QML_AUDIO_PANEL
                .replace("WIDGET_URL", json.dumps((root / "modules/audio/Widget.qml").as_uri()))
                .replace("PANEL_URL", json.dumps((root / "modules/audio/Panel.qml").as_uri())),
                encoding="utf-8",
            )
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell), "--no-color"], env=env,
                timeout=12,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("AUDIO_PANEL_PASSED", output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)


QML_AUDIO_PANEL = r'''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    property var calls: []
    property int phase: 0
    readonly property string tinyPng: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
    readonly property var services: ({audio: audio})

    function record(entry) { calls = calls.concat([entry]); }
    function findAll(item, name, out = []) {
        if (!item)
            return out;
        if (item.objectName === name)
            out.push(item);
        const kids = item.children;
        if (kids) {
            for (let i = 0; i < kids.length; ++i)
                findAll(kids[i], name, out);
        }
        return out;
    }
    function find(item, name) {
        return findAll(item, name)[0] || null;
    }
    function require(condition, message) {
        if (!condition)
            throw new Error(message + " (fase " + phase + ")");
    }

    QtObject {
        id: speakerAudio
        property real volume: 0.5
        property bool muted: false
    }
    QtObject {
        id: speaker
        property string name: "alsa_speaker"
        property string description: "Altavoces"
        property bool ready: true
        property bool isStream: false
        property var audio: speakerAudio
    }
    QtObject {
        id: headphonesAudio
        property real volume: 0.7
        property bool muted: false
    }
    QtObject {
        id: headphones
        property string name: "usb_headphones"
        property string description: "Auriculares USB"
        property bool ready: true
        property bool isStream: false
        property var audio: headphonesAudio
    }
    QtObject {
        id: builtInMicAudio
        property real volume: 0.6
        property bool muted: false
    }
    QtObject {
        id: builtInMic
        property string name: "builtin_mic"
        property string description: "Micrófono interno"
        property bool ready: true
        property bool isStream: false
        property var audio: builtInMicAudio
    }
    QtObject {
        id: usbMicAudio
        property real volume: 0.8
        property bool muted: false
    }
    QtObject {
        id: usbMic
        property string name: "usb_mic"
        property string description: "Micrófono USB"
        property bool ready: true
        property bool isStream: false
        property var audio: usbMicAudio
    }
    QtObject {
        id: playerAudio
        property real volume: 0.8
        property bool muted: false
    }
    QtObject {
        id: playerStream
        property string name: "player"
        property bool ready: true
        property bool isStream: true
        property var properties: ({"application.name": "<b>Player</b>\u0001", "application.icon-name": "player"})
        property var audio: playerAudio
    }
    QtObject {
        id: callAudio
        property real volume: 1.0
        property bool muted: false
    }
    QtObject {
        id: callStream
        property string name: "call-app"
        property bool ready: true
        property bool isStream: true
        property var properties: ({"application.name": "Llamada"})
        property var audio: callAudio
    }

    QtObject {
        id: audio
        property bool available: true
        property bool hasDevices: false
        property int portRefreshes: 0
        property string portError: ""
        // A new revision stands for a changed port listing: the entries differ, so every port row is
        // rebuilt (a Repeater keeps its rows when the list it is given is equal).
        property int portsRevision: 0
        property var gonePorts: []
        property real streamMaxVolume: 1.5
        property var sink: hasDevices ? speaker : null
        property var source: hasDevices ? builtInMic : null
        readonly property bool sinkReady: !!(sink && sink.ready && sink.audio)
        readonly property bool sourceReady: !!(source && source.ready && source.audio)
        property var outputList: [speaker, headphones]
        property var inputList: [builtInMic, usbMic]
        property var streamList: [playerStream, callStream]
        readonly property var outputs: hasDevices ? outputList : []
        readonly property var inputs: hasDevices ? inputList : []
        readonly property var streams: hasDevices ? streamList : []
        readonly property string icon: Icons.glyph(sinkReady ? "audio-high" : "audio-unavailable")

        function setVolume(node, value) {
            const limit = node.isStream ? streamMaxVolume : 1;
            const clamped = Math.max(0, Math.min(limit, value));
            node.audio.volume = clamped;
            root.record("vol:" + node.name + ":" + Math.round(clamped * 100));
        }
        function toggleMute(node) {
            node.audio.muted = !node.audio.muted;
            root.record("mute:" + node.name + ":" + node.audio.muted);
        }
        function adjust(direction) { root.record("adjust:" + direction); }
        function select(node, input) {
            if (input)
                source = node;
            else
                sink = node;
            root.record("select:" + (input ? "in" : "out") + ":" + node.name);
        }
        function refreshPorts() { portRefreshes++; }
        function portsFor(node, input) {
            if (node !== (input ? builtInMic : speaker))
                return [];
            return present(input
                ? [{port: "internal", label: "Interno", available: true, active: true},
                   {port: "jack", label: "Jack", available: false, active: false}]
                : [{port: "speaker", label: "Altavoz", available: true, active: true},
                   {port: "headphones", label: "Auriculares", available: false, active: false}]);
        }
        function otherPorts(input) {
            if (!hasDevices)
                return [];
            return present(input
                ? [{port: "rear", label: "Trasero", available: false, profile: "input:x"}]
                : [{port: "hdmi", label: "HDMI", detail: "Tarjeta", available: true, profile: "output:x"}]);
        }
        function present(entries) {
            const revision = portsRevision;
            return entries.filter(entry => !gonePorts.includes(entry.port))
                .map(entry => Object.assign({revision: revision}, entry));
        }
        function selectPort(entry, input) { root.record("port:" + (input ? "in" : "out") + ":" + entry.port); }
        function nodeLabel(node) { return node.description || node.name; }
        function streamLabel(node) { return node.properties["application.name"] || node.name; }
        function streamIcon(node) { return node.properties["application.icon-name"] ? root.tinyPng : ""; }
    }

    // A window, so that rows can take the keyboard focus.
    Window {
        visible: true
        width: 360
        height: 540

        ModuleHost {
            id: widgetHost
            entry: ({id: "audio", widget: WIDGET_URL, panel: PANEL_URL, settings: {}})
            screen: null
            services: root.services
        }

        Loader {
            id: panelLoader
            width: 360
            height: 540
            Component.onCompleted: setSource(PANEL_URL, {settings: {}, screen: null, services: root.services})
        }
    }

    property var focusedRow: null

    function focusRow(row) {
        row.forceActiveFocus(Qt.TabFocusReason);
        // The mute buttons are plain items, without visualFocus: their highlight follows activeFocus.
        require(row.activeFocus && row.visualFocus !== false, "la fila toma el foco de teclado: " + row.objectName);
        focusedRow = row;
    }

    function requireRefocused(panel, name, index, message) {
        const row = findAll(panel, name)[index];
        require(row && row !== focusedRow && row.activeFocus && row.visualFocus !== false, message);
    }

    // Focus steps: each one runs a turn after the change made by the previous one.
    property int step: 0
    readonly property var focusSteps: [
        panel => {
            require(find(panel, "audioError").visible === false, "sin aviso de fallo");
            focusRow(findAll(panel, "outputPort")[1]);
            audio.portsRevision++;
        },
        panel => {
            requireRefocused(panel, "outputPort", 1, "el puerto conserva el foco al asignar la lista otra vez");
            focusRow(findAll(panel, "outputPort")[1]);
            audio.gonePorts = ["headphones"];
        },
        panel => {
            require(findAll(panel, "outputPort")[0].activeFocus, "el puerto perdido pasa el foco al primero");
            focusRow(findAll(panel, "outputPort")[0]);
            audio.gonePorts = ["headphones", "speaker"];
        },
        panel => {
            require(panel.activeFocus, "sin puertos el foco queda en el panel");
            audio.gonePorts = [];
        },
        panel => {
            const mute = find(panel, "outputMute");
            mute.forceActiveFocus(Qt.TabFocusReason);
            audio.portsRevision++;
        },
        panel => {
            require(find(panel, "outputMute").activeFocus, "una actualización no mueve el foco de otro control");
            focusRow(find(panel, "outputOther"));
            audio.portsRevision++;
        },
        panel => {
            requireRefocused(panel, "outputOther", 0, "otra salida conserva el foco");
            panelLoader.height = 160;
            focusRow(find(panel, "inputOther"));
            require(focusedRow.mapToItem(panel, 0, 0).y > panel.height, "la fila empieza fuera de la vista");
            audio.portsRevision++;
        },
        panel => {
            requireRefocused(panel, "inputOther", 0, "otra entrada conserva el foco");
            // The old row is destroyed by now, which leaves focusedRow null: measure the new one.
            const row = find(panel, "inputOther");
            const top = row.mapToItem(panel, 0, 0).y;
            require(top >= 0 && top + row.height <= panel.height, "la fila queda a la vista: " + top);
            audio.gonePorts = ["rear"];
        },
        panel => {
            require(panel.activeFocus, "sin otras entradas el foco queda en el panel");
            audio.portError = "audio.ports_failed";
        },
        panel => {
            const error = find(panel, "audioError");
            require(error.visible && error.textFormat === Text.PlainText
                && error.text === "The audio ports could not be read or changed", "aviso de fallo visible");
            audio.portError = "audio.device_gone";
        },
        panel => {
            require(find(panel, "audioError").text === "The chosen device is no longer available",
                "aviso de dispositivo perdido");
            audio.portError = "";
            audio.gonePorts = [];
            panelLoader.height = 540;
        },
        // A device row keeps the focus when the list of devices changes.
        panel => {
            focusRow(findAll(panel, "outputDevice")[1]);
            audio.outputList = [headphones];
        },
        panel => {
            requireRefocused(panel, "outputDevice", 0, "la salida conserva el foco al cambiar la lista");
            audio.outputList = [speaker, headphones];
        },
        // So does a port row inside a device.
        panel => {
            focusRow(findAll(panel, "outputPort")[1]);
            audio.outputList = [headphones, speaker];
        },
        panel => {
            requireRefocused(panel, "outputPort", 1, "el puerto conserva el foco al cambiar los dispositivos");
            focusRow(findAll(panel, "inputPort")[1]);
            audio.inputList = [usbMic, builtInMic];
        },
        panel => {
            requireRefocused(panel, "inputPort", 1, "el puerto de entrada conserva el foco");
            // The device of the focused port goes away: the first row of the list takes the focus.
            audio.inputList = [usbMic];
        },
        panel => {
            require(findAll(panel, "inputDevice")[0].activeFocus, "sin su dispositivo el foco va a la primera fila");
            audio.inputList = [];
        },
        panel => {
            require(panel.activeFocus, "sin dispositivos el foco queda en el panel");
            audio.inputList = [builtInMic, usbMic];
        },
        panel => {
            focusRow(findAll(panel, "outputDevice")[0]);
            audio.outputList = [speaker];
        },
        panel => {
            require(findAll(panel, "outputDevice")[0].activeFocus, "salida perdida: foco en la primera");
            focusRow(findAll(panel, "streamMute")[1]);
            audio.streamList = [callStream];
        },
        // Stream rows are rebuilt too, and each has two controls.
        panel => {
            requireRefocused(panel, "streamMute", 0, "la fuente conserva el foco al cambiar la lista");
            focusRow(findAll(panel, "streamVolume")[0]);
            audio.streamList = [playerStream, callStream];
        },
        panel => {
            requireRefocused(panel, "streamVolume", 1, "el volumen de la fuente conserva el foco");
            audio.streamList = [playerStream];
        },
        panel => {
            require(findAll(panel, "streamMute")[0].activeFocus, "fuente perdida: foco en la primera");
            audio.streamList = [];
        },
        panel => {
            require(panel.activeFocus, "sin fuentes el foco queda en el panel");
        }
    ]

    Timer {
        interval: 25
        running: true
        repeat: true
        onTriggered: {
            try {
                root.verify();
            } catch (error) {
                console.error(error);
                Qt.exit(1);
            }
        }
    }

    Timer {
        interval: 8000
        running: true
        onTriggered: {
            console.error("Tiempo agotado en fase " + root.phase);
            Qt.exit(2);
        }
    }

    function verify() {
        const panel = panelLoader.item;
        if (phase === 0 && widgetHost.contractValid && panel) {
            require(widgetHost.widget.icon !== "" && !widgetHost.widget.showText && widgetHost.widget.text === "",
                "el widget de la barra debe mostrar solo icono sin texto");
            require(find(panel, "outputHeader").label === "Salida", "sección Salida");
            require(find(panel, "inputHeader").label === "Entrada", "sección Entrada");
            require(find(panel, "streamsHeader").label === "Fuentes", "sección Fuentes");
            require(audio.portRefreshes === 1, "los puertos se leen una vez al abrir");
            require(find(panel, "outputEmpty").visible && find(panel, "inputEmpty").visible
                && find(panel, "streamsEmpty").visible, "estados vacíos iniciales");
            audio.hasDevices = true;
            phase++;
        } else if (phase === 1 && panel) {
            const rows = findAll(panel, "streamRow");
            const icons = findAll(panel, "streamIcon");
            if (rows.length !== 2 || icons.length !== 2 || icons[0].status !== Image.Ready)
                return;
            require(!find(panel, "outputEmpty").visible && !find(panel, "inputEmpty").visible
                && !find(panel, "streamsEmpty").visible, "los estados vacíos deben ocultarse");

            const outDevices = findAll(panel, "outputDevice");
            require(outDevices.length === 2 && outDevices[0].highlighted && !outDevices[1].highlighted,
                "dispositivos de salida");
            outDevices[1].clicked();
            require(audio.sink === headphones && outDevices[1].highlighted, "cambio de salida predeterminada");

            const inDevices = findAll(panel, "inputDevice");
            require(inDevices.length === 2 && inDevices[0].highlighted && !inDevices[1].highlighted,
                "dispositivos de entrada");
            inDevices[1].clicked();
            require(audio.source === usbMic && inDevices[1].highlighted, "cambio de micrófono predeterminado");

            const outSlider = find(panel, "outputVolume");
            outSlider.value = 0.65;
            outSlider.moved();
            find(panel, "outputMute").clicked();

            const inSlider = find(panel, "inputVolume");
            inSlider.value = 0.4;
            inSlider.moved();
            find(panel, "inputMute").clicked();

            const fallbacks = findAll(panel, "streamFallbackIcon");
            require(icons[0].visible && !fallbacks[0].visible, "icono de aplicación cargado");
            require(!icons[1].visible && fallbacks[1].visible, "icono genérico de respaldo");

            const names = findAll(panel, "streamName");
            require(names[0].text === "<b>Player</b>" && names[0].textFormat === Text.PlainText,
                "nombre de flujo saneado y plano");

            const sliders = findAll(panel, "streamVolume");
            const percents = findAll(panel, "streamPercent");
            require(sliders[0].to === 1.5, "el deslizador de fuente debe llegar a 150 %");
            sliders[0].value = 1.5;
            sliders[0].moved();
            require(percents[0].text === "150%" && Qt.colorEqual(percents[0].color, Theme.warning),
                "porcentaje amplificado de 150 %");
            findAll(panel, "streamMute")[0].clicked();

            const outPorts = findAll(panel, "outputPort");
            require(outPorts.length === 2 && outPorts[0].highlighted && !outPorts[1].highlighted,
                "puertos de salida");
            require(outPorts[1].text === "Auriculares (no conectado)", "puerto sin conectar");
            outPorts[1].clicked();
            const inPorts = findAll(panel, "inputPort");
            require(inPorts.length === 2 && inPorts[0].highlighted && inPorts[1].text === "Jack (no conectado)",
                "puertos de entrada");
            inPorts[1].clicked();
            require(find(panel, "outputOthers").visible && find(panel, "inputOthers").visible, "otros puertos");
            require(find(panel, "outputOther").text === "HDMI · Tarjeta", "otra salida");
            require(find(panel, "inputOther").text === "Trasero (no conectado)", "otra entrada");
            find(panel, "outputOther").clicked();
            find(panel, "inputOther").clicked();

            I18n.language = "en";
            phase++;
        } else if (phase === 2 && panel && I18n.selectedLanguage === "en"
                   && find(panel, "outputHeader").label === "Output") {
            require(find(panel, "inputHeader").label === "Input"
                && find(panel, "streamsHeader").label === "Streams", "traducción al inglés");

            require(JSON.stringify(calls) === JSON.stringify([
                "select:out:usb_headphones",
                "select:in:usb_mic",
                "vol:usb_headphones:65",
                "mute:usb_headphones:true",
                "vol:usb_mic:40",
                "mute:usb_mic:true",
                "vol:player:150",
                "mute:player:true",
                "port:out:headphones",
                "port:in:jack",
                "port:out:hdmi",
                "port:in:rear",
            ]), "llamadas registradas: " + calls);
            require(find(panel, "outputPort").text === "Altavoz"
                && findAll(panel, "outputPort")[1].text === "Auriculares (not connected)", "puertos en inglés");
            require(audio.portRefreshes === 1, "ningún sondeo posterior");
            phase++;
        } else if (phase === 3 && panel) {
            if (step < focusSteps.length) {
                focusSteps[step++](panel);
                return;
            }
            console.log("AUDIO_PANEL_PASSED");
            Qt.exit(0);
        }
    }
}
'''


class ModuleContractTests(unittest.TestCase):
    def test_modules_discover_enable_disable_and_publish_dropdown_paths(self):
        modules, errors = discover(ROOT / "shell/modules", official_roots=(ROOT / "shell/modules",))
        self.assertEqual(errors, {})
        defaults = json.loads((ROOT / "config/config.default.json").read_text())
        runtime, _ = resolve(validate_config(defaults), modules, errors, {})
        self.assertIn("audio", runtime["modules"])
        self.assertIn("network", runtime["modules"])
        for enabled in [True, False]:
            config = validate_config({"modules": {name: {"enabled": enabled} for name in ("audio", "network")}}, defaults)
            runtime, _ = resolve(config, modules, errors, {})
            for name in ["audio", "network"]:
                self.assertFalse(modules[name]["defaultEnabled"])
                self.assertEqual(name in runtime["modules"], enabled)
                if enabled:
                    self.assertIn([name], runtime["layout"]["right"])
                    self.assertTrue(runtime["modules"][name]["panel"].endswith("/Panel.qml"))

    def test_the_documented_nmcli_locale_is_the_one_the_service_sets(self):
        source = (ROOT / "shell/core/NetworkService.qml").read_text()
        locale = re.search(r'environment: \(\{LC_ALL: "([^"]+)"', source).group(1)
        docs = (ROOT / "docs/MODULOS.md").read_text()
        section = docs[docs.index("`network` requiere `/usr/bin/nmcli`"):]
        self.assertEqual(re.search(r"`LC_ALL=([^`]+)`", section).group(1), locale)


@unittest.skipUnless(NODE, "node requerido para ejercitar el runner de nmcli sin Quickshell")
class NetworkRunnerTests(unittest.TestCase):
    def scenario(self, script):
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local QML, test scenarios only
            [NODE, "-e", r"""
                const fs = require('fs');
                const vm = require('vm');
                const model = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), model);
                const source = fs.readFileSync(process.argv[2], 'utf8');
                const methods = [...source.matchAll(/^    function (\w+)\((.*?)\): \w+ \{([\s\S]*?)^    \}/gm)]
                    .map(match => 'function ' + match[1] + '(' + match[2].replace(/:\s*\w+/g, '') + ') {' + match[3] + '}').join('\n');
                const signals = [];
                const globalDnsAppliedEvents = [];
                const state = {
                    Model: model, moduleEnabled: true, available: false, wifiEnabled: false,
                    statusKey: '', reportedState: '', errorKey: '', devices: [], networks: [], profiles: [],
                    wiredProfiles: [], activeWifiProfiles: [], connectionDetails: [], activeHotspot: null, hotspotShareable: false,
                    hotspotCredentials: null,
                    startingHotspot: null, pendingIpv4: null, pendingGlobalDns: null, qrSvg: '', qrProcess: {input: ''},
                    globalDnsApplied: (mode, custom) => globalDnsAppliedEvents.push({mode, custom}),
                    globalDnsAppliedEvents,
                    ipv4Saved: () => {}, copyStatusKey: '',
                    activeQuery: ['--fields', 'NAME,UUID,TYPE,STATE,ACTIVE-PATH', 'connection', 'show', '--active'],
                    activeUuidQuery: ['--fields', 'UUID', 'connection', 'show', '--active'],
                    activeLinkQuery: ['--fields', 'UUID,DEVICE,ACTIVE-PATH', 'connection', 'show', '--active'],
                    ipv4Profiles: {}, ipv4Reads: {}, readingIpv4: '',
                    task: '', output: '', remaining: 0, failed: false, manualScan: false,
                    initialized: true, discarding: false,
                    process: {running: false, processId: 123, command: [], signal: value => signals.push(value)},
                    deadline: {running: false, restart() {this.running = true}, stop() {this.running = false}},
                    signals, result: null,
                    joining: null, wifiProfiles: [], joinEvents: [], detached: [], profileSsids: {},
                    joinLeftover: '', joinFailureKey: '', actionFailureKey: '', I18n: {t: key => key}, wiredUuid: '',
                };
                state.joinFinished = (ssid, ok, key) => state.joinEvents.push([ssid, ok, key]);
                state.Quickshell = {execDetached: command => state.detached.push(command)};
                Object.defineProperty(state, 'busy', {get() {return this.task !== '' || this.process.running}});
                state.network = state;
                state.reply = function(code, output) {
                    this.process.running = false;
                    this.output = output;
                    this.complete(code);
                }.bind(state);
                const context = vm.createContext(state);
                vm.runInContext(methods, context);
                // As in QML: the handler of the source runs when errorKey really changes.
                const errorHandler = source.match(/^    onErrorKeyChanged: (.*)$/m)[1];
                let errorKey = state.errorKey;
                Object.defineProperty(state, 'errorKey', {get: () => errorKey, set: value => {
                    if (value === errorKey)
                        return;
                    errorKey = value;
                    vm.runInContext(errorHandler, context);
                }});
                const enabledHandler = source.match(/^    onModuleEnabledChanged: \{([\s\S]*?)^    \}/m)[1];
                state.setEnabled = value => {
                    state.moduleEnabled = value;
                    vm.runInContext('(function() {' + enabledHandler + '})()', context);
                };
                vm.runInContext(fs.readFileSync(0, 'utf8'), context, {timeout: 1000});
                console.log(JSON.stringify(state.result));
            """, str(ROOT / "shell/core/NetworkModel.js"), str(ROOT / "shell/core/NetworkService.qml")],
            input=script, text=True, capture_output=True, check=True, timeout=5,
        )
        return json.loads(result.stdout)

    def test_queries_serialize_and_automatic_refresh_never_scans(self):
        result = self.scenario("""
            const commands = [];
            refresh(false); commands.push(process.command.slice(8));
            reply(0, 'connected\\n'); commands.push(process.command.slice(8));
            reply(0, 'enabled\\n'); commands.push(process.command.slice(8));
            reply(0, 'wlan0:wifi:connected:cafe\\n'); commands.push(process.command.slice(8));
            reply(0, 'cafe:aabbccdd-1111-2222-3333-444444444444:802-11-wireless\\n');
            commands.push(process.command.slice(8));
            reply(0, 'connection.uuid:aabbccdd-1111-2222-3333-444444444444\\n802-11-wireless.ssid:cafe\\n');
            commands.push(process.command.slice(8));
            reply(0, ''); commands.push(process.command.slice(8));
            reply(0, 'yes:cafe:80:WPA2\\n');
            commands.push(process.command.slice(8));
            const pending = {busy, deadline: deadline.running};
            reply(0, 'GENERAL.DEVICE:wlan0\\nIP4.ADDRESS[1]:192.0.2.10/24\\n');
            result = {commands, pending, available, busy, signal: networks[0].signal,
                address: connectionDetails[0].address, deadline: deadline.running};
        """)
        self.assertEqual(result, {"commands": [
            ["--fields", "STATE", "general", "status"], ["radio", "wifi"],
            ["--fields", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"],
            ["--fields", "NAME,UUID,TYPE", "connection", "show"],
            ["--fields", "connection.uuid,802-11-wireless.ssid", "connection", "show",
             "uuid", "aabbccdd-1111-2222-3333-444444444444"],
            ["--fields", "NAME,UUID,TYPE,STATE,ACTIVE-PATH", "connection", "show", "--active"],
            ["--fields", "ACTIVE,SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "no"],
            ["--fields", "GENERAL.DEVICE,IP4,IP6", "device", "show"],
        ], "pending": {"busy": True, "deadline": True}, "available": True, "busy": False, "signal": 80,
            "address": ["192.0.2.10/24"], "deadline": False})

    # Replies that take a full refresh up to each of its reads.
    READ_STEPS: ClassVar[dict[str, list[str]]] = {
        "status": [],
        "radio": ["connected\n"],
        "devices": ["connected\n", "enabled\n"],
        "profiles": ["connected\n", "enabled\n", "wlan0:wifi:connected:cafe\n"],
        "ssids": ["connected\n", "enabled\n", "wlan0:wifi:connected:cafe\n",
                  "cafe:aabbccdd-1111-2222-3333-444444444444:802-11-wireless\n"],
        "active": ["connected\n", "enabled\n", "wlan0:wifi:connected:cafe\n", ""],
        "networks": ["connected\n", "enabled\n", "wlan0:wifi:connected:cafe\n", "", ""],
        "details": ["connected\n", "enabled\n", "wlan0:wifi:connected:cafe\n", "", "", ""],
    }

    def failed_read(self, kind, code):
        replies = json.dumps(self.READ_STEPS[kind])
        return self.scenario(f"""
            refresh(false);
            for (const data of {replies}) reply(0, data);
            const step = task;
            reply({code}, '');
            result = {{step, errorKey, available, statusKey}};
        """)

    def test_a_single_failed_read_is_not_reported_as_a_missing_nmcli(self):
        for kind in ("status", "radio", "devices", "profiles", "active", "networks"):
            # Generic error, nmcli's own wait expiring and a crash.
            for code in (1, 3, -1):
                with self.subTest(kind=kind, code=code):
                    result = self.failed_read(kind, code)
                    self.assertEqual(result["step"], kind)
                    self.assertEqual(result["errorKey"], "network.read_failed")
                    self.assertEqual(result["available"], kind != "status")
                    self.assertNotEqual(result["statusKey"], "network.unavailable")

    def test_a_read_without_nmcli_or_networkmanager_reports_them_as_unavailable(self):
        for kind in self.READ_STEPS:
            for code in (8, 127):
                with self.subTest(kind=kind, code=code):
                    self.assertEqual(self.failed_read(kind, code), {
                        "step": kind, "errorKey": "network.nmcli_unavailable",
                        "available": False, "statusKey": "network.unavailable"})

    def test_a_failed_status_read_keeps_what_was_already_known(self):
        for end, error_key in [("reply(1, '');", "network.read_failed"),
                               ("reply(0, '');", "network.read_failed"),
                               ("reply(0, 'two:fields\\n');", "network.read_failed"),
                               ("abort('network.timeout'); reply(-1, '');", "network.timeout"),
                               ("abort('network.output_limit'); reply(-1, '');", "network.output_limit")]:
            with self.subTest(error_key):
                self.assertEqual(self.scenario("""
                    available = true; wifiEnabled = true; statusKey = 'common.connected';
                    devices = [{type: 'wifi'}]; networks = [{ssid: 'old'}];
                    refresh(false);
                """ + end + """
                    result = {errorKey, available, wifiEnabled, statusKey, devices, networks, busy};
                """), {"errorKey": error_key, "available": True, "wifiEnabled": True,
                       "statusKey": "common.connected", "devices": [{"type": "wifi"}],
                       "networks": [{"ssid": "old"}], "busy": False})

    def test_a_failed_first_read_leaves_the_status_unknown_instead_of_checking(self):
        for end in ("reply(1, '');", "reply(0, '');"):
            with self.subTest(end):
                self.assertEqual(self.scenario("""
                    statusKey = 'network.checking_manager';
                    refresh(false);
                """ + end + """
                    result = {errorKey, available, statusKey};
                """), {"errorKey": "network.read_failed", "available": False,
                       "statusKey": "common.unknown"})

    def test_a_failed_read_after_an_absence_leaves_the_status_unknown(self):
        for code in (8, 127):
            with self.subTest(code=code):
                self.assertEqual(self.scenario(f"""
                    refresh(false); reply({code}, '');
                    const absent = statusKey;
                    refresh(false); reply(1, '');
                    result = {{absent, errorKey, available, statusKey}};
                """), {"absent": "network.unavailable", "errorKey": "network.read_failed",
                       "available": False, "statusKey": "common.unknown"})

    def test_an_unreadable_radio_reply_does_not_switch_wifi_off(self):
        for data in ("", "\\n", "garbage\\n"):
            with self.subTest(data=data):
                self.assertEqual(self.scenario(f"""
                    available = true; wifiEnabled = true; networks = [{{ssid: 'old'}}];
                    refresh(false); reply(0, 'connected\\n'); reply(0, '{data}');
                    result = {{errorKey, available, wifiEnabled, networks, busy}};
                """), {"errorKey": "network.read_failed", "available": True, "wifiEnabled": True,
                       "networks": [{"ssid": "old"}], "busy": False})

    def test_an_action_without_networkmanager_reports_it_as_unavailable(self):
        for code in (8, 127):
            with self.subTest(code=code):
                self.assertEqual(self.scenario(f"""
                    available = true;
                    setWifi(false); reply({code}, '');
                    result = {{errorKey, available, statusKey}};
                """), {"errorKey": "network.nmcli_unavailable", "available": False,
                       "statusKey": "network.unavailable"})

    # A radio read that fails leaves NetworkManager available with a read warning on screen.
    PREVIOUS_READ_FAILURE = (
        "const uuid = 'aabbccdd-1111-2222-3333-444444444444';"
        " refresh(false); reply(0, 'connected\\n'); reply(1, '');"
        " wifiEnabled = true; profiles = [{name: 'cafe', uuid}];"
        " wifiName = 'wlan0'; activeHotspot = {uuid}; hotspotShareable = true;"
        " var hotspotActive = false; qrProcess.running = false; var copyProcess = {running: false};")
    # The actions that drop the previous warning as they start, and what each one needs.
    ACTIONS: ClassVar[dict[str, str]] = {
        "setWifi": "setWifi(false);",
        "connectProfile": "connectProfile(uuid);",
        "startHotspot": "activeHotspot = null; startHotspot('cafe', 'password123');",
        "stopHotspot": "hotspotActive = true; stopHotspot();",
        "showQr": "showQr();",
        "copyPassword": "copyPassword();",
    }

    def test_an_action_replaces_a_previous_read_failure_with_its_own_outcome(self):
        for name, action in self.ACTIONS.items():
            for code, error_key, available in [(8, "network.nmcli_unavailable", False),
                                               (127, "network.nmcli_unavailable", False),
                                               (1, "network.action_failed", True)]:
                with self.subTest(action=name, code=code):
                    self.assertEqual(self.scenario(self.PREVIOUS_READ_FAILURE + f"""
                        const before = errorKey;
                        {action}
                        const started = busy, during = errorKey;
                        reply({code}, '');
                        result = {{before, started, during, errorKey, available}};
                    """), {"before": "network.read_failed", "started": True, "during": "",
                           # Sharing changes neither a profile nor Wi-Fi: its warning does not say so.
                           "errorKey": "network.hotspot_share_failed"
                           if code == 1 and name in ("showQr", "copyPassword") else error_key,
                           "available": available})

    def test_a_refused_action_keeps_the_previous_warning(self):
        for name, action in [("unknown profile", "connectProfile('--ask');"),
                             ("no password", "startHotspot('cafe', '');"),
                             ("no hotspot", "hotspotActive = false; stopHotspot();"),
                             ("nothing to share", "hotspotShareable = false; showQr(); copyPassword();")]:
            with self.subTest(name):
                self.assertEqual(self.scenario(self.PREVIOUS_READ_FAILURE + action + """
                    result = {errorKey, busy};
                """), {"errorKey": "network.read_failed", "busy": False})

    def test_an_ipv4_read_replaces_a_previous_read_failure(self):
        for replies, error_key in [("reply(8, '');", "network.nmcli_unavailable"),
                                   ("reply(127, '');", "network.nmcli_unavailable"),
                                   ("reply(1, ''); reply(1, '');", "network.ipv4_read_failed"),
                                   ("reply(1, ''); reply(8, '');", "network.nmcli_unavailable"),
                                   ("profiles = []; reply(1, '');", "network.ipv4_read_failed"),
                                   ("abort('network.timeout'); reply(-1, '');", "network.timeout")]:
            with self.subTest(replies):
                self.assertEqual(self.scenario(self.PREVIOUS_READ_FAILURE + """
                    readIpv4(uuid);
                    const started = busy;
                """ + replies + """
                    result = {started, errorKey, busy};
                """), {"started": True, "errorKey": error_key, "busy": False})

    def test_an_ipv4_read_without_networkmanager_reports_it_unless_a_reapply_failed(self):
        for code in (8, 127):
            for previous, error_key in [("", "network.nmcli_unavailable"),
                                        ("network.action_failed", "network.nmcli_unavailable"),
                                        ("network.ipv4_reapply_failed", "network.ipv4_reapply_failed")]:
                with self.subTest(code=code, previous=previous):
                    self.assertEqual(self.scenario(f"""
                        available = true;
                        const uuid = 'aabbccdd-1111-2222-3333-444444444444';
                        profiles = [{{name: 'cafe', uuid}}];
                        errorKey = '{previous}';
                        readIpv4(uuid);
                        reply({code}, '');
                        result = {{errorKey, available}};
                    """), {"errorKey": error_key, "available": False})

    def test_absence_replaces_an_earlier_deadline_or_size_warning(self):
        # The SSID read runs out, the refresh goes on and a later read finds nothing to talk to.
        replies = json.dumps(self.READ_STEPS["ssids"])
        for key in ("network.timeout", "network.output_limit"):
            for step, before in (("active", ""), ("networks", "reply(0, '');")):
                for code in (8, 127):
                    with self.subTest(key=key, step=step, code=code):
                        self.assertEqual(self.scenario(f"""
                            refresh(false);
                            for (const data of {replies}) reply(0, data);
                            abort('{key}'); reply(-1, '');
                            const before = errorKey;
                            {before}
                            const step = task;
                            reply({code}, '');
                            result = {{before, step, errorKey, available, statusKey}};
                        """), {"before": key, "step": step, "errorKey": "network.nmcli_unavailable",
                               "available": False, "statusKey": "network.unavailable"})

    def test_absence_after_a_failed_action_replaces_its_warning(self):
        for code in (8, 127):
            with self.subTest(code=code):
                self.assertEqual(self.scenario(f"""
                    available = true;
                    profiles = [{{name: 'cafe', uuid: 'aabbccdd-1111-2222-3333-444444444444'}}];
                    applyGlobalDns('dhcp', '');
                    reply(0, ''); reply(1, '');
                    const before = errorKey, step = task;
                    reply({code}, '');
                    result = {{before, step, errorKey, available}};
                """), {"before": "network.action_failed", "step": "status",
                       "errorKey": "network.nmcli_unavailable", "available": False})

    def test_the_refresh_after_a_failed_reapply_keeps_that_warning(self):
        uuid = "aabbccdd-1111-2222-3333-444444444444"
        active = f"{uuid}:wlan0:/org/freedesktop/NetworkManager/ActiveConnection/3"
        for end in ("abort('network.timeout'); reply(-1, '');",
                    "abort('network.output_limit'); reply(-1, '');",
                    "reply(8, '');", "reply(127, '');", "reply(1, '');"):
            with self.subTest(end):
                self.assertEqual(self.scenario(f"""
                    available = true; profiles = [{{name: 'cafe', uuid: '{uuid}'}}];
                    applyIpv4('{uuid}', {{addressEdited: true, method: 'auto'}});
                    reply(0, '{active}\\n'); reply(0, ''); reply(0, '{active}\\n');
                    reply(1, ''); reply(0, '{active}\\n'); reply(1, '');
                    const step = task;
                    {end}
                    result = {{step, errorKey, busy}};
                """), {"step": "status", "errorKey": "network.ipv4_reapply_failed", "busy": False})

    def test_a_failed_ipv4_read_is_not_hidden_by_an_earlier_read_warning(self):
        # A whole refresh whose SSID read ran out leaves that warning on screen.
        replies = json.dumps(self.READ_STEPS["ssids"])
        uuid = "aabbccdd-1111-2222-3333-444444444444"
        for key in ("network.timeout", "network.output_limit"):
            for failure in ("reply(1, ''); reply(1, '');", "profiles = []; reply(1, '');"):
                with self.subTest(key=key, failure=failure):
                    self.assertEqual(self.scenario(f"""
                        refresh(false);
                        for (const data of {replies}) reply(0, data);
                        abort('{key}'); reply(-1, '');
                        reply(0, ''); reply(0, ''); reply(0, '');
                        const before = errorKey, idle = !busy;
                        readIpv4('{uuid}');
                        {failure}
                        result = {{before, idle, errorKey, busy}};
                    """), {"before": key, "idle": True, "errorKey": "network.ipv4_read_failed",
                           "busy": False})

    FAILED_READS: ClassVar[dict[str, str]] = {
        "exit status": "reply(1, ''); reply(1, '');",
        "deadline": "abort('network.timeout'); reply(-1, '');",
        "output limit": "abort('network.output_limit'); reply(-1, '');",
    }
    WIFI_PROFILE = (
        "available = true; wifiEnabled = true; wifiName = 'wlan0'; var hotspotActive = false;"
        " const uuid = 'aabbccdd-1111-2222-3333-444444444444';"
        " profiles = [{name: 'cafe', uuid}];"
        r" const active = uuid + ':wlan0:/org/freedesktop/NetworkManager/ActiveConnection/3\n';")
    APPLY_IPV4 = "applyIpv4(uuid, {addressEdited: true, method: 'auto'}); reply(0, active);"
    # What a failed action leaves on screen once nothing else is running.
    FAILED_ACTIONS: ClassVar[list[tuple[str, str, str]]] = [
        ("action", "setWifi(false); reply(1, '');", "network.action_failed"),
        ("action deadline", "setWifi(false); abort('network.timeout'); reply(-1, '');", "network.timeout"),
        ("action output limit", "setWifi(false); abort('network.output_limit'); reply(-1, '');",
         "network.output_limit"),
        ("hotspot without identifier", "startHotspot('cafe', 'password123'); reply(0, '');",
         "network.action_failed"),
        ("ipv4 not saved", APPLY_IPV4 + " reply(1, '');", "network.ipv4_save_failed"),
        ("ipv4 not applied", APPLY_IPV4 + " reply(0, ''); reply(0, active); reply(1, ''); reply(0, active);"
         " reply(1, ''); abort('network.timeout'); reply(-1, '');", "network.ipv4_reapply_failed"),
    ]

    def test_a_later_failed_ipv4_read_keeps_the_warning_of_a_failed_action(self):
        for name, action, key in self.FAILED_ACTIONS:
            for failure, replies in self.FAILED_READS.items():
                with self.subTest(action=name, failure=failure):
                    self.assertEqual(self.scenario(self.WIFI_PROFILE + action + """
                        const before = errorKey, idle = !busy;
                        readIpv4(uuid);
                        const reading = task;
                    """ + replies + """
                        result = {before, idle, reading, errorKey, busy};
                    """), {"before": key, "idle": True, "reading": "ipv4Read", "errorKey": key,
                           "busy": False})

    # A global DNS change that fails is followed by a refresh that keeps its warning.
    FAILED_GLOBAL_DNS: ClassVar[list[tuple[str, str, str]]] = [
        ("refused", "applyGlobalDns('dhcp', ''); reply(0, ''); reply(1, '');", "network.action_failed"),
        ("deadline", "applyGlobalDns('dhcp', ''); reply(0, ''); abort('network.timeout'); reply(-1, '');",
         "network.timeout"),
        ("output limit", ("applyGlobalDns('dhcp', ''); reply(0, '');"
                          " abort('network.output_limit'); reply(-1, '');"), "network.output_limit"),
    ]

    def test_a_refresh_that_runs_out_keeps_the_warning_of_a_failed_action(self):
        for name, action, key in self.FAILED_GLOBAL_DNS:
            for limit in ("network.timeout", "network.output_limit"):
                with self.subTest(action=name, limit=limit):
                    self.assertEqual(self.scenario(self.WIFI_PROFILE + action + f"""
                        const step = task;
                        abort('{limit}'); reply(-1, '');
                        result = {{step, errorKey, busy}};
                    """), {"step": "status", "errorKey": key, "busy": False})

    def test_the_warning_of_a_failed_action_outlives_the_refresh_that_follows_it(self):
        # The refresh completes; the SSID read runs out on the way and IPv4 is read afterwards.
        refresh = (r"reply(0, 'connected\n'); reply(0, 'enabled\n'); reply(0, '');"
                   r" reply(0, 'cafe:' + uuid + ':802-11-wireless\n');"
                   " abort('network.timeout'); reply(-1, ''); reply(0, '');")
        for name, action, key in self.FAILED_GLOBAL_DNS:
            for failure, replies in self.FAILED_READS.items():
                with self.subTest(action=name, failure=failure):
                    self.assertEqual(self.scenario(self.WIFI_PROFILE + action + refresh + """
                        const idle = !busy;
                        readIpv4(uuid);
                        const reading = task;
                    """ + replies + """
                        result = {idle, reading, errorKey, busy};
                    """), {"idle": True, "reading": "ipv4Read", "errorKey": key, "busy": False})

    def test_a_hotspot_cleanup_that_runs_out_keeps_why_the_hotspot_failed(self):
        add = (r"""startHotspot('cafe', 'password123');"""
               r""" reply(0, "Connection 'swayshell-hotspot' (" + uuid + ") successfully added.\n");""")
        for failure, key in [("reply(4, '');", "network.action_failed"),
                             ("abort('network.timeout'); reply(-1, '');", "network.timeout"),
                             ("abort('network.output_limit'); reply(-1, '');", "network.output_limit")]:
            for limit in ("network.timeout", "network.output_limit"):
                with self.subTest(failure=failure, limit=limit):
                    self.assertEqual(self.scenario(self.WIFI_PROFILE + add + failure + f"""
                        const step = task;
                        abort('{limit}'); reply(-1, '');
                        const after = errorKey, idle = !busy;
                        readIpv4(uuid); reply(1, ''); reply(1, '');
                        result = {{step, after, idle, errorKey, busy}};
                    """), {"step": "hotspotCleanup", "after": key, "idle": True, "errorKey": key,
                           "busy": False})

    def test_absence_replaces_an_action_warning_that_a_failed_read_had_kept(self):
        for code in (8, 127):
            for name, action, key in self.FAILED_GLOBAL_DNS:
                with self.subTest(code=code, action=name):
                    self.assertEqual(self.scenario(self.WIFI_PROFILE + action + f"""
                        abort('network.timeout'); reply(-1, '');
                        const before = errorKey;
                        readIpv4(uuid); reply({code}, '');
                        result = {{before, errorKey, available}};
                    """), {"before": key, "errorKey": "network.nmcli_unavailable", "available": False})

    def test_a_new_refresh_or_action_ends_the_protection_of_an_action_warning(self):
        for name, restart in [("refresh", "refresh(false);"),
                              ("action", "setWifi(true); reply(0, '');")]:
            for limit in ("network.timeout", "network.output_limit"):
                with self.subTest(name, limit=limit):
                    self.assertEqual(self.scenario(self.WIFI_PROFILE + f"""
                        setWifi(false); reply(1, '');
                        {restart}
                        const cleared = errorKey;
                        abort('{limit}'); reply(-1, '');
                        result = {{cleared, errorKey}};
                    """), {"cleared": "", "errorKey": limit})

    def test_busy_process_rejects_parallel_actions(self):
        self.assertEqual(self.scenario("""
            available = true;
            refresh(true);
            const initial = process.command.slice();
            setWifi(false); connectProfile('--ask'); refresh(false);
            result = {same: JSON.stringify(initial) === JSON.stringify(process.command), task, manualScan};
        """), {"same": True, "task": "status", "manualScan": True})

    def test_reenable_waits_for_aborted_process_and_refreshes_without_stale_failure(self):
        self.assertEqual(self.scenario("""
            available = true; wifiEnabled = true; statusKey = 'common.connected';
            refresh(false); setEnabled(false); setEnabled(true);
            const waiting = {busy, signals: signals.slice()};
            available = true;
            reply(-1, 'stale');
            const restarted = {task, available, errorKey, failed, output};
            reply(0, 'connected\\n');
            result = {waiting, restarted, task, statusKey};
        """), {"waiting": {"busy": True, "signals": [9]},
               "restarted": {"task": "status", "available": True, "errorKey": "", "failed": False, "output": ""},
               "task": "radio", "statusKey": "common.connected"})

    def test_disable_and_unavailable_clear_radio_status_and_snapshots(self):
        for end, status_key in [("setEnabled(false);", "network.disabled"),
                                ("refresh(false); reply(8, '');", "network.unavailable")]:
            with self.subTest(end=end):
                result = self.scenario("""
                    available = true; wifiEnabled = true; statusKey = 'common.connected';
                    devices = [{type: 'wifi'}]; networks = [{ssid: 'old'}]; profiles = [{name: 'old'}];
                """ + end + """
                    result = {available, wifiEnabled, statusKey, devices, networks, profiles};
                """)
                self.assertFalse(result["available"])
                self.assertFalse(result["wifiEnabled"])
                self.assertEqual(result["statusKey"], status_key)
                for name in ("devices", "networks", "profiles"):
                    self.assertEqual(result[name], [])

    def test_identical_refresh_preserves_snapshot_identity_and_changes_replace_it(self):
        self.assertEqual(self.scenario("""
            function cycle(signal) {
                refresh(false); reply(0, 'connected\\n'); reply(0, 'enabled\\n');
                reply(0, 'wlan0:wifi:connected:cafe\\n');
                reply(0, 'cafe:aabbccdd-1111-2222-3333-444444444444:802-11-wireless\\n');
                reply(0, 'connection.uuid:aabbccdd-1111-2222-3333-444444444444\\n802-11-wireless.ssid:cafe\\n');
                reply(0, '');
                reply(0, 'yes:cafe:' + signal + ':WPA2\\n');
                reply(0, 'GENERAL.DEVICE:wlan0\\nIP4.ADDRESS[1]:192.0.2.10/24\\n');
            }
            cycle(80);
            const old = [devices, profiles, networks, connectionDetails];
            cycle(80);
            const same = old.map((value, i) => value === [devices, profiles, networks, connectionDetails][i]);
            cycle(90);
            result = {same, changed: networks !== old[2], stable: devices === old[0] && profiles === old[1],
                signal: networks[0].signal};
        """), {"same": [True, True, True, True], "changed": True, "stable": True, "signal": 90})

    def test_timeout_discards_partial_output_and_can_retry(self):
        self.assertEqual(self.scenario("""
            refresh(false); collect('connected', true); abort('network.timeout');
            reply(-1, '');
            const timedOut = !available && !busy && output === '' && errorKey === 'network.timeout';
            refresh(false);
            result = {timedOut, signals, task, cleared: errorKey === ''};
        """), {"timedOut": True, "signals": [9], "task": "status", "cleared": True})

    def test_stdout_and_stderr_share_budget_and_are_discarded_on_overflow(self):
        self.assertEqual(self.scenario("""
            refresh(false); collect('abcd', true); remaining = 4;
            collect('xx', false); collect('do not retain', true); reply(-1, '');
            result = {failed, signals, output, available, busy};
        """), {"failed": True, "signals": [9], "output": "", "available": False, "busy": False})

    def test_start_failure_without_exited_is_completed_by_deadline(self):
        self.assertEqual(self.scenario("""
            refresh(false); process.running = false; process.processId = null;
            abort('network.timeout');
            result = {available, busy, signals, deadline: deadline.running};
        """), {"available": False, "busy": False, "signals": [], "deadline": False})

    def test_ipv4_refresh_keeps_a_saved_profile_until_its_new_read_succeeds(self):
        self.assertEqual(self.scenario(r"""
            available = true;
            const uuid = 'aabbccdd-1111-2222-3333-444444444444';
            const saved = `cafe:${uuid}:802-11-wireless\n`;
            profiles = [{name: 'cafe', uuid}];
            readIpv4(uuid);
            reply(0, 'ipv4.method:manual\nipv4.dns:8.8.8.8,8.8.4.4\nipv4.ignore-auto-dns:yes\n');
            function poll() {
                refresh(false);
                const during = ipv4Profiles[uuid]?.method;
                reply(0, 'disconnected\n');
                reply(0, 'disabled\n');
                reply(0, '');
                reply(0, saved);
                reply(0, '');
                reply(0, '');
                readIpv4(uuid);
                return [during, task, ipv4Profiles[uuid]?.dnsMode];
            }
            const first = poll();
            reply(10, '');
            const retrying = {busy, task, errorKey, method: ipv4Profiles[uuid]?.method};
            reply(10, '');
            const afterRetryFailure = {busy, method: ipv4Profiles[uuid]?.method, errorKey};
            readIpv4(uuid);
            const retriedAgain = busy;
            const second = poll();
            reply(0, 'ipv4.method:auto\nipv4.ignore-auto-dns:no\n');
            result = {first, retrying, afterRetryFailure, retriedAgain, second, errorKey, current: ipv4Profiles[uuid]};
        """), {
            "first": ["manual", "ipv4Read", "public_8"],
            "retrying": {"busy": True, "task": "ipv4Read", "errorKey": "", "method": "manual"},
            "afterRetryFailure": {"busy": False, "method": "manual", "errorKey": "network.ipv4_read_failed"},
            "retriedAgain": False,
            "second": ["manual", "ipv4Read", "public_8"],
            "errorKey": "",
            "current": {"method": "auto", "address": "", "gateway": "", "dns": "", "dnsMode": "dhcp"},
        })

        self.assertEqual(self.scenario(r"""
            available = true;
            const uuid = 'aabbccdd-1111-2222-3333-444444444444';
            profiles = [{name: 'cafe', uuid}];
            readIpv4(uuid);
            reply(0, 'ipv4.method:manual\nipv4.dns:8.8.8.8,8.8.4.4\nipv4.ignore-auto-dns:yes\n');
            ipv4Reads = {};
            readIpv4(uuid);
            reply(10, '');
            const retrying = {busy, task, errorKey, method: ipv4Profiles[uuid]?.method};
            reply(0, 'ipv4.method:auto\nipv4.ignore-auto-dns:no\n');
            result = {retrying, busy, errorKey, needs: needsIpv4(uuid), current: ipv4Profiles[uuid]};
        """), {
            "retrying": {"busy": True, "task": "ipv4Read", "errorKey": "", "method": "manual"},
            "busy": False,
            "errorKey": "",
            "needs": False,
            "current": {"method": "auto", "address": "", "gateway": "", "dns": "", "dnsMode": "dhcp"},
        })

    def test_ipv4_read_marks_network_unavailable_when_nmcli_is_missing_or_stopped(self):
        for code in (8, 127):
            with self.subTest(code=code):
                self.assertEqual(self.scenario(f"""
                    available = true;
                    const uuid = 'aabbccdd-1111-2222-3333-444444444444';
                    profiles = [{{name: 'cafe', uuid}}];
                    readIpv4(uuid);
                    reply({code}, '');
                    result = {{available, busy, statusKey, profiles, ipv4Profiles, readingIpv4}};
                """), {"available": False, "busy": False, "statusKey": "network.unavailable",
                       "profiles": [], "ipv4Profiles": {}, "readingIpv4": ""})

    def test_ipv4_apply_reapplies_the_same_active_link_and_stops_on_failure(self):
        uuid = "aabbccdd-1111-2222-3333-444444444444"
        cfg = ("{addressEdited: true, method: 'manual', address: '192.168.1.20/24', gateway: '192.168.1.1', "
               "dnsEdited: true, dnsMode: 'public_1', dns: ''}")
        setup = f"available = true; profiles = [{{name: 'cafe', uuid: '{uuid}'}}];"
        active = f"{uuid}:wlan0:/org/freedesktop/NetworkManager/ActiveConnection/3"
        ok = self.scenario(setup + f"""
            readIpv4('{uuid}');
            reply(0, 'ipv4.method:auto\\n');
            applyIpv4('{uuid}', {cfg});
            const first = process.command.slice(8);
            reply(0, '{active}\\n');
            const second = process.command.slice(8);
            reply(0, '');
            const third = process.command.slice(8);
            reply(0, '{active}\\n');
            const fourth = process.command.slice(8);
            reply(0, '');
            result = {{first, second, third, fourth, task, cachedMethod: ipv4Profiles['{uuid}']?.method,
                cachedProfile: ipv4Profiles['{uuid}'], needsRead: needsIpv4('{uuid}')}};
        """)
        self.assertEqual(ok["first"], ["--fields", "UUID,DEVICE,ACTIVE-PATH", "connection", "show", "--active"])
        self.assertEqual(ok["second"], ["connection", "modify", "uuid", uuid,
            "ipv4.method", "manual", "ipv4.addresses", "192.168.1.20/24", "ipv4.gateway", "192.168.1.1",
            "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"])
        self.assertEqual(ok["third"], ok["first"])
        self.assertEqual(ok["fourth"], ["device", "reapply", "wlan0"])
        self.assertEqual(ok["task"], "status")
        self.assertEqual(ok["cachedMethod"], "manual")
        self.assertEqual(ok["cachedProfile"], {
            "method": "manual",
            "address": "192.168.1.20/24",
            "gateway": "192.168.1.1",
            "dns": "1.1.1.1, 1.0.0.1",
            "dnsMode": "public_1",
        })
        self.assertTrue(ok["needsRead"])

        for current in (active, active.replace("/3", "/8"), ""):
            with self.subTest(active_path=current):
                fallback = self.scenario(setup + f"""
                    applyIpv4('{uuid}', {cfg});
                    reply(0, '{active}\\n');
                    reply(0, '');
                    reply(0, '{active}\\n');
                    reply(1, '');
                    const check = process.command.slice(8);
                    reply(0, '{current}\\n');
                    result = {{check, cmd: process.command.slice(8), task, errorKey}};
                """)
                self.assertEqual(fallback["check"], ok["first"])
                if current == active:
                    self.assertEqual(fallback["cmd"], ["connection", "up", "uuid", uuid, "ifname", "wlan0"])
                    self.assertEqual(fallback["task"], "ipv4Up")
                    self.assertEqual(fallback["errorKey"], "")
                else:
                    self.assertEqual(fallback["task"], "status")
                    self.assertEqual(fallback["errorKey"], "network.ipv4_reapply_failed")

        # Nothing saved yet: while reading the active link, or while saving.
        for before in ("", f"reply(0, '{uuid}\\n');"):
            for code, error_key, available in [(8, "network.nmcli_unavailable", False),
                                               (127, "network.nmcli_unavailable", False),
                                               (1, "network.ipv4_save_failed", True)]:
                with self.subTest(before=before, code=code):
                    failed = self.scenario(setup + f"""
                        applyIpv4('{uuid}', {cfg});
                        {before}
                        reply({code}, '');
                        result = {{task, errorKey, busy, available}};
                    """)
                    self.assertEqual(failed, {"task": "", "errorKey": error_key, "busy": False,
                                              "available": available})

        for failure, expected in [
            ("reply(8, '');", {"errorKey": "network.ipv4_reapply_failed", "busy": False, "task": "", "available": False}),
            (f"reply(1, ''); reply(0, '{active}\\n'); reply(1, '');",
             {"errorKey": "network.ipv4_reapply_failed", "busy": True, "task": "status", "available": True}),
        ]:
            with self.subTest(failure=failure):
                failed_after_save = self.scenario(setup + f"""
                    applyIpv4('{uuid}', {cfg});
                    reply(0, '{active}\\n');
                    reply(0, '');
                    reply(0, '{active}\\n');
                    {failure}
                    result = {{errorKey, busy, task, available}};
                """)
                self.assertEqual(failed_after_save, expected)

        for bad_uuid, bad_cfg in [("unknown", cfg), (uuid, "{addressEdited: true, method: 'manual', address: '10.0.0.1', gateway: 'x'}")]:
            with self.subTest(bad_uuid=bad_uuid, bad_cfg=bad_cfg):
                refused = self.scenario(setup + f"""
                    applyIpv4('{bad_uuid}', {bad_cfg});
                    result = {{busy, command: process.command.slice()}};
                """)
                self.assertEqual(refused, {"busy": False, "command": []})

    JOIN_UUID = "aabbccdd-1111-2222-3333-444444444444"
    JOIN_NAME = "swayshell-join-0123456789abcdef"
    JOIN_SETUP = (f"available = true; wifiEnabled = true; const uuid = '{JOIN_UUID}';"
                  f" Model.joinName = () => '{JOIN_NAME}';"
                  f" const added = \"Connection '{JOIN_NAME}' (\" + uuid + \") successfully added.\\n\";")
    JOIN_FINISH: ClassVar[list[str]] = ["connection", "modify", "uuid", JOIN_UUID, "connection.id", "Cafe",
                                        "connection.autoconnect", "yes"]
    JOIN_DELETE_BY_NAME: ClassVar[list[str]] = ["connection", "delete", "id", JOIN_NAME]

    def test_join_adds_activates_and_only_then_enables_autoconnect(self):
        for security, password, kind in [("", "", "open"), ("WPA2", "sample input", "wpa-psk"),
                                         ("WPA3", "sample input", "sae")]:
            with self.subTest(kind=kind):
                result = self.scenario(self.JOIN_SETUP + f"""
                    const steps = [];
                    const snap = () => steps.push({{args: process.command.slice(8), wait: process.command[7],
                        input: process.input, stdin: process.stdinEnabled, deadline: deadline.interval}});
                    const started = joinNetwork('Cafe', '{security}', '{password}');
                    snap();
                    reply(0, added); snap();
                    const kept = joining.password;
                    reply(0, ''); snap();
                    reply(0, '');
                    result = {{started, steps, kept, joining, joinEvents, task, errorKey}};
                """)
                add, up, autoconnect = result.pop("steps")
                secured = kind != "open"
                self.assertEqual(result, {"started": True, "kept": "", "joining": None,
                                          "joinEvents": [["Cafe", True, ""]], "task": "status", "errorKey": ""})
                self.assertEqual(add["args"][:6], ["connection", "add", "save", "no", "type", "wifi"])
                self.assertEqual((add["input"], add["stdin"]), ("", False))
                self.assertEqual(up, {
                    "args": ["connection", "up", "uuid", self.JOIN_UUID]
                            + (["passwd-file", "/dev/stdin"] if secured else []),
                    "wait": "30", "stdin": secured, "deadline": 35000,
                    "input": "802-11-wireless-security.psk:sample\\040input\n" if secured else ""})
                self.assertEqual(autoconnect, {
                    "args": self.JOIN_FINISH,
                    "wait": "10", "input": "", "stdin": False, "deadline": 15000})
                self.assertEqual(add["args"][8:10], ["con-name", self.JOIN_NAME])
                self.assertNotIn("sample", json.dumps([add["args"], up["args"], autoconnect["args"]]))

    def test_failed_join_deletes_the_new_profile_and_reports_why(self):
        delete = ["connection", "delete", "uuid", self.JOIN_UUID]
        cases = [
            ("wrong WPA2 password", "WPA2", "reply(4, '');", "network.join_wrong_password"),
            ("wrong WPA3 password", "WPA3", "reply(4, '');", "network.join_wrong_password"),
            ("open network refused", "", "reply(4, '');", "network.join_failed"),
            ("nmcli timeout", "WPA2", "reply(3, '');", "network.join_timeout"),
            ("deadline", "WPA2", "abort('network.timeout'); reply(-1, '');", "network.join_timeout"),
            ("output limit", "WPA2", "abort('network.output_limit'); reply(-1, '');", "network.output_limit"),
            ("other failure", "WPA2", "reply(10, '');", "network.join_failed"),
            ("NetworkManager gone", "WPA2", "reply(8, '');", "network.nmcli_unavailable"),
            ("nmcli gone", "WPA2", "reply(127, '');", "network.nmcli_unavailable"),
        ]
        for name, security, failure, key in cases:
            with self.subTest(name):
                password = "sample input" if security else ""
                result = self.scenario(self.JOIN_SETUP + f"""
                    joinNetwork('Cafe', '{security}', '{password}');
                    reply(0, added);
                    {failure}
                    const cleanup = process.command.slice(8);
                    const input = process.input;
                    reply(0, '');
                    result = {{cleanup, input, joining, joinEvents, errorKey, detached}};
                """)
                self.assertEqual(result, {"cleanup": delete, "input": "", "joining": None,
                                          "joinEvents": [["Cafe", False, key]], "errorKey": key, "detached": []})

    def test_join_reports_failures_of_the_other_steps(self):
        for name, replies, ok, key, last in [
                ("add fails", "reply(1, ''); reply(10, '');", False, "network.join_save_failed", "delete"),
                ("add without uuid", "reply(0, 'done'); reply(0, '');", False, "network.join_save_failed", "delete"),
                ("add times out", "abort('network.timeout'); reply(-1, ''); reply(0, '');", False,
                 "network.join_save_timeout", "delete"),
                ("NetworkManager gone while adding", "reply(8, '');", False, "network.nmcli_unavailable", "add"),
                ("nmcli gone while adding", "reply(127, '');", False, "network.nmcli_unavailable", "add"),
                ("output limit while adding", "abort('network.output_limit'); reply(-1, ''); reply(0, '');", False,
                 "network.output_limit", "delete"),
                ("NetworkManager gone for good", "reply(0, added); reply(8, ''); reply(8, '');", False,
                 "network.nmcli_unavailable", "delete"),
                ("nmcli gone for good", "reply(0, added); reply(127, ''); reply(127, '');", False,
                 "network.nmcli_unavailable", "delete"),
                # The later read fails too and keeps the reason.
                ("read after NetworkManager left", "reply(8, ''); reply(8, '');", False,
                 "network.nmcli_unavailable", "add"),
                ("cleanup fails", "reply(0, added); reply(4, ''); reply(1, '');", False,
                 "network.join_cleanup_failed", "delete"),
                ("autoconnect fails", "reply(0, added); reply(0, ''); reply(1, '');", True,
                 "network.join_autoconnect_failed", "modify"),
                ("autoconnect times out", "reply(0, added); reply(0, ''); abort('network.timeout'); reply(-1, '');",
                 True, "network.join_autoconnect_failed", "modify"),
                ("NetworkManager gone while saving", "reply(0, added); reply(0, ''); reply(8, '');", True,
                 "network.nmcli_unavailable", "modify"),
                ("nmcli gone while saving", "reply(0, added); reply(0, ''); reply(127, '');", True,
                 "network.nmcli_unavailable", "modify"),
                ("output limit while saving",
                 "reply(0, added); reply(0, ''); abort('network.output_limit'); reply(-1, '');", True,
                 "network.output_limit", "modify")]:
            with self.subTest(name):
                result = self.scenario(self.JOIN_SETUP + f"""
                    const actions = [];
                    let command = null;
                    const note = () => {{
                        if (process.command !== command && task.startsWith('join'))
                            actions.push(process.command[9]);
                        command = process.command;
                    }};
                    const answer = reply;
                    reply = (code, output) => {{ answer(code, output); note(); }};
                    joinNetwork('Cafe', 'WPA2', 'sample input');
                    note();
                    {replies}
                    result = {{last: actions[actions.length - 1], joining, joinEvents, errorKey}};
                """)
                self.assertEqual(result, {"last": last, "joining": None,
                                          "joinEvents": [["Cafe", ok, key]], "errorKey": key})

    # Joins that end with something to say, and what they say.
    JOIN_WARNINGS: ClassVar[dict[str, str]] = {
        "network.join_wrong_password": "reply(0, added); reply(4, ''); reply(0, '');",
        "network.join_cleanup_failed": "reply(0, added); reply(4, ''); reply(1, '');",
        "network.join_autoconnect_failed": "reply(0, added); reply(0, ''); reply(1, '');",
        # This one is also a key that a later read is otherwise allowed to replace.
        "network.output_limit": "abort('network.output_limit'); reply(-1, ''); reply(0, '');",
    }
    # How a later nmcli run can end badly.
    BAD_ENDS = ("reply(8, '');", "reply(127, '');", "reply(1, '');",
                "abort('network.timeout'); reply(-1, '');", "abort('network.output_limit'); reply(-1, '');")

    def join_then(self, key, script):
        return self.scenario(self.JOIN_SETUP + f"""
            joinNetwork('Cafe', 'WPA2', 'sample input');
            {self.JOIN_WARNINGS[key]}
            {script}
            result = {{errorKey, joinFailureKey, available,
                      leftover: errorKey === 'network.join_cleanup_failed' ? joinLeftover : ''}};
        """)

    def test_the_refresh_after_a_join_keeps_what_the_join_had_to_say(self):
        for key in self.JOIN_WARNINGS:
            leftover = self.JOIN_NAME if key == "network.join_cleanup_failed" else ""
            for end in self.BAD_ENDS:
                # The first read of the refresh, and one after the status was read.
                for before in ("", "reply(0, 'connected\\n');"):
                    with self.subTest(key=key, end=end, before=before):
                        absent = end.startswith(("reply(8", "reply(127"))
                        self.assertEqual(self.join_then(key, before + end), {
                            "errorKey": key, "joinFailureKey": key,
                            "available": not absent, "leftover": leftover})

    # The rest of the refresh that follows a join, with one saved profile.
    AFTER_JOIN_REFRESH = (
        "for (const data of ['connected\\n', 'enabled\\n', '', `Office:${uuid}:802-11-wireless\\n`,"
        " '', '']) reply(0, data);")

    def test_an_ipv4_read_keeps_what_the_join_had_to_say(self):
        for key in self.JOIN_WARNINGS:
            for failure in ("reply(8, '');", "reply(127, '');", "reply(1, ''); reply(1, '');",
                            "abort('network.timeout'); reply(-1, '');"):
                with self.subTest(key=key, failure=failure):
                    result = self.join_then(key, self.AFTER_JOIN_REFRESH + "readIpv4(uuid);" + failure)
                    self.assertEqual((result["errorKey"], result["joinFailureKey"]), (key, key))

    def test_a_join_cleanup_that_runs_out_but_finds_nothing_keeps_the_reason(self):
        for reason in ("network.timeout", "network.output_limit"):
            with self.subTest(reason):
                self.assertEqual(self.scenario(self.JOIN_SETUP + f"""
                    joinNetwork('Cafe', 'WPA2', 'sample input');
                    reply(0, added); reply(4, '');
                    abort('{reason}'); reply(10, '');
                    result = {{errorKey, joinFailureKey, joinEvents}};
                """), {"errorKey": "network.join_wrong_password",
                       "joinFailureKey": "network.join_wrong_password",
                       "joinEvents": [["Cafe", False, "network.join_wrong_password"]]})

    def test_the_next_refresh_and_an_action_forget_what_the_join_had_to_say(self):
        for next_step in ("refresh(false);", "setWifi(false);"):
            with self.subTest(next_step):
                result = self.join_then("network.join_wrong_password",
                                        "reply(0, 'connected\\n'); reply(1, '');" + next_step + "reply(8, '');")
                self.assertEqual((result["errorKey"], result["joinFailureKey"]), ("network.nmcli_unavailable", ""))

    def test_client_profiles_skip_an_inactive_join_leftover(self):
        result = self.scenario(f"""
            profiles = [{{name: 'Cafe', uuid: 'saved'}}, {{name: '{self.JOIN_NAME}', uuid: 'leftover'}},
                        {{name: '{self.JOIN_NAME}', uuid: 'connected'}}];
            activeWifiProfiles = [{{name: '{self.JOIN_NAME}', uuid: 'connected'}}];
            result = clientProfiles().map(profile => profile.uuid);
        """)
        self.assertEqual(result, ["saved", "connected"])

    def test_join_refuses_what_it_cannot_do_without_running_anything(self):
        for name, setup, args in [
                ("unavailable", "available = false;", "'Cafe', 'WPA2', 'sample input'"),
                ("Wi-Fi off", "wifiEnabled = false;", "'Cafe', 'WPA2', 'sample input'"),
                ("busy", "task = 'action';", "'Cafe', 'WPA2', 'sample input'"),
                ("saved profile", "wifiProfiles = [{name: 'Cafe', ssid: 'Cafe', uuid}];",
                 "'Cafe', 'WPA2', 'sample input'"),
                ("saved under another name", "wifiProfiles = [{name: 'Office', ssid: 'Cafe', uuid}];",
                 "'Cafe', 'WPA2', 'sample input'"),
                ("short password", "", "'Cafe', 'WPA2', 'short'"),
                ("enterprise", "", "'Cafe', 'WPA2 802.1X', 'sample input'"),
                ("option name", "", "'--ask', 'WPA2', 'sample input'")]:
            with self.subTest(name):
                self.assertEqual(self.scenario(self.JOIN_SETUP + f"""
                    {setup}
                    const started = joinNetwork({args});
                    result = {{started, joining, commands: process.command.length, joinEvents}};
                """), {"started": False, "joining": None, "commands": 0, "joinEvents": []})

    def test_disabling_the_module_mid_join_leaves_no_unconnected_profile(self):
        delete = [["/usr/bin/nmcli", "connection", "delete", "uuid", self.JOIN_UUID]]
        by_name = [["/usr/bin/nmcli", *self.JOIN_DELETE_BY_NAME]]
        finish = [["/usr/bin/nmcli", *self.JOIN_FINISH]]
        for name, before, after, killed, detached in [
                ("adding", "", "reply(0, added);", 0, by_name),
                ("add failed", "", "reply(1, '');", 0, by_name),
                ("add timed out", "", "abort('network.timeout'); reply(-1, '');", 0, by_name),
                ("activating", "reply(0, added);", "reply(-1, '');", 1, delete),
                ("already connected", "reply(0, added);", "reply(0, '');", 1, finish),
                ("enabling autoconnect", "reply(0, added); reply(0, '');", "reply(0, '');", 0, []),
                ("cleaning up", "reply(0, added); reply(4, '');", "reply(0, '');", 0, []),
                ("cleanup failed", "reply(0, added); reply(4, '');", "reply(1, '');", 0, by_name)]:
            with self.subTest(name):
                self.assertEqual(self.scenario(self.JOIN_SETUP + f"""
                    joinNetwork('Cafe', 'WPA2', 'sample input');
                    {before}
                    setEnabled(false);
                    const killed = signals.length;
                    {after}
                    result = {{killed, detached, joining, task, joinEvents}};
                """), {"killed": killed, "detached": detached, "joining": None, "task": "", "joinEvents": []})

    def test_destroying_the_service_mid_join_leaves_no_unconnected_profile(self):
        by_name = [["/usr/bin/nmcli", *self.JOIN_DELETE_BY_NAME]]
        finish = [["/usr/bin/nmcli", *self.JOIN_FINISH]]
        for name, before, detached in [
                # No UUID exists yet: the name chosen beforehand is the only handle on the profile.
                ("adding", "", by_name),
                ("activating", "reply(0, added);", by_name),
                ("enabling autoconnect", "reply(0, added); reply(0, '');", finish),
                ("cleaning up", "reply(0, added); reply(4, '');", by_name),
                ("finished", "reply(0, added); reply(0, ''); reply(0, '');", [])]:
            with self.subTest(name):
                self.assertEqual(self.scenario(self.JOIN_SETUP + f"""
                    joinNetwork('Cafe', 'WPA2', 'sample input');
                    {before}
                    abandonJoin();
                    result = detached;
                """), detached)
        source = (ROOT / "shell/core/NetworkService.qml").read_text()
        self.assertIn("Component.onDestruction: abandonJoin()", source)

    def test_a_profile_named_like_the_network_but_for_another_ssid_does_not_block_joining(self):
        self.assertTrue(self.scenario(self.JOIN_SETUP + """
            wifiProfiles = [{name: 'Cafe', ssid: 'Elsewhere', uuid}];
            result = joinNetwork('Cafe', 'WPA2', 'sample input');
        """))

    def test_refresh_reads_the_ssid_of_each_saved_profile(self):
        result = self.scenario(f"""
            const uuid = '{self.JOIN_UUID}';
            const lost = [];
            const reach = () => {{
                refresh(false); reply(0, 'connected\\n'); reply(0, 'enabled\\n'); reply(0, '');
                reply(0, `Office:${{uuid}}:802-11-wireless\\n`);
            }};
            reach();
            reply(0, `connection.uuid:${{uuid}}\\n802-11-wireless.ssid:Cafe\\n`);
            const read = profileSsids[uuid];
            reply(0, '');
            // A profile that vanishes between both queries does not abort the refresh.
            reach(); reply(10, '');
            result = {{read, kept: profileSsids[uuid], next: task, errorKey, available}};
        """)
        self.assertEqual(result, {"read": "Cafe", "kept": "Cafe", "next": "active", "errorKey": "",
                                  "available": True})
        source = (ROOT / "shell/core/NetworkService.qml").read_text()
        self.assertIn("Object.assign({ssid: profileSsids[profile.uuid] || profile.name}, profile)", source)

    def test_refresh_forgets_temporary_profiles_left_by_an_interrupted_join(self):
        other = "11111111-1111-2222-3333-444444444444"
        for active, swept in [("", True),
                              (f"swayshell-join-0000000100000000:{other}:802-11-wireless:activating:/x\\n", False)]:
            with self.subTest(swept=swept):
                result = self.scenario(f"""
                    refresh(false); reply(0, 'connected\\n'); reply(0, 'enabled\\n'); reply(0, '');
                    reply(0, 'swayshell-join-0000000100000000:{other}:802-11-wireless\\n');
                    reply(0, '');
                    reply(0, '{active}');
                    result = {{detached, left: profiles.length}};
                """)
                delete = [["/usr/bin/nmcli", "connection", "delete", "uuid", other]]
                self.assertEqual(result, {"detached": delete if swept else [], "left": 0 if swept else 1})

    def test_every_saved_profile_is_read_compared_and_swept(self):
        result = self.scenario("""
            const id = i => String(i).padStart(8, '0') + '-1111-2222-3333-444444444444';
            const list = [];
            for (let i = 0; i < 400; i++)
                list.push(`saved ${i}:${id(i)}:802-11-wireless`);
            list.push(`swayshell-join-0000000100000000:${id(400)}:802-11-wireless`);
            refresh(false); reply(0, 'connected\\n'); reply(0, 'enabled\\n'); reply(0, '');
            reply(0, list.join('\\n') + '\\n');
            const asked = process.command.filter(arg => arg === 'uuid').length;
            // The SSIDs of a long list are a long answer: it is not cut off.
            const answer = list.map((line, i) =>
                `connection.uuid:${id(i)}\\n802-11-wireless.ssid:${'s'.repeat(32)}\\n`).join('');
            collect(answer, true);
            const cut = failed;
            reply(0, answer);
            reply(0, '');
            result = {asked, cut, errorKey, left: profiles.length,
                      deleted: detached.map(command => command.slice(-2))};
        """)
        self.assertEqual(result, {"asked": 401, "cut": False, "errorKey": "", "left": 400,
                                  "deleted": [["uuid", "00000400-1111-2222-3333-444444444444"]]})

    def test_dns_keeps_its_bound_without_losing_the_connected_profiles(self):
        result = self.scenario("""
            const list = kind => Array.from({length: 70}, (_, i) => ({name: kind + i, uuid: kind + i}));
            profiles = list('wifi');
            wiredProfiles = list('wired');
            activeWifiProfiles = [{name: 'wifi69', uuid: 'wifi69'}];
            wiredUuid = 'wired68';
            const found = clientProfiles().map(profile => profile.uuid);
            result = {length: found.length, wifi: found.includes('wifi69'), wired: found.includes('wired68')};
        """)
        self.assertEqual(result, {"length": 128, "wifi": True, "wired": True})

    def test_a_cleanup_failure_names_the_profile_left_behind(self):
        self.assertEqual(self.scenario(self.JOIN_SETUP + """
            joinNetwork('Cafe', 'WPA2', 'sample input');
            reply(0, added); reply(4, ''); reply(1, '');
            result = joinLeftover;
        """), self.JOIN_NAME)
        source = (ROOT / "shell/core/NetworkService.qml").read_text()
        self.assertIn("I18n.t(errorKey, {name: joinLeftover})", source)
        for language in ("en", "es"):
            with self.subTest(language=language):
                texts = json.loads((ROOT / f"i18n/{language}.json").read_text())
                self.assertIn("nmcli connection delete {name}", texts["network.join_cleanup_failed"])

    def test_disabling_the_module_while_enabling_autoconnect_retries_and_then_warns(self):
        def warning(key="network.join_autoconnect_failed"):
            return ["/usr/bin/notify-send", "--", "network.title", key]

        gone = warning("network.nmcli_unavailable")
        for name, second, detached in [
                ("retry works", "reply(0, '');", []),
                ("retry fails", "reply(1, '');", [warning()]),
                ("retry times out", "abort('network.timeout'); reply(-1, '');", [warning()]),
                ("NetworkManager gone", "reply(8, '');", [gone]),
                ("nmcli gone", "reply(127, '');", [gone]),
                ("output limit", "abort('network.output_limit'); reply(-1, '');",
                 [warning("network.output_limit")])]:
            with self.subTest(name):
                result = self.scenario(self.JOIN_SETUP + f"""
                    joinNetwork('Cafe', 'WPA2', 'sample input');
                    reply(0, added); reply(0, '');
                    setEnabled(false);
                    reply(1, '');
                    const retry = {{args: process.command.slice(8), running: process.running}};
                    {second}
                    result = {{retry, detached, joining, task, joinEvents}};
                """)
                self.assertEqual(result, {"retry": {"args": self.JOIN_FINISH, "running": True},
                                          "detached": detached, "joining": None, "task": "", "joinEvents": []})

    def test_profile_activation_uses_only_a_known_valid_uuid(self):
        self.assertEqual(self.scenario("""
            available = true;
            const uuid = 'aabbccdd-1111-2222-3333-444444444444';
            connectProfile(uuid);
            const refusedUnknown = !busy;
            profiles = [{name: '$(bad)', uuid}];
            connectProfile(uuid);
            result = {refusedUnknown, args: process.command.slice(8)};
        """), {"refusedUnknown": True,
               "args": ["connection", "up", "uuid", "aabbccdd-1111-2222-3333-444444444444"]})

    def test_global_dns_apply_updates_saved_profiles_reactivates_active_and_stops_on_failure(self):
        wifi_uuid = "aabbccdd-1111-2222-3333-444444444444"
        wired_uuid = "11111111-1111-2222-3333-444444444444"
        hotspot_uuid = "bbbbbbbb-1111-2222-3333-444444444444"
        setup = (
            f"available = true; "
            f"profiles = [{{name: 'cafe', uuid: '{wifi_uuid}'}}]; "
            f"wiredProfiles = [{{name: 'eth', uuid: '{wired_uuid}'}}]; "
            f"activeHotspot = {{uuid: '{hotspot_uuid}', path: '/org/freedesktop/NetworkManager/ActiveConnection/3'}};"
        )
        ok = self.scenario(setup + f"""
            readIpv4('{wifi_uuid}');
            reply(0, 'ipv4.method:manual\\nipv4.ignore-auto-dns:no\\n');
            const rejected = applyGlobalDns('custom', 'bad');
            const started = applyGlobalDns('public_1', '');
            const commands = [process.command.slice(8)];
            reply(0, '{wifi_uuid}\\n{hotspot_uuid}\\n'); commands.push(process.command.slice(8));
            reply(0, ''); commands.push(process.command.slice(8));
            reply(0, ''); commands.push(process.command.slice(8));
            reply(0, '');
            result = {{rejected, started, commands, task, globalDnsAppliedEvents,
                cachedMode: ipv4Profiles['{wifi_uuid}']?.dnsMode}};
        """)
        self.assertEqual(ok, {
            "rejected": False,
            "started": True,
            "commands": [
                ["--fields", "UUID", "connection", "show", "--active"],
                ["connection", "modify", "uuid", wifi_uuid, "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"],
                ["connection", "modify", "uuid", wired_uuid, "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"],
                ["connection", "up", "uuid", wifi_uuid],
            ],
            "task": "status",
            "globalDnsAppliedEvents": [{"mode": "public_1", "custom": ""}],
            "cachedMode": "dhcp",
        })

        step_failed = self.scenario(setup + f"""
            applyGlobalDns('dhcp', '');
            reply(0, '{wifi_uuid}\\n');
            reply(0, '');
            reply(1, '');
            result = {{task, errorKey, busy, pendingGlobalDns, globalDnsAppliedEvents}};
        """)
        self.assertEqual(step_failed, {
            "task": "status",
            "errorKey": "network.action_failed",
            "busy": True,
            "pendingGlobalDns": None,
            "globalDnsAppliedEvents": [],
        })

        failed = self.scenario(setup + f"""
            applyGlobalDns('dhcp', '');
            reply(0, '{wifi_uuid}\\n');
            reply(8, '');
            result = {{task, errorKey, busy, pendingGlobalDns, globalDnsAppliedEvents}};
        """)
        self.assertEqual(failed, {
            "task": "",
            "errorKey": "network.nmcli_unavailable",
            "busy": False,
            "pendingGlobalDns": None,
            "globalDnsAppliedEvents": [],
        })


@unittest.skipUnless(NODE, "node requerido para ejercitar NetworkMeasurements.qml sin Quickshell")
class NetworkMeasurementsTests(unittest.TestCase):
    def scenario(self, script):
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local QML, test scenarios only
            [NODE, "-e", r"""
                const fs = require('fs');
                const vm = require('vm');
                const model = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), model);
                const source = fs.readFileSync(process.argv[2], 'utf8');
                const methods = [...source.matchAll(/^    function (\w+)\((.*?)\) \{([\s\S]*?)^    \}/gm)]
                    .map(match => 'function ' + match[1] + '(' + match[2] + ') {' + match[3] + '}').join('\n');
                const signals = [];
                const state = {
                    Model: model, monitoring: false, paused: false, initialized: true,
                    ifname: 'wlan0', address: '192.168.1.20', gateway: '192.168.1.1',
                    sample: null, liveWindow: null,
                    liveProbe: {running: false, processId: 101, command: [], link: '', output: '',
                                signal(sig) { signals.push(['live', sig]); this.running = false; }},
                    signals, out: null,
                };
                Object.defineProperty(state, 'link', {get() { return [this.ifname, this.address, this.gateway].join('/'); }});
                state.measurements = state;
                const context = vm.createContext(state);
                for (const name of ['measurable', 'liveReady', 'result']) {
                    const expr = source.match(new RegExp('^    readonly property \\w+ ' + name + ': (.*)$', 'm'))[1];
                    Object.defineProperty(state, name, {get: () => vm.runInContext(expr, context), configurable: true});
                }
                const liveTimerExpr = source.match(/^        id: liveTimer[\s\S]*?^        running: (.*)$/m)[1];
                Object.defineProperty(state, 'liveTimerRunning', {get: () => vm.runInContext(liveTimerExpr, context)});
                vm.runInContext(methods, context);
                vm.runInContext(fs.readFileSync(0, 'utf8'), context, {timeout: 1000});
                console.log(JSON.stringify(state.out));
            """, str(ROOT / "shell/core/NetworkModel.js"), str(ROOT / "shell/core/NetworkMeasurements.qml")],
            input=script, text=True, capture_output=True, check=True, timeout=5,
        )
        return json.loads(result.stdout)

    def test_no_ping_runs_when_monitoring_is_false_or_without_gateway(self):
        self.assertEqual(self.scenario("""
            monitoring = false;
            runLiveProbe();
            const closed = {liveReady, liveTimerRunning, liveRunning: liveProbe.running,
                            liveCmd: liveProbe.command};
            monitoring = true;
            gateway = '';
            runLiveProbe();
            const noGateway = {liveReady, liveTimerRunning, liveRunning: liveProbe.running};
            out = {closed, noGateway};
        """), {
            "closed": {"liveReady": False, "liveTimerRunning": False, "liveRunning": False, "liveCmd": []},
            "noGateway": {"liveReady": False, "liveTimerRunning": False, "liveRunning": False},
        })

    def test_live_probe_avoids_overlap_pauses_and_resets_window_on_stop(self):
        self.assertEqual(self.scenario("""
            monitoring = true;
            runLiveProbe();
            const firstCmd = liveProbe.command.slice();
            liveProbe.command = ['sentinel'];
            runLiveProbe();
            const noLiveOverlap = liveProbe.command[0] === 'sentinel';
            liveWindow = Model.pingWindow(null, {loss: 0, latency: 5});
            paused = true;
            stopProcess(liveProbe);
            const duringPause = {liveReady, liveTimerRunning, liveRunning: liveProbe.running, signals: signals.slice()};
            runLiveProbe();
            const noPauseOverlap = !liveProbe.running;
            paused = false;
            monitoring = false;
            resetPing();
            out = {firstCmd, noLiveOverlap, duringPause, noPauseOverlap,
                   afterStop: {liveReady, liveTimerRunning, liveWindow, result, signals}};
        """), {
            "firstCmd": ["/usr/bin/ping", "-4", "-n", "-I", "wlan0", "-c", "1", "-W", "1", "-w", "2", "192.168.1.1"],
            "noLiveOverlap": True,
            "duringPause": {
                "liveReady": True,
                "liveTimerRunning": False,
                "liveRunning": False,
                "signals": [["live", 9]],
            },
            "noPauseOverlap": True,
            "afterStop": {
                "liveReady": False,
                "liveTimerRunning": False,
                "liveWindow": None,
                "result": None,
                "signals": [["live", 9]],
            },
        })
