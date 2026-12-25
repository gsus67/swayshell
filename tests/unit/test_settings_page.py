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

    def test_the_module_stays_retired(self):
        self.assertIn("settings", RETIRED_MODULES)
        self.assertIn("about", RETIRED_MODULES)

    def test_the_embedded_panel_hides_what_start_already_has(self):
        source = read("shell/modules/settings/Panel.qml")
        self.assertIn("property bool embedded: false", source)
        self.assertIn("signal backRequested()", source)
        for tab in ("modules", "timezone"):
            self.assertRegex(source, rf'Tab \{{ key: "{tab}"; [^\n]*visible: !panel\.embedded \}}')
        self.assertNotRegex(source, r'Tab \{ key: "(?:screen|sway)"[^\n]*visible:')
        # Only the time zone page closes the window, and it is not built when embedded.
        self.assertEqual(source.count("Window.window?.close()"), 1)

    def test_the_new_page_adds_no_text_to_translate(self):
        spanish = json.loads(read("i18n/es.json"))
        english = json.loads(read("i18n/en.json"))
        self.assertEqual(spanish.keys(), english.keys())
        for key in ("module.settings.name", "settings.screen", "settings.sway", "settings.reload_sway",
                    "settings.text_size"):
            self.assertIn(key, spanish)


class SettingsDocsTests(unittest.TestCase):
    def test_docs_do_not_ask_to_enable_a_retired_module(self):
        for module in sorted(RETIRED_MODULES):
            pattern = re.compile(rf"\benable\s+{re.escape(module)}\b")
            for path in sorted((ROOT / "docs").glob("*.md")) + [ROOT / "README.md"]:
                with self.subTest(module=module, path=path.name):
                    self.assertIsNone(pattern.search(" ".join(path.read_text(encoding="utf-8").split())))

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

    def test_every_retired_module_with_a_panel_loads_from_another_qml(self):
        modules = sorted(name for name in RETIRED_MODULES if (ROOT / "shell/modules" / name / "Panel.qml").is_file())
        self.assertIn("settings", modules)
        # What Start does: it imports the directory of each page it embeds, so Quickshell can resolve its siblings.
        imports = "".join(f'import "modules/{name}" as Retired{index}\n' for index, name in enumerate(modules))
        run_probe(self, RETIRED_PROBE.replace("RETIRED_IMPORTS\n", imports).replace("MODULES_JSON", json.dumps(modules)),
                  "RETIRED_OK")


PAGE_PROBE = r'''
import QtQuick
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
    property var changes: []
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
        visible: true; width: 800; height: 700
        Start.Panel {
            id: panel
            width: implicitWidth; height: implicitHeight
            settings: ({}); screen: ({name: "OUT", width: 800, height: 700})
            services: ({power, settingsWriter: writer})
        }
    }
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
                    for (const query of [I18n.t("module.settings.name"), "text size", "reload sway", "screen off"]) {
                        panel.searchField.text = query;
                        root.check(panel.visibleEntries.some(entry => entry.id === "settings"),
                            "Search finds Settings for " + query);
                    }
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
