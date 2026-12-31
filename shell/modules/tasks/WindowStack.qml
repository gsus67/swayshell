pragma ComponentBehavior: Bound
import QtQuick
import qs.core

// The windows behind an icon that stands for several: beside it, the side edge of one more card
// (two windows) or of two (three or more), each one shorter than the one before. Paint only: it
// takes no room and no input and stays inside its own box, which the owner fits to the button's
// background. It paints only the edges that fit beside the icon, which is never made smaller, unless
// the owner asks to keep every card (keepCount). Where only one fits, the second goes to the other side
// of the icon, so two windows and three or more never look the same.
Item {
    id: stack
    property int count: 0
    // Side of the icon as painted.
    property real iconSize: 0
    property color ink: Theme.text
    // Under the pointer or the focus the edges turn fully opaque.
    property bool lifted: false
    // The cards peek to the right; turned away from an indicator on that side.
    property bool towardsLeft: false
    // Every card stays even where it has to tread on the icon's edge: a magnified icon leaves no room
    // beside it, and the cards must neither vanish nor tell another number of windows as it grows.
    property bool keepCount: false
    readonly property int layers: Math.max(0, Math.min(capacity, count - 1))
    readonly property int side: Math.max(0, Math.min(Math.round(iconSize), Math.floor(Math.min(width, height))))
    readonly property int boxX: Math.round((width - side) / 2)
    readonly property int boxY: Math.round((height - side) / 2)
    // Free pixels beside the icon, on the side the cards peek from.
    readonly property int room: Math.max(0, Math.floor(width) - boxX - side)
    // Room each card shows: a painted edge and a one pixel gap before it. One more pixel is kept
    // free so the first edge stands off the icon. Narrow buttons get down to a one pixel edge, and
    // then to one card on each side or none.
    readonly property int step: Math.max(2, Math.min(Theme.scaled(4), Math.floor((room - 1) / 2)))
    // Edges that fit one after the other on the side the cards peek from.
    readonly property int beside: keepCount ? 2 : Math.min(2, Math.floor(room / step))
    readonly property int capacity: beside === 1 ? 2 : beside
    readonly property int line: step - 1
    // Where the card in front ends: the edges are centered in the free room beside the icon. An odd
    // pixel goes next to the icon where the card at the back can give it back by being thinner.
    readonly property int front: Math.min(Math.floor(width) - beside * step,
        boxX + side + Math.max(0, Math.floor((room - beside * step + (line > 1 ? 1 : 0)) / 2)))
    // Height of the card in front: a step above and below the icon.
    readonly property int tileY: Math.max(0, boxY - step)
    readonly property int tileHeight: Math.min(side + 2 * step, Math.floor(height) - tileY)
    // Square themes keep square cards. Rounded ones turn further than the buttons do: only a few
    // pixels of each corner show, and a small radius would leave a straight bar.
    readonly property int radius: Theme.controlRadius > 0 ? 3 * step : 0
    anchors.fill: parent
    visible: layers > 0
    transform: Scale {
        origin.x: stack.width / 2
        xScale: stack.towardsLeft ? -1 : 1
    }

    Repeater {
        model: stack.layers
        Item {
            id: card
            required property int index
            // Mirrored around the icon: it has no room behind the card in front.
            readonly property bool opposite: index >= stack.beside
            // Steps out from the icon.
            readonly property int depth: opposite ? 1 : index + 1
            // The card at the back keeps two pixels of air to the border of the box: where it would
            // come closer, its edge is a pixel thinner.
            readonly property int trim: stack.line > 1
                && stack.front + depth * stack.step >= Math.floor(stack.width) - 1 ? 1 : 0
            readonly property int line: stack.line - trim
            // Outer side of what this card shows.
            readonly property int edge: stack.front + depth * stack.step - trim
            objectName: "stackLayer"
            x: Math.max(0, edge - stack.side)
            y: stack.tileY + (index + 1) * stack.step
            width: edge - x
            height: Math.max(stack.line, stack.tileHeight - 2 * (index + 1) * stack.step)
            transform: Scale {
                origin.x: stack.boxX + stack.side / 2 - card.x
                xScale: card.opposite ? -1 : 1
            }
            // The ink must keep 3:1 (tests/unit/test_theme.py), so no card goes under 0.8.
            opacity: stack.lifted ? 1 : index === 0 ? 0.9 : 0.8
            Behavior on opacity {
                enabled: Theme.panelAnimation
                NumberAnimation { duration: 120; easing.type: Easing.OutCubic }
            }

            // Only the side edge is painted: the rest of the card is clipped away.
            Item {
                id: strip
                x: card.width - card.line
                width: card.line
                height: card.height
                clip: true
                Rectangle {
                    x: -strip.x
                    width: card.width
                    height: card.height
                    // A short edge turns less, or it reads as a bump instead of a card.
                    radius: Math.min(stack.radius, Math.floor(card.height * 2 / 5))
                    color: Theme.clear
                    border.width: card.line
                    border.color: stack.ink
                }
            }
        }
    }
}
