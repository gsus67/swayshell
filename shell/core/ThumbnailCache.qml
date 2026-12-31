pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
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
    // A notice or menu of the shell, or its lock screen, is on screen: a frame would hold it.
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
    // Something changed since the last complete round: without it, closing a notice takes nothing.
    property bool due: true
    // A frame of this round never arrived.
    property bool missed: false
    onSceneChanged: {
        due = true;
        schedule();
    }
    onPausedChanged: schedule()
    onOutdatedChanged: {
        if (outdated) due = true;
        schedule();
    }
    onEnabledChanged: {
        if (!enabled) frames = {};
        due = true;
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
    // The round that asked for a locker.
    property int asked: -1
    // Pictures of this round, kept aside until a second ask: swaylock may have started meanwhile.
    property var staged: []
    property bool confirming: false
    readonly property alias locker: lockerCheck
    readonly property alias waiter: lockerWait

    function schedule(): void {
        stop();
        if (enabled && due && !paused && !outdated) settle.restart();
    }
    function stop(): void {
        settle.stop();
        run++;
        queue = [];
        staged = [];
        drop();
    }
    function drop(): void {
        limit.stop();
        if (current) current.destroy();
        current = null;
    }
    function capture(): void {
        missed = false;
        staged = [];
        queue = Model.captureJobs(crops);
        next();
    }
    function next(): void {
        drop();
        const job = queue.shift();
        if (!job) {
            if (staged.length === 0) due = missed;
            else if (!askLocker(true)) schedule();
            return;
        }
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
            if (started === cache.run) cache.staged.push({id: id, result: result, width: width, height: height});
        });
        current.finished.connect(() => {
            if (started === cache.run) cache.next();
        });
        limit.restart();
    }
    function keep(): void {
        const added = Object.assign({}, frames);
        for (const shot of staged)
            added[shot.id] = {source: String(shot.result.url), width: shot.width, height: shot.height,
                at: ++order, grab: shot.result};
        staged = [];
        frames = Model.keepFrames(added, ids);
        due = missed;
    }
    // Only the swaylock of this user holds the pictures.
    function lockerArguments(): var {
        const uid = /^Uid:\s+\d+\s+(\d+)/m.exec(identity.text());
        return (uid ? ["-u", uid[1]] : []).concat(["-x", "swaylock"]);
    }
    function askLocker(confirm: bool): bool {
        if (!lockerCheck.run(lockerArguments())) return false;
        asked = run;
        confirming = confirm;
        return true;
    }

    FileView {
        id: identity
        path: "/proc/self/status"
        blockLoading: true
        printErrors: false
    }

    Timer {
        id: settle
        interval: cache.settleTime
        onTriggered: {
            // With nothing to capture there is nothing to ask either.
            if (Object.keys(cache.crops).length === 0) cache.capture();
            else if (!cache.askLocker(false)) settle.restart();
        }
    }
    // swaylock, which `swayshellctl lock` and the idle lock may run, never reaches `paused`: each round
    // asks for it before and after its pictures, and nothing is asked in between.
    LocalRunner {
        id: lockerCheck
        executable: "/usr/bin/pgrep"
        declared: true
        timeoutMs: 2000
        // Only "no match" (1) lets pictures be taken or kept. Any other end, a timeout or a pgrep that
        // does not start among them, says nothing: the next event tries again.
        onFinished: code => {
            if (cache.asked !== cache.run) return;
            if (code === 1) {
                if (cache.confirming) cache.keep();
                else cache.capture();
                return;
            }
            cache.staged = [];
            if (code === 0) lockerWait.running = true;
        }
    }
    // Ends with the swaylock that held the round, which is then taken: nothing is asked while it runs.
    Process {
        id: lockerWait
        command: ["/usr/bin/pidwait"].concat(cache.lockerArguments())
        stdinEnabled: false
        // 0: it ended; 1: it was already gone. Anything else says nothing: the next event tries again.
        onExited: (code, status) => {
            if (status === 0 && (code === 0 || code === 1)) cache.schedule();
        }
    }
    // A frame that never arrives must not leave its window on screen.
    Timer {
        id: limit
        interval: cache.timeLimit
        onTriggered: {
            cache.missed = true;
            cache.next();
        }
    }
}
