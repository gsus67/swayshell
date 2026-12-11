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
    property int tab: 0
    implicitWidth: Theme.networkPanelWidth
    implicitHeight: Math.min(Theme.networkPanelMaxHeight, contents.implicitHeight + 2 * Theme.spacing)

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
            Row {
                width: parent.width
                spacing: Theme.spacing
                IconButton {
                    width: (contents.width - 2 * Theme.spacing) / 3
                    label: I18n.t("network.tab_wifi")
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
            WiredTab { visible: panel.tab === 2; width: contents.width; network: panel.network }
        }
    }
}
