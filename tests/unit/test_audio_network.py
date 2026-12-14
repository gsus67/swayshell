import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT / "lib"))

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
                                 Quickshell: iconQuickshell};
                service.audio = service;
                const context = vm.createContext(service);
                // Evaluate the production binding expressions with controlled PipeWire snapshots.
                // This exercises decisions, not QML notification delivery or layout.
                function bind(file, target, scope) {
                    const source = fs.readFileSync(path.join(root, file), 'utf8');
                    for (const match of source.matchAll(/^    (?:readonly )?property \w+ (\w+): (.*(?:\n {8,}.*)*)/gm)) {
                        Object.defineProperty(target, match[1], {
                            get: () => vm.runInContext(match[2], scope), configurable: true});
                    }
                    return source;
                }
                const serviceSource = bind('core/AudioService.qml', service, context);
                const methods = [...serviceSource.matchAll(/^    function (\w+)\((.*?)\): \w+ \{([\s\S]*?)^    \}/gm)]
                    .map(match => 'function ' + match[1] + '(' + match[2].replace(/:\s*\w+/g, '') + ') {' + match[3] + '}').join('\n');
                vm.runInContext(methods, context);
                const trackerExpression = serviceSource.match(/^        objects: (.*)$/m)[1];
                Object.defineProperty(service, 'tracked', {get: () => vm.runInContext(trackerExpression, context)});
                const widget = {services: {audio: service}, I18n, text: ''};
                const widgetScope = vm.createContext(widget);
                const source = bind('modules/audio/Widget.qml', widget, widgetScope);
                for (const name of ['available', 'icon', 'text', 'showText']) {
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
            const ready = {text: widget.text, icon: widget.icon, outputs: service.outputs.length,
                           panelDetail: panel.detail};
            sink.audio.muted = true;
            const muted = widget.icon;
            pipewire.defaultAudioSink = null; pipewire.nodes.values = [];
            result = {pending, ready, muted, removed: widget.text, available: widget.available};
        """), {"pending": "", "ready": {"text": "", "icon": "audio-high", "outputs": 1, "panelDetail": "100%"},
               "muted": "audio-muted", "removed": "", "available": True})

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
            result = subprocess.run(  # noqa: S603 - resolved Quickshell, fixed local test fixture
                [QS, "-p", str(shell), "--no-color"], env=env,
                capture_output=True, text=True, timeout=12,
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
        property real streamMaxVolume: 1.5
        property var sink: hasDevices ? speaker : null
        property var source: hasDevices ? builtInMic : null
        readonly property bool sinkReady: !!(sink && sink.ready && sink.audio)
        readonly property bool sourceReady: !!(source && source.ready && source.audio)
        readonly property var outputs: hasDevices ? [speaker, headphones] : []
        readonly property var inputs: hasDevices ? [builtInMic, usbMic] : []
        readonly property var streams: hasDevices ? [playerStream, callStream] : []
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
        function nodeLabel(node) { return node.description || node.name; }
        function streamLabel(node) { return node.properties["application.name"] || node.name; }
        function streamIcon(node) { return node.properties["application.icon-name"] ? root.tinyPng : ""; }
    }

    Item {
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
            width: parent.width
            height: parent.height
            Component.onCompleted: setSource(PANEL_URL, {settings: {}, screen: null, services: root.services})
        }
    }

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
            ]), "llamadas registradas: " + calls);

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
                };
                Object.defineProperty(state, 'busy', {get() {return this.task !== '' || this.process.running}});
                state.network = state;
                state.reply = function(code, output) {
                    this.process.running = false;
                    this.output = output;
                    this.complete(code);
                }.bind(state);
                const context = vm.createContext(state);
                vm.runInContext(methods, context);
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
            ["--fields", "NAME,UUID,TYPE,STATE,ACTIVE-PATH", "connection", "show", "--active"],
            ["--fields", "ACTIVE,SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "no"],
            ["--fields", "GENERAL.DEVICE,IP4,IP6", "device", "show"],
        ], "pending": {"busy": True, "deadline": True}, "available": True, "busy": False, "signal": 80,
            "address": ["192.0.2.10/24"], "deadline": False})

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
                                ("refresh(false); reply(8, '');", "network.unavailable"),
                                ("refresh(false); reply(0, '');", "network.unavailable")]:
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

        failed = self.scenario(setup + f"""
            applyIpv4('{uuid}', {cfg});
            reply(0, '{uuid}\\n');
            reply(8, '');
            result = {{task, errorKey, busy}};
        """)
        self.assertEqual(failed, {"task": "", "errorKey": "network.ipv4_save_failed", "busy": False})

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
            "errorKey": "network.action_failed",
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
