import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")


class ShellSourceTests(unittest.TestCase):
    def test_scrollable_views_attach_one_themed_vertical_scrollbar(self):
        panels = {
            "about": 1, "audio": 1, "battery": 1, "bluetooth": 1, "brightness": 1,
            "cpu": 1, "gpu": 1, "memory": 1, "network": 1, "nightlight": 1,
            "power": 1, "quicksettings": 1, "settings": 2, "startmenu": 1, "temperature": 1,
        }
        sources = {f"modules/{panel}/Panel.qml": count for panel, count in panels.items()}
        sources["core/SpeedTestWindow.qml"] = 1
        views_pattern = re.compile(r"^([ ]*)(?:Flickable|ListView)\s*\{\n(.*?)^\1\}", re.M | re.S)
        for path, expected_count in sources.items():
            with self.subTest(path=path):
                source = (ROOT / "shell" / path).read_text(encoding="utf-8")
                views = views_pattern.findall(source)
                self.assertEqual(len(views), expected_count)
                for indent, view in views:
                    attachment = rf"^{indent}    (?:\w+\.)?ScrollBar\.vertical:\s*(\w+(?:\.\w+)?)\s*\{{"
                    self.assertEqual(re.findall(attachment, view, re.M), ["ThemedScrollBar"])
                    self.assertLessEqual(len(re.findall(rf"^{indent}    WheelHandler\s*\{{", view, re.M)), 1)

    def test_themed_scrollbar_is_registered(self):
        ui = ROOT / "shell/ui"
        self.assertTrue((ui / "ThemedScrollBar.qml").is_file())
        self.assertIn("ThemedScrollBar 1.0 ThemedScrollBar.qml", (ui / "qmldir").read_text().splitlines())

    def test_real_bar_window_binds_the_flat_background_and_islands(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        bar = shell[shell.index("id: bar\n"):shell.index("id: leftSection\n")]
        self.assertRegex(bar, r"outerMargin: Theme\.flatBar \? 0 : options\.margin\b")
        self.assertRegex(bar, r"surfaceFormat\.opaque: false\s+color: Theme\.clear\b")
        self.assertRegex(bar, r"id: flatBackground\s+anchors\.fill: parent\s+visible: Theme\.flatBar"
                              r"\s+color: Theme\.barBackground\b")
        self.assertNotIn("flatAccent", bar)
        section = shell[shell.index("component Section: Row {"):]
        self.assertRegex(section, r"spacing: Theme\.flatBar \? 0 : Theme\.barPadding\b")
        self.assertRegex(section, r"color: Theme\.flatBar \? Theme\.clear : Theme\.barBackground"
                                  r"\s+border\.width: Theme\.barBorderWidth\b")


@unittest.skipUnless(QS, "quickshell requerido para probar bindings y layout QML")
class ShellUiTests(unittest.TestCase):
    def test_workspace_host_drives_bar_window_visibility_without_binding_loops(self):
        source = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        visibility = source[source.index("            readonly property int wantedCount:"):
                            source.index("            anchors { top: !bar.onBottom")]
        visibility = visibility.replace("            screen: modelData\n", "")
        sections = source[source.index("            Section {"):source.index("            BarDrag {")]
        sections = sections.replace("dragController: barDrag", "dragController: null")
        section = source[source.index("    component Section: Row {"):]
        probe = '''
            Timer {
                interval: 25
                running: true
                repeat: true
                property var states: []
                property int ticks: 0

                function setWorkspaces(enabled) {
                    const layout = Resolved.emptyLayout();
                    const modules = {};
                    if (enabled) {
                        layout.left = [["workspaces"]];
                        modules.workspaces = {id: "workspaces", name: "Workspaces",
                            widget: Qt.resolvedUrl("modules/workspaces/Widget.qml"),
                            panel: "", settings: {count: 3}};
                    }
                    root.runtime = Object.assign({}, root.runtime, {layout: layout, modules: modules});
                }

                onTriggered: {
                    const hosts = leftSection.hosts(false);
                    if (++ticks > 160) {
                        console.log("Window state " + JSON.stringify({visible: bar.visible, wanted: bar.wantedCount,
                            hosts: hosts.map(host => [host.wanted, host.failed, host.implicitWidth,
                                host.widget?.available, host.widget?.workspaceButtons.length])}));
                        console.log("RESULT " + JSON.stringify(states));
                        Qt.quit();
                        return;
                    }
                    const expected = states.length % 2 === 1;
                    if (bar.visible !== expected || leftSection.wanted !== expected
                            || hosts.length !== Number(expected))
                        return;
                    if (expected && (!hosts[0].widget || !hosts[0].widget.available
                            || !hosts[0].wanted || !hosts[0].visible || hosts[0].implicitWidth <= 0))
                        return;
                    states.push(bar.visible);
                    if (states.length === 4) {
                        console.log("RESULT " + JSON.stringify(states));
                        Qt.quit();
                    } else {
                        setWorkspaces(!expected);
                    }
                }
            }
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            # PanelWindow requires a compositor. Qt Quick's offscreen Window
            # still propagates effective visibility through the real delegates.
            fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "core/Resolved.js" as Resolved
import "core/DragModel.js" as DragModel
ShellRoot {
    id: root
    property var runtime: ({layout: Resolved.emptyLayout(), modules: {}})
    property var services: ({workspaces: {values: []}})
    signal panelRequested(string moduleId, string output)
    Window {
        id: bar
        property var modelData: ({name: "TEST"})
        width: 1000
        height: 26
''' + visibility + sections + probe + "    }\n" + section
            (root / "shell.qml").write_text(fixture, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            result = subprocess.run(  # noqa: S603 - resolved quickshell, local fixed QML only
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                text=True, capture_output=True, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            payload = next((line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line), "[]")
            self.assertEqual(json.loads(payload), [False, True, False, True], output)

    def test_switching_the_bar_look_styles_existing_controls(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            for name in ("core", "ui"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
import qs.ui
ShellRoot {
    IconButton { id: status; compact: true; icon: "E" }
    IconButton { id: clock; compact: true; label: "13:45"; interactive: false }
    IconButton { id: workspace; compact: true; label: "1"; workspaceIndicator: true; highlighted: true }
    IconButton { id: inactive; compact: true; label: "2"; workspaceIndicator: true }
    IconButton { id: urgent; compact: true; label: "3"; workspaceIndicator: true; highlighted: true; urgent: true }
    IconButton { id: custom; compact: true; icon: "E"; label: "4"; contentColor: "#f12345" }
    IconButton { id: panel; label: "Panel"; highlighted: true }

    function snapshot() {
        const marker = workspace.children[0];
        const caption = inactive.children[1].children[1];
        return {flat: Theme.flatBar, bar: Theme.barBackground.a, status: status.width,
            barColor: Theme.barBackground.toString(),
            barContrast: (Theme.luminance(Theme.barBackground) + 0.05) / (Theme.luminance(Theme.barForeground) + 0.05),
            clock: clock.color.a, font: Theme.barFontFamily,
            mark: [marker.visible, marker.width, marker.height, marker.color.toString()],
            inactive: caption.opacity, panel: [panel.color.toString(), panel.height, Theme.panelBackground.toString()],
            defaultInk: caption.color.toString(),
            urgentInk: urgent.children[1].children[1].color.toString(),
            urgentMarker: urgent.children[0].visible,
            urgentOpacity: urgent.children[1].children[1].opacity,
            customInk: custom.children[1].children[0].color.toString()};
    }
    Timer {
        interval: 100; running: true
        onTriggered: {
            Theme.palette = {base: "#112233", accent: "#445566", warning: "#faaa11"};
            const swayLook = snapshot();
            Theme.barLook = "catppuccin";
            const catppuccin = snapshot();
            Theme.panelMode = "light";
            Theme.accentChoice = "#123456";
            const light = snapshot();
            Theme.barLook = "swayshell";
            Theme.barOpacity = 0;
            Theme.barColor = "#00000000";
            const lightSwayLook = snapshot();
            Theme.background = {mode: "transparent", color: "auto"};
            const lightFlat = snapshot();
            Theme.barStyle = "gotas";
            Theme.background = {mode: "glass", color: "auto"};
            const lightGotas = snapshot();
            Theme.background = {mode: "transparent", color: "black"};
            console.log("RESULT " + JSON.stringify([swayLook, catppuccin, light, lightSwayLook, lightFlat, lightGotas, snapshot()]));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved quickshell, fixed local QML
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                text=True, capture_output=True, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn("WARN", output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            sway_look, catppuccin, light, light_sway_look, light_flat, light_gotas, light_black = json.loads(payload)
            self.assertTrue(sway_look["flat"])
            self.assertEqual((sway_look["bar"], sway_look["status"], sway_look["clock"]), (0, 21, 0))
            self.assertEqual(sway_look["font"], "monospace")
            self.assertEqual(sway_look["mark"], [True, 10, 10, "#445566"])
            self.assertAlmostEqual(sway_look["inactive"], 0.60)
            self.assertEqual(sway_look["defaultInk"], catppuccin["defaultInk"])
            self.assertEqual(sway_look["urgentInk"], "#faaa11")
            self.assertFalse(sway_look["urgentMarker"])
            self.assertEqual(sway_look["urgentOpacity"], 1)
            self.assertEqual(sway_look["customInk"], "#f12345")
            self.assertFalse(catppuccin["flat"])
            self.assertEqual(catppuccin["bar"], 1)
            self.assertFalse(catppuccin["mark"][0])
            self.assertEqual(catppuccin["inactive"], 1)
            self.assertEqual(sway_look["panel"], ["#445566", 28, "#112233"])
            self.assertEqual(catppuccin["panel"], ["#445566", 28, "#112233"])
            self.assertEqual(light["panel"], ["#123456", 28, "#f8fafc"])
            self.assertNotEqual(light["defaultInk"], catppuccin["defaultInk"])
            self.assertEqual(light["font"], "monospace")
            self.assertTrue(light_sway_look["flat"])
            self.assertEqual((light_sway_look["bar"], light_sway_look["barColor"]), (1, light["barColor"]))
            self.assertGreaterEqual(light_sway_look["barContrast"], 4.5)
            self.assertTrue(light_flat["flat"])
            self.assertFalse(light_gotas["flat"])
            for variant in (light_flat, light_gotas):
                self.assertEqual((variant["bar"], variant["barColor"]), (1, light["barColor"]))
            self.assertEqual((light_black["barColor"], light_black["defaultInk"]), ("#000000", "#ffffff"))

    def test_power_panel_requires_deliberate_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            for name in ("core", "modules", "ui"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            # Keep the real arming, timing and expiry logic while recording commands in memory.
            service = (ROOT / "shell/core/PowerService.qml").read_text(encoding="utf-8")
            service = service.replace('"HardwareModel.js"', '"core/HardwareModel.js"')
            service = service.replace("LocalRunner {", "ProbeRunner {")
            (root / "ProbePower.qml").write_text(service[:service.rindex("}")] + '''
    property var executions: []
    property string hibernateReply: 's "na"'
    component ProbeRunner: Item {
        required property string executable
        readonly property bool exists: true
        readonly property bool busy: false
        readonly property bool checked: true
        signal finished(int code, string data)
        function run(args) {
            if (args[5] === "CanHibernate")
                finished(0, service.hibernateReply);
            else
                service.executions.push(args[5] || args[0]);
            return true;
        }
    }
}
''', encoding="utf-8")
            (root / "shell.qml").write_text('''
import QtQuick
import QtTest
import Quickshell
import qs.core
import "modules/power" as Power

ShellRoot {
    ProbePower { id: power }
    Window {
        visible: true
        width: 360
        height: 320
        TestEvent { id: keys }
        Power.Panel {
            id: panel
            anchors.fill: parent
            settings: ({})
            screen: null
            services: ({power: power})
        }
    }

    function find(item, label) {
        if (item.label === label)
            return item;
        return item.children.map(child => find(child, label)).find(Boolean);
    }

    function require(condition, message) {
        if (!condition)
            throw new Error(message);
    }

    Timer {
        interval: 30
        running: true
        repeat: true
        property int phase: -1
        property double armedAt: 0

        onTriggered: {
            try {
                check();
            } catch (error) {
                console.error("POWER_FAILED", phase, error);
                Qt.exit(1);
            }
        }

        function check() {
            const original = find(panel, I18n.t("power.hibernate"));
            if (phase === -1) {
                require(!original, "unavailable hibernation has a row");
                power.hibernateReply = 's "yes"';
                power.refreshHibernate();
                phase++;
                return;
            }
            if (!original)
                return;
            const clickX = original.width / 2;
            const clickY = original.height / 2;
            const pos = original.mapToItem(panel, clickX, clickY);
            const confirm = find(panel, I18n.t("common.confirm"));
            const cancel = find(panel, I18n.t("common.cancel"));
            if (phase === 0) {
                const height = panel.implicitHeight;
                keys.mouseClick(original, clickX, clickY, Qt.LeftButton, 0, 0);
                require(power.armedAction === "hibernate" && power.executions.length === 0, "click did not arm safely");
                require(cancel?.activeFocus && confirm?.visible, "Cancel did not receive focus");
                require(panel.implicitHeight === height && !original.interactive, "arming changed the action row");
                keys.keyClick(Qt.Key_Return, 0, 0);
                require(!power.armedAction && !power.executions.length, "Enter on Cancel did not cancel");
                keys.mouseClick(original, clickX, clickY, Qt.LeftButton, 0, 0);
                keys.keyClick(Qt.Key_Right, 0, 0);
                require(confirm.activeFocus, "Right did not focus Confirm");
                keys.keyClick(Qt.Key_Return, 0, 0);
                require(power.armedAction === "hibernate" && !power.executions.length, "confirmed inside 400 ms");
                armedAt = power.armedAt;
                phase++;
            } else if (phase === 1 && Date.now() - armedAt >= 425) {
                keys.mouseClick(panel, pos.x, pos.y, Qt.LeftButton, 0, 0);
                require(power.armedAction === "hibernate" && !power.executions.length, "second click ran the action");
                confirm.parent.activate({isAutoRepeat: true});
                require(power.armedAction === "hibernate" && !power.executions.length, "repeat ran the action");
                keys.keyClick(Qt.Key_Enter, 0, 0);
                require(!power.armedAction && power.executions.join() === "Hibernate", "confirmation did not run once");
                keys.mouseClick(original, clickX, clickY, Qt.LeftButton, 0, 0);
                keys.keyClick(Qt.Key_Escape, 0, 0);
                require(!power.armedAction && power.executions.length === 1, "Escape did not cancel");
                keys.mouseClick(original, clickX, clickY, Qt.LeftButton, 0, 0);
                require(cancel.activeFocus, "Cancel did not regain initial focus");
                phase++;
            } else if (phase === 2 && !power.armedAction) {
                require(!confirm.visible && original.interactive && power.executions.length === 1,
                    "expiry did not dismiss the prompt safely");
                console.log("POWER_PASSED");
                Qt.quit();
            }
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved quickshell with simulated power commands
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                text=True, capture_output=True, timeout=12,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("POWER_PASSED", output)

    def test_missing_nerd_font_uses_unicode_and_centers_ink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "core").mkdir()
            (root / "core/qmldir").write_text(
                "module qs.core\nsingleton Icons 1.0 Icons.qml\nsingleton Theme 1.0 Theme.qml\n")
            icons = (ROOT / "shell/core/Icons.qml").read_text()
            (root / "core/Icons.qml").write_text(icons.replace("Qt.fontFamilies()", '["DejaVu Sans"]'))
            for name in ("Theme.qml", "Resolved.js"):
                (root / "core" / name).symlink_to(ROOT / "shell/core" / name)
            (root / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
import qs.ui
ShellRoot {
    IconGlyph { id: ink; text: Icons.glyph("wifi-high") }
    Timer {
        running: true; interval: 100
        onTriggered: {
            Theme.iconSet = "nerd";
            Theme.configuredIconFont = "DejaVu Sans";
            const child = ink.children[0];
            const b = child.bounds;
            console.log("RESULT " + JSON.stringify({nerd: Icons.useNerd,
                fallback: Object.keys(Icons.unicode).every(id => Icons.glyph(id) === Icons.unicode[id]),
                centerX: child.x + (b.x + b.width / 2) * child.scale,
                centerY: child.y + (child.baselineOffset + b.y + b.height / 2) * child.scale,
                size: Math.max(b.width, b.height) * child.scale,
                width: ink.width, height: ink.height}));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = subprocess.run(  # noqa: S603 - resolved quickshell, fixed local QML
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                text=True, capture_output=True, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            actual = json.loads(payload)
            self.assertFalse(actual["nerd"])
            self.assertTrue(actual["fallback"])
            self.assertEqual((actual["width"], actual["height"]), (20, 20))
            self.assertAlmostEqual(actual["centerX"], 10)
            self.assertAlmostEqual(actual["centerY"], 10)
            self.assertAlmostEqual(actual["size"], 16)

    def test_open_panel_tracks_service_replacement_without_reloading(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # Exercise the production host logic/Binding with a plain Loader:
            # PanelWindow needs a Wayland backend unavailable on offscreen Qt.
            host_source = (ROOT / "shell/core/PanelHost.qml").read_text()
            host_logic = host_source.split("    PanelWindow {", 1)[0]
            host_logic = host_logic.replace("import Quickshell.Wayland\n", "")
            (root / "ProbeHost.qml").write_text(host_logic + '''
    QtObject { id: backdrop; property bool visible: host.entry !== null && host.panelItem !== null }
    Item { id: dismiss; focus: true }
    Loader { id: content; active: false }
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

    def test_hosts_survive_failed_widgets_and_track_service_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "Broken.qml").write_text("import QtQuick\nItem { unresolvedProperty: true }\n")
            (root / "WrongContract.qml").write_text("import QtQuick\nItem {}\n")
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
            id: broken
            entry: ({name: "broken", widget: Qt.resolvedUrl("Broken.qml"), panel: "", settings: {}})
            screen: ({name: "TEST"})
            services: root.services
        }
        ModuleHost {
            id: wrongContract
            entry: ({name: "wrong contract", widget: Qt.resolvedUrl("WrongContract.qml"), panel: "", settings: {}})
            screen: ({name: "TEST"})
            services: root.services
        }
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
                degraded: [broken, wrongContract].every(host =>
                    host.failed && host.wanted && !host.contractValid && host.implicitWidth > 0),
                wanted: [clock.wanted, workspaces.wanted, network.wanted],
                current: [clock, workspaces, network].every(host => host.widget.services === root.services)};
        }
        onTriggered: {
            if (!broken.failed || !wrongContract.failed
                || ![clock, workspaces, network].every(host => host.contractValid)) return;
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
                self.assertTrue(state["degraded"])
                self.assertEqual(state["wanted"], [True, True, True])

    def test_audio_host_tracks_delayed_service_while_ancestor_is_hidden(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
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
                unavailableIcon: Icons.glyph("audio-unavailable"), tooltip: host.widget.tooltip,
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
                   "PIPEWIRE_RUNTIME_DIR": directory, "PIPEWIRE_REMOTE": "pipewire-test-no-device",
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
                    self.assertEqual(state["icon"], state["unavailableIcon"])
                    self.assertEqual(state["text"], "")
                    self.assertEqual(state["tooltip"], "Sin dispositivo")

    def test_unicode_fallback_and_ethernet_only_panel(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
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
    function visibleItems(item) {
        if (!item.visible) return [];
        let result = [item];
        for (const child of item.children || []) result = result.concat(visibleItems(child));
        return result;
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int step: 0
        property int ticks: 0
        readonly property string activeUuid: "aaaaaaaa-1111-2222-3333-444444444444"
        readonly property string savedUuid: "bbbbbbbb-1111-2222-3333-444444444444"
        onTriggered: {
            // Even stale Wi-Fi snapshots must not leak into an Ethernet-only panel.
            if (step === 0) {
                step++;
                network.devices = [{name: "lo", type: "ethernet", state: "connected", connection: "Wired"}];
                network.connectionDetails = [{name: "lo", type: "ethernet", connection: "Wired",
                    address: ["192.0.2.10/24"], gateway: ["192.0.2.1"], dns: []}];
                network.networks = [{active: true, ssid: "stale-ssid", signal: 80, secured: true}];
                network.profiles = [{name: "stale-profile", uuid: "unused"}];
                return;
            }
            if (step === 2) {
                const items = visibleItems(panel);
                const active = items.find(item => item.uuid === activeUuid && typeof item.chooseMethod === "function");
                const secure = items.find(item => item.label === "secured-ssid");
                const open = items.find(item => item.label === "open-ssid");
                if (!active || !secure || !open) {
                    console.error("Known networks or shared IPv4 form is missing");
                    Qt.exit(1);
                    return;
                }
                const manualButton = visibleItems(active).find(item => item.label === "Manual");
                const automaticButton = visibleItems(active).find(item => item.label === "Automática");
                const providers = items.filter(item => ["DHCP", "Cloudflare", "Google", "Personalizado"].includes(item.label));
                const highlightedDns = () => providers.find(item => item.highlighted)?.label || "";
                manualButton.clicked();
                const waiting = !manualButton.interactive && !automaticButton.interactive && !active.addressEdited;
                network.ipv4Profiles = {[activeUuid]: {method: "auto", dnsMode: "dhcp", dns: ""}};
                const waitingDns = highlightedDns();
                network.ipv4Profiles = {
                    [activeUuid]: {method: "auto", dnsMode: "dhcp", dns: ""},
                    [savedUuid]: {method: "auto", dnsMode: "google", dns: "8.8.8.8, 8.8.4.4"}
                };
                const mixedDns = highlightedDns();
                network.ipv4Profiles = {
                    [activeUuid]: {method: "auto", dnsMode: "dhcp", dns: ""},
                    [savedUuid]: {method: "auto", dnsMode: "dhcp", dns: ""}
                };
                const agreedDns = highlightedDns();
                const dhcp = visibleItems(panel).some(item => item.text === "Usando DHCP automáticamente");
                manualButton.clicked();
                const invalid = !active.ready;
                active.address = "192.0.2.20/24";
                const manual = active.ready;
                const dns = visibleItems(active).some(item => item.label === "DNS");
                automaticButton.clicked();
                const automatic = !active.edited && active.cfg.method === "auto";
                items.find(item => item.selectedUuid !== undefined).selectedUuid = savedUuid;
                const forms = visibleItems(panel).filter(item => typeof item.chooseMethod === "function");
                console.log("WIFI " + JSON.stringify({
                    invalid, manual, automatic, dhcp, dns, waiting, waitingDns, mixedDns, agreedDns,
                    forms: forms.map(item => item.uuid),
                    activeLabel: secure.contextLabel, lock: secure.detailIcon,
                    secureSignal: secure.icon, openSignal: open.icon, openLock: open.detailIcon
                }));
                visibleItems(panel).find(item => item.label === "Hotspot").clicked();
                return step++;
            }
            if (step === 3) {
                const items = visibleItems(panel);
                const edit = items.find(item => item.label === "Editar ajustes");
                const dnsFirst = items.find(item => item.text === "Proveedor DNS").mapToItem(panel, 0, 0).y
                    < items.find(item => item.label === "Hotspot").mapToItem(panel, 0, 0).y;
                edit.clicked();
                console.log("HOTSPOT " + JSON.stringify({dnsFirst,
                    inactive: items.some(item => item.text === "Inactivo"),
                    editing: visibleItems(panel).some(item => item.password === true)}));
                Qt.quit();
                return;
            }
            const metrics = visibleItems(panel).filter(item => typeof item.labelKey === "string");
            if (++ticks < 25 && !metrics.find(item => item.labelKey === "network.stat_receiving")?.value)
                return;
            Theme.palette = {base: "#80112233"};
            const opaque = Theme.panelBackground.a;
            Theme.panelOpacity = 0.5;
            const half = Theme.panelBackground.a;
            Theme.iconSet = "unicode";
            const unicode = Icons.glyph("audio-high");
            const noFont = Icons.findNerdFont("missing", ["DejaVu Sans"]);
            const nerdFont = Icons.findNerdFont("missing", ["Symbols Nerd Font Mono"]);
            const chosen = Icons.findNerdFont("CaskaydiaMono NF", ["CaskaydiaMono NF", "Symbols Nerd Font Mono"]);
            console.log("RESULT " + JSON.stringify({unicode, noFont, nerdFont, chosen, opaque, half,
                labels: visibleItems(panel).filter(item => typeof item.label === "string").map(item => item.label),
                height: panel.implicitHeight, hasWifi: network.hasWifi,
                metrics: metrics.map(item => ({key: item.labelKey, value: item.value, opacity: item.opacity}))}));
            step++;
            network.available = true;
            network.wifiEnabled = true;
            network.devices = [{name: "wlan0", type: "wifi", state: "connected", connection: "office"}];
            network.profiles = [{name: "open-ssid", uuid: savedUuid}, {name: "office", uuid: activeUuid}];
            network.activeWifiProfiles = [{name: "office", uuid: activeUuid}];
            network.networks = [
                {active: true, ssid: "secured-ssid", signal: 80, security: "WPA2", secured: true},
                {active: false, ssid: "open-ssid", signal: 20, security: "", secured: false}
            ];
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
            self.assertEqual(actual["unicode"], "V3")
            self.assertNotIn("Binding loop", output)
            self.assertNotIn("Unable to assign", output)
            self.assertEqual(actual["noFont"], "")
            self.assertEqual(actual["nerdFont"], "Symbols Nerd Font Mono")
            self.assertEqual(actual["chosen"], "CaskaydiaMono NF")
            self.assertAlmostEqual(actual["opaque"], 1)
            self.assertAlmostEqual(actual["half"], 0.5, places=4)
            self.assertFalse(actual["hasWifi"])
            self.assertEqual([label for label in actual["labels"] if label], [
                "DHCP", "Cloudflare", "Google", "Personalizado", "Wi-Fi", "Hotspot", "Cableado",
                "Wired", "Sin perfil guardado para el cable. Conéctalo primero.",
            ])
            self.assertEqual(len(actual["metrics"]), 10)
            metrics = {metric["key"]: metric for metric in actual["metrics"]}
            self.assertEqual(metrics["network.stat_address"]["value"], "192.0.2.10")
            self.assertEqual(metrics["network.active_gateway"]["value"], "192.0.2.1")
            self.assertEqual(metrics["network.stat_ping"]["value"], "")
            self.assertLess(metrics["network.stat_ping"]["opacity"], 1)
            self.assertTrue(metrics["network.stat_receiving"]["value"])
            self.assertTrue(metrics["network.stat_downloaded"]["value"])
            self.assertGreater(actual["height"], 16)
            self.assertLess(actual["height"], 410)
            payload = next(line.split("WIFI ", 1)[1] for line in output.splitlines() if "WIFI " in line)
            wifi = json.loads(payload)
            self.assertTrue(wifi["invalid"])
            self.assertTrue(wifi["manual"])
            self.assertTrue(wifi["automatic"])
            self.assertTrue(wifi["dhcp"])
            self.assertTrue(wifi["dns"])
            self.assertTrue(wifi["waiting"])
            self.assertEqual(wifi["waitingDns"], "")
            self.assertEqual(wifi["mixedDns"], "")
            self.assertEqual(wifi["agreedDns"], "DHCP")
            self.assertEqual(wifi["forms"], ["bbbbbbbb-1111-2222-3333-444444444444"])
            self.assertIn("Conectado", wifi["activeLabel"])
            self.assertTrue(wifi["lock"])
            self.assertEqual(wifi["openLock"], "")
            self.assertNotEqual(wifi["secureSignal"], wifi["openSignal"])
            payload = next(line.split("HOTSPOT ", 1)[1] for line in output.splitlines() if "HOTSPOT " in line)
            self.assertEqual(json.loads(payload), {"dnsFirst": True, "inactive": True, "editing": True})
