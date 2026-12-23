pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services
    readonly property var network: services.network
    property int chosenTab: -1
    readonly property int tab: chosenTab >= 0 ? chosenTab : network.devicesKnown && !network.hasWifi ? 2 : 0
    property bool qrOpen: false
    property bool qrPending: false
    readonly property bool showingQr: qrOpen && network.hotspotShareable
    property bool speedOverlayOpen: false
    property string draftDnsMode: ""
    property string draftDns: ""
    readonly property var activeWifi: network.wifiEnabled && network.hasWifi && !network.hotspotActive
        ? network.networks.find(ap => ap.active) || null : null
    readonly property var cable: network.connectionDetails.find(item => item.type === "ethernet")
    readonly property var wifi: network.connectionDetails.find(item => item.type === "wifi"
        && item.connection !== "swayshell-hotspot")
    readonly property var connection: tab === 2 ? cable || wifi : wifi || cable
    readonly property var activeDevice: network.devices.find(item => item.type === (tab === 2 ? "ethernet" : "wifi")
        && item.state.startsWith("connected") && item.connection && item.connection !== "--")
    readonly property string title: activeWifi?.ssid || activeDevice?.connection || connection?.connection
        || I18n.t("network.title")
    readonly property var dnsProfiles: network.clientProfiles()
    readonly property string unreadDnsUuid: dnsProfiles.find(profile => network.needsIpv4(profile.uuid))?.uuid || ""
    readonly property var savedDns: {
        const first = network.ipv4Profiles[dnsProfiles[0]?.uuid];
        if (!first)
            return null;
        return dnsProfiles.every(profile => {
            const saved = network.ipv4Profiles[profile.uuid];
            return saved && saved.dnsMode === first.dnsMode && saved.dns === first.dns;
        }) ? first : null;
    }
    readonly property string dnsMode: draftDnsMode || savedDns?.dnsMode || ""
    readonly property bool dnsValid: network.dnsValid(draftDnsMode, draftDns)

    implicitWidth: Theme.networkPanelWidth
    implicitHeight: Math.min(Theme.networkPanelMaxHeight,
        header.implicitHeight + contents.implicitHeight + 3 * Theme.spacing)
    onTabChanged: {
        qrOpen = false;
        body.contentY = 0;
    }
    onVisibleChanged: if (!visible) {
        qrOpen = false;
        closeSpeedOverlay();
        speedTest.reset();
    }
    onShowingQrChanged: if (!showingQr) {
        qrOpen = false;
        qrPending = false;
    }

    // Tab reaches rows and fields below the fold: the body follows the keyboard focus.
    readonly property Item focusedItem: Window.activeFocusItem
    onFocusedItemChanged: reveal(focusedItem)

    function reveal(item: var): void {
        for (let ancestor = item?.parent; ancestor; ancestor = ancestor.parent) {
            if (ancestor === contents) {
                const top = item.mapToItem(contents, 0, 0).y;
                body.contentY = Math.max(0, Math.min(top, Math.max(body.contentY, top + item.height - body.height)));
                return;
            }
        }
    }

    // The QR opens by itself when the hotspot becomes shareable and closes with it.
    function requestQr() {
        qrOpen = true;
        qrPending = true;
        sendQrRequest();
    }

    function sendQrRequest() {
        if (!qrPending || !showingQr || network.busy)
            return;
        qrPending = false;
        network.showQr();
    }

    Connections {
        target: panel.network
        function onHotspotShareableChanged() {
            if (panel.network.hotspotShareable)
                panel.requestQr();
            else
                panel.qrOpen = false;
        }
        function onBusyChanged() { panel.sendQrRequest(); }
    }

    SpeedTest {
        id: speedTest
        ifname: stats.ifname
        linkKey: stats.link
    }

    function openSpeedOverlay() {
        speedOverlayOpen = true;
        if (speedWindowLoader.item) {
            speedWindowLoader.item.open = true;
            return;
        }
        speedWindowLoader.setSource(Qt.resolvedUrl("../../core/SpeedTestWindow.qml"), {
            open: true,
            screen: panel.screen,
            speedTest: speedTest,
            title: panel.title,
            ifname: stats.ifname
        });
        speedWindowLoader.active = true;
        if (speedWindowLoader.status === Loader.Error || !speedWindowLoader.item) {
            speedOverlayOpen = false;
            speedWindowLoader.active = false;
        }
    }

    function unloadSpeedOverlay() {
        if (!speedOverlayOpen)
            speedWindowLoader.active = false;
    }

    function closeSpeedOverlay() {
        if (speedWindowLoader.item)
            speedWindowLoader.item.close();
        else if (speedTest.running)
            speedTest.cancel();
        speedOverlayOpen = false;
        speedWindowLoader.active = false;
    }

    Loader {
        id: speedWindowLoader
        active: false
        // Unloads after the window's own closed handler. The Timer is dropped with the loader.
        property Timer unloadLater: Timer {
            interval: 0
            onTriggered: panel.unloadSpeedOverlay()
        }
    }

    Binding {
        target: speedWindowLoader.item
        property: "screen"
        value: panel.screen
        when: speedWindowLoader.item !== null
    }

    Binding {
        target: speedWindowLoader.item
        property: "title"
        value: panel.title
        when: speedWindowLoader.item !== null
    }

    Binding {
        target: speedWindowLoader.item
        property: "ifname"
        value: stats.ifname
        when: speedWindowLoader.item !== null
    }

    Connections {
        target: speedWindowLoader.item
        function onClosed() {
            panel.speedOverlayOpen = false;
            speedWindowLoader.unloadLater.start();
        }
    }

    Connections {
        target: panel.network
        function onGlobalDnsApplied(mode, custom) {
            if (panel.draftDnsMode === mode && panel.draftDns === custom)
                panel.draftDnsMode = "";
        }
    }

    Timer {
        interval: 250
        repeat: true
        running: panel.visible && panel.network.available && panel.unreadDnsUuid !== ""
        triggeredOnStart: true
        onTriggered: panel.network.readIpv4(panel.unreadDnsUuid)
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

    component Divider: Rectangle {
        height: Theme.borderWidth
        color: Theme.muted
        opacity: Theme.disabledControlOpacity
    }

    component TabButton: IconButton {
        required property int index
        width: (tabs.width - 2 * tabs.spacing) / 3
        highlighted: panel.tab === index
        color: highlighted ? Theme.panelInsetAccent : Theme.panelInsetSurface
        Accessible.role: Accessible.PageTab
        Accessible.checkable: true
        Accessible.checked: highlighted
        onClicked: {
            panel.qrOpen = false;
            panel.chosenTab = index;
        }
    }

    Column {
        id: header
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.spacing
        spacing: Theme.spacing

        Row {
            id: headline
            width: parent.width
            spacing: Theme.menuRowSpacing

            IconGlyph {
                id: lead
                objectName: "headerIcon"
                anchors.verticalCenter: parent.verticalCenter
                slotSize: Theme.menuDetailHeight
                inkSize: Math.round(slotSize * 0.7)
                text: panel.network.icon
                color: Theme.accent
            }

            Column {
                width: Math.max(0, headline.width - lead.width - actions.width - 2 * headline.spacing)
                anchors.verticalCenter: parent.verticalCenter
                Text {
                    width: parent.width
                    text: Theme.plainText(panel.title, 80)
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize + Theme.menuRowSpacing
                    font.bold: true
                }
                Text {
                    width: parent.width
                    text: Theme.plainText(panel.network.status, 80)
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }
            }

            Row {
                id: actions
                anchors.verticalCenter: parent.verticalCenter
                spacing: Theme.menuRowSpacing

                IconButton {
                    icon: Icons.glyph("network-qr")
                    description: I18n.t("network.hotspot_qr")
                    highlighted: panel.showingQr
                    interactive: panel.network.hotspotShareable && (panel.qrOpen || !panel.network.busy)
                    opacity: interactive ? 1 : Theme.disabledControlOpacity
                    onClicked: {
                        body.contentY = 0;
                        if (panel.qrOpen) {
                            panel.qrOpen = false;
                            panel.qrPending = false;
                        } else {
                            panel.requestQr();
                        }
                    }
                }
                IconButton {
                    icon: Icons.glyph("network-measure")
                    description: I18n.t("network.measure")
                    highlighted: speedTest.running || panel.speedOverlayOpen
                    interactive: stats.measurable && !speedTest.running
                    opacity: interactive ? 1 : Theme.disabledControlOpacity
                    onClicked: {
                        panel.openSpeedOverlay();
                        speedTest.start();
                    }
                }
                IconButton {
                    icon: Icons.glyph("wifi-high")
                    description: I18n.t("network.refresh")
                    interactive: panel.network.available && panel.network.hasWifi
                        && panel.network.wifiEnabled && !panel.network.busy
                    opacity: interactive ? 1 : Theme.disabledControlOpacity
                    onClicked: {
                        panel.qrOpen = false;
                        panel.chosenTab = 0;
                        panel.network.refresh(true);
                    }
                }
                ListRow {
                    width: 2 * (Theme.labelFontSize + 2) + 2 * Theme.spacing
                    switchVisible: true
                    switchChecked: panel.network.wifiEnabled
                    switchInteractive: panel.network.available && panel.network.hasWifi && !panel.network.busy
                    opacity: panel.network.hasWifi ? 1 : Theme.disabledControlOpacity
                    Accessible.name: I18n.t("network.wifi")
                    onSwitchRequested: panel.network.setWifi(!panel.network.wifiEnabled)
                }
            }
        }

        NetworkStats {
            id: stats
            width: parent.width
            connection: panel.connection
            speedRunning: speedTest.running
        }
        Divider { width: parent.width }

        Text {
            text: I18n.t("network.global_dns")
            textFormat: Text.PlainText
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            font.capitalization: Font.AllUppercase
        }
        Row {
            id: dnsButtons
            width: parent.width
            spacing: Theme.menuRowSpacing / 2

            Repeater {
                model: [
                    {mode: "dhcp", labelKey: "network.dns_dhcp"},
                    {mode: "public_1", labelKey: "network.dns_cloudflare"},
                    {mode: "public_8", labelKey: "network.dns_google"},
                    {mode: "custom", labelKey: "network.dns_custom"}
                ]
                IconButton {
                    required property var modelData
                    width: (dnsButtons.width - 3 * dnsButtons.spacing) / 4
                    label: I18n.t(modelData.labelKey)
                    labelFontSize: Theme.labelFontSize
                    highlighted: panel.dnsMode === modelData.mode
                    color: highlighted ? Theme.panelInsetAccent : Theme.panelInsetSurface
                    interactive: panel.network.available && !panel.network.busy
                        && (panel.network.profiles.length > 0 || panel.network.wiredProfiles.length > 0)
                    opacity: interactive || highlighted ? 1 : Theme.disabledControlOpacity
                    Accessible.role: Accessible.RadioButton
                    Accessible.checkable: true
                    Accessible.checked: highlighted
                    onClicked: {
                        if (modelData.mode === "custom" && panel.draftDnsMode !== "custom")
                            panel.draftDns = panel.savedDns?.dnsMode === "custom" ? panel.savedDns.dns : "";
                        panel.draftDnsMode = modelData.mode;
                    }
                }
            }
        }
        ThemedField {
            width: parent.width
            visible: panel.draftDnsMode === "custom"
            text: panel.draftDns
            placeholder: "1.1.1.1, 9.9.9.9"
            invalid: text !== "" && !panel.dnsValid
            onEdited: value => panel.draftDns = value
        }
        Text {
            width: parent.width
            visible: panel.draftDnsMode === "custom" && panel.draftDns !== "" && !panel.dnsValid
            text: I18n.t("network.global_dns_invalid")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: Theme.warning
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
        IconButton {
            width: parent.width
            visible: panel.draftDnsMode !== ""
            label: I18n.t("network.global_dns_apply")
            highlighted: interactive
            interactive: panel.dnsValid && panel.network.available && !panel.network.busy
            opacity: interactive ? 1 : Theme.disabledControlOpacity
            onClicked: panel.network.applyGlobalDns(panel.draftDnsMode, panel.draftDns)
        }
        Divider { width: parent.width }

        Row {
            id: tabs
            width: parent.width
            spacing: Theme.menuRowSpacing
            TabButton { index: 0; label: I18n.t("network.tab_wifi") }
            TabButton { index: 1; label: I18n.t("network.tab_hotspot") }
            TabButton { index: 2; label: I18n.t("network.tab_wired") }
        }
    }

    Flickable {
        id: body
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: header.bottom
        anchors.bottom: parent.bottom
        anchors.margins: Theme.spacing
        clip: true
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds

        ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

        Column {
            id: contents
            width: body.width - scrollBar.gutterWidth
            spacing: Theme.spacing

            Text {
                width: parent.width
                text: Theme.plainText(panel.network.error, 256)
                visible: text !== "" && !wifiTab.showsJoinError
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.warning
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
            Column {
                width: parent.width
                visible: panel.showingQr
                spacing: Theme.spacing

                // Black on white with a quiet zone, whatever the theme is.
                Rectangle {
                    objectName: "qrCard"
                    readonly property int quietZone: 2 * Theme.spacing
                    width: Math.min(parent.width, 2 * Theme.fieldWidth)
                    height: width
                    anchors.horizontalCenter: parent.horizontalCenter
                    visible: parent.visible && panel.network.qrSvg !== ""
                    color: Theme.white
                    radius: Theme.menuRowSpacing
                    Accessible.role: Accessible.Graphic
                    Accessible.name: I18n.t("network.hotspot_qr")

                    Image {
                        anchors.fill: parent
                        anchors.margins: parent.quietZone
                        source: parent.visible ? "data:image/svg+xml;base64," + Qt.btoa(panel.network.qrSvg) : ""
                        sourceSize: Qt.size(width, height)
                        fillMode: Image.PreserveAspectFit
                        cache: false
                        smooth: false
                    }
                }
                Text {
                    width: parent.width
                    visible: parent.visible && panel.network.qrSvg === ""
                    text: I18n.t(panel.network.qrMissing ? "network.hotspot_qr_unavailable" : "network.checking")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: panel.network.qrMissing ? Theme.warning : Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }
                Column {
                    objectName: "qrFallback"
                    width: parent.width
                    visible: parent.visible && panel.network.qrMissing && panel.network.hotspotCredentials !== null
                    spacing: Theme.menuRowSpacing
                    Text {
                        width: parent.width
                        text: I18n.t("network.hotspot_ssid") + ": " + (panel.network.hotspotCredentials?.ssid ?? "")
                        textFormat: Text.PlainText
                        wrapMode: Text.WrapAnywhere
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize
                    }
                    Text {
                        width: parent.width
                        text: I18n.t("network.hotspot_password") + ": " + (panel.network.hotspotCredentials?.password ?? "")
                        textFormat: Text.PlainText
                        wrapMode: Text.WrapAnywhere
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.bodyFontSize
                    }
                }
            }
            WifiTab {
                id: wifiTab
                visible: panel.tab === 0 && !panel.showingQr
                width: contents.width
                network: panel.network
            }
            HotspotTab { visible: panel.tab === 1; width: contents.width; network: panel.network }
            WiredTab {
                visible: panel.tab === 2 && !panel.showingQr
                width: contents.width
                network: panel.network
                deviceState: state => panel.deviceState(state)
            }
        }
    }
}
