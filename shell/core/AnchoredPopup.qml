import QtQuick
import Quickshell

// Wayland popup window anchored to an item on a bar or dock so the compositor centres it in real
// screen coordinates and slides it only when it reaches a monitor edge.
PopupWindow {
    id: popup
    property Item target: null
    // Edge the bar or dock sits on: top, bottom, left or right.
    property string edge: "bottom"
    property int gap: Theme.panelGap
    readonly property int gapTop: edge === "top" ? gap : 0
    readonly property int gapBottom: edge === "bottom" ? gap : 0
    readonly property int gapLeft: edge === "left" ? gap : 0
    readonly property int gapRight: edge === "right" ? gap : 0

    function updatePosition(): void {
        anchor.updateAnchor();
    }

    anchor {
        item: popup.target
        edges: popup.edge === "top" ? Edges.Bottom
            : popup.edge === "left" ? Edges.Right
            : popup.edge === "right" ? Edges.Left
            : Edges.Top
        gravity: anchor.edges
        adjustment: PopupAdjustment.Slide
    }

    color: Theme.clear
    onImplicitWidthChanged: if (visible) anchor.updateAnchor()
    onImplicitHeightChanged: if (visible) anchor.updateAnchor()
}
