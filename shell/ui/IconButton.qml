import QtQuick
import qs.core

Rectangle {
    id: button

    property string label: ""
    property string icon: ""
    property string description: ""
    property color contentColor: Theme.text
    property bool highlighted: false
    property bool urgent: false
    property bool interactive: true
    signal clicked()

    implicitWidth: Math.max(28, captionRow.implicitWidth + 2 * Theme.spacing)
    implicitHeight: 28
    radius: Theme.itemRadius
    color: highlighted ? Theme.accent : (hover.hovered || activeFocus) ? Theme.surface : "transparent"
    activeFocusOnTab: interactive
    Accessible.role: interactive ? Accessible.Button : Accessible.StaticText
    Accessible.name: Theme.plainText(description || label, 128)
    Accessible.onPressAction: if (interactive) clicked()

    Row {
        id: captionRow
        anchors.centerIn: parent
        spacing: button.icon && button.label ? Theme.spacing / 2 : 0

        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: button.icon
            visible: text !== ""
            textFormat: Text.PlainText
            color: caption.color
            font.family: Icons.iconFont
        }
        Text {
            id: caption
            anchors.verticalCenter: parent.verticalCenter
            text: Theme.plainText(button.label, 80)
            textFormat: Text.PlainText
            color: button.highlighted ? Theme.accentText : button.urgent ? Theme.warning : button.contentColor
            font.family: Theme.fontFamily
            font.bold: button.highlighted
        }
    }

    HoverHandler {
        id: hover
        enabled: button.interactive
        cursorShape: Qt.PointingHandCursor
    }

    TapHandler {
        enabled: button.interactive
        onTapped: button.clicked()
    }

    Keys.onSpacePressed: if (interactive) clicked()
    Keys.onReturnPressed: if (interactive) clicked()
}
