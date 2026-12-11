import QtQuick
import qs.core

Item {
    id: row

    property string label: ""
    property string detail: ""
    property string icon: ""
    property string detailIcon: ""
    property string contextLabel: ""
    property bool menuStyle: false
    property bool caption: !menuStyle && (detail !== "" || detailIcon !== "")
    property color labelColor: caption ? Theme.muted : Theme.text
    implicitWidth: title.implicitWidth + subtitle.implicitWidth + leadingGlyph.implicitWidth + detailGlyph.implicitWidth + 3 * Theme.spacing
    implicitHeight: Math.max(title.implicitHeight, subtitle.implicitHeight, leadingGlyph.implicitHeight, detailGlyph.implicitHeight) + Theme.spacing

    IconGlyph {
        id: leadingGlyph
        anchors.left: parent.left
        anchors.leftMargin: row.menuStyle ? Theme.menuRowInset : Theme.spacing
        anchors.verticalCenter: parent.verticalCenter
        text: row.icon
        color: row.menuStyle ? row.labelColor : Theme.muted
    }

    Text {
        id: title

        anchors.left: leadingGlyph.right
        anchors.leftMargin: row.menuStyle ? Theme.spacing : row.icon ? Theme.spacing / 2 : 0
        anchors.right: subtitle.left
        anchors.rightMargin: row.menuStyle ? Theme.menuRowInset : Theme.spacing
        anchors.verticalCenter: parent.verticalCenter
        anchors.verticalCenterOffset: row.contextLabel ? -(context.implicitHeight + Theme.menuDetailGap) / 2 : 0
        text: row.menuStyle ? row.label : Theme.plainText(row.label, 80)
        textFormat: Text.PlainText
        elide: Text.ElideRight
        color: row.labelColor
        font.family: Theme.fontFamily
        font.pixelSize: row.caption ? Theme.labelFontSize : Theme.bodyFontSize
        font.capitalization: row.caption ? Font.AllUppercase : Font.MixedCase
    }

    Text {
        id: context
        anchors { left: title.left; right: title.right; top: title.bottom }
        anchors.topMargin: Theme.menuDetailGap
        visible: text !== ""
        text: row.contextLabel
        textFormat: Text.PlainText
        elide: Text.ElideRight
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
    }

    Text {
        id: subtitle

        anchors.right: detailGlyph.left
        anchors.rightMargin: row.detailIcon ? Theme.spacing / 2 : 0
        anchors.verticalCenter: parent.verticalCenter
        text: row.menuStyle ? row.detail : Theme.plainText(row.detail, 80)
        textFormat: Text.PlainText
        color: row.menuStyle ? Theme.muted : Theme.text
        font.family: Theme.fontFamily
        font.pixelSize: row.menuStyle ? Theme.labelFontSize : Theme.bodyFontSize
        font.capitalization: row.menuStyle ? Font.AllUppercase : Font.MixedCase
    }
    IconGlyph {
        id: detailGlyph
        anchors.right: parent.right
        anchors.rightMargin: row.menuStyle ? Theme.menuRowInset : Theme.spacing
        anchors.verticalCenter: parent.verticalCenter
        text: row.detailIcon
        color: Theme.muted
    }
}
