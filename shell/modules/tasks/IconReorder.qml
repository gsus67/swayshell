import QtQuick
import "../../core/DragModel.js" as DragModel

// Drag to reorder the icons of one task list (taskbar or dock). An icon only moves along the visible
// part of its own list: a pointer outside it is held at the nearest end, never another module, panel
// or screen. Declared inside the list's Flickable, so it outlives the rebuilt buttons.
DragHandler {
    id: reorder

    required property Flickable view
    property var entries: []
    property var taskbar: null
    property bool vertical: false
    property real slot: 1
    property bool allowed: true
    // The dragged entry, by key: the list is rebuilt whenever a title changes.
    property string sourceKey: ""
    // Where the press fell inside the icon, and the pointer, both along the list.
    property real grip: 0
    property real pointer: 0
    readonly property int sourceIndex: sourceKey ? entries.findIndex(entry => entry.key === sourceKey) : -1
    readonly property bool dragging: sourceIndex >= 0
    readonly property real scrolled: vertical ? view.contentY : view.contentX
    // Content coordinate of the dragged icon, kept inside the visible part of the list.
    readonly property real itemPosition: {
        const visibleEnd = Math.min(scrolled + (vertical ? view.height : view.width), entries.length * slot);
        return Math.max(scrolled, Math.min(visibleEnd - slot, pointer + scrolled - grip));
    }
    readonly property int targetIndex: Math.max(0, Math.min(entries.length - 1, Math.round(itemPosition / slot)))
    signal dropped(string key)

    target: null
    enabled: allowed
    // Not the finger: it scrolls the list (TouchScroll.qml).
    acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
    acceptedButtons: Qt.LeftButton
    dragThreshold: DragModel.threshold()
    // No approval of takeovers: once an icon is being dragged, the module's own drag cannot take it.
    grabPermissions: PointerHandler.CanTakeOverFromItems | PointerHandler.CanTakeOverFromHandlersOfDifferentType
        | PointerHandler.ApprovesCancellation

    function along(scenePoint: var): real {
        const local = view.mapFromItem(null, scenePoint.x, scenePoint.y);
        return vertical ? local.y : local.x;
    }

    // Content coordinate along the list of the button at `index`: the others make room.
    function place(index: int): real {
        if (!dragging) return index * slot;
        if (index === sourceIndex) return itemPosition;
        const shift = index > sourceIndex && index <= targetIndex ? -1
            : index < sourceIndex && index >= targetIndex ? 1 : 0;
        return (index + shift) * slot;
    }

    // Wheel or touchpad. A wheel notch moves one icon and a finer delta its share of one, which adds up
    // in the list's offset. Either axis counts: the larger one wins over the jitter of the other.
    function scroll(angle: point): void {
        const step = (Math.abs(angle.x) > Math.abs(angle.y) ? angle.x : angle.y) / 120 * slot;
        scrollTo(scrolled - step);
    }

    function scrollTo(offset: real): void {
        if (vertical)
            view.contentY = Math.max(0, Math.min(view.contentHeight - view.height, offset));
        else
            view.contentX = Math.max(0, Math.min(view.contentWidth - view.width, offset));
    }

    onActiveChanged: {
        if (!active) return;
        const press = along(centroid.scenePressPosition) + scrolled;
        const index = Math.floor(press / slot);
        if (index < 0 || index >= entries.length) return;
        grip = press - index * slot;
        pointer = along(centroid.scenePosition);
        sourceKey = entries[index].key ?? "";
    }
    onCentroidChanged: if (active && sourceKey) pointer = along(centroid.scenePosition)
    onGrabChanged: (transition, point) => {
        if (transition !== PointerDevice.UngrabExclusive || !dragging) return;
        const key = sourceKey, from = sourceIndex, to = targetIndex;
        sourceKey = "";
        if (to !== from) taskbar?.reorder(key, to);
        dropped(key);
    }
    onCanceled: sourceKey = ""
    onAllowedChanged: if (!allowed) sourceKey = ""
    // The dragged window closed. Watched on the list: clearing the key from sourceIndex's own
    // change handler is a binding loop.
    onEntriesChanged: if (sourceKey && !entries.some(entry => entry.key === sourceKey)) sourceKey = ""
}
