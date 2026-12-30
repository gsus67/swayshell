import QtQuick
import qs.core

BarModule {
    id: widget
    readonly property var monitor: services?.battery ?? null
    // Not read yet is not the same as no battery: nothing is drawn until it is known which.
    readonly property bool unread: monitor?.known === false
    // Without a battery the button stays: its panel holds the power profiles.
    readonly property bool hasBattery: monitor?.available === true
    // A battery that cannot be read is still a battery: its icon, with no level.
    readonly property bool unreadable: !hasBattery && monitor?.unreadable === true
    readonly property var primary: hasBattery && monitor.entries.length > 0 ? monitor.entries[0] : null
    readonly property bool plugged: primary !== null && (primary.plugged === true || primary.charging === true
        || primary.status === "Charging" || primary.status === "Not charging" || primary.status === "Full")
    readonly property bool critical: hasBattery && !plugged && monitor.percent < 15
    icon: hasBattery ? Icons.batteryIcon(monitor.percent, plugged, primary ? (primary.status || "") : "")
        : unreadable ? Icons.glyph("battery-unknown") : unread ? "" : Icons.glyph("profile-performance")
    text: hasBattery ? monitor.percent + "%" : ""
    contentColor: critical ? Theme.critical : Theme.barForeground
    stateKind: critical ? "critical" : ""
    tooltip: I18n.t(hasBattery || unreadable ? "battery.open" : "battery.open_profiles")
}
