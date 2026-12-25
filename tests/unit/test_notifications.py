import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group
from tests.unit.qml_source import bare, trigger_handlers


def remembers_from_a_timer(source):
    return any(re.search(r"\bremember\b", handler) for handler in trigger_handlers(bare(source)))


class NotificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = (ROOT / "shell/core/NotificationService.qml").read_text()
        cls.popups = (ROOT / "shell/core/NotificationPopups.qml").read_text()

    def test_server_is_isolated_behind_a_url_loader(self):
        shell = (ROOT / "shell/shell.qml").read_text()
        self.assertRegex(shell, r'Loader\s*\{\s*id: notificationLoader\s*source: Qt.resolvedUrl\("core/NotificationService.qml"\)')
        self.assertNotIn("import Quickshell.Services.Notifications", shell)
        self.assertIn("notifications: notificationLoader.item", shell)
        registry = (ROOT / "shell/core/qmldir").read_text()
        for name in ("NotificationService", "NotificationPopups"):
            self.assertIn(f"{name} 1.0 {name}.qml", registry)

    def test_notifications_are_tracked_and_bounded(self):
        for fragment in ("NotificationServer {", "notification.tracked = true",
                         "server.trackedNotifications.values", "maximumVisible: 5",
                         "limitLater.start()", "onTriggered: service.enforceLimit()", "notification.dismiss()",
                         "function isCritical(notification)",
                         "Math.max(0, maximumVisible - (notifications.length - normal.length))",
                         "normal.slice(Math.max(0, normal.length - room))",
                         "isCritical(notification) || kept.includes(notification)",
                         "notifications: service.visibleNotifications()"):
            self.assertIn(fragment, self.service)
        self.assertNotIn("slice(-service.maximumVisible)", self.service)

    def test_enforce_limit_never_dismisses_critical_notifications(self):
        body = re.search(r"function enforceLimit\(\): void \{(.*?)\n    \}", self.service, re.DOTALL)
        self.assertIsNotNone(body)
        self.assertIn("const visible = visibleNotifications();", body.group(1))
        self.assertRegex(body.group(1),
                         r"if \(!isCritical\(notification\) && !visible\.includes\(notification\)\)\n"
                         r"\s*notification\.dismiss\(\);")

    def test_expiry_is_owned_by_service_and_honors_protocol(self):
        for fragment in ("NotificationUrgency.Critical", "modelData.expireTimeout < 0",
                         "? 5 : lifetime.modelData.expireTimeout) * 1000",
                         "!lifetime.critical && lifetime.modelData.expireTimeout !== 0",
                         "onTriggered: lifetime.modelData.expire()",
                         "onSummaryChanged()", "onBodyChanged()",
                         "onExpireTimeoutChanged()", "onUrgencyChanged()"):
            self.assertIn(fragment, self.service)
        self.assertIn("if (!critical && modelData.expireTimeout !== 0)\n"
                      "                        expiry.restart();", self.service)
        self.assertNotIn("expiry.stop()", self.service)
        self.assertNotIn("expiry.start()", self.service)
        self.assertNotIn("Timer {", self.popups)

    def test_popups_use_layer_shell_and_existing_theme_controls(self):
        for fragment in ("WlrLayer.Overlay",
                         "WlrKeyboardFocus.None", "ExclusionMode.Ignore",
                         "Theme.panelBackground", "Theme.panelRadius", "Theme.menuPadding",
                         "IconButton {", "IconImage {", "card.modelData.summary",
                         "card.modelData.body", "card.modelData.appIcon",
                         "card.modelData.actions", "modelData.invoke()",
                         "onClicked: card.modelData.dismiss()"):
            self.assertIn(fragment, self.popups)

    def run_popups_in_fake_window(self, qml):
        """Runs `qml` (a shell.qml) with the popups in a fake window: PanelWindow needs a Wayland compositor."""
        source = self.popups
        for old, new in (("PanelWindow {", "FakeWindow {"),
                         ("    anchors {", "    edges {"),
                         ("    margins {", "    gutters {"),
                         ("    WlrLayershell.layer: WlrLayer.Overlay\n", ""),
                         ("    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None\n", "")):
            self.assertIn(old, source)
            source = source.replace(old, new, 1)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shutil.copytree(ROOT / "shell/core", shell / "core")
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            for name in ("i18n", "themes"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            (shell / "core/NotificationPopups.qml").write_text(source)
            (shell / "core/FakeWindow.qml").write_text(FAKE_WINDOW)
            with (shell / "core/qmldir").open("a") as registry:
                registry.write("FakeWindow 1.0 FakeWindow.qml\n")
            (shell / "shell.qml").write_text(qml)
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
                   "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env,
                timeout=15,
            )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
            self.assertNotIn(error, output)
        return output

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_a_resident_notification_stays_after_its_action_and_icon_paths_are_encoded(self):
        # Quickshell closes a non-resident notification when its action is invoked; the popup must not
        # close the resident one (a player keeps its controls), and must not close the others itself.
        output = self.run_popups_in_fake_window(QML_ACTIONS)
        report = json.loads(re.search(r"ACTIONS (.*)", output).group(1))
        self.assertEqual(report["resident"], {"invoked": 1, "dismissed": 0})
        self.assertEqual(report["plain"], {"invoked": 1, "dismissed": 0})
        # A `#` or `?` in a local path is part of the path, not the fragment or the query of the URL.
        self.assertEqual(report["icon"], "file:///tmp/a%23b%3Fc%20d.png")
        self.assertEqual(report["plainIcon"], "file:///usr/share/pixmaps/x.png")

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_popup_position_and_shadow_per_theme_in_qml(self):
        output = self.run_popups_in_fake_window(QML_POSITION)
        reports = {}
        for line in output.splitlines():
            if "POPUPS " in line:
                name, payload = line.split("POPUPS ", 1)[1].split(" ", 1)
                reports[name] = json.loads(payload)

        # Eleven, also after coming back from another theme.
        for name in ("eleven", "again"):
            with self.subTest(theme=name):
                report = reports[name]
                self.assertEqual(report["edges"], [True, True, True])
                # Normal: the compositor keeps the surface above the bar's reserved zone.
                self.assertTrue(report["respectsBar"])
                # The card sits as far from the corner as the floating panels do.
                self.assertEqual([report["rightGap"], report["bottomGap"]], [12, 12])
                self.assertEqual(report["shadows"], 10)
                # Only the cards take input, not the rest of the full-height surface.
                self.assertTrue(report["masked"])

        for name in ("crystalshell", "retro-terminal"):
            with self.subTest(theme=name):
                report = reports[name]
                self.assertEqual(report["edges"], [True, False, True])
                self.assertFalse(report["respectsBar"])
                self.assertEqual([report["topGap"], report["rightGap"]], [report["spacing"]] * 2)
                self.assertEqual(report["shadows"], 0)
                self.assertFalse(report["masked"])

    def test_untrusted_text_and_icons_cannot_fetch_remote_content(self):
        texts = re.findall(r'\bText\s*\{(.*?)\n\s*\}', self.popups, re.DOTALL)
        self.assertEqual(len(texts), 2)
        for text in texts:
            self.assertIn("textFormat: Text.PlainText", text)
        self.assertIn("bodyMarkupSupported: false", self.service)
        self.assertIn("bodyHyperlinksSupported: false", self.service)
        self.assertIn('"file://" + icon.split("/").map(encodeURIComponent).join("/")', self.popups)
        self.assertNotIn('"file://" + icon;', self.popups)
        self.assertIn("onClicked: modelData.invoke()", self.popups)
        self.assertIn('icon.startsWith("file:///")', self.popups)
        self.assertIn('/^[a-zA-Z0-9_.-]+$/.test(icon)', self.popups)
        self.assertIn("PackagedIcons.resolve([icon])", self.popups)
        self.assertIn('icon.split("/").indexOf("..")', self.popups)
        self.assertNotRegex(self.popups, r'https?://')

    def test_notification_labels_exist_in_both_catalogs(self):
        keys = set(re.findall(r'I18n.t\("([^"]+)"', self.popups))
        self.assertEqual(keys, {"notifications.title", "notifications.close"})
        catalogs = [json.loads((ROOT / f"i18n/{language}.json").read_text())
                    for language in ("es", "en")]
        self.assertEqual(catalogs[0].keys(), catalogs[1].keys())
        for catalog in catalogs:
            for key in keys:
                self.assertTrue(catalog[key])

    def test_history_is_bounded_and_stays_in_memory(self):
        self.assertIn("readonly property int maximumHistory: 50", self.service)
        self.assertIn("history.remove(maximumHistory, history.count - maximumHistory);", self.service)
        self.assertIn("readonly property bool silenced: doNotDisturb && Theme.notificationCenter", self.service)
        for forbidden in ("FileView", "Process", "execDetached"):
            self.assertNotIn(forbidden, self.service)

    def test_do_not_disturb_filters_only_the_popups(self):
        body = re.search(r"function visibleNotifications\(\): var \{(.*?)\n    \}", self.service, re.DOTALL)
        self.assertIsNotNone(body)
        self.assertNotIn("silenced", body.group(1))
        self.assertIn(".filter(notification => !service.silenced || service.isCritical(notification))",
                      self.service)
        self.assertIn("service.remember(notification);", self.service)
        # A deferred or timed remember() would merge a burst into one history entry.
        self.assertNotIn("callLater", self.service)
        self.assertFalse(remembers_from_a_timer(self.service))

    def test_a_timed_remember_is_found_however_the_handler_is_written(self):
        for handler in ("service.remember(n)", "remember(n)", "() => service.remember(n)",
                        "{ service.remember(n); }", "{ if (n) { count++; } service.remember(n); }",
                        "{\n for (const n of queue) {\n service.remember(n);\n }\n }"):
            with self.subTest(handler=handler):
                self.assertTrue(remembers_from_a_timer(f"Timer {{\n onTriggered: {handler}\n }}"))
        self.assertFalse(remembers_from_a_timer(
            "Timer {\n onTriggered: service.enforceLimit()\n }\n onNotification: service.remember(n)"))

    def test_history_view_is_plain_text_and_translated(self):
        view = (ROOT / "shell/modules/clock/ElevenNotifications.qml").read_text()
        texts = re.findall(r'\bText\s*\{(.*?)\n\s*\}', view, re.DOTALL)
        self.assertEqual(len(texts), 7)
        for text in texts:
            self.assertIn("textFormat: Text.PlainText", text)
        self.assertNotIn("import Quickshell", view)
        keys = set(re.findall(r'I18n.t\("(notifications\.[^"]+)"', view))
        self.assertEqual(keys, {f"notifications.{name}"
                                for name in ("center", "dnd", "clear_all", "empty", "remove", "remove_group",
                                             "unknown_app", "group_expanded", "group_collapsed")})
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text())
            for key in keys:
                self.assertTrue(catalog[key])

    @unittest.skipUnless(QS, "quickshell requerido")
    def test_history_and_do_not_disturb_in_qml(self):
        """Runs a private copy of the service with a fake server and fake popups."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "notification service"
            root.mkdir()
            for name in ("i18n", "themes"):
                (root.parent / name).symlink_to(ROOT / name, target_is_directory=True)
            (root / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            core = root / "core"
            shutil.copytree(ROOT / "shell/core", core)
            source = self.service
            # QML fakes cannot declare `id`, and there is no notification plugin to import.
            for old, new in (("import Quickshell.Services.Notifications\n", ""),
                             ("NotificationUrgency.Critical", "2"),
                             ("notification.id", "notification.serial"),
                             ("    id: service\n", ("    id: service\n"
                                                    "    readonly property var testServer: server\n"
                                                    "    readonly property var testPopups: popups\n"))):
                self.assertIn(old, source)
                source = source.replace(old, new)
            (core / "NotificationService.qml").write_text(source)
            (core / "NotificationServer.qml").write_text(FAKE_SERVER)
            (core / "NotificationPopups.qml").write_text(FAKE_POPUPS)
            with (core / "qmldir").open("a") as registry:
                registry.write("NotificationServer 1.0 NotificationServer.qml\n")
            shell = root / "shell.qml"
            shell.write_text(QML_SERVICE)
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell), "--no-color"], env=env,
                timeout=12,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("NOTIFICATIONS_PASSED", output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)


FAKE_WINDOW = r'''
import QtQuick

// Stands in for PanelWindow on a 600 px tall usable area.
Item {
    // Grouped assignments need the static type of each group.
    component Edges: QtObject {
        property bool top
        property bool bottom
        property bool left
        property bool right
    }
    component Gutters: QtObject {
        property int top
        property int bottom
        property int left
        property int right
    }
    component Format: QtObject { property bool opaque: true }
    default property alias content: surface.data
    property Edges edges: Edges {}
    property Gutters gutters: Gutters {}
    property Format surfaceFormat: Format {}
    property QtObject screen: QtObject { property int height: 600 }
    property color color
    property var mask: null
    property int exclusionMode
    width: implicitWidth
    height: edges.top && edges.bottom ? 600 - gutters.top - gutters.bottom : implicitHeight

    Item {
        id: surface
        objectName: "surface"
        anchors.fill: parent
    }
}
'''

QML_POSITION = r'''
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    function walk(item, visit) {
        visit(item);
        for (let index = 0; index < item.children.length; index++)
            walk(item.children[index], visit);
    }

    // A window is needed so the column gets polished and laid out.
    FloatingWindow {
        implicitWidth: 800
        implicitHeight: 600

        NotificationPopups {
            id: popups
            notifications: [{summary: "Hola", body: "uno", appIcon: "", actions: []}]
        }
    }

    function measure(name) {
        let surface = null, card = null, shadows = 0;
        walk(popups, item => {
            if (item.objectName === "surface") surface = item;
            if (item.objectName === "notificationCard") card = item;
            if (item.objectName === "panelShadow") shadows++;
        });
        const at = card.mapToItem(surface, 0, 0);
        console.log("POPUPS " + name + " " + JSON.stringify({
            edges: [popups.edges.top, popups.edges.bottom, popups.edges.right],
            respectsBar: popups.exclusionMode === ExclusionMode.Normal,
            spacing: Theme.spacing,
            topGap: popups.gutters.top + at.y,
            rightGap: popups.gutters.right + surface.width - at.x - card.width,
            bottomGap: popups.gutters.bottom + surface.height - at.y - card.height,
            shadows: shadows,
            masked: popups.mask !== null
        }));
    }

    Timer {
        property var steps: [["eleven", "eleven"], ["crystalshell", "crystalshell"],
                             ["retro-terminal", "retro-terminal"], ["again", "eleven"]]
        property int step: 0
        property int ticks: 0
        interval: 40
        repeat: true
        running: true
        onTriggered: {
            if (step === steps.length) {
                Qt.quit();
                return;
            }
            const [name, theme] = steps[step];
            Theme.themeName = theme;
            // The theme file reloads asynchronously after a switch.
            if (++ticks < 10)
                return;
            measure(name);
            ticks = 0;
            step++;
        }
    }
}
'''

QML_ACTIONS = r'''
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property var counts: ({resident: {invoked: 0, dismissed: 0}, plain: {invoked: 0, dismissed: 0}})
    function walk(item, visit) {
        visit(item);
        for (let index = 0; index < item.children.length; index++)
            walk(item.children[index], visit);
    }
    function press(label) {
        walk(popups, item => { if (item.label === label) item.clicked(); });
    }
    function make(name, resident, icon) {
        return {summary: name, body: "", appIcon: icon, resident: resident,
                actions: [{text: name + "Action", invoke: () => root.counts[name].invoked++}],
                dismiss: () => root.counts[name].dismissed++};
    }

    FloatingWindow {
        implicitWidth: 800
        implicitHeight: 600

        NotificationPopups {
            id: popups
            notifications: [root.make("resident", true, "/tmp/a#b?c d.png"),
                            root.make("plain", false, "/usr/share/pixmaps/x.png")]
        }
    }

    Timer {
        interval: 300
        running: true
        onTriggered: {
            root.press("residentAction");
            root.press("plainAction");
            console.log("ACTIONS " + JSON.stringify({
                resident: root.counts.resident, plain: root.counts.plain,
                icon: popups.iconSource("/tmp/a#b?c d.png"),
                plainIcon: popups.iconSource("/usr/share/pixmaps/x.png")}));
            Qt.quit();
        }
    }
}
'''

FAKE_SERVER = r'''
import QtQuick

QtObject {
    property bool actionsSupported
    property bool bodySupported
    property bool bodyMarkupSupported
    property bool bodyHyperlinksSupported
    property bool bodyImagesSupported
    property QtObject trackedNotifications: QtObject {
        property var values: []
    }
    signal notification(var notification)
}
'''

FAKE_POPUPS = r'''
import QtQuick

QtObject {
    property var notifications: []
    function iconSource(icon) {
        return icon ? "icon:" + icon : "";
    }
}
'''

QML_SERVICE = r'''
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property int serial: 0
    property int phase: 0
    property int ticks: 0
    property string style: "eleven"
    property var normal: null
    property var urgent: null

    function require(condition, message) {
        if (!condition)
            throw new Error(message + " (fase " + phase + ")");
    }
    function values() { return service.testServer.trackedNotifications.values; }
    function deliver(properties) {
        const notification = fake.createObject(root, Object.assign({serial: ++serial}, properties));
        service.testServer.notification(notification);
        service.testServer.trackedNotifications.values = values().concat([notification]);
        return notification;
    }
    function drop(notification) {
        service.testServer.trackedNotifications.values = values().filter(other => other !== notification);
    }
    function shown() { return service.testPopups.notifications.map(n => n.serial).join(); }
    function entry(index) { return service.history.get(index); }
    function summaries() {
        const all = [];
        for (let index = 0; index < service.history.count; index++)
            all.push(entry(index).summary);
        return all.join();
    }

    function verifyHistory() {
        const first = deliver({appName: "Correo", summary: "Hola\nmundo", body: "uno\r\ndos",
            appIcon: "mail"});
        require(first.tracked && service.history.count === 1, "alta");
        require(entry(0).app === "Correo" && entry(0).summary === "Hola mundo", "saltos en el resumen");
        require(entry(0).body === "uno dos" && entry(0).icon === "icon:mail", "cuerpo e icono");
        require(entry(0).notificationId === first.serial && !entry(0).critical && entry(0).time > 0, "datos");
        first.summary = "Nuevo";
        first.body = "otro";
        require(service.history.count === 1 && entry(0).summary === "Nuevo" && entry(0).body === "otro",
            "reemplazo duplicado");

        const second = deliver({summary: "b"});
        deliver({summary: "c"});
        require(summaries() === "c,b,Nuevo", "avisos simultáneos: " + summaries());
        service.testServer.notification({serial: 900, transient: true, summary: "fugaz"});
        require(service.history.count === 3, "transitorio guardado");
        service.forget(second.serial);
        require(summaries() === "c,Nuevo", "quitar: " + summaries());
        service.forgetApp("Correo");
        require(summaries() === "c", "quitar el grupo: " + summaries());
        service.clearHistory();
        require(service.history.count === 0, "borrar todo");

        for (let index = 0; index < 51; index++)
            service.remember({serial: 1000 + index, summary: "n" + index, urgency: 1});
        require(service.history.count === 50, "tope: " + service.history.count);
        require(entry(0).summary === "n50" && entry(49).summary === "n1", "recorte del más antiguo");
        service.remember({serial: 2000, appName: "a".repeat(100), summary: "s".repeat(200),
            body: "t".repeat(600), urgency: 2});
        require(entry(0).app.length === 80 && entry(0).summary.length === 160
            && entry(0).body.length === 500 && entry(0).critical, "límites de texto");
        service.clearHistory();
        service.testServer.trackedNotifications.values = [];
    }

    function startDoNotDisturb() {
        normal = deliver({summary: "normal"});
        urgent = deliver({summary: "urgente", urgency: 2});
        require(shown() === normal.serial + "," + urgent.serial, "popups sin silencio");
        service.doNotDisturb = true;
        require(service.silenced && shown() === String(urgent.serial), "silencio: " + shown());
        deliver({summary: "breve", expireTimeout: 0.2});
        require(shown() === String(urgent.serial), "aviso normal visible en silencio");
        require(summaries() === "breve,urgente,normal", "historial en silencio: " + summaries());
    }

    function verifyThemeChange() {
        require(summaries() === "breve,urgente,normal", "la caducidad borra el historial");
        Theme.themeName = "retro-terminal";
        require(!service.silenced, "silencio en un tema sin centro");
        require(shown() === normal.serial + "," + urgent.serial, "popups al cambiar de tema");
        const classic = deliver({summary: "clásico"});
        require(service.history.count === 3, "historial en un tema sin centro");
        require(shown().endsWith(String(classic.serial)), "aviso clásico oculto");
        Theme.themeName = style;
        require(service.silenced && shown() === String(urgent.serial), "silencio al volver");
        service.testServer.trackedNotifications.values = [];
    }

    // Each theme with a notification centre starts from a clean service.
    function start() {
        Theme.themeName = style;
        require(Theme.notificationCenter, "tema " + style);
        service.doNotDisturb = false;
        service.clearHistory();
        verifyHistory();
        startDoNotDisturb();
    }

    Component {
        id: fake
        QtObject {
            id: notification
            property int serial
            property string appName
            property string appIcon
            property string summary
            property string body
            property int urgency: 1
            property real expireTimeout: 0
            property bool tracked
            function dismiss() { root.drop(notification); }
            function expire() { root.drop(notification); }
        }
    }

    NotificationService { id: service }

    Timer {
        interval: 50
        running: true
        repeat: true
        onTriggered: {
            try {
                if (++root.ticks > 100)
                    throw new Error("Tiempo agotado en fase " + root.phase);
                if (root.phase === 0) {
                    root.start();
                    root.phase++;
                } else if (root.phase === 1) {
                    if (root.values().length === 2) {
                        root.verifyThemeChange();
                        if (root.style === "eleven") {
                            root.style = "crystalshell";
                            root.phase = 0;
                        } else {
                            root.phase++;
                        }
                    }
                } else {
                    console.log("NOTIFICATIONS_PASSED");
                    Qt.exit(0);
                }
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
