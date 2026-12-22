import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SHELL = ROOT / "shell"
MODULE = SHELL / "modules/tray"
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile
sys.path.insert(0, str(ROOT / "lib"))
from swayshell.config import validate_config
from swayshell.manifest import discover
from swayshell.resolve import resolve
from tests.unit.probe_process import run_in_group


class TrayTests(unittest.TestCase):
    def test_manifest_is_opt_in_and_offline(self):
        manifests, errors = discover(MODULE.parent, official_roots=(MODULE.parent,))
        self.assertEqual(errors, {})
        self.assertIs(manifests["tray"]["network"], False)
        defaults = validate_config(json.loads((ROOT / "config/config.default.json").read_text()))

        for choice in ({}, {"theme": {"name": "eleven"}}):
            with self.subTest(choice=choice):
                runtime, _ = resolve(validate_config(choice, defaults), manifests, errors, {})
                self.assertNotIn("tray", runtime["modules"])

        config = validate_config({"modules": {"tray": {"enabled": True}}}, defaults)
        runtime, report = resolve(config, manifests, errors, {})
        self.assertEqual(next(row for row in report if row["id"] == "tray")["status"], "active")
        self.assertIn(["tray"], runtime["layout"]["right"])
        entry = runtime["modules"]["tray"]
        for key, filename in (("widget", "Widget.qml"), ("panel", "Panel.qml")):
            self.assertEqual(entry[key], (MODULE / filename).as_uri())

    def test_the_service_is_the_only_tray_code_and_loads_only_with_the_module(self):
        shell = (SHELL / "shell.qml").read_text(encoding="utf-8")
        self.assertRegex(shell, r'Loader \{\s+id: trayLoader\s+active: root\.runtime\.modules\.tray !== undefined'
                                r'\s+source: Qt\.resolvedUrl\("core/TrayService\.qml"\)\s+\}')
        self.assertIn("tray: trayLoader.item", shell)
        sources = {path: path.read_text(encoding="utf-8") for path in SHELL.rglob("*.qml")}
        self.assertEqual([path for path, text in sources.items() if "TrayService" in text], [SHELL / "shell.qml"])
        self.assertEqual([path for path, text in sources.items() if "SystemTray" in text],
                         [SHELL / "core/TrayService.qml"])
        for path in MODULE.glob("*.qml"):
            with self.subTest(path=path.name):
                self.assertNotIn("import Quickshell", sources[path])
                self.assertNotIn("radius: height / 2", sources[path])

    def probe(self, template):
        """Run a probe against a private copy of the module, without any reachable session bus."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "tray shell"
            root.mkdir()
            for name in ("i18n", "themes"):
                (root.parent / name).symlink_to(ROOT / name, target_is_directory=True)
            for name in ("core", "ui"):
                (root / name).symlink_to(SHELL / name, target_is_directory=True)
            shutil.copytree(MODULE, root / "modules/tray")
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
        for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign",
                      "invalid context"):
            self.assertNotIn(error, output)
        payload = next((line.split("TRAY ", 1)[1] for line in output.splitlines() if "TRAY " in line), None)
        self.assertIsNotNone(payload, output)
        return json.loads(payload)

    def assert_checks(self, checks):
        self.assertEqual([name for name, passed in checks.items() if not passed], [], checks)

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_widget_chevron_follows_the_bar_side_and_reports_attention(self):
        self.assert_checks(self.probe(WIDGET_PROBE))

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_panel_grid_menu_and_keyboard(self):
        self.assert_checks(self.probe(PANEL_PROBE))

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_real_service_without_a_bus(self):
        self.assert_checks(self.probe(SERVICE_PROBE))


WIDGET_PROBE = """
import QtQuick
import Quickshell
import qs.core
import "modules/tray" as Tray
ShellRoot {
    QtObject {
        id: fake
        property var items: []
        property bool attention: false
    }
    Window {
        visible: true; width: 200; height: 100
        Tray.Widget {
            id: widget
            settings: ({}); screen: ({name: "TEST"}); services: ({tray: fake}); hasPanel: true
            width: implicitWidth; height: implicitHeight
        }
    }
    Timer {
        interval: 200; running: true
        onTriggered: {
            const checks = {
                hiddenWithoutItems: !widget.available,
                tooltip: widget.tooltip === I18n.t("tray.show_hidden") && widget.tooltip !== "tray.show_hidden"
            };
            fake.items = [{}];
            checks.shownWithItems = widget.available;
            const chevrons = {bottom: "chevron-up", top: "chevron-down", left: "next", right: "previous"};
            for (const side in chevrons) {
                widget.barPosition = side;
                checks["icon-" + side] = widget.icon !== "" && widget.icon === Icons.glyph(chevrons[side]);
            }
            checks.normal = widget.visualState === "";
            fake.attention = true;
            checks.attention = widget.visualState === "warning";
            widget.services = ({});
            checks.hiddenWithoutService = !widget.available && widget.visualState === "";
            console.log("TRAY " + JSON.stringify(checks));
            Qt.quit();
        }
    }
}
"""

PANEL_PROBE = """
import QtQuick
import QtTest
import Quickshell
import qs.core
import "modules/tray" as Tray
ShellRoot {
    id: root
    property var log: []
    property int closes: 0
    property int escapes: 0
    property int step: 0
    property var checks: ({})
    function record(entry) { root.log = root.log.concat([entry]); }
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
    function click(name, button) {
        const item = get(name);
        mouse.mouseClick(item, item.width / 2, item.height / 2, button ?? Qt.LeftButton);
    }

    QtObject {
        id: fake
        property var mail: ({name: "<b>Mail</b>", onlyMenu: false, hasMenu: true})
        property var chat: ({name: "Chat", onlyMenu: true, hasMenu: true})
        property var items: [mail, chat]
        property bool attention: false
        property var rootEntries: [
            {text: "<b>Open</b>", enabled: true},
            {text: "", enabled: true, isSeparator: true},
            {text: "Offline", enabled: false},
            {text: "More", enabled: true, hasChildren: true, children: [{text: "Deep", enabled: true}]},
            {text: "Muted", enabled: true, kind: "check", checkState: Qt.Checked}
        ]
        property var entries: []
        property int depth: 0
        property string menuTitle: ""
        function itemName(item) { return item.name; }
        function iconSource(item) { return ""; }
        function toggleKind(entry) { return entry?.kind ?? ""; }
        function activate(item) {
            root.record("activate:" + item.name);
            if (item.onlyMenu) { openMenu(item); return false; }
            return true;
        }
        function secondary(item) { root.record("secondary:" + item.name); }
        function openMenu(item) {
            root.record("menu:" + item.name);
            entries = rootEntries; menuTitle = item.name; depth = 1;
        }
        function enterMenu(entry) {
            root.record("enter:" + entry.text);
            entries = entry.children; menuTitle = entry.text; depth = 2;
        }
        function back() {
            root.record("back");
            if (depth > 1) { entries = rootEntries; depth = 1; } else closeMenu();
        }
        function closeMenu() { depth = 0; entries = []; menuTitle = ""; }
        function trigger(entry) {
            if (entry.isSeparator || !entry.enabled || entry.hasChildren) return false;
            root.record("trigger:" + entry.text);
            return true;
        }
    }

    Window {
        id: window
        visible: true; width: 400; height: 500
        onClosing: close => { root.closes++; close.accepted = false; }
        TestCase { id: mouse; when: false }
        Loader {
            id: loader
            width: item?.implicitWidth ?? 0
            height: item?.implicitHeight ?? 0
            // The panel host closes on Escape the same way, from around the panel.
            Keys.onEscapePressed: root.escapes++
            sourceComponent: Tray.Panel {
                settings: ({}); screen: ({name: "TEST"}); services: ({tray: fake})
            }
        }
    }

    property var steps: [
        () => {
            window.requestActivate();
            checks.grid = get("trayGrid").visible && !get("trayMenu").visible && !get("trayEmpty").visible;
            checks.plainName = get("trayItem-0").description === "<b>Mail</b>";
            click("trayItem-0");
            checks.leftActivatesAndCloses = took(["activate:<b>Mail</b>"]) && closes === 1;
        },
        () => {
            click("trayItem-0", Qt.MiddleButton);
            checks.middleIsSecondary = took(["secondary:<b>Mail</b>"]) && closes === 2;
        },
        () => {
            click("trayItem-0", Qt.RightButton);
            checks.rightOpensMenu = took(["menu:<b>Mail</b>"]) && closes === 2;
        },
        () => {
            checks.menuReplacesGrid = get("trayMenu").visible && !get("trayGrid").visible;
            const title = get("trayMenuTitle");
            const label = find(get("trayEntry-0"), "trayEntryText");
            checks.plainText = title.text === "<b>Mail</b>" && title.textFormat === Text.PlainText
                && label.text === "<b>Open</b>" && label.textFormat === Text.PlainText;
            checks.accessible = get("trayEntry-0").Accessible.name === "<b>Open</b>";
            checks.checkMark = find(get("trayEntry-4"), "trayEntryMark").visible
                && !find(get("trayEntry-0"), "trayEntryMark").visible;
            checks.submenuArrow = find(get("trayEntry-3"), "trayEntryArrow").visible
                && !find(get("trayEntry-0"), "trayEntryArrow").visible;
            click("trayEntry-1");
            click("trayEntry-2");
            checks.inertRows = took([]) && closes === 2;
            click("trayEntry-3");
            checks.entersSubmenu = took(["enter:More"]) && closes === 2;
        },
        () => {
            checks.submenu = find(get("trayEntry-0"), "trayEntryText").text === "Deep";
            click("trayBack");
            checks.backRow = took(["back"]) && fake.depth === 1;
        },
        () => {
            get("trayEntry-0").forceActiveFocus(Qt.TabFocusReason);
            // The application updates its open menu: same level, new rows.
            fake.entries = [{text: "Renamed", enabled: true}];
        },
        () => {
            checks.refreshKeepsFocus = fake.depth === 1 && get("trayBack").activeFocus;
            mouse.keyClick(Qt.Key_Escape);
            checks.escapeAfterRefresh = escapes === 1;
            mouse.keyClick(Qt.Key_Backspace);
            checks.backspaceAfterRefresh = took(["back"]) && fake.depth === 0;
            fake.openMenu(fake.mail);
            took(["menu:<b>Mail</b>"]);
        },
        () => {
            get("trayBack").forceActiveFocus(Qt.TabFocusReason);
            mouse.keyClick(Qt.Key_Backspace);
            checks.backspace = took(["back"]) && fake.depth === 0 && closes === 2;
        },
        () => {
            get("trayItem-0").forceActiveFocus(Qt.TabFocusReason);
            mouse.keyClick(Qt.Key_Right);
            checks.arrowRight = get("trayItem-1").activeFocus;
            mouse.keyClick(Qt.Key_Left);
            checks.arrowLeft = get("trayItem-0").activeFocus;
            mouse.keyClick(Qt.Key_Return);
            checks.returnActivates = took(["activate:<b>Mail</b>"]) && closes === 3;
            mouse.keyClick(Qt.Key_F10, Qt.ShiftModifier);
            checks.shiftF10 = took(["menu:<b>Mail</b>"]);
        },
        () => {
            checks.focusMovesToMenu = get("trayBack").activeFocus;
            mouse.keyClick(Qt.Key_Down);
            checks.arrowDown = get("trayEntry-0").activeFocus;
            mouse.keyClick(Qt.Key_Down);
            checks.arrowSkipsInert = get("trayEntry-3").activeFocus;
            mouse.keyClick(Qt.Key_Up);
            mouse.keyClick(Qt.Key_Return);
            checks.keyboardTrigger = took(["trigger:<b>Open</b>"]) && closes === 4;
            fake.closeMenu();
        },
        () => {
            checks.focusReturnsToGrid = get("trayItem-0").activeFocus;
            mouse.keyClick(Qt.Key_Menu);
            checks.menuKey = took(["menu:<b>Mail</b>"]);
        },
        () => {
            click("trayEntry-0");
            checks.clickTriggers = took(["trigger:<b>Open</b>"]) && closes === 5;
            fake.closeMenu();
        },
        () => {
            click("trayItem-1");
            checks.onlyMenu = took(["activate:Chat", "menu:Chat"]) && closes === 5 && fake.depth === 1;
            fake.closeMenu();
            fake.items = [];
        },
        () => {
            const empty = get("trayEmpty");
            checks.empty = empty.visible && !get("trayGrid").visible && empty.text === I18n.t("tray.empty")
                && empty.text !== "tray.empty";
            fake.openMenu(fake.mail);
            // The Loader deletes its item on a later event loop turn.
            loader.active = false;
        },
        () => checks.destroyClosesMenu = fake.depth === 0
    ]

    Timer {
        interval: 120; running: true; repeat: true
        onTriggered: {
            root.steps[root.step++]();
            if (root.step === root.steps.length) {
                console.log("TRAY " + JSON.stringify(root.checks));
                Qt.quit();
            }
        }
    }
}
"""

SERVICE_PROBE = """
import QtQuick
import Quickshell
import qs.core
import "modules/tray" as Tray
ShellRoot {
    id: root
    property var checks: ({})
    function find(parent, name) {
        if (!parent) return null;
        if (parent.objectName === name) return parent;
        for (const child of parent.children ?? []) {
            const found = find(child, name);
            if (found) return found;
        }
        return null;
    }
    Loader {
        id: service
        source: Qt.resolvedUrl("core/TrayService.qml")
    }
    Window {
        visible: true; width: 400; height: 500
        Loader {
            id: panel
            active: service.item !== null
            width: item?.implicitWidth ?? 0
            height: item?.implicitHeight ?? 0
            sourceComponent: Tray.Panel {
                settings: ({}); screen: ({name: "TEST"}); services: ({tray: service.item})
            }
        }
    }
    Timer {
        interval: 200; running: true
        onTriggered: {
            const tray = service.item;
            checks.loads = service.status === Loader.Ready && tray.items.length === 0 && !tray.attention;

            checks.imageIcon = tray.iconSource({icon: "image://icon/mail"}) === "image://icon/mail";
            checks.foreignIcons = ["file:///etc/passwd", "http://example.invalid/a.png",
                "https://example.invalid/a.png", "/usr/share/pixmaps/a.png", "qrc:/a.png", "", undefined]
                .every(icon => tray.iconSource({icon: icon}) === "");

            checks.names = tray.itemName({tooltipTitle: "<b>Tip</b>", title: "Title", id: "id"}) === "<b>Tip</b>"
                && tray.itemName({tooltipTitle: "", title: "Title", id: "id"}) === "Title"
                && tray.itemName({id: "app-id"}) === "app-id"
                && tray.itemName({title: "a\\u202eb"}) === "ab"
                && tray.itemName({title: "x".repeat(400)}).length === 128;
            checks.unnamed = tray.itemName({}) === I18n.t("tray.unnamed") && tray.itemName({}) !== "tray.unnamed";

            let activated = 0, secondary = 0;
            const plain = {onlyMenu: false, hasMenu: false, activate: () => activated++,
                secondaryActivate: () => secondary++};
            checks.activate = tray.activate(plain) === true && activated === 1;
            checks.onlyMenu = tray.activate({onlyMenu: true, hasMenu: false, activate: () => activated++}) === false
                && activated === 1;
            tray.secondary(plain);
            checks.secondary = secondary === 1;
            tray.openMenu(plain);
            checks.noMenu = tray.depth === 0 && tray.entries.length === 0;

            let triggered = 0;
            const entry = extra => Object.assign({enabled: true, isSeparator: false, hasChildren: false,
                triggered: () => triggered++}, extra);
            checks.trigger = tray.trigger(entry({})) === true && triggered === 1;
            checks.inert = [{isSeparator: true}, {enabled: false}, {hasChildren: true}]
                .every(extra => tray.trigger(entry(extra)) === false) && triggered === 1;

            const mail = {title: "Mail", hasMenu: true, onlyMenu: false, menu: null};
            tray.items = [mail];
            tray.openMenu(mail);
            checks.menuOpens = tray.depth === 1 && tray.menuTitle === "Mail"
                && find(panel.item, "trayMenu").visible;
            tray.back();
            checks.backLeaves = tray.depth === 0;
            tray.openMenu(mail);
            tray.items = [];
            checks.removedItem = tray.depth === 0 && !find(panel.item, "trayMenu").visible
                && find(panel.item, "trayEmpty").visible;
            console.log("TRAY " + JSON.stringify(checks));
            Qt.quit();
        }
    }
}
"""


if __name__ == "__main__":
    unittest.main()
