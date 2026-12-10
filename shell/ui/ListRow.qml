import QtQuick
import qs.core

Item {
    id: row

    property string label: ""
    property string detail: ""
    property string detailIcon: ""
    implicitWidth: title.implicitWidth + subtitle.implicitWidth + detailGlyph.implicitWidth + 3 * Theme.spacing
    implicitHeight: Math.max(title.implicitHeight, subtitle.implicitHeight, detailGlyph.implicitHeight) + Theme.spacing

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

        anchors.right: detailGlyph.left
        anchors.rightMargin: row.detailIcon ? Theme.spacing / 2 : 0
        anchors.verticalCenter: parent.verticalCenter
        text: Theme.plainText(row.detail, 80)
        textFormat: Text.PlainText
        color: Theme.muted
        font.family: Theme.fontFamily
    }
    Text {
        id: detailGlyph
        anchors.right: parent.right
        anchors.rightMargin: Theme.spacing
        anchors.verticalCenter: parent.verticalCenter
        text: row.detailIcon
        textFormat: Text.PlainText
        color: Theme.muted
        font.family: Icons.iconFont
    }
}
