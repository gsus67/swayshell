"""The retired settings module is still reachable: Start embeds its panel as the Settings page (#464)."""

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

from swayshell.config import RETIRED_MODULES


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def loads_panel(text, module):
    """Whether a QML file imports the directory of a module or resolves its Panel.qml."""
    return re.search(rf'import "\.\./{re.escape(module)}"|Qt\.resolvedUrl\("\.\./{re.escape(module)}/Panel\.qml"\)',
                     text) is not None


def run_probe(test, source, marker):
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
        # Same environment as the other probes: software rendering (the page probe opens a window), and no
        # compositor of the machine that runs the tests.
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
               "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
               "XDG_CACHE_HOME": str(root / "cache"), "XDG_CONFIG_HOME": str(root / "config"),
               "XDG_STATE_HOME": str(root / "state"), "XDG_DATA_HOME": str(root / "data")}
        for name in ("WAYLAND_DISPLAY", "SWAYSOCK", "I3SOCK"):
            env.pop(name, None)
        result = run_in_group([QS, "-p", str(session / "shell.qml"), "--no-color"], timeout=30, env=env)
    output = result.stdout + result.stderr
    test.assertEqual(result.returncode, 0, output)
    test.assertIn(marker, output)
    for failure in ("TypeError", "ReferenceError", "Binding loop", "Required property", "is not a type"):
        test.assertNotIn(failure, output)
    return output


