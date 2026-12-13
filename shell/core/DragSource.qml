import QtQuick
import "DragModel.js" as DragModel

// Take the pointer grab only once the drag crosses the click threshold.
DragHandler {
    id: source

    property var controller: null
    required property string moduleId
    property Item groupItem: null
    readonly property Item dragItem: groupItem ?? parent

    target: null
    enabled: controller !== null && controller.allowed
    acceptedButtons: Qt.LeftButton
    dragThreshold: DragModel.threshold()

    onActiveChanged: {
        if (source.active && source.controller) {
            source.controller.press(source.moduleId, source.dragItem, source.centroid.scenePressPosition,
                source.groupItem !== null);
            if (source.controller.sourceItem === source.dragItem)
                source.controller.move(source.centroid.scenePosition);
        }
    }
    onGrabChanged: (transition, point) => {
        if (transition === PointerDevice.UngrabExclusive && source.controller?.sourceItem === source.dragItem)
            source.controller.release(point?.scenePosition);
    }
    onCanceled: {
        if (source.controller?.sourceItem === source.dragItem)
            source.controller.cancel(true);
    }
    onCentroidChanged: {
        if (source.active && source.controller?.sourceItem === source.dragItem)
            source.controller.move(source.centroid.scenePosition);
    }
    Component.onDestruction: {
        if (source.controller?.sourceItem === source.dragItem)
            source.controller.reset();
    }
}
