"""Bar modules moved behind the tray chevron: configuration, command line, bar and panel."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SHELL = ROOT / "shell"
QS = shutil.which("quickshell") or shutil.which("qs")
CLI = runpy.run_path(str(ROOT / "bin/swayshellctl"))
GLOBALS = CLI["publish"].__globals__
ConfigError = CLI["ConfigError"]
validate_config = CLI["validate_config"]
from swayshell.config import remove_module_references  # noqa: E402 - the CLI run puts lib on sys.path
from swayshell.manifest import discover  # noqa: E402
from swayshell.resolve import resolve  # noqa: E402
sys.path.insert(0, str(ROOT))
from tests.unit.probe_process import run_in_group  # noqa: E402


def defaults():
    return validate_config(json.loads((ROOT / "config/config.default.json").read_text(encoding="utf-8")))


class OverflowConfigTests(unittest.TestCase):
    def test_default_is_empty_and_ids_are_validated(self):
        self.assertEqual(defaults()["bar"]["overflow"], [])
        self.assertEqual(validate_config({}, defaults())["bar"]["overflow"], [])
        accepted = validate_config({"bar": {"overflow": ["clock", "battery"]}}, defaults())
        self.assertEqual(accepted["bar"]["overflow"], ["clock", "battery"])
        for value in ("clock", ["clock", "clock"], ["tray"], [["clock"]], ["No Such"]):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                validate_config({"bar": {"overflow": value}}, defaults())

    def test_the_list_is_bounded(self):
        with self.assertRaises(ConfigError):
            validate_config({"bar": {"overflow": [f"m{number}" for number in range(65)]}}, defaults())

    def test_removing_a_module_forgets_it(self):
        cleaned = remove_module_references({"bar": {"overflow": ["clock", "extra"]}}, ["extra"])
        self.assertEqual(cleaned, {"bar": {"overflow": ["clock"]}})

    def test_unlisted_chevron_closes_the_modules_before_quick_settings(self):
        manifests, errors = discover(SHELL / "modules", official_roots=(SHELL / "modules",))
        config = validate_config({"modules": {"tray": {"enabled": True}, "quicksettings": {"enabled": True}}},
                                 defaults())
        runtime, _ = resolve(config, manifests, errors, {})
        order = [key for island in runtime["layout"]["right"] for key in island]
        self.assertEqual(order[-2:], ["tray", "quicksettings"])


class OverflowCommandTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.env = {"XDG_STATE_HOME": str(self.root / "state"), "XDG_CONFIG_HOME": str(self.root / "config")}
        self.path = self.root / "config/swayshell/config.json"

    def run_cli(self, *args):
        output, self.err = StringIO(), StringIO()
        with patch.dict(os.environ, self.env, clear=True), patch("sys.argv", ["swayshellctl", *args]), \
                patch.dict(GLOBALS, service_active=lambda: False, revision=lambda *a: None,
                           package_installed=lambda _: False), \
                patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)), \
                redirect_stdout(output), redirect_stderr(self.err):
            try:
                code = CLI["main"]()
            except (ConfigError, SystemExit) as error:
                self.err.write(str(error))
                code = error.code if isinstance(error, SystemExit) and error.code else 1
        return code, output.getvalue()

    def config(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def listed(self):
        code, output = self.run_cli("overflow", "list")
        self.assertEqual(code, 0, self.err.getvalue())
        return output.split()

    def test_add_list_and_remove(self):
        self.assertEqual(self.listed(), [])
        for module_id in ("clock", "battery", "clock"):
            self.assertEqual(self.run_cli("overflow", "add", module_id)[0], 0, self.err.getvalue())
        self.assertEqual(self.listed(), ["clock", "battery"])
        self.assertIs(self.config()["modules"]["tray"]["enabled"], True)
        runtime = json.loads((self.root / "state/swayshell/resolved.json").read_text(encoding="utf-8"))
        self.assertEqual(runtime["bar"]["overflow"], ["clock", "battery"])
        self.assertIn("tray", runtime["modules"])
        # The module keeps its position, so taking it out puts it back where it was.
        self.assertIn(["clock"], runtime["layout"]["center"])

        for _ in range(2):
            self.assertEqual(self.run_cli("overflow", "remove", "clock")[0], 0, self.err.getvalue())
        self.assertEqual(self.listed(), ["battery"])
        self.assertEqual(self.run_cli("overflow", "remove", "battery")[0], 0, self.err.getvalue())
        self.assertNotIn("overflow", self.config().get("bar", {}))

    def test_tray_and_unknown_modules_are_rejected(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"version": 1, "bar": {"overflow": ["gone"]}}), encoding="utf-8")
        original = self.path.read_bytes()
        for operation, module_id in (("add", "tray"), ("add", "gone"), ("add", "nothing"), ("remove", "nothing")):
            with self.subTest(operation=operation, module_id=module_id):
                self.assertNotEqual(self.run_cli("overflow", operation, module_id)[0], 0)
                self.assertEqual(self.path.read_bytes(), original)
        # A module that no longer exists can still be taken out.
        self.assertEqual(self.run_cli("overflow", "remove", "gone")[0], 0, self.err.getvalue())
        self.assertEqual(self.listed(), [])

    def test_bar_arrangements_and_settings_keep_the_list(self):
        self.assertEqual(self.run_cli("overflow", "add", "battery")[0], 0, self.err.getvalue())
        self.assertEqual(self.run_cli("eleven-layout", "apply")[0], 0, self.err.getvalue())
        code, output = self.run_cli("list", "--settings")
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(json.loads(output)["bar"]["overflow"], ["battery"])


class OverflowShellTests(unittest.TestCase):
    def probe(self, template):
        """Run a probe against a private copy of the tray module and a minimal bar module."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "overflow shell"
            root.mkdir()
            for name in ("i18n", "themes"):
                (root.parent / name).symlink_to(ROOT / name, target_is_directory=True)
            for name in ("core", "ui"):
                (root / name).symlink_to(SHELL / name, target_is_directory=True)
            shutil.copytree(SHELL / "modules/tray", root / "modules/tray")
            (root / "modules/fake").mkdir()
            (root / "modules/fake/Widget.qml").write_text(FAKE_WIDGET, encoding="utf-8")
            shell = root / "shell.qml"
            shell.write_text(template, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory,
                   "DBUS_SESSION_BUS_ADDRESS": "unix:path=" + str(root / "no-bus")}
            for name in ("WAYLAND_DISPLAY", "SWAYSOCK", "I3SOCK"):
                env.pop(name, None)
            result = run_in_group(
                [QS, "-p", str(shell), "--no-color"], env=env, timeout=20,
            )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        for error in ("WARN scene", "ReferenceError", "TypeError", "Binding loop", "Cannot assign",
                      "Unable to assign", "invalid context"):
            self.assertNotIn(error, output)
        payload = next((line.split("OVERFLOW ", 1)[1] for line in output.splitlines() if "OVERFLOW " in line), None)
        self.assertIsNotNone(payload, output)
        checks = json.loads(payload)
        self.assertEqual([name for name, passed in checks.items() if not passed], [], checks)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_module_leaves_the_bar_and_shows_in_the_panel(self):
        self.probe(PANEL_PROBE)


