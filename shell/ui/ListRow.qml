import QtQuick
import qs.core

Item {
    id: row

    property string label: ""
    property string detail: ""
    implicitWidth: title.implicitWidth + subtitle.implicitWidth + 3 * Theme.spacing
    implicitHeight: Math.max(title.implicitHeight, subtitle.implicitHeight) + Theme.spacing

    Text {
        id: title

        anchors.left: parent.left
        anchors.leftMargin: Theme.spacing
        anchors.right: subtitle.left
        anchors.rightMargin: Theme.spacing
        anchors.verticalCenter: parent.verticalCenter
        text: Theme.plainText(row.label, 80)
        textFormat: Text.PlainText
        elide: Text.ElideRight
        color: Theme.text
        font.family: Theme.fontFamily
    }

    Text {
        id: subtitle

        anchors.right: parent.right
        anchors.rightMargin: Theme.spacing
        anchors.verticalCenter: parent.verticalCenter
        text: Theme.plainText(row.detail, 80)
        textFormat: Text.PlainText
        color: Theme.muted
        font.family: Theme.fontFamily
    }
}
