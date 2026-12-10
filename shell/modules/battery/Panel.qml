pragma ComponentBehavior: Bound
import QtQuick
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
    Flickable {
        anchors.fill: parent
        anchors.margins: Theme.spacing
        clip: true
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        Column {
            id: contents
            width: parent.width
            spacing: Theme.spacing
            Repeater {
                model: panel.monitor ? panel.monitor.entries : []
                Column {
                    required property var modelData
                    width: contents.width
                    ListRow { width: parent.width; label: parent.modelData.name; detail: parent.modelData.percent + "%" }
                    ListRow { width: parent.width; label: "Estado"; detail: parent.modelData.status }
                    ListRow { width: parent.width; label: "Tiempo estimado"; detail: parent.modelData.time }
                }
            }
        }
    }
}
