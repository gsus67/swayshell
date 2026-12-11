pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

// Hotspot setup fields are cleared when a start request is accepted.
Column {
    id: hotspot

    required property var network
    readonly property string defaultSsid: I18n.t("network.hotspot_default_ssid")
    property string ssid: defaultSsid
    property string password: ""
    readonly property bool ready: network.hotspotReady(ssid, password)
    readonly property bool typed: ssid !== defaultSsid || password !== ""
    spacing: Theme.spacing

    ListRow {
        width: parent.width
        label: I18n.t("network.hotspot")
        detail: I18n.t(hotspot.network.hotspotActive ? "network.hotspot_on" : "network.hotspot_off")
    }
    ListRow { width: parent.width; visible: !hotspot.network.hotspotActive; label: I18n.t("network.hotspot_ssid") }
    ThemedField {
        width: parent.width
        text: hotspot.ssid
        placeholder: hotspot.defaultSsid
        visible: !hotspot.network.hotspotActive
        invalid: hotspot.typed && !hotspot.ready
        onEdited: value => hotspot.ssid = value
    }
    ListRow { width: parent.width; visible: !hotspot.network.hotspotActive; label: I18n.t("network.hotspot_password") }
    ThemedField {
        width: parent.width
        text: hotspot.password
        password: true
        visible: !hotspot.network.hotspotActive
        placeholder: I18n.t("network.hotspot_password_hint")
        invalid: hotspot.typed && !hotspot.ready
        onEdited: value => hotspot.password = value
    }
    Text {
        width: parent.width
        visible: !hotspot.network.hotspotActive && hotspot.typed && !hotspot.ready
        text: I18n.t("network.hotspot_invalid")
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.warning
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
    }
    IconButton {
        width: parent.width
        label: hotspot.network.hotspotActive ? I18n.t("network.hotspot_stop") : I18n.t("network.hotspot_start")
        highlighted: hotspot.network.hotspotActive
        interactive: hotspot.network.available && !hotspot.network.busy
            && (hotspot.network.hotspotActive || (hotspot.ready && hotspot.network.wifiEnabled))
        onClicked: {
            if (hotspot.network.hotspotActive)
                hotspot.network.stopHotspot();
            else if (hotspot.network.startHotspot(hotspot.ssid, hotspot.password))
                hotspot.password = "";
        }
    }
    Text {
        width: parent.width
        text: I18n.t("network.hotspot_note")
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
    }
    Row {
        width: parent.width
        visible: hotspot.network.hotspotShareable
        spacing: Theme.spacing
        IconButton {
            width: (parent.width - Theme.spacing) / 2
            label: I18n.t("network.hotspot_qr")
            interactive: !hotspot.network.busy
            onClicked: hotspot.network.showQr()
        }
        IconButton {
            width: (parent.width - Theme.spacing) / 2
            label: I18n.t("network.hotspot_copy")
            interactive: !hotspot.network.busy
            onClicked: hotspot.network.copyPassword()
        }
    }
    ListRow {
        width: parent.width
        visible: hotspot.network.hotspotShareable && hotspot.network.qrMissing
        label: I18n.t("network.hotspot_qr_unavailable")
    }
    ListRow {
        width: parent.width
        visible: hotspot.network.hotspotActive && !hotspot.network.hotspotShareable
        label: I18n.t("network.hotspot_credentials_unavailable")
    }
    Image {
        width: parent.width * 0.7
        height: width
        anchors.horizontalCenter: parent.horizontalCenter
        visible: hotspot.network.hotspotShareable && hotspot.network.qrSvg !== ""
        source: visible ? "data:image/svg+xml;base64," + Qt.btoa(hotspot.network.qrSvg) : ""
        fillMode: Image.PreserveAspectFit
        cache: false
        smooth: false
    }
}
