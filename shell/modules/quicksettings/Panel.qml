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

    Component.onDestruction: {
        if (panel.brightness)
            panel.brightness.dragging = false;
    }

    Flickable {
        anchors.fill: parent
        anchors.margins: Theme.spacing
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        clip: true

        ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

        Column {
            id: contents

            width: parent.width - scrollBar.gutterWidth
            spacing: Theme.spacing

            Column {
                width: parent.width
                spacing: Theme.spacing
                visible: !!(panel.controls.wifiReady || panel.bluetooth?.available || panel.controls.nightlightReady)

                Toggle {
                    objectName: "wifi"
                    visible: panel.controls.wifiReady
                    switchInteractive: visible && !panel.network.busy
                    label: I18n.t("network.wifi")
                    icon: Icons.glyph(switchChecked ? "wifi-high" : "wifi-off")
                    switchChecked: visible && panel.network.wifiEnabled
                    onSwitchRequested: panel.network.setWifi(!panel.network.wifiEnabled)
                }
                Toggle {
                    objectName: "bluetooth"
                    visible: !!panel.bluetooth?.available
                    switchInteractive: visible && !panel.bluetooth.busy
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

            Column {
                visible: panel.controls.volumeReady
                width: parent.width

                ListRow {
                    width: parent.width
                    icon: panel.audio?.icon ?? ""
                    label: I18n.t("quicksettings.volume")
                    detail: Math.round(volume.value) + "%"
                }
                RowLayout {
                    width: parent.width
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
                        Layout.fillWidth: true
                        Accessible.name: I18n.t("audio.output_volume")
                        value: panel.audio?.percentage ?? 0
                        onMoved: panel.audio.setVolume(panel.audio.sink, value / 100)
                    }
                }
            }

            Column {
                visible: !!panel.brightness?.available
                width: parent.width

                ListRow {
                    width: parent.width
                    icon: Icons.glyph("brightness")
                    label: I18n.t("module.brightness.name")
                    detail: Math.round(brightness.position * 100) + "%"
                }
                LevelSlider {
                    id: brightness
                    objectName: "brightness"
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

            Column {
                width: parent.width
                spacing: Math.round(Theme.spacing / 2)
                visible: panel.controls.outputs.length > 0

                ListRow {
                    width: parent.width
                    label: I18n.t("quicksettings.audio_output")
                    caption: true
                }
                Repeater {
                    model: panel.controls.outputs
                    DeviceDelegate {
                        required property var modelData
                        objectName: "output"
                        width: contents.width
                        node: modelData
                        active: modelData === panel.audio?.sink
                        input: false
                    }
                }
            }

            Column {
                width: parent.width
                spacing: Math.round(Theme.spacing / 2)
                visible: panel.controls.inputReady || panel.controls.inputs.length > 0

                ListRow {
                    width: parent.width
                    label: I18n.t("audio.input")
                    detail: panel.controls.inputReady ? Math.round(inputVolume.value) + "%" : ""
                    caption: true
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
                        Layout.fillWidth: true
                        Accessible.name: I18n.t("audio.input_volume")
                        value: panel.audio?.inputPercentage ?? 0
                        onMoved: panel.audio.setVolume(panel.audio.source, value / 100)
                    }
                }
                Repeater {
                    model: panel.controls.inputs
                    DeviceDelegate {
                        required property var modelData
                        objectName: "input"
                        width: contents.width
                        node: modelData
                        active: modelData === panel.audio?.source
                        input: true
                    }
                }
            }

            Column {
                width: parent.width
                spacing: Math.round(Theme.spacing / 2)
                visible: panel.controls.streams.length > 0

                ListRow {
                    width: parent.width
                    label: I18n.t("audio.streams")
                    caption: true
                }
                Repeater {
                    model: panel.controls.streams.slice(0, 32)
                    StreamDelegate {
                        required property var modelData
                        width: contents.width
                        node: modelData
                    }
                }
            }

            ListRow {
                objectName: "battery"
                visible: !!panel.battery?.available
                width: implicitWidth
                icon: visible ? Icons.batteryIcon(panel.battery.percent, panel.battery.entries[0].charging,
                    panel.battery.entries[0].status || "") : ""
                label: visible ? panel.battery.percent + "%" : ""
                Accessible.name: I18n.t("quicksettings.battery", {value: label})
            }

            ListRow {
                readonly property string message: panel.brightness?.message
                    || panel.bluetooth?.message || (panel.network?.error && panel.controls.wifiReady
                        ? I18n.t("quicksettings.wifi_error") : "")
                visible: message !== ""
                width: parent.width
                label: message
            }

            ListRow {
                visible: !panel.controls.hasControls
                width: parent.width
                label: I18n.t("quicksettings.unavailable")
            }
        }
    }

    component Toggle: ListRow {
        width: parent.width
        switchVisible: true
        unavailable: !switchInteractive
    }

    component LevelSlider: ThemedSlider {
        to: 100
        stepSize: 1
        snapMode: Slider.SnapAlways
    }

    component DeviceDelegate: ItemDelegate {
        id: delegateItem
        required property var node
        required property bool active
        required property bool input

        text: Theme.plainText(panel.audio?.nodeLabel
            ? panel.audio.nodeLabel(node) : Levels.deviceLabel(node), 80)
        highlighted: active
        Accessible.role: Accessible.RadioButton
        Accessible.checkable: true
        Accessible.checked: highlighted
        onClicked: panel.audio.select(node, input)

        HoverHandler {
            enabled: delegateItem.enabled
            cursorShape: Qt.PointingHandCursor
        }

        contentItem: Text {
            leftPadding: marker.width + delegateItem.spacing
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
            x: delegateItem.leftPadding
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
