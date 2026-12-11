import QtQuick
import qs.core

Item {
    id: row

    property string label: ""
    property string detail: ""
    property string icon: ""
    property url iconSource: ""
    property string detailIcon: ""
    property string contextLabel: ""
    property bool unavailable: false
    readonly property bool badgeOnContextLine: unavailable && contextLabel !== ""
    property bool menuStyle: false
    property bool caption: !menuStyle && (detail !== "" || detailIcon !== "")
    property color labelColor: caption ? Theme.muted : Theme.text
    opacity: unavailable ? Theme.disabledControlOpacity : 1
    implicitWidth: title.implicitWidth + subtitle.implicitWidth + leadingGlyph.implicitWidth + detailGlyph.implicitWidth + 3 * Theme.spacing
    implicitHeight: Math.max(title.implicitHeight, subtitle.implicitHeight, leadingGlyph.implicitHeight, detailGlyph.implicitHeight) + Theme.spacing

    IconGlyph {
        id: leadingGlyph
        anchors.left: parent.left
        anchors.leftMargin: row.menuStyle ? Theme.menuRowInset : Theme.spacing
        anchors.verticalCenter: parent.verticalCenter
        text: row.icon
        visible: leadingImage.status !== Image.Ready
        color: row.menuStyle ? row.labelColor : Theme.muted
    }

    Image {
        id: leadingImage
        anchors.centerIn: leadingGlyph
        width: leadingGlyph.slotSize
        height: width
        sourceSize.width: Math.ceil(width)
        sourceSize.height: Math.ceil(height)
        source: row.iconSource
        fillMode: Image.PreserveAspectFit
        visible: status === Image.Ready
    }

    Text {
        id: title

        anchors.left: leadingGlyph.right
        anchors.leftMargin: row.menuStyle ? Theme.spacing : row.icon ? Theme.spacing / 2 : 0
        anchors.right: row.badgeOnContextLine ? detailGlyph.left : subtitle.left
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
        anchors { left: title.left; right: row.unavailable ? subtitle.left : title.right; top: title.bottom }
        anchors.topMargin: Theme.menuDetailGap
        anchors.rightMargin: row.unavailable ? Theme.spacing : 0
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
        anchors.rightMargin: row.unavailable ? Theme.menuRowInset : row.detailIcon ? Theme.spacing / 2 : 0
        anchors.top: row.badgeOnContextLine ? context.top : undefined
        anchors.verticalCenter: row.badgeOnContextLine ? undefined : parent.verticalCenter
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
