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
    def test_history_loads_only_for_themes_with_a_center_and_a_service(self):
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("active: Theme.notificationCenter && (!card.history || !!calendar.services.notifications)",
                      panel)
        self.assertIn("visible: body.active", panel)
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        self.assertIn("readonly property bool notificationCenter: eleven || crystal", theme)

    def test_week_numbers_are_an_opt_in_setting(self):
        manifest = json.loads((MODULE / "module.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["settings"].get("show-week-numbers"), {"type": "bool", "default": False})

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
    function entryOf(item) {
        while (item.notificationId === undefined)
            item = item.parent;
        return item;
    }
    function noticeOf(item) { return entryOf(item).notificationId; }
    function kept(notificationId) {
        for (let index = 0; index < center.history.count; index++)
            if (center.history.get(index).notificationId === notificationId)
                return true;
        return false;
    }
    function fullyShown(item) {
        const list = part("notificationsList");
        const entry = entryOf(item);
        const top = entry.mapToItem(list, 0, 0).y;
        return top >= -0.5 && top + entry.height <= list.height + 0.5;
    }
    // Tab follows the visual order, and the focused entry is never left out of view.
    function verifyTabOrder() {
        const expected = removers();
        require(expected.length === center.history.count, "botones de quitar: " + expected.length);
        expected[0].forceActiveFocus(Qt.TabFocusReason);
        for (let index = 0; index < expected.length; index++) {
            if (index > 0)
                keys.keyClick(Qt.Key_Tab);
            require(window.activeFocusItem === expected[index],
                "Tab en el aviso " + index + " de " + expected.length);
            require(fullyShown(expected[index]), "aviso enfocado fuera de vista: " + index);
        }
        for (let index = expected.length - 2; index >= 0; index--) {
            keys.keyClick(Qt.Key_Tab, Qt.ShiftModifier);
            require(window.activeFocusItem === expected[index], "Mayús+Tab en el aviso " + index);
            require(fullyShown(expected[index]), "aviso enfocado fuera de vista: " + index);
        }
    }
    function verifyArrivals() {
        add(3);
        add(1);
        verifyTabOrder();
        center.clearHistory();
        keys.wait(100);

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

    function days() { return collect(panel.item, "calendarDay", []); }
    function todays() {
        const marked = [];
        days().forEach((cell, index) => { if (cell.isToday) marked.push(index); });
        return marked;
    }
    function weeks() {
        return collect(panel.item, "calendarWeek", []).filter(item => item.visible).map(item => item.text).join();
    }
    function caption(name) { return part(name).text; }
    function press(name, key) {
        const button = part(name);
        button.forceActiveFocus();
        keys.keyClick(key);
        keys.wait(100);
        require(window.activeFocusItem === button, "foco perdido en " + name);
    }
    function verifyCalendar() {
        const cells = days();
        require(cells.length === 42, "celdas: " + cells.length);
        require(cells[0].day.getMonth() === 10 && cells[0].day.getDate() === 30 && !cells[0].inMonth,
            "primera celda");
        require(cells[1].day.getMonth() === 11 && cells[1].day.getDate() === 1 && cells[1].inMonth,
            "segunda celda");
        require(todays().length === 1 && cells[todays()[0]].day.getDate() === 16, "hoy: " + todays());
        const mark = find(cells[todays()[0]], "todayMark");
        require(mark.visible && Qt.colorEqual(mark.color, Theme.accent), "círculo de hoy");
        require(caption("calendarDate") === "miércoles 16 de diciembre de 2026", caption("calendarDate"));
        require(caption("calendarMonth") === "diciembre 2026", caption("calendarMonth"));
        require(caption("calendarWeekday") === I18n.locale.dayName(1, Locale.ShortFormat),
            "semana desde el lunes");

        const height = panel.item.implicitHeight;
        const width = panel.item.implicitWidth;
        press("calendarNext", Qt.Key_Space);
        require(caption("calendarMonth") === "enero 2027", caption("calendarMonth"));
        require(days()[0].day.getDate() === 28, "primer día de enero: " + days()[0].day.getDate());
        require(todays().length === 0, "hoy fuera de la rejilla");
        require(panel.item.implicitHeight === height, "alto al cambiar de mes");
        press("calendarPrevious", Qt.Key_Space);
        press("calendarPrevious", Qt.Key_Return);
        require(caption("calendarMonth") === "noviembre 2026", caption("calendarMonth"));
        require(panel.item.implicitHeight === height, "alto en noviembre");
        press("calendarToday", Qt.Key_Return);
        require(caption("calendarMonth") === "diciembre 2026", caption("calendarMonth"));

        require(weeks() === "", "semanas sin el ajuste: " + weeks());
        panel.item.settings = {"show-week-numbers": true};
        keys.wait(100);
        require(weeks() === "49,50,51,52,53,1", "semanas de diciembre: " + weeks());
        require(panel.item.implicitWidth === width && panel.item.implicitHeight === height,
            "tamaño con semanas");
        press("calendarNext", Qt.Key_Space);
        require(weeks() === "53,1,2,3,4,5", "semanas de enero: " + weeks());
        press("calendarToday", Qt.Key_Space);
        panel.item.settings = {};
        keys.wait(100);
        require(weeks() === "", "semanas tras quitar el ajuste");

        I18n.language = "en";
        keys.wait(100);
        require(caption("calendarDate") === "Wednesday December 16, 2026", caption("calendarDate"));
        require(days()[0].day.getDay() === 1
            && caption("calendarWeekday") === I18n.locale.dayName(1, Locale.ShortFormat), "lunes en inglés");
        I18n.language = "es";

        // The month was chosen by hand, so it stays while the day moves on.
        show({clock: {date: new Date(2027, 0, 1, 0, 0)}});
        require(todays().join() === "32", "cambio de día: " + todays());
        show(root.alone);
    }
    function verifyClassic() {
        const height = panel.item.implicitHeight;
        panel.item.settings = {"show-week-numbers": true};
        keys.wait(100);
        require(panel.item.implicitWidth === 280 && panel.item.implicitHeight === height,
            Theme.themeName + " con semanas: " + panel.item.implicitHeight);
        require(part("classicCalendar").visible && days().length === 0, "calendario de " + Theme.themeName);
        panel.item.settings = {};
        keys.wait(100);
    }

    TestCase { id: keys; when: false }

    QtObject {
        id: center
        property bool doNotDisturb: false
        readonly property bool silenced: doNotDisturb && Theme.notificationCenter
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
        verifyClassic();
        Theme.themeName = "cielo";
        keys.wait(100);
        verifyClassic();

        verifyCenter("eleven", classicHeight);
        verifyCenter("crystalshell", classicHeight);

        panel.active = false;
        bar.active = false;
        keys.wait(50);
    }
    // Eleven puts the history above the calendar; CrystalShell below it, each on its own card.
    function verifyLayout(crystal) {
        const history = part("notificationCenter");
        const calendar = part("elevenCalendar");
        const y = item => item.mapToItem(panel.item, 0, 0).y;
        if (crystal)
            require(y(calendar) + calendar.height <= y(history), "el calendario no va primero");
        else
            require(y(history) + history.height <= y(calendar), "el historial no va primero");
        for (const block of [history, calendar]) {
            require(block.border.width === (crystal ? 1 : 0), "borde de la tarjeta");
            require(Qt.colorEqual(block.color, crystal ? Theme.controlFill(block) : Theme.clear),
                "fondo de la tarjeta");
        }
    }
    function verifyCenter(style, classicHeight) {
        const crystal = style === "crystalshell";
        Theme.themeName = style;
        show(root.alone);
        require(panel.item.implicitWidth === 340, "ancho de " + style + ": " + panel.item.implicitWidth);
        // These themes have their own font, so the calendar is not as tall as the classic one.
        const calendarHeight = panel.item.implicitHeight;
        require(!part("classicCalendar").visible, "calendario clásico en " + style);
        verifyCalendar();
        show(root.full);
        require(part("notificationsEmpty").visible && !part("notificationsList").visible, "estado vacío");
        require(!part("notificationsClear").interactive, "borrar todo sin avisos");
        verifyLayout(crystal);

        add(3);
        const list = part("notificationsList");
        require(list.visible && removers().length === 3 && !part("notificationsEmpty").visible, "lista");
        add(20);
        require(list.height === Theme.notificationListMaxHeight, "alto máximo: " + list.height);
        // 768 px screen - 48 px bar - 12 px gap - 8 px of inner margin.
        require(panel.item.implicitHeight <= 700, "alto con historial: " + panel.item.implicitHeight);
        verifyLayout(crystal);
        // Further down the list a new entry does not move what is being read.
        const reading = entryOf(removers()[10]);
        list.contentY = reading.y;
        keys.wait(100);
        const seen = reading.mapToItem(list, 0, 0).y;
        add(1);
        require(Math.abs(reading.mapToItem(list, 0, 0).y - seen) < 0.5, "un aviso nuevo mueve la lectura");
        // At the top the newest one shows up.
        list.contentY = 0;
        add(1);
        require(list.contentY === 0, "arriba del todo no se ve el aviso nuevo");
        verifyTabOrder();
        // A new entry pushes the focused one down: it keeps the keyboard and stays in view.
        const lowest = removers()[removers().length - 1];
        lowest.forceActiveFocus(Qt.TabFocusReason);
        add(1);
        require(window.activeFocusItem === lowest, "un aviso nuevo roba el foco con la lista llena");
        require(fullyShown(lowest), "un aviso nuevo saca de la vista al enfocado");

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

        // Back to a classic theme, the panel is exactly what it was.
        show(root.full);
        Theme.themeName = "retro-terminal";
        keys.wait(100);
        require(panel.item.implicitWidth === 280 && panel.item.implicitHeight === classicHeight,
            "clásico tras " + style + ": " + panel.item.implicitHeight);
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
