pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui
import "../../core/NetworkModel.js" as Model

Column {
    id: wifi

    required property var network
    property string selectedUuid: ""
    readonly property var known: network.hasWifi ? network.wifiProfiles : []
    // Only the rows are bounded. Connected networks, the ones in range and the chosen one go in
    // first. As text, so that a scan which changes only signals does not rebuild the rows.
    readonly property string shownUuids: Model.boundedProfiles(known, profile => network.wifiProfileActive(profile.uuid)
        || profile.uuid === selectedUuid || network.networks.some(ap => ap.ssid === profile.ssid))
        .map(profile => profile.uuid).join(" ")
    readonly property var shown: known.length <= Model.PROFILE_ROWS
        ? known : known.filter(profile => shownUuids.split(" ").includes(profile.uuid))
    readonly property string uuid: shown.some(profile => profile.uuid === selectedUuid)
        ? selectedUuid : shown[0]?.uuid || ""
    readonly property bool canConnect: network.available && network.wifiEnabled && !network.busy
    // Networks in range without a saved profile. `name` is what RefocusRepeater keys its rows by.
    readonly property var unsaved: network.hasWifi && network.wifiEnabled
        ? network.networks.filter(ap => !ap.active && !known.some(profile => profile.ssid === ap.ssid))
            .map(ap => Object.assign({name: ap.ssid}, ap))
        : []
    readonly property bool showsJoinError: joinForm.showsError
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

    RefocusRepeater {
        model: wifi.shown
        onRebuilt: (lost, reason) => {
            if (lost && !joinForm.focusInside())
                wifi.forceActiveFocus(reason);
        }
        Row {
            id: saved

            required property var modelData
            readonly property bool connected: wifi.network.wifiEnabled && wifi.network.wifiProfileActive(modelData.uuid)
            readonly property var accessPoint: connected && wifi.network.activeWifiProfiles.length === 1
                ? wifi.network.networks.find(ap => ap.active) || null
                : wifi.network.wifiEnabled ? wifi.network.networks.find(ap => ap.active === connected
                    && ap.ssid === modelData.ssid) || null : null
            width: wifi.width
            spacing: Theme.menuRowSpacing

            ListRow {
                id: profileRow
                objectName: "savedNetwork"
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
                Keys.onEnterPressed: wifi.selectedUuid = saved.modelData.uuid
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

    Text {
        width: parent.width
        visible: wifi.unsaved.length > 0
        text: I18n.t("network.available_networks")
        textFormat: Text.PlainText
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
        font.capitalization: Font.AllUppercase
    }

    // Outside the list: a scan rebuilds its rows and would lose what was typed.
    WifiJoinForm {
        id: joinForm
        width: parent.width
        network: wifi.network
        onClosed: ssid => wifi.focusNetwork(ssid)
    }

    RefocusRepeater {
        id: found
        model: wifi.unsaved
        onRebuilt: (lost, reason) => {
            if (lost && !joinForm.focusInside())
                wifi.focusNetwork("");
        }
        ListRow {
            id: nearby

            required property var modelData
            readonly property bool supported: wifi.network.joinSupported(modelData.ssid, modelData.security)

            objectName: "newNetwork"
            width: wifi.width
            height: contextLabel !== "" ? Theme.menuDetailHeight : implicitHeight
            label: Theme.plainText(modelData.ssid, 80)
            contextLabel: wifi.network.joiningSsid === modelData.ssid ? I18n.t("network.join_connecting")
                : supported ? "" : I18n.t("network.join_unsupported")
            icon: wifi.network.wifiSignalIcon(modelData.signal)
            detailIcon: modelData.secured ? Icons.glyph("locked") : ""
            caption: false
            activeFocusOnTab: true
            actionable: supported
            focusHighlight: true
            Accessible.role: supported ? Accessible.Button : Accessible.StaticText
            Accessible.name: label
            // «Connecting…» or «Not supported».
            Accessible.description: contextLabel
            Accessible.onPressAction: choose()
            // Holding the key down must not go on into the form and connect.
            Keys.onReturnPressed: event => { if (!event.isAutoRepeat) choose(); }
            Keys.onEnterPressed: event => { if (!event.isAutoRepeat) choose(); }
            Keys.onSpacePressed: event => { if (!event.isAutoRepeat) choose(); }

            function choose(): void {
                if (supported)
                    joinForm.open(modelData.ssid, modelData.security);
            }

            TapHandler { onTapped: nearby.choose() }
        }
    }

    // The row of that network, or the first one; the tab itself when the list is empty.
    function focusNetwork(ssid: string): void {
        let target = found.itemAt(0);
        for (let index = 0; index < found.count; index++) {
            if (found.itemAt(index)?.modelData.ssid === ssid)
                target = found.itemAt(index);
        }
        (target ?? wifi).forceActiveFocus(Qt.TabFocusReason);
    }
}
