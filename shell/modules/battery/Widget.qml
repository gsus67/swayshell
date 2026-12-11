import QtQuick
import qs.core

BarModule {
    id: widget
    readonly property var monitor: services.battery
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.batteryIcon(available ? monitor.percent : 0,
        available && monitor.entries.length > 0 && monitor.entries[0].charging)
    text: available ? (monitor.percent + "%") : ""
    tooltip: "Batería · clic para abrir"
}
