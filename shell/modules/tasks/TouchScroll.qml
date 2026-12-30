import QtQuick
import "../../core/DragModel.js" as DragModel

// A finger scrolls one task list instead of moving an icon. A handler of its own, not the Flickable:
// it takes the grab at the module's drag threshold, before the module's drag or a flick would.
// Declared next to `list`, inside the same Flickable.
DragHandler {
    id: scroller

    required property IconReorder list
    // Offset of the list when the drag started; -1 without a drag.
    property real start: -1

    function follow(): void {
        if (active && start >= 0)
            list.scrollTo(start + list.along(centroid.scenePressPosition) - list.along(centroid.scenePosition));
    }

    target: null
    enabled: list.allowed
    acceptedDevices: PointerDevice.TouchScreen
    dragThreshold: DragModel.threshold()
    grabPermissions: PointerHandler.CanTakeOverFromItems | PointerHandler.CanTakeOverFromHandlersOfDifferentType
        | PointerHandler.ApprovesCancellation

    onActiveChanged: {
        start = active ? list.scrolled : -1;
        follow();
    }
    onCentroidChanged: follow()
}
