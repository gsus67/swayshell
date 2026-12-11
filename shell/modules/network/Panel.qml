pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services
    readonly property var network: services.network
    implicitWidth: 380
    implicitHeight: Math.min(540, contents.implicitHeight + 2 * Theme.spacing)

    function deviceState(state) {
        switch (state) {
        case "unknown": return I18n.t("common.unknown");
        case "unmanaged": return I18n.t("network.unmanaged");
        case "unavailable": return I18n.t("network.device_unavailable");
        case "disconnected": return I18n.t("common.disconnected");
        case "connecting": return I18n.t("network.connecting");
        case "connecting (prepare)": return I18n.t("network.preparing");
        case "connecting (configuring)": return I18n.t("network.configuring");
        case "connecting (need authentication)": return I18n.t("network.authenticating");
        case "connecting (getting IP configuration)": return I18n.t("network.getting_ip");
        case "connecting (checking IP connectivity)": return I18n.t("network.checking_ip");
        case "connecting (starting secondary connections)": return I18n.t("network.starting_secondary");
        case "connected": return I18n.t("common.connected");
        case "connected (externally)": return I18n.t("network.external");
        case "deactivating": return I18n.t("network.disconnecting");
        case "failed": return I18n.t("network.failed");
        default: return state;
        }
    }

    Flickable {
        anchors.fill: parent
        anchors.margins: Theme.spacing
        clip: true
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds

        Column {
            id: contents
            width: parent.width
            spacing: Theme.spacing

            ListRow { width: parent.width; label: I18n.t("network.manager"); detail: panel.network.status }
            Repeater {
                model: panel.network.devices
                ListRow {
                    required property var modelData
                    width: contents.width
                    label: Theme.plainText(modelData.name, 48)
                    detail: Theme.plainText(modelData.connection + " · " + panel.deviceState(modelData.state), 64)
                }
            }
            IconButton {
                width: parent.width
                visible: panel.network.hasWifi
                label: panel.network.wifiEnabled ? I18n.t("network.disable_wifi") : I18n.t("network.enable_wifi")
                icon: Icons.glyph(panel.network.wifiEnabled ? "wifi-high" : "wifi-off")
                interactive: panel.network.available && !panel.network.busy
                onClicked: panel.network.setWifi(!panel.network.wifiEnabled)
            }
            IconButton {
                width: parent.width
                visible: panel.network.hasWifi
                label: panel.network.busy ? I18n.t("network.checking") : I18n.t("network.refresh")
                interactive: !panel.network.busy
                onClicked: panel.network.refresh(true)
            }
            Text {
                width: parent.width
                text: Theme.plainText(panel.network.error, 256)
                visible: text !== ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.warning
                font.family: Theme.fontFamily
            }
            ListRow { width: parent.width; visible: panel.network.devicesKnown && !panel.network.hasWifi; label: I18n.t("network.no_wifi"); icon: Icons.glyph("wifi-unavailable") }
            ListRow { width: parent.width; visible: panel.network.hasWifi; label: I18n.t("network.wifi_networks"); detail: I18n.t("network.signal_security") }
            Repeater {
                model: panel.network.hasWifi ? panel.network.networks : []
                ListRow {
                    required property var modelData
                    width: contents.width
                    label: Theme.plainText(modelData.ssid, 48)
                    detail: modelData.signal + "% " + (modelData.secured ? "" : I18n.t("network.open_wifi"))
                    icon: Icons.glyph(modelData.active ? "active"
                        : modelData.signal < 34 ? "wifi-low" : modelData.signal < 67 ? "wifi-medium" : "wifi-high")
                    detailIcon: modelData.secured ? Icons.glyph("locked") : ""
                }
            }
            ListRow { width: parent.width; visible: panel.network.hasWifi; label: I18n.t("network.connect_saved") }
            Repeater {
                model: panel.network.hasWifi ? panel.network.profiles : []
                IconButton {
                    required property var modelData
                    width: contents.width
                    label: Theme.plainText(modelData.name, 48)
                    interactive: panel.network.available && panel.network.wifiEnabled && !panel.network.busy
                    onClicked: panel.network.connectProfile(modelData.uuid)
                }
            }
            Text {
                width: parent.width
                visible: panel.network.hasWifi
                text: I18n.t("network.saved_only")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.muted
                font.family: Theme.fontFamily
            }
        }
    }
}