FAKE_WIDGET = """
import qs.core

BarModule {
    icon: "*"
    tooltip: "Fake"
}
"""

PANEL_PROBE = """
import QtQuick
import QtTest
import Quickshell
import qs.core
import "core/Resolved.js" as Resolved
import "modules/tray" as Tray
ShellRoot {
    id: root
    property var log: []
    property int step: 0
    property var checks: ({})
    property var deferred: []
    // A typed object property is cleared when its object is destroyed; a reference kept in a list is not.
    Component { id: watcher; QtObject { property QtObject target: null } }
    function watch(objects) { return objects.map(object => watcher.createObject(root, {target: object})); }
    function took(entries) {
        const same = JSON.stringify(root.log) === JSON.stringify(entries);
        if (!same) console.log("LOG " + JSON.stringify(root.log));
        root.log = [];
        return same;
    }
    function find(parent, name) {
        if (!parent) return null;
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    function get(name) { return find(loader.item, name); }
    function focused(name) {
        for (let item = window.activeFocusItem; item; item = item.parent)
            if (item.objectName === name) return true;
        return false;
    }
    function entry(id) {
        return {id: id, name: id, settings: {}, panel: "panel", external: false, trusted: false,
                widget: String(Qt.resolvedUrl("modules/fake/Widget.qml"))};
    }

    QtObject {
        id: fake
        property var items: []
        property bool attention: false
        property int depth: 0
        property var entries: []
        property string menuTitle: ""
        function itemName(item) { return item.name; }
        function iconSource(item) { return ""; }
        function toggleKind(entry) { return ""; }
        function activate(item) { return false; }
        function closeMenu() { depth = 0; }
    }

    property var services: ({tray: fake, overflow: [entry("alpha"), entry("beta")],
                             openModule: (id, output) => { root.log = root.log.concat([id + "@" + output]); }})

    Window {
        id: window
        visible: true; width: 400; height: 500
        TestCase { id: input; when: false }
        Loader {
            id: loader
            width: item?.implicitWidth ?? 0
            height: item?.implicitHeight ?? 0
            sourceComponent: Tray.Panel {
                settings: ({}); screen: ({name: "TEST"}); services: root.services
            }
        }
        Tray.Widget {
            id: chevron
            y: 450
            width: implicitWidth; height: implicitHeight
            settings: ({}); screen: ({name: "TEST"}); hasPanel: true
            services: ({tray: fake, overflow: []})
        }
    }

    property var steps: [
        () => window.requestActivate(),
        () => {
            const runtime = {bar: {overflow: ["alpha", "missing", "tray"]},
                             modules: {tray: {id: "tray"}, alpha: {id: "alpha"}, beta: {id: "beta"}}};
            const hidden = Resolved.overflowIds(runtime);
            checks.hiddenIds = JSON.stringify(hidden) === JSON.stringify(["alpha"]);
            checks.leavesTheBar = JSON.stringify(Resolved.barIslands([["alpha"], ["beta", "tray"]], hidden))
                === JSON.stringify([["beta", "tray"]]);
            delete runtime.modules.tray;
            checks.staysWithoutChevron = Resolved.overflowIds(runtime).length === 0;

            checks.chevronHidden = !chevron.available;
            chevron.services = {tray: fake, overflow: [entry("alpha")]};
            checks.chevronForModules = chevron.available;

            checks.inPanel = get("trayOverflow").visible && get("trayModule-alpha").visible
                && get("trayModule-beta").visible && !get("trayEmpty").visible;
            checks.firstFocused = focused("trayModule-alpha");
            input.keyClick(Qt.Key_Return);
        },
        () => {
            checks.returnOpens = took(["alpha@TEST"]);
            input.keyClick(Qt.Key_Right);
            checks.arrowRight = focused("trayModule-beta");
            input.keyClick(Qt.Key_Enter);
            checks.keypadEnterOpens = took(["beta@TEST"]);
            input.keyClick(Qt.Key_Left);
            checks.arrowLeft = focused("trayModule-alpha");
            input.keyClick(Qt.Key_Tab);
            checks.tab = focused("trayModule-beta");
            const item = get("trayModule-alpha");
            input.mouseClick(item, item.width / 2, item.height / 2);
            checks.clickOpens = took(["alpha@TEST"]);
            fake.items = [{name: "Mail"}];
        },
        () => {
            get("trayItem-0").forceActiveFocus(Qt.TabFocusReason);
            input.keyClick(Qt.Key_Down);
            checks.fromIcons = focused("trayModule-alpha");
            input.keyClick(Qt.Key_Up);
            checks.backToIcons = focused("trayItem-0");
        },
        () => {
            // Closed with modules inside and both deferred focus calls pending: restoreFocus (new icons,
            // and the menu the panel closes on its way out) and focusFirstModule (a module that hides).
            const module = get("trayModule-beta");
            fake.depth = 1;
            fake.items = [];
            module.widget.available = false;
            checks.moduleHides = !module.wanted;
            const repeater = Array.from(module.parent.children).find(child => child.focusLater !== undefined);
            const timers = [loader.item.restoreFocusLater, repeater?.focusLater ?? null];
            checks.bothPending = timers.every(timer => timer !== null && timer.running);
            root.deferred = root.watch(timers.filter(timer => timer !== null));
            loader.active = false;
        },
        // One more turn: a call that outlived the panel would have failed by now.
        () => {
            checks.deferredDestroyed = root.deferred.length === 2
                && root.deferred.every(watch => watch.target === null);
            checks.panelClosed = loader.item === null;
            checks.menuClosed = fake.depth === 0;
        }
    ]

    Timer {
        interval: 200; running: true; repeat: true
        onTriggered: {
            root.steps[root.step++]();
            if (root.step === root.steps.length) {
                console.log("OVERFLOW " + JSON.stringify(root.checks));
                Qt.quit();
            }
        }
    }
}
"""


if __name__ == "__main__":
    unittest.main()
