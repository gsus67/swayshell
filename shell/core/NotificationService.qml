pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Services.Notifications

Scope {
    id: service

    readonly property var notifications: server.trackedNotifications.values
    readonly property int maximumVisible: 5
    property bool doNotDisturb: false
    // Themes without a notification centre offer no control to turn it off, so they are never muted.
    readonly property bool silenced: doNotDisturb && Theme.notificationCenter
    readonly property int maximumHistory: 50
    // Memory only: nothing about past notifications reaches the disk.
    readonly property ListModel history: ListModel {}

    function isCritical(notification) {
        return notification.urgency === NotificationUrgency.Critical;
    }

    // Line breaks become spaces first: plainText drops them and would join words.
    function historyText(value: var, limit: int): string {
        return Theme.plainText(String(value || "").replace(/[\t\r\n\u2028\u2029]+/g, " "), limit);
    }

    // Plain copies only: the notification and its actions are gone once it closes.
    function remember(notification: var): void {
        if (!Theme.notificationCenter || notification.transient)
            return;
        forget(notification.id);
        history.insert(0, {
            notificationId: notification.id,
            app: historyText(notification.appName, 80),
            summary: historyText(notification.summary, 160),
            body: historyText(notification.body, 500),
            icon: String(popups.iconSource(notification.appIcon || "")),
            critical: isCritical(notification),
            time: Date.now()
        });
        if (history.count > maximumHistory)
            history.remove(maximumHistory, history.count - maximumHistory);
    }

    function forget(notificationId: int): void {
        for (let index = history.count - 1; index >= 0; index--)
            if (history.get(index).notificationId === notificationId)
                history.remove(index);
    }

    function forgetApp(app: string): void {
        for (let index = history.count - 1; index >= 0; index--)
            if (history.get(index).app === app)
                history.remove(index);
    }

    function clearHistory(): void {
        history.clear();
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
            // Called directly: a deferred call would merge simultaneous notifications into one.
            service.remember(notification);
            limitLater.start();
        }
    }

    // One pass for a burst of notifications, dropped with the service.
    Timer {
        id: limitLater
        interval: 0
        onTriggered: service.enforceLimit()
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
                    function onSummaryChanged() { lifetime.restartExpiry(); service.remember(lifetime.modelData); }
                    function onBodyChanged() { lifetime.restartExpiry(); service.remember(lifetime.modelData); }
                    function onExpireTimeoutChanged() { lifetime.restartExpiry(); }
                    function onUrgencyChanged() { lifetime.restartExpiry(); service.remember(lifetime.modelData); }
                }
                function restartExpiry(): void {
                    if (!critical && modelData.expireTimeout !== 0)
                        expiry.restart();
                }
            }
        }
    }

    // Do not disturb filters the popups only: enforceLimit must keep seeing every notification.
    NotificationPopups {
        id: popups
        notifications: service.visibleNotifications()
            .filter(notification => !service.silenced || service.isCritical(notification))
    }
}
