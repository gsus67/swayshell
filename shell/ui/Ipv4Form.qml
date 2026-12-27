pragma ComponentBehavior: Bound
import QtQuick
import qs.core

Rectangle {
    id: form

    required property var network
    required property string uuid
    readonly property var saved: network && network.ipv4Profiles && uuid !== ""
        ? (network.ipv4Profiles[uuid] || null) : null
    readonly property string savedMethod: saved && saved.method ? saved.method : ""
    readonly property string savedAddress: saved && saved.address ? saved.address : ""
    readonly property string savedGateway: saved && saved.gateway ? saved.gateway : ""
    readonly property string savedDns: saved && saved.dns ? saved.dns : ""
    property string draftMethod: ""
    property string address: ""
    property string gateway: ""
    property string dns: ""
    property bool addressEdited: false
    property bool dnsEdited: false
    readonly property string method: draftMethod !== "" ? draftMethod : savedMethod
    readonly property var cfg: ({
        method: method, address: addressEdited ? address : savedAddress,
        gateway: addressEdited ? gateway : savedGateway,
        dnsMode: dns.trim() ? "custom" : "dhcp", dns: dns,
        addressEdited: addressEdited, dnsEdited: method === "manual" && dnsEdited
    })
    readonly property bool ready: network.ipv4Ready(uuid, cfg)
    readonly property bool edited: cfg.addressEdited || cfg.dnsEdited
    implicitHeight: fields.implicitHeight + 2 * Theme.spacing
    radius: Theme.controlRadius
    color: Theme.controlFill(form)
    border.width: Theme.rowStyle === "card" ? Theme.borderWidth : 0
    border.color: Theme.muted
    enabled: uuid !== "" && network.pendingIpv4?.uuid !== uuid
    // A disabled form dims as a whole; its buttons then skip their own dimming.
    opacity: enabled ? 1 : Theme.disabledControlOpacity
    onUuidChanged: resetDraft()

    function resetDraft() {
        draftMethod = "";
        address = "";
        gateway = "";
        dns = "";
        addressEdited = false;
        dnsEdited = false;
    }

    function chooseMethod(value) {
        if (!saved || method === value)
            return;
        if (!addressEdited) {
            address = savedAddress;
            gateway = savedGateway;
        }
        draftMethod = value;
        addressEdited = value !== savedMethod;
    }

    Timer {
        interval: 250
        repeat: true
        running: form.visible && form.network.available && form.uuid !== "" && form.network.needsIpv4(form.uuid)
        triggeredOnStart: true
        onTriggered: form.network.readIpv4(form.uuid)
    }

    Connections {
        target: form.network
        function onIpv4Saved(uuid) {
            if (form.uuid === uuid)
                form.resetDraft();
        }
    }

    Column {
        id: fields
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.spacing
        spacing: Theme.menuRowSpacing

        ListRow { width: parent.width; label: I18n.t("network.details") }

        Row {
            width: parent.width
            spacing: Theme.spacing
            IconButton {
                width: (parent.width - Theme.spacing) / 2
                height: Theme.menuHeaderHeight
                label: I18n.t("network.ipv4_auto")
                interactive: form.saved !== null
                dimmedByParent: !form.enabled
                highlighted: form.method === "auto"
                checkable: true
                checked: highlighted
                groupChoice: true
                onClicked: form.chooseMethod("auto")
            }
            IconButton {
                width: (parent.width - Theme.spacing) / 2
                height: Theme.menuHeaderHeight
                label: I18n.t("network.ipv4_manual")
                interactive: form.saved !== null
                dimmedByParent: !form.enabled
                highlighted: form.method === "manual"
                checkable: true
                checked: highlighted
                groupChoice: true
                onClicked: form.chooseMethod("manual")
            }
        }

        Column {
            width: parent.width
            spacing: Theme.menuRowSpacing
            visible: form.method === "manual"

            ListRow { width: parent.width; label: I18n.t("network.ipv4_address") }
            ThemedField {
                width: parent.width
                text: form.cfg.address
                placeholder: "192.168.1.20/24"
                onEdited: value => {
                    form.gateway = form.cfg.gateway;
                    form.address = value;
                    form.addressEdited = true;
                }
            }
            ListRow { width: parent.width; label: I18n.t("network.ipv4_gateway") }
            ThemedField {
                width: parent.width
                text: form.cfg.gateway
                placeholder: "192.168.1.1"
                onEdited: value => {
                    form.address = form.cfg.address;
                    form.gateway = value;
                    form.addressEdited = true;
                }
            }
            ListRow { width: parent.width; label: I18n.t("network.ipv4_dns") }
            ThemedField {
                width: parent.width
                text: form.dnsEdited ? form.dns : form.savedDns
                placeholder: "1.1.1.1, 9.9.9.9"
                onEdited: value => {
                    form.dns = value;
                    form.dnsEdited = true;
                }
            }
        }

        Text {
            width: parent.width
            visible: text !== ""
            text: form.edited && !form.ready ? I18n.t("network.ipv4_invalid")
                : form.savedMethod === "auto" ? I18n.t("network.ipv4_using_dhcp")
                : form.savedMethod === "manual" ? I18n.t("network.ipv4_using_manual") : ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: form.edited && !form.ready ? Theme.warning : Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }

        IconButton {
            width: parent.width
            visible: form.edited
            label: I18n.t("network.ipv4_apply")
            interactive: form.ready && form.network.available && !form.network.busy
            dimmedByParent: !form.enabled
            highlighted: interactive
            onClicked: form.network.applyIpv4(form.uuid, form.cfg)
        }
    }
}
