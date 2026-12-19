import QtQuick
import qs.core

BarModule {
    id: widget

    readonly property string stateName: services.vpn?.iconState ?? "unknown"
    showText: false
    icon: Icons.glyph(stateName === "active" ? "vpn-active"
        : stateName === "connecting" ? "vpn-connecting" : "vpn-inactive")
    contentColor: stateName === "active" ? Theme.barAccent
        : stateName === "connecting" ? Theme.warning : Theme.barForeground
    tooltip: I18n.t("vpn.state_" + stateName)
}
