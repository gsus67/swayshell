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
    readonly property var monitor: services.memory
    readonly property var snapshot: monitor ? monitor.snapshot : null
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
        ListRow { width: parent.width; label: I18n.t("memory.ram"); detail: snapshot ? Model.bytes(snapshot.used) + " / " + Model.bytes(snapshot.total) + " · " + snapshot.percent + "%" : "—" }
        ListRow { width: parent.width; label: I18n.t("memory.available"); detail: snapshot ? Model.bytes(snapshot.available) : "—" }
        ListRow { width: parent.width; label: I18n.t("memory.free"); detail: snapshot ? Model.bytes(snapshot.free) : "—" }
        ListRow { width: parent.width; label: I18n.t("memory.buffers"); detail: snapshot ? Model.bytes(snapshot.buffers) : "—" }
        ListRow { width: parent.width; label: I18n.t("memory.cached"); detail: snapshot ? Model.bytes(snapshot.cached) : "—" }
        ListRow { width: parent.width; label: I18n.t("memory.swap"); detail: snapshot ? Model.bytes(snapshot.swapUsed) + " / " + Model.bytes(snapshot.swapTotal) : "—" }
        }
    }
}
