import QtQuick
import qs.core

BarModule {
    id: widget
    readonly property var monitor: services?.battery ?? null
    readonly property var primary: available && monitor.entries.length > 0 ? monitor.entries[0] : null
    readonly property bool plugged: primary !== null && (primary.plugged === true || primary.charging === true
        || primary.status === "Charging" || primary.status === "Not charging" || primary.status === "Full")
    readonly property bool critical: available && !plugged && monitor.percent < 15
    available: monitor !== null && monitor !== undefined && monitor.available
    icon: Icons.batteryIcon(available ? monitor.percent : 0, plugged, primary ? (primary.status || "") : "")
    text: available ? monitor.percent + "%" : ""
    contentColor: critical ? Theme.critical : Theme.barForeground
    stateKind: critical ? "critical" : ""
    tooltip: I18n.t("battery.open")
}
