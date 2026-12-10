import QtQuick
import qs.core

BarModule {
    id: widget
    readonly property var monitor: services.battery
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: available && monitor.entries.length && monitor.entries[0].charging ? Icons.glyph("battery-charging") : Icons.glyph("battery")
    text: available ? (monitor.percent + "%") : ""
    tooltip: "Batería · clic para abrir"
}
