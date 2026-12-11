import QtQuick
import qs.core

BarModule {
    readonly property var monitor: services.temperature
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.glyph("temperature")
    text: available ? Math.round(monitor.temperature) + " °C" : ""
    tooltip: "Temperatura CPU · clic para detalles"
    contentColor: available && monitor.severity === "critical" ? Theme.critical
        : available && monitor.severity === "warning" ? Theme.warning : Theme.barForeground
}
