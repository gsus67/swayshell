import QtQuick
import QtQuick.Effects
import qs.core

Item {
    id: row

    property string label: ""
    property int labelElide: Text.ElideRight
    property string detail: ""
    // What the row shows besides its name (a port, a state), for a screen reader.
    property string accessibleDescription: ""
    property string icon: ""
    property url iconSource: ""
    property string iconTone: ""
    property bool iconThumbnail: false
    // Fill behind the image icon, so a dark logo stands out on a dark surface.
    property color iconBackdrop: Theme.clear
    readonly property bool hasLeadingIcon: icon !== "" || leadingImage.status === Image.Ready
    property string detailIcon: ""
    property string contextLabel: ""
    property bool unavailable: false
    // A dimmed row hides its detail unless the detail is what explains the dimming.
    property bool showDetailWhenUnavailable: false
    property bool switchVisible: false
    property bool switchChecked: false
    property bool switchInteractive: false
    // The whole row acts on Enter or a click, as a list entry does without a switch: it gets the hover
    // highlight and hand cursor, and the keyboard-focus highlight.
    property bool actionable: false
    // The row keeps the keyboard-focus highlight and border while it cannot act for now: a focused row
    // that does nothing on Enter still shows where the focus is, but gets no hover or hand cursor.
    property bool focusHighlight: false
    // Hover only highlights a row that can act now; the keyboard focus also marks a row that cannot.
    readonly property bool highlighted: ((switchInteractive || actionable) && hover.hovered)
        || ((switchInteractive || actionable || focusHighlight) && activeFocus)
    signal switchRequested()
    property bool menuStyle: false
    property bool plainDetail: false
    property bool caption: !menuStyle && ((!unavailable && detail !== "") || detailIcon !== "")
    property color labelColor: caption ? Theme.muted : Theme.text
    // A row that already sits on a card does not draw its own.
    property bool bare: false
    readonly property bool cardRow: Theme.rowStyle === "card" && !bare && !menuStyle && label !== ""
    opacity: unavailable ? Theme.disabledControlOpacity : 1
    implicitWidth: title.implicitWidth + subtitle.implicitWidth + leadingGlyph.implicitWidth + detailGlyph.implicitWidth + switchTrack.width + 3 * Theme.spacing
    implicitHeight: Math.max(title.implicitHeight, subtitle.implicitHeight, leadingGlyph.implicitHeight, detailGlyph.implicitHeight, switchTrack.height) + Theme.spacing

    activeFocusOnTab: switchInteractive
    Accessible.role: switchVisible ? Accessible.CheckBox : Accessible.StaticText
    Accessible.checkable: switchVisible
    Accessible.checked: switchChecked
    Accessible.name: label
    Accessible.description: accessibleDescription
    Accessible.onPressAction: if (switchInteractive) switchRequested()
    Keys.onSpacePressed: event => {
        if (switchInteractive && !event.isAutoRepeat) switchRequested();
    }

    Rectangle {
        id: rowBackground
        objectName: "rowBackground"
        anchors.fill: parent
        z: -1
        radius: Theme.controlRadius
        color: row.cardRow || row.highlighted ? Theme.controlFill(row) : Theme.clear
        // A bare row of a card theme sits on a card of its own fill: its highlight shows as a border.
        border.width: row.cardRow || (row.bare && Theme.rowStyle === "card" && row.highlighted)
            || ((row.actionable || row.focusHighlight) && row.activeFocus) ? Theme.borderWidth : 0
        border.color: row.highlighted ? Theme.accent : Theme.muted
    }
    // Always on, so the hover state is current when the row becomes actionable under a resting pointer
    // (a handler that is switched on only starts to track at the next pointer move); `highlighted`
    // only counts the hover of a row that is actionable or switchInteractive.
    HoverHandler { id: hover }
    // Only a row that can act takes the hand cursor.
    HoverHandler {
        enabled: row.switchInteractive || row.actionable
        cursorShape: Qt.PointingHandCursor
    }
    TapHandler {
        enabled: row.switchInteractive
        onTapped: row.switchRequested()
    }

    IconGlyph {
        id: leadingGlyph
        anchors.left: parent.left
        anchors.leftMargin: row.menuStyle ? Theme.menuRowInset : Theme.spacing
        anchors.verticalCenter: parent.verticalCenter
        text: row.icon
        visible: leadingImage.status !== Image.Ready
        color: row.menuStyle ? Theme.text : Theme.muted
        monochrome: row.menuStyle
    }

    Item {
        id: imageSlot
        anchors.centerIn: leadingGlyph
        width: leadingGlyph.slotSize
        height: width
        visible: leadingImage.status === Image.Ready
        layer.enabled: row.iconThumbnail && visible && Theme.controlRadius > 0
            && GraphicsInfo.api !== GraphicsInfo.Software
        layer.effect: MultiEffect {
            maskEnabled: true
            maskSource: thumbnailMask
        }

        Rectangle {
            id: thumbnailMask
            anchors.fill: parent
            visible: false
            radius: Theme.controlRadius
            layer.enabled: imageSlot.layer.enabled
        }

        Rectangle {
            objectName: "iconBackdrop"
            anchors.fill: parent
            anchors.margins: -2
            radius: Theme.controlRadius
            color: row.iconBackdrop
        }

        IconImage {
            id: leadingImage
            anchors.fill: parent
            sourceSize.width: row.iconThumbnail ? 96 : Math.ceil(width)
            sourceSize.height: row.iconThumbnail ? 96 : Math.ceil(height)
            asynchronous: row.iconThumbnail
            cache: true
            source: row.iconSource
            tone: row.iconTone
            ink: Theme.text
            fillMode: row.iconThumbnail ? Image.PreserveAspectCrop : Image.PreserveAspectFit
        }
    }

    Text {
        id: title

        anchors.left: leadingGlyph.right
        anchors.leftMargin: !row.hasLeadingIcon ? 0 : row.menuStyle ? Theme.spacing : Theme.spacing / 2
        anchors.right: subtitle.left
        anchors.rightMargin: row.menuStyle ? Theme.menuRowInset : Theme.spacing
        anchors.verticalCenter: parent.verticalCenter
        anchors.verticalCenterOffset: row.contextLabel ? -(context.implicitHeight + Theme.menuDetailGap) / 2 : 0
        text: row.menuStyle ? row.label : Theme.plainText(row.label, 80)
        textFormat: Text.PlainText
        elide: row.labelElide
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

        anchors.right: switchTrack.left
        anchors.rightMargin: row.detailIcon || row.switchVisible ? Theme.spacing / 2 : 0
        anchors.verticalCenter: parent.verticalCenter
        visible: text !== ""
        width: row.plainDetail ? Math.min(implicitWidth, row.width * 0.55) : implicitWidth
        text: row.unavailable && !row.showDetailWhenUnavailable ? "" : row.menuStyle ? row.detail : Theme.plainText(row.detail, 80)
        textFormat: Text.PlainText
        elide: Text.ElideRight
        horizontalAlignment: Text.AlignRight
        color: row.menuStyle ? Theme.muted : Theme.text
        font.family: Theme.fontFamily
        font.pixelSize: row.menuStyle ? Theme.labelFontSize : Theme.bodyFontSize
        font.capitalization: row.menuStyle && !row.plainDetail ? Font.AllUppercase : Font.MixedCase
    }
    Rectangle {
        id: switchTrack
        objectName: "switchTrack"
        anchors.right: detailGlyph.left
        anchors.verticalCenter: parent.verticalCenter
        visible: row.switchVisible
        height: visible ? Theme.labelFontSize + 2 : 0
        width: height * 2
        radius: Theme.switchShape === "pill" ? height / 2 : 0
        color: Theme.controlFill(row, row.switchChecked)
        border.color: row.switchChecked ? Theme.accent : Theme.muted
        border.width: Theme.borderWidth

        Rectangle {
            id: switchThumb
            objectName: "switchThumb"
            readonly property real inset: switchTrack.height / 6
            x: row.switchChecked ? parent.width - width - inset : inset
            anchors.verticalCenter: parent.verticalCenter
            height: parent.height - 2 * inset
            width: height
            radius: Theme.switchShape === "pill" ? height / 2 : 0
            color: row.switchChecked ? Theme.controlAccentText(row) : Theme.muted
        }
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
