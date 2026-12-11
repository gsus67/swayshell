import QtQuick
import qs.core

BarModule {
    id: widget
    readonly property var monitor: services.bluetooth
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.glyph("bluetooth")
    text: available ? (monitor.powered ? I18n.t("common.on") : I18n.t("common.off")) : ""
    tooltip: I18n.t("bluetooth.open")
}
