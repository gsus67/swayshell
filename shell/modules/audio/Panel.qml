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
    implicitWidth: Theme.audioPanelWidth
    implicitHeight: Math.min(520, contents.implicitHeight + 2 * Theme.spacing)

    Flickable {
        anchors.fill: parent
        anchors.margins: Theme.spacing
        clip: true
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds

        ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

        Column {
            id: contents
            width: parent.width - scrollBar.gutterWidth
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
        readonly property string volumeIcon: Icons.glyph(input
            ? (ready && !node.audio.muted ? "microphone" : "microphone-muted")
            : ready ? Levels.icon(node.audio.volume, node.audio.muted) : "audio-unavailable")
        visible: !input || ready || choices.length > 0
        spacing: Theme.spacing

        ListRow {
            width: parent.width
            visible: control.ready || control.choices.length > 0
            label: control.input ? I18n.t("audio.input") : I18n.t("audio.output")
            detail: control.ready ? Levels.percent(control.node.audio.volume) + "%" : ""
        }

        RowLayout {
            width: parent.width
            spacing: Theme.spacing

            IconButton {
                Layout.alignment: Qt.AlignVCenter
                icon: control.volumeIcon
                description: !control.ready ? I18n.t(control.input ? "audio.no_microphone" : "audio.no_device")
                    : I18n.t(control.node.audio.muted ? "audio.unmute" : "audio.mute")
                interactive: control.ready
                highlighted: control.ready && control.node.audio.muted
                onClicked: control.audio.toggleMute(control.node)
            }

            ThemedSlider {
                Layout.fillWidth: true
                visible: control.ready
                stepSize: 0.01
                value: control.ready ? Math.max(0, Math.min(1, control.node.audio.volume)) : 0
                Accessible.name: control.input ? I18n.t("audio.input_volume") : I18n.t("audio.output_volume")
                onMoved: control.audio.setVolume(control.node, value)
            }
        }

        Repeater {
            model: control.choices.slice(0, 32)
            IconButton {
                required property var modelData
                width: control.width
                icon: modelData === control.node ? Icons.glyph("apply") : ""
                label: Theme.plainText(modelData.description || modelData.name, 48)
                highlighted: modelData === control.node
                onClicked: control.audio.select(modelData, control.input)
            }
        }
    }
}
