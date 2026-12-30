pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

// One window of the hover notice: its part of a capture of its output, or else its icon.
Column {
    id: thumbnail
    // {output, x, y, width, height} from TaskbarModel.previews(), or null when it cannot be captured.
    property var crop: null
    property string iconSource: ""
    // Empty for a single window: the notice already shows its title.
    property string title: ""
    // The notice is on screen.
    property bool showing: false
    spacing: 2

    Rectangle {
        width: thumbnail.width
        height: Math.round(width * 9 / 16)
        radius: Theme.controlRadius
        color: Theme.clear
        border.width: Theme.borderWidth
        border.color: Theme.muted
        clip: true

        OutputCapture {
            id: preview
            anchors.fill: parent
            crop: thumbnail.crop
            showing: thumbnail.showing
        }
        Column {
            anchors.centerIn: parent
            width: parent.width - 4
            spacing: 2
            visible: !preview.captured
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
                visible: preview.screen === null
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