class SettingsPageSourceTests(unittest.TestCase):
    def test_the_page_is_built_only_when_it_is_opened(self):
        menu = read("shell/modules/startmenu/Panel.qml")
        loader = menu[menu.index("id: settingsPanel"):]
        loader = loader[:loader.index("Connections {")]
        self.assertIn('active: panel.page === "settings"', loader)
        # A component of an imported directory, not a URL: Quickshell resolves the sibling types of the page
        # (SwayPage) only in a directory that some file imports.
        self.assertIn('import "../settings" as SettingsModule', menu)
        self.assertIn("sourceComponent: SettingsModule.Panel {", loader)
        self.assertIn("embedded: true", loader)
        self.assertNotIn("setSource", loader)
        self.assertNotRegex(loader, r"\n\s*source:")
        self.assertIn("function onBackRequested(): void { panel.back(); }", menu)
        self.assertIn('settings: "system"', menu)
        self.assertIn('item("settings", "module.settings.name"', menu)

    def test_the_system_menu_opens_the_settings_page(self):
        self.assertIn('services.openStartPage("settings"', read("shell/modules/systemmenu/Panel.qml"))

    def test_start_sends_its_keys_to_the_settings_page(self):
        menu = read("shell/modules/startmenu/Panel.qml")
        # Like the Shortcuts page: the keys go to the page, it takes the focus when built or shown again, and
        # opening it does not give the focus back to the search field.
        self.assertIn("showingSettings ? (settingsPanel.item ? [settingsPanel.item] : [])", menu)
        self.assertIn("onShowingSettingsChanged: if (showingSettings) settingsPanel.item?.forceActiveFocus()", menu)
        loader = menu[menu.index("id: settingsPanel"):]
        self.assertIn("onLoaded: item.forceActiveFocus()", loader[:loader.index("Connections {")])
        self.assertIn("if (!showingShortcuts && !showingSettings && !editingBarLayout)", menu)
        self.assertIn("function onBackRequested(): void { panel.back(); }", menu)
        page = read("shell/modules/settings/Panel.qml")
        self.assertIn("Keys.onEscapePressed: event => {", page)
        self.assertIn("panel.backRequested();", page)

    def test_a_hidden_settings_page_is_not_counted_as_watching_a_reload(self):
        menu = read("shell/modules/startmenu/Panel.qml")
        self.assertIn("value: panel.leaving || panel.closing || !panel.showingSettings", menu)

    def test_the_module_stays_retired(self):
        self.assertIn("settings", RETIRED_MODULES)
        self.assertIn("about", RETIRED_MODULES)

    def test_another_active_module_loads_every_retired_panel(self):
        # A retired module is not a panel of its own any more: if no other module loads its Panel.qml, nothing
        # opens it and its controls cannot be reached (#464).
        modules = ROOT / "shell/modules"
        retired = sorted(name for name in RETIRED_MODULES if (modules / name / "Panel.qml").is_file())
        self.assertIn("settings", retired)
        for module in retired:
            with self.subTest(module=module):
                loaders = sorted({path.relative_to(modules).parts[0] for path in modules.rglob("*.qml")
                                  if path.relative_to(modules).parts[0] not in RETIRED_MODULES
                                  and loads_panel(path.read_text(encoding="utf-8"), module)})
                self.assertTrue(loaders, f"no active module loads the retired shell/modules/{module}/Panel.qml")

    def test_loading_a_panel_means_importing_its_directory_or_resolving_its_file(self):
        self.assertTrue(loads_panel('import "../lost" as Lost', "lost"))
        self.assertTrue(loads_panel('setSource(Qt.resolvedUrl("../lost/Panel.qml"), {})', "lost"))
        for text in ("// ../lost/Panel.qml", 'import "../lost2" as Lost', 'import "../lost/other"',
                     'Qt.resolvedUrl("../lost/Other.qml")', 'import "../other" as Lost'):
            self.assertFalse(loads_panel(text, "lost"), text)

    def test_the_embedded_panel_hides_what_start_already_has(self):
        source = read("shell/modules/settings/Panel.qml")
        self.assertIn("property bool embedded: false", source)
        self.assertIn("signal backRequested()", source)
        for tab in ("modules", "timezone"):
            self.assertRegex(source, rf'Tab \{{ key: "{tab}"; [^\n]*visible: !panel\.embedded \}}')
        self.assertNotRegex(source, r'Tab \{ key: "(?:screen|sway)"[^\n]*visible:')
        # Only the time zone page closes the window, and it is not built when embedded.
        self.assertEqual(source.count("Window.window?.close()"), 1)

    def test_the_page_has_no_close_button_of_its_own(self):
        # The page is only loaded embedded in Start, which closes with Escape or a click outside.
        source = read("shell/modules/settings/Panel.qml")
        for name in ("CloseButton", "ownsCloseButton", "closeRequested"):
            with self.subTest(name=name):
                self.assertNotIn(name, source)

    def test_the_new_page_adds_no_text_to_translate(self):
        spanish = json.loads(read("i18n/es.json"))
        english = json.loads(read("i18n/en.json"))
        self.assertEqual(spanish.keys(), english.keys())
        for key in ("module.settings.name", "settings.screen", "settings.sway", "settings.reload_sway",
                    "settings.text_size", "settings.open_displays", "settings.displays_note"):
            self.assertIn(key, spanish)


class SettingsDocsTests(unittest.TestCase):
    def test_docs_do_not_ask_to_enable_a_retired_module(self):
        for module in sorted(RETIRED_MODULES):
            pattern = re.compile(rf"\benable\s+{re.escape(module)}\b")
            for path in sorted((ROOT / "docs").glob("*.md")) + [ROOT / "README.md"]:
                with self.subTest(module=module, path=path.name):
                    self.assertIsNone(pattern.search(" ".join(path.read_text(encoding="utf-8").split())))

    def test_docs_describe_how_a_panel_closes(self):
        modules = " ".join(read("docs/MODULOS.md").split())
        self.assertIn("Los paneles no llevan botón de cerrar (×): se cierran con Escape o al pulsar fuera.", modules)
        self.assertIn("signal closeRequested()", modules)
        for member in ("ownsCloseButton", "hostCloseButton", "tabFromClose"):
            with self.subTest(member=member):
                self.assertNotIn(member, modules)

    def test_docs_say_where_settings_is(self):
        modules = " ".join(read("docs/MODULOS.md").split())
        self.assertIn("Inicio → Sistema → Ajustes", modules)
        self.assertNotIn("engranaje", modules)
        self.assertNotIn("engranaje", read("docs/FUNCIONES.md"))
        for path in ("docs/TEMAS.md", "docs/INSTALACION.md"):
            with self.subTest(path=path):
                self.assertIn("Sistema → Ajustes → Pantalla", " ".join(read(path).split()))


