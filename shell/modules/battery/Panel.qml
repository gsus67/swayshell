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
    readonly property var monitor: services.battery
    implicitWidth: 360
    implicitHeight: Math.min(520, contents.implicitHeight + 2 * Theme.spacing)

    function batteryState(state) {
        switch (state) {
        case "Charging": return I18n.t("battery.charging");
        case "Discharging": return I18n.t("battery.discharging");
        case "Not charging": return I18n.t("battery.not_charging");
        case "Full": return I18n.t("battery.full");
        default: return I18n.t("common.unknown");
        }
    }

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
            Repeater {
                model: panel.monitor ? panel.monitor.entries : []
                Column {
                    required property var modelData
                    width: contents.width
                    ListRow { width: parent.width; label: parent.modelData.name; detail: parent.modelData.percent + "%" }
                    ListRow { width: parent.width; label: I18n.t("common.state"); detail: panel.batteryState(parent.modelData.status) }
                    ListRow { width: parent.width; label: I18n.t("battery.time"); detail: parent.modelData.time }
                }
            }
        }
    }
}
