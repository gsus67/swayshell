import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")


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
                         "Qt.callLater(service.enforceLimit)", "notification.dismiss()",
                         "function isCritical(notification)",
                         "Math.max(0, maximumVisible - (notifications.length - normal.length))",
                         "normal.slice(Math.max(0, normal.length - room))",
                         "isCritical(notification) || kept.includes(notification)",
                         "notifications: service.visibleNotifications()"):
            self.assertIn(fragment, self.service)
        self.assertNotIn("slice(-service.maximumVisible)", self.service)

    def test_enforce_limit_never_dismisses_critical_notifications(self):
        body = re.search(r"function enforceLimit\(\): void \{(.*?)\n    \}", self.service, re.S)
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
        for fragment in ("anchors { top: true; right: true }", "WlrLayer.Overlay",
                         "WlrKeyboardFocus.None", "ExclusionMode.Ignore",
                         "Theme.panelBackground", "Theme.panelRadius", "Theme.menuPadding",
                         "IconButton {", "IconImage {", "card.modelData.summary",
                         "card.modelData.body", "card.modelData.appIcon",
                         "card.modelData.actions", "modelData.invoke()",
                         "onClicked: card.modelData.dismiss()"):
            self.assertIn(fragment, self.popups)

    def test_untrusted_text_and_icons_cannot_fetch_remote_content(self):
        texts = re.findall(r'\bText\s*\{(.*?)\n\s*\}', self.popups, re.S)
        self.assertEqual(len(texts), 2)
        for text in texts:
            self.assertIn("textFormat: Text.PlainText", text)
        self.assertIn("bodyMarkupSupported: false", self.service)
        self.assertIn("bodyHyperlinksSupported: false", self.service)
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
        body = re.search(r"function visibleNotifications\(\): var \{(.*?)\n    \}", self.service, re.S)
        self.assertIsNotNone(body)
        self.assertNotIn("silenced", body.group(1))
        self.assertIn(".filter(notification => !service.silenced || service.isCritical(notification))",
                      self.service)
        self.assertIn("service.remember(notification);", self.service)
        self.assertNotRegex(self.service, r"callLater\([^)]*remember")

    def test_history_view_is_plain_text_and_translated(self):
        view = (ROOT / "shell/modules/clock/ElevenNotifications.qml").read_text()
        texts = re.findall(r'\bText\s*\{(.*?)\n\s*\}', view, re.S)
        self.assertEqual(len(texts), 6)
        for text in texts:
            self.assertIn("textFormat: Text.PlainText", text)
        self.assertNotIn("import Quickshell", view)
        keys = set(re.findall(r'I18n.t\("(notifications\.[^"]+)"', view))
        self.assertEqual(keys, {f"notifications.{name}"
                                for name in ("center", "dnd", "clear_all", "empty", "remove")})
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
                             ("    id: service\n", "    id: service\n"
                              "    readonly property var testServer: server\n"
                              "    readonly property var testPopups: popups\n")):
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
            result = subprocess.run(  # noqa: S603 - resolved Quickshell, fixed local test fixture
                [QS, "-p", str(shell), "--no-color"], env=env,
                capture_output=True, text=True, timeout=12,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("NOTIFICATIONS_PASSED", output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "Unable to assign"):
                self.assertNotIn(error, output)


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