@unittest.skipUnless(QS, "Quickshell requerido")
class SettingsPageLiveTests(unittest.TestCase):
    def test_start_opens_settings_with_the_reload_and_the_text_sizes(self):
        run_probe(self, PAGE_PROBE, "SETTINGSPAGE_OK")

    def test_settings_is_reachable_with_the_keyboard_alone(self):
        run_probe(self, KEYS_PROBE, "SETTINGSKEYS_OK")

    def test_the_screen_page_scrolls_with_the_keyboard_on_low_screens_and_large_text(self):
        for scale in (130, 150):
            for height in (720, 600):
                with self.subTest(scale=scale, height=height):
                    source = HEIGHT_PROBE.replace("TEXT_SCALE", str(scale)).replace("SCREEN_HEIGHT", str(height))
                    run_probe(self, source, "SETTINGSHEIGHT_OK")

    def test_every_retired_module_with_a_panel_loads_from_another_qml(self):
        modules = sorted(name for name in RETIRED_MODULES if (ROOT / "shell/modules" / name / "Panel.qml").is_file())
        self.assertIn("settings", modules)
        # What Start does: it imports the directory of each page it embeds, so Quickshell can resolve its siblings.
        imports = "".join(f'import "modules/{name}" as Retired{index}\n' for index, name in enumerate(modules))
        run_probe(self, RETIRED_PROBE.replace("RETIRED_IMPORTS\n", imports).replace("MODULES_JSON", json.dumps(modules)),
                  "RETIRED_OK")


# Start in a window with the services it needs, shared by the probes of the page.
PROBE_HEAD = r'''
import QtQuick
import QtTest
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    property var changes: []
    property var opened: []
    TestCase { id: keys; when: false }
    function check(value, message) { if (!value) throw new Error(message); }
    function find(item, name) {
        if (item.objectName === name)
            return item;
        for (const child of item.children) {
            const found = find(child, name);
            if (found)
                return found;
        }
        return null;
    }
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
    QtObject {
        id: writer
        property bool running: false
        property string messageKey: ""
        property var calls: []
        signal finished(bool success)
        function save(key, value) { calls.push(["save", key, value]); }
        function saveSetting(key, value) { calls.push(["set", key, value]); }
        function apply(list) { calls.push(["apply"]); }
    }
    Window {
        id: win
        visible: true; width: 800; height: 700
        Start.Panel {
            id: panel
            width: implicitWidth; height: implicitHeight
            settings: ({}); screen: ({name: "OUT", width: 800, height: 700})
            services: ({power, settingsWriter: writer, displayEnabled: true,
                openModule: (moduleId, output) => { root.opened.push([moduleId, output]); return true; }})
        }
    }
'''

