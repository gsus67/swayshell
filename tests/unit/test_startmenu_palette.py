"""The centred search palette of the Crystal theme."""

import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

CLI = runpy.run_path(str(ROOT / "bin/swayshellctl"))
from tests.unit.probe_process import run_in_group


class SearchPaletteTests(unittest.TestCase):
    def test_shell_command_only_opens_the_palette_in_crystal(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        handler = shell[shell.index("function toggleSearch()"):shell.index("function firstSteps()")]
        self.assertIn("sessionLockScreen.locked || !Theme.crystal", handler)
        host = (ROOT / "shell/core/PanelHost.qml").read_text(encoding="utf-8")
        self.assertIn("panelItem?.searchPalette === true", host)

    def test_the_panel_does_not_declare_a_member_called_palette(self):
        # `palette` belongs to Qt Quick Controls: declaring it prints "Member palette ... overrides" at start.
        declaration = re.compile(r"^\s*(?:readonly\s+)?property\s+\w+\s+palette\s*:", re.MULTILINE)
        for path in ("shell/modules/startmenu/Panel.qml", "shell/modules/quicksettings/Panel.qml"):
            with self.subTest(path=path):
                self.assertIsNone(declaration.search((ROOT / path).read_text(encoding="utf-8")))
        panel = (ROOT / "shell/modules/startmenu/Panel.qml").read_text(encoding="utf-8")
        self.assertIn("property bool searchPalette: false", panel)
        for path in ("shell/shell.qml", "shell/core/PanelHost.qml", "shell/modules/startmenu/Panel.qml"):
            with self.subTest(path=path):
                self.assertNotRegex((ROOT / path).read_text(encoding="utf-8"),
                                    r"(?:panelItem\??|panel)\.palette\b")

    def test_search_outside_crystal_returns_silently_before_opening_anything(self):
        # Pins the current behaviour: `toggleSearch` stays void (no answer for the CLI) and its guard
        # returns before the Start panel is opened or closed.
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        start = shell.index("function toggleSearch()")
        handler = shell[start:shell.index("function firstSteps()")]
        self.assertTrue(handler.startswith("function toggleSearch(): void {"), handler[:60])
        guard = "if (sessionLockScreen.locked || !Theme.crystal)\n                return;\n"
        self.assertIn(guard, handler)
        before_guard = handler[:handler.index(guard)]
        for action in ("open(", "close(", "openPalette(", "return true", "return false"):
            self.assertNotIn(action, before_guard)
        after_guard = handler[handler.index(guard) + len(guard):]
        self.assertNotIn("return true", after_guard)
        self.assertNotIn("return false", after_guard)

    def run_cli(self, action, stdout):
        """Run the real CLI with one answer from the shell's IPC; return its exit code and the IPC call."""
        answer = subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {"XDG_CONFIG_HOME": directory}, clear=True))
            stack.enter_context(patch("sys.argv", ["swayshellctl", action]))
            stack.enter_context(patch("shutil.which", return_value="/usr/bin/quickshell"))
            runner = stack.enter_context(patch("subprocess.run", return_value=answer))
            stack.enter_context(redirect_stdout(StringIO()))
            stack.enter_context(redirect_stderr(StringIO()))
            try:
                code = CLI["main"]()
            except (CLI["ConfigError"], SystemExit) as error:
                code = error.code if isinstance(error, SystemExit) else 1
        return code, runner.call_args_list

    def test_cli_counts_any_answer_as_done_for_search_unlike_task_view(self):
        # `toggleSearch` is void, so whatever the shell answers means it ran; `toggleTaskView` answers
        # false when the view is not available, and that must reach the user as a failure.
        for action, method in (("search", "toggleSearch"), ("task-view", "toggleTaskView")):
            for answer in ("", "true\n", "false\n"):
                with self.subTest(action=action, answer=answer):
                    code, calls = self.run_cli(action, answer)
                    self.assertEqual(len(calls), 1)
                    command = calls[0].args[0]
                    self.assertEqual(command[-3:], ["call", "swayshell", method])
                    self.assertEqual(code, 1 if (action == "task-view" and answer == "false\n") else 0)

    def test_managed_shortcut_is_free_in_the_base_config(self):
        base = (ROOT / "config/sway-base.conf").read_text(encoding="utf-8")
        bound = [line for line in base.splitlines() if line.startswith("bindsym $mod+p ")]
        self.assertEqual(bound, ["bindsym $mod+p exec --no-startup-id ~/.local/bin/swayshell-keys search"])

    def run_probe(self, source, marker):
        """Run a QML probe in a throwaway session tree and return its log."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = root / "shell"
            session.mkdir()
            for name in ("core", "ui", "modules", "icons"):
                (session / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("i18n", "themes", "bin", "lib"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            (session / "shell.qml").write_text(source, encoding="utf-8")
            # The probes wait for installed applications; a bare system may have none.
            applications = root / "data" / "applications"
            applications.mkdir(parents=True)
            for name in ("editor", "files"):
                (applications / f"swayshell-probe-{name}.desktop").write_text(
                    f"[Desktop Entry]\nType=Application\nName=Probe {name}\nExec=/usr/bin/true\n", encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": str(root / "config"),
                   "XDG_STATE_HOME": str(root / "state"), "XDG_DATA_HOME": str(root / "data")}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(session / "shell.qml"), "--no-color"],
                timeout=15, env=env)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn(marker, output)
        self.assertNotIn("TypeError", output)
        self.assertNotIn("ReferenceError", output)
        return output

    @unittest.skipUnless(QS, "Quickshell requerido")
    def test_live_palette_searches_calculates_launches_and_closes(self):
        output = self.run_probe(PROBE, "PALETTE_OK")
        # This probe has no appearance service: its watcher must stay unconnected.
        self.assertNotIn("onRunningChanged", output)
        # Loading the real Start panel prints "Member palette ... overrides" if it redeclares the Qt
        # Quick Controls `palette`; this catches it at run time (the quicksettings panel is only
        # covered by the source check above, because it needs services this probe does not mock).
        self.assertNotRegex(output, re.compile(r"Member\s+\W?palette\W?.*overrid", re.IGNORECASE))

    @unittest.skipUnless(QS, "Quickshell requerido")
    def test_palette_keeps_row_sizes_and_the_normal_menu_scales_them(self):
        # With the palette open the rows never shrink, even where the full root would not fit.
        self.run_probe(SCALE_PROBE, "SCALE_OK")

    @unittest.skipUnless(QS, "Quickshell requerido")
    def test_closing_the_menu_with_its_deferred_calls_pending_fails_nothing(self):
        # searchFocusLater (the theme changes the home style) and defaultsLater are Timer children of the
        # panel: the panel goes away in the same turn that starts them (issue #267) and nothing may fail.
        output = self.run_probe(CLOSE_PROBE, "CLOSE_OK ")
        self.assertGreaterEqual(int(re.search(r"CLOSE_OK (\d+)", output).group(1)), 2)

    @unittest.skipUnless(QS, "Quickshell requerido")
    def test_second_search_toggle_closes_the_palette(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        start = shell.index("function toggleSearch(): void {")
        handler = shell[start:shell.index("function firstSteps()", start)]
        output = self.run_probe(TOGGLE_PROBE.replace("__HANDLER__", handler), "TOGGLE_RESULT ")
        log = json.loads(re.search(r"TOGGLE_RESULT (\[.*\])", output).group(1))
        base = {"opened": [], "closes": 0, "palettes": 0, "isOpen": False, "id": "", "searchPalette": False}

        def expected(**changes):
            return {**base, **changes}
        self.assertEqual([entry["label"] for entry in log], [
            "locked", "not_crystal", "opens", "closes", "reopens", "plain_start_menu", "other_panel"])
        self.assertEqual([entry["crystal"] for entry in log], [True, False, True, True, True, True, True])
        for entry, changes in zip(log, [
            {},
            {},
            {"opened": ["startmenu"], "palettes": 1, "isOpen": True, "id": "startmenu", "searchPalette": True},
            {"opened": ["startmenu"], "palettes": 1, "closes": 1},
            {"opened": ["startmenu"] * 2, "palettes": 2, "closes": 1, "isOpen": True, "id": "startmenu",
             "searchPalette": True},
            # The Start panel is open but not as a palette: it turns into one instead of closing.
            {"opened": ["startmenu"] * 2, "palettes": 3, "closes": 1, "isOpen": True, "id": "startmenu",
             "searchPalette": True},
            # Another panel with a palette-like item is replaced, never closed.
            {"opened": ["startmenu"] * 3, "palettes": 4, "closes": 1, "isOpen": True, "id": "startmenu",
             "searchPalette": True},
        ]):
            with self.subTest(entry["label"]):
                self.assertEqual({key: entry[key] for key in base}, expected(**changes))

    @unittest.skipUnless(QS, "Quickshell requerido")
    def test_search_field_accessible_name_follows_the_page_and_the_palette(self):
        panel = (ROOT / "shell/modules/startmenu/Panel.qml").read_text(encoding="utf-8")
        start = panel.index('Accessible.name: panel.page === "wallpaper-file"')
        field = panel.rindex("id: search\n", 0, start)
        self.assertNotIn("TextInput {", panel[field:start])
        self.assertIn("TextInput {", panel[field - 40:field])
        expression = panel[start + len("Accessible.name:"):panel.index("onTextChanged:", start)].strip()
        output = self.run_probe(ACCESSIBLE_PROBE.replace("__EXPRESSION__", expression), "ACCESSIBLE_RESULT ")
        rows = json.loads(re.search(r"ACCESSIBLE_RESULT (\[.*\])", output).group(1))
        self.assertEqual(len(rows), 8)
        for row in rows:
            with self.subTest(row=row):
                self.assertEqual(row["name"], row["expected"])
        # The four labels differ from each other: path, colour, menu search and palette search.
        self.assertEqual(len({row["name"] for row in rows}), 4)


PROBE = r'''
import QtQuick
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    function check(value, message) { if (!value) throw new Error(message); }
    function key(code) { panel.handleKey({key: code, modifiers: 0, isAutoRepeat: false}); }
    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        function refreshHibernate() {}
        function can(action) { return true; }
        function offered(action) { return can(action); }
        function needsConfirmation(action) { return action !== "lock"; }
        function arm(action) { armedAction = action; }
        function cancel() { armedAction = ""; }
    }
    Window {
        visible: true; width: 800; height: 700
        Start.Panel {
            id: panel
            width: implicitWidth; height: implicitHeight
            settings: ({}); screen: ({width: 800, height: 700}); services: ({power})
        }
    }
    Timer {
        running: true; interval: 100; repeat: true
        property int ticks: 0
        property bool started: false
        onTriggered: {
            if (++ticks > 70) { console.error("PALETTE_TIMEOUT"); Qt.exit(1); return; }
            try {
                if (!started) {
                    Theme.themeName = "crystalshell";
                    panel.openPalette();
                    started = true;
                    return;
                }
                if (panel.applications.loading || !panel.applications.entries.length)
                    return;
                running = false;
                root.check(panel.searchPalette && !panel.homeShown, "Palette replaces the Crystal home view");
                root.check(panel.implicitWidth === 640 && panel.implicitHeight === 440, "Palette size");
                panel.applications.entries = [{id: "zeta.desktop", name: "Zeta Editor", path: "/nonexistent",
                    generic: "Editor", keywords: [], icon: ""}];
                panel.applications.preferences = {pinned: ["zeta.desktop"], recent: []};
                root.check(panel.visibleEntries.map(e => e.id).join() === "zeta.desktop",
                    "An empty query suggests pinned apps once");
                const field = panel.searchField;
                field.text = "zeta";
                root.check(panel.visibleEntries[0]?.id === "zeta.desktop", "Applications are found");
                field.text = I18n.t("startmenu.appearance");
                root.check(panel.visibleEntries.some(e => e.id === "appearance"), "Menu rows are found");
                field.text = "2+3*4";
                const result = panel.visibleEntries[0];
                root.check(result.calcResult === "14" && result.label === "14", "Calculation comes first");
                root.check(panel.interactive(result), "Result can be activated");
                field.text = I18n.t("startmenu.appearance");
                panel.activate(panel.visibleEntries.find(e => e.id === "appearance"));
                root.check(panel.page === "appearance" && panel.searchPalette, "A submenu opens inside the palette");
                field.text = "2+2";
                root.key(Qt.Key_Escape);
                root.check(panel.closing, "Escape closes at once");
                panel.closing = false;
                panel.openPalette();
                root.check(panel.page === "root" && field.text === "", "Opening again starts clean");
                field.text = "2+2";
                root.key(Qt.Key_Return);
                root.check(panel.closing, "Enter copies the result and closes");
                root.check(Quickshell.clipboardText === "4", "The result is in the clipboard");
                panel.closing = false;
                Theme.themeName = "swayshell";
                root.check(!panel.searchPalette, "Leaving Crystal resets the palette");
                field.text = "";
                field.text = "2+2";
                root.check(!panel.visibleEntries.some(e => e.calcResult !== undefined),
                    "The normal menu does not calculate");
                console.log("PALETTE_OK");
                Qt.quit();
            } catch (error) {
                console.error(error.message);
                Qt.exit(1);
            }
        }
    }
}
'''

SCALE_PROBE = r'''
import QtQuick
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    function check(value, message) { if (!value) throw new Error(message); }
    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        function refreshHibernate() {}
        function can(action) { return true; }
        function offered(action) { return can(action); }
        function needsConfirmation(action) { return action !== "lock"; }
        function arm(action) { armedAction = action; }
        function cancel() { armedAction = ""; }
    }
    Window {
        visible: true; width: 800; height: 700
        Start.Panel {
            id: panel
            width: implicitWidth; height: implicitHeight
            settings: ({}); screen: ({width: 800, height: 240}); services: ({power})
        }
    }
    Timer {
        running: true; interval: 100; repeat: true
        property bool started: false
        onTriggered: {
            try {
                if (!started) {
                    Theme.themeName = "crystalshell";
                    panel.openPalette();
                    started = true;
                    return;
                }
                running = false;
                const scaled = () => Math.min(1, Math.max(0,
                    (panel.implicitHeight - panel.chromeHeight) / panel.rootRowsHeight));
                root.check(panel.searchPalette, "The palette is open");
                // On this short screen the full root would shrink; the palette must not.
                root.check(scaled() < 1, "The root rows would not fit at this height");
                root.check(panel.rowScale === 1, "The palette keeps full-size rows");
                root.check(panel.rowSpacing === Theme.menuRowSpacing, "The palette keeps the row spacing");
                root.check(panel.dividerHeight === Theme.menuDividerHeight, "The palette keeps the dividers");
                Theme.themeName = "swayshell";
                root.check(!panel.searchPalette, "Leaving Crystal closes the palette");
                root.check(panel.rowScale < 1 && panel.rowScale >= 0, "The normal menu shrinks its rows");
                root.check(Math.abs(panel.rowScale - scaled()) < 1e-9, "The row scale follows the free height");
                root.check(Math.abs(panel.rowSpacing - Theme.menuRowSpacing * panel.rowScale) < 1e-9,
                    "The spacing follows the scale");
                root.check(Math.abs(panel.dividerHeight - Theme.menuDividerHeight * panel.rowScale) < 1e-9,
                    "The dividers follow the scale");
                console.log("SCALE_OK");
                Qt.quit();
            } catch (error) {
                console.error(error.message);
                Qt.exit(1);
            }
        }
    }
}
'''

CLOSE_PROBE = r'''
import QtQuick
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    property int ticks: 0
    property int started: 0
    property var pending: []
    // A typed object property is cleared when its object is destroyed; a reference kept in a list is not.
    Component { id: watcher; QtObject { property QtObject target: null } }
    function check(value, message) { if (!value) throw new Error(message); }
    // The Timers of the panel that only defer a call: a zero interval that does not repeat.
    function deferred(item, found) {
        // A list property is walked by index: its length and its entries are what QML guarantees.
        const children = item.data;
        for (let i = 0; i < children.length; i++) {
            const child = children[i];
            if (child === null || child === undefined)
                continue;
            if (child.interval === 0 && child.repeat === false && typeof child.start === "function")
                found.push(child);
            if (child.data !== undefined && child.data !== null && child.data.length !== undefined)
                deferred(child, found);
        }
        return found;
    }
    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        function refreshHibernate() {}
        function can(action) { return true; }
        function needsConfirmation(action) { return action !== "lock"; }
        function arm(action) { armedAction = action; }
        function cancel() { armedAction = ""; }
    }
    Window {
        visible: true; width: 800; height: 700
        Loader {
            id: loader
            sourceComponent: Start.Panel {
                settings: ({}); screen: ({width: 800, height: 700}); services: ({power})
            }
        }
    }
    Timer {
        running: true; interval: 100; repeat: true
        onTriggered: {
            try {
                root.ticks += 1;
                if (root.ticks === 1) {
                    root.check(loader.item !== null, "The menu is loaded");
                    // The home style changes: searchFocusLater starts. The rest are started by hand.
                    Theme.themeName = "crystalshell";
                    const found = root.deferred(loader.item, []);
                    for (const timer of found)
                        timer.start();
                    root.check(found.length >= 2, "Deferred calls are found: " + found.length);
                    root.check(found.every(timer => timer.running), "Deferred calls are pending");
                    root.started = found.length;
                    root.pending = found.map(timer => watcher.createObject(root, {target: timer}));
                    loader.active = false;
                } else if (root.ticks === 4) {
                    root.check(loader.item === null, "The menu is gone");
                    // The Timers went with the panel: nothing is left to run against a destroyed object.
                    root.check(root.pending.length === root.started
                               && root.pending.every(watch => watch.target === null),
                               "The deferred calls were destroyed with the panel");
                    Theme.themeName = "swayshell";
                    console.log("CLOSE_OK " + root.started);
                    Qt.quit();
                }
            } catch (error) {
                console.error(error.message);
                Qt.exit(1);
            }
        }
    }
}
'''

# __HANDLER__ is the real toggleSearch() of shell/shell.qml; the objects it talks to are replaced.
TOGGLE_PROBE = r'''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property var opened: []
    property int closes: 0
    property int palettes: 0
    QtObject { id: sessionLockScreen; property bool locked: false }
    QtObject {
        id: startItem
        property bool searchPalette: false
        function openPalette() { root.palettes += 1; searchPalette = true; }
    }
    QtObject { id: foreignItem; property bool searchPalette: true; function openPalette() {} }
    QtObject {
        id: panelHost
        property bool isOpen: false
        property var entry: null
        property var panelItem: null
        function close() {
            root.closes += 1;
            isOpen = false;
            entry = null;
            panelItem = null;
            startItem.searchPalette = false;
        }
    }
    function open(moduleId) {
        opened.push(moduleId);
        startItem.searchPalette = false;
        panelHost.entry = {id: moduleId};
        panelHost.panelItem = startItem;
        panelHost.isOpen = true;
    }
    __HANDLER__
    Timer {
        interval: 50; running: true
        onTriggered: {
            try {
                const log = [];
                const step = (label, setup) => {
                    setup();
                    root.toggleSearch();
                    log.push({label: label, crystal: Theme.crystal, opened: root.opened.slice(),
                              closes: root.closes, palettes: root.palettes, isOpen: panelHost.isOpen,
                              id: panelHost.entry?.id ?? "",
                              searchPalette: panelHost.panelItem?.searchPalette ?? false});
                };
                step("locked", () => { Theme.themeName = "crystalshell"; sessionLockScreen.locked = true; });
                step("not_crystal", () => { sessionLockScreen.locked = false; Theme.themeName = "retro-terminal"; });
                step("opens", () => { Theme.themeName = "crystalshell"; });
                step("closes", () => {});
                step("reopens", () => {});
                step("plain_start_menu", () => { startItem.searchPalette = false; });
                step("other_panel", () => { panelHost.entry = {id: "quicksettings"}; panelHost.panelItem = foreignItem; });
                console.info("TOGGLE_RESULT " + JSON.stringify(log));
                Qt.quit();
            } catch (error) {
                console.error(error.message);
                Qt.exit(1);
            }
        }
    }
}
'''

# __EXPRESSION__ is the Accessible.name binding of the Start panel's search field.
ACCESSIBLE_PROBE = r'''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    QtObject { id: panel; property string page: "root"; property bool searchPalette: false }
    QtObject { id: field; readonly property string name: __EXPRESSION__ }
    Timer {
        interval: 50; running: true
        onTriggered: {
            try {
                const cases = [
                    ["wallpaper-file", false, "wallpaper.path"], ["wallpaper-file", true, "wallpaper.path"],
                    ["wallpaper-color", false, "wallpaper.color"], ["wallpaper-color", true, "wallpaper.color"],
                    ["root", false, "startmenu.search"], ["root", true, "startmenu.palette_search"],
                    ["appearance", false, "startmenu.search"], ["appearance", true, "startmenu.palette_search"]
                ];
                const rows = cases.map(item => {
                    panel.page = item[0];
                    panel.searchPalette = item[1];
                    return {name: field.name, expected: I18n.t(item[2])};
                });
                console.info("ACCESSIBLE_RESULT " + JSON.stringify(rows));
                Qt.quit();
            } catch (error) {
                console.error(error.message);
                Qt.exit(1);
            }
        }
    }
}
'''
