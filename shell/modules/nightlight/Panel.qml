pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services
    readonly property var monitor: services.nightlight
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
            ListRow { width: parent.width; label: "Temperatura"; detail: panel.settings.temperature + " K" }
            IconButton {
                label: panel.monitor && panel.monitor.active ? "Desactivar luz nocturna" : "Activar luz nocturna"
                interactive: panel.monitor && panel.monitor.available
                onClicked: panel.monitor.toggle()
            }
        }
    }
}
