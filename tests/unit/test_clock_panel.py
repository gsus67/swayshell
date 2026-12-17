import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "shell/modules/clock"
QS = shutil.which("quickshell") or shutil.which("qs")


class ClockPanelTests(unittest.TestCase):
    def test_history_loads_only_for_eleven_with_a_service(self):
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("active: Theme.eleven && !!calendar.services.notifications", panel)
        self.assertIn("visible: active", panel)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_history_controls_and_classic_themes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "clock panel"
            root.mkdir()
            for name in ("i18n", "themes"):
                (root.parent / name).symlink_to(ROOT / name, target_is_directory=True)
            for name in ("core", "ui"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            mod = root / "modules/clock"
            shutil.copytree(MODULE, mod)
            shell = root / "shell.qml"
            shell.write_text(QML_CLOCK.replace("WIDGET_URL", json.dumps((mod / "Widget.qml").as_uri()))
                             .replace("PANEL_URL", json.dumps((mod / "Panel.qml").as_uri())))
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved Quickshell, fixed local test fixture
                [QS, "-p", str(shell), "--no-color"], env=env,
                capture_output=True, text=True, timeout=12,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("CLOCK_PANEL_PASSED", output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign",
                          "activeFocusOnTab"):
                self.assertNotIn(error, output)


QML_CLOCK = r'''
import QtQuick
import QtTest
import Quickshell
import qs.core

ShellRoot {
    id: root
    readonly property date now: new Date(2026, 11, 16, 10, 30)
    readonly property var alone: ({clock: {date: root.now}})
    readonly property var full: ({clock: {date: root.now}, notifications: center})
    property int added: 0

    function require(condition, message) {
        if (!condition)
            throw new Error(message);
    }
    function find(item, name) {
        if (item.objectName === name)
            return item;
        for (const child of item.children) {
            const match = find(child, name);
            if (match)
                return match;
        }
        return null;
    }
    function part(name) { return find(panel.item, name); }
    function collect(item, name, found) {
        if (item.objectName === name)
            found.push(item);
        for (const child of item.children)
            collect(child, name, found);
        return found;
    }
    // Remove buttons from top to bottom, whatever the order they were created in.
    function removers() {
        const y = item => item.mapToItem(panel.item, 0, 0).y;
        return collect(panel.item, "notificationRemove", []).sort((a, b) => y(a) - y(b));
    }
    function noticeOf(item) {
        while (item.notificationId === undefined)
            item = item.parent;
        return item.notificationId;
    }
    function kept(notificationId) {
        for (let index = 0; index < center.history.count; index++)
            if (center.history.get(index).notificationId === notificationId)
                return true;
        return false;
    }
    function verifyArrivals() {
        add(3);
        const target = removers()[1];
        const notice = noticeOf(target);
        target.forceActiveFocus();
        add(1);
        require(window.activeFocusItem === target, "un aviso nuevo roba el foco");
        keys.keyClick(Qt.Key_Space);
        keys.wait(100);
        require(center.history.count === 3 && !kept(notice), "Espacio quita el aviso enfocado");
        center.clearHistory();
        keys.wait(100);
    }
    function add(total) {
        for (let index = 0; index < total; index++) {
            added++;
            center.history.insert(0, {notificationId: added, app: "App", summary: "s" + added, body: "b",
                icon: "", critical: added === 1, time: root.now.getTime()});
        }
        keys.wait(100);
    }
    function show(services) {
        panel.item.services = services;
        keys.wait(100);
    }

    TestCase { id: keys; when: false }

    QtObject {
        id: center
        property bool doNotDisturb: false
        readonly property bool silenced: doNotDisturb && Theme.eleven
        readonly property ListModel history: ListModel {}
        function forget(notificationId) {
            for (let index = history.count - 1; index >= 0; index--)
                if (history.get(index).notificationId === notificationId)
                    history.remove(index);
        }
        function clearHistory() { history.clear(); }
    }

    Window {
        id: window
        visible: true
        width: 400
        height: 800
        Loader { id: panel }
        Loader { id: bar; y: 700 }
    }

    function verify() {
        Theme.themeName = "retro-terminal";
        panel.setSource(PANEL_URL, {settings: {}, screen: null, services: root.alone});
        bar.setSource(WIDGET_URL, {settings: {}, screen: null, services: root.full});
        keys.wait(100);
        const classicHeight = panel.item.implicitHeight;
        require(panel.item.implicitWidth === 280 && !part("notificationsList"), "calendario clásico");
        center.doNotDisturb = true;
        add(2);
        show(root.full);
        require(panel.item.implicitWidth === 280 && panel.item.implicitHeight === classicHeight,
            "tamaño clásico con servicio");
        require(!part("notificationCenter").visible && !part("notificationsDnd"), "historial en tema clásico");
        require(bar.item.icon === "", "icono de silencio en tema clásico");
        center.doNotDisturb = false;
        center.clearHistory();

        Theme.themeName = "eleven";
        keys.wait(100);
        require(panel.item.implicitWidth === 340, "ancho Eleven: " + panel.item.implicitWidth);
        // Eleven has its own font, so its calendar is not as tall as the classic one.
        show(root.alone);
        const calendarHeight = panel.item.implicitHeight;
        show(root.full);
        require(part("notificationsEmpty").visible && !part("notificationsList").visible, "estado vacío");
        require(!part("notificationsClear").interactive, "borrar todo sin avisos");

        add(3);
        const list = part("notificationsList");
        require(list.visible && list.count === 3 && !part("notificationsEmpty").visible, "lista");
        add(20);
        require(list.height === Theme.notificationListMaxHeight, "alto máximo: " + list.height);

        const dnd = part("notificationsDnd");
        dnd.forceActiveFocus();
        keys.keyClick(Qt.Key_Space);
        require(center.doNotDisturb && dnd.switchChecked, "activar con teclado");
        require(bar.item.icon === Icons.glyph("notifications-off"), "icono junto a la hora");
        keys.keyClick(Qt.Key_Space);
        require(!center.doNotDisturb && bar.item.icon === "", "desactivar con teclado");

        const remove = part("notificationRemove");
        remove.forceActiveFocus();
        const before = center.history.count;
        keys.keyClick(Qt.Key_Space);
        require(center.history.count === before - 1, "quitar con teclado");
        require(dnd.activeFocus, "foco perdido al quitar");

        const clear = part("notificationsClear");
        clear.forceActiveFocus();
        keys.keyClick(Qt.Key_Return);
        keys.wait(100);
        require(center.history.count === 0 && part("notificationsEmpty").visible, "borrar todo");
        require(dnd.activeFocus, "foco perdido al borrar todo");

        verifyArrivals();
        dnd.forceActiveFocus();

        const withHistory = panel.item.implicitHeight;
        show(root.alone);
        require(!part("notificationsDnd") && !part("notificationCenter").visible, "sin servicio");
        require(panel.item.implicitHeight < withHistory && panel.item.implicitHeight === calendarHeight,
            "solo calendario: " + panel.item.implicitHeight);

        // Back from Eleven, the classic panel is exactly what it was.
        show(root.full);
        Theme.themeName = "retro-terminal";
        keys.wait(100);
        require(panel.item.implicitWidth === 280 && panel.item.implicitHeight === classicHeight,
            "clásico tras Eleven: " + panel.item.implicitHeight);

        panel.active = false;
        bar.active = false;
        keys.wait(50);
    }

    Timer {
        interval: 200
        running: true
        onTriggered: {
            try {
                root.verify();
                console.log("CLOCK_PANEL_PASSED");
                Qt.exit(0);
            } catch (error) {
                console.error(error);
                Qt.exit(1);
            }
        }
    }
}
'''


if __name__ == "__main__":
    unittest.main()
