"""The bar hides the loose modules whose icon the quick settings button already shows (issue #222)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import quiet_since_last_mark, run_in_group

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

# The services of the status button, as the shell hands them to it: every loose module is on, so that no real
# service starts. What the tray keeps (`overflow`) is what the button stands in for.
STATUS_MOCKS = '''
    QtObject {
        id: mockNetwork
        property bool moduleEnabled: true
        property bool available: true
        property bool hasWifi: true
        property string icon: "N"
        property string status: "Home"
        property string error: ""
    }
    QtObject {
        id: mockBluetooth
        property bool available: true
        property bool known: true
        property bool stale: false
        property bool powered: true
    }
    QtObject {
        id: mockNightlight
        property bool available: false
        property bool active: false
        function check() {}
    }
    QtObject {
        id: mockAudio
        property bool available: true
        property bool sinkReady: true
        property string icon: "A"
        property int percentage: 40
    }
    QtObject {
        id: mockBattery
        property bool available: true
        property int percent: 50
        property var entries: []
        property var settings: ({})
    }
'''
STATUS_SERVICES = ("({network: mockNetwork, bluetooth: mockBluetooth, nightlight: mockNightlight, audio: mockAudio, "
                   "battery: mockBattery, overflow: root.overflow.map(id => ({id: id}))})")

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
        onStandInsChanged: root.standChanges++
'''


class ReplacedModulesTests(unittest.TestCase):
    """Runs the real Section and ModuleHost of the bar, in an offscreen window."""

    def probe(self, steps: str, width: int = 1000, layout: str = "", widths: str = "({})",
              real: bool = False, overflow: str = "[]") -> dict:
        """`real` puts the quick settings button of the shell where the stand-in is, with mock services."""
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
    property var services: %SERVICES%
    property var widths: ({})
    property var overflow: %OVERFLOW%
    property int changes: 0
    property int standChanges: 0
    // The length of the bar: a step can change it to see what the bar answers on a narrower one.
    property int barWidth: %WIDTH%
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
                        widget: Qt.resolvedUrl(id === "quicksettings" ? "%BUTTON%" : "Plain.qml")};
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
    // The narrowest bar a module still fits in, with the widths its buttons have now (as the bar measures it).
    function narrowestFit(id) {
        const named = {left: leftSection, "center-left": centerLeftSection, center: centerSection,
                       "center-right": centerRightSection, right: rightSection};
        const widths = {};
        const groups = {};
        for (const name of DragModel.sections())
            groups[name] = named[name].islandItems.map(island => island.hosts(false).map(host => {
                widths[host.entry.id] = host.implicitWidth;
                return host.entry.id;
            }));
        for (let width = 1000; width > 0; width--) {
            const fitted = DragModel.fittedBar(groups, widths, {width: width, spacing: Theme.scaled(Theme.spacing),
                padding: Theme.barPadding, controlSpacing: Theme.barControlSpacing,
                islandSpacing: Theme.flatBar ? 0 : Theme.barPadding});
            if (!Object.values(fitted).some(section => section.ids.includes(id)))
                return width + 1;
        }
        return 0;
    }
    function buttonWidth() {
        return root.hosts().find(host => host.entry.id === "quicksettings").implicitWidth;
    }
    function covered() {
        return root.standsInFor("quicksettings", "TEST").sort();
    }
    // Whether what the last step set going is over: every widget is created (a module loads asynchronously
    // and has no width until it has) and the bar has run its own deferred calls. A step reads the bar only
    // then, not after a wait that a loaded machine overruns.
    function settled() {
        return root.hosts().every(host => !host.loading) && !shownLater.running && !replacedLater.running;
    }
%STANDS_IN%
%MOCKS%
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
        width: vertical ? 26 : root.barWidth
        height: vertical ? %WIDTH% : 26
''' + visibility + WATCH + sections + '''
    }

    Component.onCompleted: {
        // Separate islands, so that an emptied one can be told apart.
        Theme.barLook = "catppuccin";
        root.widths = %WIDTHS%;
        root.setLayout(%LAYOUT%);
        // The first mark: the shell is up and the modules start loading.
        Quickshell.execDetached(["/usr/bin/touch", Quickshell.env("REPLACED_FIXTURE") + "/step-begin"]);
    }

    Timer {
        interval: 150
        running: true
        repeat: true
        property int step: 0
        property var results: ({})
        // Since when the current step waits (ms): it only serves to say, once and before the outer limit runs
        // out, which step is waiting and which modules are still loading. Time and not turns of the timer:
        // on a loaded machine the turns stretch and the notice would come late.
        property double since: Date.now()
        property bool told: false
        // How many modules were loading at the last turn: each new number is one mark of progress, so that
        // the first step (start and load of the modules) is not cut off at a fixed time while it moves. The
        // marks are named by the step and the number (loading-STEP-N, N from 0 to the number of modules), so
        // that a reload in a later step, with a number already seen in an earlier one, is progress too. A
        // step adds at most one more than the hosts, and a case that hangs adds no more.
        property int loadingSeen: -1
        onTriggered: {
            const loading = root.hosts().filter(host => host.loading);
            if (loading.length !== loadingSeen) {
                loadingSeen = loading.length;
                Quickshell.execDetached(["/usr/bin/touch",
                                         Quickshell.env("REPLACED_FIXTURE") + "/loading-" + step + "-" + loadingSeen]);
            }
            if (!root.settled()) {
                if (!told && Date.now() - since > 5000) {
                    told = true;
                    const missing = [];
                    if (loading.length > 0)
                        missing.push("loading " + loading.map(host => host.entry.id).join(","));
                    if (shownLater.running || replacedLater.running)
                        missing.push("deferred calls of the bar");
                    console.log("REPLACED_WAITING step " + step + ": " + missing.join("; "));
                }
                return;
            }
            since = Date.now();
            told = false;
            const steps = [%STEPS%];
            steps[step](results);
            step++;
            // One mark per step met: what the test counts as progress, so that a loaded machine that is still
            // moving is not cut off and only a step that is never met ends the run.
            Quickshell.execDetached(["/usr/bin/touch", Quickshell.env("REPLACED_FIXTURE") + "/step-" + step]);
            if (step === steps.length) {
                console.log("RESULT " + JSON.stringify(results));
                Qt.quit();
            }
        }
    }
''' + section
        fixture = (fixture.replace("%WIDTH%", str(width)).replace("%LAYOUT%", layout)
                   .replace("%WIDTHS%", widths).replace("%STEPS%", steps)
                   .replace("%STANDS_IN%", stands_in).replace("%OVERFLOW%", overflow)
                   .replace("%MOCKS%", STATUS_MOCKS if real else "")
                   .replace("%SERVICES%", STATUS_SERVICES if real else '({replaced: ["network", "audio", "battery"]})'))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            for name in ("core", "ui"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            if real:
                # The module is loaded as test_quicksettings does: a private copy of its directory (not a
                # link to the one of the tree) next to the linked core and ui, so that its own qmldir and
                # its relative imports resolve from the fixture. Its brightness tool is one that is not
                # there, so that nothing of this machine is run.
                module = root / "modules/quicksettings"
                shutil.copytree(ROOT / "shell/modules/quicksettings", module)
                backlight = module / "Backlight.qml"
                backlight.write_text(backlight.read_text(encoding="utf-8").replace(
                    '"/usr/bin/brightnessctl"', json.dumps(str(root / "brightnessctl-absent"))), encoding="utf-8")
                # The shell loads each widget by a file:// URL (the manifest gives path.as_uri()), and Qt then
                # sees the sibling types of the directory. A relative path would be served by Quickshell's
                # virtual qs:@ system, which only sees the types of the qmldir ("ElevenStatusIcons is not a
                # type"): the button is loaded here as the shell does.
                button = (module / "Widget.qml").as_uri()
            else:
                button = "Button.qml"
            fixture = fixture.replace("%BUTTON%", button)
            (root / "Button.qml").write_text(BUTTON, encoding="utf-8")
            (root / "Plain.qml").write_text(PLAIN, encoding="utf-8")
            (root / "shell.qml").write_text(fixture, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory,
                   "REPLACED_FIXTURE": directory}
            env.pop("WAYLAND_DISPLAY", None)
            try:
                # The 20 s are without progress, not for the whole run: with other tests at the same time each
                # step takes longer, and only a run that stops ends it (ceiling: 120 s). Progress is the start
                # (step-begin), each new number of modules loading (loading-STEP-N, so a reload in a later
                # step counts) and each step met (step-N): the first step, the load of the modules, leaves marks too.
                result = run_in_group([QS, "-p", str(root / "shell.qml"), "--no-color"], env=env, timeout=20,
                                      progress=lambda: len(list(Path(directory).glob("step-*")))
                                      + len(list(Path(directory).glob("loading-*"))))
            except subprocess.TimeoutExpired as error:
                # The exception carries the output: REPLACED_WAITING says which step waited and what was missing.
                # Its lines are taken from the whole output, so they show even if it is long.
                whole = f"{error.stdout or ''}{error.stderr or ''}"
                waiting = "\n".join(line for line in whole.splitlines() if "REPLACED_WAITING" in line)
                # The time since the last mark and the whole run travel with the failure: a test can then check
                # that the cut came from not progressing, not from a clock limit that a loaded machine moves.
                failure = AssertionError(f"The probe was cut off without meeting a step:\n{whole}\n{waiting}")
                failure.spent = error.timeout
                failure.quiet = quiet_since_last_mark(directory, ("step-*", "loading-*"), error.timeout)
                raise failure from None
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        # The last three are what Qt and the bar say when a module does not load: the width then measured is
        # the one of the warning, not of the module, and it would look like a fault of the module's layout.
        # All the steps run before the RESULT line; the warnings Qt prints after it come from the engine being
        # torn down by Qt.quit(), so only what precedes it is checked (the whole output if there is no line).
        # stderr is checked whole: it is a separate stream, so splitting the joined text would leave whatever qs
        # writes there after the RESULT line unchecked.
        checked = result.stdout.split("RESULT ", 1)[0] + result.stderr
        for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign",
                      "is not a type", "Error loading", "Error al cargar"):
            self.assertNotIn(error, checked)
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
    def test_a_step_that_is_never_met_ends_the_probe_saying_what_it_waited_for(self):
        # The probe is cut off after 20 s without progress, and the failure says which step waited and what was
        # missing. Here a deferred call of the bar never ends, so the next step is never met. The cut is checked
        # from the last mark of the run (a step-* or loading-* file), not from a clock limit of the whole test:
        # on a loaded machine the start takes as long as it takes, but the cut still comes about 20 s after
        # the last thing the probe did, and before the ceiling of the run (120 s).
        with self.assertRaises(AssertionError) as caught:
            self.probe("r => { shownLater.interval = 600000; shownLater.restart(); }, r => {}")
        message = str(caught.exception)
        self.assertIn("The probe was cut off without meeting a step", message)
        self.assertIn("REPLACED_WAITING step 1: deferred calls of the bar", message)
        self.assertGreaterEqual(caught.exception.quiet, 19)
        self.assertLess(caught.exception.quiet, 20 + 40)
        self.assertLess(caught.exception.spent, 120)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_replaces_that_is_not_a_list_hides_nothing_and_the_bar_keeps_working(self):
        # An external module can declare anything in replaces: the bar must go on deciding.
        for value in ('"audio"', "null", "5", "true", "({length: 1})"):
            with self.subTest(value=value):
                results = self.probe('''
                    r => { root.replace(%s); },
                    r => { r.invalid = root.state().shown; root.replace(["audio"]); },
                    r => { r.valid = root.state().shown; }
                '''.replace("%s", value))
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
            ''', layout=layout, widths=f'({{"wide": {wide}}})')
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

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_eleven_and_crystal_group_the_displays_in_the_status_button(self):
        for theme in ("eleven", "crystalshell"):
            with self.subTest(theme=theme):
                results = self.probe(f'''
                    r => {{ Theme.themeName = "{theme}";
                           root.services = Object.assign({{}}, root.services, {{displayEnabled: true}}); }},
                    r => {{ r.covered = root.covered(); r.shown = root.state().shown;
                           r.opened = root.requested(["display"]);
                           root.overflow = ["quicksettings"];
                           root.setLayout({{left: [["display"]], right: [["tray"], ["quicksettings"]]}}); }},
                    r => {{ r.tray = {{covered: root.covered(), shown: root.state().shown}}; }}
                ''', layout='{"left": [["display"]], "right": [["quicksettings"]]}', real=True)
                # Its own button is hidden and its panel still opens, once, from the status button.
                self.assertEqual(results["covered"], ["audio", "battery", "bluetooth", "display", "network"])
                self.assertEqual(results["shown"], ["quicksettings"])
                self.assertEqual(results["opened"], ["display"])
                # With the status button in the tray, the displays button is back on the bar.
                self.assertEqual(results["tray"]["covered"], [])
                self.assertIn("display", results["tray"]["shown"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_without_a_battery_eleven_and_crystal_open_the_profiles_when_its_button_does_not_fit(self):
        # The status button has no battery icon then, so it hides nothing of the battery module; but its
        # panel is the way to the power profiles when the bar has no room for that module's button.
        for theme in ("eleven", "crystalshell"):
            with self.subTest(theme=theme):
                results = self.probe(f'''
                    r => {{ Theme.themeName = "{theme}";mockBattery.available = false; mockBattery.percent = 0; }},
                    r => {{ r.tiles = root.hosts().find(host => host.entry.id === "quicksettings").widget.tiles;
                           r.fits = {{shown: root.state().shown, covered: root.covered()}};
                           root.barWidth = 600; }},
                    r => {{ r.narrow = {{shown: root.state().shown, covered: root.covered(),
                                        replaced: bar.replacedModules}};
                           r.opened = root.requested(["battery"]); }}
                ''', layout='{"left": [["battery"]], "right": [["quicksettings"]]}',
                    widths='({"battery": 400})', real=True)
                self.assertTrue(results["tiles"])
                # On the bar, its button stays and the status button does not stand in for it.
                self.assertEqual(results["fits"]["shown"], ["battery", "quicksettings"])
                self.assertNotIn("battery", results["fits"]["covered"])
                self.assertEqual(results["narrow"]["shown"], ["quicksettings"])
                self.assertIn("battery", results["narrow"]["covered"])
                self.assertNotIn("battery", results["narrow"]["replaced"])
                self.assertEqual(results["opened"], ["battery"])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_the_status_button_keeps_its_width_whatever_the_bar_answers_on_a_narrow_bar(self):
        # The real button of a classic theme, standing in for what the tray keeps. Its width is the one of
        # its icons from the start: were it narrow until the bar gives it modules, it would fit a bar that
        # the wide one does not, and the bar would take them back and shrink it again, over and over.
        results = self.probe('''
            r => {},
            r => { r.fit =root.narrowestFit("quicksettings"); r.wide = root.buttonWidth();
                   root.barWidth = r.fit; },
            r => { r.atFit = {covered: root.covered(), shown: root.state().shown, width: root.buttonWidth()};
                   root.barWidth = r.fit - 1; },
            r => { root.standChanges = 0; },
            r => { r.narrow = {covered: root.covered(), shown: root.state().shown, width: root.buttonWidth(),
                               changes: root.standChanges}; }
        ''', layout='{"left": [["network"], ["bluetooth"], ["audio"]], "right": [["tray"], ["quicksettings"]]}',
                              real=True, overflow='["network", "bluetooth", "audio"]')
        # The button has the width of its icons from the start (never less than the 44 of a bare one).
        self.assertGreaterEqual(results["wide"], 44)
        self.assertGreater(results["fit"], 0)
        self.assertEqual(results["atFit"]["covered"], ["audio", "bluetooth", "network"])
        self.assertIn("quicksettings", results["atFit"]["shown"])
        # One pixel less and the button does not fit: the bar settles on that, with the same width for it.
        self.assertNotIn("quicksettings", results["narrow"]["shown"])
        self.assertEqual(results["narrow"]["covered"], [])
        self.assertEqual(results["narrow"]["changes"], 0)
        self.assertEqual(results["atFit"]["width"], results["wide"])
        self.assertEqual(results["narrow"]["width"], results["wide"])


if __name__ == "__main__":
    unittest.main()
