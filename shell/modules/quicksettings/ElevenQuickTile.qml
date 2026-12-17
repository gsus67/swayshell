import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui

// One Eleven quick setting; its state comes from the service, never from the button.
Button {
    id: tile

    property string glyph: ""
    property string status: ""
    property bool active: false
    // A busy tile stays enabled so that it keeps the keyboard focus.
    property bool interactive: true
    readonly property color ink: active ? Theme.controlAccentText(tile) : Theme.text
    signal requested()

    focusPolicy: Qt.StrongFocus
    padding: 8
    implicitHeight: Math.max(72, implicitContentHeight + topPadding + bottomPadding)
    opacity: interactive ? 1 : Theme.disabledControlOpacity
    onClicked: if (interactive) requested()
    Keys.onReturnPressed: event => { if (!event.isAutoRepeat) tile.clicked(); }
    Keys.onEnterPressed: event => { if (!event.isAutoRepeat) tile.clicked(); }

    Accessible.role: Accessible.CheckBox
    Accessible.checkable: true
    Accessible.checked: active
    Accessible.onToggleAction: if (interactive) requested()
    Accessible.name: text
    Accessible.description: status

    HoverHandler {
        enabled: tile.interactive
        cursorShape: Qt.PointingHandCursor
    }

    background: Rectangle {
        radius: 6
        color: Theme.controlFill(tile, tile.active)
        border.width: tile.activeFocus ? 2 : 1
        // Accent on accent would be invisible, so an active tile outlines with its ink.
        border.color: tile.activeFocus || tile.hovered
            ? (tile.active ? tile.ink : Theme.accent) : Theme.panelOutline
    }

    contentItem: Column {
        spacing: 2

        IconGlyph {
            anchors.horizontalCenter: parent.horizontalCenter
            text: tile.glyph
            color: tile.ink
            slotSize: 20
            monochrome: true
        }
        Text {
            width: parent.width
            text: tile.text
            textFormat: Text.PlainText
            elide: Text.ElideRight
            horizontalAlignment: Text.AlignHCenter
            color: tile.ink
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
        }
        Text {
            width: parent.width
            text: tile.status
            textFormat: Text.PlainText
            elide: Text.ElideRight
            horizontalAlignment: Text.AlignHCenter
            color: tile.active ? tile.ink : Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
    }
}
