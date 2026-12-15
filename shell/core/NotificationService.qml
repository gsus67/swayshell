pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Services.Notifications

Scope {
    id: service

    readonly property var notifications: server.trackedNotifications.values
    readonly property int maximumVisible: 5

    function isCritical(notification) {
        return notification.urgency === NotificationUrgency.Critical;
    }

    // Critical notifications always stay; the newest normal ones fill the remaining room.
    function visibleNotifications(): var {
        const normal = notifications.filter(notification => !isCritical(notification));
        const room = Math.max(0, maximumVisible - (notifications.length - normal.length));
        const kept = normal.slice(Math.max(0, normal.length - room));
        return notifications.filter(notification => isCritical(notification) || kept.includes(notification));
    }

    function enforceLimit(): void {
        const visible = visibleNotifications();
        for (const notification of notifications)
            if (!isCritical(notification) && !visible.includes(notification))
                notification.dismiss();
    }

    NotificationServer {
        id: server
        actionsSupported: true
        bodySupported: true
        bodyMarkupSupported: false
        bodyHyperlinksSupported: false
        bodyImagesSupported: false
        onNotification: notification => {
            notification.tracked = true;
            Qt.callLater(service.enforceLimit);
        }
    }

    // Timers belong to the service so expiry also works without an output.
    Item {
        Repeater {
            model: service.notifications
            delegate: Item {
                id: lifetime
                required property var modelData
                readonly property bool critical: modelData.urgency === NotificationUrgency.Critical
                Timer {
                    id: expiry
                    interval: Math.max(1, (lifetime.modelData.expireTimeout < 0
                        ? 5 : lifetime.modelData.expireTimeout) * 1000)
                    running: !lifetime.critical && lifetime.modelData.expireTimeout !== 0
                    onTriggered: lifetime.modelData.expire()
                }
                Connections {
                    target: lifetime.modelData
                    // Replacements reuse the same object; start a fresh lifetime.
                    function onSummaryChanged() { lifetime.restartExpiry(); }
                    function onBodyChanged() { lifetime.restartExpiry(); }
                    function onExpireTimeoutChanged() { lifetime.restartExpiry(); }
                    function onUrgencyChanged() { lifetime.restartExpiry(); }
                }
                function restartExpiry(): void {
                    if (!critical && modelData.expireTimeout !== 0)
                        expiry.restart();
                }
            }
        }
    }

    NotificationPopups {
        notifications: service.visibleNotifications()
    }
}
