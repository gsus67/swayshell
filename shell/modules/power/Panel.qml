pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services
    readonly property var monitor: services.power
    Component.onDestruction: if (monitor) monitor.cancel()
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
                model: [{action: "lock", label: "Bloquear"}, {action: "suspend", label: "Suspender"},
                    {action: "reboot", label: "Reiniciar"}, {action: "poweroff", label: "Apagar"},
                    {action: "logout", label: "Salir de sesión"}]
                IconButton {
                    required property var modelData
                    width: contents.width
                    label: panel.monitor && panel.monitor.armedAction === modelData.action ? "Confirmar: " + modelData.label : modelData.label
                    interactive: !!panel.monitor && panel.monitor.can(modelData.action) && !panel.monitor.busy
                    onClicked: {
                        const action = modelData.action;
                        if (["reboot", "poweroff", "logout"].includes(action) && panel.monitor.armedAction !== action) {
                            panel.monitor.arm(action); return;
                        }
                        panel.monitor.execute(action);
                    }
                }
            }
            IconButton { visible: !!panel.monitor && panel.monitor.armedAction !== ""; label: "Cancelar"; onClicked: panel.monitor.cancel() }
            ListRow { width: parent.width; label: panel.monitor ? panel.monitor.message : "" }
        }
    }
}
