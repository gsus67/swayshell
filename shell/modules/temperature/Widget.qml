import QtQuick
import qs.core

BarModule {
    readonly property var monitor: services?.temperature
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.glyph("temperature")
    tooltip: I18n.t("temperature.details")
    contentColor: available && monitor.severity === "critical" ? Theme.critical
        : available && monitor.severity === "warning" ? Theme.warning : Theme.barForeground
    stateKind: available && monitor.severity === "critical" ? "critical"
        : available && monitor.severity === "warning" ? "warning" : ""
}
