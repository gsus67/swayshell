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
    readonly property var monitor: services.nightlight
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
            ListRow { width: parent.width; label: I18n.t("common.temperature"); detail: panel.settings.temperature + " K" }
            ListRow {
                width: parent.width
                label: I18n.t("module.nightlight.name")
                icon: Icons.glyph("nightlight")
                switchVisible: true
                switchChecked: !!panel.monitor?.active
                switchInteractive: !!panel.monitor?.available
                unavailable: !switchInteractive
                onSwitchRequested: panel.monitor.toggle()
            }
        }
    }
}
