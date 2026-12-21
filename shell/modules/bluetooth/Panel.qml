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
    implicitWidth: 360
    implicitHeight: Math.min(520, contents.implicitHeight + 2 * Theme.spacing)
    Flickable {
        anchors.fill: parent
        anchors.margins: Theme.spacing
        clip: true
        contentHeight: contents.implicitHeight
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
                switchInteractive: !!panel.monitor?.available && !panel.monitor.busy
                unavailable: !switchInteractive
                onSwitchRequested: panel.monitor.setPower()
            }
            ListRow { width: parent.width; label: I18n.t("bluetooth.paired"); detail: panel.monitor && panel.monitor.busy ? "…" : "" }
            Repeater {
                model: panel.monitor ? panel.monitor.devices : []
                Column {
                    required property var modelData
                    width: contents.width
                    ListRow { width: parent.width; label: parent.modelData.name; detail: parent.modelData.connected ? I18n.t("common.connected") : I18n.t("common.disconnected") }
                    IconButton {
                        label: parent.modelData.connected ? I18n.t("common.disconnect") : I18n.t("common.connect")
                        interactive: !!panel.monitor && panel.monitor.powered && !panel.monitor.busy
                        onClicked: panel.monitor.toggleDevice(parent.modelData.address)
                    }
                }
            }
            ListRow { width: parent.width; label: panel.monitor ? panel.monitor.message : "" }
        }
    }
}
