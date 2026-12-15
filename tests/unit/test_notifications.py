import json
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]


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
if __name__ == "__main__":
    unittest.main()
