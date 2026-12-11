pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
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
    readonly property var power: controls.power
    property var confirmationService: null

    implicitWidth: 390
    implicitHeight: Math.min(440, contents.implicitHeight + 2 * Theme.spacing)

    Component.onDestruction: {
        if (panel.brightness)
            panel.brightness.dragging = false;
        if (confirmationService)
            confirmationService.cancel();
    }

    Flickable {
        anchors.fill: parent
        anchors.margins: Theme.spacing
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        clip: true

        Column {
            id: contents

            width: parent.width
            spacing: Theme.spacing

            Flow {
                width: parent.width
                spacing: Theme.spacing
                visible: !!(panel.controls.wifiReady || panel.bluetooth?.available || panel.controls.nightlightReady)

                Toggle {
                    id: wifi
                    objectName: "wifi"
                    visible: panel.controls.wifiReady
                    interactive: visible && !panel.network.busy
                    label: I18n.t("network.wifi")
                    icon: Icons.glyph(highlighted ? "wifi-high" : "wifi-off")
                    highlighted: visible && panel.network.wifiEnabled
                    onClicked: panel.network.setWifi(!panel.network.wifiEnabled)
                }
                Toggle {
                    id: bluetooth
                    objectName: "bluetooth"
                    visible: !!panel.bluetooth?.available
                    interactive: visible && !panel.bluetooth.busy
                    label: I18n.t("module.bluetooth.name")
                    icon: Icons.glyph("bluetooth")
                    highlighted: visible && panel.bluetooth.powered
                    onClicked: panel.bluetooth.setPower()
                }
                Toggle {
                    id: nightlight
                    objectName: "nightlight"
                    visible: panel.controls.nightlightReady
                    interactive: visible && !panel.controls.probingGamma
                    label: I18n.t("module.nightlight.name")
                    icon: Icons.glyph("nightlight")
                    highlighted: visible && panel.nightlight.active
                    onClicked: panel.nightlight.toggle()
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
                            color: Theme.text
                        }
                        Rectangle {
                            id: marker
                            x: parent.leftPadding
                            y: (parent.height - height) / 2
                            implicitWidth: 12
                            implicitHeight: 12
                            color: parent.highlighted ? Theme.barAccent : "transparent"
                            border.color: Theme.barAccent
                        }
                        background: Rectangle {
                            color: parent.hovered || parent.visualFocus ? Theme.surface : "transparent"
                        }
                    }
                }
            }

            Flow {
                width: parent.width
                spacing: Theme.spacing / 2
                visible: !!panel.battery?.available || lock.canRun || logout.canRun || poweroff.canRun

                ListRow {
                    id: battery
                    objectName: "battery"
                    visible: !!panel.battery?.available
                    width: implicitWidth
                    icon: visible ? Icons.batteryIcon(panel.battery.percent, panel.battery.entries[0].charging) : ""
                    label: visible ? panel.battery.percent + "%" : ""
                    Accessible.name: I18n.t("quicksettings.battery", {value: label})
                }
                PowerAction {
                    id: lock
                    action: "lock"
                    label: I18n.t("power.lock")
                    icon: Icons.glyph("locked")
                }
                PowerAction {
                    id: logout
                    action: "logout"
                    label: I18n.t("power.logout")
                    icon: Icons.glyph("next")
                }
                PowerAction {
                    id: poweroff
                    action: "poweroff"
                    label: I18n.t("power.poweroff")
                    icon: Icons.glyph("power")
                }
            }

            RowLayout {
                width: parent.width
                visible: !!panel.power?.armedAction
                spacing: Theme.spacing

                ListRow {
                    Layout.fillWidth: true
                    label: panel.power?.armedAction === "poweroff" ? I18n.t("quicksettings.confirm_poweroff")
                        : panel.power?.armedAction === "logout" ? I18n.t("quicksettings.confirm_logout") : ""
                }
                IconButton {
                    radius: 0
                    label: I18n.t("common.cancel")
                    onClicked: panel.power.cancel()
                }
            }

            ListRow {
                readonly property string message: panel.power?.message || panel.brightness?.message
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

    component Toggle: IconButton {
        radius: 0
        Accessible.checkable: true
        Accessible.checked: highlighted
    }

    component PowerAction: IconButton {
        required property string action
        readonly property bool canRun: !!panel.power?.can(action)
        objectName: action
        radius: 0
        visible: canRun
        interactive: visible && !panel.power.busy
        urgent: panel.power?.armedAction === action

        onClicked: {
            const service = panel.power;
            if (action !== "lock" && service.armedAction !== action) {
                service.arm(action);
                panel.confirmationService = service;
            } else {
                service.execute(action);
            }
        }
    }

    component LevelSlider: Slider {
        id: slider

        from: 0
        to: 100
        stepSize: 1
        snapMode: Slider.SnapAlways
        implicitHeight: 24
        leftPadding: Theme.spacing
        rightPadding: Theme.spacing
        opacity: enabled ? 1 : 0.55

        background: Rectangle {
            x: slider.leftPadding
            y: (slider.height - height) / 2
            width: slider.availableWidth
            height: 3
            color: Theme.surface

            Rectangle {
                width: slider.visualPosition * parent.width
                height: parent.height
                color: Theme.barAccent
            }
        }
        handle: Rectangle {
            x: slider.leftPadding + slider.visualPosition * (slider.availableWidth - width)
            y: (slider.height - height) / 2
            implicitWidth: 11
            implicitHeight: 11
            color: Theme.barAccent
            border.width: slider.visualFocus ? 1 : 0
            border.color: Theme.base
        }
    }
}
