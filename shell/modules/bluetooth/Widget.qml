import QtQuick
import qs.core

BarModule {
    id: widget
    readonly property var monitor: services.bluetooth
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.glyph("bluetooth")
    text: available ? (monitor.powered ? "On" : "Off") : ""
    tooltip: "Bluetooth · clic para abrir"
}
