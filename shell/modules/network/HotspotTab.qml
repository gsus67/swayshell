pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

Column {
    id: hotspot

    required property var network
    readonly property string defaultSsid: I18n.t("network.hotspot_default_ssid")
    property string ssid: defaultSsid
    property string password: ""
    property bool editing: false
    property bool revealed: false
    readonly property bool active: network.hotspotActive
    readonly property bool shareable: network.hotspotShareable
    readonly property bool canReveal: shareable || (!active && password !== "")
    readonly property bool wifiReady: network.hasWifi && network.wifiEnabled
    readonly property bool ready: network.hotspotReady(ssid, password)
    readonly property bool usesClientRadio: network.devices.some(device => device.name === network.wifiName
        && device.state.startsWith("connected") && device.connection !== "swayshell-hotspot")
    spacing: Theme.spacing

    onVisibleChanged: if (!visible) revealed = false
    onShareableChanged: revealed = false

    ListRow {
        width: parent.width
        label: I18n.t("network.hotspot")
        caption: false
        switchVisible: true
        switchChecked: hotspot.active
        switchInteractive: hotspot.network.available && !hotspot.network.busy && (hotspot.active || hotspot.wifiReady)
        Accessible.name: I18n.t(hotspot.active ? "network.hotspot_stop" : "network.hotspot_start")
        onSwitchRequested: {
            if (hotspot.active)
                hotspot.network.stopHotspot();
            else if (!hotspot.ready)
                hotspot.editing = true;
            else if (hotspot.network.startHotspot(hotspot.ssid, hotspot.password)) {
                hotspot.password = "";
                hotspot.editing = false;
            }
        }

        Rectangle {
            anchors.right: parent.right
            anchors.rightMargin: 2 * (Theme.labelFontSize + 2) + 3 * Theme.spacing
            anchors.verticalCenter: parent.verticalCenter
            width: badge.implicitWidth + 2 * Theme.spacing
            height: badge.implicitHeight + Theme.menuRowSpacing
            color: hotspot.active ? Theme.panelInsetAccent : Theme.panelInsetSurface
            radius: Theme.switchShape === "pill" ? height / 2 : 0

            Text {
                id: badge
                anchors.centerIn: parent
                text: I18n.t(hotspot.active ? "network.hotspot_on" : "network.hotspot_off")
                textFormat: Text.PlainText
                color: hotspot.active ? Theme.panelInsetAccentText : Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }
    }

    Text {
        width: parent.width
        visible: text !== ""
        text: hotspot.active ? I18n.t("network.hotspot_note")
            : !hotspot.wifiReady ? I18n.t("network.hotspot_needs_wifi")
            : hotspot.usesClientRadio ? I18n.t("network.hotspot_channel_note") : ""
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: hotspot.usesClientRadio && !hotspot.active ? Theme.warning : Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
    }

    Column {
        width: parent.width
        visible: !hotspot.editing
        spacing: Theme.menuRowSpacing

        ListRow {
            width: parent.width
            label: I18n.t("network.hotspot_ssid")
            detail: hotspot.shareable ? hotspot.network.hotspotCredentials.ssid
                : hotspot.active ? I18n.t("common.unknown") : hotspot.ssid
            plainDetail: true
            caption: false
        }
        ListRow { width: parent.width; label: I18n.t("network.hotspot_password") }
        Row {
            id: secret
            width: parent.width
            spacing: Theme.menuRowSpacing

            Text {
                width: Math.max(0, secret.width
                    - (showPassword.visible ? showPassword.width + secret.spacing : 0)
                    - (copyButton.visible ? copyButton.width + secret.spacing : 0))
                height: Theme.rowHeight
                leftPadding: Theme.spacing
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                text: !hotspot.canReveal ? "—" : !hotspot.revealed ? "••••••••"
                    : hotspot.shareable ? hotspot.network.hotspotCredentials.password : hotspot.password
                textFormat: Text.PlainText
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                Accessible.ignored: true
            }
            IconButton {
                id: showPassword
                visible: hotspot.canReveal
                label: I18n.t(hotspot.revealed ? "network.password_hide" : "network.password_show")
                onClicked: hotspot.revealed = !hotspot.revealed
            }
            IconButton {
                id: copyButton
                visible: hotspot.shareable
                label: I18n.t("network.hotspot_copy_short")
                description: I18n.t("network.hotspot_copy")
                interactive: !hotspot.network.busy
                opacity: interactive ? 1 : Theme.disabledControlOpacity
                onClicked: hotspot.network.copyPassword()
            }
        }
        Text {
            width: parent.width
            visible: text !== ""
            text: hotspot.shareable ? I18n.t(hotspot.network.copyStatusKey)
                : hotspot.active ? I18n.t("network.hotspot_credentials_unavailable") : ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: hotspot.network.copyStatusKey === "network.hotspot_copy_failed" ? Theme.warning : Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
    }

    Column {
        width: parent.width
        visible: hotspot.editing
        spacing: Theme.menuRowSpacing

        ListRow { width: parent.width; label: I18n.t("network.hotspot_ssid") }
        ThemedField {
            width: parent.width
            maximumLength: 32
            text: hotspot.ssid
            placeholder: hotspot.defaultSsid
            onEdited: value => hotspot.ssid = value
        }
        ListRow { width: parent.width; label: I18n.t("network.hotspot_password") }
        ThemedField {
            width: parent.width
            maximumLength: 63
            text: hotspot.password
            password: true
            placeholder: I18n.t("network.hotspot_password_hint")
            onEdited: value => hotspot.password = value
        }
        Text {
            width: parent.width
            visible: text !== ""
            text: hotspot.password !== "" && !hotspot.ready ? I18n.t("network.hotspot_invalid")
                : hotspot.active ? I18n.t("network.hotspot_next_start") : ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: hotspot.password !== "" && !hotspot.ready ? Theme.warning : Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
    }

    IconButton {
        width: parent.width
        label: I18n.t(hotspot.editing ? "network.hotspot_done" : "network.hotspot_edit")
        highlighted: hotspot.editing
        color: highlighted ? Theme.panelInsetAccent : Theme.panelInsetSurface
        onClicked: {
            hotspot.revealed = false;
            hotspot.editing = !hotspot.editing;
        }
    }
}
