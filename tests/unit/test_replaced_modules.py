"""The bar hides the loose modules whose icon the quick settings button already shows (issue #222)."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile
from tests.unit.probe_process import run_in_group  # noqa: E402

QS = shutil.which("quickshell") or shutil.which("qs")

# A stand-in for the quick settings button: it declares what it replaces, as the real widget does.
BUTTON = '''
import QtQuick
import qs.core

BarModule {
    icon: "Q"
    minimumWidth: 100
    // Passed on as it is, null included: the bar has to cope with whatever a module declares.
    replaces: services.replaced === undefined ? [] : services.replaced
}
'''

PLAIN = '''
import QtQuick
import qs.core

BarModule {
    icon: "M"
    minimumWidth: settings.width ?? 100
}
'''

# The button in each centred section, with a wide module in a section that shrinks its room.
CENTRED = {
    "center": '{"left": [["network"], ["wide"]], "center": [["quicksettings"]]}',
    "center-left": '{"left": [["network"], ["wide"]], "center-left": [["quicksettings"]]}',
    "center-right": '{"center-right": [["quicksettings"]], "right": [["network"], ["wide"]]}',
}
# Counts the changes of the decision from the second step on: a layout loop never stops changing it.
WATCH = '''
        onReplacedModulesChanged: root.changes++
'''


class ReplacedModulesTests(unittest.TestCase):
    """Runs the real Section and ModuleHost of the bar, in an offscreen window."""

    def probe(self, steps: str, width: int = 1000, layout: str = "", widths: str = "({})") -> dict:
        source = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        visibility = source[source.index("            readonly property int wantedCount:"):
                            source.index("            anchors {\n                top: bar.vertical")]
        visibility = visibility.replace("            screen: modelData\n", "")
        sections = source[source.index("            Section {"):source.index("            BarDrag {")]
        sections = sections.replace("dragController: barDrag", "dragController: null")
        section = source[source.index("    component Section: Item {"):]
        stands_in = source[source.index("    function standsInFor("):]
        stands_in = stands_in[:stands_in.index("\n    }\n") + len("\n    }\n")]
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
    property var widths: ({})
    property var overflow: []
    property int changes: 0
    property list<string> typed: ["audio"]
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
                    modules[id] = {id: id, name: id, panel: id === "clock" ? "" : "panel",
                        settings: root.widths[id] ? {width: root.widths[id]} : {},
                        widget: Qt.resolvedUrl(id === "quicksettings" ? "Button.qml" : "Plain.qml")};
        root.runtime = {layout: full, modules: modules, bar: {overflow: root.overflow}};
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
    function requested(ids) {
        panelHost.opened = [];
        for (const id of ids)
            root.request(id);
        return panelHost.opened.slice();
    }
    function covered() {
        return root.standsInFor("quicksettings", "TEST").sort();
    }
%STANDS_IN%
    QtObject {
        id: barWindows
        property var instances: [bar]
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
''' + visibility + WATCH + sections + '''
    }

    Component.onCompleted: {
        // Separate islands, so that an emptied one can be told apart.
        Theme.barLook = "catppuccin";
        root.widths = %WIDTHS%;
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
                   .replace("%WIDTHS%", widths).replace("%STEPS%", steps)
                   .replace("%STANDS_IN%", stands_in))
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
            result = run_in_group([QS, "-p", str(root / "shell.qml"), "--no-color"], env=env, timeout=20)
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
    def test_a_replaces_that_is_not_a_list_hides_nothing_and_the_bar_keeps_working(self):
        # An external module can declare anything in replaces: the bar must go on deciding.
        for value in ('"audio"', "null", "5", "true", "({length: 1})"):
            with self.subTest(value=value):
                results = self.probe('''
                    r => { root.replace(%s); },
                    r => { r.invalid = root.state().shown; root.replace(["audio"]); },
                    r => { r.valid = root.state().shown; }
                ''' % value)
                self.assertEqual(results["invalid"], ["audio", "battery", "clock", "network", "quicksettings"])
                self.assertEqual(results["valid"], ["battery", "clock", "network", "quicksettings"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_replaces_declared_as_a_qml_list_hides_its_modules(self):
        # A QML list is not a JavaScript array, yet it is a valid way of declaring them.
        results = self.probe('''
            r => { r.before = root.state().shown; root.replace(root.typed); },
            r => { r.typed = root.state().shown; }
        ''')
        self.assertEqual(results["before"], ["clock", "quicksettings"])
        self.assertEqual(results["typed"], ["battery", "clock", "network", "quicksettings"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_replaced_item_that_is_not_an_id_is_ignored(self):
        # A cyclic object cannot be serialized, which is how the bar compares one answer with the next.
        results = self.probe('''
            r => { root.replace([]); },
            r => { root.replace([(o => o.self = o)({}), 5, null, "audio"]); },
            r => { r.shown = root.state().shown; r.replaced = bar.replacedModules; }
        ''')
        self.assertEqual(results["replaced"], ["audio"])
        self.assertEqual(results["shown"], ["battery", "clock", "network", "quicksettings"])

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

    def centred(self, wide: int) -> dict:
        """The settled state of each centred position, and the changes of the decision while settled."""
        found = {}
        for section, layout in CENTRED.items():
            found[section] = self.probe('''
                r => { root.changes = 0; },
                r => { r.shown = root.state().shown; r.replaced = bar.replacedModules; r.changes = root.changes; }
            ''', layout=layout, widths='({"wide": %d})' % wide)
        return found

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_centred_button_that_would_lose_its_room_hides_nothing_and_settles(self):
        # Hiding the network would let the wide module in, and that side would leave the button no room.
        for section, result in self.centred(440).items():
            with self.subTest(section=section):
                self.assertEqual(result["changes"], 0)
                self.assertEqual(result["replaced"], [])
                self.assertEqual(result["shown"], ["network", "quicksettings"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_centred_button_that_only_fits_once_they_are_hidden_hides_them(self):
        for section, result in self.centred(360).items():
            with self.subTest(section=section):
                self.assertEqual(result["changes"], 0)
                self.assertEqual(result["replaced"], ["network", "audio", "battery"])
                self.assertEqual(result["shown"], ["quicksettings", "wide"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_rebuilt_bar_keeps_the_answer_while_the_button_loads(self):
        results = self.probe('''
            r => { root.changes = 0;
                   root.setLayout({left: [["clock"], ["network"]], right: [["quicksettings"], ["audio", "battery"]]}); },
            r => { r.changes = root.changes; r.shown = root.state().shown;
                   root.setLayout({left: [["clock"], ["network"]], right: [["audio", "battery"]]}); },
            r => { r.without = bar.replacedModules; }
        ''')
        self.assertEqual(results["changes"], 0)
        self.assertEqual(results["shown"], ["clock", "quicksettings"])
        # Taken off the bar, the button holds nothing back.
        self.assertEqual(results["without"], [])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_module_left_on_the_bar_is_not_stood_in_for(self):
        # The centred button would lose its room, so the network keeps its own button.
        results = self.probe('''
            r => {},
            r => { r.covered = root.covered(); r.opened = root.requested(["network"]);
                   r.elsewhere = root.standsInFor("quicksettings", "OTHER"); }
        ''', layout=CENTRED["center"], widths='({"wide": 440})')
        self.assertNotIn("network", results["covered"])
        self.assertEqual(results["opened"], ["network"])
        self.assertEqual(results["elsewhere"], [])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_replaced_module_that_does_not_fit_opens_its_panel_from_the_button(self):
        # Nothing is hidden, as above, and the side has no room for the network and battery buttons.
        results = self.probe('''
            r => {},
            r => { r.shown = root.state().shown; r.replaced = bar.replacedModules; r.covered = root.covered();
                   r.opened = root.requested(["network", "battery", "audio"]); }
        ''', layout='{"left": [["audio"], ["network", "battery"], ["wide"]], "center": [["quicksettings"]]}',
            widths='({"audio": 200, "network": 300, "wide": 440})')
        self.assertEqual(results["shown"], ["audio", "quicksettings"])
        self.assertEqual(results["replaced"], [])
        self.assertEqual(results["covered"], ["battery", "network"])
        # One panel for each request, the visible audio module by itself.
        self.assertEqual(results["opened"], ["network", "battery", "audio"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_module_in_the_tray_opens_once_and_keeps_a_way_without_it(self):
        results = self.probe('''
            r => { root.overflow = ["network"];
                   root.setLayout({left: [["network"]], right: [["tray"], ["quicksettings"]]}); },
            r => { r.covered = root.covered(); r.tray = root.requested(["network"]);
                   root.setLayout({left: [["network"]], right: [["quicksettings"]]}); },
            r => { r.shown = root.state().shown; r.without = root.requested(["network"]); }
        ''')
        self.assertIn("network", results["covered"])
        self.assertEqual(results["tray"], ["network"])
        self.assertEqual(results["shown"], ["quicksettings"])
        self.assertEqual(results["without"], ["network"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_replaced_module_still_opens_its_panel_from_the_button(self):
        results = self.probe('''
            r => { r.covered = root.covered();
                   r.hidden = root.requested(["audio", "battery", "network"]); root.replace([]); },
            r => { r.uncovered = root.covered(); r.shown = root.requested(["audio"]); }
        ''')
        self.assertEqual(results["covered"], ["audio", "battery", "network"])
        self.assertEqual(results["uncovered"], [])
        self.assertEqual(results["hidden"], ["audio", "battery", "network"])
        # Shown again, the module opens its own panel: once, not once more from the button.
        self.assertEqual(results["shown"], ["audio"])


if __name__ == "__main__":
    unittest.main()