PAGE_PROBE = PROBE_HEAD + r'''
    Timer {
        running: true; interval: 100; repeat: true
        property int ticks: 0
        property int phase: 0
        onTriggered: {
            if (++ticks > 250) { console.error("SETTINGSPAGE_TIMEOUT", phase); Qt.exit(1); return; }
            try {
                const loader = root.find(panel, "startSettings");
                if (phase === 0) {
                    root.check(loader && !loader.active && loader.item === null, "Settings is not built at start");
                    const always = [I18n.t("module.settings.name"), "text size", "reload sway", "screen off"];
                    const displayTerms = ["pantallas", "displays", "monitor", "resolución", "resolution", "brillo",
                        "brightness"];
                    const found = query => {
                        panel.searchField.text = query;
                        return panel.visibleEntries.some(entry => entry.id === "settings");
                    };
                    for (const query of always.concat(displayTerms))
                        root.check(found(query), "Search finds Settings for " + query);
                    const withDisplays = panel.services;
                    panel.services = ({power, settingsWriter: writer});
                    for (const query of always)
                        root.check(found(query), "Without Displays, search finds Settings for " + query);
                    for (const query of displayTerms)
                        root.check(!found(query), "Without Displays, search does not find Settings for " + query);
                    panel.services = withDisplays;
                    panel.searchField.text = "";
                    panel.setPage("system");
                    const entry = panel.visibleEntries.find(row => row.id === "settings");
                    root.check(entry && entry.submenu, "Inicio > Sistema lists Settings");
                    root.check(loader.item === null, "Listing Settings does not build it");
                    panel.activate(entry);
                    root.check(panel.page === "settings", "The row opens the page");
                    phase++;
                } else if (phase === 1) {
                    const page = loader.item;
                    if (!page)
                        return;
                    root.check(page.embedded && panel.showingSettings, "Settings is embedded in Start");
                    root.check(!root.find(page, "settingsTab-modules").visible
                        && !root.find(page, "settingsTab-timezone").visible, "No duplicated modules or time zone");
                    root.check(root.find(page, "settingsTab-screen").visible
                        && root.find(page, "settingsTab-sway").visible, "Screen and Sway tabs");
                    const size = root.find(page, "settingsTextSize-130");
                    const off = root.find(page, "settingsScreenOff-5");
                    root.check(size && off, "Text size and screen off buttons");
                    if (!size.interactive)
                        return;
                    const displays = root.find(page, "settingsDisplays");
                    root.check(displays && displays.visible
                        && displays.label === I18n.t("settings.open_displays"), "Displays button");
                    const note = root.find(page, "settingsDisplaysNote");
                    root.check(note && note.visible && note.text === I18n.t("settings.displays_note"),
                        "The Displays button has its descriptive line");
                    const services = panel.services;
                    panel.services = ({power, settingsWriter: writer});
                    root.check(!displays.visible && !note.visible, "No Displays button without its module");
                    panel.services = services;
                    displays.clicked();
                    root.check(JSON.stringify(root.opened) === JSON.stringify([["display", "OUT"]]),
                        "The Displays panel is opened: " + JSON.stringify(root.opened));
                    size.clicked();
                    root.check(JSON.stringify(writer.calls) === JSON.stringify([["save", "textScale", "130"]]),
                        "The size is saved: " + JSON.stringify(writer.calls));
                    root.check(!panel.closing && panel.page === "settings" && panel.showingSettings,
                        "Choosing a text size keeps the panel open");
                    root.find(page, "settingsTab-sway").clicked();
                    phase++;
                } else if (phase === 2) {
                    const page = loader.item;
                    const reload = root.find(page, "settingsSwayReload");
                    if (!reload)
                        return;
                    root.check(reload.visible && reload.label === I18n.t("settings.reload_sway"), "Reload button");
                    root.check(!page.leaving, "Not leaving");
                    // Somebody sees the answer of a reload only while the page is shown: a search hides it.
                    const watching = SwayReload.viewers;
                    root.check(watching >= 1, "The shown Sway page is watched");
                    panel.searchField.text = "zzz";
                    root.check(!panel.showingSettings && page.leaving && SwayReload.viewers === watching - 1,
                        "A page hidden by the search is not watched: " + SwayReload.viewers + " of " + watching);
                    panel.searchField.text = "";
                    root.check(panel.showingSettings && !page.leaving && SwayReload.viewers === watching,
                        "The page is watched again once the search is cleared: " + SwayReload.viewers);
                    panel.closing = true;
                    root.check(page.leaving, "Closing Start tells Settings it is leaving");
                    panel.closing = false;
                    panel.back();
                    root.check(panel.page === "system" && loader.item === null, "Back leaves and frees the page");
                    console.log("SETTINGSPAGE_OK");
                    Qt.quit();
                }
            } catch (error) {
                console.error("SETTINGSPAGE_FAIL", error.message);
                Qt.exit(1);
            }
        }
    }
}
'''


