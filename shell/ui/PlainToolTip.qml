import QtQuick
import QtQuick.Controls as Controls
import qs.core

Controls.ToolTip {
    id: tooltip
    property string description: ""
    delay: 500
    contentItem: Text {
        text: tooltip.description
        textFormat: Text.PlainText
        color: Theme.text
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
    }
}
