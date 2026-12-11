import QtQuick
import qs.core

BarModule {
    id: widget
    readonly property var monitor: services.power
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.glyph("power")
    text: ""
    tooltip: I18n.t("power.open")
}
