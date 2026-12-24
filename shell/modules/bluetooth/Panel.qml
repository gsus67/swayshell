pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services
    readonly property var monitor: services.bluetooth
    // Nothing reads the status before a panel opens: while this one is open it keeps the service reading.
    property var followed: null
    function follow(): void {
        if (followed === monitor) return;
        if (followed) followed.unwatch();
        followed = monitor;
        if (followed) followed.watch();
    }
    onMonitorChanged: { follow(); if (monitor) monitor.refreshDevices(); }
    Component.onCompleted: { follow(); if (monitor) monitor.refreshDevices(); }
    Component.onDestruction: if (followed) followed.unwatch()
    implicitWidth: Theme.scaled(360)
    implicitHeight: Math.min(Theme.scaled(520), contents.implicitHeight + 2 * Theme.spacing)
    // Found devices and the pairing question can fall outside the panel: the focused control stays in view.
    readonly property Item focusedItem: panel.Window.activeFocusItem
    onFocusedItemChanged: reveal(focusedItem)
    function reveal(item: var): void {
        for (let ancestor = item?.parent; ancestor; ancestor = ancestor.parent) {
            if (ancestor !== contents) continue;
            const top = item.mapToItem(contents, 0, 0).y;
            scroll.contentY = Math.max(0, Math.min(top, Math.max(scroll.contentY, top + item.height - scroll.height)));
            return;
        }
    }
    Flickable {
        id: scroll
        anchors.fill: parent
        anchors.margins: Theme.spacing
        clip: true
        contentHeight: contents.implicitHeight
        // Again once new rows are laid out: a control focused as it appears has no final position yet.
        onContentHeightChanged: panel.reveal(panel.focusedItem)
        boundsBehavior: Flickable.StopAtBounds

        ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

        Column {
            id: contents
            width: parent.width - scrollBar.gutterWidth
            spacing: Theme.spacing
            ListRow {
                width: parent.width
                label: I18n.t("module.bluetooth.name")
                icon: Icons.glyph("bluetooth")
                switchVisible: true
                switchChecked: !!panel.monitor?.powered
                switchInteractive: !!panel.monitor?.available && !panel.monitor.busy && !panel.monitor.stale
                unavailable: !switchInteractive
                onSwitchRequested: panel.monitor.setPower()
            }
            BluetoothView { width: parent.width; monitor: panel.monitor }
        }
    }
}
