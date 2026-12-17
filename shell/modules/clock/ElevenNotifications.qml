pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui

// The notification centre of Eleven and CrystalShell; everything it shows belongs to the service and lives in memory.
Column {
    id: center

    required property var notifications
    required property date today
    readonly property int count: notifications.history.count

    spacing: Theme.spacing

    // Only older entries need their day.
    function when(time: real): string {
        const date = new Date(time);
        return date.toLocaleString(I18n.locale, date.toDateString() === today.toDateString()
            ? "HH:mm" : I18n.t("clock.day_format") + " · HH:mm");
    }

    Item {
        width: parent.width
        height: clear.height

        Text {
            anchors.left: parent.left
            anchors.right: clear.left
            anchors.rightMargin: Theme.spacing
            anchors.verticalCenter: parent.verticalCenter
            text: I18n.t("notifications.center")
            textFormat: Text.PlainText
            elide: Text.ElideRight
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            font.bold: true
        }

        IconButton {
            id: clear
            objectName: "notificationsClear"
            anchors.right: parent.right
            width: implicitWidth
            height: implicitHeight
            label: I18n.t("notifications.clear_all")
            interactive: center.count > 0
            opacity: interactive ? 1 : Theme.disabledControlOpacity
            onClicked: {
                // With nothing left to clear it leaves the tab order: move the keyboard first.
                if (activeFocus)
                    dnd.forceActiveFocus(Qt.TabFocusReason);
                center.notifications.clearHistory();
            }
        }
    }

    ListRow {
        id: dnd
        objectName: "notificationsDnd"
        width: parent.width
        icon: Icons.glyph(switchChecked ? "notifications-off" : "notifications")
        label: I18n.t("notifications.dnd")
        switchVisible: true
        switchChecked: center.notifications.doNotDisturb
        switchInteractive: true
        onSwitchRequested: center.notifications.doNotDisturb = !center.notifications.doNotDisturb
    }

    Text {
        objectName: "notificationsEmpty"
        width: parent.width
        visible: center.count === 0
        text: I18n.t("notifications.empty")
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        horizontalAlignment: Text.AlignHCenter
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }

    // Not a ListView: Tab follows the order of the children, and a Repeater keeps it that of the model.
    Flickable {
        id: list
        objectName: "notificationsList"

        // The first entry on screen and where it was, while new ones are being placed above it.
        property Item anchorEntry: null
        property real anchorOffset: 0

        // Keeps the focused entry in view.
        function reveal(item) {
            contentY = Math.max(0, Math.min(item.y, Math.max(contentY, item.y + item.height - height)));
        }

        // At the top the newest entry shows up; further down the reading stays where it is.
        function keepPlace() {
            if (contentY <= 0 || anchorEntry)
                return;
            for (let index = 0; index < repeater.count; index++) {
                const item = repeater.itemAt(index);
                if (item.y + item.height > contentY) {
                    anchorEntry = item;
                    anchorOffset = item.y - contentY;
                    return;
                }
            }
        }

        function restorePlace() {
            if (!anchorEntry)
                return;
            contentY = Math.max(0, Math.min(anchorEntry.y - anchorOffset, contentHeight - height));
            anchorEntry = null;
        }

        width: parent.width
        height: Math.min(contentHeight, Theme.notificationListMaxHeight)
        contentHeight: entries.implicitHeight
        visible: center.count > 0
        clip: true
        boundsBehavior: Flickable.StopAtBounds

        ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

        Connections {
            target: center.notifications.history
            function onRowsAboutToBeInserted() { list.keepPlace(); }
        }

        Column {
            id: entries

            width: list.width - scrollBar.gutterWidth
            spacing: Theme.spacing
            onPositioningComplete: list.restorePlace()

            Repeater {
                id: repeater
                model: center.notifications.history

                Rectangle {
                    id: entry

                    required property int notificationId
                    required property string app
                    required property string summary
                    required property string body
                    required property string icon
                    required property bool critical
                    required property real time

                    width: entries.width
                    height: details.implicitHeight + 2 * Theme.spacing
                    radius: Theme.controlRadius
                    color: Theme.clear
                    border.width: 1
                    border.color: critical ? Theme.critical : Theme.panelOutline
                    onYChanged: if (remove.activeFocus) list.reveal(entry)

                    Column {
                        id: details

                        x: Theme.spacing
                        y: Theme.spacing
                        width: entry.width - 2 * Theme.spacing
                        spacing: 2

                        Item {
                            width: parent.width
                            height: remove.height

                            IconImage {
                                id: image
                                anchors.left: parent.left
                                anchors.verticalCenter: parent.verticalCenter
                                width: 16
                                height: 16
                                sourceSize.width: 16
                                sourceSize.height: 16
                                source: entry.icon
                                visible: status === Image.Ready
                                fillMode: Image.PreserveAspectFit
                            }
                            IconGlyph {
                                anchors.centerIn: image
                                visible: !image.visible
                                text: Icons.glyph("notifications")
                                color: Theme.muted
                                slotSize: 16
                                monochrome: true
                            }
                            Text {
                                anchors.left: image.right
                                anchors.leftMargin: Theme.spacing / 2
                                anchors.right: stamp.left
                                anchors.rightMargin: Theme.spacing / 2
                                anchors.verticalCenter: parent.verticalCenter
                                text: entry.app
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                color: Theme.muted
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.labelFontSize
                            }
                            Text {
                                id: stamp
                                anchors.right: remove.left
                                anchors.rightMargin: Theme.spacing / 2
                                anchors.verticalCenter: parent.verticalCenter
                                text: center.when(entry.time)
                                textFormat: Text.PlainText
                                color: Theme.muted
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.labelFontSize
                            }
                            IconButton {
                                id: remove
                                objectName: "notificationRemove"
                                anchors.right: parent.right
                                width: implicitWidth
                                height: implicitHeight
                                icon: Icons.glyph("discard")
                                description: I18n.t("notifications.remove")
                                onActiveFocusChanged: if (activeFocus) list.reveal(entry)
                                onClicked: {
                                    // The row is about to go: keep the keyboard inside the panel.
                                    if (activeFocus)
                                        dnd.forceActiveFocus(Qt.TabFocusReason);
                                    center.notifications.forget(entry.notificationId);
                                }
                            }
                        }
                        Text {
                            width: parent.width
                            visible: text !== ""
                            text: entry.summary
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            maximumLineCount: 2
                            elide: Text.ElideRight
                            color: Theme.text
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.bodyFontSize
                            font.bold: true
                        }
                        Text {
                            width: parent.width
                            visible: text !== ""
                            text: entry.body
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            maximumLineCount: 3
                            elide: Text.ElideRight
                            color: Theme.text
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.bodyFontSize
                        }
                    }
                }
            }
        }
    }

    // Separates the history from the calendar below; CrystalShell uses cards instead.
    Rectangle {
        visible: !Theme.crystal
        width: parent.width
        height: 1
        color: Theme.panelOutline
    }
}
