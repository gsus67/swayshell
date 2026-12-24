import QtQuick
import qs.core

BarModule {
    // The service can be absent while the shell is still loading it: the button is then not available.
    readonly property var network: services?.network ?? null
    available: network?.available === true
    icon: network?.icon ?? ""
    tooltip: network ? I18n.t("network.tooltip", {status: Theme.plainText(network.status, 64)}) : ""
    visualState: network?.error ? "warning" : ""
}
