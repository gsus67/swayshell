import QtQuick

// Entrance of panels and dock on Eleven and CrystalShell: a fade (bind opacity to
// progress) and a short step away from their edge. There is no exit animation.
Translate {
    id: motion

    property string edge: "bottom"
    property real progress: 1
    readonly property real distance: (1 - progress) * 12
    readonly property NumberAnimation animation: NumberAnimation {
        target: motion
        property: "progress"
        from: 0
        to: 1
        duration: 150
        easing.type: Easing.OutCubic
    }

    function play(): void {
        animation.stop();
        progress = 1;
        if (Theme.entryAnimation)
            animation.start();
    }

    x: edge === "left" ? -distance : edge === "right" ? distance : 0
    y: edge === "top" ? -distance : edge === "bottom" ? distance : 0
}
