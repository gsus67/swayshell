pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui
import "../../core/MonitorModel.js" as Model

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services
    readonly property var monitor: services.gpu
    implicitWidth: Theme.scaled(380)
    implicitHeight: Math.min(Theme.scaled(520), contents.implicitHeight + 2 * Theme.spacing)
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
            model: monitor ? monitor.cards : []
            Column {
                required property var modelData
                width: contents.width
                ListRow { width: parent.width; label: Theme.plainText(parent.modelData.name, 48); detail: parent.modelData.percent + "%" }
                ListRow { width: parent.width; label: I18n.t("gpu.vram"); detail: Model.bytes(parent.modelData.used) + " / " + Model.bytes(parent.modelData.total) }
                ListRow { width: parent.width; label: I18n.t("common.temperature"); detail: parent.modelData.temperature === null ? "—" : Math.round(parent.modelData.temperature) + " °C" }
            }
        }
        }
    }
}
