"""Application preferences and the live Eleven presentation."""

import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "shell/modules/startmenu"
sys.path.insert(0, str(MODULE))
PREFERENCES = runpy.run_path(str(MODULE / "preferences.py"))
QS = shutil.which("quickshell")


class PreferenceTests(unittest.TestCase):
    def test_pins_recent_and_private_atomic_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {"XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            update = PREFERENCES["update"]
            self.assertEqual(update("list", environment=env), {"pinned": [], "recent": []})
            self.assertEqual(update("toggle", "editor.desktop", env)["pinned"], ["editor.desktop"])
            update("recent", "editor.desktop", env)
            update("recent", "files.desktop", env)
            self.assertEqual(update("recent", "editor.desktop", env)["recent"],
                             ["editor.desktop", "files.desktop"])
            self.assertEqual(update("toggle", "editor.desktop", env)["pinned"], [])
            state = Path(directory) / "swayshell/startmenu"
            self.assertEqual(state.stat().st_mode & 0o777, 0o700)
            self.assertEqual((state / "applications.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual([path.name for path in state.iterdir()], ["applications.json"])

    def test_invalid_ids_and_symlinks_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {"XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            update = PREFERENCES["update"]
            for value in ("../x.desktop", "/x.desktop", "a\nx.desktop", "x", "a\\x.desktop"):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    update("toggle", value, env)
            update("list", environment=env)
            target = Path(directory) / "target"
            target.write_text('{"pinned": ["secret.desktop"]}')
            (Path(directory) / "swayshell/startmenu/applications.json").symlink_to(target)
            with self.assertRaises(OSError):
                update("toggle", "editor.desktop", env)
            self.assertEqual(json.loads(target.read_text())["pinned"], ["secret.desktop"])

    @unittest.skipUnless(QS, "Quickshell requerido")
    def test_live_layout_keyboard_shared_actions_and_theme_change(self):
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
            result = subprocess.run([QS, "-p", str(session / "shell.qml"), "--no-color"],
                                    capture_output=True, text=True, timeout=15, env=env)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("ELEVEN_OK", output)
            self.assertNotIn("TypeError", output)
            self.assertNotIn("ReferenceError", output)


PROBE = r'''
import QtQuick
import QtTest
import Quickshell
import qs.core
import "modules/startmenu" as Start
ShellRoot {
    id: root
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
        function can(action) { return action !== "hibernate" && action !== "suspend"; }
        function needsConfirmation(action) { return action !== "lock"; }
        function arm(action) { armedAction = action; }
        function cancel() { armedAction = ""; }
    }
    Start.Widget {
        id: widget
        visible: false
        settings: ({}); screen: null; services: ({})
    }
    BarModule {
        id: originalWidget
        visible: false
        settings: ({}); screen: null; services: ({})
        icon: Icons.glyph("apps")
    }
    Window {
        id: window
        visible: true; width: 800; height: 700
        Start.Panel {
            id: panel
            width: implicitWidth; height: implicitHeight
            settings: ({}); screen: ({width: 800, height: 700}); services: ({power})
        }
    }
    Timer {
        running: true; interval: 100; repeat: true
        property int phase: 0
        property int ticks: 0
        onTriggered: {
            if (++ticks > 70) { console.error("ELEVEN_TIMEOUT", phase); Qt.exit(1); }
            try {
                if (phase === 0) {
                    root.check(!panel.elevenLayout, "Default must use original layout");
                    Theme.themeName = "eleven";
                    phase++;
                } else if (phase === 1 && panel.elevenHome && panel.applications.entries.length) {
                    const loader = panel.children.find(child => child.children?.some(c => c.objectName === "elevenView"))
                        ?.children.find(child => child.objectName === "elevenView");
                    root.check(loader?.item, "Eleven view must load");
                    root.check(panel.implicitWidth === 640, "Eleven width");
                    root.check(widget.implicitWidth >= 44 && widget.contentColor === Theme.accent, "Accent and click width");
                    const powerButton = loader.item.controls().slice(-1)[0];
                    powerButton.forceActiveFocus();
                    keys.keyClick(Qt.Key_Return);
                    root.check(loader.item.energyMenu.visible, "Keyboard opens power menu");
                    root.check(loader.item.energyMenu.count === 4, "Unavailable sleep actions hidden");
                    keys.keyClick(Qt.Key_Escape);
                    root.check(!loader.item.energyMenu.visible, "Escape closes power menu");
                    root.check(panel.categories.some(c => c.id === "update"), "Update category retained");
                    root.check(panel.pages.system.some(c => c.id === "security" && c.submenu), "Security submenu retained in System");
                    root.check(["firewall", "disks", "autologin"].every(id =>
                        panel.pages.security.some(c => c.id === id)), "Security actions retained");
                    panel.applications.preferences = {pinned: [panel.applications.entries[0].id], recent: [panel.applications.entries[1]?.id]};
                    root.check(panel.elevenPinned.length === 1, "Shared pins");
                    const event = {key: Qt.Key_Down, isAutoRepeat: false};
                    panel.handleKey(event);
                    root.check(loader.item.focusedControl?.objectName === "elevenAllApps", "Search down focuses button");
                    keys.keyClick(Qt.Key_Return);
                    root.check(panel.page === "all-apps", "Enter opens All applications");
                    // A plain application row: outside the catalog, so it has no uninstaller.
                    const target = panel.visibleEntries.find(row => row.page === "apps");
                    root.check(!panel.elevenHome && target
                        && (target.detail === "Instalada" || target.detail === "Installed"),
                        "All applications lists installed apps with their status");
                    const field = panel.searchField;
                    field.text = "zzzz-no-such-app";
                    root.check(panel.visibleEntries.length === 0, "All applications search can be empty");
                    field.text = target.label;
                    const index = panel.visibleEntries.findIndex(row => row.id === target.id);
                    root.check(panel.page === "all-apps" && index >= 0, "All applications search finds an app");
                    const list = root.find(panel, "menuList");
                    list.positionViewAtIndex(index, 4); // ListView.Contain
                    list.forceLayout();
                    const row = root.find(list.itemAtIndex(index), target.id);
                    keys.mouseClick(row, row.width / 2, row.height / 2, Qt.RightButton);
                    const menu = Array.from({length: row.data.length}, (_, i) => row.data[i])
                        .find(child => child?.objectName === "applicationMenu");
                    const remove = Array.from({length: menu.count}, (_, i) => menu.itemAt(i))
                        .find(child => child.objectName === "applicationRemove");
                    root.check(menu.visible && remove && !remove.visible,
                        "An app without an uninstaller offers no Remove");
                    menu.close();
                    field.clear();
                    panel.back();
                    root.check(panel.page === "apps" && panel.visibleEntries[0].id === "all-apps",
                        "Back returns to Applications, led by All applications");
                    panel.setPage("root");
                    panel.activate(Object.assign({page: "energy"}, panel.powerActions.find(c => c.id === "reboot")));
                    root.check(panel.confirming, "Shared power confirmation");
                    panel.handleKey({key: Qt.Key_Escape, isAutoRepeat: false});
                    root.check(!panel.confirming, "Escape cancels power confirmation");
                    Theme.themeName = "cielo";
                    phase++;
                } else if (phase === 2) {
                    root.check(!panel.elevenLayout && !panel.elevenHome, "Theme changes restore original view");
                    root.check(panel.implicitWidth === Theme.menuWidth, "Original width restored");
                    root.check(widget.implicitWidth === originalWidget.implicitWidth, "Original widget geometry restored");
                    root.check(widget.contentColor === originalWidget.contentColor, "Original widget color restored");
                    console.log("ELEVEN_OK"); Qt.quit();
                }
            } catch (error) { console.error(error); Qt.exit(1); }
        }
    }
}
'''
