pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

BarModule {
    id: widget

    implicitWidth: buttons.implicitWidth
    available: implicitWidth > 0

    Row {
        id: buttons

        anchors.fill: parent
        spacing: Math.max(1, Theme.spacing / 2)

        Repeater {
            model: widget.services.workspaces

            IconButton {
                required property var modelData

                visible: modelData.monitor !== null && modelData.monitor.name === widget.screen.name
                height: buttons.height
                label: Theme.plainText(modelData.name, 16)
                highlighted: modelData.active
                urgent: modelData.urgent
                onClicked: modelData.activate()
            }
        }
    }
}
