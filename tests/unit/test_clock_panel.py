import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "shell/modules/clock"
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

sys.path.insert(0, str(ROOT / "lib"))
from swayshell import system_information
from swayshell.i18n import using_language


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

    def test_twelve_hour_clock_is_opt_in(self):
        manifest = json.loads((MODULE / "module.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["settings"].get("use-12-hour"), {"type": "bool", "default": False})
        history = (MODULE / "ElevenNotifications.qml").read_text(encoding="utf-8")
        self.assertIn('twelveHour ? "h:mm Ap" : "HH:mm"', history)
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn('twelveHour: calendar.settings["use-12-hour"] === true', panel)

    def test_system_information_follows_the_chosen_clock(self):
        afternoon = datetime(2026, 1, 2, 13, 5)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"XDG_CONFIG_HOME": directory}):
            config = Path(directory) / "swayshell/config.json"
            config.parent.mkdir()
            self.assertEqual(system_information.format_date_time(afternoon), "2026-01-02 13:05")
            config.write_text(json.dumps({"modules": {"clock": {"settings": {"use-12-hour": True}}}}),
                              encoding="utf-8")
            for language, hour, expected in (
                    ("es", 0, "12:05 a.\u00a0m."), ("es", 13, "1:05 p.\u00a0m."),
                    ("en", 9, "9:05 AM"), ("en", 12, "12:05 PM")):
                with using_language(language):
                    self.assertEqual(system_information.format_date_time(afternoon.replace(hour=hour)),
                                     "2026-01-02 " + expected)
            for text in (json.dumps({"modules": {"clock": {"settings": {"use-12-hour": False}}}}), "{"):
                config.write_text(text, encoding="utf-8")
                self.assertEqual(system_information.format_date_time(afternoon), "2026-01-02 13:05")

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_start_time_zone_page_is_pressed_focused_and_saved(self):
        config = self.run_start_probe("{}", read_fails=False)
        self.assertIs(json.loads(config)["modules"]["clock"]["settings"]["use-12-hour"], True)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_start_time_zone_page_says_why_the_settings_were_not_read(self):
        self.assertEqual(self.run_start_probe("{", read_fails=True), "{")

    def run_start_probe(self, config_text, *, read_fails):
        """Run Start's time zone page over the real writer and CLI; returns the saved config.json."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = root / "shell"
            session.mkdir()
            for name in ("core", "modules"):
                shutil.copytree(ROOT / "shell" / name, session / name)
            for name in ("ui", "icons"):
                (session / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            for name in ("i18n", "themes", "bin", "lib", "config"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            zones = json.dumps({"terminal": True, "zones": ["UTC"], "removals": {}})
            (session / "modules/startmenu/maintenance.py").write_text(f"print({zones!r})\n", encoding="utf-8")
            # The writer's command without the user manager: what follows "--" runs as it is.
            launcher = root / "systemd-run"
            launcher.write_text('#!/bin/sh\nwhile [ "$1" != -- ]; do shift; done\nshift\nexec "$@"\n',
                                encoding="utf-8")
            launcher.chmod(0o700)
            service = session / "core/ConfigurationWriterService.qml"
            source = service.read_text(encoding="utf-8")
            self.assertIn('"/usr/bin/systemd-run"', source)
            service.write_text(source.replace('"/usr/bin/systemd-run"', json.dumps(str(launcher))),
                               encoding="utf-8")
            (session / "shell.qml").write_text(QML_START, encoding="utf-8")
            config = root / "home-config/swayshell/config.json"
            config.parent.mkdir(parents=True)
            config.write_text(config_text, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CONFIG_HOME": str(root / "home-config"), "XDG_STATE_HOME": str(root / "state"),
                   "XDG_DATA_HOME": str(root / "data"), "XDG_CACHE_HOME": str(root / "cache"),
                   "CLOCK_READ_FAILS": "1" if read_fails else "",
                   "QT_LOGGING_RULES": "qml.debug=true;js.debug=true"}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group([QS, "-p", str(session / "shell.qml"), "--no-color"], env=env, timeout=30)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("CLOCK_START_PASSED", output)
            self.assertNotIn("TypeError", output)
            self.assertNotIn("ReferenceError", output)
            return config.read_text(encoding="utf-8")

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
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory,
                   "QT_LOGGING_RULES": "qml.debug=true;js.debug=true"}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell), "--no-color"], env=env,
                timeout=30,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("CLOCK_PANEL_PASSED", output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign",
                          "activeFocusOnTab", "WARN scene"):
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
    function insert(app) {
        added++;
        center.history.insert(0, {notificationId: added, app: app, summary: "s" + added, body: "b",
            icon: "", critical: added === 1, time: root.now.getTime()});
    }
    function add(total, app) {
        for (let index = 0; index < total; index++)
            insert(app === undefined ? "App" : app);
        keys.wait(100);
    }
    function rowOf(item) {
        while (item.rowKey === undefined)
            item = item.parent;
        return item;
    }
    function shownAt(item) { return item.mapToItem(part("notificationsList"), 0, 0).y; }
    // Folding, unfolding and arrivals while the list is scrolled.
    function verifyScrolledGroups() {
        const list = part("notificationsList");
        const names = [];
        for (let index = 0; index < 20; index++) {
            names.push("App" + index);
            insert(names[index]);
        }
        keys.wait(100);
        // Every group closed but the oldest, so the only entry is far below the headers on screen.
        list.parent.collapsed = names.slice(1);
        list.parent.sync();
        keys.wait(100);

        const pressed = headers()[4];
        list.contentY = rowOf(headers()[3]).y;
        keys.wait(100);
        let seen = shownAt(pressed);
        for (const expected of [2, 1]) {
            keys.mouseClick(pressed);
            keys.wait(100);
            require(removers().length === expected, "plegar con la lista desplazada: " + removers().length);
            require(Math.abs(shownAt(pressed) - seen) < 0.5, "la cabecera pulsada se mueve: " + shownAt(pressed));
        }

        // Only headers left: neither a new app nor a growing group moves the reading.
        list.parent.collapsed = names;
        list.parent.sync();
        keys.wait(100);
        require(removers().length === 0, "quedan avisos desplegados");
        const read = headers()[5];
        seen = shownAt(read);
        add(1, "New");
        require(Math.abs(shownAt(read) - seen) < 0.5, "un aviso de otra app mueve las cabeceras");
        const first = headers().find(header => shownAt(header) + header.height > 0);
        const second = headers()[headers().indexOf(first) + 1];
        seen = shownAt(second);
        add(1, appOf(first));
        require(Math.abs(shownAt(second) - seen) < 0.5, "el grupo que crece arrastra la lectura");

        // A focused row that disappears hands the keyboard to the panel.
        center.clearHistory();
        keys.wait(100);
        add(1, "Mail");
        headers()[0].forceActiveFocus(Qt.TabFocusReason);
        center.forgetApp("Mail");
        keys.wait(100);
        require(part("notificationsDnd").activeFocus, "foco perdido al desaparecer la cabecera");
        add(1, "Mail");
        removers()[0].forceActiveFocus(Qt.TabFocusReason);
        center.clearHistory();
        keys.wait(100);
        require(part("notificationsDnd").activeFocus, "foco perdido al desaparecer el aviso");
    }
    // Group headers from top to bottom.
    function headers() {
        const y = item => item.mapToItem(panel.item, 0, 0).y;
        return collect(panel.item, "notificationGroup", []).sort((a, b) => y(a) - y(b));
    }
    function appOf(item) {
        while (item.rowKey === undefined)
            item = item.parent;
        return item.app;
    }
    function apps() { return headers().map(appOf).join(); }
    function groupClear(app) {
        return collect(panel.item, "notificationGroupClear", []).find(item => appOf(item) === app);
    }
    function verifyGroups() {
        add(2, "Mail");
        add(1, "Chat");
        add(1, "Mail");
        require(apps() === "Mail,Chat", "grupos: " + apps());
        require(removers().length === 4, "todo desplegado al empezar");

        const mail = headers()[0];
        mail.forceActiveFocus(Qt.TabFocusReason);
        keys.keyClick(Qt.Key_Return);
        keys.wait(100);
        require(removers().length === 1 && center.history.count === 4, "plegar un grupo");
        require(window.activeFocusItem === mail, "foco perdido al plegar");
        add(1, "Chat");
        require(apps() === "Chat,Mail" && removers().length === 2, "el grupo más reciente arriba: " + apps());
        require(window.activeFocusItem === mail, "foco perdido al reordenar");
        keys.keyClick(Qt.Key_Space);
        keys.wait(100);
        require(removers().length === 5, "desplegar");
        // The keypad Enter acts on the header as Return does.
        keys.keyClick(Qt.Key_Enter);
        keys.wait(100);
        require(removers().length === 2, "plegar con el Intro numérico: " + removers().length);
        keys.keyClick(Qt.Key_Enter);
        keys.wait(100);
        require(removers().length === 5 && window.activeFocusItem === mail, "desplegar con el Intro numérico");
        keys.keyClick(Qt.Key_Tab);
        require(window.activeFocusItem === groupClear("Mail"), "Tab hasta borrar el grupo");
        keys.keyClick(Qt.Key_Tab);
        require(appOf(window.activeFocusItem) === "Mail" && window.activeFocusItem.objectName
            === "notificationRemove", "Tab hasta el primer aviso del grupo");

        // A new notice moves its whole group up; the focused entry goes with it.
        add(1, "Mail");
        const lower = removers()[removers().length - 1];
        lower.forceActiveFocus(Qt.TabFocusReason);
        add(1, "Chat");
        require(apps() === "Chat,Mail", "orden tras el aviso: " + apps());
        require(window.activeFocusItem === lower, "un aviso nuevo de otro grupo roba el foco");

        // Collapsing with the pointer while an entry has the keyboard keeps it in the panel.
        removers()[0].forceActiveFocus(Qt.TabFocusReason);
        part("notificationsList").contentY = 0;
        const chat = headers()[0];
        keys.mouseClick(chat);
        keys.wait(100);
        require(window.activeFocusItem === chat && removers().length === 4, "plegar con el puntero");

        const clear = groupClear("Chat");
        clear.forceActiveFocus(Qt.TabFocusReason);
        keys.keyClick(Qt.Key_Return);
        keys.wait(100);
        require(apps() === "Mail" && center.history.count === 4, "borrar el grupo: " + apps());
        require(part("notificationsDnd").activeFocus, "foco perdido al borrar el grupo");
        // A cleared app starts expanded again.
        add(1, "Chat");
        require(removers().length === 5, "grupo borrado vuelve plegado");
        center.clearHistory();
        keys.wait(100);
        require(headers().length === 0, "cabeceras tras borrar todo");
        verifyScrolledGroups();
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
        // The system report takes AM/PM from the catalog: it must be what the bar gets from the locale.
        const marks = () => require(I18n.locale.amText === I18n.t("clock.am") && I18n.locale.pmText
            === I18n.t("clock.pm"), "AM/PM: " + JSON.stringify([I18n.locale.amText, I18n.locale.pmText]));
        marks();
        I18n.language = "es";
        keys.wait(100);
        marks();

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
        function forgetApp(app) {
            for (let index = history.count - 1; index >= 0; index--)
                if (history.get(index).app === app)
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
        require(bar.item.text === "10:30", "reloj de 24 h por defecto: " + bar.item.text);
        bar.item.settings = {"use-12-hour": true};
        require(bar.item.text.startsWith("10:30 "), "reloj de 12 h: " + bar.item.text);
        bar.item.settings = {"use-12-hour": true, "show-date": true};
        require(bar.item.text.indexOf(" · 10:30 ") > 0, "fecha y reloj de 12 h: " + bar.item.text);
        bar.item.settings = {};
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
        verifyGroups();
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

QML_START = r'''
import QtQuick
import QtTest
import Quickshell
import qs.core
import "modules/startmenu" as Start

ShellRoot {
    id: root

    function require(condition, message) {
        if (!condition)
            throw new Error(message);
    }
    function until(condition, message) {
        for (let tries = 0; !condition(); tries++) {
            require(tries < 200, message);
            keys.wait(50);
        }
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

    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        function refreshHibernate() {}
        function can(action) { return true; }
        function offered(action) { return true; }
        function needsConfirmation(action) { return true; }
        function cancel() {}
    }
    ConfigurationWriterService { id: writer }

    Window {
        id: window
        visible: true
        width: 800
        height: 700
        TestCase { id: keys; when: false }
        Start.Panel {
            id: panel
            width: implicitWidth
            height: implicitHeight
            settings: ({})
            screen: ({name: "OUT-1", width: 800, height: 700})
            services: ({power: power, settingsWriter: writer})
        }
    }

    function verify() {
        const search = find(panel, "menuSearch");
        const hours24 = find(panel, "hourFormat-24");
        const hours12 = find(panel, "hourFormat-12");
        until(() => panel.maintenanceData.zones?.length === 1, "sin zonas");
        panel.setPage("timezone");
        require(hours24.visible && hours12.visible, "sin selector en la zona horaria");
        if (Quickshell.env("CLOCK_READ_FAILS")) {
            until(() => panel.statusMessage === I18n.t("settings.load_failed"), "sin el motivo de la lectura");
            require(!hours24.interactive && !hours12.interactive, "selector activo sin configuración");
            require(!hours24.checked && !hours12.checked, "formato marcado sin configuración");
            return;
        }
        until(() => hours24.checked && hours24.interactive, "24 h sin marcar al leer");

        window.requestActivate();
        search.forceActiveFocus();
        const tab = expected => {
            keys.keyClick(Qt.Key_Tab);
            require(window.activeFocusItem === expected, "Tab no llega a " + expected.objectName);
        };
        const backtab = expected => {
            keys.keyClick(Qt.Key_Backtab, Qt.ShiftModifier);
            require(window.activeFocusItem === expected, "Mayús+Tab no llega a " + expected.objectName);
        };
        const close = find(panel, "menuClose");
        backtab(close);
        backtab(hours12);
        backtab(hours24);
        backtab(search);
        tab(hours24);
        tab(hours12);
        tab(close);
        tab(search);

        tab(hours24);
        tab(hours12);
        keys.keyClick(Qt.Key_Space);
        until(() => hours12.checked && hours12.interactive, "12 h sin guardar con el teclado");
        require(window.activeFocusItem === hours12, "foco perdido al guardar");
        keys.mouseClick(hours24);
        until(() => hours24.checked && hours24.interactive, "24 h sin guardar con el puntero");
        keys.mouseClick(hours12);
        until(() => hours12.checked && hours12.interactive, "12 h sin guardar con el puntero");

        panel.setPage("root");
        require(window.activeFocusItem === search, "foco en una opción oculta");
        writer.messageKey = "settings.apply_failed";
        panel.setPage("timezone");
        require(panel.statusMessage !== I18n.t("settings.apply_failed"), "error heredado de otra página");
        writer.messageKey = "settings.apply_failed";
        require(panel.statusMessage === I18n.t("settings.apply_failed"), "error al guardar sin mostrar");
    }

    Timer {
        interval: 200
        running: true
        onTriggered: {
            try {
                root.verify();
                console.log("CLOCK_START_PASSED");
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
