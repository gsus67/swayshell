import QtQuick
import qs.core

// The mark of an icon that stands for several windows: beside it, the side edge of one more card, the
// same for two windows as for more. Paint only: it takes no room and no input and stays inside its own
// box, which the owner fits to the button's background. It is painted only where it fits beside the
// icon, which is never made smaller, unless the owner asks to keep it (keepMark).
Item {
    id: stack
    property int count: 0
    // Side of the icon as painted.
    property real iconSize: 0
    property color ink: Theme.text
    // Under the pointer or the focus the mark turns fully opaque.
    property bool lifted: false
    // The mark is on the right; turned away from an indicator on that side.
    property bool towardsLeft: false
    // The mark stays even where it has to tread on the icon's edge: a magnified icon leaves no room
    // beside it, and the mark must not vanish as the icon grows.
    property bool keepMark: false
    readonly property int side: Math.max(0, Math.min(Math.round(iconSize), Math.floor(Math.min(width, height))))
    readonly property int boxX: Math.round((width - side) / 2)
    // Free pixels beside the icon, on the side of the mark.
    readonly property int room: Math.max(0, Math.floor(width) - boxX - side)
    // Thinner on a narrow button, to keep a pixel between it and the icon.
    readonly property int line: keepMark ? Theme.scaled(2) : Math.max(1, Math.min(Theme.scaled(2), room - 1))
    // Where it starts: in the middle of the free room, a pixel at least off the icon, inside the box.
    readonly property int edge: Math.min(Math.floor(width) - line,
        boxX + side + Math.max(1, Math.floor((room - line) / 2)))
    // Shorter than the icon at both ends, as a card behind it.
    readonly property int inset: Math.round(side / 5)
    anchors.fill: parent
    visible: count > 1 && (keepMark || room >= 2)

    Rectangle {
        objectName: "stackMark"
        x: stack.towardsLeft ? stack.width - stack.edge - stack.line : stack.edge
        y: Math.round((stack.height - stack.side) / 2) + stack.inset
        width: stack.line
        height: stack.side - 2 * stack.inset
        radius: Theme.controlRadius > 0 ? width / 2 : 0
        color: stack.ink
        // The ink must keep 3:1 (tests/unit/test_theme.py), so it never goes under 0.8.
        opacity: stack.lifted ? 1 : 0.8
        Behavior on opacity {
            enabled: Theme.panelAnimation
            NumberAnimation { duration: 120; easing.type: Easing.OutCubic }
        }
    }
}
