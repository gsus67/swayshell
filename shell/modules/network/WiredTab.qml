pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

// Wired tab: Ethernet device state plus the same IPv4 form, bound to the cable's saved profile.
Column {
    id: wired

    required property var network
    required property var deviceState
    spacing: Theme.spacing

    Repeater {
        model: wired.network.devices.filter(device => device.type === "ethernet")
        ListRow {
            required property var modelData
            width: wired.width
            label: Theme.plainText(modelData.name, 48)
            detail: Theme.plainText(wired.deviceState(modelData.state), 64)
        }
    }
    ConnectionDetails { width: parent.width; network: wired.network; deviceType: "ethernet" }
    ListRow {
        width: parent.width
        visible: wired.network.wiredUuid === ""
        label: I18n.t("network.wired_none")
    }
    Ipv4Form {
        visible: wired.network.wiredUuid !== ""
        width: parent.width
        network: wired.network
        uuid: wired.network.wiredUuid
    }
}
