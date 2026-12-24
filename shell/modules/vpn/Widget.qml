import QtQuick
import qs.core

BarModule {
    id: widget

    readonly property string stateName: services?.vpn?.iconState ?? "unknown"
    showText: false
    icon: Icons.glyph(stateName === "active" ? "vpn-active"
        : stateName === "connecting" ? "vpn-connecting" : "vpn-inactive")
    // The project's own WireGuard icon replaces the lock only while a WireGuard tunnel is active; the color keeps the state.
    readonly property bool wireguard: stateName !== "inactive" && stateName !== "unknown"
        && (services?.vpn?.wireguardActive ?? false)
    iconSource: wireguard ? Icons.wireguardSource : ""
    iconTone: wireguard ? Icons.wireguardTone : ""
    contentColor: stateName === "active" ? Theme.barAccent
        : stateName === "connecting" ? Theme.warning : Theme.barForeground
    stateKind: stateName === "active" ? "accent" : stateName === "connecting" ? "warning" : ""
    tooltip: I18n.t("vpn.state_" + stateName) + (wireguard ? " · WireGuard" : "")
}
