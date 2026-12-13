import QtQuick
import qs.core

Rectangle {
    id: button

    property string label: ""
    property string icon: ""
    property string description: ""
    property int labelFontSize: compact ? Theme.barFontSize : Theme.bodyFontSize
    property color contentColor: compact ? Theme.barForeground : Theme.text
    property bool highlighted: false
    property bool urgent: false
    property bool interactive: true
    // Bar-sized control (height derived from bar.height); panels keep the roomy 28 px size.
    property bool compact: false
    property bool workspaceIndicator: false
    readonly property bool flatControl: compact && Theme.swayLook
    readonly property bool showWorkspaceMarker: workspaceIndicator && highlighted && flatControl && !urgent
    readonly property real captionWidth: glyph.implicitWidth + caption.implicitWidth
        + (glyph.implicitWidth > 0 && caption.implicitWidth > 0 ? captionRow.spacing : 0)
    signal clicked()

    implicitWidth: compact ? Theme.barControlWidth(captionWidth, icon !== "", label !== "", workspaceIndicator)
                           : Math.max(Theme.rowHeight, captionWidth + 2 * Theme.spacing)
    implicitHeight: compact ? Theme.controlHeight : Theme.rowHeight
    radius: Theme.controlRadius
    color: highlighted && !flatControl ? (compact ? Theme.accent : Theme.accentGlass)
        : hover.hovered || activeFocus ? (compact ? Theme.barHover : Theme.surfaceGlass) : Theme.clear
    border.width: !compact && activeFocus ? Theme.borderWidth : 0
    border.color: Theme.accent
    activeFocusOnTab: interactive
    Accessible.role: interactive ? Accessible.Button : Accessible.StaticText
    Accessible.name: Theme.plainText(description || label, 128)
    Accessible.onPressAction: if (interactive) clicked()

    Rectangle {
        anchors.centerIn: parent
        width: Theme.workspaceMarkerSize
        height: width
        color: Theme.barAccent
        visible: button.showWorkspaceMarker
    }

    Row {
        id: captionRow
        anchors.centerIn: parent
        spacing: button.icon && button.label ? (button.compact ? Theme.barPadding / 2 : Theme.spacing / 2) : 0

        IconGlyph {
            id: glyph

            anchors.verticalCenter: parent.verticalCenter
            slotSize: button.compact ? Theme.barIconCanvas : 20
            inkSize: button.compact ? Theme.barIconInk : 16
            text: button.icon
            visible: text !== ""
            color: caption.color
        }
        Text {
            id: caption
            anchors.verticalCenter: parent.verticalCenter
            text: Theme.plainText(button.label, 80)
            textFormat: Text.PlainText
            color: button.highlighted && !button.flatControl ? Theme.accentText
                : button.urgent ? Theme.warning : button.contentColor
            opacity: button.showWorkspaceMarker ? 0
                : button.workspaceIndicator && !button.urgent ? Theme.workspaceInactiveOpacity : 1
            font.family: button.compact ? Theme.barFontFamily : Theme.fontFamily
            font.pixelSize: button.labelFontSize
            font.bold: button.highlighted && !button.flatControl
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
