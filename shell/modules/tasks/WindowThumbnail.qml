pragma ComponentBehavior: Bound
import QtQuick
import qs.core
import qs.ui

// One window of the hover notice: a card with a header (icon, title and a button that closes the
// window) over its part of a capture of its output, or else over the last picture taken of it, or
// else over its icon. A click elsewhere on the card picks the window, and so do Space and Enter while
// the card has the keyboard.
Rectangle {
    id: thumbnail
    objectName: "thumbnail"
    // {output, x, y, width, height} from TaskbarModel.previews(), or null when it cannot be captured.
    property var crop: null
    // {source, width, height}: the last picture taken while it was on screen, or null.
    property var frame: null
    property string iconSource: ""
    property string title: ""
    // The notice is on screen.
    property bool showing: false
    // Windows are being closed from the notice: the picture already taken stays.
    property bool keeping: false
    // Limits of the picture, whose width follows the proportion of the window.
    property int pictureHeight: 120
    property int minimumWidth: 272
    property int maximumWidth: 272
    property int padding: 6
    signal picked()
    signal closeRequested()
    // The card, or its close button, has the keyboard.
    readonly property bool hasKeyboard: activeFocus || closer.activeFocus

    // A window with no known size takes a usual proportion.
    readonly property var shape: preview.cut ?? frame
    readonly property real ratio: shape && shape.width > 0 && shape.height > 0
        ? shape.width / shape.height : 1.6
    readonly property int imageWidth: Math.min(maximumWidth, Math.round(pictureHeight * ratio))
    readonly property int imageHeight: Math.round(imageWidth / ratio)
    readonly property int iconSize: Theme.scaled(16)
    // The picture shown is of an earlier moment and no current one is coming.
    readonly property bool old: remembered.visible && !preview.pending

    implicitWidth: Math.max(minimumWidth, imageWidth) + 2 * padding
    implicitHeight: header.height + picture.height + 3 * padding
    radius: Theme.controlRadius
    // In a popup with the keyboard the accent marks only the card Enter would open.
    property bool keyboard: false
    readonly property bool lit: activeFocus || (hover.hovered && !keyboard)
    color: lit ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.16)
        : Qt.rgba(Theme.text.r, Theme.text.g, Theme.text.b, hover.hovered ? 0.1 : 0.04)
    border.width: lit ? Math.max(2, Theme.borderWidth) : Math.max(1, Theme.borderWidth)
    border.color: lit ? Theme.accent : hover.hovered ? Theme.muted : Theme.panelOutline
    Accessible.role: Accessible.Button
    Accessible.name: title || I18n.t("taskbar.activate")
    Accessible.description: old ? I18n.t("taskbar.last_picture") : ""
    Accessible.onPressAction: thumbnail.picked()
    Keys.onPressed: event => {
        if (event.key !== Qt.Key_Space && event.key !== Qt.Key_Return && event.key !== Qt.Key_Enter)
            return;
        event.accepted = true;
        if (!event.isAutoRepeat) thumbnail.picked();
    }

    HoverHandler {
        id: hover
        cursorShape: Qt.PointingHandCursor
    }
    // With the default gesture policy it takes no exclusive grab, so the close button keeps its tap.
    TapHandler {
        // A tap that starts or ends on the close button is only for that button.
        onTapped: eventPoint => {
            const onCloser = point => closer.contains(closer.mapFromItem(thumbnail, point));
            if (!onCloser(eventPoint.pressPosition) && !onCloser(eventPoint.position))
                thumbnail.picked();
        }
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
        // Room for two lines whatever the title, so the pictures of a row stay level.
        height: Math.max(thumbnail.iconSize, closer.height, label.implicitHeight,
            2 * Math.ceil(metrics.lineSpacing))
        FontMetrics {
            id: metrics
            font: label.font
        }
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
            anchors.right: closer.left
            anchors.rightMargin: thumbnail.padding
            anchors.verticalCenter: parent.verticalCenter
            text: thumbnail.title
            textFormat: Text.PlainText
            wrapMode: Text.WrapAtWordBoundaryOrAnywhere
            maximumLineCount: 2
            elide: Text.ElideRight
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
        }
        IconButton {
            id: closer
            objectName: "thumbnailClose"
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            width: Theme.rowHeight
            height: Theme.rowHeight
            label: "✕"
            description: thumbnail.title
                ? I18n.t("taskbar.close_named", {title: thumbnail.title}) : I18n.t("taskbar.close")
            // The end of a long title is what tells two windows apart.
            accessibleNameLimit: 600
            onClicked: thumbnail.closeRequested()
        }
    }

    // As wide as the card and as tall in every card, so a row stays level: the backing fills what a
    // narrow or a very wide window leaves.
    Item {
        id: picture
        x: thumbnail.padding
        y: header.y + header.height + thumbnail.padding
        width: header.width
        height: thumbnail.pictureHeight

        Rectangle {
            anchors.fill: parent
            radius: Theme.controlRadius
            color: Qt.rgba(Theme.text.r, Theme.text.g, Theme.text.b, 0.06)
        }
        // Stands in for a window never seen: its title is in the header.
        AppIcon {
            objectName: "thumbnailFallback"
            anchors.centerIn: parent
            source: thumbnail.iconSource
            size: Math.min(Theme.scaled(48), Math.round(picture.height * 0.45), picture.width)
            visible: !preview.captured && !remembered.visible
        }
        // Around the picture, never over it.
        Rectangle {
            anchors.fill: preview
            anchors.margins: -Theme.borderWidth
            color: Theme.clear
            border.width: Theme.borderWidth
            border.color: Theme.panelOutline
            visible: preview.captured || remembered.visible
        }
        // The last picture, for a window off screen. The source lives in the image cache only.
        Image {
            id: remembered
            objectName: "thumbnailRemembered"
            anchors.fill: preview
            source: thumbnail.frame?.source ?? ""
            fillMode: Image.PreserveAspectFit
            visible: !preview.captured && status === Image.Ready
        }
        OutputCapture {
            id: preview
            anchors.centerIn: parent
            width: thumbnail.imageWidth
            height: thumbnail.imageHeight
            crop: thumbnail.crop
            showing: thumbnail.showing
            keeping: thumbnail.keeping
        }
        // A small clock in the corner: nothing else tells an earlier picture from a current one.
        Rectangle {
            objectName: "thumbnailOld"
            anchors.right: preview.right
            anchors.bottom: preview.bottom
            anchors.margins: Theme.borderWidth
            width: thumbnail.iconSize
            height: width
            radius: width / 2
            color: Theme.base
            visible: thumbnail.old
            IconGlyph {
                anchors.centerIn: parent
                slotSize: thumbnail.iconSize
                inkSize: Math.round(thumbnail.iconSize * 0.75)
                text: Icons.glyph("timezone")
                color: Theme.text
            }
        }
    }
}
