import QtQuick
import "DragModel.js" as DragModel

// Take the pointer grab only once the drag crosses the click threshold.
DragHandler {
    id: source

    property var controller: null
    required property string moduleId

    target: null
    enabled: controller !== null && controller.allowed
    acceptedButtons: Qt.LeftButton
    dragThreshold: DragModel.threshold()

    onActiveChanged: {
        if (source.active && source.controller) {
            source.controller.press(source.moduleId, source.parent, source.centroid.scenePressPosition);
            if (source.controller.sourceItem === source.parent)
                source.controller.move(source.centroid.scenePosition);
        }
    }
    onGrabChanged: (transition, point) => {
        if (transition === PointerDevice.UngrabExclusive && source.controller?.sourceItem === source.parent)
            source.controller.release();
    }
    onCanceled: {
        if (source.controller?.sourceItem === source.parent)
            source.controller.cancel(true);
    }
    onCentroidChanged: {
        if (source.active && source.controller?.sourceItem === source.parent)
            source.controller.move(source.centroid.scenePosition);
    }
    Component.onDestruction: {
        if (source.controller?.sourceItem === source.parent)
            source.controller.reset();
    }
}
