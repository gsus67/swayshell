import QtQuick

// Entrance and exit of panels and dock on Eleven and CrystalShell: a fade (bind
// opacity to progress) and a short step away from or back to their edge. The
// dock only enters.
Translate {
    id: motion

    property string edge: "bottom"
    property real progress: 1
    readonly property real distance: (1 - progress) * 12
    // The exit has finished.
    signal left()

    readonly property NumberAnimation animation: NumberAnimation {
        target: motion
        property: "progress"
        duration: 150
        onFinished: {
            if (to === 0)
                motion.left();
        }
    }

    function run(from: real, to: real): void {
        animation.stop();
        if (!Theme.entryAnimation) {
            progress = 1;
            return;
        }
        progress = from;
        animation.from = from;
        animation.to = to;
        animation.easing.type = to === 1 ? Easing.OutCubic : Easing.InCubic;
        animation.start();
    }

    function play(): void {
        run(0, 1);
    }

    // Turns an unfinished exit back into an entrance.
    function resume(from: real): void {
        run(from, 1);
    }

    function leave(): void {
        run(progress, 0);
    }

    x: edge === "left" ? -distance : edge === "right" ? distance : 0
    y: edge === "top" ? -distance : edge === "bottom" ? distance : 0
}
