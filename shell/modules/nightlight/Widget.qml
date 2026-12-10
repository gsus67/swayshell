import QtQuick
import qs.core

BarModule {
    id: widget
    readonly property var monitor: services.nightlight
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.glyph("nightlight")
    text: available ? (monitor.active ? "On" : "Off") : ""
    tooltip: "Luz nocturna · clic para abrir"
}
