"""CrystalShell's compact system menu, next to Start."""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group


class SystemMenuTests(unittest.TestCase):
    def test_shell_offers_the_actions_the_menu_calls(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        for wiring in ("openTaskManager: () => root.openTaskManager()",
                       "openStartPage: (page, output) => root.openStartPage(page, output)",
                       "startMenuEnabled: root.runtime.modules.startmenu !== undefined",
                       "root.runtime.modules.systemmenu !== undefined"):
            with self.subTest(wiring=wiring):
                self.assertIn(wiring, shell)

    @unittest.skipUnless(QS, "Quickshell requerido")
    def test_live_menu_only_on_crystal_with_entries_and_session_actions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = root / "shell"
            session.mkdir()
            for name in ("core", "ui", "modules", "icons"):
                (session / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("i18n", "themes", "bin", "lib"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            (session / "shell.qml").write_text(PROBE, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": str(root / "config"),
                   "XDG_STATE_HOME": str(root / "state")}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(session / "shell.qml"), "--no-color"],
                timeout=15, env=env)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("SYSTEMMENU_OK", output)
            self.assertNotIn("TypeError", output)
            self.assertNotIn("ReferenceError", output)
            self.assertNotIn("Binding loop", output)
            # A second About built without its properties would say so.
            self.assertNotIn("Required property", output)


PROBE = r'''
import QtQuick
import QtTest
import Quickshell
import qs.core
import "modules/systemmenu" as Menu
ShellRoot {
    id: root
    property var calls: []
    property bool startMenu: true
    function check(value, message) { if (!value) throw new Error(message); }
    TestCase { id: keys; when: false }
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
        function can(action) { return action !== "hibernate"; }
        function needsConfirmation(action) { return action !== "lock"; }
        function arm(action) { armedAction = action; }
        function cancel() { armedAction = ""; }
        function execute(action) { root.calls.push("power:" + action); }
    }
    Menu.Widget {
        id: widget
        visible: false
        settings: ({}); screen: null; services: ({})
    }
    Window {
        id: window
        visible: true; width: 800; height: 700
        Menu.Panel {
            id: panel
            width: implicitWidth; height: implicitHeight
            settings: ({}); screen: ({name: "OUT", width: 800, height: 700})
            services: ({power, startMenuEnabled: root.startMenu,
                openTaskManager: () => root.calls.push("monitor"),
                openStartPage: (page, output) => root.calls.push("start:" + page + ":" + output)})
        }
    }
    Timer {
        running: true; interval: 100; repeat: true
        property int phase: 0
        property int ticks: 0
        property int opened: 0
        onTriggered: {
            if (++ticks > 70) { console.error("SYSTEMMENU_TIMEOUT", phase); Qt.exit(1); return; }
            // keys.* spins the event loop: stop so this handler is not re-entered midway.
            running = false;
            try {
                if (phase === 0) {
                    root.check(!widget.available, "Hidden on other themes");
                    Theme.themeName = "crystalshell";
                    phase++;
                } else if (phase === 1 && Theme.crystal) {
                    root.check(widget.available && widget.implicitWidth >= 40, "Shown on CrystalShell");
                    root.check(widget.icon === Icons.glyph("system-menu") && widget.icon !== "", "Own icon");
                    root.check(panel.entries.map(entry => entry.id).join() === "about,settings,task-manager",
                        "Menu entries");
                    const press = name => {
                        const button = root.find(panel, name);
                        root.check(button, "Missing " + name);
                        button.forceActiveFocus();
                        keys.keyClick(Qt.Key_Return);
                    };
                    press("systemmenu-settings");
                    press("systemmenu-task-manager");
                    root.check(root.calls.join() === "start:settings:OUT,monitor", "Shared actions: " + root.calls);
                    root.startMenu = false;
                    root.check(!root.find(panel, "systemmenu-settings").visible, "No Settings without Start");
                    root.startMenu = true;
                    root.check(root.find(panel, "systemmenu-settings").visible, "Settings back with Start");
                    const session = root.find(panel, "systemmenuSession");
                    root.check(session.actions.map(action => action.id).join()
                        === "lock,suspend,hibernate,reboot,poweroff,logout", "Power panel actions");
                    power.arm("reboot");
                    root.check(session.confirming, "Power confirmation is the shared one");
                    root.check(!root.find(panel, "systemmenu-about").interactive, "Entries wait for confirmation");
                    power.cancel();
                    const compact = panel.implicitHeight;
                    root.check(compact < 600 && panel.implicitWidth === Theme.powerPanelWidth, "Compact size");
                    press("systemmenu-about");
                    root.check(panel.showingAbout, "About opens inside the menu");
                    phase++;
                } else if (phase === 2 && root.find(panel, "systemmenuAbout")?.item) {
                    const about = root.find(panel, "systemmenuAbout").item;
                    root.check(about.embedded && about.view === "system", "About shows this computer");
                    const inner = root.find(about, "informationClose");
                    root.check(inner && !inner.visible && inner.width === 0, "About adds no second close button");
                    root.check(panel.ownsCloseButton !== true, "The host keeps the close button of the menu");
                    about.back();
                    root.check(!panel.showingAbout, "Back returns to the menu");
                    if (++opened < 2) {
                        panel.activate("about");
                        root.check(panel.showingAbout, "About opens again");
                    } else {
                        console.log("SYSTEMMENU_OK");
                        Qt.quit();
                        return;
                    }
                }
                running = true;
            } catch (error) {
                console.error("SYSTEMMENU_FAIL", error.message);
                Qt.exit(1);
            }
        }
    }
}
'''


if __name__ == "__main__":
    unittest.main()
