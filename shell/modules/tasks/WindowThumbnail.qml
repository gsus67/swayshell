pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

// One window of the hover notice: a card with its icon and title over its part of a capture of its
// output, or else over its icon. A click picks the window.
Rectangle {
    id: thumbnail
    objectName: "thumbnail"
    // {output, x, y, width, height} from TaskbarModel.previews(), or null when it cannot be captured.
    property var crop: null
    property string iconSource: ""
    property string title: ""
    // The notice is on screen.
    property bool showing: false
    // Limits of the picture, whose width follows the proportion of the window.
    property int pictureHeight: 120
    property int minimumWidth: 128
    property int maximumWidth: 240
    property int padding: 6
    signal picked()

    // A window with no known size takes a usual proportion.
    readonly property real ratio: crop && crop.width > 0 && crop.height > 0 ? crop.width / crop.height : 1.6
    readonly property int imageWidth: Math.min(maximumWidth, Math.round(pictureHeight * ratio))
    readonly property int imageHeight: Math.round(imageWidth / ratio)
    readonly property int iconSize: Theme.scaled(16)

    implicitWidth: Math.max(minimumWidth, imageWidth) + 2 * padding
    implicitHeight: header.height + picture.height + 3 * padding
    radius: Theme.controlRadius
    color: hover.hovered ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.16) : Theme.clear
    border.width: hover.hovered ? Math.max(2, Theme.borderWidth) : 0
    border.color: Theme.accent
    Accessible.role: Accessible.Button
    Accessible.name: title || I18n.t("taskbar.activate")
    Accessible.onPressAction: thumbnail.picked()

    HoverHandler {
        id: hover
        cursorShape: Qt.PointingHandCursor
    }
    TapHandler {
        gesturePolicy: TapHandler.ReleaseWithinBounds
        onTapped: thumbnail.picked()
    }

    // The icon of the application, or a generic one.
    component AppIcon: Item {
        id: icon
        // An inline component does not see the ids around it.
        property string source: ""
        property int size: 16
        width: size
        height: size
        IconImage {
            id: image
            anchors.fill: parent
            source: icon.source
            sourceSize: Qt.size(2 * icon.size, 2 * icon.size)
            visible: status === Image.Ready
        }
        IconGlyph {
            anchors.centerIn: parent
            slotSize: icon.size
            inkSize: Math.round(icon.size * 0.85)
            text: Icons.glyph("application")
            color: Theme.text
            visible: !image.visible
        }
    }

    Item {
        id: header
        x: thumbnail.padding
        y: thumbnail.padding
        width: thumbnail.width - 2 * thumbnail.padding
        height: Math.max(thumbnail.iconSize, label.implicitHeight)
        AppIcon {
            id: mark
            anchors.verticalCenter: parent.verticalCenter
            source: thumbnail.iconSource
            size: thumbnail.iconSize
        }
        Text {
            id: label
            objectName: "thumbnailTitle"
            anchors.left: mark.right
            anchors.leftMargin: thumbnail.padding
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            text: thumbnail.title
            textFormat: Text.PlainText
            maximumLineCount: 1
            elide: Text.ElideRight
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
        }
    }

    Item {
        id: picture
        x: thumbnail.padding
        y: header.y + header.height + thumbnail.padding
        width: header.width
        height: thumbnail.pictureHeight

        // Stands in for the picture until there is one.
        Rectangle {
            anchors.centerIn: parent
            width: thumbnail.imageWidth
            height: thumbnail.imageHeight
            radius: Theme.controlRadius
            color: Qt.rgba(Theme.text.r, Theme.text.g, Theme.text.b, 0.06)
            visible: !preview.captured

            Column {
                anchors.centerIn: parent
                width: parent.width - 2 * thumbnail.padding
                spacing: thumbnail.padding
                AppIcon {
                    anchors.horizontalCenter: parent.horizontalCenter
                    source: thumbnail.iconSource
                    size: Math.min(Theme.scaled(48), Math.round(thumbnail.imageHeight * 0.45), thumbnail.imageWidth)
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
                    font.pixelSize: Theme.labelFontSize
                }
            }
        }
        // Around the capture, never over it.
        Rectangle {
            anchors.fill: preview
            anchors.margins: -Theme.borderWidth
            color: Theme.clear
            border.width: Theme.borderWidth
            border.color: Theme.panelOutline
            visible: preview.captured
        }
        OutputCapture {
            id: preview
            anchors.centerIn: parent
            width: thumbnail.imageWidth
            height: thumbnail.imageHeight
            crop: thumbnail.crop
            showing: thumbnail.showing
        }
    }
}