# Only keys, no mouse and no calls into the page: Start opens Settings and the keyboard does the rest.
KEYS_PROBE = PROBE_HEAD + r'''
    function inside(item, ancestor) {
        for (let current = item; current; current = current.parent)
            if (current === ancestor)
                return true;
        return false;
    }
    // Press a key until the focus is on the named control (at most a few turns around the page).
    function reach(name, key, modifiers) {
        for (let turn = 0; turn < 40 && win.activeFocusItem?.objectName !== name; turn++)
            keys.keyClick(key, modifiers);
        check(win.activeFocusItem?.objectName === name,
            "The keyboard reaches " + name + ", the focus is on " + win.activeFocusItem?.objectName);
    }
    Timer {
        id: poll
        running: true; interval: 100; repeat: true
        property int ticks: 0
        property int phase: 0
        onTriggered: {
            if (++ticks > 250) { console.error("SETTINGSKEYS_TIMEOUT", phase); Qt.exit(1); return; }
            try {
                const loader = root.find(panel, "startSettings");
                if (phase === 0) {
                    panel.setPage("system");
                    panel.activate(panel.visibleEntries.find(row => row.id === "settings"));
                    phase++;
                } else if (phase === 1) {
                    const page = loader.item;
                    const size = page ? root.find(page, "settingsTextSize-130") : null;
                    if (!size || !size.interactive)
                        return;
                    // keys.* spins the event loop: stop so this handler is not re-entered midway.
                    poll.stop();
                    root.check(page.activeFocus && root.inside(win.activeFocusItem, page),
                        "Opening Settings gives it the keyboard, not the search field");
                    root.reach("settingsTextSize-130", Qt.Key_Tab, Qt.NoModifier);
                    keys.keyClick(Qt.Key_Return);
                    root.check(JSON.stringify(writer.calls) === JSON.stringify([["save", "textScale", "130"]]),
                        "Tab and Enter choose a text size: " + JSON.stringify(writer.calls));
                    root.check(panel.page === "settings" && !panel.closing, "Choosing a size keeps the panel open");
                    root.reach("settingsScreenOff-5", Qt.Key_Tab, Qt.ShiftModifier);
                    keys.keyClick(Qt.Key_Return);
                    root.check(JSON.stringify(writer.calls.slice(1)) === JSON.stringify([["set", "screen-off", "5"]]),
                        "Shift+Tab and Enter choose the screen off time: " + JSON.stringify(writer.calls));
                    root.reach("settingsDisplays", Qt.Key_Tab, Qt.ShiftModifier);
                    keys.keyClick(Qt.Key_Return);
                    root.check(JSON.stringify(root.opened) === JSON.stringify([["display", "OUT"]]),
                        "Shift+Tab and Enter open Displays: " + JSON.stringify(root.opened));
                    root.reach("settingsTab-sway", Qt.Key_Tab, Qt.ShiftModifier);
                    keys.keyClick(Qt.Key_Return);
                    root.reach("settingsSwayReload", Qt.Key_Tab, Qt.NoModifier);
                    keys.keyClick(Qt.Key_Escape);
                    root.check(panel.page === "system" && loader.item === null, "Escape goes back to System");
                    console.log("SETTINGSKEYS_OK");
                    Qt.quit();
                }
            } catch (error) {
                console.error("SETTINGSKEYS_FAIL", error.message);
                Qt.exit(1);
            }
        }
    }
}
'''


