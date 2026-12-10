import QtQuick
import qs.core

BarModule {
    readonly property var monitor: services.cpu
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.glyph("cpu")
    text: available ? monitor.percent + "%" : ""
    tooltip: "CPU · clic para detalles"
}
