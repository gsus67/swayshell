import QtQuick
import qs.core

// One fixed slot for every state. Fit and center the painted outline rather
// than the font's advance cell (Nerd symbols often extend beyond that cell).
Item {
    id: slot
    property string text: ""
    property color color: Theme.text
    property bool monochrome: false
    property real inkSize: 16
    property real slotSize: 20
    implicitWidth: text ? slotSize : 0
    implicitHeight: text ? slotSize : 0

    // Some fonts render Unicode menu fallbacks with their own colors.
    layer.enabled: monochrome && !Icons.useNerd && /[\uFE0E\uD83C-\uD83E]/.test(text)
    layer.effect: IconInk { colorizationColor: slot.color }

    TextMetrics {
        id: measure
        text: slot.text
        font.family: Icons.iconFont
        font.pixelSize: Theme.glyphMeasureSize
    }

    Text {
        readonly property rect bounds: measure.tightBoundingRect
        readonly property real fit: slot.inkSize / Math.max(1, bounds.width, bounds.height)
        text: slot.text
        textFormat: Text.PlainText
        font: measure.font
        color: slot.color
        scale: fit
        transformOrigin: Item.TopLeft
        x: (slot.width - bounds.width * fit) / 2 - bounds.x * fit
        y: (slot.height - bounds.height * fit) / 2 - (baselineOffset + bounds.y) * fit
    }
}
