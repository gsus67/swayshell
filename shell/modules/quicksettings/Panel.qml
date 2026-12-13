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
                LevelSlider {
                    id: volume
                    objectName: "volume"
                    width: parent.width
                    Accessible.name: I18n.t("audio.output_volume")
                    value: panel.audio?.percentage ?? 0
                    onMoved: panel.audio.setVolume(panel.audio.sink, value / 100)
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
                    ItemDelegate {
                        required property var modelData
                        objectName: "output"
                        width: parent.width
                        text: Theme.plainText(modelData.description || modelData.name, 80)
                        highlighted: modelData === panel.audio?.sink
                        Accessible.checkable: true
                        Accessible.checked: highlighted
                        onClicked: panel.audio.select(modelData, false)

                        contentItem: Text {
                            leftPadding: marker.width + parent.spacing
                            text: parent.text
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            verticalAlignment: Text.AlignVCenter
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.bodyFontSize
                            color: Theme.text
                        }
                        Rectangle {
                            id: marker
                            x: parent.leftPadding
                            y: (parent.height - height) / 2
                            implicitWidth: Theme.audioMarkerSize
                            implicitHeight: Theme.audioMarkerSize
                            radius: Theme.controlRadius
                            color: parent.highlighted ? Theme.accent : Theme.clear
                            border.width: Theme.borderWidth
                            border.color: Theme.accent
                        }
                        background: Rectangle {
                            radius: Theme.controlRadius
                            color: parent.hovered || parent.visualFocus ? Theme.surfaceGlass : Theme.clear
                        }
                    }
                }
            }

            ListRow {
                objectName: "battery"
                visible: !!panel.battery?.available
                width: implicitWidth
                icon: visible ? Icons.batteryIcon(panel.battery.percent, panel.battery.entries[0].charging) : ""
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
}