# The Screen page at a large text size on a low screen: the keyboard reaches every control and sees it.
HEIGHT_PROBE = PROBE_HEAD + r'''
    function reach(name) {
        for (let turn = 0; turn < 40 && win.activeFocusItem?.objectName !== name; turn++)
            keys.keyClick(Qt.Key_Tab);
        check(win.activeFocusItem?.objectName === name,
            "The keyboard reaches " + name + ", the focus is on " + win.activeFocusItem?.objectName);
    }
    function checkControls(scroll) {
        const names = ["settingsDisplays"]
            .concat([0, 1, 5, 10, 15, 30].map(value => "settingsScreenOff-" + value))
            .concat([100, 115, 130, 150].map(value => "settingsTextSize-" + value));
        for (const name of names) {
            reach(name);
            const item = win.activeFocusItem;
            const top = item.mapToItem(scroll, 0, 0).y;
            check(top >= -0.5 && top + item.height <= scroll.height + 0.5,
                name + " is in view: " + top + " + " + item.height + " of " + scroll.height);
        }
    }
    function inside(item, ancestor) {
        for (let current = item; current; current = current.parent)
            if (current === ancestor)
                return true;
        return false;
    }
    function checkPageKeys(scroll, where) {
        // Tab may have left the view anywhere.
        scroll.contentY = 0;
        keys.keyClick(Qt.Key_PageDown);
        const down = scroll.contentY;
        check(down > 0, "Page Down scrolls from " + where);
        keys.keyClick(Qt.Key_PageUp);
        check(scroll.contentY < down, "Page Up goes back from " + where);
    }
    // Back with Shift+Tab: each control shows the line that describes it, when both fit.
    function checkHeadings(scroll, page) {
        // From the end, so that every control is reached from below.
        scroll.contentY = scroll.contentHeight - scroll.height;
        const groups = [
            ["settingsTextSizeTitle", [130, 115, 100].map(value => "settingsTextSize-" + value), true],
            ["settingsScreenOffTitle", [30, 15, 10, 5, 1, 0].map(value => "settingsScreenOff-" + value), true],
            // The line of the Displays button may wrap to more than the lowest view holds.
            ["settingsDisplaysNote", ["settingsDisplays"], false]];
        for (const [title, names, mustFit] of groups) {
            const heading = find(page, title);
            check(heading && heading.visible, title + " is shown");
            let fits = false;
            for (const name of names) {
                for (let turn = 0; turn < 40 && win.activeFocusItem?.objectName !== name; turn++)
                    keys.keyClick(Qt.Key_Tab, Qt.ShiftModifier);
                const item = win.activeFocusItem;
                check(item?.objectName === name, "Shift+Tab reaches " + name);
                const top = item.mapToItem(scroll, 0, 0).y;
                const headingTop = heading.mapToItem(scroll, 0, 0).y;
                check(top >= -0.5 && top + item.height <= scroll.height + 0.5, name + " is in view going back");
                fits = top + item.height - headingTop <= scroll.height + 0.5;
                if (fits)
                    check(headingTop >= -0.5, title + " is in view from " + name + ": " + headingTop);
            }
            // The last one of each group is in its first row, right below the title.
            check(fits || !mustFit, title + " fits with " + names[names.length - 1]);
        }
    }
    Component.onCompleted: {
        Theme.textScale = TEXT_SCALE;
        win.height = SCREEN_HEIGHT;
        panel.screen = {name: "OUT", width: 800, height: SCREEN_HEIGHT};
    }
    Timer {
        id: poll
        running: true; interval: 100; repeat: true
        property int ticks: 0
        property int phase: 0
        property real full: 0
        // Lower, so that the page overflows whatever the fonts of the machine measure.
        function lower(scroll) {
            panel.height -= Math.max(0, scroll.height - Theme.scaled(80));
        }
        onTriggered: {
            if (++ticks > 250) { console.error("SETTINGSHEIGHT_TIMEOUT", phase); Qt.exit(1); return; }
            try {
                const loader = root.find(panel, "startSettings");
                if (phase === 0) {
                    panel.setPage("system");
                    panel.activate(panel.visibleEntries.find(row => row.id === "settings"));
                    phase++;
                    return;
                }
                const page = loader.item;
                const size = page ? root.find(page, "settingsTextSize-130") : null;
                if (!size || !size.interactive)
                    return;
                const scroll = root.find(page, "settingsScreenScroll");
                root.check(scroll, "The Screen page scrolls");
                // keys.* spins the event loop: stop so this handler is not re-entered midway.
                poll.stop();
                if (phase === 1) {
                    root.check(panel.height <= SCREEN_HEIGHT * Theme.menuMaxHeightRatio + 0.5,
                        "Start fits the screen: " + panel.height);
                    const top = scroll.mapToItem(page, 0, 0).y;
                    root.check(top >= 0 && top + scroll.height <= page.height + 0.5,
                        "The scrolled area stays inside Settings");
                    full = panel.height;
                    lower(scroll);
                    phase++;
                    poll.start();
                    return;
                }
                if (phase === 3) {
                    // Every control at the real height of the screen.
                    root.checkControls(scroll);
                    lower(scroll);
                    phase++;
                    poll.start();
                    return;
                }
                root.check(scroll.contentHeight > scroll.height,
                    "The page overflows: " + scroll.contentHeight + " in " + scroll.height);
                if (phase === 2) {
                    // Nothing has been pressed yet: the focus is the one that opening Settings leaves.
                    root.check(!root.inside(win.activeFocusItem, scroll), "The initial focus is outside the page");
                    root.checkPageKeys(scroll, "the initial focus");
                    root.reach("settingsTab-screen");
                    root.checkPageKeys(scroll, "a tab");
                    panel.height = full;
                    phase++;
                    poll.start();
                    return;
                }
                root.checkControls(scroll);
                root.check(scroll.contentY > 0, "The view followed the focus");
                const end = scroll.contentHeight - scroll.height;
                for (let turn = 0; turn < 40 && scroll.contentY < end - 0.5; turn++)
                    keys.keyClick(Qt.Key_PageDown);
                root.check(scroll.contentY >= end - 0.5, "Page Down reaches the last line: " + scroll.contentY);
                keys.keyClick(Qt.Key_PageUp);
                root.check(scroll.contentY < end, "Page Up goes back");
                root.checkHeadings(scroll, page);
                console.log("SETTINGSHEIGHT_OK");
                Qt.quit();
            } catch (error) {
                console.error("SETTINGSHEIGHT_FAIL", error.message);
                Qt.exit(1);
            }
        }
    }
}
'''


RETIRED_PROBE = r'''
import QtQuick
import Quickshell
import qs.core
RETIRED_IMPORTS
ShellRoot {
    id: root
    Component.onCompleted: {
        try {
            for (const id of MODULES_JSON) {
                const url = Qt.resolvedUrl("modules/" + id + "/Panel.qml");
                const component = Qt.createComponent(url);
                if (component.status !== Component.Ready)
                    throw new Error(id + ": " + component.errorString());
                const holder = Qt.createQmlObject("import QtQuick; Item {}", root, "holder");
                const panel = component.createObject(holder, {
                    settings: ({}), screen: ({name: "OUT", width: 800, height: 700}), services: ({}), embedded: true
                });
                if (!panel)
                    throw new Error(id + ": " + component.errorString());
                panel.destroy();
                holder.destroy();
            }
            console.log("RETIRED_OK");
            Qt.callLater(Qt.quit);
        } catch (error) {
            console.error("RETIRED_FAIL", error.message);
            // Not at once: an exit asked for before the event loop runs is ignored, and the probe would wait for
            // the timeout instead of failing with this message.
            Qt.callLater(() => Qt.exit(1));
        }
    }
}
'''


if __name__ == "__main__":
    unittest.main()
