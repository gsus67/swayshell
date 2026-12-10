import QtQuick
import qs.core

BarModule {
    readonly property var monitor: services.gpu
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.glyph("gpu")
    text: available ? Math.round(monitor.percent) + "%" : ""
    tooltip: "GPU · clic para detalles"
}
