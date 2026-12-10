import QtQuick
import qs.core
import "../../core/MonitorModel.js" as Model

BarModule {
    readonly property var monitor: services.memory
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.glyph("memory")
    text: available ? Model.bytes(monitor.snapshot.used) + " / " + Model.bytes(monitor.snapshot.total) + " · " + monitor.snapshot.percent + "%" : ""
    tooltip: "Memoria · clic para detalles"
}
