pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Column {
    id: wired

    required property var network
    required property var deviceState
    readonly property var ethernetDevices: network.devices.filter(device => device.type === "ethernet")
    spacing: Theme.menuRowSpacing

    Text {
        width: parent.width
        text: I18n.t("network.wired_connection")
        textFormat: Text.PlainText
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
        font.capitalization: Font.AllUppercase
    }
    Repeater {
        model: wired.ethernetDevices
        ListRow {
            required property var modelData
            width: wired.width
            height: Theme.menuDetailHeight
            icon: Icons.glyph("ethernet")
            label: modelData.connection && modelData.connection !== "--" ? modelData.connection : modelData.name
            contextLabel: label === modelData.name ? "" : Theme.plainText(modelData.name, 32)
            detail: wired.deviceState(modelData.state)
            caption: false
            plainDetail: true
        }
    }
    ListRow {
        width: parent.width
        visible: wired.network.wiredUuid === ""
        label: wired.ethernetDevices.length === 0 ? I18n.t("network.no_ethernet") : I18n.t("network.ipv4_no_profile")
        labelColor: Theme.muted
    }
    Ipv4Form {
        visible: wired.network.wiredUuid !== ""
        width: parent.width
        network: wired.network
        uuid: wired.network.wiredUuid
    }
}
