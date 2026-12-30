pragma ComponentBehavior: Bound
import QtQuick
import qs.core

// The windows behind an icon that stands for several: the top and side edges of one more card
// (two windows) or of two (three or more) peeking out from behind it. Paint only: it takes no
// room and no input, leaves the icon where it is and stays inside the button.
Item {
    id: stack
    property int count: 0
    // Side of the icon as painted.
    property real iconSize: 0
    property color ink: Theme.text
    // The cards peek up and to the right; turned away from an indicator on one of those sides.
    property bool towardsLeft: false
    property bool downwards: false
    readonly property int layers: Math.max(0, Math.min(2, count - 1))
    readonly property int side: Math.max(0, Math.min(Math.round(iconSize), Math.floor(Math.min(width, height))))
    readonly property int boxX: Math.round((width - side) / 2)
    readonly property int boxY: Math.round((height - side) / 2)
    // Half the free room around the icon, so both cards fit in the button.
    readonly property int step: Math.max(1, Math.min(Theme.scaled(3),
        Math.floor((Math.min(width, height) - side) / 4)))
    readonly property int line: Math.max(1, Math.min(step - 1, Theme.scaled(2)))
    // Square themes keep square cards; a corner never turns further than the strip that shows it.
    readonly property int radius: Math.min(Theme.controlRadius, 2 * step)
    anchors.fill: parent
    visible: layers > 0
    transform: Scale {
        origin.x: stack.width / 2
        origin.y: stack.height / 2
        xScale: stack.towardsLeft ? -1 : 1
        yScale: stack.downwards ? -1 : 1
    }

    Repeater {
        model: stack.layers
        Item {
            id: card
            required property int index
            objectName: "stackLayer"
            // An icon that fills the button leaves no room: the cards stay within it.
            x: Math.min(stack.boxX + (index + 1) * stack.step, Math.floor(stack.width - stack.side))
            y: Math.max(0, Math.min(stack.boxY - (index + 1) * stack.step, Math.floor(stack.height - stack.side)))
            width: stack.side
            height: stack.side
            opacity: index === 0 ? 0.9 : 0.65

            // Only what peeks out of the card in front: an outline would cross a see-through icon.
            Repeater {
                model: [Qt.rect(0, 0, card.width, stack.step),
                    Qt.rect(card.width - stack.step, stack.step, stack.step, card.height - stack.step)]
                Item {
                    id: strip
                    required property rect modelData
                    x: modelData.x
                    y: modelData.y
                    width: modelData.width
                    height: modelData.height
                    clip: true
                    Rectangle {
                        x: -strip.x
                        y: -strip.y
                        width: card.width
                        height: card.height
                        radius: stack.radius
                        color: Theme.clear
                        border.width: stack.line
                        border.color: stack.ink
                    }
                }
            }
        }
    }
}
