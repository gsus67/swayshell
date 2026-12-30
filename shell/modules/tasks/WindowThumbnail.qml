pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland
import Quickshell.Widgets
import qs.core
import qs.ui

// One window of the hover notice: its part of a capture of its output, or else its icon.
// The capture stays in memory and lasts as long as the notice: nothing is written to disk.
Column {
    id: thumbnail
    // {output, x, y, width, height} from TaskbarModel.previews(), or null when it cannot be captured.
    property var crop: null
    property string iconSource: ""
    // Empty for a single window: the notice already shows its title.
    property string title: ""
    // The notice is on screen.
    property bool showing: false
    readonly property var screen: crop
        ? Array.from(Quickshell.screens).find(candidate => candidate.name === crop.output) ?? null : null
    readonly property bool captured: capture.item?.hasContent === true
    // A frame cut for other geometry shows the wrong part, and a new one would include the notice
    // itself: the icon stays until the notice opens again.
    readonly property string cropKey: crop ? [crop.output, crop.x, crop.y, crop.width, crop.height].join() : ""
    property bool stale: false
    onCropKeyChanged: if (capture.item) stale = true
    onShowingChanged: if (!showing) stale = false
    spacing: 2

    Rectangle {
        width: thumbnail.width
        height: Math.round(width * 9 / 16)
        radius: Theme.controlRadius
        color: Theme.clear
        border.width: Theme.borderWidth
        border.color: Theme.muted
        clip: true

        // The crop, as large as fits; the capture covers the whole output and the rest is clipped.
        Item {
            id: frame
            readonly property real factor: thumbnail.crop
                ? Math.min(parent.width / thumbnail.crop.width, parent.height / thumbnail.crop.height) : 0
            anchors.centerIn: parent
            width: thumbnail.crop ? thumbnail.crop.width * factor : 0
            height: thumbnail.crop ? thumbnail.crop.height * factor : 0
            clip: true
            Loader {
                id: capture
                objectName: "thumbnailCapture"
                active: thumbnail.showing && thumbnail.screen !== null && !thumbnail.stale
                sourceComponent: ScreencopyView {
                    captureSource: thumbnail.screen
                    // One frame for each time the notice opens.
                    live: false
                    x: -thumbnail.crop.x * frame.factor
                    y: -thumbnail.crop.y * frame.factor
                    width: thumbnail.screen.width * frame.factor
                    height: thumbnail.screen.height * frame.factor
                }
            }
        }
        Column {
            anchors.centerIn: parent
            width: parent.width - 4
            spacing: 2
            visible: !thumbnail.captured
            Item {
                anchors.horizontalCenter: parent.horizontalCenter
                width: 24
                height: 24
                IconImage {
                    id: image
                    anchors.fill: parent
                    source: thumbnail.iconSource
                    visible: status === Image.Ready
                }
                IconGlyph {
                    anchors.centerIn: parent
                    slotSize: 24
                    inkSize: 20
                    text: Icons.glyph("application")
                    color: Theme.text
                    visible: !image.visible
                }
            }
            Text {
                objectName: "thumbnailMissing"
                width: parent.width
                // Only for a window that cannot be captured, not while its frame arrives.
                visible: thumbnail.screen === null
                text: I18n.t("taskbar.no_preview")
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap
                maximumLineCount: 2
                elide: Text.ElideRight
                horizontalAlignment: Text.AlignHCenter
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Math.round(Theme.bodyFontSize * 0.8)
            }
        }
    }
    Text {
        objectName: "thumbnailTitle"
        width: thumbnail.width
        visible: text !== ""
        text: thumbnail.title
        textFormat: Text.PlainText
        maximumLineCount: 1
        elide: Text.ElideRight
        color: Theme.text
        font.family: Theme.fontFamily
        font.pixelSize: Math.round(Theme.bodyFontSize * 0.8)
    }
}
