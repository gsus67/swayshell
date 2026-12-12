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
    // 0 = Wi-Fi, 1 = hotspot, 2 = wired. Each tab is its own component; the panel only switches them.
    property int tab: network.devicesKnown && !network.hasWifi ? 2 : 0
    property string globalDnsMode: ""
    property string globalDns: ""
    property bool globalDnsEdited: false
    readonly property bool hasSavedProfiles: network.profiles.length > 0 || network.wiredProfiles.length > 0
    readonly property bool globalDnsValid: network.dnsValid(globalDnsMode, globalDns)
    readonly property bool globalDnsReady: globalDnsEdited && hasSavedProfiles
        && network.globalDnsReady(globalDnsMode, globalDns)
    implicitWidth: Theme.networkPanelWidth
    implicitHeight: Math.min(Theme.networkPanelMaxHeight, contents.implicitHeight + 2 * Theme.spacing)

    Connections {
        target: panel.network
        function onGlobalDnsApplied(mode, custom) {
            if (panel.globalDnsMode === mode && panel.globalDns === custom)
                panel.globalDnsEdited = false;
        }
    }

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

            ListRow {
                width: parent.width
                label: I18n.t("network.title")
                icon: panel.network.icon
                detail: panel.network.status
            }
            Row {
                width: parent.width
                spacing: Theme.spacing
                IconButton {
                    width: (contents.width - 2 * Theme.spacing) / 3
                    label: I18n.t("network.tab_wifi")
                    icon: Icons.glyph("wifi-high")
                    highlighted: panel.tab === 0
                    onClicked: panel.tab = 0
                }
                IconButton {
                    width: (contents.width - 2 * Theme.spacing) / 3
                    label: I18n.t("network.tab_hotspot")
                    highlighted: panel.tab === 1
                    onClicked: panel.tab = 1
                }
                IconButton {
                    width: (contents.width - 2 * Theme.spacing) / 3
                    label: I18n.t("network.tab_wired")
                    icon: Icons.glyph("ethernet")
                    highlighted: panel.tab === 2
                    onClicked: panel.tab = 2
                }
            }
            Text {
                width: parent.width
                text: Theme.plainText(panel.network.error, 256)
                visible: text !== ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.warning
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }
            WifiTab { visible: panel.tab === 0; width: contents.width; network: panel.network }
            HotspotTab { visible: panel.tab === 1; width: contents.width; network: panel.network }
            WiredTab {
                visible: panel.tab === 2
                width: contents.width
                network: panel.network
                deviceState: state => panel.deviceState(state)
            }
            ListRow { width: parent.width; label: I18n.t("network.global_dns") }
            Row {
                id: globalDnsRow
                width: parent.width
                spacing: Theme.spacing
                readonly property int optionWidth: Math.floor((width - 3 * Theme.spacing) / 4)

                IconButton {
                    width: globalDnsRow.optionWidth
                    label: I18n.t("network.dns_dhcp")
                    highlighted: panel.globalDnsMode === "dhcp"
                    onClicked: {
                        panel.globalDnsMode = "dhcp";
                        panel.globalDnsEdited = true;
                    }
                }
                IconButton {
                    width: globalDnsRow.optionWidth
                    label: I18n.t("network.dns_cloudflare")
                    highlighted: panel.globalDnsMode === "cloudflare"
                    onClicked: {
                        panel.globalDnsMode = "cloudflare";
                        panel.globalDnsEdited = true;
                    }
                }
                IconButton {
                    width: globalDnsRow.optionWidth
                    label: I18n.t("network.dns_google")
                    highlighted: panel.globalDnsMode === "google"
                    onClicked: {
                        panel.globalDnsMode = "google";
                        panel.globalDnsEdited = true;
                    }
                }
                IconButton {
                    width: globalDnsRow.optionWidth
                    label: I18n.t("network.dns_custom")
                    highlighted: panel.globalDnsMode === "custom"
                    onClicked: {
                        panel.globalDnsMode = "custom";
                        panel.globalDnsEdited = true;
                    }
                }
            }
            ThemedField {
                width: parent.width
                visible: panel.globalDnsMode === "custom"
                text: panel.globalDns
                placeholder: "1.1.1.1, 9.9.9.9"
                invalid: panel.globalDnsMode === "custom" && panel.globalDnsEdited && !panel.globalDnsValid
                onEdited: value => {
                    panel.globalDns = value;
                    panel.globalDnsEdited = true;
                }
            }
            Text {
                width: parent.width
                visible: panel.globalDnsMode === "custom" && panel.globalDnsEdited && !panel.globalDnsValid
                text: I18n.t("network.global_dns_invalid")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.warning
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
            IconButton {
                width: parent.width
                label: I18n.t("network.global_dns_apply")
                interactive: panel.globalDnsReady && panel.network.available && !panel.network.busy
                onClicked: panel.network.applyGlobalDns(panel.globalDnsMode, panel.globalDns)
            }
            Text {
                width: parent.width
                text: I18n.t("network.global_dns_note")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }
    }
}
