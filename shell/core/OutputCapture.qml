pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland

// The part of a capture of an output that holds one window.
// The capture stays in memory and lasts as long as its owner is shown: nothing is written to disk.
Item {
    id: view
    // {output, x, y, width, height} from TaskbarModel.previews(), or null when it cannot be captured.
    property var crop: null
    // The owner is on screen.
    property bool showing: false
    readonly property var screen: crop
        ? Array.from(Quickshell.screens).find(candidate => candidate.name === crop.output) ?? null : null
    readonly property bool captured: capture.item?.hasContent === true
    // A frame cut for other geometry shows the wrong part, and a new one would include the notice
    // itself: nothing is shown until the owner is shown again.
    readonly property string cropKey: crop ? [crop.output, crop.x, crop.y, crop.width, crop.height].join() : ""
    property bool stale: false
    onCropKeyChanged: if (capture.item) stale = true
    onShowingChanged: if (!showing) stale = false

    // The crop, as large as fits; the capture covers the whole output and the rest is clipped.
    Item {
        id: frame
        readonly property real factor: view.crop
            ? Math.min(view.width / view.crop.width, view.height / view.crop.height) : 0
        anchors.centerIn: parent
        width: view.crop ? view.crop.width * factor : 0
        height: view.crop ? view.crop.height * factor : 0
        clip: true
        Loader {
            id: capture
            objectName: "thumbnailCapture"
            active: view.showing && view.screen !== null && !view.stale
            sourceComponent: ScreencopyView {
                captureSource: view.screen
                // One frame for each time the owner is shown.
                live: false
                x: -view.crop.x * frame.factor
                y: -view.crop.y * frame.factor
                width: view.screen.width * frame.factor
                height: view.screen.height * frame.factor
            }
        }
    }
}
