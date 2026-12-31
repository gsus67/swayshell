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
    // The owner is about to move the windows itself: the frame already taken stays, cut as it was,
    // and no capture starts, as it would include the owner.
    property bool keeping: false
    property var kept: null
    onKeepingChanged: kept = keeping && capture.item ? crop : null
    // The geometry the picture is cut with.
    readonly property var cut: kept ?? crop
    readonly property var screen: cut
        ? Array.from(Quickshell.screens).find(candidate => candidate.name === cut.output) ?? null : null
    readonly property bool captured: capture.item?.hasContent === true
    // A frame cut for other geometry shows the wrong part, and a new one would include the notice
    // itself: nothing is shown until the owner is shown again.
    readonly property string cropKey: crop ? [crop.output, crop.x, crop.y, crop.width, crop.height].join() : ""
    // A frame is on its way.
    readonly property bool pending: capture.active && !captured
    // Built while the owner is shown, a capture would include it too: it also waits for the next time.
    property bool stale: true
    Component.onCompleted: stale = showing
    onCropKeyChanged: if (capture.item && !kept) stale = true
    onShowingChanged: if (!showing) stale = false

    // The crop, as large as fits; the capture covers the whole output and the rest is clipped.
    Item {
        id: frame
        readonly property real factor: view.cut
            ? Math.min(view.width / view.cut.width, view.height / view.cut.height) : 0
        anchors.centerIn: parent
        width: view.cut ? view.cut.width * factor : 0
        height: view.cut ? view.cut.height * factor : 0
        clip: true
        Loader {
            id: capture
            objectName: "thumbnailCapture"
            active: view.showing && view.screen !== null && !view.stale
                && (!view.keeping || capture.item !== null)
            sourceComponent: ScreencopyView {
                captureSource: view.screen
                // One frame for each time the owner is shown.
                live: false
                x: -view.cut.x * frame.factor
                y: -view.cut.y * frame.factor
                width: view.screen.width * frame.factor
                height: view.screen.height * frame.factor
            }
        }
    }
}
