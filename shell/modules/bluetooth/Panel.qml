pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services
    readonly property var monitor: services.bluetooth
    onMonitorChanged: if (monitor) monitor.refreshDevices()
    Component.onCompleted: if (monitor) monitor.refreshDevices()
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
            IconButton {
                label: panel.monitor && panel.monitor.powered ? "Apagar Bluetooth" : "Encender Bluetooth"
                interactive: !!panel.monitor && panel.monitor.available && !panel.monitor.busy
                onClicked: panel.monitor.setPower()
            }
            ListRow { width: parent.width; label: "Dispositivos emparejados"; detail: panel.monitor && panel.monitor.busy ? "…" : "" }
            Repeater {
                model: panel.monitor ? panel.monitor.devices : []
                Column {
                    required property var modelData
                    width: contents.width
                    ListRow { width: parent.width; label: parent.modelData.name; detail: parent.modelData.connected ? "Conectado" : "Desconectado" }
                    IconButton {
                        label: parent.modelData.connected ? "Desconectar" : "Conectar"
                        interactive: !!panel.monitor && panel.monitor.powered && !panel.monitor.busy
                        onClicked: panel.monitor.toggleDevice(parent.modelData.address)
                    }
                }
            }
            ListRow { width: parent.width; label: panel.monitor ? panel.monitor.message : "" }
        }
    }
}
