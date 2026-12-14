import QtQuick
import qs.core

Rectangle {
    id: button

    property string label: ""
    property bool elideLabel: false
    property string icon: ""
    property url iconSource: ""
    property string iconTone: ""
    property string description: ""
    property int labelFontSize: compact ? Theme.barFontSize : Theme.bodyFontSize
    property color contentColor: compact ? Theme.barForeground : Theme.text
    property bool highlighted: false
    property bool urgent: false
    property bool interactive: true
    // Bar-sized control (height derived from bar.height); panels keep the roomy 28 px size.
    property bool compact: false
    property bool workspaceIndicator: false
    property bool workspaceOccupied: false
    readonly property bool hovered: hover.hovered
    readonly property bool flatControl: compact && Theme.swayLook
    readonly property bool showWorkspaceMarker: workspaceIndicator && highlighted && flatControl && !urgent
    readonly property bool hasImage: leadingImage.status === Image.Ready
    readonly property bool hasIcon: icon !== "" || hasImage
    readonly property real iconWidth: hasImage ? leadingImage.width : glyph.implicitWidth
    readonly property real captionWidth: iconWidth + caption.implicitWidth
        + (iconWidth > 0 && caption.implicitWidth > 0 ? captionRow.spacing : 0)
    signal clicked()

    implicitWidth: compact ? Theme.barControlWidth(captionWidth, hasIcon, label !== "", workspaceIndicator)
                           : Math.max(Theme.rowHeight, captionWidth + 2 * Theme.spacing)
    implicitHeight: compact ? Theme.controlHeight : Theme.rowHeight
    radius: Theme.controlRadius
    // The active workspace accent remains visible on a fully transparent bar.
    color: highlighted && !flatControl
        ? (workspaceIndicator && compact ? Theme.barAccent
            : compact ? Theme.barAccentFill : Theme.controlFill(button, true))
        : hovered || activeFocus ? (compact ? Theme.barHover : Theme.controlFill(button)) : Theme.clear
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
        spacing: button.hasIcon && button.label ? (button.compact ? Theme.barPadding / 2 : Theme.spacing / 2) : 0

        IconGlyph {
            id: glyph
            objectName: "glyph"

            anchors.verticalCenter: parent.verticalCenter
            slotSize: button.compact ? Theme.barIconCanvas : 20
            inkSize: button.compact ? Theme.barIconInk : 16
            text: button.icon
            visible: text !== "" && !button.hasImage
            color: caption.color
            monochrome: !button.compact
        }
        IconImage {
            id: leadingImage

            anchors.verticalCenter: parent.verticalCenter
            width: button.compact ? Theme.barIconInk : Math.min(16, button.labelFontSize + 3)
            height: width
            sourceSize.width: Math.ceil(width)
            sourceSize.height: Math.ceil(height)
            source: button.iconSource
            tone: button.iconTone
            ink: caption.color
            fillMode: Image.PreserveAspectFit
            visible: status === Image.Ready
        }
        Text {
            id: caption
            objectName: "caption"
            anchors.verticalCenter: parent.verticalCenter
            text: Theme.plainText(button.label, 80)
            textFormat: Text.PlainText
            width: button.elideLabel
                ? Math.min(implicitWidth, Math.max(0, button.width - button.iconWidth - captionRow.spacing))
                : implicitWidth
            elide: button.elideLabel ? Text.ElideRight : Text.ElideNone
            color: button.highlighted && !button.flatControl
                ? (button.compact ? Theme.accentText : Theme.controlAccentText(button))
                : button.urgent ? Theme.warning : button.contentColor
            opacity: button.showWorkspaceMarker ? 0
                : button.workspaceIndicator && !button.workspaceOccupied && !button.urgent ? Theme.workspaceInactiveOpacity : 1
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
