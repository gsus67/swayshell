pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

// Wi-Fi tab: toggle, scan, networks and saved profiles. A saved profile can open its IPv4 details.
Column {
    id: wifi

    required property var network
    // UUID whose IPv4 details are open; "" when none.
    property string detailUuid: ""
    spacing: Theme.spacing

    ListRow {
        width: parent.width
        visible: wifi.network.hasWifi
        label: I18n.t("network.wifi")
        icon: Icons.glyph(wifi.network.wifiEnabled ? "wifi-high" : "wifi-off")
        switchVisible: true
        switchChecked: wifi.network.wifiEnabled
        switchInteractive: wifi.network.available && !wifi.network.busy
        unavailable: !switchInteractive
        onSwitchRequested: wifi.network.setWifi(!wifi.network.wifiEnabled)
    }
    IconButton {
        width: parent.width
        visible: wifi.network.hasWifi
        label: wifi.network.busy ? I18n.t("network.checking") : I18n.t("network.refresh")
        interactive: !wifi.network.busy
        onClicked: wifi.network.refresh(true)
    }
    ListRow { width: parent.width; visible: wifi.network.devicesKnown && !wifi.network.hasWifi; label: I18n.t("network.no_wifi"); icon: Icons.glyph("wifi-unavailable") }
    ConnectionDetails { width: parent.width; network: wifi.network; deviceType: "wifi" }
    ListRow {
        width: parent.width
        visible: wifi.network.hasWifi && wifi.network.wifiEnabled
        label: I18n.t("network.wifi_networks")
        detail: I18n.t("network.signal_security")
    }
    Repeater {
        model: wifi.network.hasWifi && wifi.network.wifiEnabled ? wifi.network.networks : []
        ListRow {
            required property var modelData
            width: wifi.width
            label: Theme.plainText(modelData.ssid, 48)
            height: modelData.active ? Theme.menuDetailHeight : implicitHeight
            contextLabel: modelData.active ? I18n.t("common.connected") : ""
            detail: modelData.signal + "% · " + Theme.plainText(modelData.security
                || (modelData.secured ? I18n.t("network.secured_wifi") : I18n.t("network.open_wifi")), 24)
            icon: Icons.glyph(modelData.signal < 34 ? "wifi-low"
                : modelData.signal < 67 ? "wifi-medium" : "wifi-high")
            detailIcon: modelData.secured ? Icons.glyph("locked") : ""
        }
    }
    ListRow { width: parent.width; visible: wifi.network.hasWifi; label: I18n.t("network.connect_saved") }
    Repeater {
        model: wifi.network.hasWifi ? wifi.network.profiles : []
        Column {
            id: saved

            required property var modelData
            width: wifi.width
            spacing: Theme.spacing

            Row {
                width: parent.width
                spacing: Theme.spacing
                IconButton {
                    width: parent.width - details.width - Theme.spacing
                    label: Theme.plainText(saved.modelData.name, 48)
                    interactive: wifi.network.available && wifi.network.wifiEnabled && !wifi.network.busy
                    onClicked: wifi.network.connectProfile(saved.modelData.uuid)
                }
                IconButton {
                    id: details
                    label: I18n.t("network.details")
                    highlighted: wifi.detailUuid === saved.modelData.uuid
                    onClicked: wifi.detailUuid = highlighted ? "" : saved.modelData.uuid
                }
            }
            Loader {
                width: parent.width
                active: wifi.detailUuid === saved.modelData.uuid
                sourceComponent: Ipv4Form {
                    width: wifi.width
                    network: wifi.network
                    uuid: saved.modelData.uuid
                }
            }
        }
    }
    Text {
        width: parent.width
        visible: wifi.network.hasWifi
        text: I18n.t("network.saved_only")
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
    }
}
