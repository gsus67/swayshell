pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import qs.core
import qs.ui
import "../../core/AudioLevels.js" as Levels

Item {
    id: panel
    required property var settings
    required property var screen
    required property var services
    implicitWidth: 340
    implicitHeight: Math.min(520, contents.implicitHeight + 2 * Theme.spacing)

    Flickable {
        anchors.fill: parent
        anchors.margins: Theme.spacing
        clip: true
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds

        Column {
            id: contents
            width: parent.width
            spacing: 2 * Theme.spacing
            AudioControl { width: parent.width; audio: panel.services.audio; input: false }
            AudioControl { width: parent.width; audio: panel.services.audio; input: true }
        }
    }

    component AudioControl: Column {
        id: control
        required property var audio
        required property bool input
        readonly property var node: audio ? (input ? audio.source : audio.sink) : null
        readonly property bool ready: !!(node && node.ready && node.audio)
        readonly property var choices: audio ? (input ? audio.inputs : audio.outputs) : []
        spacing: Theme.spacing

        ListRow {
            width: parent.width
            label: control.input ? I18n.t("audio.input") : I18n.t("audio.output")
            detail: control.ready ? Levels.percent(control.node.audio.volume) + "%" : control.input ? I18n.t("audio.no_microphone") : I18n.t("audio.no_device")
        }

        Slider {
            width: parent.width
            from: 0
            to: 1
            stepSize: 0.01
            enabled: control.ready
            value: control.ready ? Math.max(0, Math.min(1, control.node.audio.volume)) : 0
            Accessible.name: control.input ? I18n.t("audio.input_volume") : I18n.t("audio.output_volume")
            onMoved: control.audio.setVolume(control.node, value)
        }

        IconButton {
            width: parent.width
            icon: Icons.glyph(control.input
                ? (control.ready && !control.node.audio.muted ? "microphone" : "microphone-muted")
                : control.ready ? Levels.icon(control.node.audio.volume, control.node.audio.muted) : "audio-unavailable")
            label: control.ready && control.node.audio.muted ? I18n.t("audio.unmute") : I18n.t("audio.mute")
            interactive: control.ready
            highlighted: control.ready && control.node.audio.muted
            onClicked: control.audio.toggleMute(control.node)
        }

        Repeater {
            model: control.choices.slice(0, 32)
            IconButton {
                required property var modelData
                width: control.width
                label: Theme.plainText(modelData.description || modelData.name, 48)
                highlighted: modelData === control.node
                onClicked: control.audio.select(modelData, control.input)
            }
        }
    }
}
