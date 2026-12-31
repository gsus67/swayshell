pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.core
import "TaskbarModel.js" as Model

// One frame of an output, cut into a small picture of each window, all in memory.
// Grabbing an item needs a window on screen: this one is a transparent pixel that takes no focus and
// no input, and lasts only while the pictures are taken.
PanelWindow {
    id: grabber
    // [{id, crop, width, height}] from TaskbarModel.captureJobs().
    property var cuts: []
    property int index: 0
    readonly property var job: cuts[index] ?? null
    signal grabbed(int windowId, var result, int width, int height)
    signal finished()

    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.namespace: "swayshell-thumbnails"
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
    exclusionMode: ExclusionMode.Ignore
    anchors {
        top: true
        left: true
    }
    implicitWidth: 1
    implicitHeight: 1
    color: Theme.clear
    mask: Region {}

    Item {
        id: cut
        // Past the pixel of the window: never seen.
        x: 1
        width: grabber.job?.width ?? 0
        height: grabber.job?.height ?? 0
        clip: true
        ScreencopyView {
            readonly property real factor: grabber.job ? grabber.job.width / grabber.job.crop.width : 0
            captureSource: grabber.screen
            live: false
            x: -(grabber.job?.crop.x ?? 0) * factor
            y: -(grabber.job?.crop.y ?? 0) * factor
            width: grabber.screen.width * factor
            height: grabber.screen.height * factor
            onHasContentChanged: if (hasContent) grabber.take()
        }
    }

    // One window after another, all cut from the same frame.
    function take(): void {
        const taken = job;
        if (!taken) {
            finished();
            return;
        }
        const size = Model.grabSize(taken.width, taken.height, grabber.devicePixelRatio);
        cut.grabToImage(result => {
            // The capture may have been abandoned, and the window destroyed, meanwhile.
            if (!grabber) return;
            grabber.grabbed(taken.id, result, taken.width, taken.height);
            grabber.index++;
            grabber.take();
        }, Qt.size(size.width, size.height));
    }
}
