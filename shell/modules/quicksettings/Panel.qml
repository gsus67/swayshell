pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import qs.core
import qs.ui
import "../../core/AudioLevels.js" as Levels

Item {
    id: panel

    required property var settings
    required property var screen
    required property var services

    readonly property var controls: QuickSettings
    readonly property var network: controls.network
    readonly property var bluetooth: controls.bluetooth
    readonly property var nightlight: controls.nightlight
    readonly property var audio: controls.audio
    readonly property var brightness: controls.brightness
    readonly property var battery: controls.battery

    implicitWidth: Theme.quickSettingsWidth
    implicitHeight: Math.min(Theme.quickSettingsMaxHeight, contents.implicitHeight + 2 * Theme.spacing)

    // The host loads this panel when it opens, whatever opened it (bar click, IPC or shortcut), and
    // unloads it when it closes: loading it is the one moment the gamma capability is checked.
    Component.onDestruction: {
        panel.controls?.panelClosed();
        if (panel.followed)
            panel.followed.unwatch();
        if (panel.brightness)
            panel.brightness.dragging = false;
    }

    function portsFor(node, input) {
        return audio?.portsFor ? audio.portsFor(node, input) : [];
    }

    function otherPorts(input) {
        return audio?.otherPorts ? audio.otherPorts(input) : [];
    }

    // Eleven and Crystal replace the switches with the same tiles.
    readonly property bool tileLayout: Theme.eleven || Theme.crystal
    // The loose modules with no button on the bar of this screen that the quick settings button stands
    // in for. The bar decides it: it knows the theme, the tray and what fits.
    readonly property var stoodIn: panel.services?.standsInFor?.("quicksettings", panel.screen?.name ?? "") ?? []
    // The lists below stand in for the loose Wi-Fi and Bluetooth modules, whatever the theme: they only
    // show when that module is off (the Eleven/Crystal layout turns them off) or when this button stands
    // in for it (the bar hides the loose button behind this one); otherwise they would duplicate it.
    readonly property bool looseNetworkOff: !panel.services?.network?.moduleEnabled || stoodIn.includes("network")
    readonly property bool looseBluetoothOff: !panel.services?.bluetooth || stoodIn.includes("bluetooth")
    // With the loose module off, forgetting, searching and pairing open here, only when asked for.
    readonly property bool bluetoothManageable: looseBluetoothOff && !!panel.bluetooth?.available
        && panel.bluetooth.powered && panel.bluetooth.canPair === true
    property bool bluetoothManaging: false
    // Turning the adapter off closes it: turning it on again does not reopen it by itself.
    onBluetoothManageableChanged: if (!bluetoothManageable) bluetoothManaging = false

    // The paired devices are only read on demand, and only while the list that shows them can appear
    // (the loose Bluetooth module is off, or this button stands in for it because the bar hides the
    // loose button; a loose button that stays on the bar reads them itself): ask for them when the
    // panel opens and whenever the service behind it or that condition changes, as the Bluetooth panel
    // does.
    function refreshBluetooth(): void {
        follow();
        if (panel.looseBluetoothOff && panel.bluetooth?.refreshDevices)
            panel.bluetooth.refreshDevices();
    }
    // Nothing reads the Bluetooth status before a panel opens: while this one is open it keeps the
    // service (the loose module's, which is idle until then, or the controls' own) reading.
    property var followed: null
    function follow(): void {
        if (followed === panel.bluetooth) return;
        if (followed) followed.unwatch();
        followed = panel.bluetooth?.watch ? panel.bluetooth : null;
        if (followed) followed.watch();
    }
    onBluetoothChanged: refreshBluetooth()
    onLooseBluetoothOffChanged: refreshBluetooth()
    Component.onCompleted: {
        // First, so that the destruction hook always pairs with an opening.
        panel.controls?.panelOpened();
        // Taken once: the next opening starts at the top again.
        section = panel.controls?.section ?? "";
        if (section !== "") {
            panel.controls.section = "";
            sectionLater.start();
        }
        refreshBluetooth();
        // The panel is created on each opening: ports are never polled.
        if (panel.audio?.refreshPorts)
            panel.audio.refreshPorts();
    }
    // The panel keeps the keyboard-focused control in view with any theme: the Wi-Fi and Bluetooth
    // lists follow the loose modules, so they can show up with the classic theme too.
    readonly property Item focusedItem: panel.Window.activeFocusItem
    // Set while a rebuilt row takes the focus back: its Column has not placed it yet.
    property bool holdReveal: false
    onFocusedItemChanged: {
        if (focusInside(contents))
            section = "";
        if (!holdReveal)
            reveal(focusedItem);
    }

    // The part a bar icon asked for (QuickSettings.section): it stays at the top while the panel takes its
    // size and the lists fill in, until the person moves the panel or the focus.
    property string section: ""
    property Timer sectionLater: Timer {
        interval: 0
        onTriggered: panel.showSection()
    }
    function showSection(): void {
        // With its list hidden (radio off), a part shows at its switch, or its tile.
        const item = ({network: [wifiList, panel.tileLayout ? wifiTile : wifiSwitch],
                       bluetooth: [bluetoothList, panel.tileLayout ? bluetoothTile : bluetoothSwitch],
                       audio: [volumeCard], battery: [batteryLink]})[panel.section]?.find(part => part.visible);
        if (!item)
            return;
        contents.forceLayout();
        scroll.contentY = Math.max(0, Math.min(item.mapToItem(scroll.contentItem, 0, 0).y,
                                               scroll.contentHeight - scroll.height));
    }

    // Gives the focus back to a rebuilt row without moving the panel: settleListFocus reveals it once placed.
    function refocus(item: Item, reason: int): void {
        holdReveal = true;
        item.forceActiveFocus(reason);
        holdReveal = false;
    }

    // Scrolls view just enough to show item, which lives in view.contentItem.
    function scrollInto(view: var, item: var): void {
        const top = item.mapToItem(view.contentItem, 0, 0).y;
        view.contentY = Math.max(0, Math.min(top, Math.max(view.contentY, top + item.height - view.height)));
    }

    // Only a control inside this panel's contents moves anything: the focus can sit on another part of the
    // window, and that is nothing to scroll this panel to.
    function reveal(item) {
        for (let ancestor = item?.parent; ancestor; ancestor = ancestor.parent) {
            if (ancestor === contents) {
                scrollInto(scroll, item);
                return;
            }
        }
    }

    // Whether the keyboard focus sits on some control of this panel, or of one part of it.
    function focusInside(container: Item): bool {
        for (let item = panel.Window.activeFocusItem; item; item = item.parent) {
            if (item === container)
                return true;
        }
        return false;
    }

    // The control with the keyboard focus if it shows whole in the panel, or null. A list notes it before
    // its new rows are placed, so that a refresh only brings back what it pushed out of view itself.
    function focusInView(): var {
        const item = panel.Window.activeFocusItem;
        if (!item)
            return null;
        const top = item.mapToItem(scroll, 0, 0).y;
        return top >= -1 && top + item.height <= scroll.height + 1 ? item : null;
    }

    function nodeName(node: var): string {
        return Theme.plainText(panel.audio?.nodeLabel ? panel.audio.nodeLabel(node) : Levels.deviceLabel(node), 80);
    }

    // A refresh that changes a list rebuilds its rows, and a Column only places them when it polishes,
    // after the rows took the focus back, so they take it without moving the panel. Once the new rows
    // exist (the next turn of the event loop) the Column is laid out on the spot and the row that has the
    // focus is brought into view, if the one it replaces showed whole (`focusedShown`). When that network
    // or device is gone (`lost`), the first row takes the focus, or the panel itself when the list is
    // empty, so the keyboard never ends up on nothing.
    function settleListFocus(repeater: var, rows: var, lost: bool, reason: int): void {
        // The audio lists (RefocusRepeater) have rows with several controls; the others are one each.
        if (repeater.layOut)
            repeater.layOut(contents);
        rows.forceLayout();
        let focused = null;
        let first = null;
        for (let index = 0; index < repeater.count; index++) {
            const row = repeater.itemAt(index);
            if (!row)
                continue;
            focused = focused ?? (repeater.focusedIn ? repeater.focusedIn(row) : row.activeFocus ? row : null);
            first = first ?? (repeater.controls ? repeater.controls(row)[0] ?? null : row);
        }
        // The focus of a destroyed row may fall back to the list that scrolls it.
        if (!focused && lost && (!focusInside(panel) || panel.Window.activeFocusItem === scroll)) {
            focused = first;
            if (focused)
                refocus(focused, reason);
            else
                panel.forceActiveFocus();
        }
        // With the focus somewhere else (another list, or below this one), a list that grows pushes that
        // control down: every Column up to the panel's is laid out, and it is brought into view too, but
        // only if it showed before (`seen`): one the person scrolled away from stays where it is.
        for (let item = rows.parent; item && item !== contents.parent; item = item.parent) {
            if (typeof item.forceLayout === "function")
                item.forceLayout();
        }
        const active = panel.Window.activeFocusItem;
        reveal(focused ? (repeater.focusedShown ? focused : null) : repeater.seen === active ? active : null);
    }

    Flickable {
        id: scroll
        anchors.fill: parent
        anchors.margins: Theme.spacing
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        clip: true
        onContentHeightChanged: if (panel.section !== "") panel.sectionLater.start()
        onHeightChanged: if (panel.section !== "") panel.sectionLater.start()
        onMovementStarted: panel.section = ""

        ScrollBar.vertical: ThemedScrollBar {
            id: scrollBar
            onPressedChanged: if (pressed) panel.section = ""
        }

        Column {
            id: contents

            width: parent.width - scrollBar.gutterWidth
            spacing: Theme.spacing

            Column {
                width: parent.width
                spacing: Theme.spacing
                visible: !panel.tileLayout
                    && !!(panel.controls.wifiReady || panel.bluetooth?.available || panel.controls.nightlightReady)

                Toggle {
                    id: wifiSwitch
                    objectName: "wifi"
                    visible: panel.controls.wifiReady
                    switchInteractive: visible && !panel.network.busy
                    label: I18n.t("network.wifi")
                    icon: Icons.glyph(switchChecked ? "wifi-high" : "wifi-off")
                    switchChecked: visible && panel.network.wifiEnabled
                    onSwitchRequested: panel.network.setWifi(!panel.network.wifiEnabled)
                }
                Toggle {
                    id: bluetoothSwitch
                    objectName: "bluetooth"
                    visible: !!panel.bluetooth?.available
                    switchInteractive: visible && !panel.bluetooth.busy && !panel.bluetooth.stale
                    label: I18n.t("module.bluetooth.name")
                    icon: Icons.glyph("bluetooth")
                    switchChecked: visible && panel.bluetooth.powered
                    onSwitchRequested: panel.bluetooth.setPower()
                }
                Toggle {
                    objectName: "nightlight"
                    visible: panel.controls.nightlightReady
                    switchInteractive: visible && !panel.controls.probingGamma
                    label: I18n.t("module.nightlight.name")
                    icon: Icons.glyph("nightlight")
                    switchChecked: visible && panel.nightlight.active
                    onSwitchRequested: panel.nightlight.toggle()
                }
            }

            // Tiles are declared one by one so that a state change never recreates the focused one.
            // Every tile is one column wide, also when it is alone on its row.
            Flow {
                id: tiles
                objectName: "elevenTiles"
                readonly property int columns: Theme.crystal ? 2 : 3
                // Which tiles there are, in their order below. Service state, not child visibility: that
                // one is effective and would never turn back on.
                readonly property var offered: [!!panel.controls.wifiReady, !!panel.bluetooth?.available,
                    !!panel.controls.nightlightReady, !!(panel.controls.volumeReady && panel.audio?.toggleMute),
                    !!(panel.controls.inputReady && panel.audio?.toggleMute), panel.stoodIn.includes("display")]

                // Where each column starts: the pixels that do not divide evenly are shared among the
                // columns, so that every row ends at the same edge.
                function columnStart(column: int): real {
                    return Math.floor(column * (width + spacing) / columns);
                }

                function widthFor(slot: int): real {
                    const column = offered.slice(0, slot).filter(Boolean).length % columns;
                    return columnStart(column + 1) - spacing - columnStart(column);
                }

                width: parent.width
                spacing: Theme.spacing
                visible: panel.tileLayout && offered.includes(true)

                Keys.onPressed: event => {
                    const shown = Array.from(tiles.children).filter(child => child.visible);
                    const index = shown.findIndex(child => child.activeFocus);
                    if (index < 0)
                        return;
                    const last = shown.length - 1;
                    const row = tiles.columns;
                    let target = index;
                    if (event.key === Qt.Key_Left)
                        target = index - 1;
                    else if (event.key === Qt.Key_Right)
                        target = index + 1;
                    else if (event.key === Qt.Key_Up)
                        target = index - row;
                    else if (event.key === Qt.Key_Down && Math.floor(index / row) < Math.floor(last / row))
                        target = Math.min(last, index + row);
                    if (target === index || target < 0 || target > last)
                        return;
                    shown[target].forceActiveFocus(Qt.TabFocusReason);
                    event.accepted = true;
                }

                ElevenQuickTile {
                    id: wifiTile
                    objectName: "eleven-wifi"
                    width: tiles.widthFor(0)
                    visible: tiles.offered[0]
                    interactive: !panel.network?.busy
                    active: panel.network?.wifiEnabled === true
                    text: I18n.t("network.wifi")
                    // The name of the joined network says more than "on".
                    readonly property var joined: (panel.network?.networks ?? []).find(item => item.active) ?? null
                    status: active && joined ? Theme.plainText(joined.ssid, 80) : I18n.t(active ? "common.on" : "common.off")
                    glyph: Icons.glyph(active ? "wifi-high" : "wifi-off")
                    onRequested: panel.network.setWifi(!panel.network.wifiEnabled)
                }
                ElevenQuickTile {
                    id: bluetoothTile
                    objectName: "eleven-bluetooth"
                    width: tiles.widthFor(1)
                    visible: tiles.offered[1]
                    interactive: !panel.bluetooth?.busy && !panel.bluetooth?.stale
                    active: panel.bluetooth?.powered === true
                    text: I18n.t("module.bluetooth.name")
                    status: I18n.t(active ? "common.on" : "common.off")
                    glyph: Icons.glyph("bluetooth")
                    onRequested: panel.bluetooth.setPower()
                }
                ElevenQuickTile {
                    objectName: "eleven-nightlight"
                    width: tiles.widthFor(2)
                    visible: tiles.offered[2]
                    interactive: !panel.controls.probingGamma
                    active: panel.nightlight?.active === true
                    text: I18n.t("module.nightlight.name")
                    status: I18n.t(active ? "common.on" : "common.off")
                    glyph: Icons.glyph("nightlight")
                    onRequested: panel.nightlight.toggle()
                }
                ElevenQuickTile {
                    objectName: "eleven-sound"
                    width: tiles.widthFor(3)
                    visible: tiles.offered[3]
                    active: !panel.audio?.sink?.audio?.muted
                    text: I18n.t("quicksettings.sound")
                    status: active ? (panel.audio?.percentage ?? 0) + "%" : I18n.t("quicksettings.muted")
                    glyph: panel.audio?.icon || Icons.glyph("audio-high")
                    onRequested: panel.audio.toggleMute(panel.audio.sink)
                }
                ElevenQuickTile {
                    objectName: "eleven-microphone"
                    width: tiles.widthFor(4)
                    visible: tiles.offered[4]
                    active: !panel.audio?.source?.audio?.muted
                    text: I18n.t("quicksettings.microphone")
                    status: I18n.t(active ? "common.on" : "quicksettings.muted")
                    glyph: panel.audio?.inputIcon || Icons.glyph("microphone")
                    onRequested: panel.audio.toggleMute(panel.audio.source)
                }
                // Its bar button is hidden behind this one, so its panel opens from here.
                ElevenQuickTile {
                    objectName: "eleven-display"
                    width: tiles.widthFor(5)
                    visible: tiles.offered[5]
                    opens: true
                    text: I18n.t("quicksettings.displays")
                    status: I18n.t("quicksettings.display_open")
                    glyph: Icons.glyph("system")
                    onRequested: panel.services?.openModule("display", panel.screen?.name ?? "")
                }
                // "No molestar" is not here: Eleven and CrystalShell already have its switch in the
                // notification centre of the clock panel, and two controls for one state would be a duplicate.
            }

            // Sound, microphone and brightness come before the lists, so their sliders never move down.
            Card {
                id: volumeCard
                objectName: "volumeCard"
                visible: panel.controls.volumeReady || panel.controls.outputs.length > 0
                    || panel.otherPorts(false).length > 0

                ListRow {
                    width: parent.width
                    visible: panel.controls.volumeReady
                    bare: Theme.crystal
                    icon: panel.audio?.icon ?? ""
                    label: I18n.t("quicksettings.volume")
                    detail: Math.round(volume.value) + "%"
                }
                RowLayout {
                    width: parent.width
                    visible: panel.controls.volumeReady
                    spacing: Theme.spacing

                    IconButton {
                        objectName: "volumeMute"
                        Layout.alignment: Qt.AlignVCenter
                        visible: !!panel.audio?.toggleMute
                        icon: panel.audio?.icon || Icons.glyph("audio-high")
                        description: I18n.t(panel.audio?.sink?.audio?.muted ? "audio.unmute" : "audio.mute")
                        highlighted: !!panel.audio?.sink?.audio?.muted
                        onClicked: panel.audio.toggleMute(panel.audio.sink)
                    }
                    LevelSlider {
                        id: volume
                        objectName: "volume"
                        trackColor: Theme.crystal ? Theme.panelOutline : Theme.controlFill(volume)
                        Layout.fillWidth: true
                        Accessible.name: I18n.t("audio.output_volume")
                        value: panel.audio?.percentage ?? 0
                        onMoved: panel.audio.setVolume(panel.audio.sink, value / 100)
                    }
                }
                DeviceToggle {
                    id: outputToggle
                    objectName: "outputToggle"
                    visible: panel.controls.outputs.length > 0 || panel.otherPorts(false).length > 0
                    input: false
                    node: panel.audio?.sink ?? null
                    list: outputSection
                }
                Column {
                    id: outputSection
                    width: parent.width
                    spacing: Math.round(Theme.spacing / 2)
                    visible: outputToggle.expanded

                    RefocusRepeater {
                        id: outputRows
                        view: panel
                        model: panel.controls.outputs
                        onRebuilt: (lost, reason) => panel.settleListFocus(outputRows, outputSection, lost, reason)
                        DeviceGroup {
                            required property var modelData
                            width: outputSection.width
                            rowName: "output"
                            node: modelData
                            active: modelData === panel.audio?.sink
                            input: false
                        }
                    }
                    OtherPorts {
                        width: parent.width
                        input: false
                    }
                }
            }

            Card {
                objectName: "inputCard"
                visible: panel.controls.inputReady || panel.controls.inputs.length > 0
                    || panel.otherPorts(true).length > 0

                ListRow {
                    width: parent.width
                    bare: Theme.crystal
                    icon: panel.audio?.inputIcon ?? ""
                    label: I18n.t("quicksettings.microphone")
                    detail: panel.controls.inputReady ? Math.round(inputVolume.value) + "%" : ""
                }
                RowLayout {
                    width: parent.width
                    visible: panel.controls.inputReady
                    spacing: Theme.spacing

                    IconButton {
                        objectName: "inputMute"
                        Layout.alignment: Qt.AlignVCenter
                        visible: !!panel.audio?.toggleMute
                        icon: panel.audio?.inputIcon || Icons.glyph(panel.audio?.source?.audio?.muted ? "microphone-muted" : "microphone")
                        description: I18n.t(panel.audio?.source?.audio?.muted ? "audio.unmute" : "audio.mute")
                        highlighted: !!panel.audio?.source?.audio?.muted
                        onClicked: panel.audio.toggleMute(panel.audio.source)
                    }
                    LevelSlider {
                        id: inputVolume
                        objectName: "inputVolume"
                        trackColor: Theme.crystal ? Theme.panelOutline : Theme.controlFill(inputVolume)
                        Layout.fillWidth: true
                        Accessible.name: I18n.t("audio.input_volume")
                        value: panel.audio?.inputPercentage ?? 0
                        onMoved: panel.audio.setVolume(panel.audio.source, value / 100)
                    }
                }
                DeviceToggle {
                    id: inputToggle
                    objectName: "inputToggle"
                    visible: panel.controls.inputs.length > 0 || panel.otherPorts(true).length > 0
                    input: true
                    node: panel.audio?.source ?? null
                    list: inputSection
                }
                Column {
                    id: inputSection
                    width: parent.width
                    spacing: Math.round(Theme.spacing / 2)
                    visible: inputToggle.expanded

                    RefocusRepeater {
                        id: inputRows
                        view: panel
                        model: panel.controls.inputs
                        onRebuilt: (lost, reason) => panel.settleListFocus(inputRows, inputSection, lost, reason)
                        DeviceGroup {
                            required property var modelData
                            width: inputSection.width
                            rowName: "input"
                            node: modelData
                            active: modelData === panel.audio?.source
                            input: true
                        }
                    }
                    OtherPorts {
                        width: parent.width
                        input: true
                    }
                }
            }

            Text {
                objectName: "audioError"
                visible: !!panel.audio?.portError
                width: parent.width
                text: panel.audio?.portError ? I18n.t(panel.audio.portError) : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.warning
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }

            Card {
                objectName: "brightnessCard"
                visible: !!panel.brightness?.available

                ListRow {
                    width: parent.width
                    bare: Theme.crystal
                    icon: Icons.glyph("brightness")
                    label: I18n.t("module.brightness.name")
                    detail: Math.round(brightness.position * 100) + "%"
                }
                LevelSlider {
                    id: brightness
                    objectName: "brightness"
                    trackColor: Theme.crystal ? Theme.panelOutline : Theme.controlFill(brightness)
                    width: parent.width
                    Accessible.name: I18n.t("quicksettings.brightness_accessible")
                    live: false
                    enabled: !panel.brightness?.writing
                    value: panel.brightness?.reading?.percent ?? 0

                    function commit(): void {
                        panel.brightness?.change(value);
                    }
                    // A drag can end at the last preview position without emitting moved again.
                    onPressedChanged: {
                        if (panel.brightness)
                            panel.brightness.dragging = pressed;
                        if (!pressed)
                            commit();
                    }
                    onMoved: if (!pressed) commit()
                }
            }

            // The switches and tiles only turn the radios on and off: the networks and the paired
            // devices are listed here, so connecting does not need the loose modules. Each list shows
            // while the matching loose module is off, or while this button stands in for it (the bar
            // hides the loose button behind this one), whatever the theme. Otherwise they would
            // duplicate it.
            // Both lists are a card like the volume one and show all their rows: the panel's own Flickable
            // is the only thing that scrolls, so no row is cut inside a box and no second bar shows.
            Card {
                id: wifiList
                objectName: "wifiList"
                readonly property bool shown: panel.looseNetworkOff && panel.controls.wifiReady
                    && panel.network?.wifiEnabled === true
                readonly property var visibleNetworks: shown ? (panel.network?.networks ?? []).slice(0, 8) : []

                spacing: Math.round(Theme.spacing / 2)
                visible: shown

                RowLayout {
                    width: parent.width
                    spacing: Theme.spacing

                    // A section title, not a row: it draws no box of its own.
                    ListRow {
                        objectName: "wifiHeader"
                        Layout.fillWidth: true
                        label: I18n.t("network.wifi")
                        caption: true
                        bare: true
                    }
                    IconButton {
                        objectName: "wifiRefresh"
                        Layout.alignment: Qt.AlignVCenter
                        icon: Icons.glyph("wifi-high")
                        description: I18n.t("network.refresh")
                        interactive: !panel.network?.busy
                        onClicked: panel.network?.refresh(true)
                    }
                }
                Column {
                    id: wifiRows

                    width: parent.width
                    spacing: Math.round(Theme.spacing / 2)

                    Repeater {
                        id: wifiRepeater

                        // A scan that changes some signal assigns the whole list again and the rows are
                        // rebuilt: the row with the focus is put back on the same network.
                        property string focusedSsid: ""
                        property bool focusedShown: false
                        // Deferred until the new rows exist. The Repeater owns the Timer, so
                        // closing the panel drops the call.
                        property Timer settleLater: Timer {
                            interval: 0
                            onTriggered: {
                                const lost = wifiRepeater.focusedSsid !== "";
                                wifiRepeater.focusedSsid = "";
                                panel.settleListFocus(wifiRepeater, wifiRows, lost, Qt.OtherFocusReason);
                            }
                        }

                        model: wifiList.visibleNetworks
                        onItemRemoved: (index, item) => {
                            if (item.activeFocus) {
                                // Still set once the new rows exist: that network is not in the list any more.
                                focusedSsid = item.modelData.ssid;
                                // Of several changes in one turn only the first one still saw its row placed.
                                if (!settleLater.running)
                                    focusedShown = panel.focusInView() === item;
                            }
                        }
                        // Also with the focus elsewhere: the new rows may move it out of view. They are not
                        // placed yet, and of several changes in one turn the first one still saw the old ones.
                        property var seen: null
                        onModelChanged: {
                            if (!settleLater.running)
                                seen = panel.focusInView();
                            settleLater.start();
                        }
                        onItemAdded: (index, item) => {
                            if (focusedSsid !== "" && item.modelData.ssid === focusedSsid) {
                                focusedSsid = "";
                                panel.refocus(item, Qt.OtherFocusReason);
                            }
                        }

                        ListRow {
                            id: accessPoint

                            required property var modelData
                            // A saved profile connects at once; a new open or WPA personal network opens the form.
                            readonly property var profile: (panel.network?.wifiProfiles ?? []).find(item => item.ssid === modelData.ssid) ?? null
                            readonly property bool supported: profile !== null
                                || panel.network?.joinSupported(modelData.ssid, modelData.security) === true
                            readonly property bool joinable: !modelData.active && supported && !panel.network?.busy

                            objectName: "wifiNetwork"
                            width: wifiRows.width
                            bare: Theme.crystal
                            // The «Connected» line needs the taller row, as in the network panel.
                            height: contextLabel !== "" ? Theme.menuDetailHeight : implicitHeight
                            label: Theme.plainText(modelData.ssid, 80)
                            contextLabel: modelData.active ? I18n.t("common.connected")
                                : panel.network?.joiningSsid === modelData.ssid ? I18n.t("network.join_connecting")
                                : supported ? "" : I18n.t("network.join_unsupported")
                            icon: panel.network?.wifiSignalIcon(modelData.signal) ?? ""
                            detailIcon: modelData.secured ? Icons.glyph("locked") : ""
                            caption: false
                            // The row that has the focus keeps its highlight and its place in the Tab order
                            // while the service is busy: only acting on it waits (connect()).
                            activeFocusOnTab: joinable || activeFocus
                            // Hover and the hand cursor only for a row that can act now (joinable); the
                            // keyboard focus highlight stays on the focused row even when it cannot.
                            actionable: joinable
                            focusHighlight: true
                            // A network that cannot be joined is plain text, not a button that does nothing.
                            Accessible.role: joinable ? Accessible.Button : Accessible.StaticText
                            Accessible.name: label
                            Accessible.description: [contextLabel,
                                I18n.t("quicksettings.wifi_signal", {value: modelData.signal})]
                                .filter(part => part !== "").join(", ")
                            Accessible.onPressAction: connect()
                            // Holding the key down does not join again and again.
                            Keys.onReturnPressed: event => { if (!event.isAutoRepeat) connect(); }
                            Keys.onEnterPressed: event => { if (!event.isAutoRepeat) connect(); }
                            Keys.onSpacePressed: event => { if (!event.isAutoRepeat) connect(); }

                            function connect(): void {
                                if (!joinable)
                                    return;
                                if (profile !== null)
                                    panel.network?.connectProfile(profile.uuid);
                                else
                                    joinForm.open(modelData.ssid, modelData.security);
                            }

                            TapHandler { onTapped: accessPoint.connect() }
                        }
                    }
                }
                // Below the list, not in a row of it: a scan rebuilds the rows and would lose what was typed.
                WifiJoinForm {
                    id: joinForm
                    width: parent.width
                    network: panel.network
                    onClosed: ssid => wifiList.focusNetwork(ssid)
                }

                function focusNetwork(ssid: string): void {
                    for (let index = 0; index < wifiRepeater.count; index++) {
                        const row = wifiRepeater.itemAt(index);
                        if (row?.modelData.ssid === ssid) {
                            row.forceActiveFocus(Qt.TabFocusReason);
                            return;
                        }
                    }
                    panel.forceActiveFocus();
                }
            }

            Card {
                id: bluetoothList
                objectName: "bluetoothList"
                readonly property bool shown: panel.looseBluetoothOff && !!panel.bluetooth?.available
                    && panel.bluetooth.powered && (panel.bluetooth.devices?.length ?? 0) > 0
                    && !bluetoothManager.active

                spacing: Math.round(Theme.spacing / 2)
                visible: shown

                ListRow {
                    objectName: "bluetoothHeader"
                    width: parent.width
                    label: I18n.t("bluetooth.paired")
                    caption: true
                    bare: true
                }
                Column {
                    id: bluetoothRows

                    width: parent.width
                    spacing: Math.round(Theme.spacing / 2)

                    Repeater {
                        id: bluetoothRepeater

                        // Same as the Wi-Fi rows: a refresh that changes a device rebuilds them.
                        property string focusedAddress: ""
                        property bool focusedShown: false
                        property Timer settleLater: Timer {
                            interval: 0
                            onTriggered: {
                                const lost = bluetoothRepeater.focusedAddress !== "";
                                bluetoothRepeater.focusedAddress = "";
                                panel.settleListFocus(bluetoothRepeater, bluetoothRows, lost, Qt.OtherFocusReason);
                            }
                        }

                        model: bluetoothList.shown ? (panel.bluetooth?.devices ?? []) : []
                        onItemRemoved: (index, item) => {
                            if (item.activeFocus) {
                                // Still set once the new rows exist: that device is not in the list any more.
                                focusedAddress = item.modelData.address;
                                if (!settleLater.running)
                                    focusedShown = panel.focusInView() === item;
                            }
                        }
                        property var seen: null
                        onModelChanged: {
                            if (!settleLater.running)
                                seen = panel.focusInView();
                            settleLater.start();
                        }
                        onItemAdded: (index, item) => {
                            if (focusedAddress !== "" && item.modelData.address === focusedAddress) {
                                focusedAddress = "";
                                panel.refocus(item, Qt.OtherFocusReason);
                            }
                        }

                        ListRow {
                            id: device

                            required property var modelData
                            readonly property bool joinable: !panel.bluetooth?.busy && !panel.bluetooth?.stale

                            objectName: "bluetoothDevice"
                            width: bluetoothRows.width
                            bare: Theme.crystal
                            // The «Connected» line needs the taller row, as in the network panel.
                            height: contextLabel !== "" ? Theme.menuDetailHeight : implicitHeight
                            label: Theme.plainText(modelData.name, 80)
                            contextLabel: modelData.connected ? I18n.t("common.connected") : ""
                            icon: Icons.glyph("bluetooth")
                            caption: false
                            // The row that has the focus keeps its highlight and its place in the Tab order
                            // while the service is busy: only acting on it waits (toggle()).
                            activeFocusOnTab: joinable || activeFocus
                            // Hover and the hand cursor only for a row that can act now (joinable); the
                            // keyboard focus highlight stays on the focused row even when it cannot.
                            actionable: joinable
                            focusHighlight: true
                            // A device that cannot act now is plain text, not a button that does nothing.
                            Accessible.role: joinable ? Accessible.Button : Accessible.StaticText
                            Accessible.name: label
                            Accessible.onPressAction: toggle()
                            // Holding the key down does not toggle again and again.
                            Keys.onReturnPressed: event => { if (!event.isAutoRepeat) toggle(); }
                            Keys.onEnterPressed: event => { if (!event.isAutoRepeat) toggle(); }
                            Keys.onSpacePressed: event => { if (!event.isAutoRepeat) toggle(); }

                            function toggle(): void {
                                if (joinable)
                                    panel.bluetooth?.toggleDevice(modelData.address);
                            }

                            TapHandler { onTapped: device.toggle() }
                        }
                    }
                }
            }

            IconButton {
                objectName: "bluetoothManage"
                visible: panel.bluetoothManageable
                label: I18n.t(panel.bluetoothManaging ? "bluetooth.manage_close" : "bluetooth.manage")
                ignoreAutoRepeat: true
                onClicked: panel.bluetoothManaging = !panel.bluetoothManaging
            }
            Loader {
                id: bluetoothManager
                width: parent.width
                active: panel.bluetoothManageable && panel.bluetoothManaging
                visible: active
                // Again once laid out: the pairing controls are focused as they appear.
                onHeightChanged: if (active) panel.reveal(panel.focusedItem)
                sourceComponent: BluetoothView { monitor: panel.bluetooth }
            }

            Column {
                id: streamSection
                width: parent.width
                spacing: Math.round(Theme.spacing / 2)
                visible: panel.controls.streams.length > 0

                ListRow {
                    width: parent.width
                    label: I18n.t("audio.streams")
                    caption: true
                    bare: true
                }
                RefocusRepeater {
                    id: streamRows
                    view: panel
                    model: panel.controls.streams.slice(0, 32)
                    onRebuilt: (lost, reason) => panel.settleListFocus(streamRows, streamSection, lost, reason)
                    StreamDelegate {
                        required property var modelData
                        width: contents.width
                        node: modelData
                    }
                }
            }

            // With no network button on the bar, this is the way to the hotspot, wired and DNS settings.
            PanelLink {
                objectName: "networkPanel"
                moduleId: "network"
                opens: panel.stoodIn.includes("network") && panel.services?.network?.moduleEnabled === true
                    && panel.network?.available === true
                visible: opens
                icon: visible ? panel.network.icon : ""
                label: I18n.t("module.network.name")
            }

            // Its panel holds the power profiles, which are nowhere else.
            PanelLink {
                id: batteryLink
                objectName: "battery"
                moduleId: "battery"
                opens: panel.stoodIn.includes("battery") && !!panel.services?.battery
                readonly property bool hasBattery: panel.battery?.available === true
                visible: hasBattery || opens
                width: opens ? parent.width : implicitWidth
                icon: hasBattery ? Icons.batteryIcon(panel.battery.percent, panel.battery.entries[0].charging,
                    panel.battery.entries[0].status || "") : Icons.glyph("profile-performance")
                label: hasBattery ? panel.battery.percent + "%" : I18n.t("battery.power_profile")
                Accessible.name: hasBattery ? I18n.t("quicksettings.battery", {value: label}) : label
            }

            ListRow {
                objectName: "quickMessage"
                readonly property string message: panel.brightness?.message || panel.bluetooth?.message || ""
                visible: message !== ""
                width: parent.width
                label: message
            }

            // The network's own warning, unless the join form already shows it: a failed read must not be
            // told as a failed Wi-Fi change. What a join has to say stays even if Wi-Fi went away during
            // it. Wrapped: a row would cut off the name of the temporary profile.
            Text {
                objectName: "quickNetworkError"
                width: parent.width
                visible: text !== ""
                text: !joinForm.showsError && (panel.controls.wifiReady
                        || String(panel.network?.joinFailureKey ?? "") !== "")
                    ? Theme.plainText(panel.network.error, 256) : ""
                Accessible.role: Accessible.AlertMessage
                Accessible.name: text
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.warning
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }

            ListRow {
                visible: !panel.controls.hasControls
                width: parent.width
                label: I18n.t("quicksettings.unavailable")
            }
        }
    }

    // A row that opens the panel of a module whose bar button is hidden.
    component PanelLink: ListRow {
        id: link

        property string moduleId
        property bool opens: false

        function open(): void {
            if (opens)
                panel.services?.openModule(moduleId, panel.screen?.name ?? "");
        }

        width: parent.width
        actionable: opens
        focusHighlight: opens
        activeFocusOnTab: opens
        detailIcon: opens ? Icons.glyph("next") : ""
        caption: false
        Accessible.role: opens ? Accessible.Button : Accessible.StaticText
        Accessible.onPressAction: open()
        Keys.onReturnPressed: event => { if (!event.isAutoRepeat) link.open(); }
        Keys.onEnterPressed: event => { if (!event.isAutoRepeat) link.open(); }
        Keys.onSpacePressed: event => { if (!event.isAutoRepeat) link.open(); }

        TapHandler { onTapped: link.open() }
    }

    component Toggle: ListRow {
        width: parent.width
        switchVisible: true
        unavailable: !switchInteractive
    }

    // The current device of a sound card; pressing it shows or hides the rest, folded on each opening.
    component DeviceToggle: ListRow {
        id: toggle

        required property bool input
        required property var node
        required property Item list
        property bool expanded: false

        function flip(): void {
            // Folding must not leave the keyboard on a row that is no longer shown.
            if (expanded && panel.focusInside(list))
                toggle.forceActiveFocus(Qt.TabFocusReason);
            expanded = !expanded;
        }

        width: parent.width
        bare: Theme.crystal
        caption: false
        actionable: true
        focusHighlight: true
        activeFocusOnTab: true
        label: node ? I18n.t(input ? "quicksettings.input_device" : "quicksettings.output_device",
                             {name: panel.nodeName(node)})
            : I18n.t(input ? "audio.input" : "quicksettings.audio_output")
        detailIcon: Icons.glyph(expanded ? "chevron-up" : "chevron-down")
        accessibleDescription: I18n.t(expanded ? "quicksettings.devices_hide" : "quicksettings.devices_show")
        Accessible.role: Accessible.Button
        Accessible.onPressAction: flip()
        Keys.onReturnPressed: event => { if (!event.isAutoRepeat) toggle.flip(); }
        Keys.onEnterPressed: event => { if (!event.isAutoRepeat) toggle.flip(); }
        Keys.onSpacePressed: event => { if (!event.isAutoRepeat) toggle.flip(); }

        TapHandler { onTapped: toggle.flip() }
    }

    // Crystal sets volume, microphone, brightness and the two lists on their own cards; elsewhere this is
    // a bare column.
    component Card: Rectangle {
        id: card

        default property alias content: body.data
        property alias spacing: body.spacing
        readonly property int inset: Theme.crystal ? Math.round(Theme.spacing / 2) : 0

        width: parent.width
        implicitHeight: body.implicitHeight + 2 * inset
        color: Theme.crystal ? Theme.controlFill(card) : Theme.clear
        radius: Theme.crystal ? Theme.controlRadius : 0
        border.width: Theme.crystal ? 1 : 0
        border.color: Theme.panelOutline

        Column {
            id: body
            x: card.inset
            y: card.inset
            width: card.width - 2 * card.inset
        }
    }

    component LevelSlider: ThemedSlider {
        to: 100
        stepSize: 1
        snapMode: Slider.SnapAlways
    }

    component DeviceGroup: Column {
        id: group
        required property var node
        required property bool active
        required property bool input
        required property string rowName

        spacing: Math.round(Theme.spacing / 2)

        DeviceDelegate {
            objectName: group.rowName
            width: group.width
            node: group.node
            active: group.active
            input: group.input
        }
        RefocusRepeater {
            id: portRows
            view: panel
            model: panel.portsFor(group.node, group.input)
            onRebuilt: (lost, reason) => panel.settleListFocus(portRows, group, lost, reason)
            DeviceDelegate {
                required property var modelData
                objectName: group.rowName + "Port"
                width: group.width
                indent: 2 * Theme.spacing
                port: modelData
                active: modelData.active
                input: group.input
            }
        }
    }

    component OtherPorts: Column {
        id: others
        required property bool input
        readonly property var entries: panel.otherPorts(input)

        spacing: Math.round(Theme.spacing / 2)
        visible: entries.length > 0

        ListRow {
            width: others.width
            label: I18n.t(others.input ? "audio.other_inputs" : "audio.other_outputs")
            caption: true
            bare: true
        }
        RefocusRepeater {
            id: otherRows
            view: panel
            model: others.entries.slice(0, 32)
            onRebuilt: (lost, reason) => panel.settleListFocus(otherRows, others, lost, reason)
            DeviceDelegate {
                required property var modelData
                objectName: others.input ? "inputOther" : "outputOther"
                width: others.width
                port: modelData
                active: false
                input: others.input
            }
        }
    }

    component DeviceDelegate: ItemDelegate {
        id: delegateItem
        // A row is either a PipeWire device (node) or one of its ports (port).
        property var node: null
        property var port: null
        property int indent: 0
        required property bool active
        required property bool input

        function label(): string {
            if (!port)
                return panel.nodeName(node);
            const name = Theme.plainText(Levels.portLabel(port), 80);
            return port.available ? name : I18n.t("audio.port_unplugged", {name: name});
        }

        text: label()
        highlighted: active
        // An ItemDelegate is left out of the Tab order by default, and so of the focus retention too.
        focusPolicy: Qt.StrongFocus
        Keys.onReturnPressed: event => { if (!event.isAutoRepeat) delegateItem.clicked(); }
        Keys.onEnterPressed: event => { if (!event.isAutoRepeat) delegateItem.clicked(); }
        Accessible.role: Accessible.RadioButton
        Accessible.checkable: true
        Accessible.checked: highlighted
        onClicked: {
            if (port)
                panel.audio.selectPort(port, input);
            else
                panel.audio.select(node, input);
        }

        HoverHandler {
            enabled: delegateItem.enabled
            cursorShape: Qt.PointingHandCursor
        }

        contentItem: Text {
            leftPadding: delegateItem.indent + marker.width + delegateItem.spacing
            text: delegateItem.text
            textFormat: Text.PlainText
            elide: Text.ElideRight
            verticalAlignment: Text.AlignVCenter
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            color: Theme.text
        }
        Rectangle {
            id: marker
            x: delegateItem.leftPadding + delegateItem.indent
            y: (delegateItem.height - height) / 2
            implicitWidth: Theme.audioMarkerSize
            implicitHeight: Theme.audioMarkerSize
            radius: Theme.controlRadius
            color: delegateItem.highlighted ? Theme.accentGlass : Theme.clear
            border.width: Theme.borderWidth
            border.color: Theme.accent
        }
        background: Rectangle {
            radius: Theme.controlRadius
            color: delegateItem.hovered || delegateItem.visualFocus ? Theme.surfaceGlass : Theme.clear
        }
    }

    component StreamDelegate: Rectangle {
        id: streamItem
        required property var node

        readonly property bool ready: !!(node && node.ready && node.audio)
        readonly property real maxVolume: panel.audio?.streamMaxVolume ?? 1.5
        readonly property string label: Theme.plainText(panel.audio?.streamLabel
            ? panel.audio.streamLabel(node) : Levels.streamLabel(node), 48) || I18n.t("audio.unknown_stream")
        readonly property url iconPath: panel.audio?.streamIcon ? panel.audio.streamIcon(node) : ""
        readonly property int volumePercent: ready ? Levels.percent(node.audio.volume, maxVolume) : 0

        objectName: "stream"
        implicitHeight: streamColumn.implicitHeight + 2 * Theme.spacing
        radius: Theme.controlRadius
        color: Theme.surfaceGlass
        border.width: Theme.rowStyle === "card" ? Theme.borderWidth : 0
        border.color: Theme.muted

        Column {
            id: streamColumn
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.leftMargin: Theme.spacing
            anchors.rightMargin: Theme.spacing
            anchors.verticalCenter: parent.verticalCenter
            spacing: Math.round(Theme.spacing / 2)

            RowLayout {
                width: parent.width
                spacing: Theme.spacing

                Item {
                    Layout.alignment: Qt.AlignVCenter
                    implicitWidth: 20
                    implicitHeight: 20

                    Image {
                        id: streamImage
                        objectName: "streamIcon"
                        anchors.fill: parent
                        source: streamItem.iconPath
                        sourceSize.width: width
                        sourceSize.height: height
                        fillMode: Image.PreserveAspectFit
                        visible: status === Image.Ready
                    }

                    IconGlyph {
                        anchors.centerIn: parent
                        text: Icons.glyph("application")
                        visible: streamImage.status !== Image.Ready
                        color: Theme.muted
                    }
                }

                Text {
                    objectName: "streamName"
                    Layout.fillWidth: true
                    text: streamItem.label
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                }

                Text {
                    objectName: "streamPercent"
                    visible: streamItem.ready
                    text: streamItem.volumePercent + "%"
                    textFormat: Text.PlainText
                    color: streamItem.volumePercent > 100 ? Theme.warning : Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }
            }

            RowLayout {
                width: parent.width
                spacing: Theme.spacing

                IconButton {
                    objectName: "streamMute"
                    Layout.alignment: Qt.AlignVCenter
                    visible: !!panel.audio?.toggleMute
                    icon: Icons.glyph(streamItem.ready
                        ? Levels.icon(streamItem.node.audio.volume, streamItem.node.audio.muted) : "audio-unavailable")
                    description: I18n.t(streamItem.ready && streamItem.node.audio.muted ? "audio.unmute" : "audio.mute")
                    interactive: streamItem.ready
                    highlighted: streamItem.ready && streamItem.node.audio.muted
                    onClicked: panel.audio.toggleMute(streamItem.node)
                }

                ThemedSlider {
                    objectName: "streamVolume"
                    Layout.fillWidth: true
                    enabled: streamItem.ready
                    from: 0
                    to: Math.round(streamItem.maxVolume * 100)
                    stepSize: 1
                    snapMode: Slider.SnapAlways
                    value: streamItem.volumePercent
                    Accessible.name: I18n.t("audio.stream_volume", {name: streamItem.label})
                    onMoved: panel.audio.setVolume(streamItem.node, value / 100)
                }
            }
        }
    }
}
