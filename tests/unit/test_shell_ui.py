import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")


@unittest.skipUnless(QS, "quickshell requerido para probar bindings y layout QML")
class ShellUiTests(unittest.TestCase):
    def test_open_panel_tracks_service_replacement_without_reloading(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # Exercise the production host logic/Binding with a plain Loader:
            # PanelWindow needs a Wayland backend unavailable on offscreen Qt.
            host_source = (ROOT / "shell/core/PanelHost.qml").read_text()
            host_logic = host_source.split("    PanelWindow {", 1)[0]
            host_logic = host_logic.replace("import Quickshell.Wayland\n", "")
            (root / "ProbeHost.qml").write_text(host_logic + '''
    QtObject { id: backdrop; property bool visible: host.entry !== null }
    Loader { id: content; active: host.entry !== null; asynchronous: true }
}
''', encoding="utf-8")
            (root / "Probe.qml").write_text('''
import QtQuick
Item {
    required property var services
    required property var settings
    required property var screen
    implicitWidth: 100; implicitHeight: 100
}
''', encoding="utf-8")
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
ShellRoot {
    id: root
    property var services: ({audio: null})
    ProbeHost { id: host; services: root.services }
    Timer {
        interval: 100; running: true; repeat: true
        property int phase: 0
        property var original
        property var snapshots: []
        onTriggered: {
            if (phase === 0) {
                host.toggle({id: "probe", panel: Qt.resolvedUrl("Probe.qml"), settings: {}},
                    null, 0, 0, false);
                phase = 1;
                return;
            }
            if (!host.panelItem) return;
            if (phase === 1) original = host.panelItem;
            snapshots.push({current: host.panelItem.services === root.services,
                same: host.panelItem === original, audio: host.panelItem.services.audio});
            if (phase === 1) root.services = {audio: {available: true}};
            else if (phase === 2) root.services = {audio: null};
            else {
                host.close();
                console.log("RESULT " + JSON.stringify(snapshots));
                Qt.quit();
            }
            phase++;
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = subprocess.run(  # noqa: S603 - resolved quickshell, fixed local QML only
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                text=True, capture_output=True, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            self.assertEqual(json.loads(payload), [
                {"current": True, "same": True, "audio": None},
                {"current": True, "same": True, "audio": {"available": True}},
                {"current": True, "same": True, "audio": None},
            ])

    def test_other_hosts_track_service_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property var services: ({clock: {date: new Date(2026, 0, 1, 12, 30)},
        workspaces: {values: []}, network: {available: true, icon: "N", status: "online", error: ""}})
    Window {
        visible: true
        ModuleHost {
            id: clock
            entry: ({name: "clock", widget: Qt.resolvedUrl("modules/clock/Widget.qml"),
                     panel: "", settings: {}})
            screen: ({name: "TEST"})
            services: root.services
        }
        ModuleHost {
            id: workspaces
            entry: ({name: "workspaces", widget: Qt.resolvedUrl("modules/workspaces/Widget.qml"),
                     panel: "", settings: {count: 3}})
            screen: ({name: "TEST"})
            services: root.services
        }
        ModuleHost {
            id: network
            entry: ({name: "network", widget: Qt.resolvedUrl("modules/network/Widget.qml"),
                     panel: "", settings: {}})
            screen: ({name: "TEST"})
            services: root.services
        }
    }
    Timer {
        interval: 100; running: true; repeat: true
        property bool replaced: false
        property var before
        function snapshot() {
            return {clock: clock.widget.text, network: network.widget.icon,
                workspaces: workspaces.widget.workspaceButtons.length,
                wanted: [clock.wanted, workspaces.wanted, network.wanted],
                current: [clock, workspaces, network].every(host => host.widget.services === root.services)};
        }
        onTriggered: {
            if (![clock, workspaces, network].every(host => host.contractValid)) return;
            if (!replaced) {
                before = snapshot();
                root.services = {clock: {date: new Date(2026, 0, 1, 13, 45)},
                    workspaces: {values: [{number: 7, name: "web", monitor: {name: "TEST"},
                        active: false, urgent: false}]},
                    network: {available: true, icon: "W", status: "updated", error: ""}};
                replaced = true;
                return;
            }
            console.log("RESULT " + JSON.stringify([before, snapshot()]));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = subprocess.run(  # noqa: S603 - resolved quickshell, local fixed QML only
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                text=True, capture_output=True, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            before, after = json.loads(payload)
            self.assertEqual(before["clock"], "12:30")
            self.assertEqual(after["clock"], "13:45")
            self.assertEqual(before["network"], "N")
            self.assertEqual(after["network"], "W")
            self.assertEqual(before["workspaces"], 3)
            self.assertEqual(after["workspaces"], 4)
            for state in (before, after):
                self.assertTrue(state["current"])
                self.assertEqual(state["wanted"], [True, True, True])

    def test_audio_host_tracks_delayed_service_while_ancestor_is_hidden(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    Loader {
        id: audioLoader
        active: false
        source: Qt.resolvedUrl("core/AudioService.qml")
    }
    Window {
        visible: true
        Item {
            visible: false
            ModuleHost {
                id: host
                entry: ({name: "audio", widget: Qt.resolvedUrl("modules/audio/Widget.qml"),
                         panel: "Panel.qml", settings: {}})
                screen: null
                services: ({audio: audioLoader.item})
            }
        }
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int phase: 0
        property var snapshots: []
        function snapshot() {
            return {wanted: host.wanted, width: host.implicitWidth,
                available: host.widget.available, icon: host.widget.icon,
                text: host.widget.text, hasAudio: host.widget.services.audio !== null,
                current: host.widget.services === host.services};
        }
        onTriggered: {
            if (!host.contractValid) return;
            if (phase === 0) {
                snapshots.push(snapshot());
                audioLoader.active = true;
                phase = 1;
                return;
            }
            if (phase === 1 || phase === 3) {
                if (audioLoader.status !== Loader.Ready) return;
                snapshots.push(snapshot());
                if (phase === 1) {
                    audioLoader.active = false;
                    phase = 2;
                    return;
                }
            } else {
                snapshots.push(snapshot());
                audioLoader.active = true;
                phase = 3;
                return;
            }
            console.log("RESULT " + JSON.stringify(snapshots));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = subprocess.run(  # noqa: S603 - resolved quickshell, local fixed QML only
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                text=True, capture_output=True, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            actual = json.loads(payload)
            self.assertEqual(len(actual), 4)
            for state, loaded in zip(actual, (False, True, False, True), strict=True):
                self.assertTrue(state["current"], state)
                self.assertEqual(state["hasAudio"], loaded, state)
                self.assertEqual(state["wanted"], loaded, state)
                self.assertEqual(state["available"], loaded, state)
                if loaded:
                    self.assertGreater(state["width"], 0)
                    self.assertTrue(state["icon"])
                    self.assertTrue(state["text"])

    def test_unicode_fallback_and_ethernet_only_panel(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
import qs.modules.network as Network
ShellRoot {
    NetworkService { id: network }
    Window {
      visible: true
      width: 800; height: 600
      Network.Panel {
        id: panel
        width: implicitWidth
        height: implicitHeight
        settings: ({})
        screen: null
        services: ({network})
      }
    }
    function labels(item) {
        let result = [];
        if (item.visible && typeof item.label === "string") result.push(item.label);
        for (const child of item.children || []) result = result.concat(labels(child));
        return result;
    }
    Timer {
        interval: 100; running: true; repeat: true
        property bool prepared: false
        onTriggered: {
            // Even stale Wi-Fi snapshots must not leak into an Ethernet-only panel.
            if (!prepared) {
                prepared = true;
                network.devices = [{name: "eth0", type: "ethernet", state: "connected", connection: "Wired"}];
                network.networks = [{active: true, ssid: "stale-ssid", signal: 80, secured: true}];
                network.profiles = [{name: "stale-profile", uuid: "unused"}];
                return;
            }
            Theme.palette = {base: "#80112233"};
            const opaque = Theme.panelBackground.a;
            Theme.panelOpacity = 0.5;
            const half = Theme.panelBackground.a;
            Theme.iconSet = "unicode";
            const unicode = Icons.glyph("audio-high");
            const noFont = Icons.findNerdFont("missing", ["DejaVu Sans"]);
            const nerdFont = Icons.findNerdFont("missing", ["Symbols Nerd Font Mono"]);
            const chosen = Icons.findNerdFont("Custom", ["Custom", "Symbols Nerd Font Mono"]);
            console.log("RESULT " + JSON.stringify({unicode, noFont, nerdFont, chosen, opaque, half,
                labels: labels(panel), height: panel.implicitHeight, hasWifi: network.hasWifi}));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = subprocess.run(  # noqa: S603 - resolved quickshell, local fixed QML only
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                text=True, capture_output=True, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn("ReferenceError", output)
            self.assertNotIn("TypeError", output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            actual = json.loads(payload)
            self.assertEqual(actual["unicode"], "🔊")
            self.assertEqual(actual["noFont"], "")
            self.assertEqual(actual["nerdFont"], "Symbols Nerd Font Mono")
            self.assertEqual(actual["chosen"], "Custom")
            self.assertAlmostEqual(actual["opaque"], 1)
            self.assertAlmostEqual(actual["half"], 0.5, places=4)
            self.assertFalse(actual["hasWifi"])
            self.assertEqual(actual["labels"], ["NetworkManager", "eth0", "Sin Wi-Fi"])
            self.assertGreater(actual["height"], 16)
            self.assertLess(actual["height"], 180)
