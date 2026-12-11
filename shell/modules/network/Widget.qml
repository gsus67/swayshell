import QtQuick
import qs.core

BarModule {
    readonly property var network: services.network
    available: network.available
    icon: network.icon
    tooltip: I18n.t("network.tooltip", {status: Theme.plainText(network.status, 64)})
    visualState: network.error ? "warning" : ""
}
