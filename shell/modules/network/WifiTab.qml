pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Column {
    id: wifi

    required property var network
    property string selectedUuid: ""
    readonly property var known: network.hasWifi ? network.wifiProfiles : []
    readonly property string uuid: known.some(profile => profile.uuid === selectedUuid)
        ? selectedUuid : known[0]?.uuid || ""
    readonly property bool canConnect: network.available && network.wifiEnabled && !network.busy
    spacing: Theme.menuRowSpacing

    Text {
        width: parent.width
        text: I18n.t("network.known_networks")
        textFormat: Text.PlainText
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
        font.capitalization: Font.AllUppercase
    }

    Repeater {
        model: wifi.known
        Row {
            id: saved

            required property var modelData
            readonly property bool connected: wifi.network.wifiEnabled && wifi.network.wifiProfileActive(modelData.uuid)
            readonly property var accessPoint: connected && wifi.network.activeWifiProfiles.length === 1
                ? wifi.network.networks.find(ap => ap.active) || null
                : wifi.network.wifiEnabled ? wifi.network.networks.find(ap => ap.active === connected
                    && ap.ssid === modelData.name) || null : null
            width: wifi.width
            spacing: Theme.menuRowSpacing

            ListRow {
                id: profileRow
                width: parent.width - (connectButton.visible ? connectButton.width + saved.spacing : 0)
                height: saved.connected ? Theme.menuDetailHeight : implicitHeight
                label: saved.accessPoint?.ssid || saved.modelData.name
                contextLabel: saved.connected ? I18n.t("common.connected") : ""
                icon: saved.accessPoint ? wifi.network.wifiSignalIcon(saved.accessPoint.signal)
                    : Icons.glyph("wifi-unavailable")
                detailIcon: saved.accessPoint?.secured ? Icons.glyph("locked") : ""
                caption: false
                activeFocusOnTab: true
                Accessible.role: Accessible.RadioButton
                Accessible.checkable: true
                Accessible.checked: wifi.uuid === saved.modelData.uuid
                Accessible.onPressAction: wifi.selectedUuid = saved.modelData.uuid
                Keys.onReturnPressed: wifi.selectedUuid = saved.modelData.uuid
                Keys.onSpacePressed: wifi.selectedUuid = saved.modelData.uuid

                Rectangle {
                    anchors.fill: parent
                    z: -1
                    radius: Theme.controlRadius
                    color: profileRow.activeFocus || wifi.uuid === saved.modelData.uuid
                        ? Theme.panelInsetSurface : Theme.clear
                }
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                TapHandler { onTapped: wifi.selectedUuid = saved.modelData.uuid }
            }

            IconButton {
                id: connectButton
                anchors.verticalCenter: parent.verticalCenter
                visible: !saved.connected
                label: I18n.t("network.connect_profile")
                interactive: wifi.canConnect
                opacity: interactive ? 1 : Theme.disabledControlOpacity
                onClicked: wifi.network.connectProfile(saved.modelData.uuid)
            }
        }
    }

    Text {
        width: parent.width
        visible: text !== ""
        text: !wifi.network.hasWifi ? I18n.t("network.no_wifi")
            : !wifi.network.wifiEnabled ? I18n.t("network.wifi_off") : ""
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
    }

    ListRow {
        width: parent.width
        visible: wifi.network.hasWifi && wifi.uuid === ""
        label: I18n.t("network.ipv4_no_profile")
        labelColor: Theme.muted
    }

    Ipv4Form {
        width: parent.width
        visible: wifi.network.hasWifi
        network: wifi.network
        uuid: wifi.uuid
    }
}
