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
    readonly property var monitor: services.cpu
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
        ListRow { width: parent.width; label: I18n.t("cpu.total"); detail: monitor && monitor.available ? monitor.percent + "%" : "—" }
        ListRow { width: parent.width; label: I18n.t("cpu.load"); detail: monitor && monitor.load ? monitor.load.map(value => value.toFixed(2)).join(" / ") : "—" }
        Repeater {
            model: monitor ? monitor.cores.filter(row => row.name !== "cpu") : []
            ListRow {
                required property var modelData
                width: contents.width
                label: Theme.plainText(modelData.name, 32)
                detail: modelData.percent + "%"
            }
        }
        }
    }
}
