import QtQuick
import qs.core

// Reusable IPv4 settings for one saved connection (Wi-Fi details and wired tab).
// Only plain data reaches the service; NetworkModel.js validates it and builds the fixed nmcli argv.
Column {
    id: form

    required property var network
    // Saved-profile UUID; the service refuses anything outside its snapshot.
    required property string uuid
    property string method: "auto"
    property string address: ""
    property string gateway: ""
    property string dnsMode: "dhcp"
    property string dns: ""
    property bool addressEdited: false
    property bool dnsEdited: false
    onUuidChanged: {
        method = "auto";
        address = "";
        gateway = "";
        dnsMode = "dhcp";
        dns = "";
        addressEdited = false;
        dnsEdited = false;
    }
    readonly property var cfg: ({method: form.method, address: form.address, gateway: form.gateway,
                                 dnsMode: form.dnsMode, dns: form.dns,
                                 addressEdited: form.addressEdited, dnsEdited: form.dnsEdited})
    readonly property bool ready: network.ipv4Ready(form.uuid, form.cfg)
    readonly property bool edited: addressEdited || dnsEdited
    readonly property int optionWidth: Math.floor((width - 3 * Theme.spacing) / 4)

    spacing: Theme.spacing

    Row {
        spacing: Theme.spacing
        IconButton {
            width: (form.width - Theme.spacing) / 2
            label: I18n.t("network.ipv4_auto")
            highlighted: form.method === "auto"
            onClicked: {
                form.method = "auto";
                form.addressEdited = true;
            }
        }
        IconButton {
            width: (form.width - Theme.spacing) / 2
            label: I18n.t("network.ipv4_manual")
            highlighted: form.method === "manual"
            onClicked: {
                form.method = "manual";
                form.addressEdited = true;
            }
        }
    }

    Column {
        width: form.width
        spacing: Theme.spacing
        visible: form.method === "manual"

        ListRow { width: parent.width; label: I18n.t("network.ipv4_address") }
        ThemedField {
            width: parent.width
            text: form.address
            placeholder: "192.168.1.20/24"
            invalid: form.edited && !form.ready
            onEdited: value => {
                form.address = value;
                form.addressEdited = true;
            }
        }
        ListRow { width: parent.width; label: I18n.t("network.ipv4_gateway") }
        ThemedField {
            width: parent.width
            text: form.gateway
            placeholder: "192.168.1.1"
            invalid: form.edited && !form.ready
            onEdited: value => {
                form.gateway = value;
                form.addressEdited = true;
            }
        }
    }

    ListRow { width: parent.width; label: I18n.t("network.ipv4_dns") }
    Row {
        spacing: Theme.spacing
        IconButton {
            width: form.optionWidth
            label: I18n.t("network.dns_dhcp")
            highlighted: form.dnsMode === "dhcp"
            onClicked: {
                form.dnsMode = "dhcp";
                form.dnsEdited = true;
            }
        }
        IconButton {
            width: form.optionWidth
            label: I18n.t("network.dns_cloudflare")
            highlighted: form.dnsMode === "cloudflare"
            onClicked: {
                form.dnsMode = "cloudflare";
                form.dnsEdited = true;
            }
        }
        IconButton {
            width: form.optionWidth
            label: I18n.t("network.dns_google")
            highlighted: form.dnsMode === "google"
            onClicked: {
                form.dnsMode = "google";
                form.dnsEdited = true;
            }
        }
        IconButton {
            width: form.optionWidth
            label: I18n.t("network.dns_custom")
            highlighted: form.dnsMode === "custom"
            onClicked: {
                form.dnsMode = "custom";
                form.dnsEdited = true;
            }
        }
    }
    ThemedField {
        width: parent.width
        visible: form.dnsMode === "custom"
        text: form.dns
        placeholder: "1.1.1.1, 9.9.9.9"
        invalid: form.dnsMode === "custom" && form.edited && !form.ready
        onEdited: value => {
            form.dns = value;
            form.dnsEdited = true;
        }
    }

    Text {
        width: parent.width
        visible: form.edited && !form.ready
        text: I18n.t("network.ipv4_invalid")
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.warning
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
    }

    IconButton {
        width: parent.width
        label: I18n.t("network.ipv4_apply")
        interactive: form.ready && form.network.available && !form.network.busy
        onClicked: {
            if (form.network.applyIpv4(form.uuid, form.cfg)) {
                form.addressEdited = false;
                form.dnsEdited = false;
            }
        }
    }
}
