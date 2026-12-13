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
    readonly property var monitor: services.brightness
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
            ListRow { width: parent.width; label: I18n.t("module.brightness.name"); detail: panel.monitor ? panel.monitor.percent + "%" : "—" }
            ListRow { width: parent.width; label: panel.monitor && panel.monitor.writable ? I18n.t("brightness.scroll") : I18n.t("brightness.read_only") }
            ListRow { width: parent.width; label: panel.monitor ? panel.monitor.message : "" }
            Row {
                visible: !!panel.monitor && panel.monitor.writable
                IconButton { label: "−"; onClicked: panel.monitor.adjust(-1) }
                IconButton { label: "+"; onClicked: panel.monitor.adjust(1) }
            }
        }
    }
}
