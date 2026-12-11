import QtQuick
import qs.core

BarModule {
    readonly property var monitor: services.memory
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.glyph("memory")
    text: available ? monitor.snapshot.percent + "%" : ""
    tooltip: "Memoria · clic para detalles"
}
