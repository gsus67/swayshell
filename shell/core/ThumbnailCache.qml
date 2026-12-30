pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import "TaskbarModel.js" as Model

// The last picture of each window that was on screen, for when it no longer is: a capture of an
// output holds only what it shows. Kept in memory only.
// One frame of each output after what is on screen, or the focus, changes: nothing is polled.
Scope {
    id: cache
    property bool enabled: false
    // Window id → part of its output that shows it, from TaskbarModel.previews().
    property var crops: ({})
    // Ids of the open windows.
    property var ids: []
    property int focused: 0
    // A notice of the shell is on screen: a frame would hold it.
    property bool paused: false
    // Window id → {source, width, height, at, grab}; `grab` keeps the picture alive.
    property var frames: ({})
    // Takes the pictures of one output. Loaded by URL at the first capture: its PanelWindow has no
    // backend without Wayland, and the service must load anyway.
    property Component grabber: null
    // A Sway event arrived and its tree is not read yet: the crops may no longer be what is on screen.
    property bool outdated: false
    // Time for the windows to draw themselves after a change.
    property int settleTime: 400
    property int timeLimit: 2000

    // What a frame would show: a new title or an unchanged tree read gives the same text.
    readonly property string scene: focused + " " + JSON.stringify(crops)
    onSceneChanged: schedule()
    onPausedChanged: schedule()
    onOutdatedChanged: schedule()
    onEnabledChanged: {
        if (!enabled) frames = {};
        schedule();
    }
    onIdsChanged: {
        const kept = Model.keepFrames(frames, ids);
        if (Object.keys(kept).length !== Object.keys(frames).length) frames = kept;
    }

    property var queue: []
    property var current: null
    property int order: 0
    // What an abandoned capture still sends is ignored.
    property int run: 0

    function schedule(): void {
        stop();
        if (enabled && !paused && !outdated) settle.restart();
    }
    function stop(): void {
        settle.stop();
        run++;
        queue = [];
        drop();
    }
    function drop(): void {
        limit.stop();
        if (current) current.destroy();
        current = null;
    }
    function next(): void {
        drop();
        const job = queue.shift();
        if (!job) return;
        const screen = Array.from(Quickshell.screens).find(candidate => candidate.name === job.output);
        if (!screen) {
            next();
            return;
        }
        if (!grabber) grabber = Qt.createComponent(Qt.resolvedUrl("ThumbnailGrabber.qml"));
        current = grabber.createObject(cache, {screen: screen, cuts: job.windows});
        if (!current) {
            console.warn("swayshell: thumbnails: " + grabber.errorString());
            return;
        }
        const started = run;
        current.grabbed.connect((id, result, width, height) => {
            if (started === cache.run) cache.remember(id, result, width, height);
        });
        current.finished.connect(() => {
            if (started === cache.run) cache.next();
        });
        limit.restart();
    }
    function remember(id: int, result: var, width: int, height: int): void {
        const added = Object.assign({}, frames);
        added[id] = {source: String(result.url), width: width, height: height, at: ++order, grab: result};
        frames = Model.keepFrames(added, ids);
    }

    Timer {
        id: settle
        interval: cache.settleTime
        onTriggered: {
            cache.queue = Model.captureJobs(cache.crops);
            cache.next();
        }
    }
    // A frame that never arrives must not leave its window on screen.
    Timer {
        id: limit
        interval: cache.timeLimit
        onTriggered: cache.next()
    }
}
