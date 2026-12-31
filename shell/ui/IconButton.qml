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
    // Raised where the end of a long name is what tells two buttons apart.
    property int accessibleNameLimit: 128
    property int labelFontSize: compact ? Theme.barFontSize : Theme.bodyFontSize
    property color contentColor: compact ? Theme.barForeground : Theme.text
    property bool highlighted: false
    // A choice among several (a duration, a filter): `checked` is what a screen reader announces,
    // while `highlighted` is only how it looks. A plain button is not checkable and says nothing.
    property bool checkable: false
    property bool checked: false
    // Set only on the options of a group where exactly one is current (a duration, a tab, a
    // zone): the current one is not unavailable for being the current one. A box or a switch
    // (checkable alone) never is, so it dims when it cannot be used.
    property bool groupChoice: false
    property bool urgent: false
    property bool interactive: true
    // Whether the button can be used now: `interactive` and not disabled (`enabled: false`, its own or
    // inherited), which dims and is announced the same way as `interactive: false`.
    readonly property bool usable: interactive && enabled
    // Set only under a parent that dims itself while disabled; see `opacity` below.
    property bool dimmedByParent: false
    // For actions that move the keyboard elsewhere: a held key must not fire the next one.
    property bool ignoreAutoRepeat: false
    // A label or indicator that is never a control (it has no action at all).
    property bool staticDisplay: false
    // Bar-sized control (height derived from bar.height); panels keep the roomy 28 px size.
    property bool compact: false
    property bool workspaceIndicator: false
    // A workspace with windows: told by a line under its number, never by the ink alone.
    property bool occupied: false
    // A state the owner only draws (a marker, a line), in words for a screen reader.
    property string stateDescription: ""
    // The owner paints the background, so the ink stays the normal one.
    property bool externalSurface: false
    // Zero keeps the theme's icon size.
    property int iconSize: 0
    // Paint-only magnification of the content; the button keeps its size.
    property real iconScale: 1
    // Decodes the image this much larger, so magnified it stays sharp.
    property real iconDetail: 1
    // A fallback glyph keeps the exact centre, even on a half pixel, for an owner that paints around the
    // icon. An image is still placed on a whole pixel, so it stays sharp.
    property bool exactGlyphCenter: false
    // Optional second line under the label.
    property string detail: ""
    // An urgent workspace takes no accent fill, which would hide its warning ink: the current one is told by
    // the border its owner sets.
    readonly property bool accentFilled: highlighted && !flatControl && !externalSurface
        && !(workspaceIndicator && urgent)
    readonly property int textSize: detail === "" ? labelFontSize
        : Math.min(labelFontSize, Math.floor(Theme.controlHeight * 0.4))
    readonly property bool hovered: hover.hovered
    // Border of the keyboard focus on a panel control. A control whose fill is already the accent
    // (a chip under the pointer) sets a ring that stands out from that fill, so focus is told from the pointer.
    property color focusRing: Theme.accent
    // The state the owner means with its ink, set next to it: "warning", "critical" or "accent" (a live state
    // such as an active tunnel). Empty is no state: the plain foreground, the muted ink and a fixed accent that
    // only identifies the control (start menu, system menu). It is never deduced from the color.
    property string stateKind: ""
    // The ink of the control's state when nothing is under it: urgent (warning) or the one its owner sets.
    readonly property color stateInk: urgent ? Theme.warning : contentColor
    // A bar control under the pointer or the focus sits on barHover. Only the bar foreground always keeps 4.5:1
    // there (Theme.barFits); a state ink keeps its color where it reads on that fill (Theme.barHoverFits).
    readonly property bool onBarHover: compact && !accentFilled && !externalSurface && (hovered || activeFocus)
    // The form of the mark that tells the state without color: a single line (warning, and urgent, which
    // takes the warning ink), a double line (critical) or a dot (accent). The form follows the ink shown, so
    // urgent over a critical kind is a single line. An urgent workspace takes the double line: a single one
    // would read as its line for a workspace in use. No state has none: the muted ink is no state (a line
    // would read as emphasis) and under the pointer its caption simply takes the foreground.
    readonly property string stateShape: urgent ? (workspaceIndicator ? "double" : "single")
        : stateKind === "critical" ? "double"
        : stateKind === "warning" ? "single" : stateKind === "accent" ? "dot" : ""
    // Where the state ink does not read on barHover, the caption takes the foreground and the state shows
    // as that mark under it, so it does not depend on color: the pointer and the focus never hide the state
    // (a control that is unavailable is dimmed on purpose, see opacity).
    readonly property bool stateMarked: onBarHover && !showWorkspaceMarker && stateShape !== ""
        && !Theme.barHoverFits(stateInk)
    readonly property bool flatControl: compact && Theme.swayLook
    readonly property bool showWorkspaceMarker: workspaceIndicator && highlighted && flatControl && !urgent
    readonly property bool hasImage: leadingImage.status === Image.Ready
    readonly property bool hasIcon: icon !== "" || hasImage
    readonly property real iconWidth: hasImage ? leadingImage.width : glyph.implicitWidth
    readonly property real textWidth: Math.max(caption.implicitWidth,
        detail !== "" ? detailLine.implicitWidth : 0)
    readonly property real captionWidth: iconWidth + textWidth
        + (iconWidth > 0 && textWidth > 0 ? captionRow.spacing : 0)
    signal clicked()

    implicitWidth: compact ? Theme.barControlWidth(captionWidth, hasIcon, label !== "", workspaceIndicator)
                           : Math.max(Theme.rowHeight, captionWidth + 2 * Theme.spacing)
    implicitHeight: compact ? Theme.controlHeight : Theme.rowHeight
    radius: Theme.controlRadius
    // The active workspace accent remains visible on a fully transparent bar.
    color: externalSurface ? Theme.clear : accentFilled
        ? (workspaceIndicator && compact ? Theme.barAccent
            : compact ? Theme.barAccentFill : Theme.controlFill(button, true))
        : hovered || activeFocus ? (compact ? Theme.barHover : Theme.controlFill(button)) : Theme.clear
    border.width: !compact && activeFocus ? Theme.borderWidth : 0
    border.color: focusRing
    // A control that is only unavailable for now with interactive false keeps its place in the
    // tab order, its focus and its Button role, so the keyboard and a screen reader do not lose
    // it while it waits; a disabled one (enabled false) keeps the role but Qt takes its focus and
    // Tab skips it. In both cases the description says it is unavailable. staticDisplay marks the
    // labels that never were a control (they are not focusable and read as text).
    activeFocusOnTab: !staticDisplay
    // A control that cannot be used now looks it; a staticDisplay label was never a control, and
    // the option already selected in a group (groupChoice, checkable and checked) stays full: it
    // is not usable only because it is the current one. A checkbox or a switch has no such
    // exception. An instance that sets its own opacity replaces this one. dimmedByParent is for a
    // parent that already dims everything it holds: the button then stays full so it is not dimmed
    // twice (it still reads as unavailable and does not react).
    opacity: dimmedByParent || staticDisplay || usable || (groupChoice && checkable && checked)
        ? 1 : Theme.disabledControlOpacity
    Accessible.role: staticDisplay ? Accessible.StaticText : Accessible.Button
    Accessible.name: Theme.plainText(description || label, accessibleNameLimit)
    Accessible.checkable: checkable && !staticDisplay
    Accessible.checked: checkable && checked
    Accessible.description: [stateDescription,
        usable || staticDisplay ? "" : I18n.t("ui.control_unavailable")].filter(text => text !== "").join(", ")
    Accessible.onPressAction: if (usable) clicked()

    // The accent square of the current workspace, behind its number: it grows with a long name. It covers
    // nearly all of barHover, so the pointer and the focus show as its border.
    Rectangle {
        anchors.centerIn: parent
        width: Math.min(button.width,
            Math.max(Theme.workspaceMarkerSize, Math.ceil(captionRow.width) + Theme.scaled(4)))
        height: Math.min(button.height, Math.max(Theme.workspaceMarkerSize, captionRow.height))
        radius: Math.min(Theme.controlRadius, width / 2, height / 2)
        color: Theme.barAccent
        // One pixel at 100 % whatever the theme's border (it may be 0), growing with the text size.
        border.width: button.hovered || button.activeFocus ? Math.max(1, Theme.scaled(1)) : 0
        border.color: Theme.accentText
        visible: button.showWorkspaceMarker
    }

    Row {
        id: captionRow
        objectName: "captionRow"
        // centerIn rounds to a whole pixel, so the exact centre is bound by hand.
        readonly property bool exactCenter: button.exactGlyphCenter && !button.hasImage
        anchors.centerIn: exactCenter ? undefined : parent
        Binding on x {
            when: captionRow.exactCenter
            value: (button.width - captionRow.width) / 2
            restoreMode: Binding.RestoreNone
        }
        Binding on y {
            when: captionRow.exactCenter
            value: (button.height - captionRow.height) / 2
            restoreMode: Binding.RestoreNone
        }
        scale: button.iconScale
        spacing: button.hasIcon && button.label ? (button.compact ? Theme.barPadding / 2 : Theme.spacing / 2) : 0

        IconGlyph {
            id: glyph
            objectName: "glyph"

            anchors.verticalCenter: parent.verticalCenter
            slotSize: button.iconSize > 0 ? button.iconSize : button.compact ? Theme.barIconCanvas : 20
            inkSize: button.iconSize > 0 ? Math.round(button.iconSize * 0.8)
                : button.compact ? Theme.barIconInk : 16
            text: button.icon
            visible: text !== "" && !button.hasImage
            color: caption.color
            monochrome: !button.compact
        }
        IconImage {
            id: leadingImage

            anchors.verticalCenter: parent.verticalCenter
            width: button.iconSize > 0 ? button.iconSize
                : button.compact ? Theme.barIconInk : Math.min(16, button.labelFontSize + 3)
            height: width
            sourceSize.width: Math.ceil(width * button.iconDetail)
            sourceSize.height: Math.ceil(height * button.iconDetail)
            source: button.iconSource
            tone: button.iconTone
            ink: caption.color
            fillMode: Image.PreserveAspectFit
            visible: status === Image.Ready
        }
        Column {
            anchors.verticalCenter: parent.verticalCenter

            Text {
                id: caption
                objectName: "caption"
                anchors.right: parent.right
                text: Theme.plainText(button.label, 80)
                textFormat: Text.PlainText
                width: button.elideLabel
                    ? Math.min(implicitWidth, Math.max(0, button.width - button.iconWidth - captionRow.spacing))
                    : implicitWidth
                elide: button.elideLabel ? Text.ElideRight : Text.ElideNone
                color: button.accentFilled || button.showWorkspaceMarker
                    ? (button.compact ? Theme.accentText : Theme.controlAccentText(button))
                    : button.onBarHover ? Theme.barHoverInk(button.stateInk)
                    : button.stateInk
                font.family: button.compact ? Theme.barFontFamily : Theme.fontFamily
                font.pixelSize: button.textSize
                font.bold: button.highlighted && !button.flatControl && !button.externalSurface
                // Two stacked lines must fit the control, however tall the installed font draws them:
                // each takes at most half of it and overflows evenly, unclipped, into the font's padding.
                height: button.detail === "" ? implicitHeight
                    : Math.min(implicitHeight, Math.floor(Theme.controlHeight / 2))
                verticalAlignment: Text.AlignVCenter
            }
            Text {
                id: detailLine
                objectName: "detail"
                anchors.right: parent.right
                visible: button.detail !== ""
                text: Theme.plainText(button.detail, 80)
                textFormat: Text.PlainText
                color: caption.color
                font: caption.font
                height: Math.min(implicitHeight, Math.floor(Theme.controlHeight / 2))
                verticalAlignment: Text.AlignVCenter
            }
        }
    }

    // The state mark under the caption while the state ink gives way to the foreground (stateMarked), and
    // on an urgent workspace with windows that is not the current one, where its double line takes the place
    // of the line for one in use so the two differ by more than color. It takes the ink of the caption.
    // It stays after captionRow: the workspace marker is child 0 and the caption row child 1 for the probes.
    Item {
        id: stateMark
        objectName: "stateMark"
        // One pixel at 100 % whatever the theme's border, and it grows with the text size like the bar: the mark
        // is 2 * line + 1 tall (3 px at 100 %) and fits under the content of the shortest bar, which grows too
        // (a user theme may ask for borders up to 3 px).
        readonly property int line: Math.max(1, Theme.scaled(1))
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        // Centered in the room under the content, and flush with the bottom where there is none (the shortest
        // bar): the text and the icon keep what they paint, the mark never leaves the button. It stays
        // inside the border of the current urgent workspace.
        anchors.bottomMargin: Math.max(button.border.width,
            Math.floor(((button.height - captionRow.height * button.iconScale) / 2 - height) / 2))
        // On a workspace it is never narrower than the line for one in use (occupiedMark), in whole pixels.
        width: button.stateShape === "dot" ? 2 * line + 1
            : button.workspaceIndicator ? Math.max(Math.round(10 * Theme.barScale), Math.ceil(captionRow.width))
            : captionRow.width * button.iconScale
        height: 2 * line + 1
        visible: button.stateMarked
            || button.workspaceIndicator && button.urgent && button.occupied && !button.highlighted

        Rectangle {
            objectName: "markUpper"
            width: parent.width
            height: button.stateShape === "dot" ? parent.height : stateMark.line
            color: caption.color
            visible: button.stateShape !== "single"
        }
        Rectangle {
            objectName: "markLower"
            y: parent.height - height
            width: parent.width
            height: stateMark.line
            color: caption.color
            visible: button.stateShape === "single" || button.stateShape === "double"
        }
    }

    // The muted ink of an empty workspace is too close to the foreground in some themes to tell it from one
    // in use, so this line does. The current one needs none: it has its own marker, border or fill. The state
    // mark takes this place while it shows, always on an urgent one.
    Rectangle {
        objectName: "occupiedMark"
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: Math.max(0, Math.floor(((button.height - captionRow.height) / 2 - height) / 2))
        // Never shorter than under a single digit, and as wide as a long name.
        width: Math.max(Math.round(10 * Theme.barScale), Math.ceil(captionRow.width))
        height: Math.max(2, Theme.scaled(2))
        color: caption.color
        visible: button.workspaceIndicator && button.occupied && !button.highlighted && !button.urgent
            && !button.stateMarked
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

    function pressKey(event: var): void {
        if (usable && !(ignoreAutoRepeat && event.isAutoRepeat))
            clicked();
    }

    // Space, Return and the keypad Enter activate. They are handled in `pressed`, which runs only for a
    // key that no specific handler has taken: an instance that declares a handler for one of those
    // keys (onSpacePressed, onReturnPressed, onEnterPressed) replaces this one for that key, and one
    // that declares its own Keys.onPressed adds to it.
    Keys.onPressed: event => {
        if (event.key !== Qt.Key_Space && event.key !== Qt.Key_Return && event.key !== Qt.Key_Enter)
            return;
        event.accepted = true;
        pressKey(event);
    }
}
