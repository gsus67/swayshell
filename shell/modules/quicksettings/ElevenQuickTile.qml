import QtQuick
import QtQuick.Controls.Basic
import qs.core
import qs.ui

// One Eleven or Crystal quick setting; its state comes from the service, never from the button.
Button {
    id: tile

    property string glyph: ""
    property string status: ""
    property bool active: false
    // A busy tile stays enabled so that it keeps the keyboard focus.
    property bool interactive: true
    // A tile that opens a panel is a button with an arrow, not a switch.
    property bool opens: false
    // Crystal puts the icon in a circle beside the text; the circle carries the state.
    readonly property bool circled: Theme.crystal
    readonly property bool filled: active && !circled
    readonly property color ink: filled ? Theme.controlAccentText(tile) : Theme.text
    signal requested()

    focusPolicy: Qt.StrongFocus
    padding: 8
    // The arrow gets its own room so that the text never runs under it; on both sides when the text
    // is centred. Only the sides: the size of the tile does not change.
    readonly property int arrowSize: 12
    rightPadding: opens ? Math.max(padding, Theme.spacing + arrowSize + 4) : padding
    leftPadding: circled ? padding : rightPadding
    implicitHeight: Math.max(circled ? 48 : 72, implicitContentHeight + topPadding + bottomPadding)
    opacity: interactive ? 1 : Theme.disabledControlOpacity
    onClicked: if (interactive) requested()
    Keys.onReturnPressed: event => { if (!event.isAutoRepeat) tile.clicked(); }
    Keys.onEnterPressed: event => { if (!event.isAutoRepeat) tile.clicked(); }

    Accessible.role: opens ? Accessible.Button : Accessible.CheckBox
    Accessible.checkable: !opens
    Accessible.checked: !opens && active
    Accessible.onPressAction: if (interactive) requested()
    Accessible.onToggleAction: if (interactive && !opens) requested()
    Accessible.name: text
    Accessible.description: status

    HoverHandler {
        enabled: tile.interactive
        cursorShape: Qt.PointingHandCursor
    }

    background: Rectangle {
        objectName: "tileBackground"
        radius: tile.circled ? Theme.controlRadius : 6
        color: Theme.controlFill(tile, tile.filled)
        border.width: tile.activeFocus ? 2 : 1
        // Accent on accent would be invisible, so a filled tile outlines with its ink.
        border.color: tile.activeFocus || tile.hovered
            ? (tile.filled ? tile.ink : Theme.accent) : Theme.panelOutline

        IconGlyph {
            objectName: "tileArrow"
            visible: tile.opens
            anchors.verticalCenter: parent.verticalCenter
            anchors.right: parent.right
            anchors.rightMargin: Theme.spacing
            text: Icons.glyph("next")
            color: Theme.muted
            slotSize: tile.arrowSize
            monochrome: true
        }
    }

    // Icon above the text in Eleven; beside it in Crystal.
    contentItem: Grid {
        id: layout
        columns: tile.circled ? 2 : 1
        rowSpacing: 2
        columnSpacing: 8
        verticalItemAlignment: tile.circled ? Grid.AlignVCenter : Grid.AlignTop

        Rectangle {
            objectName: "tileCircle"
            width: tile.circled ? 32 : layout.width
            height: tile.circled ? 32 : mark.height
            radius: tile.circled ? width / 2 : 0
            color: !tile.circled ? Theme.clear : tile.active ? Theme.controlFill(tile, true)
                : Qt.rgba(Theme.text.r, Theme.text.g, Theme.text.b, 0.12)

            IconGlyph {
                id: mark
                anchors.centerIn: parent
                text: tile.glyph
                color: tile.circled && tile.active ? Theme.controlAccentText(tile) : tile.ink
                slotSize: 20
                monochrome: true
            }
        }
        Column {
            width: tile.circled ? layout.width - 32 - layout.columnSpacing : layout.width
            spacing: 2

            Text {
                width: parent.width
                text: tile.text
                textFormat: Text.PlainText
                elide: Text.ElideRight
                horizontalAlignment: tile.circled ? Text.AlignLeft : Text.AlignHCenter
                color: tile.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }
            Text {
                width: parent.width
                text: tile.status
                textFormat: Text.PlainText
                elide: Text.ElideRight
                horizontalAlignment: tile.circled ? Text.AlignLeft : Text.AlignHCenter
                color: tile.filled ? tile.ink : Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.labelFontSize
            }
        }
    }
}
