import QtQuick
import QtQuick.Controls as Controls
import qs.core

Controls.ToolTip {
    id: tooltip
    property string description: ""
    readonly property int maximumTextWidth: 320
    // For a subclass whose content can be wider than the description.
    readonly property alias naturalTextWidth: probe.implicitWidth
    delay: 500
    leftPadding: Theme.spacing
    rightPadding: Theme.spacing
    topPadding: Math.max(2, Math.round(Theme.spacing / 2))
    bottomPadding: topPadding
    contentWidth: Math.min(probe.implicitWidth, maximumTextWidth)
    background: Rectangle {
        color: Theme.panelBackground
        radius: Theme.controlRadius
        border.width: Theme.borderWidth
        border.color: Theme.muted
    }
    Text {
        id: probe
        visible: false
        text: tooltip.description
        textFormat: Text.PlainText
        wrapMode: Text.NoWrap
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }
    contentItem: Text {
        text: tooltip.description
        textFormat: Text.PlainText
        wrapMode: Text.WrapAtWordBoundaryOrAnywhere
        color: Theme.text
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }
}
