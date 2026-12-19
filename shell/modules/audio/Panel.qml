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

    readonly property var audio: services?.audio ?? null
    readonly property var streams: audio?.streams ?? []

    implicitWidth: Theme.audioPanelWidth
    implicitHeight: Math.min(Theme.audioPanelMaxHeight, contents.implicitHeight + 2 * Theme.spacing)

    // The panel is created on each opening: ports are never polled.
    Component.onCompleted: if (audio?.refreshPorts) audio.refreshPorts()

    function focusInside(): bool {
        for (let item = panel.Window.activeFocusItem; item; item = item.parent)
            if (item === panel)
                return true;
        return false;
    }

    // A row that had the focus (device, port or stream) was rebuilt. Once the new rows are placed, the
    // focused one is scrolled into view; when it is gone (`lost`), the first row takes the focus, or
    // the panel itself when the list is empty, so the keyboard never ends up on nothing.
    function settleListFocus(repeater: var, lost: bool, reason: int): void {
        repeater.layOut(contents);
        let focused = null;
        let first = null;
        for (let index = 0; index < repeater.count; index++) {
            const row = repeater.itemAt(index);
            if (!row)
                continue;
            focused = focused ?? repeater.focusedIn(row);
            first = first ?? repeater.controls(row)[0] ?? null;
        }
        // The focus of a destroyed row may fall back to the list that scrolls it.
        if (!focused && lost && (!focusInside() || panel.Window.activeFocusItem === scroll)) {
            focused = first;
            if (focused)
                focused.forceActiveFocus(reason);
            else
                panel.forceActiveFocus();
        }
        if (!focused)
            return;
        const top = focused.mapToItem(scroll.contentItem, 0, 0).y;
        scroll.contentY = Math.max(0, Math.min(top, Math.max(scroll.contentY, top + focused.height - scroll.height)));
    }

    Flickable {
        id: scroll
        anchors.fill: parent
        anchors.margins: Theme.spacing
        clip: true
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds

        ScrollBar.vertical: ThemedScrollBar { id: scrollBar }

        Column {
            id: contents

            width: parent.width - scrollBar.gutterWidth
            spacing: Theme.spacing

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

            DeviceSection {
                objectName: "outputSection"
                width: parent.width
                audio: panel.audio
                input: false
            }

            Divider { width: parent.width }

            DeviceSection {
                objectName: "inputSection"
                width: parent.width
                audio: panel.audio
                input: true
            }

            Divider { width: parent.width }

            Column {
                id: streamsSection
                objectName: "streamsSection"
                width: parent.width
                spacing: Theme.spacing

                ListRow {
                    objectName: "streamsHeader"
                    width: parent.width
                    label: I18n.t("audio.streams")
                    detail: panel.streams.length > 0 ? String(panel.streams.length) : ""
                    caption: true
                }

                Text {
                    objectName: "streamsEmpty"
                    width: parent.width
                    visible: panel.streams.length === 0
                    leftPadding: Theme.spacing
                    rightPadding: Theme.spacing
                    text: I18n.t("audio.no_streams")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.labelFontSize
                }

                RefocusRepeater {
                    id: streamRows
                    model: panel.streams.slice(0, 32)
                    onRebuilt: (lost, reason) => panel.settleListFocus(streamRows, lost, reason)

                    StreamRow {
                        required property var modelData
                        width: streamsSection.width
                        audio: panel.audio
                        node: modelData
                    }
                }
            }
        }
    }

    component Divider: Rectangle {
        height: Theme.borderWidth
        color: Theme.muted
        opacity: Theme.disabledControlOpacity
    }

    component ChoiceRow: ItemDelegate {
        id: choice

        property int indent: 0

        // An ItemDelegate is left out of the Tab order by default, and so of the focus retention too.
        focusPolicy: Qt.StrongFocus
        Keys.onReturnPressed: event => { if (!event.isAutoRepeat) choice.clicked(); }
        Keys.onEnterPressed: event => { if (!event.isAutoRepeat) choice.clicked(); }
        Accessible.role: Accessible.RadioButton
        Accessible.checkable: true
        Accessible.checked: highlighted

        HoverHandler {
            enabled: choice.enabled
            cursorShape: Qt.PointingHandCursor
        }

        contentItem: Text {
            leftPadding: choice.indent + marker.width + choice.spacing
            text: choice.text
            textFormat: Text.PlainText
            elide: Text.ElideRight
            verticalAlignment: Text.AlignVCenter
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            font.bold: choice.highlighted
            color: Theme.text
        }

        Rectangle {
            id: marker
            x: choice.leftPadding + choice.indent
            y: (choice.height - height) / 2
            implicitWidth: Theme.audioMarkerSize
            implicitHeight: Theme.audioMarkerSize
            radius: Theme.controlRadius
            color: choice.highlighted ? Theme.panelInsetAccent : Theme.clear
            border.width: Theme.borderWidth
            border.color: Theme.accent
        }

        background: Rectangle {
            radius: Theme.controlRadius
            color: choice.hovered || choice.visualFocus ? Theme.panelInsetSurface : Theme.clear
        }
    }

    component DeviceSection: Column {
        id: control

        required property var audio
        required property bool input

        readonly property var node: audio ? (input ? audio.source : audio.sink) : null
        readonly property bool ready: !!(node && node.ready && node.audio)
        readonly property var choices: audio ? (input ? (audio.inputs ?? []) : (audio.outputs ?? [])) : []
        readonly property string volumeIcon: Icons.glyph(input
            ? (ready && !node.audio.muted ? "microphone" : "microphone-muted")
            : ready ? Levels.icon(node.audio.volume, node.audio.muted) : "audio-unavailable")
        readonly property var others: audio?.otherPorts ? audio.otherPorts(input) : []

        spacing: Math.round(Theme.spacing / 2)

        function portText(entry: var): string {
            const name = Theme.plainText(Levels.portLabel(entry), 64);
            return entry.available ? name : I18n.t("audio.port_unplugged", {name: name});
        }

        ListRow {
            objectName: control.input ? "inputHeader" : "outputHeader"
            width: parent.width
            label: control.input ? I18n.t("audio.input") : I18n.t("audio.output")
            detail: control.ready ? Levels.percent(control.node.audio.volume) + "%" : ""
            caption: true
        }

        RowLayout {
            width: parent.width
            spacing: Theme.spacing

            IconButton {
                objectName: control.input ? "inputMute" : "outputMute"
                Layout.alignment: Qt.AlignVCenter
                icon: control.volumeIcon
                description: !control.ready ? I18n.t(control.input ? "audio.no_microphone" : "audio.no_device")
                    : I18n.t(control.node.audio.muted ? "audio.unmute" : "audio.mute")
                interactive: control.ready
                opacity: control.ready ? 1 : Theme.disabledControlOpacity
                highlighted: control.ready && control.node.audio.muted
                onClicked: if (control.audio) control.audio.toggleMute(control.node)
            }

            ThemedSlider {
                objectName: control.input ? "inputVolume" : "outputVolume"
                Layout.fillWidth: true
                visible: control.ready
                from: 0
                to: 1
                stepSize: 0.01
                value: control.ready ? Levels.clamp(control.node.audio.volume) : 0
                Accessible.name: control.input ? I18n.t("audio.input_volume") : I18n.t("audio.output_volume")
                onMoved: if (control.audio) control.audio.setVolume(control.node, value)
            }

            Text {
                objectName: control.input ? "inputEmpty" : "outputEmpty"
                Layout.fillWidth: true
                visible: !control.ready
                text: I18n.t(control.input ? "audio.no_microphone" : "audio.no_device")
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }

        RefocusRepeater {
            id: deviceRows
            model: control.choices.slice(0, 32)
            onRebuilt: (lost, reason) => panel.settleListFocus(deviceRows, lost, reason)

            Column {
                id: deviceGroup
                required property var modelData
                readonly property var devicePorts: control.audio?.portsFor
                    ? control.audio.portsFor(modelData, control.input) : []
                width: control.width
                spacing: control.spacing

                ChoiceRow {
                    objectName: control.input ? "inputDevice" : "outputDevice"
                    width: parent.width
                    text: Theme.plainText(control.audio?.nodeLabel
                        ? control.audio.nodeLabel(deviceGroup.modelData)
                        : Levels.deviceLabel(deviceGroup.modelData), 64)
                    highlighted: deviceGroup.modelData === control.node
                    onClicked: if (control.audio) control.audio.select(deviceGroup.modelData, control.input)
                }

                RefocusRepeater {
                    id: portRows
                    model: deviceGroup.devicePorts
                    onRebuilt: (lost, reason) => panel.settleListFocus(portRows, lost, reason)

                    ChoiceRow {
                        required property var modelData
                        objectName: control.input ? "inputPort" : "outputPort"
                        width: deviceGroup.width
                        indent: 2 * Theme.spacing
                        text: control.portText(modelData)
                        highlighted: modelData.active
                        onClicked: control.audio.selectPort(modelData, control.input)
                    }
                }
            }
        }

        ListRow {
            objectName: control.input ? "inputOthers" : "outputOthers"
            width: parent.width
            visible: control.others.length > 0
            label: I18n.t(control.input ? "audio.other_inputs" : "audio.other_outputs")
            caption: true
        }

        RefocusRepeater {
            id: otherRows
            model: control.others.slice(0, 32)
            onRebuilt: (lost, reason) => panel.settleListFocus(otherRows, lost, reason)

            ChoiceRow {
                required property var modelData
                objectName: control.input ? "inputOther" : "outputOther"
                width: control.width
                text: control.portText(modelData)
                onClicked: control.audio.selectPort(modelData, control.input)
            }
        }
    }

    component StreamRow: Rectangle {
        id: stream

        required property var audio
        required property var node

        readonly property bool ready: !!(node && node.ready && node.audio)
        readonly property real maxVolume: audio?.streamMaxVolume ?? 1.5
        readonly property string label: Theme.plainText(audio?.streamLabel
            ? audio.streamLabel(node) : Levels.streamLabel(node), 48) || I18n.t("audio.unknown_stream")
        readonly property url iconPath: audio?.streamIcon ? audio.streamIcon(node) : ""
        readonly property int volumePercent: ready ? Levels.percent(node.audio.volume, maxVolume) : 0
        readonly property string volumeIcon: Icons.glyph(ready
            ? Levels.icon(node.audio.volume, node.audio.muted) : "audio-unavailable")

        objectName: "streamRow"
        implicitHeight: streamBody.implicitHeight + 2 * Theme.spacing
        radius: Theme.controlRadius
        color: Theme.panelInsetSurface
        border.width: Theme.rowStyle === "card" ? Theme.borderWidth : 0
        border.color: Theme.muted

        Column {
            id: streamBody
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
                        id: appIcon
                        objectName: "streamIcon"
                        anchors.fill: parent
                        source: stream.iconPath
                        sourceSize.width: width
                        sourceSize.height: height
                        fillMode: Image.PreserveAspectFit
                        visible: status === Image.Ready
                    }

                    IconGlyph {
                        objectName: "streamFallbackIcon"
                        anchors.centerIn: parent
                        text: Icons.glyph("application")
                        visible: appIcon.status !== Image.Ready
                        color: Theme.muted
                    }
                }

                Text {
                    objectName: "streamName"
                    Layout.fillWidth: true
                    text: stream.label
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                }

                Text {
                    objectName: "streamPercent"
                    visible: stream.ready
                    text: stream.volumePercent + "%"
                    textFormat: Text.PlainText
                    color: stream.volumePercent > 100 ? Theme.warning : Theme.muted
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
                    icon: stream.volumeIcon
                    description: !stream.ready ? I18n.t("audio.no_device")
                        : I18n.t(stream.node.audio.muted ? "audio.unmute" : "audio.mute")
                    interactive: stream.ready
                    opacity: stream.ready ? 1 : Theme.disabledControlOpacity
                    highlighted: stream.ready && stream.node.audio.muted
                    onClicked: if (stream.audio) stream.audio.toggleMute(stream.node)
                }

                ThemedSlider {
                    objectName: "streamVolume"
                    Layout.fillWidth: true
                    enabled: stream.ready
                    from: 0
                    to: stream.maxVolume
                    stepSize: 0.01
                    value: stream.ready ? Levels.clamp(stream.node.audio.volume, stream.maxVolume) : 0
                    Accessible.name: I18n.t("audio.stream_volume", {name: stream.label})
                    onMoved: if (stream.audio) stream.audio.setVolume(stream.node, value)
                }
            }
        }
    }
}
