"""The bar hides the loose modules whose icon the quick settings button already shows (issue #222)."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")

# A stand-in for the quick settings button: it declares what it replaces, as the real widget does.
BUTTON = '''
import QtQuick
import qs.core

BarModule {
    icon: "Q"
    minimumWidth: 100
    replaces: services.replaced ?? []
}
'''

PLAIN = '''
import QtQuick
import qs.core

BarModule {
    icon: "M"
    minimumWidth: 100
}
'''


class ReplacedModulesTests(unittest.TestCase):
    """Runs the real Section and ModuleHost of the bar, in an offscreen window."""

    def probe(self, steps: str, width: int = 1000, layout: str = "") -> dict:
        source = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        visibility = source[source.index("            readonly property int wantedCount:"):
                            source.index("            anchors {\n                top: bar.vertical")]
        visibility = visibility.replace("            screen: modelData\n", "")
        sections = source[source.index("            Section {"):source.index("            BarDrag {")]
        sections = sections.replace("dragController: barDrag", "dragController: null")
        section = source[source.index("    component Section: Item {"):]
        layout = layout or ('{"left": [["network"], ["clock"]], "right": [["audio", "battery"], '
                            '["quicksettings"]]}')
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
    property var services: ({replaced: ["network", "audio", "battery"]})
    signal panelRequested(string moduleId, string output)

    QtObject {
        id: panelHost
        property var opened: []
        function toggle(target, screen, along, edge, position) { opened.push(target.id); }
    }

    function replace(ids) {
        root.services = {replaced: ids};
    }
    function setLayout(layout) {
        const full = Resolved.emptyLayout();
        for (const name in layout)
            full[name] = layout[name];
        // As in the resolved state, a module taken off the bar stays among the known ones.
        const modules = Object.assign({}, root.runtime.modules);
        // QML's JavaScript engine has no Array.prototype.flat.
        for (const side of Object.values(layout))
            for (const island of side)
                for (const id of island)
                    modules[id] = {id: id, name: id, settings: {}, panel: id === "clock" ? "" : "panel",
                        widget: Qt.resolvedUrl(id === "quicksettings" ? "Button.qml" : "Plain.qml")};
        root.runtime = {layout: full, modules: modules};
    }
    function hosts() {
        let found = [];
        for (const item of [leftSection, centerLeftSection, centerSection, centerRightSection, rightSection])
            found = found.concat(item.hosts(false));
        return found;
    }
    function state() {
        const islands = [];
        for (const item of [leftSection, rightSection])
            islands.push(item.islandItems.filter(island => island.visible).length);
        return {shown: root.hosts().filter(host => host.visible).map(host => host.entry.id).sort(),
                left: leftSection.length, right: rightSection.length, islands: islands};
    }
    function request(id) {
        root.panelRequested(id, "TEST");
    }

    Window {
        id: bar
        property var modelData: ({name: "TEST", width: 1000, height: 1000})
        property bool vertical: false
        property string position: "top"
        readonly property int outerMargin: 0
        readonly property real length: vertical ? height : width
        width: vertical ? 26 : %WIDTH%
        height: vertical ? %WIDTH% : 26
''' + visibility + sections + '''
    }

    Component.onCompleted: {
        // Separate islands, so that an emptied one can be told apart.
        Theme.barLook = "catppuccin";
        root.setLayout(%LAYOUT%);
    }

    Timer {
        interval: 150
        running: true
        repeat: true
        property int step: 0
        property var results: ({})
        onTriggered: {
            const steps = [%STEPS%];
            steps[step](results);
            step++;
            if (step === steps.length) {
                console.log("RESULT " + JSON.stringify(results));
                Qt.quit();
            }
        }
    }
''' + section
        fixture = (fixture.replace("%WIDTH%", str(width)).replace("%LAYOUT%", layout)
                   .replace("%STEPS%", steps))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            for name in ("core", "ui"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "Button.qml").write_text(BUTTON, encoding="utf-8")
            (root / "Plain.qml").write_text(PLAIN, encoding="utf-8")
            (root / "shell.qml").write_text(fixture, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved quickshell, local fixed QML only
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                text=True, capture_output=True, timeout=20,
            )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
            self.assertNotIn(error, output)
        payload = next((line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line), None)
        self.assertIsNotNone(payload, output)
        return json.loads(payload)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_replaced_modules_leave_no_gap_and_come_back_live(self):
        results = self.probe('''
            r => { r.hidden = root.state(); root.replace([]); },
            r => { r.restored = root.state(); root.replace(["audio"]); },
            r => { r.partial = root.state(); root.replace(["network", "audio", "battery"]); },
            r => { r.again = root.state();
                   root.setLayout({left: [["network"], ["clock"]], right: [["audio", "battery"]]}); },
            r => { r.without = root.state(); }
        ''')
        every = ["audio", "battery", "clock", "network", "quicksettings"]
        self.assertEqual(results["hidden"]["shown"], ["clock", "quicksettings"])
        # The islands that lost all their modules are gone, not left empty.
        self.assertEqual(results["hidden"]["islands"], [1, 1])
        self.assertEqual(results["restored"]["shown"], every)
        self.assertEqual(results["restored"]["islands"], [2, 2])
        self.assertLess(results["hidden"]["left"], results["restored"]["left"])
        self.assertLess(results["hidden"]["right"], results["restored"]["right"])
        self.assertEqual(results["partial"]["shown"], ["battery", "clock", "network", "quicksettings"])
        self.assertEqual(results["again"], results["hidden"])
        self.assertEqual(results["without"]["shown"], ["audio", "battery", "clock", "network"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_button_that_is_not_on_screen_replaces_nothing(self):
        # A side holds only what fits up to the middle: the button does not, even without the audio one.
        results = self.probe("r => {}, r => { r.narrow = root.state(); }", width=600,
                             layout='{"left": [["network"]], "right": [["audio"], ["clock"], '
                                    '["power"], ["quicksettings"]]}')
        self.assertNotIn("quicksettings", results["narrow"]["shown"])
        self.assertIn("network", results["narrow"]["shown"])
        self.assertIn("audio", results["narrow"]["shown"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_button_that_only_fits_once_they_are_hidden_hides_them(self):
        results = self.probe("r => {}, r => { r.narrow = root.state(); }", width=600,
                             layout='{"right": [["audio", "battery"], ["network", "quicksettings"]]}')
        self.assertEqual(results["narrow"]["shown"], ["quicksettings"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_replaced_module_still_opens_its_panel_from_the_button(self):
        results = self.probe('''
            r => { root.request("audio"); root.request("battery"); root.request("network");
                   r.hidden = panelHost.opened.slice(); root.replace([]); },
            r => { panelHost.opened = []; root.request("audio"); r.shown = panelHost.opened.slice(); }
        ''')
        self.assertEqual(results["hidden"], ["audio", "battery", "network"])
        # Shown again, the module opens its own panel: once, not once more from the button.
        self.assertEqual(results["shown"], ["audio"])


if __name__ == "__main__":
    unittest.main()
