pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui
import "../../core/NotificationGroups.js" as NotificationGroups

// The notification centre of Eleven and CrystalShell; everything it shows belongs to the service and lives in memory.
Column {
    id: center

    required property var notifications
    required property date today
    property bool twelveHour: false
    readonly property int count: notifications.history.count
    // Apps whose group is closed, for as long as the panel lives.
    property var collapsed: []
    // Headers and entries on screen, kept in step with the history.
    readonly property ListModel rows: ListModel {}

    spacing: Theme.spacing
    Component.onCompleted: sync()

    // Only older entries need their day.
    function when(time: real): string {
        const date = new Date(time);
        const format = twelveHour ? "h:mm Ap" : "HH:mm";
        return date.toLocaleString(I18n.locale, date.toDateString() === today.toDateString()
            ? format : I18n.t("clock.day_format") + " · " + format);
    }

    function appName(app: string): string {
        return app === "" ? I18n.t("notifications.unknown_app") : app;
    }

    // Changes rows in place: a surviving one keeps its item and the keyboard focus.
    function sync(): void {
        const history = notifications.history;
        const entries = [];
        for (let index = 0; index < history.count; index++)
            entries.push(history.get(index));
        collapsed = NotificationGroups.prune(collapsed, entries);
        const wanted = NotificationGroups.rows(entries, collapsed);
        const keys = wanted.map(row => row.rowKey);
        const current = [];
        for (let index = 0; index < rows.count; index++)
            current.push(rows.get(index).rowKey);
        const steps = NotificationGroups.steps(current, keys);
        if (steps.some(step => step.op !== "remove"))
            list.keepPlace(wanted);
        // A focused row about to be destroyed would take the keyboard out of the panel.
        for (let index = 0; index < repeater.count; index++) {
            const item = repeater.itemAt(index);
            if (item.focused && keys.indexOf(item.rowKey) < 0)
                dnd.forceActiveFocus(Qt.TabFocusReason);
        }
        for (const step of steps) {
            if (step.op === "remove")
                rows.remove(step.index);
            else if (step.op === "insert")
                rows.insert(step.index, wanted[step.index]);
            else
                rows.move(step.from, step.to, 1);
        }
        for (let index = 0; index < wanted.length; index++)
            rows.set(index, wanted[index]);
    }

    function toggleGroup(app: string, header: Item): void {
        // An entry about to be hidden hands the keyboard to its header.
        for (let index = 0; index < repeater.count; index++) {
            const item = repeater.itemAt(index);
            if (item.app !== app)
                continue;
            if (item.kind === "group")
                list.anchor(item);   // the pressed header stays where it is
            else if (item.focused)
                header.forceActiveFocus(Qt.TabFocusReason);
        }
        collapsed = NotificationGroups.toggled(collapsed, app);
        sync();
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

        // A row on screen and where it was, while others are being placed around it.
        property Item anchorRow: null
        property real anchorOffset: 0

        function anchor(item) {
            anchorRow = item;
            anchorOffset = item.y - contentY;
        }

        // Keeps the focused row in view.
        function reveal(item) {
            contentY = Math.max(0, Math.min(item.y, Math.max(contentY, item.y + item.height - height)));
        }

        // At the top the newest entry shows up; further down the reading stays where it is.
        function keepPlace(wanted) {
            if (contentY <= 0 || anchorRow)
                return;
            const next = new Map(wanted.map(row => [row.rowKey, row]));
            let header = null;
            for (let index = 0; index < repeater.count; index++) {
                const item = repeater.itemAt(index);
                const row = next.get(item.rowKey);
                if (row === undefined || item.y + item.height <= contentY || item.y >= contentY + height)
                    continue;
                if (item.kind === "entry") {
                    anchor(item);
                    return;
                }
                // A header only if no entry will do, and never of a group that grows: that one jumps to the top.
                if (!header && row.count <= item.count && row.time <= item.time)
                    header = item;
            }
            if (header)
                anchor(header);
        }

        function restorePlace() {
            if (!anchorRow)
                return;
            contentY = Math.max(0, Math.min(anchorRow.y - anchorOffset, contentHeight - height));
            anchorRow = null;
        }

        width: parent.width
        height: Math.min(contentHeight, Theme.notificationListMaxHeight)
        contentHeight: entries.implicitHeight
        visible: center.count > 0
        clip: true
        boundsBehavior: Flickable.StopAtBounds

        ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

        // Deferred, so a replaced notice (removed and inserted again) updates its row in place.
        // A Timer child, so closing the panel drops the call.
        Timer {
            id: syncLater
            interval: 0
            onTriggered: center.sync()
        }
        Connections {
            target: center.notifications.history
            function onCountChanged() { syncLater.start(); }
        }

        Column {
            id: entries

            width: list.width - scrollBar.gutterWidth
            spacing: Theme.spacing
            onPositioningComplete: list.restorePlace()

            Repeater {
                id: repeater
                model: center.rows

                Item {
                    id: row

                    required property string rowKey
                    required property string kind
                    required property int notificationId
                    required property string app
                    required property string summary
                    required property string body
                    required property string icon
                    required property bool critical
                    required property real time
                    required property int count
                    required property bool expanded
                    readonly property bool focused: content.item !== null && content.item.focused

                    width: entries.width
                    height: content.height
                    onYChanged: if (focused) list.reveal(row)

                    Loader {
                        id: content
                        width: row.width
                        sourceComponent: row.kind === "group" ? groupHeader : entryCard
                    }

                    Component {
                        id: groupHeader

                        Item {
                            readonly property bool focused: header.activeFocus || clearGroup.activeFocus

                            height: clearGroup.height

                            Rectangle {
                                id: header

                                objectName: "notificationGroup"
                                anchors.left: parent.left
                                anchors.right: clearGroup.left
                                anchors.rightMargin: Theme.spacing / 2
                                height: parent.height
                                radius: Theme.controlRadius
                                color: headerHover.hovered || activeFocus ? Theme.controlFill(header) : Theme.clear
                                border.width: activeFocus ? Theme.borderWidth : 0
                                border.color: Theme.accent
                                activeFocusOnTab: true
                                Accessible.role: Accessible.Button
                                Accessible.name: Theme.plainText(center.appName(row.app) + " (" + row.count + ")", 128)
                                Accessible.description: row.expanded ? I18n.t("notifications.group_expanded")
                                    : I18n.t("notifications.group_collapsed")
                                Accessible.onPressAction: center.toggleGroup(row.app, header)
                                onActiveFocusChanged: if (activeFocus) list.reveal(row)
                                Keys.onSpacePressed: center.toggleGroup(row.app, header)
                                Keys.onReturnPressed: center.toggleGroup(row.app, header)
                                Keys.onEnterPressed: center.toggleGroup(row.app, header)

                                HoverHandler {
                                    id: headerHover
                                    cursorShape: Qt.PointingHandCursor
                                }
                                TapHandler {
                                    onTapped: center.toggleGroup(row.app, header)
                                }

                                IconImage {
                                    id: image
                                    anchors.left: parent.left
                                    anchors.leftMargin: Theme.spacing / 2
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: 16
                                    height: 16
                                    sourceSize.width: 16
                                    sourceSize.height: 16
                                    source: row.icon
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
                                    anchors.right: total.left
                                    anchors.rightMargin: Theme.spacing / 2
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: center.appName(row.app)
                                    textFormat: Text.PlainText
                                    elide: Text.ElideRight
                                    color: Theme.text
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.labelFontSize
                                    font.bold: true
                                }
                                Text {
                                    id: total
                                    anchors.right: chevron.left
                                    anchors.rightMargin: Theme.spacing / 2
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: row.count
                                    textFormat: Text.PlainText
                                    // A closed group must not hide that it holds a critical notice.
                                    color: row.critical && !row.expanded ? Theme.critical : Theme.muted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.labelFontSize
                                }
                                IconGlyph {
                                    id: chevron
                                    anchors.right: parent.right
                                    anchors.rightMargin: Theme.spacing / 2
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: Icons.glyph(row.expanded ? "chevron-up" : "chevron-down")
                                    color: Theme.muted
                                    slotSize: 16
                                    monochrome: true
                                }
                            }
                            IconButton {
                                id: clearGroup
                                objectName: "notificationGroupClear"
                                anchors.right: parent.right
                                width: implicitWidth
                                height: implicitHeight
                                icon: Icons.glyph("discard")
                                description: I18n.t("notifications.remove_group", {app: center.appName(row.app)})
                                onActiveFocusChanged: if (activeFocus) list.reveal(row)
                                onClicked: {
                                    // The group is about to go: keep the keyboard inside the panel.
                                    if (activeFocus)
                                        dnd.forceActiveFocus(Qt.TabFocusReason);
                                    center.notifications.forgetApp(row.app);
                                }
                            }
                        }
                    }

                    Component {
                        id: entryCard

                        Rectangle {
                            id: card

                            readonly property bool focused: remove.activeFocus

                            height: details.implicitHeight + 2 * Theme.spacing
                            radius: Theme.controlRadius
                            color: Theme.clear
                            border.width: 1
                            border.color: row.critical ? Theme.critical : Theme.panelOutline

                            Column {
                                id: details

                                x: Theme.spacing
                                y: Theme.spacing
                                width: card.width - 2 * Theme.spacing
                                spacing: 2

                                Item {
                                    width: parent.width
                                    height: remove.height

                                    // Only an icon other than the group's, such as a sender's picture.
                                    IconImage {
                                        id: picture
                                        anchors.left: parent.left
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: status === Image.Ready ? 16 : 0
                                        height: 16
                                        sourceSize.width: 16
                                        sourceSize.height: 16
                                        source: row.icon
                                        visible: status === Image.Ready
                                        fillMode: Image.PreserveAspectFit
                                    }
                                    Text {
                                        anchors.left: picture.right
                                        anchors.leftMargin: picture.width > 0 ? Theme.spacing / 2 : 0
                                        anchors.right: remove.left
                                        anchors.rightMargin: Theme.spacing / 2
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: center.when(row.time)
                                        textFormat: Text.PlainText
                                        elide: Text.ElideRight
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
                                        onActiveFocusChanged: if (activeFocus) list.reveal(row)
                                        onClicked: {
                                            // The row is about to go: keep the keyboard inside the panel.
                                            if (activeFocus)
                                                dnd.forceActiveFocus(Qt.TabFocusReason);
                                            center.notifications.forget(row.notificationId);
                                        }
                                    }
                                }
                                Text {
                                    width: parent.width
                                    visible: text !== ""
                                    text: row.summary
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
                                    text: row.body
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
