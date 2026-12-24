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
    readonly property var monitor: services.temperature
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
        ListRow { width: parent.width; label: I18n.t("temperature.maximum"); detail: monitor && monitor.available ? Math.round(monitor.temperature) + " °C" : "—" }
        ListRow { width: parent.width; label: I18n.t("temperature.threshold"); detail: "75 / 90 °C" }
        Repeater {
            model: monitor ? monitor.readings : []
            ListRow {
                required property var modelData
                width: contents.width
                label: Theme.plainText(modelData.name, 64)
                detail: Math.round(modelData.temperature) + " °C"
            }
        }
        }
    }
}
