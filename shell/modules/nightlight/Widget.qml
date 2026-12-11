import QtQuick
import qs.core

BarModule {
    id: widget
    readonly property var monitor: services.nightlight
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.glyph("nightlight")
    text: available ? (monitor.active ? I18n.t("common.on") : I18n.t("common.off")) : ""
    tooltip: I18n.t("nightlight.open")
}
